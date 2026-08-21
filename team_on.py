import ctypes
import logging
import os
import threading
from ctypes import wintypes
from logging.handlers import RotatingFileHandler
from pathlib import Path


_INPUT_MOUSE = 0
_MOUSEEVENTF_MOVE = 0x0001
_MOUSEEVENTF_ABSOLUTE = 0x8000
_MOUSEEVENTF_VIRTUALDESK = 0x4000
_ABSOLUTE_RANGE = 65535
_SM_XVIRTUALSCREEN = 76
_SM_YVIRTUALSCREEN = 77
_SM_CXVIRTUALSCREEN = 78
_SM_CYVIRTUALSCREEN = 79
_PROCESS_QUERY_INFORMATION = 0x0400
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_TOKEN_QUERY = 0x0008
_TOKEN_ELEVATION = 20


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = (
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    )


class _INPUTUNION(ctypes.Union):
    _fields_ = (("mi", _MOUSEINPUT),)


class _INPUT(ctypes.Structure):
    _anonymous_ = ("data",)
    _fields_ = (
        ("type", wintypes.DWORD),
        ("data", _INPUTUNION),
    )


_USER32 = ctypes.WinDLL("user32", use_last_error=True)
_USER32.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
_USER32.GetCursorPos.restype = wintypes.BOOL
_USER32.GetSystemMetrics.argtypes = (ctypes.c_int,)
_USER32.GetSystemMetrics.restype = ctypes.c_int
_USER32.SendInput.argtypes = (
    wintypes.UINT,
    ctypes.POINTER(_INPUT),
    ctypes.c_int,
)
_USER32.SendInput.restype = wintypes.UINT
_USER32.GetForegroundWindow.argtypes = ()
_USER32.GetForegroundWindow.restype = wintypes.HWND
_USER32.GetWindowThreadProcessId.argtypes = (
    wintypes.HWND,
    ctypes.POINTER(wintypes.DWORD),
)
_USER32.GetWindowThreadProcessId.restype = wintypes.DWORD

_KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)
_KERNEL32.OpenProcess.argtypes = (
    wintypes.DWORD,
    wintypes.BOOL,
    wintypes.DWORD,
)
_KERNEL32.OpenProcess.restype = wintypes.HANDLE
_KERNEL32.QueryFullProcessImageNameW.argtypes = (
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
)
_KERNEL32.QueryFullProcessImageNameW.restype = wintypes.BOOL
_KERNEL32.CloseHandle.argtypes = (wintypes.HANDLE,)
_KERNEL32.CloseHandle.restype = wintypes.BOOL

_ADVAPI32 = ctypes.WinDLL("advapi32", use_last_error=True)
_ADVAPI32.OpenProcessToken.argtypes = (
    wintypes.HANDLE,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.HANDLE),
)
_ADVAPI32.OpenProcessToken.restype = wintypes.BOOL
_ADVAPI32.GetTokenInformation.argtypes = (
    wintypes.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
)
_ADVAPI32.GetTokenInformation.restype = wintypes.BOOL


def create_diagnostic_logger(log_path=None):
    if log_path is None:
        local_app_data = Path(os.environ.get("LOCALAPPDATA", Path.home()))
        log_path = local_app_data / "TeamOn" / "teamon.log"
    log_path = Path(log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger(f"TeamOn.{log_path.resolve()}")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if not logger.handlers:
        handler = RotatingFileHandler(
            log_path,
            maxBytes=256 * 1024,
            backupCount=2,
            encoding="utf-8",
        )
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(message)s")
        )
        logger.addHandler(handler)
    return logger


def _get_cursor_position():
    point = wintypes.POINT()
    if not _USER32.GetCursorPos(ctypes.byref(point)):
        raise ctypes.WinError(ctypes.get_last_error())
    return point.x, point.y


def _get_virtual_horizontal_bounds():
    left = _USER32.GetSystemMetrics(_SM_XVIRTUALSCREEN)
    width = _USER32.GetSystemMetrics(_SM_CXVIRTUALSCREEN)
    return left, left + width


def _get_virtual_desktop_rect():
    return (
        _USER32.GetSystemMetrics(_SM_XVIRTUALSCREEN),
        _USER32.GetSystemMetrics(_SM_YVIRTUALSCREEN),
        _USER32.GetSystemMetrics(_SM_CXVIRTUALSCREEN),
        _USER32.GetSystemMetrics(_SM_CYVIRTUALSCREEN),
    )


def _normalize_to_virtual_desktop(x, y, rect):
    # 0 maps to the first addressable pixel and _ABSOLUTE_RANGE to the last,
    # so the divisor is the interval count (width - 1), not the pixel count.
    # Using width biases every conversion inward, which on a wide desktop
    # rounds the target back onto the source pixel: a silent no-op.
    left, top, width, height = rect
    return (
        round((x - left) * _ABSOLUTE_RANGE / (width - 1)),
        round((y - top) * _ABSOLUTE_RANGE / (height - 1)),
    )


