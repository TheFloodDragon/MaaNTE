"""网页 CDP → Win32 的显式交接门槛；不依赖原生云客户端。

CDP 的 CSS 像素和 Win32 客户区物理像素不可混用。清除临时 Emulation 覆盖，
校准真实窗口，验证 video 全覆盖客户区，并在真正的 PrintWindow 帧上命中大世界，
最后才发布 GUI 可发现的就绪标题。不会以全屏、视频已加载或 API 返回成功替代验证。
"""

from contextlib import contextmanager
import ctypes
from ctypes import wintypes as w
import json
import math
import time

from cloud_web_start import (
    READY_WINDOW_TITLE,
    WINDOW_TITLE,
    WebClientError,
    _apis,
    browser_windows,
)
from utils.logger import logger

BASE_SIZE = (1280, 720)
LAYOUT_SCRIPT = r"""(() => {
 if (location.origin !== 'https://yh.wanmei.com' || !['/cloud','/cloud/'].includes(location.pathname)) return {target: false};
 const v = document.querySelector('#gameVideo video, video#gameVideo');
 if (!v) return {target: true, inner: [innerWidth, innerHeight], dpr: devicePixelRatio, video: null};
 const r = v.getBoundingClientRect(), s = getComputedStyle(v);
 let width = r.width, height = r.height;
 if (['contain','scale-down'].includes(s.objectFit) && v.videoWidth && v.videoHeight) {
   let scale = Math.min(r.width/v.videoWidth, r.height/v.videoHeight);
   if (s.objectFit === 'scale-down') scale = Math.min(1, scale);
   width = v.videoWidth*scale; height = v.videoHeight*scale;
 }
 return {target: true, inner: [innerWidth, innerHeight], dpr: devicePixelRatio,
   video: {content: [r.x+(r.width-width)/2, r.y+(r.height-height)/2, width, height],
     size: [v.videoWidth,v.videoHeight], ready: v.readyState >= 2 && !v.paused,
     simple: s.transform === 'none' && s.objectPosition === '50% 50%' &&
       ['borderLeftWidth','borderTopWidth','borderRightWidth','borderBottomWidth',
        'paddingLeft','paddingTop','paddingRight','paddingBottom'].every(k => parseFloat(s[k]) === 0),
     clear: !Array.from(document.querySelectorAll('.cloud-popup-normal,.game-loading-layer')).some(e => {
       const b=e.getBoundingClientRect(), q=getComputedStyle(e); return b.width>1 && b.height>1 && q.display!=='none' && q.visibility!=='hidden' && Number(q.opacity)>0.05;
     }),
     fit: s.objectFit, visible: s.visibility === 'visible' && s.display !== 'none' && Number(s.opacity) > 0.99}};
})()"""


def _numbers(values, count):
    return (
        isinstance(values, (list, tuple))
        and len(values) == count
        and all(type(v) in (int, float) and math.isfinite(v) for v in values)
    )


def geometry_ok(layout, client_size):
    """只接受完整、未拉伸的16:9视频；未知、黑边、裁切和DPI不一致一律拒绝。"""
    if (
        not isinstance(layout, dict)
        or not layout.get("target")
        or not _numbers(client_size, 2)
    ):
        return False
    inner, dpr, video = layout.get("inner"), layout.get("dpr"), layout.get("video")
    if (
        not _numbers(inner, 2)
        or not _numbers([dpr], 1)
        or dpr <= 0
        or not isinstance(video, dict)
    ):
        return False
    if not all(v > 0 for v in (*client_size, *inner)):
        return False
    if any(abs(client_size[i] - inner[i] * dpr) > 1 for i in (0, 1)):
        return False
    content, size = video.get("content"), video.get("size")
    if (
        not _numbers(content, 4)
        or not _numbers(size, 2)
        or min(*content[2:], *size) <= 0
    ):
        return False
    if (
        not video.get("simple")
        or not video.get("visible")
        or not video.get("ready")
        or not video.get("clear")
    ):
        return False
    if video.get("fit") not in ("contain", "scale-down", "fill"):
        return False
    if abs(size[0] / size[1] - 16 / 9) > 0.002:
        return False
    expected = (0, 0, *client_size)
    return (
        all(abs(content[i] * dpr - expected[i]) <= 1 for i in range(4))
        and abs(client_size[0] / client_size[1] - 16 / 9) <= 0.002
    )


