"""网页启动器的离线边界测试；大厅/队列由 test_cloud_web_flow 独立覆盖。"""

from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
import cloud_web_start as web
from utils import cloud_cdp

GUID = "/devtools/browser/0f7d8907-9ee1-41ec-823c-79d353660b99"


class ProfileTests(unittest.TestCase):
    def test_isolated_default(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(
                web.default_profile(), web.ROOT / "cache" / "cloud-web-profile"
            )

    def test_dedicated_environment_override(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root).resolve() / "cloud-web-profile-test"
            with patch.dict(os.environ, {"MAANTE_CLOUD_PROFILE": str(path)}):
                self.assertEqual(web.validate_profile(), path)

    def test_rejects_daily_browser_and_relative_profiles(self):
        for value in (
            "cloud-web-profile",
            r"C:\Users\x\Edge\User Data\cloud-web-profile",
            "",
            3,
        ):
            with self.subTest(value=value), self.assertRaises(web.WebClientError):
                web.validate_profile(value)

    def test_launch_command_is_local_app(self):
        args = web.build_browser_command(
            Path(r"C:\b\msedge.exe"), Path(r"C:\p\cloud-web-profile")
        )
        self.assertIn("--remote-debugging-address=127.0.0.1", args)
        self.assertIn("--remote-debugging-port=0", args)
        self.assertEqual(args[-1], "--app=" + web.CLOUD_URL)
        self.assertFalse(any("headless" in a or "enable-automation" in a for a in args))


class DiscoverTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.profile = Path(tmp.name)

    def port(self, value="5000\n" + GUID):
        (self.profile / "DevToolsActivePort").write_text(value, encoding="ascii")

    def discover(self, rows, exe=r"c:\edge\msedge.exe", version=None):
        version = version or {"webSocketDebuggerUrl": "ws://127.0.0.1:5000" + GUID}
        with patch.object(web, "listener_pids", return_value=rows), patch.object(
            web, "process_exe", return_value=exe
        ), patch.object(web, "http_json", return_value=version):
            return web.discover(self.profile)

    def test_missing_and_invalid(self):
        self.assertEqual(web.discover(self.profile)[1], "no_port_file")
        self.port("bad")
        self.assertEqual(web.discover(self.profile)[1], "invalid_port_file")

    def test_verified(self):
        self.port()
        endpoint, reason = self.discover([(0x0100007F, 42)])
        self.assertEqual(reason, "ok")
        self.assertEqual((endpoint.pid, endpoint.port), (42, 5000))

    def test_rejects_untrusted_listener(self):
        self.port()
        self.assertEqual(self.discover([])[1], "stale")
        self.assertEqual(self.discover([(0, 42)])[1], "not_loopback")
        self.assertEqual(
            self.discover([(0x0100007F, 1), (0x0100007F, 2)])[1], "ambiguous_listener"
        )
        self.assertEqual(
            self.discover([(0x0100007F, 42)], exe=r"c:\x\node.exe")[1], "not_browser"
        )
        self.assertEqual(
            self.discover(
                [(0x0100007F, 42)], version={"webSocketDebuggerUrl": "ws://[::1"}
            )[1],
            "guid_mismatch",
        )

    def test_pending_cdp_waits_without_duplicate_browser(self):
        self.port()
        with patch.object(
            web, "listener_pids", return_value=[(0x0100007F, 42)]
        ), patch.object(
            web, "process_exe", return_value=r"c:\edge\msedge.exe"
        ), patch.object(
            web, "http_json", side_effect=OSError
        ):
            self.assertEqual(web.discover(self.profile), (None, "cdp_http_pending"))
        self.assertNotIn("cdp_http_pending", web._LAUNCH_REASONS)

    def test_official_url_exact_path(self):
        self.assertTrue(web.is_cloud_url("https://yh.wanmei.com/cloud/"))
        for value in (
            "https://evil.example/cloud/",
            "http://yh.wanmei.com/cloud/",
            "https://yh.wanmei.com/cloud-evil",
            "https://yh.wanmei.com:443/cloud/",
            "https://yh.wanmei.com/cloud/?token=secret",
        ):
            self.assertFalse(web.is_cloud_url(value))


class QueueParseTests(unittest.TestCase):
    def test_queue_fields_only(self):
        self.assertEqual(
            cloud_cdp.parse_queue("排队中 第 486 / 486 名 预计等待 > 15分钟 退出排队"),
            {"position": 486, "total": 486, "eta": ">15分钟", "vip": False},
        )
        self.assertIsNone(cloud_cdp.parse_queue("排队中")["position"])

    def test_duration(self):
        self.assertEqual(cloud_cdp.format_minutes(662), "11 小时 2 分钟")
        self.assertEqual(cloud_cdp.format_minutes(None), "?")

    def test_stream_hint_is_not_viewport_override(self):
        self.assertEqual(
            (
                cloud_cdp.STREAM_OVERRIDE["screenWidth"],
                cloud_cdp.STREAM_OVERRIDE["screenHeight"],
            ),
            (1280, 720),
        )
        self.assertEqual(
            (cloud_cdp.STREAM_OVERRIDE["width"], cloud_cdp.STREAM_OVERRIDE["height"]),
            (0, 0),
        )


if __name__ == "__main__":
    unittest.main()
