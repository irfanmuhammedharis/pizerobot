"""
logger.py — Centralised logging for the Pi Zero Voice Assistant Robot.

Usage:
    from robot_assistant.logger import get_logger
    log = get_logger(__name__)
    log.info("Ready.")

Log files rotate at 1 MB, keeping 3 backups.  Both a rotating file and a
console handler are attached so you can follow along via stdout/systemd.
"""

import logging
import os
from logging.handlers import RotatingFileHandler


def get_logger(name: str) -> logging.Logger:
    """Return a module-level logger, creating handlers on first call."""
    from robot_assistant import config  # lazy import avoids circular deps

    logger = logging.getLogger(name)

    # Attach handlers only once per logger name.
    if logger.handlers:
        return logger

    level = getattr(logging, config.LOG_LEVEL, logging.INFO)
    logger.setLevel(level)

    fmt = logging.Formatter(
        fmt="%(asctime)s [%(levelname)-8s] %(name)s — %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # Console handler — visible in terminal / systemd journal.
    console = logging.StreamHandler()
    console.setLevel(level)
    console.setFormatter(fmt)
    logger.addHandler(console)

    # Rotating file handler.
    log_dir = os.path.dirname(config.LOG_FILE)
    if log_dir:
        os.makedirs(log_dir, exist_ok=True)

    try:
        file_handler = RotatingFileHandler(
            config.LOG_FILE,
            maxBytes=1 * 1024 * 1024,  # 1 MB
            backupCount=3,
            encoding="utf-8",
        )
        file_handler.setLevel(level)
        file_handler.setFormatter(fmt)
        logger.addHandler(file_handler)
    except OSError as exc:
        logger.warning("Cannot open log file %s: %s", config.LOG_FILE, exc)

    # Prevent duplicate log lines if the root logger also has handlers.
    logger.propagate = False

    return logger
