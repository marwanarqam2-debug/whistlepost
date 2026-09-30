"""Structured operational logging: one JSON object per line.

The audit log inside the database is the record of who changed
what; this is its operational mirror for the person running the
railway's systems.  Set ``WHISTLEPOST_LOG`` to a file path (or
``stderr``) and every mutation's audit write, and every refused
command, is also emitted as a JSON line -- timestamp, level,
actor, action, entity -- that log tooling can parse without
scraping prose.  Unset, nothing is logged and the CLI behaves
exactly as before: logging is opt-in, never a surprise file.

Log files are created ``0600`` like the database, because actor
names and actions are the railway's business.  The log is a
mirror, not a second record: if it cannot be written, the
command fails loudly at startup rather than pretending.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ENV_VAR = "WHISTLEPOST_LOG"
LOGGER_NAME = "whistlepost"
_configured_for: str | None = None


class JsonLinesFormatter(logging.Formatter):
    """Render a record as one JSON object, extras included."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": record.getMessage(),
        }
        for field in ("actor", "action", "entity", "entity_id", "error_code"):
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = value
        return json.dumps(payload, sort_keys=True)


def configure_logging() -> logging.Logger:
    """Configure the whistlepost logger from ``WHISTLEPOST_LOG``.

    Idempotent per destination, so repeated ``main`` calls in one
    process (tests, embedding) do not stack handlers.
    """
    global _configured_for
    logger = logging.getLogger(LOGGER_NAME)
    destination = os.environ.get(ENV_VAR, "").strip()
    if destination == _configured_for:
        return logger
    for existing in list(logger.handlers):
        logger.removeHandler(existing)
        existing.close()
    _configured_for = destination
    if not destination:
        logger.addHandler(logging.NullHandler())
        logger.setLevel(logging.CRITICAL)
        logger.propagate = False
        return logger
    if destination == "stderr":
        handler: logging.Handler = logging.StreamHandler(sys.stderr)
    else:
        path = Path(destination)
        path.parent.mkdir(parents=True, exist_ok=True)
        existed = path.exists()
        handler = logging.FileHandler(path, encoding="utf-8")
        if not existed:
            os.chmod(path, 0o600)
    handler.setFormatter(JsonLinesFormatter())
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    return logger


def audit_logger() -> logging.Logger:
    return logging.getLogger(f"{LOGGER_NAME}.audit")


def error_logger() -> logging.Logger:
    return logging.getLogger(f"{LOGGER_NAME}.error")