def _stop(context):
    if context.tasker.stopping:
        raise WebClientError("stopped")


def _pause(context, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        _stop(context)
        time.sleep(min(0.05, max(0, deadline - time.monotonic())))


def _window(session):
    windows = browser_windows(session.endpoint.pid)
    if len(windows) != 1 or windows[0][2]:
        raise WebClientError("handoff_window")
    return windows[0][0], windows[0][1]


def invalidate_handoff(session):
    """先撤销连接凭据，不关闭浏览器、不读账号，失败时不得留下成功标题。"""
    session._target_ok()
    # 同一轮脚本先断开观察器，再改标题，避免微任务立即将其改回 ready。
    session.evaluate(
        "if (window.__maanteTitleGuard) { window.__maanteTitleGuard.disconnect(); delete window.__maanteTitleGuard; } document.title = %s"
        % json.dumps(WINDOW_TITLE)
    )


def _resize_client(hwnd, size):
    user = _apis().user
    user.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
    user.GetWindowRect.restype = w.BOOL
    user.SetWindowPos.argtypes = [
        w.HWND,
        w.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        w.UINT,
    ]
    user.SetWindowPos.restype = w.BOOL
    outer, client = w.RECT(), w.RECT()
    if not user.GetWindowRect(hwnd, ctypes.byref(outer)) or not user.GetClientRect(
        hwnd, ctypes.byref(client)
    ):
        raise WebClientError("handoff_window")
    width = size[0] + (outer.right - outer.left) - client.right
    height = size[1] + (outer.bottom - outer.top) - client.bottom
    if not user.SetWindowPos(
        hwnd, None, 0, 0, width, height, 0x0002 | 0x0004 | 0x0010 | 0x4000
    ):
        raise WebClientError("handoff_window")


def wait_job(context, job, timeout=15):
    deadline = time.monotonic() + timeout
    while not job.status.done:
        _stop(context)
        if time.monotonic() >= deadline:
            raise WebClientError("handoff_timeout")
        time.sleep(0.03)
    if not job.succeeded:
        raise WebClientError("handoff_frame")
    return job


def native_controller(context, hwnd):
    from maa.controller import Win32Controller
    from maa.define import MaaWin32InputMethodEnum, MaaWin32ScreencapMethodEnum

    controller = Win32Controller(
        hwnd,
        MaaWin32ScreencapMethodEnum.PrintWindow,
        MaaWin32InputMethodEnum.Seize,
        MaaWin32InputMethodEnum.Seize,
    )
    if not controller.set_screenshot_use_raw_size(True):
        raise WebClientError("handoff_frame")
    wait_job(context, controller.post_connection())
    return controller


def verify_native_frame(context, controller):
    """不向窗口发送输入，只在真实原生截图上复用公共 InWorld 识别。"""
    wait_job(context, controller.post_screencap())
    frame = controller.cached_image
    if frame is None or frame.shape[:2] != (720, 1280):
        raise WebClientError("handoff_frame")
    detail = context.run_recognition("CloudWebWorldReady", frame)
    if detail is None or not detail.hit:
        raise WebClientError("handoff_world")
    return frame


@contextmanager
def physical_pixels():
    """限定本线程 PMv2，防止 Windows 静默将尺寸虚拟化；退出恢复原上下文。"""
    user = _apis().user
    setter = user.SetThreadDpiAwarenessContext
    setter.argtypes, setter.restype = [ctypes.c_void_p], ctypes.c_void_p
    previous = setter(ctypes.c_void_p(-4))
    if not previous:
        raise WebClientError("handoff_geometry")
    try:
        yield
    finally:
        setter(previous)


def _wait_geometry(context, session, hwnd, timeout):
    deadline = time.monotonic() + timeout
    while True:
        _stop(context)
        current, size = _window(session)
        if current != hwnd:
            raise WebClientError("handoff_window")
        layout = session.evaluate(LAYOUT_SCRIPT)
        if geometry_ok(layout, size) or time.monotonic() >= deadline:
            return layout, size
        _pause(context, 0.1)


def _wait_title(context, hwnd, expected):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        _stop(context)
        title = ctypes.create_unicode_buffer(256)
        _apis().user.GetWindowTextW(hwnd, title, len(title))
        if title.value == expected:
            return
        _pause(context, 0.05)
    raise WebClientError("handoff_window")


def prepare_handoff(context, session):
    with physical_pixels():
        return _prepare_handoff(context, session)


def _prepare_handoff(context, session):
    """校准仅限本次专用PID窗口；不支持任意黑边、后台Seize或运行中改尺寸。"""
    _stop(context)
    invalidate_handoff(session)
    session.release_inputs()
    session.pointer_lock(False)
    # screenWidth提示只影响云实例启动分辨率；此处必须恢复真实页面DPR和布局。
    session.call("Emulation.clearDeviceMetricsOverride")
    session.window_state("normal")
    session.bring_to_front()
    hwnd, _ = _window(session)
    _resize_client(hwnd, BASE_SIZE)
    layout, size = _wait_geometry(context, session, hwnd, 2)
    if not geometry_ok(layout, size):
        # Chromium app 自绘标题栏可能属于客户区；不猜偏移、不裁黑边。
        # 只切换到另一个明确的支持布局，再严格验证；不刷新网页、不重启串流。
        logger.info("标准窗口无法完整覆盖游戏区域，切换浏览器全屏进行交接校验")
        session.window_state("fullscreen")
        layout, size = _wait_geometry(context, session, hwnd, 3)
    if not geometry_ok(layout, size):
        logger.error(
            "网页原生交接几何不满足 | client=%s | inner=%s | dpr=%s",
            size,
            layout.get("inner") if isinstance(layout, dict) else None,
            layout.get("dpr") if isinstance(layout, dict) else None,
        )
        raise WebClientError("handoff_geometry")
    controller = native_controller(context, hwnd)
    wait_job(context, controller.post_screencap())
    raw = controller.cached_image
    if raw is None or raw.shape[:2] != (size[1], size[0]):
        raise WebClientError("handoff_frame")
    if not controller.set_screenshot_use_raw_size(
        False
    ) or not controller.set_screenshot_target_short_side(720):
        raise WebClientError("handoff_frame")
    for _ in range(2):
        _stop(context)
        verify_native_frame(context, controller)
        _pause(context, 0.25)
    # 截图后再验一次，避免验证期间窗口改变或页面导航。
    if _window(session)[0] != hwnd or not geometry_ok(
        session.evaluate(LAYOUT_SCRIPT), _window(session)[1]
    ):
        raise WebClientError("handoff_geometry")
    _stop(context)
    session.evaluate("document.title = %s" % json.dumps(READY_WINDOW_TITLE))
    # 游戏页偶发自行写标题：仅保持本次已验证页面的就绪标题；导航自动销毁此观察器。
    session.evaluate(
        """(() => {const t = document.querySelector('title'); if (!t) return;
      window.__maanteTitleGuard = new MutationObserver(() => {
        if (document.title !== %s) document.title = %s;
      }); window.__maanteTitleGuard.observe(t, {childList:true, subtree:true, characterData:true});})()"""
        % (json.dumps(READY_WINDOW_TITLE), json.dumps(READY_WINDOW_TITLE))
    )
    _wait_title(context, hwnd, READY_WINDOW_TITLE)
    logger.info("网页 Win32 交接通过 | client=%dx%d | native_world=true", *size)
    return True
