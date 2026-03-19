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


def rows_by_id(store: Store, table: str, ids: list[int]) -> dict[int, dict[str, Any]]:
    """Rows of ``table`` for ``ids`` in one query, keyed by id.

    The batch counterpart to the per-row getters: list and report
    views resolve every foreign key they display with a single
    ``IN`` query per referenced table instead of one query per row
    (the N+1 the block register and fencing list used to do).
    ``table`` comes only from closed literals at the call sites and
    is checked against the identifier allowlist; the ids themselves
    are bound parameters, never interpolated.
    """
    wanted = sorted({int(i) for i in ids})
    if not wanted:
        return {}
    safe_table = identifiers.table(table)
    marks = ", ".join("?" for _ in wanted)
    rows = store.all(
        f"SELECT * FROM {safe_table} WHERE id IN ({marks})",  # noqa: S608
        tuple(wanted),
    )
    return {int(row["id"]): row for row in rows}


def bucket_sums(
    store: Store,
    table: str,
    buckets: tuple[str, ...],
    where: str,
    params: tuple[Any, ...],
) -> dict[str, int]:
    """Ledger balances: one ``<bucket>_delta`` sum per bucket.

    ``table`` and the bucket names pass the identifier allowlist;
    ``where`` is a closed literal from the call site and its values
    always travel as bound parameters.
    """
    safe_table = identifiers.table(table)
    columns = ", ".join(
        f"COALESCE(SUM({identifiers.column(bucket + '_delta')}), 0)"
        f" AS {identifiers.column(bucket)}"
        for bucket in buckets
    )
    row = store.one(
        f"SELECT {columns} FROM {safe_table} WHERE {where}",  # noqa: S608
        params,
    )
    return {bucket: int(row[bucket]) if row else 0 for bucket in buckets}
