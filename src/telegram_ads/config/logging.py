"""Logging configuration bootstrap."""

from __future__ import annotations

import logging


def configure_logging() -> logging.Logger:
    """Configure and return the project logger."""

    logger = logging.getLogger("telegram_ads")
    if not logger.handlers:
        handler = logging.StreamHandler()
        formatter = logging.Formatter(
            "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
        )
        handler.setFormatter(formatter)
        logger.addHandler(handler)

    logger.setLevel(logging.INFO)
    logger.propagate = False
    return logger

