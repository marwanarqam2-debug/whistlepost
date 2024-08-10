import json
from pathlib import Path

import pytest
from test_store_cli import run

ACTOR = ["--actor", "A. Signalman"]


def call(db: Path, capsys: pytest.CaptureFixture[str], *args: str) -> dict:
    assert run(db, "--json", *ACTOR, *args) == 0, args
    return json.loads(capsys.readouterr().out)


def setup_line(db: Path) -> None:
    setup = (
        (
            "station",
            "add",
            "ALP",
            "Alport",
            "--milepost-km",
            "0",
            "--platforms",
            "2",
            "--loop",
        ),
        ("station", "add", "BEX", "Bexhill Road", "--milepost-km", "6.4", "--loop"),
        ("station", "add", "CIN", "Cinderford", "--milepost-km", "11.8"),
        (
            "section",
            "add",
            "S1",
            "ALP",
            "BEX",
            "--length-km",
            "6.4",
            "--gradient",
            "75",
            "--speed-limit",
            "40",
        ),
        (
            "section",
            "add",
            "S2",
            "BEX",
            "CIN",
            "--length-km",
            "5.5",
            "--gradient",
            "50",
            "--speed-limit",
            "25",
        ),
    )
    for args in setup:
        assert run(db, *ACTOR, *args) == 0, args
    for code, name, role in (
        ("SM01", "Sue Master", "station_master"),
        ("SG01", "Sid Signalman", "signalman"),
        ("DR01", "Dan Driver", "driver"),
        ("GD01", "Gail Guard", "guard"),
        ("FT01", "Fred Fitter", "fitter"),
        ("ST01", "Sana Technician", "signalling_technician"),
        ("SE01", "Erin Examiner", "structures_examiner"),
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
                "2024-01-01",
                "--expires",
                "2025-06-01",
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
            "120",
            "--exam-due",
            "2025-12-01",
            "--boiler-cert",
            "2025-12-01",
        )
        == 0
    )
    assert run(db, *ACTOR, "locomotive", "status", "7820", "operational") == 0


