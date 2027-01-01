"""Entry point of Verba (recording, transcription, summaries).

Starts the local API server and opens its UI in a native window (WebView2).
Launched with pythonw.exe there is no console (the shortcuts do so).
build.bat turns it into a standalone exe, which runs on a PC without Python and can be carried on a USB drive.
The exe updates itself to the latest release (verba/update.py): it quits, and the new exe is started
with --updated-from <the old version>.
While the exe unpacks itself and starts, it shows a splash screen (scripts/verba.spec gives it one).
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import http.client
import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from logging.handlers import RotatingFileHandler

sys.dont_write_bytecode = True  # Running from source must not leave __pycache__ in the repository.
from verba.config import APP_NAME, LOG_PATH, PORT, VERSION, WEBVIEW_DIR  # noqa: E402
from verba.themes import icon_path, palette  # noqa: E402
from verba.update import REPO, Updater, parse_version  # noqa: E402

log = logging.getLogger("app")


def setup_logging() -> None:
    """Log to app.log in the data folder, uncaught exceptions included (those of threads too)."""
    handler = RotatingFileHandler(LOG_PATH, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    sys.excepthook = lambda *exc: log.critical("uncaught", exc_info=exc)

    def thread_hook(args: threading.ExceptHookArgs) -> None:
        if args.exc_type is SystemExit:  # A thread that exits on purpose, as the default hook treats it.
            return
        name = args.thread.name if args.thread else "?"
        log.critical("uncaught in thread %s", name, exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

    threading.excepthook = thread_hook


SPLASH_WAIT = 60  # Seconds after which the splash screen closes, whatever has become of the window


def close_splash() -> None:
    """Close the splash screen of the exe. Does nothing once it is closed, or from source, where there is none."""
    try:
        import pyi_splash  # PyInstaller's module of the splash screen, in the exe only
    except ImportError:
        return
    try:
        pyi_splash.close()
    except Exception:  # noqa: BLE001  Purely cosmetic, so a failure does not stop the launch.
        log.exception("cannot close the splash screen")


def close_splash_in_time() -> None:
    """Close the splash screen after SPLASH_WAIT seconds, so that a page that never loads does not leave it up."""
    timer = threading.Timer(SPLASH_WAIT, close_splash)
    timer.daemon = True
    timer.start()


def alert(message: str) -> None:
    """Show a message box (used before there is a window), in place of the splash screen."""
    close_splash()
    ctypes.windll.user32.MessageBoxW(None, message, APP_NAME, 0x40)


GOLDEN = (1 + 5 ** 0.5) / 2  # Width-to-height ratio of the window
# Default and minimum width (logical pixels). The height is the width over the golden ratio.
WIDTH, MIN_WIDTH = 1200, 880
MIN_SIZE = MIN_WIDTH, round(MIN_WIDTH / GOLDEN)


def work_area() -> tuple[float, float, float, float]:
    """Return the screen minus the taskbar (left, top, width, height), in logical pixels.

    The value is the same whether or not the process is DPI-aware.
    """
    rect = ctypes.wintypes.RECT()
    ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(rect), 0)  # SPI_GETWORKAREA
    hdc = ctypes.windll.user32.GetDC(None)
    scale = 96 / (ctypes.windll.gdi32.GetDeviceCaps(hdc, 88) or 96)  # LOGPIXELSX
    ctypes.windll.user32.ReleaseDC(None, hdc)
    return rect.left * scale, rect.top * scale, (rect.right - rect.left) * scale, (rect.bottom - rect.top) * scale


def window_bounds(width: int | None, height: int | None) -> tuple[int | None, int | None, int, int]:
    """Return where to open the window (x, y, width, height), given the size remembered from the last time, if any.

    A remembered size is cut down to the work area (the data folder may come from a PC with a larger screen).
    Without one, the size is a golden-ratio one that fits in 90% of the work area. Neither goes under the minimum.
    The window opens in the middle of the work area, so that all of it is on the screen. If the work area
    is unknown, the size is kept as it is and the place is left to Windows (None).
    """
    left, top, area_w, area_h = work_area()
    known = bool(area_w and area_h)
    if width and height:
        if known:
            width, height = min(width, area_w), min(height, area_h)
        width, height = round(max(MIN_SIZE[0], width)), round(max(MIN_SIZE[1], height))
    else:
        width = max(MIN_WIDTH, min(WIDTH, area_w * .9, area_h * .9 * GOLDEN)) if known else WIDTH
        width, height = round(width), round(width / GOLDEN)
    if not known:
        return None, None, width, height
    return round(left + max(0, area_w - width) / 2), round(top + max(0, area_h - height) / 2), width, height


class _Placement(ctypes.Structure):
    """WINDOWPLACEMENT of Windows, as GetWindowPlacement() fills it."""

    _fields_ = [("length", ctypes.wintypes.UINT), ("flags", ctypes.wintypes.UINT), ("show", ctypes.wintypes.UINT),
                ("minimized_at", ctypes.wintypes.POINT), ("maximized_at", ctypes.wintypes.POINT),
                ("normal", ctypes.wintypes.RECT)]


def window_state(hwnd: ctypes.wintypes.HWND | None) -> dict[str, int | bool]:
    """Return what the settings remember of the window: whether it is maximized, and its size when it is not.

    A minimized window counts as what it goes back to. The size is in logical pixels, as window_bounds() takes it.
    The position is left out: on a monitor since removed, it would put the window off the screen.
    The size is rounded up, which undoes the cut to whole pixels of a window opened at a size in logical pixels:
    a size that is not changed stays the same from one launch to the next, at every display scale.
    Raises OSError if Windows does not tell (of a window that was not attached, for one).
    """
    placement = _Placement(length=ctypes.sizeof(_Placement))
    if not ctypes.windll.user32.GetWindowPlacement(hwnd, ctypes.byref(placement)):
        raise ctypes.WinError()
    dpi = ctypes.windll.user32.GetDpiForWindow(hwnd) or 96
    # 3: SW_SHOWMAXIMIZED. 2: SW_SHOWMINIMIZED, which goes back to maximized with WPF_RESTORETOMAXIMIZED (2).
    maximized = placement.show == 3 or (placement.show == 2 and bool(placement.flags & 2))
    rect = placement.normal
    return {"window_width": -(-(rect.right - rect.left) * 96 // dpi),  # -(-a // b): a / b, rounded up
            "window_height": -(-(rect.bottom - rect.top) * 96 // dpi), "window_maximized": maximized}


CLOSE_WAIT = 3  # Seconds the closing waits for the page to save its edits and ask to quit
# Seconds the shutdown may take once the window has closed. A device or a request that does not return could
# otherwise keep the process, and with it the mutex and the port, after the window has gone: the next launch
# would find "already running".
EXIT_WAIT = 15
# Seconds a launch waits for an instance that is closing to hand over: it stops recording, then shuts down.
HANDOVER_WAIT = EXIT_WAIT + 10
# Seconds a launch waits for an instance that does not answer to let go. At the end of its closing an instance
# no longer serves, for half a second at most, before it lets go.
ENDING_WAIT = 1


def exit_if_stuck(done: threading.Event, relaunching: threading.Event) -> None:
    """End the process if the shutdown has not finished EXIT_WAIT seconds from now (on a thread of its own).

    If an update is to start the new exe (relaunching), it is started first: it waits for this process to end.
    """
    def watch() -> None:
        if done.wait(EXIT_WAIT):
            return
        log.error("the shutdown has not finished in %d s: exiting", EXIT_WAIT)
        if relaunching.is_set():
            relaunch()
        logging.shutdown()  # Flushes app.log
        os._exit(0)

    threading.Thread(target=watch, name="exit-watch", daemon=True).start()


def colorref(colour: str) -> int:
    """Return the COLORREF (0x00BBGGRR) of a #rrggbb colour."""
    r, g, b = (int(colour[i:i + 2], 16) for i in (1, 3, 5))
    return r | g << 8 | b << 16


