"""Allowlist checks for SQL identifiers built into query strings.

Table and column names in dynamic queries come only from closed
literals at call sites; validating them here means a future call site
that accidentally passes user input fails loudly instead of injecting.
"""

from __future__ import annotations

import re

from .errors import ValidationError

_IDENT_RE = re.compile(r"^[a-z][a-z0-9_]*$")


def table(name: str) -> str:
    if not _IDENT_RE.match(name):
        raise ValidationError(f"invalid table name: {name!r}")
    return name


def column(name: str) -> str:
    if not _IDENT_RE.match(name):
        raise ValidationError(f"invalid column name: {name!r}")
    return name
