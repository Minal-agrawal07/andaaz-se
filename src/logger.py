"""Centralized logging configuration for Andaaz Se.

Designed to be safe across Streamlit reruns by avoiding duplicate handlers.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

APP_LOGGER_NAME = "andaaz_se"
VALID_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
_LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def parse_log_level(level: str) -> int:
    """Validate and convert a log level name into a logging level integer."""
    normalized = level.strip().upper()
    if normalized not in VALID_LOG_LEVELS:
        valid_str = ", ".join(VALID_LOG_LEVELS)
        raise ValueError(f"Invalid LOG_LEVEL '{level}'. Expected one of: {valid_str}.")
    return getattr(logging, normalized)


def configure_logging(
    level: str = "INFO",
    *,
    log_to_file: bool = False,
    log_dir: str | Path = "logs",
) -> logging.Logger:
    """Configure the shared application logger without duplicating handlers."""
    numeric_level = parse_log_level(level)
    logger = logging.getLogger(APP_LOGGER_NAME)
    logger.setLevel(numeric_level)
    # Prevent messages from bubbling up to Python's root logger (avoids duplicate lines in Streamlit).
    logger.propagate = False

    formatter = logging.Formatter(fmt=_LOG_FORMAT, datefmt=_DATE_FORMAT)

    if not any(isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler) for h in logger.handlers):
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setFormatter(formatter)
        logger.addHandler(console_handler)

    if log_to_file and not any(isinstance(h, logging.FileHandler) for h in logger.handlers):
        target_dir = Path(log_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(target_dir / "andaaz_se.log", encoding="utf-8")
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)

    for handler in logger.handlers:
        handler.setLevel(numeric_level)

    return logger


def get_logger(name: str | None = None) -> logging.Logger:
    """Return the root app logger or a namespaced child logger."""
    root_logger = logging.getLogger(APP_LOGGER_NAME)
    if not root_logger.handlers:
        configure_logging()

    if not name or name == APP_LOGGER_NAME:
        return root_logger

    clean_name = name.removeprefix(f"{APP_LOGGER_NAME}.")
    return root_logger.getChild(clean_name)
