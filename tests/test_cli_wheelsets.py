import json
from pathlib import Path

import pytest
from test_store_cli import run

ACTOR = ["--actor", "A. Fitter"]


def call(db: Path, capsys: pytest.CaptureFixture[str], *args: str) -> dict:
    assert run(db, "--json", *ACTOR, *args) == 0, args
    return json.loads(capsys.readouterr().out)


def fails(db: Path, capsys: pytest.CaptureFixture[str], code: int, *args: str) -> None:
    assert run(db, "--json", *ACTOR, *args) == code, args
    capsys.readouterr()


def setup_book(db: Path) -> None:
    for code, name, role in (
        ("FT01", "Fred Fitter", "fitter"),
        ("FT02", "Fay Fitter", "fitter"),
        ("SM01", "Sue Master", "station_master"),
        ("GD01", "Gail Guard", "guard"),
    ):
        assert run(db, *ACTOR, "person", "add", code, name) == 0
        assert (
            run(
                db,
                *ACTOR,
                "person",
                "competency",
                code,
                role,
                "--assessed",
                "2026-01-01",
                "--expires",
                "2027-06-01",
            )
            == 0
        )
    assert (
        run(
            db,
            *ACTOR,
            "locomotive",
            "add",
            "7820",
            "--kind",
            "steam",
            "--wheel-arrangement",
            "4-6-0",
            "--weight-t",
            "64.5",
            "--max-trailing-t",
            "200",
            "--max-speed",
            "80",
            "--tractive-effort-kn",
            "120.0",
            "--exam-due",
            "2027-12-01",
            "--boiler-cert",
            "2027-12-01",
        )
        == 0
    )
    assert (
        run(
            db,
            *ACTOR,
            "vehicle",
            "add",
            "C101",
            "--kind",
            "carriage",
            "--seats",
            "48",
            "--weight-t",
            "28",
            "--length-m",
            "17",
            "--brake",
            "vacuum",
            "--exam-due",
            "2027-12-01",
        )
        == 0
    )


def add_wheelset(
    db: Path, capsys: pytest.CaptureFixture[str], serial: str = "AX-100"
) -> dict:
    return call(
        db,
        capsys,
        "wheelset",
        "add",
        serial,
        "--kind",
        "coupled",
        "--nominal-diameter",
        "914.0",
        "--min-diameter",
        "850.0",
        "--current-diameter",
        "900.0",
        "--acquired",
        "2026-01-05",
        "--location",
        "Wheel store road 2",
        "--purchase-cost",
        "4200.00",
        "--by",
        "FT01",
        "--on",
        "2026-09-01",
    )


def measure_args(ref: str, **over: str) -> tuple[str, ...]:
    values = {
        "--left-diameter": "900.0",
        "--right-diameter": "900.0",
        "--left-flange": "28.0",
        "--right-flange": "28.0",
        "--left-flange-height": "28.0",
        "--right-flange-height": "28.0",
        "--left-hollow": "1.0",
        "--right-hollow": "1.0",
        "--back-to-back": "1360.0",
    }
    values.update(over)
    args: list[str] = ["wheelset", "measure", ref]
    for flag, value in values.items():
        args += [flag, value]
    args += ["--by", "FT01", "--on", "2026-08-01"]
    return tuple(args)


def evidence(db: Path, capsys: pytest.CaptureFixture[str], ref: str) -> None:
    payload = call(db, capsys, *measure_args(ref))
    assert payload["verdict"] == "pass"
    payload = call(
        db,
        capsys,
        "wheelset",
        "axle-test",
        ref,
        "--result",
        "pass",
        "--by",
        "FT01",
        "--on",
        "2026-08-02",
    )
    assert payload["method"] == "ultrasonic"
    payload = call(
        db,
        capsys,
        "wheelset",
        "bearing",
        ref,
        "--clearance",
        "0.5",
        "--clearance-limit",
        "2.0",
        "--result",
        "pass",
        "--by",
        "FT01",
        "--on",
        "2026-08-03",
    )
    assert payload["clearance_margin_tenths"] == 15


