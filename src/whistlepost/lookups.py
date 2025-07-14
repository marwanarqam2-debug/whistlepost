"""Shared row lookups used across domain modules.

These helpers exist once, here, instead of being copy-pasted into
every domain that needs a person's code or a parent row's children.
Dynamic table/column names still pass the identifier allowlist, so a
call site that ever passes user input fails loudly.
"""

from __future__ import annotations

from typing import Any

from . import identifiers
from .store import Store


def person_code(store: Store, person_id: Any) -> str | None:
    """Code of a person row, or None when no person is linked."""
    if person_id is None:
        return None
    row = store.one("SELECT code FROM people WHERE id = ?", (int(person_id),))
    return str(row["code"]) if row else None


def child_rows(
    store: Store, table: str, fk_column: str, parent_id: int, order: str
) -> list[dict[str, Any]]:
    """Child rows of ``parent_id`` in ``table``, ordered by ``order``.

    ``table``, ``fk_column`` and the comma-separated ``order`` columns
    come only from closed literals at the call sites; each is checked
    against the identifier allowlist before it reaches the SQL text.
    """
    safe_table = identifiers.table(table)
    safe_fk = identifiers.column(fk_column)
    safe_order = ", ".join(identifiers.column(c.strip()) for c in order.split(","))
    return store.all(
        f"SELECT * FROM {safe_table} WHERE {safe_fk} = ?"  # noqa: S608
        f" ORDER BY {safe_order}",
        (parent_id,),
    )
