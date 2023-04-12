"""Shared argument-parsing helpers for CLI handlers.

Handler modules stay thin: they translate ``argparse`` namespaces
into domain calls.  The small translations every domain needs --
above all the optional ``--on DATE`` -- live here once instead of
being copy-pasted into each handler module.
"""

from __future__ import annotations

import argparse
from datetime import date

from .values import parse_date


def optional_on(args: argparse.Namespace) -> date | None:
    """The ``--on`` date if the command carried one, else ``None``."""
    value = getattr(args, "on", None)
    return parse_date(value) if value else None
