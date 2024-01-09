import argparse
from datetime import date

import pytest

from whistlepost.errors import ValidationError
from whistlepost.handler_helpers import optional_on


def test_optional_on_parses_and_defaults() -> None:
    assert optional_on(argparse.Namespace(on="2026-06-06")) == date(2026, 6, 6)
    assert optional_on(argparse.Namespace(on=None)) is None
    assert optional_on(argparse.Namespace(on="")) is None
    assert optional_on(argparse.Namespace()) is None


def test_optional_on_rejects_garbage() -> None:
    with pytest.raises(ValidationError):
        optional_on(argparse.Namespace(on="next Tuesday"))
