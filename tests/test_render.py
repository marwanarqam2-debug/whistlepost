import json

from whistlepost.render import render_json, render_payload


def test_scalar_rendering() -> None:
    text = render_payload(
        {
            "code": "ALP",
            "has_loop": True,
            "has_coal": False,
            "fee_cents": 1250,
            "milepost_m": 6400,
            "weight_kg": 32000,
            "note": None,
            "sections": ["S1", "S2"],
            "empty": [],
        }
    )
    assert "code: ALP" in text
    assert "has_loop: yes" in text
    assert "has_coal: no" in text
    assert "fee_cents: $12.50" in text
    assert "milepost_m: 6.4km" in text
    assert "weight_kg: 32.0t" in text
    assert "note: -" in text
    assert "sections: S1, S2" in text
    assert "empty: -" in text


def test_table_rendering_aligns_and_formats() -> None:
    text = render_payload(
        {
            "stations": [
                {"code": "ALP", "name": "Alport", "fee_cents": 600},
                {"code": "BEX", "name": "Bexhill Road", "fee_cents": None},
            ],
            "count": 2,
        }
    )
    lines = text.splitlines()
    assert lines[0] == "stations:"
    assert lines[1].startswith("code")
    assert "fee_cents" in lines[1]
    assert set(lines[2].replace(" ", "")) == {"-"}
    assert "$6.00" in lines[3]
    assert lines[4].rstrip().endswith("-")
    assert lines[5] == "count: 2"


def test_nested_dict_and_empty_list() -> None:
    text = render_payload(
        {
            "health": {
                "healthy": True,
                "counts": {"stations": 3},
                "rows": [{"code": "ALP"}],
            },
            "nothing": [],
        }
    )
    assert "health:" in text
    assert "  healthy: yes" in text
    assert "  rows:" in text
    assert "    code" in text
    assert "nothing: -" in text


def test_json_rendering_is_verbatim() -> None:
    payload = {"b": [1, 2], "a": {"fee_cents": 5}}
    assert json.loads(render_json(payload)) == payload


def test_empty_and_missing_cells() -> None:
    text = render_payload(
        {
            "rows": [{"code": "ALP", "note": "x"}, {"code": "BEX"}],
            "nested": {"items": [], "label": "none yet"},
            "refund_cents": -450,
            "ratio": 3,
        }
    )
    assert "refund_cents: -$4.50" in text
    assert "  items: -" in text
    assert "  label: none yet" in text
    # A key missing from a later row renders as a dash, not a crash.
    bex_line = next(line for line in text.splitlines() if line.startswith("BEX"))
    assert bex_line.rstrip().endswith("-")


def test_nested_table_indentation() -> None:
    text = render_payload({"report": {"open": [{"code": "FBR0001", "days": 3}]}})
    lines = text.splitlines()
    assert lines[0] == "report:"
    assert lines[1] == "  open:"
    assert lines[2].startswith("    code")
    assert "FBR0001" in lines[4]
