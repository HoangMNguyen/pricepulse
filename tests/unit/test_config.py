from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from pricepulse.config import MAX_IKEA_STORES, Settings


def test_recipients_from_comma_separated_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALERT_RECIPIENTS", "a@example.com, b@example.com")
    monkeypatch.setenv("ALERT_MIN_DISCOUNT_PCT", "15")
    s = Settings(_env_file=None)
    assert s.alert_recipients == ["a@example.com", "b@example.com"]
    assert s.alert_min_discount_pct == Decimal("15")


def test_ikea_stock_places_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("IKEA_ZIP", "IKEA_STORES"):
        monkeypatch.delenv(name, raising=False)
    unset = Settings(_env_file=None)
    assert (unset.ikea_zip, unset.ikea_stores) == (None, [])
    monkeypatch.setenv("IKEA_ZIP", "19145")
    monkeypatch.setenv("IKEA_STORES", "211, 026,1129")
    s = Settings(_env_file=None)
    assert (s.ikea_zip, s.ikea_stores) == ("19145", ["211", "026", "1129"])  # codes stay text


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("IKEA_ZIP", "1914"),
        ("IKEA_ZIP", "Philadelphia"),
        ("IKEA_STORES", "211,Conshohocken"),
        ("IKEA_STORES", "２１１"),  # digits, but not the ASCII ones a store code is made of
        ("IKEA_STORES", ",".join(str(100 + i) for i in range(MAX_IKEA_STORES + 1))),
    ],
)
def test_malformed_ikea_stock_places_are_rejected(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_env_example_parses(monkeypatch: pytest.MonkeyPatch) -> None:
    example = Path(__file__).resolve().parents[2] / ".env.example"
    monkeypatch.delenv("ALERT_RECIPIENTS", raising=False)
    s = Settings(_env_file=example)
    assert s.alert_recipients == ["you@example.com"]
    assert s.database_url and s.database_url.endswith("/pricepulse")
    assert s.user_agent == "pricepulse/0.1"