_LoadImage = ctypes.windll.user32.LoadImageW
_LoadImage.restype = ctypes.wintypes.HANDLE
_LoadImage.argtypes = [ctypes.wintypes.HINSTANCE, ctypes.wintypes.LPCWSTR, ctypes.wintypes.UINT,
                       ctypes.c_int, ctypes.c_int, ctypes.wintypes.UINT]
_SendMessage = ctypes.windll.user32.SendMessageW
_SendMessage.argtypes = [ctypes.wintypes.HWND, ctypes.wintypes.UINT, ctypes.wintypes.WPARAM, ctypes.wintypes.LPARAM]
_DestroyIcon = ctypes.windll.user32.DestroyIcon
_DestroyIcon.argtypes = [ctypes.wintypes.HICON]


class WindowDress:
    """The theme worn by the window: on the title bar and the border, and as the icon of the window and its taskbar button.

    The title bar takes --side, its text --ink-2. Windows 11 takes the exact colour; Windows 10 gets a dark title bar.
    The icon of the exe file itself and of a pinned shortcut stays the default one.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()  # The theme can change in two requests at once.
        self.hwnd = None  # The handle of the window, once attached
        # The icons loaded here, by WM_SETICON type. The window's first ones belong to its WinForms form and are left to it.
        self._icons: dict[int, int] = {}

    def attach(self, window) -> None:
        """Take the handle of the window. Called on the window's own thread: a WinForms control is read there only."""
        try:
            self.hwnd = ctypes.wintypes.HWND(window.native.Handle.ToInt64())
        except Exception:  # noqa: BLE001  Purely cosmetic, so a failure does not stop the launch.
            log.exception("cannot take the window's handle")

    def wear(self, theme: str) -> None:
        """Dress the window in a theme. Before the window is attached, there is nothing to dress."""
        with self._lock:
            if self.hwnd is None:
                return
            try:
                colours = palette(theme)
                caption, text = colorref(colours["side"]), colorref(colours["ink-2"])
                # 20: DWMWA_USE_IMMERSIVE_DARK_MODE, 34: BORDER_COLOR, 35: CAPTION_COLOR, 36: TEXT_COLOR
                for attribute, value in ((20, 1), (34, caption), (35, caption), (36, text)):
                    ctypes.windll.dwmapi.DwmSetWindowAttribute(self.hwnd, attribute, ctypes.byref(ctypes.c_int(value)), 4)
                # WM_SETICON (0x80) with ICON_BIG (1) at SM_CXICON (11), and ICON_SMALL (0) at SM_CXSMICON (49)
                for which, metric in ((1, 11), (0, 49)):
                    size = ctypes.windll.user32.GetSystemMetrics(metric)
                    icon = _LoadImage(None, str(icon_path(theme)), 1, size, size, 0x10)  # IMAGE_ICON, LR_LOADFROMFILE
                    if icon:
                        _SendMessage(self.hwnd, 0x80, which, icon)
                        if which in self._icons:  # The one it replaced, no longer used by the window
                            _DestroyIcon(self._icons[which])
                        self._icons[which] = icon
            except Exception:  # noqa: BLE001  Purely cosmetic, so a failure does not stop the app.
                log.exception("cannot dress the window")


