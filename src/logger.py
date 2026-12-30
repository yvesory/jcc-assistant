from __future__ import annotations

import logging
import sys
import threading
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Callable, Optional

from src.config import BASE_DIR

LOG_DIR = BASE_DIR / "logs"
LOG_FILE = LOG_DIR / "app.log"

_LOGGER: Optional[logging.Logger] = None


def get_logger() -> logging.Logger:
    global _LOGGER
    if _LOGGER is not None:
        return _LOGGER
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("jcc_assistant")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        handler = RotatingFileHandler(
            LOG_FILE,
            maxBytes=1_000_000,
            backupCount=2,
            encoding="utf-8",
        )
        fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(threadName)s: %(message)s")
        handler.setFormatter(fmt)
        logger.addHandler(handler)
    _LOGGER = logger
    return logger


def install_exception_hooks(on_error: Optional[Callable[[str], None]] = None) -> None:
    """接管主线程与子线程未捕获异常，写入 logs/app.log 并回调 UI/托盘提醒。"""
    logger = get_logger()

    def _handle(exc_type, exc_value, exc_tb, source: str) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        tb_text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        logger.error("未捕获异常 (%s):\n%s", source, tb_text)
        if on_error is not None:
            try:
                on_error(f"{exc_type.__name__}: {exc_value}")
            except Exception:
                pass

    sys.excepthook = lambda t, v, tb: _handle(t, v, tb, "main")

    def _thread_hook(args: threading.ExceptHookArgs) -> None:
        tname = args.thread.name if args.thread else "unknown"
        _handle(args.exc_type, args.exc_value, args.exc_traceback, f"thread:{tname}")

    threading.excepthook = _thread_hook