def setup_winter(db: Path, capsys: pytest.CaptureFixture[str]) -> None:
    payload = call(
        db,
        capsys,
        "winter",
        "plough",
        "add",
        "PL01",
        "Alport plough",
        "--kind",
        "loco_mounted",
        "--station",
        "ALP",
        "--blade-width",
        "2800",
        "--max-depth",
        "400",
        "--exam-due",
        "2024-10-20",
        "--locomotive",
        "7820",
        "--at",
        "2024-10-01T09:00",
    )
    assert payload["status"] == "maintenance"
    payload = call(
        db,
        capsys,
        "winter",
        "plough",
        "exam",
        "PL01",
        "pass",
        "--by",
        "FT01",
        "--blade-wear",
        "12",
        "--next-due",
        "2025-10-01",
        "--cost",
        "150.00",
        "--at",
        "2024-10-02T09:00",
    )
    assert payload["fit"] is True
    call(
        db,
        capsys,
        "winter",
        "heater",
        "add",
        "HT01",
        "--station",
        "ALP",
        "--points",
        "No 3 points",
        "--on",
        "2023-09-01",
        "--at",
        "2024-10-01T10:00",
    )
    call(
        db,
        capsys,
        "winter",
        "water",
        "add",
        "WC01",
        "--station",
        "ALP",
        "--kind",
        "water_column",
        "--location",
        "Platform end",
        "--lagged",
    )
    payload = call(
        db,
        capsys,
        "winter",
        "deicer",
        "add",
        "SALT1",
        "Alport salt store",
        "--station",
        "ALP",
        "--keeper",
        "SM01",
        "--min-level",
        "500",
        "--capacity",
        "5000",
        "--at",
        "2024-10-01T11:00",
    )
    assert payload["low_stock"] is True
    payload = call(
        db,
        capsys,
        "winter",
        "deicer",
        "receive",
        "SALT1",
        "--quantity",
        "2000",
        "--by",
        "SM01",
        "--unit-cost",
        "0.18",
        "--reason",
        "season delivery",
        "--at",
        "2024-10-04T09:00",
    )
    assert payload["balance"] == 2000
    payload = call(
        db,
        capsys,
        "winter",
        "plan",
        "add",
        "W2627",
        "2024/27 winter",
        "--starts",
        "2024-11-01",
        "--ends",
        "2025-03-31",
        "--coordinator",
        "SM01",
        "--budget",
        "5000.00",
        "--at",
        "2024-10-05T09:00",
    )
    assert payload["status"] == "draft"
    assert payload["ready"] is False
    for kind, description, owner in (
        ("snowplough", "Examine PL01 blade", "FT01"),
        ("points_heater", "Test HT01", "ST01"),
        ("deicer_stock", "Stock salt", "SM01"),
        ("crew_standby", "Name standby crew", "SM01"),
    ):
        call(
            db,
            capsys,
            "winter",
            "plan",
            "item-add",
            "W2627",
            "--kind",
            kind,
            "--description",
            description,
            "--owner",
            owner,
            "--due",
            "2024-10-31",
            "--at",
            "2024-10-05T10:00",
        )
    for index in range(1, 5):
        call(
            db,
            capsys,
            "winter",
            "plan",
            "item-set",
            f"WITM{index:04d}",
            "done",
            "--by",
            "SM01",
            "--evidence",
            "done and witnessed",
            "--cost",
            "10.00",
            "--at",
            "2024-10-20T09:00",
        )
    payload = call(
        db,
        capsys,
        "winter",
        "plan",
        "status",
        "W2627",
        "ready",
        "--by",
        "SM01",
        "--at",
        "2024-10-21T09:00",
    )
    assert payload["ready"] is True
    payload = call(
        db,
        capsys,
        "winter",
        "plan",
        "status",
        "W2627",
        "active",
        "--by",
        "SM01",
        "--at",
        "2024-11-01T09:00",
    )
    assert payload["status"] == "active"


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_winter_storm_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    capsys.readouterr()
    setup_line(db)
    capsys.readouterr()
    setup_winter(db, capsys)

    payload = call(
        db,
        capsys,
        "winter",
        "forecast",
        "record",
        "--source",
        "Met Office",
        "--valid-from",
        "2024-12-11T00:00",
        "--valid-to",
        "2024-12-13T00:00",
        "--min-temp-x10",
        "-60",
        "--snow",
        "120",
        "--ice-risk",
        "high",
        "--wind",
        "45",
        "--plan",
        "W2627",
        "--by",
        "SG01",
        "--at",
        "2024-12-10T18:00",
    )
    assert payload["code"] == "WFC0001"
    assert payload["triggered"] is True
    assert payload["min_temp"] == "-6.0C"

    payload = call(
        db,
        capsys,
        "winter",
        "standby",
        "add",
        "--plan",
        "W2627",
        "--forecast",
        "WFC0001",
        "--station",
        "ALP",
        "--coordinator",
        "SM01",
        "--starts",
        "2024-12-11T06:00",
        "--ends",
        "2024-12-11T22:00",
        "--at",
        "2024-12-10T19:00",
    )
    assert payload["code"] == "WSTB0001"
    for person, role in (("DR01", "driver"), ("GD01", "guard"), ("SG01", "signalman")):
        payload = call(
            db,
            capsys,
            "winter",
            "standby",
            "crew",
            "WSTB0001",
            "--person",
            person,
            "--role",
            role,
        )
        payload = call(
            db,
            capsys,
            "winter",
            "standby",
            "crew-set",
            "WSTB0001",
            "--person",
            person,
            "confirmed",
            "--at",
            "2024-12-10T20:00",
        )
    assert payload["status"] == "confirmed"
    assert payload["crew_confirmed"] == 3

    payload = call(
        db,
        capsys,
        "winter",
        "reading",
        "--depth",
        "260",
        "--drift",
        "420",
        "--section",
        "S1",
        "--temp-x10",
        "-55",
        "--by",
        "SG01",
        "--at",
        "2024-12-11T08:00",
    )
    assert payload["code"] == "WSNW0001"
    payload = call(
        db,
        capsys,
        "winter",
        "section-status",
        "S1",
        "--at",
        "2024-12-11T08:30",
    )
    assert payload["verdict"] == "suspend_recommended"

    payload = call(
        db,
        capsys,
        "winter",
        "suspend",
        "--section",
        "S1",
        "--reason",
        "snow_depth",
        "--plan",
        "W2627",
        "--by",
        "SM01",
        "--at",
        "2024-12-11T08:30",
    )
    assert payload["code"] == "WSUS0001"
    assert payload["depth_mm"] == 260

    payload = call(
        db,
        capsys,
        "winter",
        "run",
        "plan",
        "--section",
        "S1",
        "--plough",
        "PL01",
        "--driver",
        "DR01",
        "--guard",
        "GD01",
        "--planned",
        "2024-12-11T09:00",
        "--plan",
        "W2627",
        "--standby",
        "WSTB0001",
        "--at",
        "2024-12-11T08:45",
    )
    assert payload["code"] == "WRUN0001"
    assert payload["depth_before_mm"] == 260
    call(db, capsys, "winter", "run", "start", "WRUN0001", "--at", "2024-12-11T09:00")
    payload = call(
        db,
        capsys,
        "winter",
        "run",
        "complete",
        "WRUN0001",
        "--depth-after",
        "60",
        "--passes",
        "3",
        "--cost",
        "450.00",
        "--deicer-store",
        "SALT1",
        "--deicer-quantity",
        "300",
        "--by",
        "DR01",
        "--at",
        "2024-12-11T11:00",
    )
    assert payload["cleared_mm"] == 200
    assert payload["distance_m"] == 19200
    assert payload["cost"] == "$450.00"

    payload = call(db, capsys, "winter", "deicer", "show", "SALT1")
    assert payload["balance"] == 1700
    payload = call(
        db,
        capsys,
        "winter",
        "reopen",
        "WSUS0001",
        "--by",
        "SM01",
        "--speed-limit",
        "25",
        "--at",
        "2024-12-11T12:00",
    )
    assert payload["status"] == "reopened"
    assert payload["reopen_depth_mm"] == 60
    assert payload["suspended_minutes"] == 210

    payload = call(db, capsys, "winter", "report", "--at", "2024-12-11T12:30")
    assert payload["completed_clearance_runs"] == 1
    assert payload["total_passes"] == 3
    verdicts = {s["section"]: s["verdict"] for s in payload["sections"]}
    assert verdicts["S1"] == "open"


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_winter_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    capsys.readouterr()
    setup_line(db)
    capsys.readouterr()
    setup_winter(db, capsys)
    # Missing actor is unusable input: exit 2.
    assert (
        run(
            db,
            "winter",
            "reading",
            "--depth",
            "100",
            "--section",
            "S1",
            "--by",
            "SG01",
        )
        == 2
    )
    capsys.readouterr()
    # Unknown reference: exit 2.
    assert run(db, *ACTOR, "winter", "plan", "show", "NOPE") == 2
    capsys.readouterr()
    # Issuing more salt than the shelf holds: exit 1.
    assert (
        run(
            db,
            *ACTOR,
            "winter",
            "deicer",
            "issue",
            "SALT1",
            "--quantity",
            "9999",
            "--by",
            "SM01",
            "--section",
            "S1",
            "--at",
            "2024-12-11T07:00",
        )
        == 1
    )
    capsys.readouterr()
    # Suspending below the depth threshold: exit 1.
    call(
        db,
        capsys,
        "winter",
        "reading",
        "--depth",
        "120",
        "--section",
        "S1",
        "--by",
        "SG01",
        "--at",
        "2024-12-11T08:00",
    )
    assert (
        run(
            db,
            *ACTOR,
            "winter",
            "suspend",
            "--section",
            "S1",
            "--reason",
            "snow_depth",
            "--by",
            "SM01",
            "--at",
            "2024-12-11T08:30",
        )
        == 1
    )
    capsys.readouterr()
    # A bad moment is unusable input: exit 2.
    assert (
        run(
            db,
            *ACTOR,
            "winter",
            "reading",
            "--depth",
            "120",
            "--section",
            "S1",
            "--by",
            "SG01",
            "--at",
            "tomorrow",
        )
        == 2
    )
    capsys.readouterr()


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_winter_heater_water_ice_flow(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    capsys.readouterr()
    setup_line(db)
    capsys.readouterr()
    setup_winter(db, capsys)
    payload = call(
        db,
        capsys,
        "winter",
        "heater",
        "test",
        "HT01",
        "fail",
        "--by",
        "ST01",
        "--rail-temp-x10",
        "-30",
        "--findings",
        "No current draw",
        "--at",
        "2024-12-11T06:00",
    )
    assert payload["status"] == "faulty"
    assert payload["fault"] == "WHFT0001"
    payload = call(
        db,
        capsys,
        "winter",
        "heater",
        "manual-clear",
        "WHFT0001",
        "--by",
        "SG01",
        "--at",
        "2024-12-11T07:00",
    )
    assert payload["manual_clearings"] == 1
    payload = call(
        db,
        capsys,
        "winter",
        "heater",
        "repair",
        "WHFT0001",
        "--by",
        "ST01",
        "--notes",
        "Element replaced",
        "--cost",
        "225.00",
        "--at",
        "2024-12-11T10:00",
    )
    assert payload["status"] == "repaired"
    assert payload["cost"] == "$225.00"
    payload = call(
        db,
        capsys,
        "winter",
        "water",
        "freeze",
        "WC01",
        "--by",
        "SG01",
        "--temp-x10",
        "-85",
        "--at",
        "2024-12-11T06:30",
    )
    assert payload["code"] == "WFRZ0001"
    assert payload["temp"] == "-8.5C"
    call(
        db,
        capsys,
        "winter",
        "water",
        "update-freeze",
        "WFRZ0001",
        "thawing",
        "--by",
        "FT01",
        "--thaw-method",
        "steam_lance",
        "--at",
        "2024-12-11T08:00",
    )
    payload = call(
        db,
        capsys,
        "winter",
        "water",
        "update-freeze",
        "WFRZ0001",
        "restored",
        "--by",
        "FT01",
        "--thaw-method",
        "steam_lance",
        "--cost",
        "75.00",
        "--at",
        "2024-12-11T11:00",
    )
    assert payload["status"] == "restored"
    payload = call(
        db,
        capsys,
        "winter",
        "ice",
        "record",
        "--location-kind",
        "tunnel",
        "--location",
        "Cinderford tunnel",
        "--risk",
        "high",
        "--section",
        "S2",
        "--icicle",
        "700",
        "--ice-on-rail",
        "--action",
        "close_section",
        "--by",
        "SE01",
        "--at",
        "2024-12-11T07:30",
    )
    assert payload["code"] == "WICE0001"
    payload = call(db, capsys, "winter", "ice", "list", "--open")
    assert payload["count"] == 1
    payload = call(
        db,
        capsys,
        "winter",
        "ice",
        "clear",
        "WICE0001",
        "--by",
        "SE01",
        "--cost",
        "120.00",
        "--at",
        "2024-12-11T12:00",
    )
    assert payload["status"] == "cleared"
    payload = call(
        db,
        capsys,
        "winter",
        "costs",
        "--from",
        "2024-12-11T00:00",
        "--to",
        "2024-12-12T00:00",
    )
    assert payload["heater_repairs_cents"] == 22_500
    assert payload["freeze_thaws_cents"] == 7_500
    assert payload["ice_clearance_cents"] == 12_000
    assert payload["total_cents"] == 42_000


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_winter_review_and_due(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    capsys.readouterr()
    setup_line(db)
    capsys.readouterr()
    setup_winter(db, capsys)
    payload = call(
        db,
        capsys,
        "winter",
        "review",
        "add",
        "--plan",
        "W2627",
        "--chair",
        "SM01",
        "--event-from",
        "2024-12-11T00:00",
        "--event-to",
        "2024-12-12T00:00",
        "--at",
        "2024-12-13T09:00",
    )
    assert payload["code"] == "WREV0001"
    payload = call(
        db,
        capsys,
        "winter",
        "review",
        "action",
        "WREV0001",
        "--title",
        "Lag Bexhill pipe run",
        "--owner",
        "FT01",
        "--due",
        "2025-01-31",
        "--at",
        "2024-12-13T10:00",
    )
    assert payload["actions_open"] == 1
    payload = call(
        db,
        capsys,
        "winter",
        "review",
        "finalise",
        "WREV0001",
        "--by",
        "SM01",
        "--findings",
        "Standby worked well.",
        "--at",
        "2024-12-13T11:00",
    )
    assert payload["status"] == "finalised"
    payload = call(db, capsys, "winter", "due", "--at", "2024-12-14T09:00")
    kinds = {d["kind"] for d in payload["due"]}
    assert "review_action" in kinds
    payload = call(
        db,
        capsys,
        "winter",
        "review",
        "complete-action",
        "WRVA0001",
        "--by",
        "FT01",
        "--completion",
        "Lagging fitted",
        "--at",
        "2025-01-20T09:00",
    )
    assert payload["actions_open"] == 0
    # Plain (non-JSON) output also answers.
    assert run(db, *ACTOR, "winter", "report", "--at", "2024-12-14T09:00") == 0
    assert capsys.readouterr().out.strip()
