"""Logging to <plugin folder>/logs/plugin.log (next to the exe when packaged) and the console.

Derived from the MiraboxSpace StreamDock-Plugin-SDK (SDPythonSDK, MIT). See THIRD_PARTY_NOTICES.md.
"""

from __future__ import annotations

import logging
import os
import sys
from logging.handlers import RotatingFileHandler

_FORMAT = "%(asctime)s - %(levelname)s - %(message)s"


def _log_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.join(os.path.dirname(sys.executable), "logs")
    root = os.path.abspath(__file__)
    for _ in range(6):  # runtime, streamdock, adapters, system_monitor, src: the repository root
        root = os.path.dirname(root)
    return os.path.join(root, "logs")


def _build() -> logging.Logger:
    logger = logging.getLogger("SystemMonitor")
    logger.setLevel(logging.INFO)
    if logger.handlers:
        return logger
    if sys.stderr is not None:  # the windowed exe has no console
        console = logging.StreamHandler()
        console.setFormatter(logging.Formatter(_FORMAT))
        logger.addHandler(console)
    try:
        os.makedirs(_log_dir(), exist_ok=True)
        file = RotatingFileHandler(
            os.path.join(_log_dir(), "plugin.log"), maxBytes=1_000_000, backupCount=2, encoding="utf-8"
        )
        file.setFormatter(logging.Formatter(_FORMAT))
        logger.addHandler(file)
    except OSError as e:
        logger.warning(f"no log file: {e}")
    return logger


class Logger:
    _logger: logging.Logger | None = None

    @classmethod
    def get(cls) -> logging.Logger:
        if cls._logger is None:
            cls._logger = _build()
        return cls._logger

    @classmethod
    def info(cls, message: str) -> None:
        cls.get().info(message)

    @classmethod
    def warning(cls, message: str) -> None:
        cls.get().warning(message)

    @classmethod
    def error(cls, message: str) -> None:
        cls.get().error(message)
