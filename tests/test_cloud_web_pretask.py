"""Web-only 预任务回归：选项、退出码、单实例、停止和真实 Tasker 的离线冒烟。

Tasker 测试使用空白控制器/临时 Pipeline，不启动浏览器，不是云游戏实机验证。
"""

from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
AGENT = ROOT / "agent"
ASSETS = ROOT / "assets"
sys.path.insert(0, str(AGENT))
import cloud_web_pretask as pretask


def definitions():
    return pretask.load_option_defs(ASSETS / pretask.TASKS_FILE)


class OptionTests(unittest.TestCase):
    def test_defaults_are_web_only(self):
        self.assertEqual(pretask.TASKS_FILE, Path("resource/tasks/CloudGameWeb.json"))
        self.assertEqual(
            pretask.build_override(definitions(), {}),
            {
                "CloudWebAutoQueueConfig": {"attach": {"auto_queue": True}},
                "CloudWebLoginTimeoutConfig": {"attach": {"minutes": 10}},
                "CloudWebQueueTimeoutConfig": {"attach": {"minutes": 60}},
                "CloudWebFullscreenConfig": {"attach": {"fullscreen": False}},
            },
        )

    def test_mxu_serialized_values(self):
        raw = json.dumps(
            {
                "CloudWebAutoQueue": "No",
                "CloudWebLoginTimeout": {"minutes": "5"},
                "CloudWebQueueTimeout": {"minutes": "1440"},
                "CloudWebFullscreen": "Yes",
            }
        )
        override = pretask.build_override(definitions(), pretask.parse_options(raw))
        self.assertIs(
            override["CloudWebAutoQueueConfig"]["attach"]["auto_queue"], False
        )
        self.assertEqual(override["CloudWebLoginTimeoutConfig"]["attach"]["minutes"], 5)
        self.assertEqual(
            override["CloudWebQueueTimeoutConfig"]["attach"]["minutes"], 1440
        )
        self.assertIs(
            override["CloudWebFullscreenConfig"]["attach"]["fullscreen"], True
        )

    def test_invalid_values_are_rejected(self):
        for value in (
            {"CloudWebAutoQueue": "Maybe"},
            {"CloudWebAutoQueue": True},
            {"CloudWebLoginTimeout": {"minutes": "0"}},
            {"CloudWebLoginTimeout": {"minutes": "121"}},
            {"CloudWebQueueTimeout": {"minutes": "1441"}},
            {"CloudWebQueueTimeout": "60"},
            {"CloudWebQueueTimeout": {"minutes": "1\nsecret"}},
            {"CloudWebFullscreen": "true"},
            {"Unknown": "secret"},
            {"CloudWebLoginTimeout": {"minutes": "1", "token": "secret"}},
        ):
            with self.subTest(value=value), self.assertRaises(pretask.OptionError):
                pretask.build_override(definitions(), value)

    def test_parse_options(self):
        for raw in (None, " "):
            self.assertEqual(pretask.parse_options(raw), {})
        for raw in ("{", "[]", "null", "3", '"x"'):
            with self.subTest(raw=raw), self.assertRaises(pretask.OptionError):
                pretask.parse_options(raw)

    def test_substitute_preserves_whole_placeholder_type(self):
        self.assertEqual(
            pretask._substitute({"a": "{n}", "b": ["x{n}"]}, {"n": 3}),
            {"a": 3, "b": ["x3"]},
        )

    def test_focus_text_only_printt_starting(self):
        self.assertEqual(
            pretask.focus_text({"Node.Action.Starting": "固定提示"}), "固定提示"
        )
        for value in (
            None,
            {},
            {"Node.Action.Starting": "$key"},
            {"Node.Action.Starting": " "},
            {"Node.Action.Succeeded": "fixed"},
        ):
            self.assertIsNone(pretask.focus_text(value))

    def test_interface_dir_requires_web_tasks(self):
        self.assertEqual(pretask.interface_dir([ROOT / "missing", ASSETS]), ASSETS)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "resource/base/pipeline").mkdir(parents=True)
            (root / "resource/tasks").mkdir()
            (root / "resource/tasks/CloudGame.json").write_text("{}", encoding="utf-8")
            self.assertIsNone(pretask.interface_dir([root]))
            (root / pretask.TASKS_FILE).write_text("{}", encoding="utf-8")
            self.assertEqual(pretask.interface_dir([root]), root)

    def test_no_agent_server_or_custom_registration_import(self):
        for name in ("cloud_web_flow.py", "cloud_web_pretask.py"):
            source = (AGENT / name).read_text(encoding="utf-8")
            self.assertNotRegex(source, r"(?m)^\s*(from|import)\s+maa\.agent")
            self.assertNotRegex(source, r"(?m)^\s*(from|import)\s+custom(?:\.|\s|$)")

    def test_mxu_minimum_version_is_fail_closed_when_known(self):
        for version in ("2.3.1", "v2.8.2", "2.0.0"):
            self.assertEqual(
                pretask.client_version_status(
                    dict(PI_CLIENT_NAME="MXU", PI_CLIENT_VERSION=version)
                ),
                "mxu_version_unsupported",
            )
        for version in ("2.9.0", "v2.9.0", "2.10.1", "3.0.0"):
            self.assertEqual(
                pretask.client_version_status(
                    dict(PI_CLIENT_NAME="MXU", PI_CLIENT_VERSION=version)
                ),
                "supported",
            )
        self.assertEqual(pretask.client_version_status({}), "cli")
        self.assertEqual(
            pretask.client_version_status(dict(PI_CLIENT_NAME="MXU")),
            "mxu_version_unknown",
        )


