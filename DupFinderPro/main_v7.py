"""Backward-compatible launcher shim forwarding to `main.py`."""

import multiprocessing
import os
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from main import (  # noqa: F401, E402
    APP_VERSION,
    INSTANCE_LOCK_FILE,
    LOG_FILE,
    _cleanup_instance_lock,
    _configure_logging,
    _find_free_port,
    _try_handoff_to_running_instance,
    _wait_for_server,
    _write_instance_lock,
    create_app,
    main,
)

__all__ = [
    "APP_VERSION",
    "BASE_DIR",
    "INSTANCE_LOCK_FILE",
    "LOG_FILE",
    "_cleanup_instance_lock",
    "_configure_logging",
    "_find_free_port",
    "_try_handoff_to_running_instance",
    "_wait_for_server",
    "_write_instance_lock",
    "create_app",
    "main",
]

if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
