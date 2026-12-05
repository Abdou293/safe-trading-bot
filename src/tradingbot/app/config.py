"""Strategy configuration loaded from YAML and validated."""

from collections.abc import Mapping
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from tradingbot.domain.candle import SeriesKey
from tradingbot.domain.instrument import Instrument
from tradingbot.domain.timeframe import Timeframe
from tradingbot.engine.engine import Engine, StrategyBinding
from tradingbot.risk.config import AccountConfig
from tradingbot.strategies.base import DEFAULT_WARMUP_MULTIPLIER, MIN_WARMUP_MULTIPLIER
from tradingbot.strategies.registry import create_strategy


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class InstrumentConfig(_Strict):
    """Precision rules for offline modes. Live adapters read them from the exchange."""

    tick_size: Decimal = Field(gt=0)
    qty_step: Decimal = Field(gt=0)
    min_qty: Decimal = Field(ge=0)
    min_notional: Decimal = Field(default=Decimal(0), ge=0)


class StrategyConfig(_Strict):
    name: str
    symbol: str
    timeframe: Timeframe
    enabled: bool = True
    params: dict[str, Any] = Field(default_factory=dict)


class AppConfig(_Strict):
    exchange: str = "binance"  # public market data source; part of every signal ID
    accounts: list[AccountConfig] = Field(default_factory=list)  # needed for live signals
    tracking_latency_seconds: int = Field(default=60, ge=0)  # earliest assumed entry
    warmup_multiplier: int = Field(default=DEFAULT_WARMUP_MULTIPLIER, ge=MIN_WARMUP_MULTIPLIER)
    max_signal_delay_seconds: int = Field(default=60, ge=1)
    instruments: dict[str, InstrumentConfig] = Field(default_factory=dict)
    strategies: list[StrategyConfig] = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_strategies(self) -> "AppConfig":
        names = [account.name for account in self.accounts]
        if len(names) != len(set(names)):
            raise ValueError("account names must be unique")
        seen = set()
        for entry in self.strategies:
            key = (entry.name, entry.symbol, entry.timeframe)
            if key in seen:
                raise ValueError(f"duplicate strategy entry: {key}")
            seen.add(key)
            # Fail at start-up, also for disabled entries that may be toggled on later.
            strategy = create_strategy(entry.name, entry.params, self.warmup_multiplier)
            strategy.window_bars(entry.timeframe)
        return self

    def offline_instruments(self) -> dict[str, Instrument]:
        return {
            symbol: Instrument(symbol, **config.model_dump())
            for symbol, config in self.instruments.items()
        }

    def build_engine(self, instruments: Mapping[str, Instrument] | None = None) -> Engine:
        known = self.offline_instruments() if instruments is None else instruments
        bindings = []
        for entry in self.strategies:
            if not entry.enabled:
                continue
            if entry.symbol not in known:
                raise ValueError(f"no instrument rules for {entry.symbol}")
            bindings.append(
                StrategyBinding(
                    create_strategy(entry.name, entry.params, self.warmup_multiplier),
                    known[entry.symbol],
                    SeriesKey(entry.symbol, entry.timeframe),
                )
            )
        return Engine(bindings, timedelta(seconds=self.max_signal_delay_seconds))


def load_config(path: Path) -> AppConfig:
    return AppConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
