import os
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