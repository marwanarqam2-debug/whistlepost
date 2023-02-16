from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import billing, collection
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

ON = date(2026, 6, 6)


def accession(store: Store, no: str = "2026.001", **kw: object) -> dict:
    args: dict = {
        "accession_no": no,
        "name": "Brass signal lamp",
        "kind": "signalling",
        "acquired_on": date(2026, 1, 15),
        "station_ref": "ALP",
        "insured_value_cents": 250_000,
        "on_display": True,
    }
    args.update(kw)
    return collection.accession(store, ACTOR, **args)  # type: ignore[arg-type]


def test_accession_and_loan_lifecycle(line_store: Store) -> None:
    view = accession(line_store)
    assert view["code"] == "ART0001"
    assert view["status"] == "on_display"
    assert view["station"] == "ALP"
    with pytest.raises(ConflictError):  # accession numbers are unique
        accession(line_store, name="Another lamp")
    customer = billing.add_customer(
        line_store, ACTOR, name="County Museum", kind="organisation"
    )
    loan = collection.agree_loan(
        line_store,
        ACTOR,
        artefact_ref="ART0001",
        borrower="County Museum",
        purpose="Signals exhibition",
        from_on=date(2026, 7, 1),
        due_back_on=date(2026, 9, 30),
        fee_cents=15_000,
        customer_ref=customer["code"],
    )
    assert loan["code"] == "ARL0001"
    with pytest.raises(ConflictError):  # promised twice over the same days
        collection.agree_loan(
            line_store,
            ACTOR,
            artefact_ref="ART0001",
            borrower="Other Museum",
            purpose="Overlap",
            from_on=date(2026, 8, 1),
            due_back_on=date(2026, 10, 1),
        )
    with pytest.raises(ConflictError):  # not due out yet
        collection.dispatch_loan(line_store, ACTOR, "ARL0001", on=ON)
    dispatched = collection.dispatch_loan(
        line_store, ACTOR, "ARL0001", on=date(2026, 7, 1)
    )
    assert dispatched["invoice"] is not None
    assert collection.show_artefact(line_store, "ART0001")["status"] == "on_loan_out"
    overdue = collection.list_loans(line_store, on=date(2026, 10, 5), overdue_only=True)
    assert [row["code"] for row in overdue] == ["ARL0001"]
    assert overdue[0]["days_overdue"] == 5
    returned = collection.return_loan(
        line_store, ACTOR, "ARL0001", on=date(2026, 10, 6), condition_in="poor"
    )
    assert returned["condition_worsened"] is True
    assert returned["artefact_status"] == "in_conservation"
    report = collection.collection_report(
        line_store, from_date=date(2026, 1, 1), to_date=date(2026, 12, 31)
    )
    assert report["loan_fees_cents"] == 15_000
    assert report["insured_value_cents"] == 250_000


def test_loaned_in_pieces_go_home_never_on(line_store: Store) -> None:
    view = accession(
        line_store,
        "LOAN.7",
        name="Borrowed nameplate",
        kind="locomotive_part",
        ownership="loaned_in",
        owner_name="Estate of J. Fitter",
    )
    with pytest.raises(ConflictError):
        collection.agree_loan(
            line_store,
            ACTOR,
            artefact_ref=view["code"],
            borrower="Elsewhere",
            purpose="Tour",
            from_on=date(2026, 7, 1),
            due_back_on=date(2026, 8, 1),
        )
    with pytest.raises(ConflictError):  # not ours to deaccession
        collection.move_artefact(
            line_store,
            ACTOR,
            view["code"],
            to_status="deaccessioned",
            reason="surplus",
        )
    moved = collection.move_artefact(
        line_store, ACTOR, view["code"], to_status="returned_to_owner"
    )
    assert moved["status"] == "returned_to_owner"
    with pytest.raises(ValidationError):  # loaned in needs an owner
        accession(line_store, "LOAN.8", ownership="loaned_in")


def test_checks_due_and_deaccession(line_store: Store) -> None:
    accession(line_store, insured_value_cents=0, on_display=True)
    due = collection.collection_due(line_store, on=date(2026, 8, 1))
    assert [row["code"] for row in due["checks_due"]] == ["ART0001"]
    assert [row["code"] for row in due["unvalued"]] == ["ART0001"]
    with pytest.raises(ConflictError):  # unvalued pieces do not travel
        collection.agree_loan(
            line_store,
            ACTOR,
            artefact_ref="ART0001",
            borrower="County Museum",
            purpose="Exhibition",
            from_on=date(2026, 9, 1),
            due_back_on=date(2026, 10, 1),
        )
    checked = collection.record_check(
        line_store,
        ACTOR,
        artefact_ref="ART0001",
        checked_on=date(2026, 8, 2),
        condition="fair",
        notes="lacquer lifting",
    )
    assert checked["condition"] == "fair"
    due = collection.collection_due(line_store, on=date(2026, 8, 3))
    assert due["checks_due"] == []
    with pytest.raises(ValidationError):  # deaccession needs a reason
        collection.move_artefact(
            line_store, ACTOR, "ART0001", to_status="deaccessioned"
        )
    moved = collection.move_artefact(
        line_store,
        ACTOR,
        "ART0001",
        to_status="deaccessioned",
        reason="duplicate of ART0002, sold to fund roof repairs",
    )
    assert moved["status"] == "deaccessioned"
    assert collection.list_artefacts(line_store, status="deaccessioned")