def _send_absolute_mouse_move(x, y):
    # Absolute, not relative: a relative MOUSEEVENTF_MOVE delta is a mickey
    # scaled by the pointer speed/acceleration curve, so dx=1 rounds down to
    # zero pixels and the cursor never actually moves. ABSOLUTE bypasses that
    # transform; VIRTUALDESK is what makes the normalized range cover the whole
    # virtual desktop instead of only the primary monitor.
    nx, ny = _normalize_to_virtual_desktop(x, y, _get_virtual_desktop_rect())
    event = _INPUT(
        type=_INPUT_MOUSE,
        mi=_MOUSEINPUT(
            dx=nx,
            dy=ny,
            mouseData=0,
            dwFlags=(
                _MOUSEEVENTF_MOVE
                | _MOUSEEVENTF_ABSOLUTE
                | _MOUSEEVENTF_VIRTUALDESK
            ),
            time=0,
            dwExtraInfo=0,
        ),
    )
    sent = _USER32.SendInput(1, ctypes.byref(event), ctypes.sizeof(_INPUT))
    if sent != 1:
        error_code = ctypes.get_last_error()
        if error_code:
            raise ctypes.WinError(error_code)
        raise OSError("SendInput failed")


def _get_foreground_window_description():
    # Diagnostic only, and the reason this app runs elevated: UIPI silently
    # discards input injected by a medium-integrity process while an elevated
    # window owns the foreground, and SendInput still reports success. The
    # process name plus its elevation flag is the only thing that separates
    # that case from a locked workstation or the UAC secure desktop.
    hwnd = _USER32.GetForegroundWindow()
    if not hwnd:
        return "none"
    pid = wintypes.DWORD()
    _USER32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    # OpenProcessToken needs PROCESS_QUERY_INFORMATION; the LIMITED right is
    # the one granted across integrity levels, and it only buys the name.
    process = _KERNEL32.OpenProcess(
        _PROCESS_QUERY_INFORMATION, False, pid.value
    ) or _KERNEL32.OpenProcess(
        _PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value
    )
    if not process:
        return f"unavailable pid={pid.value} elevated=unavailable"
    try:
        name = "unavailable"
        buffer = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buffer))
        if _KERNEL32.QueryFullProcessImageNameW(
            process, 0, buffer, ctypes.byref(size)
        ):
            name = Path(buffer.value).name

        # A denial here is itself a hint: a medium-integrity process is not
        # allowed to read the token of an elevated one.
        elevated = "denied"
        token = wintypes.HANDLE()
        if _ADVAPI32.OpenProcessToken(
            process, _TOKEN_QUERY, ctypes.byref(token)
        ):
            try:
                elevation = wintypes.DWORD()
                returned = wintypes.DWORD()
                if _ADVAPI32.GetTokenInformation(
                    token,
                    _TOKEN_ELEVATION,
                    ctypes.byref(elevation),
                    ctypes.sizeof(elevation),
                    ctypes.byref(returned),
                ):
                    elevated = bool(elevation.value)
            finally:
                _KERNEL32.CloseHandle(token)
        return f"{name} pid={pid.value} elevated={elevated}"
    finally:
        _KERNEL32.CloseHandle(process)


class PersistentMousePulse:
    def __init__(self, get_position, get_horizontal_bounds, send_move):
        self._get_position = get_position
        self._get_horizontal_bounds = get_horizontal_bounds
        self._send_move = send_move
        self._direction = 1

    def __call__(self):
        before = self._get_position()
        left, right = self._get_horizontal_bounds()
        direction = self._direction
        if before[0] <= left and direction < 0:
            direction = 1
        elif before[0] >= right - 1 and direction > 0:
            direction = -1

        target = (before[0] + direction, before[1])
        self._send_move(*target)
        after = self._get_position()
        # Alternate before the raise so a run of blocked pulses does not
        # accumulate a one-directional bias once input is accepted again.
        self._direction = -direction
        if after == before:
            raise OSError(
                f"cursor did not move; before={before} "
                f"after={after} target={target}"
            )
        return before, after