def test_wheelset_book_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    capsys.readouterr()
    setup_book(db)
    capsys.readouterr()
    payload = add_wheelset(db, capsys)
    assert payload["code"] == "WS0001"
    assert payload["current_diameter"] == "900.0mm"
    assert payload["purchase_cost"] == "$4,200.00"
    assert payload["fit"] is False
    # Fitting without evidence is a negative answer (exit 1).
    fails(
        db,
        capsys,
        1,
        "wheelset",
        "fit",
        "WS0001",
        "--host-kind",
        "locomotive",
        "--host",
        "7820",
        "--position",
        "coupled-1",
        "--by",
        "FT01",
        "--on",
        "2026-09-01",
    )
    evidence(db, capsys, "WS0001")
    payload = call(
        db,
        capsys,
        "wheelset",
        "fit",
        "WS0001",
        "--host-kind",
        "locomotive",
        "--host",
        "7820",
        "--position",
        "coupled-1",
        "--by",
        "FT01",
        "--on",
        "2026-09-01",
    )
    assert payload["status"] == "fitted"
    assert payload["fitted_to"]["host_number"] == "7820"
    payload = call(
        db, capsys, "wheelset", "host", "locomotive", "7820", "--on", "2026-09-01"
    )
    assert payload["all_fit"] is True
    assert payload["positions"][0]["wheelset"] == "WS0001"
    payload = call(
        db,
        capsys,
        "wheelset",
        "mileage",
        "WS0001",
        "--delta-m",
        "12500",
        "--source",
        "weekly diagram",
        "--by",
        "FT01",
        "--on",
        "2026-09-07",
    )
    assert payload["odometer_m"] == 12500
    payload = call(
        db,
        capsys,
        "wheelset",
        "list",
        "--status",
        "fitted",
        "--on",
        "2026-09-07",
    )
    assert payload["count"] == 1
    payload = call(
        db,
        capsys,
        "wheelset",
        "remove",
        "WS0001",
        "--reason",
        "annual exam",
        "--mileage-m",
        "15000",
        "--by",
        "FT01",
        "--on",
        "2026-09-08",
    )
    assert payload["status"] == "spare"
    assert payload["assignment"]["run_m"] == 15000
    payload = call(db, capsys, "wheelset", "assignments", "--wheelset", "WS0001")
    assert payload["count"] == 1
    assert payload["assignments"][0]["open"] is False
    payload = call(db, capsys, "wheelset", "history", "WS0001", "--on", "2026-09-08")
    kinds = [e["kind"] for e in payload["events"]]
    assert "fitted" in kinds and "removed" in kinds