def show_window(hwnd: ctypes.wintypes.HWND) -> bool:
    """Bring the window to the front, out of the taskbar if it is minimized. Return whether Windows let it.

    Windows lets a process that the user has just started come to the front, and one it has passed that
    right to (ask_for_window()). Refused, it flashes the window's button in the taskbar instead.
    """
    user32 = ctypes.windll.user32
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE: to the size it had, maximized included
    return bool(user32.SetForegroundWindow(hwnd))


# The named mutex of Windows that the one running instance owns. Local: of this user's session.
INSTANCE = rf"Local\{REPO}"
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_CreateMutex = _kernel32.CreateMutexW
_CreateMutex.restype = ctypes.wintypes.HANDLE
_CreateMutex.argtypes = [ctypes.wintypes.LPVOID, ctypes.wintypes.BOOL, ctypes.wintypes.LPCWSTR]
_WaitForSingleObject = _kernel32.WaitForSingleObject
_WaitForSingleObject.restype = ctypes.wintypes.DWORD
_WaitForSingleObject.argtypes = [ctypes.wintypes.HANDLE, ctypes.wintypes.DWORD]
_ReleaseMutex = _kernel32.ReleaseMutex
_ReleaseMutex.argtypes = [ctypes.wintypes.HANDLE]
_CloseHandle = _kernel32.CloseHandle
_CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
_instance = None  # The handle of the mutex, while this process owns it


