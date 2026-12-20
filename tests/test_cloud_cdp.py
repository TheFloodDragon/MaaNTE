"""CDP 输入、截图和坐标边界的离线单测；不读 profile、不联网、不启动浏览器。"""

import base64
from contextlib import ExitStack
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
from utils import cloud_cdp as cdp


class OfflineSessionTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        for name in ("validate_profile", "discover", "page_targets"):
            self.stack.enter_context(
                patch.object(
                    cdp, name, side_effect=AssertionError("不得访问真实 profile 或端点")
                )
            )
        for name in (
            "socket.create_connection",
            "subprocess.Popen",
            "urllib.request.urlopen",
        ):
            self.stack.enter_context(
                patch(name, side_effect=AssertionError("不得联网或启动浏览器"))
            )
        self.stack.enter_context(patch.object(cdp, "logger"))
        self.ws = Mock(spec=["send", "recv", "close"])
        self.session = cdp.CloudSession(
            self.ws, SimpleNamespace(pid=42), "official-page"
        )
        self.session.call = Mock(return_value={})
        self.session.evaluate = Mock(return_value=True)

    def input_events(self):
        return [entry.args[1] for entry in self.session.call.call_args_list]


class InputTests(OfflineSessionTests):
    def test_click_releases_mouse_after_success(self):
        self.session.click(12, 34)
        events = self.input_events()
        self.assertEqual(
            [event["type"] for event in events],
            ["mouseMoved", "mousePressed", "mouseReleased"],
        )
        self.assertEqual(
            (events[-1]["x"], events[-1]["y"], events[-1]["buttons"]), (12, 34, 0)
        )
        self.assertIsNone(self.session._mouse)
        self.ws.send.assert_not_called()

    def test_mouse_pressed_exception_still_sends_mouse_released(self):
        def dispatch(method, params, *args, **kwargs):
            if params["type"] == "mousePressed":
                raise cdp.WebClientError("cdp_timeout")
            return {}

        self.session.call.side_effect = dispatch
        with self.assertRaisesRegex(cdp.WebClientError, "^cdp_timeout$"):
            self.session.click(12.5, 34.5)
        events = self.input_events()
        self.assertEqual(
            [event["type"] for event in events],
            ["mouseMoved", "mousePressed", "mouseReleased"],
        )
        self.assertEqual((events[-1]["x"], events[-1]["y"]), (12.5, 34.5))
        self.assertIsNone(self.session._mouse)

    def test_key_releases_after_success(self):
        for name in ("Escape", "Enter", "Space"):
            self.session.call.reset_mock()
            with self.subTest(key=name):
                self.session.key(name)
                events = self.input_events()
                self.assertEqual(
                    [event["type"] for event in events], ["keyDown", "keyUp"]
                )
                self.assertTrue(all(event["key"] == name for event in events))
                self.assertEqual(self.session._keys, {})

    def test_key_down_exception_still_sends_key_up(self):
        def dispatch(method, params, *args, **kwargs):
            if params["type"] == "keyDown":
                raise cdp.WebClientError("cdp_timeout")
            return {}

        self.session.call.side_effect = dispatch
        with self.assertRaisesRegex(cdp.WebClientError, "^cdp_timeout$"):
            self.session.key("Escape")
        events = self.input_events()
        self.assertEqual([event["type"] for event in events], ["keyDown", "keyUp"])
        self.assertEqual(events[-1]["key"], "Escape")
        self.assertEqual(self.session._keys, {})

    def test_release_failure_does_not_skip_other_held_inputs(self):
        self.session._mouse = (12, 34)
        self.session._keys = {
            "Escape": {"key": "Escape", "code": "Escape"},
            "Enter": {"key": "Enter", "code": "Enter"},
        }

        def dispatch(method, params, *args, **kwargs):
            if params["type"] == "mouseReleased" or params.get("key") == "Escape":
                raise cdp.WebClientError("cdp_timeout")
            return {}

        self.session.call.side_effect = dispatch
        with self.assertRaisesRegex(cdp.WebClientError, "^cdp_failed$"):
            self.session.release_inputs()
        events = self.input_events()
        self.assertEqual(
            [event["type"] for event in events], ["mouseReleased", "keyUp", "keyUp"]
        )
        self.assertEqual(
            {event.get("key") for event in events[1:]}, {"Escape", "Enter"}
        )
        self.assertIsNone(self.session._mouse)
        self.assertEqual(self.session._keys, {})
        self.session.call.reset_mock()
        self.session.release_inputs()
        self.session.call.assert_not_called()

    def test_untrusted_target_rejects_mouse_keyboard_and_capture(self):
        self.session.evaluate.return_value = False
        actions = {
            "click": lambda: self.session.click(12, 34),
            "click_rect": lambda: self.session.click_rect([0, 0, 40, 20]),
            "key": lambda: self.session.key("Enter"),
            "capture": lambda: self.session.capture([0, 0, 1280, 720]),
        }
        for name, action in actions.items():
            with self.subTest(action=name), self.assertRaisesRegex(
                cdp.WebClientError, "^unsafe_target$"
            ):
                action()
            self.session.call.assert_not_called()
        self.assertIsNone(self.session._mouse)
        self.assertEqual(self.session._keys, {})

    def test_invalid_click_coordinates_send_no_input(self):
        for x, y in (
            (-1, 0),
            (0, -1),
            (True, 1),
            (1, False),
            (None, 1),
            ("1", 1),
            (float("nan"), 1),
            (1, float("inf")),
            (-float("inf"), 1),
        ):
            with self.subTest(x=x, y=y), self.assertRaisesRegex(
                cdp.WebClientError, "^script_failed$"
            ):
                self.session.click(x, y)
            self.session.call.assert_not_called()

    def test_click_rect_uses_css_center(self):
        self.session.click_rect([10, 20, 40, 60])
        events = self.input_events()
        self.assertTrue(all((event["x"], event["y"]) == (30, 50) for event in events))

    def test_invalid_click_rectangles_send_no_input(self):
        for rect in (
            None,
            [],
            [1, 2, 3],
            [0, 0, 0, 20],
            [0, 0, 10, -1],
            [0, 0, True, 20],
            [0, float("nan"), 40, 20],
            [0, 0, 40, float("inf")],
        ):
            with self.subTest(rect=rect), self.assertRaisesRegex(
                cdp.WebClientError, "^script_failed$"
            ):
                self.session.click_rect(rect)
            self.session.call.assert_not_called()


