"""CLI handlers for the board pack."""

from __future__ import annotations

import argparse
from typing import Any

from . import boardpack
from .store import Store
from .values import parse_date


def _pack(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return boardpack.board_pack(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "board", help="board pack: one period across every department"
    )
    sub = cmd.add_subparsers(dest="board_command", required=True)

    pack = sub.add_parser("pack", help="headline, sections, previous period and deltas")
    pack.add_argument("--from", dest="from_date", required=True)
    pack.add_argument("--to", dest="to_date", required=True)
    pack.set_defaults(handler=_pack)
