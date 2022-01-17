"""Human-readable rendering of handler payloads.

Handlers return plain dicts. With ``--json`` the payload is dumped
verbatim; otherwise lists of records become aligned tables and single
records become ``key: value`` lines. Booleans render as yes/no and
``*_cents`` / ``*_m`` / ``*_kg`` fields get their natural units, so
domain modules stay free of presentation code.
"""

from __future__ import annotations

import json
from typing import Any

from .values import format_km, format_money, format_tonnes


def _scalar(key: str, value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if key.endswith("_cents") and isinstance(value, int):
        return format_money(value)
    if key.endswith("_m") and isinstance(value, int) and "milepost" in key:
        return format_km(value)
    if key.endswith("_kg") and isinstance(value, int):
        return format_tonnes(value)
    if isinstance(value, list):
        return ", ".join(_scalar(key, item) for item in value) or "-"
    return str(value)


def _table(rows: list[dict[str, Any]]) -> list[str]:
    if not rows:
        return ["(none)"]
    keys = list(rows[0].keys())
    cells = [[_scalar(k, row.get(k)) for k in keys] for row in rows]
    widths = [
        max(len(keys[i]), *(len(row[i]) for row in cells)) for i in range(len(keys))
    ]
    lines = [
        "  ".join(keys[i].ljust(widths[i]) for i in range(len(keys))).rstrip(),
        "  ".join("-" * widths[i] for i in range(len(keys))),
    ]
    lines.extend(
        "  ".join(row[i].ljust(widths[i]) for i in range(len(keys))).rstrip()
        for row in cells
    )
    return lines


def render_payload(payload: dict[str, Any]) -> str:
    lines: list[str] = []
    for key, value in payload.items():
        if isinstance(value, list) and value and isinstance(value[0], dict):
            lines.append(f"{key}:")
            lines.extend(_table(value))
        elif isinstance(value, list):
            lines.append(f"{key}: {_scalar(key, value)}")
        elif isinstance(value, dict):
            lines.append(f"{key}:")
            for sub_key, sub_value in value.items():
                if (
                    isinstance(sub_value, list)
                    and sub_value
                    and isinstance(sub_value[0], dict)
                ):
                    lines.append(f"  {sub_key}:")
                    lines.extend(f"    {line}" for line in _table(sub_value))
                else:
                    lines.append(f"  {sub_key}: {_scalar(sub_key, sub_value)}")
        else:
            lines.append(f"{key}: {_scalar(key, value)}")
    return "\n".join(lines)


def render_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, indent=2, sort_keys=True)