class CaptureTests(OfflineSessionTests):
    def setUp(self):
        super().setUp()
        self.session.call.return_value = {
            "data": base64.b64encode(b"mock-jpeg").decode("ascii")
        }

    def test_16_9_capture_decodes_bgr_without_additional_resize(self):
        ok, encoded = cv2.imencode(".jpg", np.zeros((720, 1280, 3), dtype=np.uint8))
        self.assertTrue(ok)
        self.session.call.return_value = {
            "data": base64.b64encode(encoded).decode("ascii")
        }
        with patch.object(cv2, "resize", wraps=cv2.resize) as resize:
            image = self.session.capture([20, 30, 1920, 1080])
        self.assertEqual(image.shape, (720, 1280, 3))
        self.assertEqual(image.dtype, np.uint8)
        resize.assert_not_called()
        request = self.session.call.call_args
        self.assertEqual(request.args[0], "Page.captureScreenshot")
        self.assertEqual(
            request.args[1]["clip"],
            {"x": 20, "y": 30, "width": 1920, "height": 1080, "scale": 1280 / 1920},
        )

    def test_non_16_9_content_is_rejected_not_stretched(self):
        for content in ([0, 0, 1024, 768], [0, 0, 1280, 800], [0, 0, 2560, 720]):
            with self.subTest(content=content), self.assertRaisesRegex(
                cdp.WebClientError, "^frame_unavailable$"
            ):
                self.session.capture(content)
            self.session.call.assert_not_called()

    def test_invalid_capture_rectangles_send_no_screenshot_request(self):
        for content in (
            None,
            [],
            [0, 0, 1280],
            [-1, 0, 1280, 720],
            [0, -1, 1280, 720],
            [0, 0, 0, 720],
            [0, 0, 16, 9],
        ):
            with self.subTest(content=content), self.assertRaisesRegex(
                cdp.WebClientError, "^frame_unavailable$"
            ):
                self.session.capture(content)
            self.session.call.assert_not_called()
        for index in range(4):
            for bad in (None, True, "1", float("nan"), float("inf"), -float("inf")):
                content = [0, 0, 1280, 720]
                content[index] = bad
                with self.subTest(index=index, bad=bad), self.assertRaisesRegex(
                    cdp.WebClientError, "^frame_unavailable$"
                ):
                    self.session.capture(content)
                self.session.call.assert_not_called()

    def test_unexpected_decoded_dimensions_are_rejected_without_resize(self):
        for shape in (
            (720, 1278, 3),
            (718, 1280, 3),
            (1080, 1920, 3),
            (720, 720, 3),
            (720, 1280),
            (1, 720, 1280, 3),
        ):
            decoded = SimpleNamespace(shape=shape, ndim=len(shape))
            with self.subTest(shape=shape), patch.object(
                cv2, "imdecode", return_value=decoded
            ), patch.object(cv2, "resize") as resize, self.assertRaisesRegex(
                cdp.WebClientError, "^frame_unavailable$"
            ):
                self.session.capture([0, 0, 1280, 720])
            resize.assert_not_called()

    def test_failed_image_decode_is_rejected(self):
        with patch.object(cv2, "imdecode", return_value=None), self.assertRaisesRegex(
            cdp.WebClientError, "^frame_unavailable$"
        ):
            self.session.capture([0, 0, 1280, 720])

    def test_one_pixel_raster_rounding_is_normalized(self):
        for shape in ((719, 1280, 3), (720, 1281, 3)):
            decoded = np.zeros(shape, dtype=np.uint8)
            with self.subTest(shape=shape), patch.object(
                cv2, "imdecode", return_value=decoded
            ), patch.object(cv2, "resize", wraps=cv2.resize) as resize:
                image = self.session.capture([0, 0, 1280, 720])
            self.assertEqual(image.shape, (720, 1280, 3))
            self.assertEqual(resize.call_count, 1)