def claim_instance(wait: float = 0) -> bool:
    """Become the one running instance, and return whether this process did.

    Waits up to `wait` seconds for the instance that owns the mutex to let go (the one an update replaces,
    or one that is closing).
    Unlike the port, the mutex is taken before a record is read or anything is sent to Gemini, and telling
    does not depend on how fast the other instance answers. It is owned by the calling thread until
    release_instance(), or until the process ends.
    """
    global _instance
    handle = _CreateMutex(None, False, INSTANCE)
    if not handle:  # Not expected. The port still tells a second instance.
        log.error("cannot create the instance mutex: error %s", ctypes.get_last_error())
        return True
    if _WaitForSingleObject(handle, round(wait * 1000)) == 0x102:  # WAIT_TIMEOUT: another process owns it.
        _CloseHandle(handle)
        return False
    _instance = handle
    return True


def release_instance() -> None:
    """Let the next instance start: this one no longer touches the data. Called on the thread that claimed."""
    global _instance
    if _instance is not None:
        _ReleaseMutex(_instance)
        _CloseHandle(_instance)
        _instance = None


def port_in_use() -> bool:
    """Whether some program is already serving on the port."""
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", PORT)) == 0


# Seconds the program on the port has to answer. An instance on a busy PC has taken more than a second.
PORT_ANSWER_WAIT = 5


def ask_port(method: str, path: str) -> dict | None:
    """Return what the program on the port answers, or None unless it is a JSON object, in time, with the status 200."""
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=PORT_ANSWER_WAIT)
    try:
        conn.request(method, path)
        res = conn.getresponse()
        data = json.loads(res.read(1_000_000).decode("utf-8"))
        return data if res.status == 200 and isinstance(data, dict) else None
    except (OSError, http.client.HTTPException, ValueError):  # No answer in time, or not this app's answer.
        return None
    finally:
        conn.close()


def port_held_by_app() -> bool:
    """Whether the program on the port is another instance of this app: it answers /api/config in the app's shape."""
    answer = ask_port("GET", "/api/config")
    return answer is not None and {"settings", "models", "sessions_dir"} <= answer.keys()


def ask_for_window() -> str | None:
    """Ask the running instance to bring its window to the front, in place of a second one, and return its answer.

    "shown", "refused" (Windows did not let it: the window's button flashes in the taskbar), or "closing"
    (it is quitting, and lets go of the data soon). None if it did not answer in time.
    """
    ctypes.windll.user32.AllowSetForegroundWindow(-1)  # ASFW_ANY: this launch's right to come to the front is passed on.
    answer = ask_port("POST", "/api/show")
    return answer.get("window") if answer else None


RUNNING = f"{APP_NAME} はすでに起動しています．タスクバーのウィンドウを開いてください．"
STARTING = f"{APP_NAME} は起動の途中です．ウィンドウが開くまで，少し待ってください．"
PORT_TAKEN = f"{APP_NAME} を起動できませんでした．ほかのアプリが，{APP_NAME} の使うポートを使っています．"


