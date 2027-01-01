"""Launcher for GlassBox Photo (formerly DupFinder Pro) — FastAPI + pywebview with browser fallback."""

import argparse
import http.client
import json
import logging
import logging.handlers
import multiprocessing
import os

# Cap BLAS/OpenMP thread pools before numpy/cv2/onnxruntime load so OpenBLAS
# does not pre-allocate gigabytes of per-thread commit buffers on Windows.
for _blas_env_var in (
    "OPENBLAS_NUM_THREADS",
    "OMP_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
):
    os.environ.setdefault(_blas_env_var, "2")
import secrets
import socket
import sys
import threading
import time
from typing import Any, Mapping, MutableMapping, Optional
import urllib.parse
import webbrowser

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from config import APP_NAME, APP_VERSION, INSTANCE_LOCK_FILE, LOG_FILE


def create_app(*args: Any, **kwargs: Any) -> Any:
    """Lazy wrapper around `web_api.server.create_app` to keep launcher startup fast."""
    from web_api.server import create_app as _create_app

    return _create_app(*args, **kwargs)


def _find_free_port(host: str = "127.0.0.1") -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return int(s.getsockname()[1])


def _is_pid_alive(pid: int) -> bool:
    """Returns True if a process with the given PID appears to be running."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if os.name == "nt":
        try:
            import ctypes

            windll = getattr(ctypes, "windll", None)
            if windll is None:
                return True
            process_query_limited_info = 0x1000
            handle = windll.kernel32.OpenProcess(process_query_limited_info, False, pid)
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong(0)
                if windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    still_active = 259
                    return exit_code.value == still_active
                return True
            finally:
                windll.kernel32.CloseHandle(handle)
        except Exception:
            return True
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _try_handoff_to_running_instance(
    folders: list[str],
    reverse_image: Optional[str] = None,
    lock_file: str = INSTANCE_LOCK_FILE,
) -> bool:
    """Checks for an active single-instance server and hands off `folders` / `reverse_image` if reachable."""
    if not lock_file or not os.path.isfile(lock_file):
        return False
    try:
        with open(lock_file, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError, ValueError):
        return False
    if not isinstance(data, dict):
        return False

    pid = data.get("pid")
    if isinstance(pid, int) and not isinstance(pid, bool) and not _is_pid_alive(pid):
        try:
            os.remove(lock_file)
        except OSError:
            pass
        return False

    port = data.get("port")
    token = data.get("token")
    if (
        not isinstance(port, int)
        or isinstance(port, bool)
        or not (1 <= port <= 65535)
        or not isinstance(token, str)
        or not token.strip()
    ):
        return False

    conn = None
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=0.8)
        conn.request("GET", "/api/version")
        ver_resp = conn.getresponse()
        ver_resp.read()
        if ver_resp.status != 200:
            return False

        payload_dict: dict[str, Any] = {"folders": list(folders), "token": token}
        if reverse_image:
            payload_dict["reverse_image"] = reverse_image
        body = json.dumps(payload_dict).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Origin": f"http://127.0.0.1:{port}",
        }
        conn.request("POST", "/api/instance/focus", body=body, headers=headers)
        focus_resp = conn.getresponse()
        raw_body = focus_resp.read()
        if focus_resp.status != 200:
            return False
        resp_data: dict[str, Any] = {}
        try:
            parsed = json.loads(raw_body.decode("utf-8", errors="ignore"))
            if isinstance(parsed, dict):
                resp_data = parsed
        except ValueError:
            resp_data = {}
        # On a plain launch (no folders/reverse-image payload), only hand off if the
        # existing instance actually has a live desktop window it could restore/focus.
        if not folders and not reverse_image and resp_data.get("focused") is False:
            logging.getLogger(__name__).info(
                "Existing instance PID=%s (port=%s) has no focusable window; starting fresh instance.",
                pid,
                port,
            )
            return False
        logging.getLogger(__name__).info(
            "Handed off launch to running instance PID=%s on port %s", pid, port
        )
        return True
    except Exception:
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _write_instance_lock(
    host: str,
    port: int,
    token: str,
    lock_file: str = INSTANCE_LOCK_FILE,
) -> None:
    """Atomically writes the running instance metadata to `lock_file`."""
    try:
        parent = os.path.dirname(lock_file)
        if parent:
            os.makedirs(parent, exist_ok=True)
        payload = {
            "host": host,
            "port": port,
            "token": token,
            "pid": os.getpid(),
        }
        tmp_path = f"{lock_file}.{os.getpid()}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        os.replace(tmp_path, lock_file)
    except OSError as e:
        logging.getLogger(__name__).warning("Failed to write instance lock %s: %s", lock_file, e)


def _cleanup_instance_lock(lock_file: str = INSTANCE_LOCK_FILE) -> None:
    """Removes `lock_file` on shutdown only if it belongs to the current PID."""
    if not lock_file or not os.path.isfile(lock_file):
        return
    try:
        with open(lock_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("pid") == os.getpid():
            os.remove(lock_file)
    except (OSError, json.JSONDecodeError, ValueError):
        pass


def _wait_for_server(
    url: str,
    timeout: float = 10.0,
    server_thread: Optional[threading.Thread] = None,
) -> bool:
    deadline = time.monotonic() + timeout
    parsed = urllib.parse.urlparse(url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 80
    while time.monotonic() < deadline:
        if server_thread is not None and not server_thread.is_alive():
            return False
        conn = None
        try:
            conn = http.client.HTTPConnection(host, port, timeout=1.0)
            conn.request("GET", "/api/version")
            resp = conn.getresponse()
            resp.read()
            if resp.status == 200:
                return True
        except Exception:
            time.sleep(0.1)
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
    return False


def detect_linux_display_env(env: Optional[Mapping[str, str]] = None) -> dict[str, Any]:
    """Inspects Linux Wayland/X11/AppImage/Flatpak/Headless display environment (v9.22.2)."""
    e = os.environ if env is None else env
    wayland_display = str(e.get("WAYLAND_DISPLAY") or "").strip()
    x11_display = str(e.get("DISPLAY") or "").strip()
    session_type = str(e.get("XDG_SESSION_TYPE") or "").strip().lower()
    is_wayland = bool(wayland_display) or session_type == "wayland"
    is_x11 = bool(x11_display)
    is_headless = (not is_wayland) and (not is_x11)
    is_appimage = bool(str(e.get("APPIMAGE") or "").strip() or str(e.get("GLASSBOX_APPIMAGE") or "").strip() == "1")
    is_flatpak = bool(str(e.get("FLATPAK_ID") or "").strip())
    return {
        "session_type": session_type or ("wayland" if is_wayland else ("x11" if is_x11 else "headless")),
        "is_wayland": is_wayland,
        "is_x11": is_x11,
        "is_headless": is_headless,
        "is_appimage": is_appimage,
        "is_flatpak": is_flatpak,
    }


def configure_linux_webview_env(env: Optional[MutableMapping[str, str]] = None) -> dict[str, str]:
    """Applies safe WebKitGTK environment defaults on Wayland/AppImage to avoid blank GPU frames."""
    target = os.environ if env is None else env
    info = detect_linux_display_env(target)
    applied: dict[str, str] = {}
    if (info["is_wayland"] or info["is_appimage"]) and "WEBKIT_DISABLE_DMABUF_RENDERER" not in target:
        target["WEBKIT_DISABLE_DMABUF_RENDERER"] = "1"
        applied["WEBKIT_DISABLE_DMABUF_RENDERER"] = "1"
    return applied


def _is_rect_on_active_monitor(x: int, y: int, width: int, height: int) -> bool:
    """Returns True if the given window rectangle & titlebar point are on an active monitor (Windows Win32)."""
    if os.name != "nt":
        return True
    try:
        import ctypes

        class _RECT(ctypes.Structure):
            _fields_ = [
                ("left", ctypes.c_long),
                ("top", ctypes.c_long),
                ("right", ctypes.c_long),
                ("bottom", ctypes.c_long),
            ]

        class _POINT(ctypes.Structure):
            _fields_ = [
                ("x", ctypes.c_long),
                ("y", ctypes.c_long),
            ]

        w = max(1, width)
        h = max(1, height)
        rect = _RECT(x, y, x + w, y + h)
        title_pt = _POINT(x + min(40, w // 2), y + min(20, h // 2))
        monitor_default_to_null = 0
        windll = getattr(ctypes, "windll", None)
        if windll is None:
            return True
        hmon_rect = windll.user32.MonitorFromRect(
            ctypes.byref(rect), monitor_default_to_null
        )
        if not hmon_rect:
            return False
        hmon_pt = windll.user32.MonitorFromPoint(title_pt, monitor_default_to_null)
        return bool(hmon_pt)
    except Exception:
        return True


def _show_fatal_error_dialog(title: str, message: str) -> None:
    """Shows a native fatal-error dialog on Windows (with stderr fallback on other platforms)."""
    if os.name == "nt":
        try:
            import ctypes

            windll = getattr(ctypes, "windll", None)
            if windll is not None:
                mb_iconerror = 0x00000010
                windll.user32.MessageBoxW(0, message, title, mb_iconerror)
                return
        except Exception:
            pass
    try:
        print(f"{title}: {message}", file=sys.stderr)
    except Exception:
        pass


def _run_browser_fallback(
    url: str,
    server_thread: threading.Thread,
    reason: Optional[str] = None,
) -> None:
    """Opens the local UI in the default system browser and blocks until server exit or Ctrl+C."""
    if reason:
        logging.getLogger(__name__).info(
            "Opening %s in system browser (%s): %s", APP_NAME, reason, url
        )
    print(f"{APP_NAME} {APP_VERSION} running at {url} (Press Ctrl+C to stop)")
    webbrowser.open(url)
    while server_thread.is_alive():
        time.sleep(0.5)


def _configure_logging() -> None:
    try:
        os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(
            LOG_FILE,
            maxBytes=5 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
            handlers=[handler],
        )
    except OSError:
        logging.basicConfig(level=logging.INFO)
    # Guard against Windows console handle OSError(22, Invalid argument) on StreamHandler.flush()
    _orig_stream_flush = logging.StreamHandler.flush

    def _safe_stream_flush(self: logging.StreamHandler) -> None:
        try:
            _orig_stream_flush(self)
        except OSError:
            pass

    logging.StreamHandler.flush = _safe_stream_flush  # type: ignore[method-assign]


def main() -> None:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} {APP_VERSION}")
    parser.add_argument(
        "--browser",
        action="store_true",
        help="Open the UI in the default system browser instead of a pywebview desktop window.",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=0,
        help="Optional localhost port (0 = auto-select free port).",
    )
    parser.add_argument(
        "--folder",
        action="append",
        default=[],
        help="Initial folder path to pre-populate in the UI (may be specified multiple times).",
    )
    parser.add_argument(
        "--reverse-image",
        default=None,
        help="Single image path to launch Reverse Image Search.",
    )
    parser.add_argument(
        "--new-instance",
        action="store_true",
        help="Always launch a fresh instance instead of handing off to an already-running window.",
    )
    args = parser.parse_args()

    initial_folders: list[str] = []
    seen_folders: set[str] = set()
    for raw_folder in args.folder:
        if not raw_folder or not raw_folder.strip():
            continue
        cleaned = raw_folder.strip().strip('"').strip("'")
        if not cleaned:
            continue
        norm = os.path.normpath(os.path.abspath(cleaned))
        if os.path.isdir(norm) and norm not in seen_folders:
            seen_folders.add(norm)
            initial_folders.append(norm)

    initial_reverse_image: Optional[str] = None
    if isinstance(args.reverse_image, str) and args.reverse_image.strip():
        cleaned_img = args.reverse_image.strip().strip('"').strip("'")
        if cleaned_img:
            norm_img = os.path.normpath(os.path.abspath(cleaned_img))
            if os.path.isfile(norm_img):
                initial_reverse_image = norm_img

    _configure_logging()
    _log = logging.getLogger(__name__)
    _t_launch = time.perf_counter()
    _log.info(
        "Launching %s v%s (pid=%d, browser=%s, new_instance=%s)",
        APP_NAME,
        APP_VERSION,
        os.getpid(),
        bool(args.browser),
        bool(args.new_instance),
    )

    if args.port == 0 and not args.new_instance and _try_handoff_to_running_instance(
        initial_folders,
        reverse_image=initial_reverse_image,
    ):
        _log.info("Launch handed off to existing %s instance; exiting.", APP_NAME)
        return

    # Defer heavy FastAPI / uvicorn / backend imports until we know this instance will launch
    import uvicorn
    from web_api.server import create_app

    # In PyInstaller --windowed mode on Windows, sys.stdout/sys.stderr can be None,
    # which causes uvicorn's default logging formatter (isatty()) to crash on startup.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    host = "127.0.0.1"
    port = args.port if args.port > 0 else _find_free_port(host)
    url = f"http://{host}:{port}"

    token = secrets.token_hex(16)
    app = create_app(
        initial_folders=initial_folders,
        initial_reverse_image=initial_reverse_image,
        instance_token=token,
    )
    ctx: Any = app.state.ctx
    config = uvicorn.Config(app, host=host, port=port, log_level="warning", log_config=None)
    server = uvicorn.Server(config)

    server_thread = threading.Thread(target=server.run, daemon=True, name="dupfinder-uvicorn")
    server_thread.start()

    if not _wait_for_server(url, timeout=12.0, server_thread=server_thread):
        err_msg = (
            f"The local {APP_NAME} server failed to start on {url}.\n\n"
            f"Please check if a firewall or antivirus blocked localhost connections, "
            f"or inspect the log file:\n{LOG_FILE}"
        )
        _log.error("%s server failed to start on %s (server_alive=%s)", APP_NAME, url, server_thread.is_alive())
        _show_fatal_error_dialog(f"{APP_NAME} — Startup Error", err_msg)
        server.should_exit = True
        ctx.shutdown()
        sys.exit(1)

    _log.info(
        "Local server ready on %s in %.2fs",
        url,
        time.perf_counter() - _t_launch,
    )
    _write_instance_lock(host=host, port=port, token=token)

    use_webview = not args.browser
    webview_mod: Any = None
    webview_fallback_reason: Optional[str] = None
    if use_webview and sys.platform.startswith("linux"):
        linux_env = detect_linux_display_env()
        if linux_env["is_headless"]:
            use_webview = False
            webview_fallback_reason = (
                "headless Linux session (neither DISPLAY nor WAYLAND_DISPLAY set)"
            )
        else:
            configure_linux_webview_env()
    if use_webview:
        try:
            import webview as _webview  # type: ignore[import-untyped]

            webview_mod = _webview
        except ImportError as exc:
            use_webview = False
            webview_fallback_reason = f"pywebview not installed: {exc}"
        except Exception as exc:
            if sys.platform.startswith("linux"):
                use_webview = False
                webview_fallback_reason = f"pywebview import failed on Linux: {exc}"
            else:
                raise

    geom_lock = threading.Lock()
    pending_geom: dict[str, int] = {}
    geom_timer: list[Optional[threading.Timer]] = [None]

    def _flush_geometry_save() -> None:
        with geom_lock:
            timer = geom_timer[0]
            if timer is not None:
                timer.cancel()
                geom_timer[0] = None
            to_save = dict(pending_geom)
            pending_geom.clear()
        if to_save:
            try:
                ctx.update_window_geometry(**to_save)
            except Exception as exc:
                logging.getLogger(__name__).debug("Window geometry save skipped: %s", exc)

    def _schedule_geometry_save(**kwargs: int) -> None:
        with geom_lock:
            pending_geom.update(kwargs)
            timer = geom_timer[0]
            if timer is not None:
                timer.cancel()
            new_timer = threading.Timer(0.35, _flush_geometry_save)
            new_timer.daemon = True
            geom_timer[0] = new_timer
            new_timer.start()

    try:
        if use_webview and webview_mod is not None:
            saved_settings = ctx.get_settings()
            win_width = int(saved_settings.get("window_width") or 1440)
            win_height = int(saved_settings.get("window_height") or 900)
            win_x = saved_settings.get("window_x")
            win_y = saved_settings.get("window_y")

            win_kwargs: dict[str, Any] = {
                "width": win_width,
                "height": win_height,
                "min_size": (1024, 680),
            }
            if win_x is not None and win_y is not None:
                xi, yi = int(win_x), int(win_y)
                if _is_rect_on_active_monitor(xi, yi, win_width, win_height):
                    win_kwargs["x"] = xi
                    win_kwargs["y"] = yi

            def _on_resized(width: int, height: int) -> None:
                _schedule_geometry_save(width=width, height=height)

            def _on_moved(x: int, y: int) -> None:
                _schedule_geometry_save(x=x, y=y)

            def _on_closing() -> None:
                try:
                    ctx.webview_window = None
                    ctx.mark_closing()
                except Exception:
                    pass
                _cleanup_instance_lock()

            fallback_to_browser = False
            try:
                window = webview_mod.create_window(
                    f"{APP_NAME} v{APP_VERSION}",
                    url,
                    **win_kwargs,
                )
                ctx.webview_window = window

                if window is not None:
                    try:
                        window.events.resized += _on_resized
                        window.events.moved += _on_moved
                        window.events.closing += _on_closing
                        window.events.closed += _on_closing
                    except Exception as exc:
                        logging.getLogger(__name__).debug("Could not attach webview geometry events: %s", exc)

                _log.info("Opening desktop window (%dx%d)", win_width, win_height)
                start_kwargs: dict[str, Any] = {}
                if os.name == "nt":
                    wv_profile = os.path.join(os.path.dirname(INSTANCE_LOCK_FILE), "webview_profile")
                    try:
                        os.makedirs(wv_profile, exist_ok=True)
                        start_kwargs["private_mode"] = False
                        start_kwargs["storage_path"] = wv_profile
                    except OSError:
                        pass
                webview_mod.start(**start_kwargs)
                _log.info("Desktop window closed cleanly.")
            except Exception as exc:
                if sys.platform.startswith("linux"):
                    ctx.webview_window = None
                    fallback_to_browser = True
                    webview_fallback_reason = f"pywebview GUI backend unavailable on Linux: {exc}"
                else:
                    logging.getLogger(__name__).exception("PyWebView failed to start")
                    _show_fatal_error_dialog(
                        f"{APP_NAME} — Window Startup Error",
                        (
                            f"Could not open the desktop window ({exc}).\n\n"
                            f"On Windows, {APP_NAME} requires the Microsoft Edge WebView2 Runtime.\n"
                            "Please install the Microsoft Edge WebView2 Runtime, or launch with the "
                            f"--browser flag to open {APP_NAME} in your default web browser.\n\n"
                            f"Log file:\n{LOG_FILE}"
                        ),
                    )
                    sys.exit(1)

            if fallback_to_browser:
                _run_browser_fallback(url, server_thread, reason=webview_fallback_reason)
        else:
            _run_browser_fallback(url, server_thread, reason=webview_fallback_reason)
    except KeyboardInterrupt:
        pass
    except Exception:
        logging.getLogger(__name__).exception("Unhandled error in %s launcher", APP_NAME)
        raise
    finally:
        try:
            ctx.mark_closing()
        except Exception:
            pass
        _cleanup_instance_lock()
        _flush_geometry_save()
        server.should_exit = True
        ctx.shutdown()
        server_thread.join(timeout=1.5)
        if server_thread.is_alive():
            server.force_exit = True
            server_thread.join(timeout=1.0)
        _log.info("%s shutdown complete (pid=%d).", APP_NAME, os.getpid())


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
