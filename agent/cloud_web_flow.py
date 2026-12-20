"""云异环网页预任务流程；不导入 maa.agent，不注册到普通任务的 custom 包。

大厅与串流阶段只使用专用浏览器的 CDP；大世界稳定后仍须通过真实 Win32
截图、客户区与视频区域校验，才允许 MXU 连接就绪窗口。不会购买、充值或开通优先队列。
"""

import math
import time
from dataclasses import dataclass, field
from functools import wraps
from uuid import uuid4

from maa.context import Context
from maa.custom_action import CustomAction

from cloud_web_start import WebClientError, safe_reason, start_browser
from utils.cloud_cdp import CloudSession, format_minutes, parse_queue
from utils.cloud_web_handoff import invalidate_handoff, prepare_handoff
from utils.logger import logger
from utils.maafocus import PrintT
from utils.pienv import controller_name

CONTROLLER = "CloudGame-Web"
WORLD_NODES = (
    "CloudWebWorldReady",
    "CloudWebWorldLoginEnter",
    "CloudWebWorldAnnouncement",
    "CloudWebWorldMonthlyPass",
    "CloudWebWorldClickBlank",
    "CloudWebWorldCloseButton",
    "CloudWebWorldLoading",
)
_CLOSE_KINDS = frozenset(
    (
        "setting",
        "page-setting",
        "rule",
        "record",
        "gift",
        "mall",
        "jump-payment",
        "exitsetting",
    )
)
_PAID_WORDS = ("VIP", "vip", "付费", "充值", "优先", "开通", "购买", "会员")
_EVENT_KINDS = frozenset(
    ("connect", "first_frame", "start_fail", "remote_exit", "decode_fail", "extra")
)


@dataclass
class _Web:
    task_id: int
    auto_queue: bool
    login_timeout: float
    queue_timeout: float
    fullscreen: bool
    session: CloudSession | None = None
    queue_deadline: float | None = None
    last_queue: tuple = ()
    last_queue_log: float = -math.inf
    events: list = field(default_factory=list)
    phase_states: dict = field(default_factory=dict)
    clicked: set = field(default_factory=set)
    world_verified: bool = False
    started_at: float = field(default_factory=time.monotonic)
    run_id: str = field(default_factory=lambda: uuid4().hex[:10])

    @property
    def deadline(self):
        # 浏览器、页面、登录、大厅、排队/手动等待、大世界、交接均有预算；不能重进节点续期。
        return (
            self.started_at
            + 90
            + 30
            + self.login_timeout
            + 60
            + self.queue_timeout
            + 300
            + 60
        )


_web: _Web | None = None
_handoff_prepared = False
last_failure_reason: str | None = None


class _WebError(Exception):
    def __init__(self, key, reason, *args):
        super().__init__(reason)
        self.key, self.reason, self.args_ = key, reason, args


def _phase(web, phase, status):
    if web.phase_states.get(phase) != status:
        logger.info(
            "云异环网页状态变化 | phase=%s | from=%s | to=%s | run_id=%s",
            phase,
            web.phase_states.get(phase, "initial"),
            status,
            web.run_id,
        )
        web.phase_states[phase] = status


def _guard(run):
    @wraps(run)
    def wrapper(self, context, argv):
        global last_failure_reason
        started, action = time.monotonic(), type(self).__name__
        success, reason = False, "returned_false"
        logger.info("云异环网页操作开始 | action=%s", action)
        try:
            _check_stop(context)
            result = bool(run(self, context, argv))
            _check_stop(context)
            success = result
            reason = "completed" if success else reason
        except _WebError as exc:
            reason = exc.reason
            if not context.tasker.stopping:
                PrintT(context, exc.key, *exc.args_)
        except WebClientError as exc:
            reason = safe_reason(exc)
            if not context.tasker.stopping:
                PrintT(context, "cloud_web.browser_failed", reason)
        except Exception as exc:
            # 不输出异常正文、DOM、URL 参数或账户信息。
            reason = "unexpected_" + type(exc).__name__
            if not context.tasker.stopping:
                PrintT(context, "cloud_web.failed")
        finally:
            (logger.info if success else logger.error)(
                "云异环网页操作结束 | action=%s | result=%s | reason=%s | elapsed=%.3fs",
                action,
                "succeeded" if success else "failed",
                reason,
                time.monotonic() - started,
            )
            if not success:
                last_failure_reason = reason
                cleanup_cloud_web_session()
        return CustomAction.RunResult(success=success)

    return wrapper


