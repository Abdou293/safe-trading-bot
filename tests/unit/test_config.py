from pathlib import Path

import pytest

from tradingbot.app.cli import demo
from tradingbot.app.config import AppConfig, load_config

EXAMPLE = Path(__file__).resolve().parents[2] / "config" / "strategies.example.yaml"
ENTRY = {"name": "sma_crossover", "symbol": "X", "timeframe": "5m"}


def test_example_configuration_builds_an_engine():
    engine = load_config(EXAMPLE).build_engine()
    assert sorted(engine.required_history().values()) == [54, 140, 500]


@pytest.mark.parametrize(
    "data",
    [
        {"strategies": [{**ENTRY, "name": "unknown"}]},
        {"strategies": [{**ENTRY, "params": {"fsat": 3}}]},
        {"strategies": [ENTRY, ENTRY]},
        {"strategies": [ENTRY], "warmup_multiplier": 2},
        {"strategies": [ENTRY], "surprise": True},
        {"strategies": []},
    ],
)
def test_invalid_configuration_fails_at_start_up(data):
    with pytest.raises(ValueError):
        AppConfig.model_validate(data)


def test_missing_instrument_rules_are_an_error():
    with pytest.raises(ValueError, match="no instrument"):
        AppConfig.model_validate({"strategies": [ENTRY]}).build_engine()


def test_demo_is_labelled_synthetic_and_reproducible():
    first = demo(EXAMPLE, candles=800, seed=3)
    assert first[0].startswith("SYNTHETIC DATA")
    assert first == demo(EXAMPLE, candles=800, seed=3)
