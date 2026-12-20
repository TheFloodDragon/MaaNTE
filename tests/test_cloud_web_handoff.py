"""CDP → Win32 交接门槛的离线回归；所有窗口、截图和时钟均为模拟。"""

from contextlib import ExitStack, nullcontext
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
from utils import cloud_web_handoff as handoff


def layout(inner=(1280, 720), dpr=1, **video):
    return {
        "target": True,
        "inner": list(inner),
        "dpr": dpr,
        "video": {
            "content": [0, 0, *inner],
            "size": [1280, 720],
            "ready": True,
            "simple": True,
            "clear": True,
            "visible": True,
            "fit": "contain",
            **video,
        },
    }


def frame(shape=(720, 1280, 3)):
    return SimpleNamespace(shape=shape)


class Clock:
    def __init__(self):
        self.now = 100.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += max(seconds, 0.001)


class GeometryTests(unittest.TestCase):
    def test_full_16_9_content_is_accepted(self):
        for fit in ("contain", "scale-down", "fill"):
            with self.subTest(fit=fit):
                self.assertTrue(handoff.geometry_ok(layout(fit=fit), (1280, 720)))
        self.assertTrue(handoff.geometry_ok(layout((1920, 1080)), (1920, 1080)))

    def test_dpr_1_25_maps_css_to_physical_client(self):
        self.assertTrue(handoff.geometry_ok(layout((1024, 576), 1.25), (1280, 720)))

    def test_unknown_or_incomplete_geometry_fails_closed(self):
        candidates = [None, [], {}, {"target": False}, layout()]
        candidates[-1]["video"] = None
        for value in candidates:
            with self.subTest(layout=value):
                self.assertFalse(handoff.geometry_ok(value, (1280, 720)))
        for key in ("inner", "dpr", "video"):
            value = layout()
            del value[key]
            with self.subTest(missing=key):
                self.assertFalse(handoff.geometry_ok(value, (1280, 720)))
        for key in ("content", "size", "ready", "simple", "clear", "visible", "fit"):
            value = layout()
            del value["video"][key]
            with self.subTest(missing_video=key):
                self.assertFalse(handoff.geometry_ok(value, (1280, 720)))

    def test_dpr_or_client_mismatch_is_rejected(self):
        for value, client in (
            (layout(dpr=1.25), (1280, 720)),
            (layout(), (1600, 900)),
            (layout(), (1282, 720)),
        ):
            with self.subTest(layout=value, client=client):
                self.assertFalse(handoff.geometry_ok(value, client))

    def test_letterbox_and_offset_content_are_rejected(self):
        for content in ([64, 36, 1152, 648], [0, 30, 1280, 720], [-2, 0, 1280, 720]):
            with self.subTest(content=content):
                self.assertFalse(
                    handoff.geometry_ok(layout(content=content), (1280, 720))
                )

    def test_non_16_9_client_and_stretched_video_are_rejected(self):
        self.assertFalse(handoff.geometry_ok(layout((1280, 800)), (1280, 800)))
        self.assertFalse(
            handoff.geometry_ok(layout(size=[1920, 1200], fit="fill"), (1280, 720))
        )

    def test_paused_hidden_transformed_or_obstructed_video_is_rejected(self):
        for flag in ("ready", "visible", "simple", "clear"):
            with self.subTest(flag=flag):
                self.assertFalse(
                    handoff.geometry_ok(layout(**{flag: False}), (1280, 720))
                )

    def test_cover_and_cropped_video_are_rejected(self):
        self.assertFalse(handoff.geometry_ok(layout(fit="cover"), (1280, 720)))
        self.assertFalse(
            handoff.geometry_ok(layout(content=[-160, -90, 1600, 900]), (1280, 720))
        )

    def test_invalid_numbers_are_rejected_in_every_geometry_field(self):
        invalid = (None, True, "1280", float("nan"), float("inf"), -float("inf"))
        for bad in invalid:
            for key, count in (
                ("client", 2),
                ("inner", 2),
                ("dpr", 1),
                ("content", 4),
                ("size", 2),
            ):
                for index in range(count):
                    value, client = layout(), [1280, 720]
                    if key == "client":
                        client[index] = bad
                    elif key == "dpr":
                        value[key] = bad
                    elif key == "inner":
                        value[key][index] = bad
                    else:
                        value["video"][key][index] = bad
                    with self.subTest(key=key, index=index, bad=bad):
                        self.assertFalse(handoff.geometry_ok(value, client))

    def test_zero_negative_and_malformed_sizes_are_rejected(self):
        for client in (None, [], [1280], [1280, 720, 1], (0, 720), (-1280, 720)):
            with self.subTest(client=client):
                self.assertFalse(handoff.geometry_ok(layout(), client))
        for key, bad in (
            ("inner", [0, 720]),
            ("content", [0, 0, 0, 720]),
            ("content", [0, 0, 1280]),
            ("size", [1280, -720]),
            ("size", [1280]),
        ):
            value = layout()
            (value if key == "inner" else value["video"])[key] = bad
            with self.subTest(key=key, bad=bad):
                self.assertFalse(handoff.geometry_ok(value, (1280, 720)))
        for dpr in (0, -1):
            with self.subTest(dpr=dpr):
                self.assertFalse(handoff.geometry_ok(layout(dpr=dpr), (1280, 720)))


class PrepareHandoffTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.clock = Clock()
        self.stack.enter_context(
            patch.object(handoff.time, "monotonic", self.clock.monotonic)
        )
        self.stack.enter_context(patch.object(handoff.time, "sleep", self.clock.sleep))
        self.stack.enter_context(patch.object(handoff, "logger"))
        self.stack.enter_context(
            patch.object(handoff, "physical_pixels", side_effect=nullcontext)
        )
        self.stack.enter_context(
            patch.object(
                handoff,
                "browser_windows",
                side_effect=AssertionError("不得查询真实窗口"),
            )
        )
        self.resize = self.stack.enter_context(patch.object(handoff, "_resize_client"))
        self.hwnd, self.size = 123, (1280, 720)
        self.window = self.stack.enter_context(
            patch.object(handoff, "_window", return_value=(self.hwnd, self.size))
        )
        self.context = Mock()
        self.context.tasker = SimpleNamespace(stopping=False)
        self.events, self.world_hits = [], []
        self.context.run_recognition.side_effect = self.recognize
        self.mode = "normal"
        self.layout_supplier = lambda: layout()
        self.native_title = handoff.WINDOW_TITLE
        self.publish_native_title = True
        self.ready_script = "document.title = %s" % json.dumps(
            handoff.READY_WINDOW_TITLE
        )
        self.session = Mock()
        self.session.evaluate.side_effect = self.evaluate
        self.session.window_state.side_effect = self.window_state
        self.title_reader = Mock(side_effect=self.read_title)
        self.stack.enter_context(
            patch.object(
                handoff,
                "_apis",
                return_value=SimpleNamespace(
                    user=SimpleNamespace(GetWindowTextW=self.title_reader)
                ),
            )
        )
        self.controller = Mock()
        self.raw_frame, self.normalized_frame = frame(), frame()
        self.use_raw_size = True
        self.controller.post_screencap.side_effect = self.screencap
        self.controller.set_screenshot_use_raw_size.side_effect = self.set_raw_size
        self.controller.set_screenshot_target_short_side.return_value = True
        self.native = self.stack.enter_context(
            patch.object(handoff, "native_controller", return_value=self.controller)
        )

    def evaluate(self, expression):
        if expression == handoff.LAYOUT_SCRIPT:
            return self.layout_supplier()
        if expression == self.ready_script:
            self.events.append("ready")
            if self.publish_native_title:
                self.native_title = handoff.READY_WINDOW_TITLE
        return True

    def window_state(self, state):
        self.mode = state

    def read_title(self, hwnd, buffer, size):
        self.events.append("native_title")
        buffer.value = self.native_title
        return len(buffer.value)

    def recognize(self, name, image):
        self.events.append("world")
        return SimpleNamespace(hit=self.world_hits.pop(0) if self.world_hits else True)

    def set_raw_size(self, enabled):
        self.use_raw_size = enabled
        return True

    def screencap(self):
        self.controller.cached_image = (
            self.raw_frame if self.use_raw_size else self.normalized_frame
        )
        return SimpleNamespace(status=SimpleNamespace(done=True), succeeded=True)

    def assert_not_published(self):
        self.assertNotIn("ready", self.events)
        self.title_reader.assert_not_called()

    def test_already_correct_normal_window_requires_two_native_world_hits(self):
        self.assertTrue(handoff.prepare_handoff(self.context, self.session))
        self.assertEqual(self.events, ["world", "world", "ready", "native_title"])
        self.assertEqual(self.context.run_recognition.call_count, 2)
        for args in self.context.run_recognition.call_args_list:
            self.assertEqual(args.args[0], "CloudWebWorldReady")
            self.assertIs(args.args[1], self.normalized_frame)
        self.session.window_state.assert_called_once_with("normal")
        self.session.release_inputs.assert_called_once()
        self.session.pointer_lock.assert_called_once_with(False)
        self.session.call.assert_any_call("Emulation.clearDeviceMetricsOverride")
        self.controller.set_screenshot_target_short_side.assert_called_once_with(720)

    def test_normal_geometry_failure_can_recover_in_fullscreen(self):
        self.layout_supplier = lambda: (
            layout(clear=False) if self.mode == "normal" else layout()
        )
        self.assertTrue(handoff.prepare_handoff(self.context, self.session))
        self.assertEqual(
            [call.args[0] for call in self.session.window_state.call_args_list],
            ["normal", "fullscreen"],
        )
        self.assertGreaterEqual(self.clock.now - 100, 2)
        self.assertLess(self.clock.now - 100, 4)
        self.assertEqual(self.context.run_recognition.call_count, 2)

    def test_both_geometry_attempts_have_deadlines_and_never_publish(self):
        self.layout_supplier = lambda: layout(clear=False)
        with self.assertRaisesRegex(handoff.WebClientError, "^handoff_geometry$"):
            handoff.prepare_handoff(self.context, self.session)
        self.assertGreaterEqual(self.clock.now - 100, 5)
        self.assertLess(self.clock.now - 100, 6)
        self.native.assert_not_called()
        self.assert_not_published()

    def test_raw_frame_must_match_physical_client_before_normalization(self):
        for image in (
            None,
            frame((719, 1280, 3)),
            frame((720, 1279, 3)),
            frame((1080, 1920, 3)),
        ):
            self.raw_frame = image
            with self.subTest(image=image), self.assertRaisesRegex(
                handoff.WebClientError, "^handoff_frame$"
            ):
                handoff.prepare_handoff(self.context, self.session)
            self.context.run_recognition.assert_not_called()
            self.controller.set_screenshot_use_raw_size.assert_not_called()
            self.assert_not_published()

    def test_normalized_frame_must_be_1280_by_720(self):
        self.normalized_frame = frame((1080, 1920, 3))
        with self.assertRaisesRegex(handoff.WebClientError, "^handoff_frame$"):
            handoff.prepare_handoff(self.context, self.session)
        self.context.run_recognition.assert_not_called()
        self.assert_not_published()

    def test_screenshot_configuration_failure_never_publishes(self):
        self.controller.set_screenshot_use_raw_size.side_effect = None
        for raw_ok, target_ok in ((False, True), (True, False)):
            self.controller.set_screenshot_use_raw_size.return_value = raw_ok
            self.controller.set_screenshot_target_short_side.return_value = target_ok
            with self.subTest(
                raw_ok=raw_ok, target_ok=target_ok
            ), self.assertRaisesRegex(handoff.WebClientError, "^handoff_frame$"):
                handoff.prepare_handoff(self.context, self.session)
            self.context.run_recognition.assert_not_called()
            self.assert_not_published()

    def test_first_native_world_miss_never_publishes(self):
        self.world_hits = [False]
        with self.assertRaisesRegex(handoff.WebClientError, "^handoff_world$"):
            handoff.prepare_handoff(self.context, self.session)
        self.assertEqual(self.context.run_recognition.call_count, 1)
        self.assert_not_published()

    def test_second_native_world_miss_never_publishes(self):
        self.world_hits = [True, False]
        with self.assertRaisesRegex(handoff.WebClientError, "^handoff_world$"):
            handoff.prepare_handoff(self.context, self.session)
        self.assertEqual(self.context.run_recognition.call_count, 2)
        self.assert_not_published()

    def test_geometry_is_checked_again_after_native_recognition(self):
        self.layout_supplier = lambda: layout(clear=self.events.count("world") < 2)
        with self.assertRaisesRegex(handoff.WebClientError, "^handoff_geometry$"):
            handoff.prepare_handoff(self.context, self.session)
        self.assertEqual(self.context.run_recognition.call_count, 2)
        self.assert_not_published()

    def test_window_replacement_after_recognition_never_publishes(self):
        self.window.side_effect = lambda session: (
            self.hwnd + int("world" in self.events),
            self.size,
        )
        with self.assertRaisesRegex(handoff.WebClientError, "^handoff_geometry$"):
            handoff.prepare_handoff(self.context, self.session)
        self.assert_not_published()

    def test_cdp_title_ack_is_not_native_title_confirmation(self):
        self.publish_native_title = False
        with self.assertRaisesRegex(handoff.WebClientError, "^handoff_window$"):
            handoff.prepare_handoff(self.context, self.session)
        self.assertIn("ready", self.events)
        self.assertGreater(self.title_reader.call_count, 1)
        self.assertGreaterEqual(self.clock.now - 100, 3)
        self.assertLess(self.clock.now - 100, 4)

    def test_delayed_native_title_is_awaited(self):
        titles = iter(
            [handoff.WINDOW_TITLE, handoff.WINDOW_TITLE, handoff.READY_WINDOW_TITLE]
        )

        def read_title(hwnd, buffer, size):
            buffer.value = next(titles)
            return len(buffer.value)

        self.title_reader.side_effect = read_title
        self.assertTrue(handoff.prepare_handoff(self.context, self.session))
        self.assertEqual(self.title_reader.call_count, 3)

    def test_stop_prevents_any_handoff_side_effect(self):
        self.context.tasker.stopping = True
        with self.assertRaisesRegex(handoff.WebClientError, "^stopped$"):
            handoff.prepare_handoff(self.context, self.session)
        self.session.evaluate.assert_not_called()
        self.resize.assert_not_called()
        self.native.assert_not_called()

    def test_pending_native_job_has_a_deadline(self):
        job = SimpleNamespace(status=SimpleNamespace(done=False), succeeded=False)
        with self.assertRaisesRegex(handoff.WebClientError, "^handoff_timeout$"):
            handoff.wait_job(self.context, job, timeout=0.2)
        self.assertGreaterEqual(self.clock.now - 100, 0.2)
        self.assertLess(self.clock.now - 100, 0.3)

    def test_failed_native_capture_job_never_publishes(self):
        self.controller.post_screencap.side_effect = None
        self.controller.post_screencap.return_value = SimpleNamespace(
            status=SimpleNamespace(done=True), succeeded=False
        )
        with self.assertRaisesRegex(handoff.WebClientError, "^handoff_frame$"):
            handoff.prepare_handoff(self.context, self.session)
        self.context.run_recognition.assert_not_called()
        self.assert_not_published()


if __name__ == "__main__":
    unittest.main()
