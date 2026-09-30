"""Whistlepost command-line interface.

Global options come before the command::

    whistlepost --db line.db --actor "A. Signalman" station add ...

Exit codes: 0 answered, 1 negative answer about valid input,
2 unusable input or environment. ``--json`` renders the same payload
as JSON for scripting.
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import Any

from . import (
    __version__,
    handlers_actors,
    handlers_actuals,
    handlers_adhesion,
    handlers_adoption,
    handlers_appeals,
    handlers_apprentices,
    handlers_archives,
    handlers_asbestos,
    handlers_assistance,
    handlers_auctions,
    handlers_audits,
    handlers_ballast,
    handlers_billing,
    handlers_block,
    handlers_boardpack,
    handlers_bothy,
    handlers_braketests,
    handlers_budgets,
    handlers_camping,
    handlers_catering,
    handlers_charters,
    handlers_cleaning,
    handlers_collection,
    handlers_compensation,
    handlers_connections,
    handlers_crew,
    handlers_crossings,
    handlers_cycles,
    handlers_departures,
    handlers_detonators,
    handlers_disruption,
    handlers_documents,
    handlers_drainage,
    handlers_drones,
    handlers_earthworks,
    handlers_ecology,
    handlers_education,
    handlers_energy,
    handlers_events,
    handlers_expenses,
    handlers_farereview,
    handlers_fatigue,
    handlers_feedback,
    handlers_feeders,
    handlers_fencing,
    handlers_filming,
    handlers_fire,
    handlers_firstaid,
    handlers_fleetcast,
    handlers_footplate,
    handlers_ftr,
    handlers_fuel,
    handlers_galas,
    handlers_gauging,
    handlers_giftaid,
    handlers_grants,
    handlers_groups,
    handlers_hires,
    handlers_incidents,
    handlers_infrastructure,
    handlers_insurance,
    handlers_keys,
    handlers_lamps,
    handlers_legacies,
    handlers_lifecycle,
    handlers_lifting,
    handlers_line,
    handlers_loadfactor,
    handlers_lost,
    handlers_maintenance,
    handlers_medicals,
    handlers_membership,
    handlers_notices,
    handlers_observability,
    handlers_ops,
    handlers_overhauls,
    handlers_paintshop,
    handlers_parcels,
    handlers_parking,
    handlers_passes,
    handlers_patrols,
    handlers_penalties,
    handlers_permits,
    handlers_ppe,
    handlers_radio,
    handlers_readiness,
    handlers_reconciliation,
    handlers_recorders,
    handlers_recruitment,
    handlers_rescues,
    handlers_retail,
    handlers_retention,
    handlers_risks,
    handlers_robustness,
    handlers_rulebook,
    handlers_safeguarding,
    handlers_seats,
    handlers_shifts,
    handlers_signalling,
    handlers_sponsorships,
    handlers_steamings,
    handlers_stock,
    handlers_structures,
    handlers_succession,
    handlers_telegraph,
    handlers_tenancies,
    handlers_tickets,
    handlers_ticketstock,
    handlers_timetable,
    handlers_tours,
    handlers_track,
    handlers_training,
    handlers_trains,
    handlers_trespass,
    handlers_turntables,
    handlers_uniforms,
    handlers_vegetation,
    handlers_visitors,
    handlers_vouchers,
    handlers_washouts,
    handlers_waste,
    handlers_water,
    handlers_waterchem,
    handlers_weather,
    handlers_wheelsets,
    handlers_winterops,
    handlers_yard,
)
from .errors import WhistlepostError
from .render import render_json, render_payload
from .store import SCHEMA_VERSION, Store
from .structured_logging import configure_logging, error_logger

_REGISTRARS = (
    handlers_line.register,
    handlers_stock.register,
    handlers_trains.register,
    handlers_crew.register,
    handlers_tickets.register,
    handlers_maintenance.register,
    handlers_fuel.register,
    handlers_incidents.register,
    handlers_infrastructure.register,
    handlers_membership.register,
    handlers_billing.register,
    handlers_charters.register,
    handlers_ops.register,
    handlers_retail.register,
    handlers_weather.register,
    handlers_groups.register,
    handlers_events.register,
    handlers_timetable.register,
    handlers_actuals.register,
    handlers_shifts.register,
    handlers_passes.register,
    handlers_lost.register,
    handlers_compensation.register,
    handlers_vouchers.register,
    handlers_penalties.register,
    handlers_assistance.register,
    handlers_cycles.register,
    handlers_catering.register,
    handlers_feedback.register,
    handlers_training.register,
    handlers_expenses.register,
    handlers_permits.register,
    handlers_seats.register,
    handlers_parcels.register,
    handlers_notices.register,
    handlers_block.register,
    handlers_crossings.register,
    handlers_appeals.register,
    handlers_steamings.register,
    handlers_ftr.register,
    handlers_overhauls.register,
    handlers_hires.register,
    handlers_insurance.register,
    handlers_tenancies.register,
    handlers_medicals.register,
    handlers_collection.register,
    handlers_parking.register,
    handlers_disruption.register,
    handlers_connections.register,
    handlers_readiness.register,
    handlers_reconciliation.register,
    handlers_audits.register,
    handlers_documents.register,
    handlers_grants.register,
    handlers_budgets.register,
    handlers_giftaid.register,
    handlers_ppe.register,
    handlers_keys.register,
    handlers_yard.register,
    handlers_water.register,
    handlers_cleaning.register,
    handlers_structures.register,
    handlers_vegetation.register,
    handlers_signalling.register,
    handlers_earthworks.register,
    handlers_fencing.register,
    handlers_track.register,
    handlers_fire.register,
    handlers_waste.register,
    handlers_radio.register,
    handlers_turntables.register,
    handlers_lifting.register,
    handlers_lamps.register,
    handlers_filming.register,
    handlers_education.register,
    handlers_energy.register,
    handlers_ecology.register,
    handlers_archives.register,
    handlers_feeders.register,
    handlers_legacies.register,
    handlers_sponsorships.register,
    handlers_auctions.register,
    handlers_camping.register,
    handlers_asbestos.register,
    handlers_apprentices.register,
    handlers_drainage.register,
    handlers_safeguarding.register,
    handlers_firstaid.register,
    handlers_paintshop.register,
    handlers_bothy.register,
    handlers_footplate.register,
    handlers_telegraph.register,
    handlers_drones.register,
    handlers_tours.register,
    handlers_uniforms.register,
    handlers_patrols.register,
    handlers_visitors.register,
    handlers_galas.register,
    handlers_rescues.register,
    handlers_adhesion.register,
    handlers_washouts.register,
    handlers_gauging.register,
    handlers_recorders.register,
    handlers_detonators.register,
    handlers_ballast.register,
    handlers_wheelsets.register,
    handlers_winterops.register,
    handlers_boardpack.register,
    handlers_fleetcast.register,
    handlers_recruitment.register,
    handlers_retention.register,
    handlers_lifecycle.register,
    handlers_farereview.register,
    handlers_departures.register,
    handlers_risks.register,
    handlers_succession.register,
    handlers_loadfactor.register,
    handlers_adoption.register,
    handlers_fatigue.register,
    handlers_robustness.register,
    handlers_observability.register,
    handlers_actors.register,
    handlers_braketests.register,
    handlers_rulebook.register,
    handlers_ticketstock.register,
    handlers_waterchem.register,
    handlers_trespass.register,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="whistlepost",
        description="Heritage railway operations: line, stock, services, crew,"
        " tickets, maintenance and accounts in one SQLite-backed CLI.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument(
        "--db",
        default=os.environ.get("WHISTLEPOST_DB", "whistlepost.db"),
        help="database path (default: $WHISTLEPOST_DB or whistlepost.db)",
    )
    parser.add_argument("--actor", help="who is making a change (required to write)")
    parser.add_argument("--json", action="store_true", help="render payload as JSON")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init = subparsers.add_parser("init", help="create or migrate the database")
    init.set_defaults(handler=None)

    for register in _REGISTRARS:
        register(subparsers)
    return parser


def _emit(payload: dict[str, Any], as_json: bool) -> None:
    print(render_json(payload) if as_json else render_payload(payload))


def main(argv: list[str] | None = None) -> int:
    configure_logging()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            with Store(args.db, create=True) as store:
                payload = {
                    "database": str(store.path),
                    "schema_version": store.schema_version,
                    "latest_schema_version": SCHEMA_VERSION,
                    "counts": store.counts(),
                }
            _emit(payload, args.json)
            return 0
        with Store(args.db) as store:
            payload = args.handler(store, args)
        _emit(payload, args.json)
        return 0
    except WhistlepostError as exc:
        error_logger().warning(
            "command refused: %s", exc.message, extra={"error_code": exc.code}
        )
        if args.json:
            _emit({"error": exc.code, "message": exc.message}, True)
        else:
            print(f"error [{exc.code}]: {exc.message}", file=sys.stderr)
        return exc.exit_code
    except BrokenPipeError:  # pragma: no cover - piping into head
        return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