@unittest.skipUnless(sys.platform == "win32", "Windows named mutex")
class InstanceTests(unittest.TestCase):
    def test_takeover_stops_old_owner_before_new_owner(self):
        key = "web-pretask-test-" + str(time.monotonic_ns())
        ready, saw_stop = threading.Event(), threading.Event()
        errors = []

        def owner():
            guard = pretask.InstanceGuard(key)
            try:
                if not guard.acquire(0):
                    errors.append("acquire")
                ready.set()
                if guard._wait(guard._event, 5) == guard._WAIT_OBJECT_0:
                    saw_stop.set()
                else:
                    errors.append("stop_timeout")
            finally:
                guard.close()

        thread = threading.Thread(target=owner, daemon=True)
        thread.start()
        self.assertTrue(ready.wait(5))
        guard = pretask.InstanceGuard(key)
        try:
            self.assertTrue(guard.acquire(5))
            self.assertTrue(saw_stop.is_set())
            self.assertFalse(guard.stop_requested())
        finally:
            guard.close()
            thread.join(5)
        self.assertEqual(errors, [])
        self.assertFalse(thread.is_alive())

    def test_busy_guard_does_not_release_other_owner(self):
        key = "web-pretask-test-" + str(time.monotonic_ns())
        ready, release = threading.Event(), threading.Event()

        def owner():
            guard = pretask.InstanceGuard(key)
            try:
                guard.acquire(0)
                ready.set()
                release.wait(5)
            finally:
                guard.close()

        thread = threading.Thread(target=owner, daemon=True)
        thread.start()
        self.assertTrue(ready.wait(5))
        guard = pretask.InstanceGuard(key)
        try:
            self.assertFalse(guard.acquire(0.01))
            self.assertFalse(guard.owned)
        finally:
            guard.close()
            release.set()
            thread.join(5)
        guard = pretask.InstanceGuard(key)
        try:
            self.assertTrue(guard.acquire(0))
        finally:
            guard.close()


class BootstrapTests(unittest.TestCase):
    def test_dependencies_rechecked_under_lock(self):
        events = []
        guard = Mock()
        guard.acquire.side_effect = lambda timeout: events.append("acquire") or True
        guard.close.side_effect = lambda: events.append("close")
        with patch.object(pretask.sys, "platform", "win32"), patch.object(
            pretask, "InstanceGuard", return_value=guard
        ), patch.object(
            pretask, "missing_modules", side_effect=lambda: events.append("check") or []
        ), patch.object(
            pretask, "_install_local_dependencies"
        ) as install:
            self.assertTrue(pretask._ensure_dependencies(ROOT / "debug"))
            install.assert_not_called()
        self.assertEqual(events, ["acquire", "check", "check", "close"])

    def test_offline_installer_respects_disabled_pip(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "config").mkdir()
            (root / "config/pip_config.json").write_text(
                '{"enable_pip_install": false}', encoding="utf-8"
            )
            with patch.object(pretask, "ROOT", root), patch.object(
                pretask.subprocess, "run"
            ) as run:
                self.assertFalse(pretask._install_local_dependencies(root / "logs"))
                run.assert_not_called()

    def test_offline_installer_reuses_pinned_requirements(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "deps").mkdir()
            (root / "deps/test.whl").touch()
            (root / "requirements.txt").write_text(
                "maafw==v5.16.1\nwebsockets>=14.0,<17.0\nnumpy\nopencv-python\nloguru\nlibrosa\n",
                encoding="utf-8",
            )
            with patch.object(pretask, "ROOT", root), patch.object(
                pretask.subprocess, "run"
            ) as run:
                run.return_value = SimpleNamespace(returncode=0)
                self.assertTrue(pretask._install_local_dependencies(root / "logs"))
                command = run.call_args.args[0]
                self.assertIn("--no-index", command)
                self.assertIn("maafw==v5.16.1", command)
                self.assertIn("websockets>=14.0,<17.0", command)
                self.assertNotIn("librosa", command)


class RunTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(
            patch.dict(
                os.environ, {"PI_CLIENT_NAME": "MXU", "PI_CLIENT_VERSION": "2.9.0"}
            )
        )
        self.stack.enter_context(patch.object(pretask.sys, "platform", "win32"))
        self.guard = Mock()
        self.guard.acquire.return_value = True
        self.stack.enter_context(
            patch.object(pretask, "InstanceGuard", return_value=self.guard)
        )
        self.stack.enter_context(
            patch.object(pretask, "_profile_key", return_value="test-profile")
        )
        self.invalidate = self.stack.enter_context(
            patch.object(pretask, "_invalidate_existing_handoff")
        )
        self.stack.enter_context(patch.object(pretask.threading, "Thread"))
        self.configure = self.stack.enter_context(
            patch.object(pretask, "configure_framework")
        )
        import utils.i18n as i18n

        self.stack.enter_context(patch.object(i18n, "init"))
        self.flow = SimpleNamespace(
            ACTIONS={}, last_failure_reason=None, cleanup_cloud_web_session=Mock()
        )
        self.load = self.stack.enter_context(
            patch.object(pretask, "load_flow", return_value=self.flow)
        )
        self.run = self.stack.enter_context(
            patch.object(
                pretask, "run_flow", return_value=(pretask.EXIT_OK, "completed")
            )
        )
        self.log = Mock()

    def execute(self, base=ASSETS, args=()):
        return pretask._run(base, list(args), ROOT / "debug", self.log)

    def test_success_retains_ready_marker(self):
        self.assertEqual(self.execute(), (pretask.EXIT_OK, "completed"))
        self.flow.cleanup_cloud_web_session.assert_called_once_with(invalidate=False)
        self.guard.close.assert_called_once()
        self.invalidate.assert_called_once()
        self.assertEqual(os.environ["PI_CLIENT_NAME"], "MXU")

    def test_action_reason_is_propagated_without_private_exception(self):
        self.flow.last_failure_reason = "handoff_geometry"
        self.run.return_value = (pretask.EXIT_FAILED, "flow_failed")
        self.assertEqual(self.execute(), (pretask.EXIT_FAILED, "handoff_geometry"))
        self.flow.cleanup_cloud_web_session.assert_called_once_with(invalidate=True)

    def test_runtime_exception_reports_only_exception_type(self):
        self.run.side_effect = ValueError("secret token")
        self.assertEqual(self.execute(), (pretask.EXIT_FAILED, "unexpected_ValueError"))
        self.assertNotIn("secret token", repr(self.log.mock_calls))
        self.flow.cleanup_cloud_web_session.assert_called_once_with(invalidate=True)
        self.guard.close.assert_called_once()

    def test_invalid_options_revoke_previous_ready_before_return(self):
        events = []
        defs = definitions()
        self.invalidate.side_effect = lambda log: events.append("invalidate")
        with patch.object(
            pretask,
            "load_option_defs",
            side_effect=lambda path: events.append("options") or defs,
        ):
            code, reason = self.execute(args=("{",))
        self.assertEqual((code, reason), (pretask.EXIT_BAD_OPTIONS, "invalid_options"))
        self.assertEqual(events, ["invalidate", "options"])
        self.load.assert_not_called()
        self.guard.close.assert_called_once()

    def test_missing_resource_still_revokes_old_ready(self):
        self.assertEqual(
            self.execute(base=None), (pretask.EXIT_INIT_FAILED, "resource_missing")
        )
        self.invalidate.assert_called_once()
        self.guard.close.assert_called_once()

    def test_unsupported_mxu_is_rejected_before_tasker(self):
        with patch.dict(os.environ, {"PI_CLIENT_VERSION": "2.3.1"}):
            self.assertEqual(
                self.execute(), (pretask.EXIT_INIT_FAILED, "mxu_version_unsupported")
            )
        self.invalidate.assert_called_once()
        self.run.assert_not_called()

    def test_unknown_mxu_warns_without_rejecting_cli(self):
        with patch.dict(os.environ, {"PI_CLIENT_VERSION": "unknown"}):
            self.assertEqual(self.execute(), (pretask.EXIT_OK, "completed"))
        self.log.warning.assert_called()

    def test_busy_does_not_touch_other_flows_browser(self):
        self.guard.acquire.return_value = False
        self.assertEqual(self.execute(), (pretask.EXIT_BUSY, "previous_flow_busy"))
        self.invalidate.assert_not_called()
        self.guard.close.assert_called_once()

    def test_takeover_after_success_revokes_handoff(self):
        def run(bundle, override, actions, state, log):
            state.stop_requested = True
            return pretask.EXIT_OK, "completed"

        self.run.side_effect = run
        self.assertEqual(self.execute(), (pretask.EXIT_FAILED, "taken_over"))
        self.flow.cleanup_cloud_web_session.assert_called_once_with(invalidate=True)

    def test_tasker_stop_failure_still_releases_guard(self):
        def run(bundle, override, actions, state, log):
            state.tasker = Mock()
            state.tasker.post_stop.side_effect = RuntimeError("secret")
            return pretask.EXIT_OK, "completed"

        self.run.side_effect = run
        self.assertEqual(self.execute(), (pretask.EXIT_FAILED, "tasker_cleanup_failed"))
        self.flow.cleanup_cloud_web_session.assert_called_once_with(invalidate=True)
        self.guard.close.assert_called_once()