class CoordinateTests(OfflineSessionTests):
    def test_frame_points_map_to_css_content_without_input(self):
        content = [100, 50, 1920, 1080]
        self.assertEqual(self.session.frame_to_css(content, [0, 0]), (100, 50))
        self.assertEqual(self.session.frame_to_css(content, [640, 360]), (1060, 590))
        self.assertEqual(
            self.session.frame_to_css(content, [1279, 719]), (2018.5, 1128.5)
        )
        self.session.call.assert_not_called()

    def test_frame_point_bounds_are_half_open(self):
        for point in (
            [-1, 0],
            [0, -1],
            [1280, 0],
            [0, 720],
            [1280, 720],
            [],
            [1],
            [0, 0, 0],
        ):
            with self.subTest(point=point), self.assertRaisesRegex(
                cdp.WebClientError, "^script_failed$"
            ):
                self.session.frame_to_css([0, 0, 1280, 720], point)
        x, y = self.session.frame_to_css([0, 0, 1280, 720], [1279.5, 719.5])
        self.assertLess(x, 1280)
        self.assertLess(y, 720)

    def test_nonfinite_or_non_numeric_points_are_rejected(self):
        for index in range(2):
            for bad in (None, True, "1", float("nan"), float("inf"), -float("inf")):
                point = [640, 360]
                point[index] = bad
                with self.subTest(index=index, bad=bad), self.assertRaisesRegex(
                    cdp.WebClientError, "^script_failed$"
                ):
                    self.session.frame_to_css([0, 0, 1280, 720], point)

    def test_invalid_content_numbers_or_sizes_are_rejected(self):
        for content in (None, [], [0, 0, 1280], [0, 0, 0, 720], [0, 0, 1280, -1]):
            with self.subTest(content=content), self.assertRaisesRegex(
                cdp.WebClientError, "^script_failed$"
            ):
                self.session.frame_to_css(content, [640, 360])
        for index in range(4):
            for bad in (None, True, "1", float("nan"), float("inf"), -float("inf")):
                content = [0, 0, 1280, 720]
                content[index] = bad
                with self.subTest(index=index, bad=bad), self.assertRaisesRegex(
                    cdp.WebClientError, "^script_failed$"
                ):
                    self.session.frame_to_css(content, [640, 360])
        self.session.call.assert_not_called()


class ProtocolTests(OfflineSessionTests):
    def setUp(self):
        super().setUp()
        self.session.call = cdp.CloudSession.call.__get__(self.session)

    def test_unrelated_event_is_ignored_until_matching_reply(self):
        self.ws.recv.side_effect = [
            json.dumps({"method": "Page.loadEventFired"}),
            json.dumps({"id": 1, "result": {"value": 42}}),
        ]
        self.assertEqual(
            self.session.call("Runtime.test", {"safe": True}), {"value": 42}
        )
        sent = json.loads(self.ws.send.call_args.args[0])
        self.assertEqual(
            sent, {"id": 1, "method": "Runtime.test", "params": {"safe": True}}
        )

    def test_transport_timeout_has_fixed_error_code(self):
        self.ws.recv.side_effect = TimeoutError
        with self.assertRaisesRegex(cdp.WebClientError, "^cdp_timeout$"):
            self.session.call("Runtime.test")

    def test_transport_failure_closes_only_owned_socket(self):
        self.ws.send.side_effect = OSError("模拟错误，不应进入错误码")
        with self.assertRaisesRegex(cdp.WebClientError, "^cdp_failed$"):
            self.session.call("Runtime.test")
        self.ws.close.assert_called_once()
        self.assertIsNone(self.session._ws)


if __name__ == "__main__":
    unittest.main()
