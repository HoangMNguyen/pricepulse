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


def test_ikea_stores_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("IKEA_STORES", raising=False)
    assert Settings(_env_file=None).ikea_stores == []
    monkeypatch.setenv("IKEA_STORES", "211, 026,1129")
    assert Settings(_env_file=None).ikea_stores == ["211", "026", "1129"]  # codes stay text


@pytest.mark.parametrize(
    "value",
    [
        "211,Conshohocken",
        "２１１",  # digits, but not the ASCII ones a store code is made of
        ",".join(str(100 + i) for i in range(MAX_IKEA_STORES + 1)),
    ],
)
def test_malformed_ikea_stores_are_rejected(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("IKEA_STORES", value)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_env_example_parses(monkeypatch: pytest.MonkeyPatch) -> None:
    example = Path(__file__).resolve().parents[2] / ".env.example"
    monkeypatch.delenv("ALERT_RECIPIENTS", raising=False)
    s = Settings(_env_file=example)
    assert s.alert_recipients == ["you@example.com"]
    assert s.database_url and s.database_url.endswith("/pricepulse")
    assert s.user_agent == "pricepulse/0.1"