class KeepActiveController:
    def __init__(
        self,
        pulse,
        interval_seconds=60,
        on_state_change=None,
        on_pulse_error=None,
        on_pulse_success=None,
    ):
        self._pulse = pulse
        self._interval_seconds = interval_seconds
        self._on_state_change = on_state_change or (lambda enabled: None)
        self._on_pulse_error = on_pulse_error or (lambda error: None)
        self._on_pulse_success = on_pulse_success or (lambda: None)
        self._condition = threading.Condition()
        self._enabled = False
        self._activation_id = 0
        self._stopping = False
        self._thread = threading.Thread(
            target=self._run,
            name="TeamOnWorker",
            daemon=True,
        )
        self._thread.start()

    @property
    def enabled(self):
        with self._condition:
            return self._enabled

    def enable(self):
        with self._condition:
            if self._stopping:
                return
            changed = not self._enabled
            self._enabled = True
            if changed:
                self._activation_id += 1
            self._condition.notify_all()
        if changed:
            self._on_state_change(True)

    def disable(self):
        with self._condition:
            changed = self._enabled
            self._enabled = False
            self._condition.notify_all()
        if changed:
            self._on_state_change(False)

    def toggle(self):
        with self._condition:
            if self._stopping:
                return False
            self._enabled = not self._enabled
            if self._enabled:
                self._activation_id += 1
            enabled = self._enabled
            self._condition.notify_all()
        self._on_state_change(enabled)
        return enabled

    def stop(self):
        with self._condition:
            self._stopping = True
            self._condition.notify_all()
        if threading.current_thread() is not self._thread:
            self._thread.join(timeout=1)

    def _run(self):
        while True:
            with self._condition:
                self._condition.wait_for(
                    lambda: self._enabled or self._stopping
                )
                if self._stopping:
                    return
                activation_id = self._activation_id

            try:
                self._pulse()
            except Exception as error:
                self._on_pulse_error(error)
            else:
                self._on_pulse_success()

            with self._condition:
                if self._stopping:
                    return
                self._condition.wait_for(
                    lambda: (
                        not self._enabled
                        or self._stopping
                        or self._activation_id != activation_id
                    ),
                    timeout=self._interval_seconds,
                )


def _create_status_icon(color):
    from PIL import Image, ImageDraw

    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((6, 6, 58, 58), fill=color, outline=(255, 255, 255, 255), width=3)
    return image


class TeamOnApp:
    def __init__(self):
        import pystray

        self._pystray = pystray
        self._logger = create_diagnostic_logger()
        self._pulse_has_error = False
        self._inactive_icon = _create_status_icon((110, 110, 110, 255))
        self._active_icon = _create_status_icon((40, 190, 90, 255))
        self._error_icon = _create_status_icon((235, 150, 40, 255))
        self._icon = pystray.Icon(
            "TeamOn",
            self._inactive_icon,
            "TeamOn - Disabled",
        )
        self._mouse_pulse = PersistentMousePulse(
            get_position=_get_cursor_position,
            get_horizontal_bounds=_get_virtual_horizontal_bounds,
            send_move=_send_absolute_mouse_move,
        )
        self._controller = KeepActiveController(
            self._send_activity,
            interval_seconds=60,
            on_state_change=self._on_state_change,
            on_pulse_error=self._on_pulse_error,
            on_pulse_success=self._on_pulse_success,
        )
        self._icon.menu = pystray.Menu(
            pystray.MenuItem(self._toggle_text, self._toggle, default=True),
            pystray.MenuItem("Exit", self._exit),
        )
        self._logger.info("Application initialized; pulse_interval_seconds=60")

    def run(self):
        self._logger.info("Tray started")
        try:
            self._icon.run()
        finally:
            self._controller.stop()
            self._logger.info("Application stopped")

    def _send_activity(self):
        before, after = self._mouse_pulse()
        self._logger.info("Pulse sent; before=%s after=%s", before, after)

    def _toggle_text(self, item):
        return "Disable" if self._controller.enabled else "Enable"

    def _toggle(self, icon, item):
        self._controller.toggle()

    def _exit(self, icon, item):
        self._logger.info("Exit requested")
        self._controller.stop()
        self._icon.stop()

    def _on_state_change(self, enabled):
        self._pulse_has_error = False
        if enabled:
            self._icon.icon = self._active_icon
            self._icon.title = "TeamOn - Enabled"
        else:
            self._icon.icon = self._inactive_icon
            self._icon.title = "TeamOn - Disabled"
        self._logger.info("State changed; enabled=%s", enabled)
        self._icon.update_menu()

    def _on_pulse_error(self, error):
        self._pulse_has_error = True
        try:
            foreground = _get_foreground_window_description()
        except Exception:
            foreground = "unavailable"
        self._logger.error(
            "Pulse failed; error_type=%s error=%s foreground=%s",
            type(error).__name__,
            error,
            foreground,
        )
        if self._controller.enabled:
            self._icon.icon = self._error_icon
            self._icon.title = "TeamOn - Enabled (pulse error; retrying)"

    def _on_pulse_success(self):
        if self._pulse_has_error:
            self._logger.info("Pulse recovered")
        self._pulse_has_error = False
        if self._controller.enabled:
            self._icon.icon = self._active_icon
            self._icon.title = "TeamOn - Enabled"


if __name__ == "__main__":
    TeamOnApp().run()
