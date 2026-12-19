"""Unit tests for centralized application logging."""

from __future__ import annotations

import logging

import pytest

from src.logger import APP_LOGGER_NAME, configure_logging, get_logger, parse_log_level


@pytest.fixture(autouse=True)
def reset_app_logger() -> None:
    """Remove handlers from the shared logger before and after each test."""
    logger = logging.getLogger(APP_LOGGER_NAME)
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)
    yield
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)


def test_parse_log_level_accepts_case_insensitive_names() -> None:
    """Valid log level strings map to standard Python logging levels."""
    assert parse_log_level("debug") == logging.DEBUG
    assert parse_log_level(" INFO ") == logging.INFO
    assert parse_log_level("Warning") == logging.WARNING


def test_configure_logging_prevents_duplicate_handlers(tmp_path) -> None:
    """Repeated calls (such as Streamlit reruns) do not stack duplicate handlers."""
    first = configure_logging("INFO", log_to_file=True, log_dir=tmp_path)
    second = configure_logging("DEBUG", log_to_file=True, log_dir=tmp_path)

    assert first is second
    assert len(first.handlers) == 2
    assert first.level == logging.DEBUG
    assert first.propagate is False


def test_get_logger_creates_namespaced_child_and_logs(tmp_path, capsys) -> None:
    """Child loggers inherit the configured app level and emit formatted messages."""
    configure_logging("INFO")
    child = get_logger("src.config")
    child.info("Configuration loaded")

    captured = capsys.readouterr()
    assert child.name == "andaaz_se.src.config"
    assert "Configuration loaded" in captured.out
