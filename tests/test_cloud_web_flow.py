"""网页流程的模拟状态机回归；不启动浏览器，不代表 Win32/云游戏实机成功。"""

import ast
from contextlib import ExitStack
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
AGENT = ROOT / "agent"
sys.path.insert(0, str(AGENT))
import cloud_web_flow as flow


def page(**overrides):
    result = dict(
        href_ok=True,
        ready="complete",
        logged_in=True,
        logged_out=False,
        free_min=30,
        paid_min=0,
        home=True,
        game=False,
        loading=False,
        start=[10, 10, 40, 20],
        gift=None,
        pops=[],
        video=None,
        events=[],
    )
    result.update(overrides)
    return result


def game(**overrides):
    return page(
        home=False,
        game=True,
        start=None,
        video=dict(w=1280, h=720, rs=2, paused=False, content=[0, 0, 1280, 720]),
        **overrides
    )


class Clock:
    def __init__(self):
        self.now = 100.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += max(seconds, 0.001)


class FlowTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.clock = Clock()
        self.stack.enter_context(
            patch.object(flow.time, "monotonic", self.clock.monotonic)
        )
        self.stack.enter_context(patch.object(flow.time, "sleep", self.clock.sleep))
        self.log = self.stack.enter_context(patch.object(flow, "logger"))
        self.printt = self.stack.enter_context(patch.object(flow, "PrintT"))
        self.invalidate = self.stack.enter_context(
            patch.object(flow, "invalidate_handoff")
        )
        self.prepare = self.stack.enter_context(patch.object(flow, "prepare_handoff"))
        self.stack.enter_context(
            patch.object(flow, "controller_name", return_value=flow.CONTROLLER)
        )
        self.session = Mock()
        self.session.state.return_value = page()
        self.session.capture.return_value = object()
        self.session.frame_to_css.side_effect = lambda content, point: point
        self.connect = self.stack.enter_context(
            patch.object(flow.CloudSession, "connect", return_value=self.session)
        )
        self.start = self.stack.enter_context(
            patch.object(
                flow, "start_browser", return_value=SimpleNamespace(launched=False)
            )
        )
        self.context = Mock()
        self.context.tasker = SimpleNamespace(stopping=False)
        self.context.get_node_data.return_value = {}
        self.context.override_next.return_value = True
        self.context.run_recognition.return_value = None
        self.argv = SimpleNamespace(
            node_name="TestNode", task_detail=SimpleNamespace(task_id=7)
        )
        flow._web = None
        flow._handoff_prepared = False
        flow.last_failure_reason = None
        self.addCleanup(self.reset_globals)

    @staticmethod
    def reset_globals():
        flow._web = None
        flow._handoff_prepared = False
        flow.last_failure_reason = None

    def web(self, **overrides):
        args = dict(
            task_id=7,
            auto_queue=True,
            login_timeout=60,
            queue_timeout=600,
            fullscreen=False,
            session=self.session,
            started_at=self.clock.now,
        )
        args.update(overrides)
        flow._web = flow._Web(**args)
        return flow._web

    def run_action(self, action, node=None):
        if node:
            self.argv.node_name = node
        return action().run(self.context, self.argv).success

    def test_reset_invalidates_before_installing_hooks(self):
        events = []
        self.invalidate.side_effect = lambda session: events.append("invalidate")
        self.session.install_hooks.side_effect = lambda: events.append("hooks")
        self.assertTrue(self.run_action(flow.CloudWebReset))
        self.assertEqual(events, ["invalidate", "hooks"])
        self.assertIs(flow._web.session, self.session)
        self.session.reload.assert_not_called()

    def test_reset_hook_error_closes_previously_local_session(self):
        self.session.install_hooks.side_effect = flow.WebClientError("script_failed")
        self.assertFalse(self.run_action(flow.CloudWebReset))
        self.assertIsNone(flow._web)
        self.session.close.assert_called_once()
        self.session.release_inputs.assert_called_once()
        self.assertEqual(self.invalidate.call_count, 2)

    def test_reset_invalidation_error_still_closes_owned_session(self):
        self.invalidate.side_effect = flow.WebClientError("script_failed")
        self.assertFalse(self.run_action(flow.CloudWebReset))
        self.session.install_hooks.assert_not_called()
        self.session.close.assert_called_once()

    def test_reset_page_timeout_does_not_refresh(self):
        self.session.state.return_value = page(
            ready="loading", logged_in=False, logged_out=False
        )
        self.assertFalse(self.run_action(flow.CloudWebReset))
        self.assertEqual(flow.last_failure_reason, "page_load_timeout")
        self.assertLess(self.clock.now, 131)
        self.session.reload.assert_not_called()
        self.session.close.assert_called_once()

    def test_boolean_minutes_is_invalid(self):
        self.context.get_node_data.side_effect = lambda name: (
            {"attach": {"minutes": True}} if "Timeout" in name else {}
        )
        self.assertFalse(self.run_action(flow.CloudWebReset))
        self.start.assert_not_called()
        self.connect.assert_not_called()
        self.assertEqual(flow.last_failure_reason, "invalid_minutes")

    def test_nonfinite_minutes_is_invalid(self):
        for value in (float("inf"), float("nan"), 0, 121):
            with self.subTest(value=value):
                self.context.get_node_data.return_value = {"attach": {"minutes": value}}
                with self.assertRaises(flow._WebError):
                    flow._minutes(self.context, "Login", 10, 120)

    def test_wrong_controller_never_opens_browser(self):
        with patch.object(flow, "controller_name", return_value="Win32"):
            self.assertFalse(self.run_action(flow.CloudWebReset))
        self.start.assert_not_called()

    def test_login_manual_routes_to_stream_wait_not_finish(self):
        self.web(auto_queue=False)
        self.assertTrue(self.run_action(flow.CloudWebLogin, "CloudWebLogin"))
        self.context.override_next.assert_called_once_with(
            "CloudWebLogin", ["CloudWebQueue"]
        )
        self.prepare.assert_not_called()
        self.session.click_rect.assert_not_called()
        self.printt.assert_any_call(self.context, "cloud_web.manual_waiting")

    def test_login_manual_enter_during_login_is_detected(self):
        self.web(auto_queue=False)
        self.session.state.side_effect = [
            page(logged_in=False, logged_out=True),
            game(),
        ]
        self.assertTrue(self.run_action(flow.CloudWebLogin, "CloudWebLogin"))
        self.context.override_next.assert_called_with(
            "CloudWebLogin", ["CloudWebQueue"]
        )

    def test_login_timeout_is_bounded_and_closes_session(self):
        self.web(login_timeout=1)
        self.session.state.return_value = page(logged_in=False, logged_out=True)
        self.assertFalse(self.run_action(flow.CloudWebLogin))
        self.assertEqual(flow.last_failure_reason, "login_deadline")
        self.assertLess(self.clock.now, 102)
        self.session.close.assert_called_once()

    def test_manual_queue_waits_for_actual_stream(self):
        self.web(auto_queue=False)
        self.session.state.side_effect = lambda: (
            game() if self.clock.now >= 101 else page()
        )
        self.assertTrue(self.run_action(flow.CloudWebQueue, "CloudWebQueue"))
        self.assertGreaterEqual(self.clock.now, 101)
        self.context.override_next.assert_called_with(
            "CloudWebQueue", ["CloudWebWorld"]
        )
        self.session.click_rect.assert_not_called()
        self.prepare.assert_not_called()

    def test_manual_timeout_never_hands_off_or_clicks(self):
        self.web(auto_queue=False, queue_timeout=2)
        self.assertFalse(self.run_action(flow.CloudWebQueue))
        self.assertEqual(flow.last_failure_reason, "manual_deadline")
        self.prepare.assert_not_called()
        self.session.click_rect.assert_not_called()
        self.assertLess(self.clock.now, 103)

    def test_unknown_queue_state_has_short_bounded_transition_wait(self):
        self.web(queue_timeout=3600)
        self.session.state.return_value = page(home=False, start=None)
        self.assertFalse(self.run_action(flow.CloudWebQueue))
        self.assertEqual(flow.last_failure_reason, "queue_state_missing")
        self.assertLess(self.clock.now, 131)

    def test_queue_total_deadline_also_covers_unknown_state(self):
        self.web(queue_timeout=2)
        self.session.state.return_value = page(home=False, start=None)
        self.assertFalse(self.run_action(flow.CloudWebQueue))
        self.assertEqual(flow.last_failure_reason, "queue_deadline")
        self.assertLess(self.clock.now, 103)

    def test_returned_home_is_failure_not_lobby_retry(self):
        self.web()
        self.assertFalse(self.run_action(flow.CloudWebQueue))
        self.assertEqual(flow.last_failure_reason, "returned_home")
        self.context.override_next.assert_not_called()
        self.session.click_rect.assert_not_called()

    def test_auto_queue_timeout_clicks_exit_once(self):
        self.web(queue_timeout=1)
        self.session.state.return_value = page(
            pops=[
                dict(
                    kind="queue",
                    text="排在第 3 / 20 名 预计等待 2 分钟",
                    btns=[dict(x="退出排队", r=[1, 2, 3, 4])],
                )
            ]
        )
        self.assertFalse(self.run_action(flow.CloudWebQueue))
        self.session.click_rect.assert_called_once_with([1, 2, 3, 4])
        self.assertEqual(flow.last_failure_reason, "queue_deadline")

    def test_manual_queue_timeout_does_not_click_exit(self):
        self.web(auto_queue=False, queue_timeout=1)
        self.session.state.return_value = page(
            pops=[
                dict(
                    kind="queue",
                    text="排在第 3 / 20 名",
                    btns=[dict(x="退出排队", r=[1, 2, 3, 4])],
                )
            ]
        )
        self.assertFalse(self.run_action(flow.CloudWebQueue))
        self.session.click_rect.assert_not_called()

    def test_first_frame_timeout_has_no_requeue(self):
        self.web()
        self.session.state.return_value = game(loading=True)
        self.assertFalse(self.run_action(flow.CloudWebQueue))
        self.assertEqual(flow.last_failure_reason, "first_frame_timeout")
        self.context.override_next.assert_not_called()
        self.assertLess(self.clock.now, 281)

    def test_paused_video_is_not_stream_ready(self):
        self.web(queue_timeout=1)
        snapshot = game()
        snapshot["video"]["paused"] = True
        self.session.state.return_value = snapshot
        self.assertFalse(self.run_action(flow.CloudWebQueue))
        self.context.override_next.assert_not_called()

    def test_total_flow_deadline_is_effective(self):
        web = self.web()
        web.started_at = self.clock.now - 99999
        self.assertFalse(self.run_action(flow.CloudWebQueue))
        self.assertEqual(flow.last_failure_reason, "flow_deadline")
        self.session.state.assert_not_called()

    def test_world_requires_two_stable_hits_and_restores_finish_route(self):
        web = self.web()
        self.session.state.return_value = game()
        self.context.run_recognition.side_effect = lambda node, frame: (
            SimpleNamespace(hit=True) if node == "CloudWebWorldReady" else None
        )
        self.assertTrue(self.run_action(flow.CloudWebWorld, "CloudWebWorld"))
        self.assertTrue(web.world_verified)
        self.context.override_next.assert_called_with(
            "CloudWebWorld", ["CloudWebStartDone"]
        )
        self.assertGreaterEqual(self.clock.now, 100.6)

    def test_world_stream_loss_does_not_route_back_to_lobby(self):
        self.web()
        self.assertFalse(self.run_action(flow.CloudWebWorld))
        self.assertEqual(flow.last_failure_reason, "world_stream_lost")
        self.context.override_next.assert_not_called()

    def test_world_action_is_not_blindly_repeated(self):
        self.web()
        self.session.state.return_value = game()
        self.context.run_recognition.side_effect = lambda node, frame: (
            SimpleNamespace(hit=True, box=[10, 20, 30, 40])
            if node == "CloudWebWorldLoginEnter"
            else None
        )
        self.context.get_node_data.return_value = {
            "attach": {"web_action": "click", "report": "action"}
        }
        self.assertFalse(self.run_action(flow.CloudWebWorld))
        self.session.click.assert_called_once_with(25, 40)
        self.assertEqual(flow.last_failure_reason, "world_action_unchanged")
        self.assertLess(self.clock.now, 116)

    def test_world_unknown_state_times_out(self):
        self.web()
        self.session.state.return_value = game()
        self.assertFalse(self.run_action(flow.CloudWebWorld))
        self.assertEqual(flow.last_failure_reason, "world_deadline")
        self.assertLess(self.clock.now, 401)

    def test_finish_cannot_bypass_world_recognition(self):
        self.web()
        self.assertFalse(self.run_action(flow.CloudWebFinish))
        self.assertEqual(flow.last_failure_reason, "world_not_verified")
        self.prepare.assert_not_called()

    def test_finish_prepares_handoff_before_success_and_preserves_ready(self):
        self.web(world_verified=True)
        self.assertTrue(self.run_action(flow.CloudWebFinish))
        self.prepare.assert_called_once_with(self.context, self.session)
        self.invalidate.assert_not_called()
        self.session.release_inputs.assert_called_once()
        self.session.close.assert_called_once()
        self.assertTrue(flow._handoff_prepared)

    def test_failed_handoff_clears_ready_and_reports_reason(self):
        self.web(world_verified=True)
        self.prepare.side_effect = flow.WebClientError("handoff_geometry")
        self.assertFalse(self.run_action(flow.CloudWebFinish))
        self.invalidate.assert_called_once_with(self.session)
        self.assertEqual(flow.last_failure_reason, "handoff_geometry")

    def test_stop_immediately_after_prepare_revokes_ready(self):
        self.web(world_verified=True)
        self.prepare.side_effect = lambda *args: setattr(
            self.context.tasker, "stopping", True
        )
        self.assertFalse(self.run_action(flow.CloudWebFinish))
        self.invalidate.assert_called_once_with(self.session)
        self.assertFalse(flow._handoff_prepared)

    def test_stop_after_finish_closed_cdp_reconnects_to_revoke(self):
        self.web(world_verified=True)
        self.session.release_inputs.side_effect = lambda: setattr(
            self.context.tasker, "stopping", True
        )
        self.assertFalse(self.run_action(flow.CloudWebFinish))
        self.connect.assert_called_once()
        self.invalidate.assert_called_once_with(self.session)

    def test_cleanup_attempts_close_even_if_release_fails(self):
        self.web()
        self.session.release_inputs.side_effect = RuntimeError("private text")
        flow.cleanup_cloud_web_session()
        self.session.close.assert_called_once()
        self.invalidate.assert_called_once_with(self.session)

    def test_input_checks_stop_before_and_after_dispatch(self):
        web = self.web()
        self.context.tasker.stopping = True
        with self.assertRaises(flow._WebError):
            flow._input(self.context, web, "key", "Escape")
        self.session.key.assert_not_called()
        self.context.tasker.stopping = False
        self.session.key.side_effect = lambda key: setattr(
            self.context.tasker, "stopping", True
        )
        with self.assertRaises(flow._WebError):
            flow._input(self.context, web, "key", "Escape")
        self.session.key.assert_called_once_with("Escape")

    def test_remind_failure_never_clicks_or_logs_page_text(self):
        web = self.web()
        secret = "网络异常 account=user123 token=private"
        with self.assertRaises(flow._WebError) as caught:
            flow._handle_popup(
                self.context,
                web,
                dict(
                    kind="remind", text=secret, btns=[dict(x="确定", r=[0, 0, 10, 10])]
                ),
            )
        self.assertEqual(caught.exception.reason, "remind_service_error")
        self.assertNotIn(secret, repr(caught.exception.args_))
        self.session.click_rect.assert_not_called()

    def test_paid_nodes_are_never_selected_or_confirmed(self):
        web = self.web()
        for chosen in (True, False):
            with self.subTest(chosen=chosen), self.assertRaises(flow._WebError):
                flow._handle_popup(
                    self.context,
                    web,
                    dict(
                        kind="nodelist",
                        rows=[dict(on=chosen, t="VIP优先线路", r=[0, 0, 10, 10])],
                        btns=[],
                    ),
                )
        self.session.click_rect.assert_not_called()

    def test_safe_node_and_confirm_are_clicked_once_each(self):
        web = self.web()
        pop = dict(
            kind="nodelist",
            rows=[dict(on=False, t="推荐线路", r=[1, 2, 3, 4])],
            btns=[dict(x="确定", r=[5, 6, 7, 8])],
        )
        flow._handle_popup(self.context, web, pop)
        flow._handle_popup(self.context, web, pop)
        pop["rows"][0]["on"] = True
        flow._handle_popup(self.context, web, pop)
        flow._handle_popup(self.context, web, pop)
        self.assertEqual(self.session.click_rect.call_count, 2)

    def test_lobby_start_button_clicked_once_until_timeout(self):
        self.web()
        self.assertFalse(self.run_action(flow.CloudWebLobby))
        self.session.click_rect.assert_called_once_with([10, 10, 40, 20])
        self.assertEqual(flow.last_failure_reason, "lobby_deadline")

    def test_unknown_popup_fails_closed(self):
        web = self.web()
        with self.assertRaises(flow._WebError) as caught:
            flow._handle_popup(
                self.context,
                web,
                dict(kind="new-payment", btns=[dict(x="确定", r=[0, 0, 10, 10])]),
            )
        self.assertEqual(caught.exception.reason, "unknown_popup")
        self.session.click_rect.assert_not_called()

    def test_events_only_keep_allowlisted_integer_fields(self):
        web = self.web()
        self.session.state.return_value = page(
            events=[
                dict(k="connect", s=3, code=6043, account="secret"),
                dict(k="unknown", code=1),
                dict(k="start_fail", code="secret"),
            ]
        )
        flow._state(self.context, web)
        self.assertEqual(
            web.events, [dict(k="connect", s=3, code=6043), dict(k="start_fail")]
        )

    def test_non_whitelisted_page_stops_before_input(self):
        self.web()
        self.session.state.return_value = page(href_ok=False)
        self.assertFalse(self.run_action(flow.CloudWebLobby))
        self.assertEqual(flow.last_failure_reason, "unsafe_target")
        self.session.click_rect.assert_not_called()