@unittest.skipIf(pretask.missing_modules(), "MaaFramework runtime unavailable")
class TaskerSmokeTests(unittest.TestCase):
    def test_real_inprocess_tasker_success_failure_and_stop_without_browser(self):
        script = textwrap.dedent(r"""
            import json, os, sys, threading, time
            from pathlib import Path
            from types import SimpleNamespace
            for path in reversed(json.loads(sys.argv[2])):
                if path:
                    sys.path.insert(0, path)
            sys.path.insert(0, sys.argv[1])
            os.environ['PI_CLIENT_NAME'] = 'MXU'
            import cloud_web_pretask as host
            from maa.custom_action import CustomAction
            from maa.library import Library
            root = Path.cwd()
            (root / 'logs').mkdir()
            host.configure_framework(root / 'logs')
            host.load_flow()
            assert not Library.is_agent_server()
            assert 'maa.agent' not in sys.modules
            (root / 'bundle/pipeline').mkdir(parents=True)
            (root / 'bundle/pipeline/main.json').write_text(json.dumps({
                'Entry': {'action': {'type': 'Custom', 'param': {'custom_action': 'probe'}},
                          'rate_limit': 0, 'pre_delay': 0, 'post_delay': 0},
                'Config': {'enabled': False, 'attach': {'minutes': 1}}
            }), encoding='utf-8')
            results = []
            for mode in ('ok', 'fail', 'stop'):
                seen, messages = [], []
                ready = threading.Event()
                state = SimpleNamespace(tasker=None, stop_requested=False, done=False, lock=threading.Lock())
                class Probe(CustomAction):
                    def run(self, context, argv):
                        seen.append(context.get_node_data('Config')['attach']['minutes'])
                        context.run_action('_Focus', pipeline_override={'_Focus': {
                            'action': 'DoNothing', 'focus': {'Node.Action.Starting': 'fixed-test-message'},
                            'pre_delay': 0, 'post_delay': 0}})
                        ready.set()
                        if mode == 'stop':
                            deadline = time.monotonic() + 5
                            while not context.tasker.stopping and time.monotonic() < deadline:
                                time.sleep(0.01)
                        return CustomAction.RunResult(success=mode == 'ok')
                def stop():
                    if ready.wait(5):
                        with state.lock:
                            state.stop_requested = True
                            state.tasker.post_stop()
                worker = threading.Thread(target=stop) if mode == 'stop' else None
                if worker:
                    worker.start()
                code, reason = host.run_flow(root / 'bundle', {'Config': {'attach': {'minutes': 7}}},
                    {'probe': Probe}, state, lambda fmt, *args: messages.append(fmt % args), entry='Entry')
                if worker:
                    worker.join(5)
                results.append(dict(code=code, reason=reason, seen=seen, messages=messages))
                state.tasker.post_stop().wait()
                state.tasker.clear_context_sinks()
                state.tasker = None
            print(json.dumps(dict(results=results, version=Library.version())))
        """)
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(
                [sys.executable, "-c", script, str(AGENT), json.dumps(sys.path)],
                cwd=directory,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=45,
                check=False,
            )
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        report = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(
            [item["code"] for item in report["results"]],
            [pretask.EXIT_OK, pretask.EXIT_FAILED, pretask.EXIT_FAILED],
        )
        self.assertEqual(report["results"][2]["reason"], "taken_over")
        for item in report["results"]:
            self.assertEqual(item["seen"], [7])
            self.assertTrue(
                any("fixed-test-message" in message for message in item["messages"])
            )


if __name__ == "__main__":
    unittest.main()