def _check_stop(context):
    if context.tasker.stopping:
        raise _WebError("cloud_web.stopped", "task_stopping")
    if _web is not None and time.monotonic() >= _web.deadline:
        raise _WebError("cloud_web.flow_timeout", "flow_deadline")


def _sleep(context, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        _check_stop(context)
        time.sleep(min(0.1, max(0.0, end - time.monotonic())))


def _require():
    if _web is None or _web.session is None:
        raise _WebError("cloud_web.failed", "session_missing")
    return _web


def _attach(context, node, key, default):
    return ((context.get_node_data(node) or {}).get("attach") or {}).get(key, default)


def _minutes(context, node, default, maximum):
    value = _attach(context, node, "minutes", default)
    if isinstance(value, bool):
        raise _WebError("cloud_web.invalid_config", "invalid_minutes")
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise _WebError("cloud_web.invalid_config", "invalid_minutes") from None
    if not math.isfinite(value) or not 1 <= value <= maximum:
        raise _WebError("cloud_web.invalid_config", "minutes_out_of_range")
    return value


def _state(context, web):
    _check_stop(context)
    page = web.session.state()
    _check_stop(context)
    if not page.get("href_ok"):
        raise WebClientError("unsafe_target")
    # SDK 的任意文本/对象不进入日志；只保留已知事件名及整数代码。
    for event in page.get("events", ()):
        if not isinstance(event, dict) or event.get("k") not in _EVENT_KINDS:
            continue
        safe = {"k": event["k"]}
        for key in ("s", "code"):
            if type(event.get(key)) is int:
                safe[key] = event[key]
        web.events.append(safe)
    web.events[:] = web.events[-100:]
    return page


def _input(context, web, method, *args):
    _check_stop(context)
    result = getattr(web.session, method)(*args)
    _check_stop(context)
    return result


def _button(pop, *labels):
    return next(
        (button for button in pop.get("btns", ()) if button.get("x") in labels), None
    )


def _click_once(context, web, token, rect):
    if token in web.clicked:
        return False
    # 派发抛错也不得再次点击同一操作；失败交给 guard 清理。
    web.clicked.add(token)
    _input(context, web, "click_rect", rect)
    return True


def _classify_remind(text):
    if "剩余时长不足" in text or "前往充值" in text:
        return "no_duration"
    if "不满足云游戏运行要求" in text:
        return "env_unsupported"
    if any(
        word in text
        for word in ("网络", "异常", "失败", "退出", "无启动参数", "稍候重试")
    ):
        return "service_error"
    return "unknown"


def _handle_popup(context, web, pop):
    """只处理已识别的安全控件。每个按钮一次；服务错误不刷新、不回大厅重排。"""
    kind = pop.get("kind")
    if kind == "queue":
        return "queue"
    if kind == "nodelist":
        rows = pop.get("rows", ())
        chosen = [row for row in rows if row.get("on")]
        if any(any(word in row.get("t", "") for word in _PAID_WORDS) for row in chosen):
            raise _WebError(
                "cloud_web.page_notice", "paid_node_selected", "paid_node_selected"
            )
        if not chosen:
            usable = [
                row
                for row in rows
                if "维护" not in row.get("t", "")
                and not any(word in row.get("t", "") for word in _PAID_WORDS)
            ]
            row = next(
                (item for item in usable if "推荐" in item.get("t", "")),
                usable[0] if usable else None,
            )
            if row is None:
                raise _WebError("cloud_web.node_missing", "no_usable_node")
            if _click_once(context, web, "node_row", row["r"]):
                PrintT(context, "cloud_web.node_selected", "recommended")
            return "waiting"
        confirm = _button(pop, "确定")
        if confirm:
            _click_once(context, web, "node_ok", confirm["r"])
        return "waiting"
    if kind in ("consume-duration", "enter-game"):
        confirm = (
            _button(pop, "确定")
            if kind == "consume-duration"
            else _button(pop, "确定", "继续", "进入游戏")
        )
        if confirm and _click_once(context, web, kind, confirm["r"]):
            PrintT(
                context,
                (
                    "cloud_web.duration_confirmed"
                    if kind == "consume-duration"
                    else "cloud_web.browser_warning"
                ),
            )
        return "waiting"
    if kind == "remind":
        category = _classify_remind(pop.get("text", ""))
        if category in ("no_duration", "env_unsupported"):
            raise _WebError("cloud_web." + category, "remind_" + category)
        raise _WebError("cloud_web.page_notice", "remind_" + category, category)
    if kind in _CLOSE_KINDS:
        close = next(
            (
                button
                for button in pop.get("btns", ())
                if "close" in button.get("c", "") or button.get("x") in ("关闭", "取消")
            ),
            None,
        )
        if close:
            if _click_once(context, web, "close_" + kind, close["r"]):
                PrintT(context, "cloud_web.popup_closed", kind)
            return "waiting"
    raise _WebError("cloud_web.unknown_popup", "unknown_popup")


def cleanup_cloud_web_session(invalidate=True):
    """失败默认撤销就绪；正常完成仅断开 CDP，浏览器与云端会话均保留。"""
    global _web, _handoff_prepared
    web, _web = _web, None
    session = web.session if web is not None else None
    # Finish 后紧邻接管/停止时，Tasker 最终结果仍可能失败；撤销本进程刚发布的就绪标题。
    if session is None and invalidate and _handoff_prepared:
        try:
            session = CloudSession.connect()
        except Exception:
            logger.warning("无法撤销网页就绪状态 | reason=handoff_reconnect_failed")
    if session is None:
        return
    try:
        if invalidate:
            try:
                invalidate_handoff(session)
                _handoff_prepared = False
            except Exception:
                logger.warning(
                    "无法撤销网页就绪状态 | reason=handoff_invalidate_failed"
                )
        try:
            session.release_inputs()
        except Exception:
            logger.warning("释放网页输入失败 | reason=input_release_failed")
        try:
            session.pointer_lock(False)
        except Exception:
            pass
    finally:
        session.close()


class CloudWebReset(CustomAction):
    @_guard
    def run(self, context: Context, argv: CustomAction.RunArg):
        global _web, last_failure_reason
        cleanup_cloud_web_session()
        last_failure_reason = None
        if controller_name() != CONTROLLER:
            raise _WebError("cloud_web.wrong_controller", "wrong_controller")
        auto = _attach(context, "CloudWebAutoQueueConfig", "auto_queue", True)
        full = _attach(context, "CloudWebFullscreenConfig", "fullscreen", False)
        if not isinstance(auto, bool) or not isinstance(full, bool):
            raise _WebError("cloud_web.invalid_config", "invalid_switch")
        web = _Web(
            task_id=argv.task_detail.task_id,
            auto_queue=auto,
            login_timeout=_minutes(context, "CloudWebLoginTimeoutConfig", 10, 120) * 60,
            queue_timeout=_minutes(context, "CloudWebQueueTimeoutConfig", 60, 1440)
            * 60,
            fullscreen=full,
        )
        _web = web  # 在 connect/hooks/页面等待前取得所有权，异常也能关闭局部 session。
        logger.info(
            "云异环网页配置 | auto_queue=%s | login_timeout_min=%.0f | queue_timeout_min=%.0f | fullscreen=%s",
            auto,
            web.login_timeout / 60,
            web.queue_timeout / 60,
            full,
        )
        PrintT(context, "cloud_web.browser_starting")
        state = start_browser(
            timeout=90,
            stopped=lambda: context.tasker.stopping or time.monotonic() >= web.deadline,
        )
        _check_stop(context)
        PrintT(
            context,
            (
                "cloud_web.browser_launched"
                if state.launched
                else "cloud_web.browser_reused"
            ),
        )
        web.session = CloudSession.connect()
        invalidate_handoff(web.session)
        _check_stop(context)
        web.session.install_hooks()
        web.session.set_stream_override()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            page = _state(context, web)
            if page.get("ready") == "complete" and (
                page.get("logged_in") or page.get("logged_out") or page.get("game")
            ):
                _phase(web, "page", "loaded")
                return True
            _sleep(context, 0.5)
        raise _WebError("cloud_web.page_timeout", "page_load_timeout")


class CloudWebLogin(CustomAction):
    @_guard
    def run(self, context: Context, argv: CustomAction.RunArg):
        web = _require()
        page = _state(context, web)
        if page.get("game"):
            PrintT(context, "cloud_web.already_in_game")
            return context.override_next(argv.node_name, ["CloudWebQueue"])
        if not page.get("logged_in"):
            _phase(web, "login", "required")
            PrintT(context, "cloud_web.login_required", round(web.login_timeout / 60))
            web.session.window_state("normal")
            web.session.bring_to_front()
            deadline = time.monotonic() + web.login_timeout
            while not page.get("logged_in") and not page.get("game"):
                if time.monotonic() >= deadline:
                    raise _WebError(
                        "cloud_web.login_timeout",
                        "login_deadline",
                        round(web.login_timeout / 60),
                    )
                _sleep(context, 0.5)
                page = _state(context, web)
            PrintT(context, "cloud_web.login_detected")
        if page.get("game"):
            return context.override_next(argv.node_name, ["CloudWebQueue"])
        _phase(web, "login", "logged_in")
        PrintT(context, "cloud_web.duration_checking")
        duration_deadline = time.monotonic() + 5
        while (
            page.get("free_min") is None
            and page.get("paid_min") is None
            and time.monotonic() < duration_deadline
        ):
            _sleep(context, 0.5)
            page = _state(context, web)
            if page.get("game"):
                return context.override_next(argv.node_name, ["CloudWebQueue"])
        free, paid = page.get("free_min"), page.get("paid_min")
        if free is None and paid is None:
            PrintT(context, "cloud_web.duration_unknown")
        elif (free or 0) + (paid or 0) <= 0:
            raise _WebError("cloud_web.no_duration", "zero_duration")
        else:
            PrintT(
                context,
                "cloud_web.duration",
                format_minutes((free or 0) + (paid or 0)),
                format_minutes(paid or 0),
                format_minutes(free or 0),
            )
        if not web.auto_queue:
            PrintT(context, "cloud_web.manual_waiting")
            return context.override_next(argv.node_name, ["CloudWebQueue"])
        return context.override_next(argv.node_name, ["CloudWebLobby"])


class CloudWebLobby(CustomAction):
    @_guard
    def run(self, context: Context, argv: CustomAction.RunArg):
        web = _require()
        if not web.auto_queue:
            return context.override_next(argv.node_name, ["CloudWebQueue"])
        web.session.set_stream_override()
        web.session.pointer_lock(True)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            page = _state(context, web)
            if page.get("game") or any(
                pop.get("kind") == "queue" for pop in page.get("pops", ())
            ):
                return context.override_next(argv.node_name, ["CloudWebQueue"])
            pops = page.get("pops", ())
            if pops:
                _handle_popup(context, web, pops[0])
            elif page.get("gift"):
                if _click_once(context, web, "gift", page["gift"]["r"]):
                    PrintT(context, "cloud_web.daily_gift_closed")
            elif page.get("start"):
                if _click_once(context, web, "start", page["start"]):
                    PrintT(context, "cloud_web.entering")
            _sleep(context, 0.2)
        raise _WebError("cloud_web.lobby_timeout", "lobby_deadline")


def _stream_hint(context, web):
    codes = [
        event.get("code")
        for event in web.events
        if event["k"] == "connect" and event.get("s") == 3
    ]
    fails = [
        event.get("code")
        for event in web.events
        if event["k"] in ("start_fail", "remote_exit")
    ]
    logger.warning(
        "云端串流未建立 | connect_fail_codes=%s | start_fail_codes=%s",
        codes[-3:],
        fails[-3:],
    )
    PrintT(context, "cloud_web.stream_failed", (codes or fails or ["?"])[-1])
    if 6043 in codes:
        PrintT(context, "cloud_web.network_hint")


class CloudWebQueue(CustomAction):
    """排队/手动进入和首帧等待共享同一 deadline；返回首页立即失败，绝不重新排队。"""

    @_guard
    def run(self, context: Context, argv: CustomAction.RunArg):
        web = _require()
        if web.queue_deadline is None:
            web.queue_deadline = time.monotonic() + web.queue_timeout
        announced, game_since, unknown_since = False, None, None
        while True:
            page = _state(context, web)
            now = time.monotonic()
            queue = next(
                (pop for pop in page.get("pops", ()) if pop.get("kind") == "queue"),
                None,
            )
            if now >= web.queue_deadline:
                if queue and web.auto_queue:
                    leave = _button(queue, "退出排队")
                    if leave:
                        _click_once(context, web, "leave_queue", leave["r"])
                key = (
                    "cloud_web.queue_timeout"
                    if web.auto_queue
                    else "cloud_web.manual_timeout"
                )
                raise _WebError(
                    key,
                    "queue_deadline" if web.auto_queue else "manual_deadline",
                    round(web.queue_timeout / 60),
                )
            if page.get("game"):
                unknown_since = None
                if game_since is None:
                    game_since = now
                    PrintT(context, "cloud_web.queue_done")
                video = page.get("video") or {}
                if (
                    not page.get("loading")
                    and video.get("content")
                    and video.get("rs", 0) >= 2
                    and not video.get("paused")
                ):
                    PrintT(
                        context,
                        "cloud_web.stream_ready",
                        video.get("w"),
                        video.get("h"),
                        round(now - game_since, 1),
                    )
                    if web.fullscreen:
                        web.session.window_state("fullscreen")
                    return context.override_next(argv.node_name, ["CloudWebWorld"])
                if now - game_since >= 180:
                    raise _WebError("cloud_web.stream_timeout", "first_frame_timeout")
            elif queue:
                unknown_since = None
                if game_since is not None:
                    raise _WebError(
                        "cloud_web.returned_home", "stream_returned_to_queue"
                    )
                info = parse_queue(queue.get("text", ""))
                if not announced:
                    PrintT(context, "cloud_web.queue_started")
                    announced = True
                key = (info["position"], info["eta"])
                eta_changed = not web.last_queue or info["eta"] != web.last_queue[1]
                if key != web.last_queue and (
                    eta_changed or now - web.last_queue_log >= 30
                ):
                    PrintT(
                        context,
                        "cloud_web.queue_status",
                        info["position"] or "?",
                        info["total"] or "?",
                        info["eta"] or "?",
                    )
                    web.last_queue, web.last_queue_log = key, now
            elif page.get("home"):
                unknown_since = None
                if web.auto_queue or announced or game_since is not None:
                    for pop in page.get("pops", ()):
                        if pop.get("kind") == "remind":
                            _handle_popup(context, web, pop)
                    _stream_hint(context, web)
                    raise _WebError("cloud_web.returned_home", "returned_home")
                # 关闭自动排队时只等待用户；绝不替用户点击大厅/时长/节点/付费按钮。
            else:
                if unknown_since is None:
                    unknown_since = now
                if now - unknown_since >= 30:
                    raise _WebError(
                        "cloud_web.transition_timeout", "queue_state_missing"
                    )
            _sleep(
                context,
                min(
                    0.5 if page.get("game") or not queue else 2.0,
                    web.queue_deadline - now,
                ),
            )


class CloudWebWorld(CustomAction):
    @_guard
    def run(self, context: Context, argv: CustomAction.RunArg):
        web = _require()
        web.session.pointer_lock(True)
        PrintT(context, "cloud_web.world_waiting")
        deadline, stable, last_hit, pending_since = (
            time.monotonic() + 300,
            0,
            None,
            None,
        )
        while time.monotonic() < deadline:
            page = _state(context, web)
            if page.get("home") or not page.get("game"):
                _stream_hint(context, web)
                raise _WebError("cloud_web.returned_home", "world_stream_lost")
            content = (page.get("video") or {}).get("content")
            if not content:
                stable = 0
                _sleep(context, 0.5)
                continue
            frame = web.session.capture(content)
            hit = None
            for node in WORLD_NODES:
                _check_stop(context)
                detail = context.run_recognition(node, frame)
                _check_stop(context)
                if detail is not None and detail.hit:
                    hit = (node, detail)
                    break
            name = hit[0] if hit else "unknown"
            if name != last_hit:
                logger.info("云异环游戏画面 | state=%s", name)
                last_hit, pending_since = name, None
            if name == "CloudWebWorldReady":
                stable += 1
                if stable >= 2:
                    web.world_verified = True
                    PrintT(context, "cloud_web.world_ready")
                    return context.override_next(argv.node_name, ["CloudWebStartDone"])
                _sleep(context, 0.6)
                continue
            stable = 0
            if hit:
                action = _attach(context, name, "web_action", "wait")
                if action not in ("wait", "click", "esc"):
                    raise _WebError("cloud_web.invalid_config", "invalid_world_action")
                if action != "wait":
                    token = "world_" + name
                    if token not in web.clicked:
                        web.clicked.add(token)
                        pending_since = time.monotonic()
                        if action == "click":
                            box = hit[1].box
                            point = web.session.frame_to_css(
                                content, (box[0] + box[2] / 2, box[1] + box[3] / 2)
                            )
                            _input(context, web, "click", *point)
                        else:
                            _input(context, web, "key", "Escape")
                        PrintT(
                            context,
                            "cloud_web.world_"
                            + _attach(context, name, "report", "action"),
                        )
                    elif pending_since is None:
                        raise _WebError(
                            "cloud_web.world_action_unchanged", "world_action_repeated"
                        )
                    elif time.monotonic() - pending_since >= 15:
                        raise _WebError(
                            "cloud_web.world_action_unchanged", "world_action_unchanged"
                        )
            _sleep(context, 0.4)
        raise _WebError("cloud_web.world_timeout", "world_deadline")


class CloudWebFinish(CustomAction):
    @_guard
    def run(self, context: Context, argv: CustomAction.RunArg):
        global _handoff_prepared
        web = _require()
        if not web.world_verified:
            raise _WebError("cloud_web.failed", "world_not_verified")
        _check_stop(context)
        prepare_handoff(context, web.session)
        _handoff_prepared = True
        _check_stop(context)
        elapsed = time.monotonic() - web.started_at
        PrintT(context, "cloud_web.done", round(elapsed))
        cleanup_cloud_web_session(invalidate=False)
        return True


class CloudWebFail(CustomAction):
    def run(self, context: Context, argv: CustomAction.RunArg):
        logger.error(
            "云异环网页流程失败 | stopping=%s | reason=%s",
            context.tasker.stopping,
            last_failure_reason or "flow_failed",
        )
        cleanup_cloud_web_session()
        return CustomAction.RunResult(success=False)


ACTIONS = {
    "cloud_web_reset": CloudWebReset,
    "cloud_web_login": CloudWebLogin,
    "cloud_web_lobby": CloudWebLobby,
    "cloud_web_queue": CloudWebQueue,
    "cloud_web_world": CloudWebWorld,
    "cloud_web_finish": CloudWebFinish,
    "cloud_web_fail": CloudWebFail,
}