class MainResolutionTests(unittest.TestCase):
    def resolution_function(self):
        tree = ast.parse((AGENT / "main.py").read_text(encoding="utf-8"))
        function = next(
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "_check_game_resolution"
        )
        namespace = {
            "screen": Mock(BASELINE_WIDTH=1280, BASELINE_HEIGHT=720),
            "logger": Mock(),
        }
        exec(
            compile(
                ast.Module(body=[function], type_ignores=[]),
                str(AGENT / "main.py"),
                "exec",
            ),
            namespace,
        )
        return namespace

    def test_web_sets_baseline_without_local_game_lookup(self):
        import utils.pienv as pienv

        namespace = self.resolution_function()
        with patch.object(
            pienv, "controller_name", return_value="CloudGame-Web"
        ), patch.dict(sys.modules, {"utils.win32_process": None}):
            namespace["_check_game_resolution"]()
        namespace["screen"].update_screen_size.assert_called_once_with(1280, 720)

    def test_existing_pc_path_remains_unchanged(self):
        import utils.pienv as pienv

        namespace = self.resolution_function()
        namespace["screen"].scaling_factors.return_value = (1, 1)
        win32 = SimpleNamespace(
            find_window_by_process=Mock(return_value=123),
            get_client_size=Mock(return_value=(1280, 720)),
        )
        with patch.object(pienv, "controller_name", return_value="Win32"), patch.dict(
            sys.modules, {"utils.win32_process": win32}
        ):
            namespace["_check_game_resolution"]()
        win32.find_window_by_process.assert_called_once_with("HTGame.exe")
        namespace["screen"].update_screen_size.assert_called_once_with(1280, 720)


if __name__ == "__main__":
    unittest.main()