def test_measurement_restriction_and_turning_flow(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    capsys.readouterr()
    setup_book(db)
    capsys.readouterr()
    add_wheelset(db, capsys)
    # Thin flange (21.5mm < 22.0mm) and deep hollow restrict the set.
    payload = call(
        db,
        capsys,
        *measure_args("WS0001", **{"--left-flange": "21.5", "--left-hollow": "6.5"}),
    )
    assert payload["verdict"] == "restricted"
    assert payload["wheelset_status"] == "restricted"
    payload = call(
        db, capsys, "wheelset", "restrictions", "--wheelset", "WS0001", "--open"
    )
    assert payload["count"] >= 2
    assert all(r["kind"] == "speed_limit" for r in payload["restrictions"])
    # Turning below the minimum is refused (exit 1).
    fails(
        db,
        capsys,
        1,
        "wheelset",
        "turn-plan",
        "WS0001",
        "--lathe",
        "Underfloor lathe",
        "--reason",
        "profile",
        "--target-diameter",
        "849.0",
        "--by",
        "FT01",
        "--on",
        "2026-09-01",
    )
    payload = call(
        db,
        capsys,
        "wheelset",
        "turn-plan",
        "WS0001",
        "--lathe",
        "Underfloor lathe",
        "--reason",
        "thin flange, hollow tread",
        "--target-diameter",
        "894.0",
        "--by",
        "FT01",
        "--on",
        "2026-09-01",
    )
    assert payload["code"] == "WST0001"
    payload = call(
        db,
        capsys,
        "wheelset",
        "turn-start",
        "WST0001",
        "--by",
        "FT02",
        "--on",
        "2026-09-02",
    )
    assert payload["before_diameter_tenths"] == 9000
    # A still-thin restored profile refuses completion.
    fails(
        db,
        capsys,
        1,
        "wheelset",
        "turn-complete",
        "WST0001",
        "--after-diameter",
        "894.0",
        "--after-flange",
        "21.0",
        "--after-flange-height",
        "28.0",
        "--after-hollow",
        "0.5",
        "--after-back",
        "1360.0",
        "--on",
        "2026-09-03",
    )
    payload = call(
        db,
        capsys,
        "wheelset",
        "turn-complete",
        "WST0001",
        "--after-diameter",
        "894.0",
        "--after-flange",
        "28.5",
        "--after-flange-height",
        "28.0",
        "--after-hollow",
        "0.5",
        "--after-back",
        "1360.0",
        "--cost",
        "850.00",
        "--on",
        "2026-09-03",
    )
    assert payload["metal_removed"] == "6.0mm"
    assert payload["cost"] == "$850.00"
    assert payload["wheelset_status"] == "spare"
    payload = call(db, capsys, "wheelset", "show", "WS0001", "--on", "2026-09-03")
    assert payload["current_diameter_tenths"] == 8940
    assert payload["open_restrictions"] == []
    payload = call(db, capsys, "wheelset", "costs", "WS0001")
    kinds = {c["kind"] for c in payload["costs"]}
    assert kinds == {"purchase", "turning"}


def test_axle_bearing_swap_and_condemn_flow(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    capsys.readouterr()
    setup_book(db)
    capsys.readouterr()
    add_wheelset(db, capsys)
    evidence(db, capsys, "WS0001")
    call(
        db,
        capsys,
        "wheelset",
        "fit",
        "WS0001",
        "--host-kind",
        "locomotive",
        "--host",
        "7820",
        "--position",
        "coupled-1",
        "--by",
        "FT01",
        "--on",
        "2026-09-01",
    )
    add_wheelset(db, capsys, "AX-200")
    evidence(db, capsys, "WS0002")
    payload = call(
        db,
        capsys,
        "wheelset",
        "swap",
        "WS0001",
        "WS0002",
        "--reason",
        "profile wear",
        "--mileage-m",
        "20000",
        "--cost",
        "450.00",
        "--by",
        "FT01",
        "--on",
        "2026-09-10",
    )
    assert payload["code"] == "WSW0001"
    assert payload["in_status"] == "fitted"
    assert payload["out_status"] == "spare"
    # Failed axle test quarantines the spare set.
    payload = call(
        db,
        capsys,
        "wheelset",
        "axle-test",
        "WS0001",
        "--result",
        "fail",
        "--defect-location",
        "axle centre",
        "--defect-depth",
        "4.5",
        "--by",
        "FT01",
        "--on",
        "2026-09-12",
    )
    assert payload["wheelset_status"] == "quarantined"
    # Condemn needs a station master and a different witness.
    fails(
        db,
        capsys,
        1,
        "wheelset",
        "condemn",
        "WS0001",
        "--reason",
        "axle crack",
        "--authorised-by",
        "SM01",
        "--witness",
        "SM01",
        "--on",
        "2026-09-13",
    )
    payload = call(
        db,
        capsys,
        "wheelset",
        "condemn",
        "WS0001",
        "--reason",
        "axle crack 4.5mm deep",
        "--authorised-by",
        "SM01",
        "--witness",
        "FT01",
        "--on",
        "2026-09-13",
    )
    assert payload["code"] == "WSC0001"
    payload = call(
        db,
        capsys,
        "wheelset",
        "dispose",
        "WSC0001",
        "--method",
        "scrap_merchant",
        "--certificate",
        "SCRAP-2026-44",
        "--proceeds",
        "187.50",
        "--witness",
        "GD01",
        "--by",
        "FT01",
        "--on",
        "2026-09-20",
    )
    assert payload["status"] == "disposed"
    assert payload["proceeds"] == "$187.50"
    payload = call(db, capsys, "wheelset", "show", "WS0001", "--on", "2026-09-20")
    assert payload["status"] == "scrapped"
    payload = call(db, capsys, "wheelset", "condemnations", "--status", "disposed")
    assert payload["count"] == 1


def test_reports_and_input_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    capsys.readouterr()
    setup_book(db)
    capsys.readouterr()
    add_wheelset(db, capsys)
    # Finer than 0.1mm is unusable input (exit 2).
    fails(
        db,
        capsys,
        2,
        *measure_args("WS0001", **{"--left-flange": "28.05"}),
    )
    # Unknown wheelset is exit 2; duplicate serial is exit 1.
    fails(db, capsys, 2, "wheelset", "show", "WS9999")
    fails(
        db,
        capsys,
        1,
        "wheelset",
        "add",
        "AX-100",
        "--kind",
        "coupled",
        "--nominal-diameter",
        "914.0",
        "--min-diameter",
        "850.0",
        "--acquired",
        "2026-01-05",
        "--on",
        "2026-09-01",
    )
    payload = call(db, capsys, "wheelset", "due", "--on", "2026-09-01")
    whats = {d["what"] for d in payload["due"]}
    assert whats == {"measurement", "axle_test", "bearing_exam"}
    payload = call(db, capsys, "wheelset", "spare-cover", "--on", "2026-09-01")
    coupled = [k for k in payload["kinds"] if k["kind"] == "coupled"][0]
    assert coupled["spare_unfit"] == 1
    payload = call(db, capsys, "wheelset", "report", "--on", "2026-09-01")
    assert payload["wheelsets"] == 1
    assert payload["by_status"] == {"spare": 1}
    payload = call(db, capsys, "wheelset", "at-risk", "--on", "2026-09-01")
    assert payload["count"] == 0
    payload = call(db, capsys, "wheelset", "wear", "WS0001")
    assert payload["reason"] == "fewer than two measurements"
    payload = call(db, capsys, "wheelset", "forecast", "WS0001", "--on", "2026-09-01")
    assert payload["diameter_margin_tenths"] == 500
    # Manual restriction and clearance through the CLI.
    evidence(db, capsys, "WS0001")
    payload = call(
        db,
        capsys,
        "wheelset",
        "restrict",
        "WS0001",
        "--kind",
        "speed_limit",
        "--reason",
        "wheel flat",
        "--max-speed",
        "15",
        "--by",
        "FT01",
        "--on",
        "2026-09-01",
    )
    assert payload["wheelset_status"] == "restricted"
    payload = call(
        db,
        capsys,
        "wheelset",
        "clear-restriction",
        payload["code"],
        "--clearance",
        "flat dressed",
        "--by",
        "FT02",
        "--on",
        "2026-09-02",
    )
    assert payload["wheelset_status"] == "spare"
    payload = call(
        db,
        capsys,
        "wheelset",
        "add-cost",
        "WS0001",
        "--kind",
        "transport",
        "--amount",
        "225.00",
        "--description",
        "low loader",
        "--by",
        "FT01",
        "--on",
        "2026-09-02",
    )
    assert payload["amount"] == "$225.00"
    payload = call(
        db,
        capsys,
        "wheelset",
        "location",
        "WS0001",
        "Road 4",
        "--by",
        "FT01",
        "--on",
        "2026-09-02",
    )
    assert payload["location"] == "Road 4"
    payload = call(
        db,
        capsys,
        "wheelset",
        "limits",
        "WS0001",
        "--reason",
        "group standard",
        "--flange-min",
        "23.0",
        "--by",
        "FT01",
        "--on",
        "2026-09-02",
    )
    assert payload["flange_thickness_min_tenths"] == 230
    # Non-JSON rendering answers too.
    assert run(db, *ACTOR, "wheelset", "list", "--on", "2026-09-02") == 0
    capsys.readouterr()
    assert run(db, *ACTOR, "wheelset", "report", "--on", "2026-09-02") == 0
    capsys.readouterr()