def port_message() -> str:
    """Return what to tell the user when the port is taken (the port number goes to the log only).

    Reached when the mutex did not tell: the port is held by an instance of a version before the mutex,
    by one in another user's session, or by another program.
    """
    if port_held_by_app():
        log.info("port %s is held by another instance", PORT)
        return RUNNING
    log.warning("port %s is held by another program", PORT)
    return PORT_TAKEN


def updated_from() -> str | None:
    """Return the version this process replaced, when an update started it (--updated-from 0.3.0)."""
    args = sys.argv[1:]
    if "--updated-from" in args[:-1]:
        version = args[args.index("--updated-from") + 1]
        return version if parse_version(version) else None
    return None


REPLACE_WAIT = 10  # Seconds an updated exe waits for the process it replaces to let go


def wait_for_port() -> None:
    """Wait a little for the port to be freed by the process this one replaced (a version before the mutex)."""
    deadline = time.monotonic() + REPLACE_WAIT
    while port_in_use() and time.monotonic() < deadline:
        time.sleep(0.25)


_relaunched = threading.Lock()  # Held from the first try to start the updated exe


def relaunch() -> None:
    """Start the exe an update has put in place of this one, on its own.

    Once only: the shutdown and its watch (exit_if_stuck()) may both ask.
    """
    if not _relaunched.acquire(blocking=False):
        return
    # A fresh onefile instance: without this, the child may take this process's extraction folder
    # (sys._MEIPASS) as its own, and that folder is removed when this process exits.
    env = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
    try:
        subprocess.Popen([sys.executable, "--updated-from", VERSION], env=env, close_fds=True,
                         creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
    except OSError:
        log.exception("cannot start the updated exe")


def trust_windows() -> None:
    """Have Windows check the certificates of every HTTPS request (Gemini, GitHub), as a browser does.

    Windows fetches a root certificate it does not hold yet; Python's own check reads only the roots already there.
    """
    try:
        import truststore
    except ImportError:  # From source, before setup.bat has installed it again: Python's own check stays.
        log.warning("truststore is not installed; certificates are checked by Python")
        return
    truststore.inject_into_ssl()


def main() -> None:
    """Run the app until its window is closed."""
    setup_logging()
    previous = updated_from()
    log.info("%s %s starting%s", APP_NAME, VERSION, f" (updated from {previous})" if previous else "")
    close_splash_in_time()
    if not claim_instance(REPLACE_WAIT if previous else 0):
        # Another instance is the running one. It has a window to show once it serves; before that, it is starting.
        serving = port_in_use()
        answer = ask_for_window() if serving else None
        log.info("another instance is %s", f"running: {answer or 'no answer'}" if serving else "starting")
        if answer == "shown":
            close_splash()  # At once, not when the process has ended: the window that came to the front is what to see.
            return
        # One that is closing lets go soon, and this launch takes its place. One that does not answer may be
        # at the end of its closing.
        if answer == "refused" or not claim_instance(HANDOVER_WAIT if answer == "closing" else ENDING_WAIT):
            alert(RUNNING if serving else STARTING)
            return
    if previous:
        wait_for_port()
    if port_in_use():
        release_instance()  # This launch ends here: one that comes while the notice is up is told the same.
        alert(port_message())
        return

    trust_windows()
    from verba.controller import Controller
    from verba.server import make_server

    controller = Controller()
    dress = WindowDress()
    window = None
    quitting = threading.Event()
    leaving = threading.Event()  # The page has been asked to save and quit: the app quits within CLOSE_WAIT.
    in_browser = threading.Event()  # There is no window: the page is open in the browser (pywebview is missing).
    quit_lock = threading.Lock()

    def quit_app() -> None:
        """Stop recording, then close the window.

        The page asks for it once its edits are saved; ask_page_to_quit does, if the page does not answer.
        """
        with quit_lock:
            if quitting.is_set():
                return
            quitting.set()
        try:
            controller.stop()
        except Exception:  # noqa: BLE001  stop() has ended the session; the app must still close.
            log.exception("the recording did not stop cleanly")
        finally:
            if window is not None:
                threading.Thread(target=window.destroy, daemon=True).start()

    updated = threading.Event()

    def on_updated() -> None:
        """The new exe is in place: quit as on closing the window (the page saves its edits), then start it."""
        updated.set()
        if window is None:
            quit_app()
        else:
            ask_page_to_quit()

    def show() -> str:
        """Answer a second launch, which asks for this window in place of its own (ask_for_window())."""
        if leaving.is_set() or quitting.is_set():
            return "closing"
        if in_browser.is_set():  # The page is opened again, as there is no window to bring to the front.
            webbrowser.open(url)
            return "shown"
        if dress.hwnd is None:  # Not open yet: it comes to the front as it opens.
            return "shown"
        return "shown" if show_window(dress.hwnd) else "refused"

    updater = Updater(on_ready=on_updated)
    try:
        server = make_server(controller, PORT, on_quit=quit_app, on_theme=dress.wear, on_show=show,
                             updater=updater, updated_from=previous)
    except OSError:  # Nothing answers on the port, yet it cannot be bound (reserved by Windows, for one).
        log.exception("cannot bind port %s", PORT)
        controller.shutdown()
        release_instance()
        alert(PORT_TAKEN)
        return
    threading.Thread(target=server.serve_forever, name="http", daemon=True).start()
    url = f"http://127.0.0.1:{PORT}/"
    log.info("serving %s", url)
    updater.start()  # The exe only: clears what the last update left and looks for a newer release.

    try:
        import webview
    except ImportError:
        in_browser.set()
        webbrowser.open(url)
        threading.Event().wait()
        return

    def ask_page_to_quit() -> None:
        """Hand the closing to the page, which saves an edit in progress and then calls /api/quit.

        While recording the page asks first, so the recording is not stopped by accident. Otherwise a page
        that cannot answer (not loaded, or stuck) does not keep the window open.
        """
        recording = controller.recording()
        if not recording:
            leaving.set()
        function = "confirmQuit" if recording else "saveAndQuit"
        try:
            asked = window.evaluate_js(f"window.{function} ? (void {function}(), true) : false")
        except Exception:  # noqa: BLE001  Whatever went wrong, the app must still close.
            log.exception("cannot ask the page to quit")
            asked = False
        if not recording and not (asked and quitting.wait(CLOSE_WAIT)):
            log.warning("the page did not answer the closing: quitting without it")
            quit_app()

    settings = controller.settings

    def on_closing() -> bool:
        # The first request is held back and passed to the page; the window closes when quit_app destroys it.
        if quitting.is_set():
            try:  # While the window still has its size
                settings.update(window_state(dress.hwnd))
            except Exception:  # noqa: BLE001  The next launch opens as the one before; the app must still close.
                log.exception("cannot remember the window's size")
            return True
        threading.Thread(target=ask_page_to_quit, name="closing", daemon=True).start()
        return False

    x, y, width, height = window_bounds(settings.get("window_width"), settings.get("window_height"))
    # The background is what the window shows until the page paints.
    background = palette(settings.get("theme"))["bg"]
    window = webview.create_window(APP_NAME, url, x=x, y=y, width=width, height=height, min_size=MIN_SIZE,
                                   maximized=settings.get("window_maximized"), background_color=background)
    window.events.closing += on_closing
    window.events.loaded += close_splash

    def on_before_show() -> None:  # On the window's thread, before it first appears
        dress.attach(window)
        dress.wear(settings.get("theme"))

    window.events.before_show += on_before_show
    try:
        # The web view's storage goes in the data folder too; nothing is written on the PC (%APPDATA%).
        webview.start(private_mode=False, storage_path=str(WEBVIEW_DIR))
    finally:
        log.info("shutting down")
        done = threading.Event()
        exit_if_stuck(done, updated)
        controller.shutdown()
        server.shutdown()
        server.server_close()
        release_instance()  # The updated exe waits for it.
        done.set()
        if updated.is_set():
            relaunch()


if __name__ == "__main__":
    main()
