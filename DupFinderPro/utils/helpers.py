import os
import shutil
import subprocess  # nosec B404
import sys
from typing import Optional


def win_long_path(path: str) -> str:
    """Adds the Windows extended-length path prefix (`\\\\?\\`) for paths >= 248 chars.

    NOTE: Never pass the returned path to `send2trash` (Windows Shell APIs reject `\\\\?\\`).
    """
    if not isinstance(path, str) or not path or os.name != "nt":
        return path
    if path.startswith("\\\\?\\") or path.startswith("\\\\.\\"):
        return path
    abs_path = os.path.abspath(path)
    if len(abs_path) < 248:
        return path
    if abs_path.startswith("\\\\"):
        return "\\\\?\\UNC\\" + abs_path.lstrip("\\")
    return "\\\\?\\" + abs_path


def strip_win_long_path(path: str) -> str:
    """Reverses `win_long_path()` safely for both local (`\\\\?\\C:\\...`) and UNC (`\\\\?\\UNC\\server\\share\\...`) paths."""
    if not isinstance(path, str) or not path:
        return path
    if path.startswith("\\\\?\\UNC\\") or path.startswith("\\\\?\\unc\\"):
        return "\\\\" + path[8:]
    if path.startswith("\\\\?\\"):
        return path[4:]
    return path


def format_bytes(size_in_bytes: int) -> str:
    """Converts bytes into a human-readable format (KB, MB, GB)."""
    if not isinstance(size_in_bytes, (int, float)):
        return "0 B"
    
    size_in_bytes = int(size_in_bytes)
    
    if size_in_bytes < 1024:
        return f"{size_in_bytes} B"
    if size_in_bytes < 1024**2:
        return f"{size_in_bytes / 1024:.2f} KB"
    if size_in_bytes < 1024**3:
        return f"{size_in_bytes / 1024**2:.2f} MB"
    return f"{size_in_bytes / 1024**3:.2f} GB"


def truncate_path(path: str, max_len: int = 100) -> str:
    """Shortens a long file path with an ellipsis in the middle."""
    if not isinstance(path, str):
        return ""
    
    if len(path) <= max_len:
        return path
    
    start_len = max_len // 2 - 5
    end_len = max_len // 2 - 5
    
    return f"{path[:start_len]}...{path[-end_len:]}"


def safe_file_operation(operation, *args, **kwargs) -> tuple[bool, Optional[str]]:
    """
    Safely performs a file operation and returns (success, error_message).
    
    Args:
        operation: Callable file operation
        *args: Arguments for the operation
        **kwargs: Keyword arguments for the operation
    
    Returns:
        Tuple of (success: bool, error_message: Optional[str])
    """
    import logging
    try:
        operation(*args, **kwargs)
        return True, None
    except PermissionError as e:
        error_msg = f"Permission denied: {e}"
        logging.error(error_msg)
        return False, error_msg
    except FileNotFoundError as e:
        error_msg = f"File not found: {e}"
        logging.error(error_msg)
        return False, error_msg
    except Exception as e:
        error_msg = f"Unexpected error: {e}"
        logging.error(error_msg)
        return False, error_msg


def open_path_in_os(path: str) -> bool:
    """Opens a file or folder with the OS default handler (Windows/macOS/Linux)."""
    if not isinstance(path, str) or not path.strip() or "\x00" in path:
        return False
    target = path.strip()
    try:
        if os.name == "nt":
            startfile = getattr(os, "startfile", None)
            if startfile is None:
                return False
            startfile(target)
            return True
        if sys.platform == "darwin":
            subprocess.Popen(["open", target], shell=False)  # nosec B603, B607
            return True
        opener = shutil.which("xdg-open")
        if opener is None or not opener:
            return False
        subprocess.Popen([str(opener), target], shell=False)  # nosec B603
        return True
    except OSError:
        return False


def reveal_path_in_file_manager(path: str) -> bool:
    """Reveals a file or folder in the native OS file manager (Windows/macOS/Linux)."""
    if not isinstance(path, str) or not path.strip() or "\x00" in path:
        return False
    target = path.strip()
    try:
        if os.name == "nt":
            norm = os.path.abspath(os.path.normpath(target))
            cmd = ["explorer", norm] if os.path.isdir(norm) else ["explorer", "/select,", norm]
            subprocess.Popen(  # nosec B603, B607
                cmd,
                shell=False,
            )
            return True
        if sys.platform == "darwin":
            subprocess.Popen(["open", "-R", target], shell=False)  # nosec B603, B607
            return True
    except OSError:
        return False

    for fm, extra_args in (
        ("nautilus", ["--select", target]),
        ("dolphin", ["--select", target]),
        ("nemo", [target]),
        ("thunar", [target]),
    ):
        binary = shutil.which(fm)
        if binary:
            try:
                subprocess.Popen([binary, *extra_args], shell=False)  # nosec B603
                return True
            except OSError:
                continue

    opener = shutil.which("xdg-open")
    if not opener:
        return False
    parent = target if os.path.isdir(target) else (os.path.dirname(target) or ".")
    try:
        subprocess.Popen([opener, parent], shell=False)  # nosec B603
        return True
    except OSError:
        return False
