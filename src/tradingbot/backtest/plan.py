"""The backtest plan: everything that is fixed before results are seen."""

import itertools
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from tradingbot.backtest.simulator import CostModel, SimulationSettings
from tradingbot.domain.timeframe import Timeframe
from tradingbot.risk.sizing import SizingSettings
from tradingbot.strategies.base import DEFAULT_WARMUP_MULTIPLIER, MIN_WARMUP_MULTIPLIER
from tradingbot.strategies.registry import create_strategy

MAX_PARAMETER_SETS = 20


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class StrategyPlan(_Strict):
    name: str
    timeframe: Timeframe
    params: dict[str, Any] = Field(default_factory=dict)  # the default set
    grid: dict[str, list[Any]] = Field(default_factory=dict)  # explored by walk-forward

    def parameter_sets(self) -> list[dict[str, Any]]:
        """The default set first, then every other combination of the grid."""
        sets = [dict(self.params)]
        for values in itertools.product(*self.grid.values()):
            candidate = {**self.params, **dict(zip(self.grid, values, strict=True))}
            if candidate not in sets:
                sets.append(candidate)
        return sets


class Criteria(_Strict):
    """Pass criteria fixed before a run. A strategy must pass on every symbol."""

    sample: Literal["walk-forward", "default-parameters"]
    max_drawdown_pct: float = Field(gt=0, le=100)
    min_trades: int = Field(default=0, ge=0)


class BacktestPlan(_Strict):
    exchange: str
    symbols: list[str] = Field(min_length=1)
    warmup_start: date  # data before ``start`` only warms up the strategies
    start: date
    end: date  # exclusive
    execution_timeframe: Timeframe = Timeframe.M1
    initial_balance: Decimal = Field(default=Decimal(10_000), gt=0)
    risk_percent: Decimal = Field(default=Decimal(1), gt=0, le=100)
    max_leverage: Decimal = Field(default=Decimal(3), gt=0)
    fee_rate: Decimal = Field(default=Decimal("0.0005"), ge=0)
    slippage: Decimal = Field(default=Decimal("0.0002"), ge=0)
    latency_seconds: int = Field(default=60, ge=0)
    latency_comparison_seconds: list[int] = Field(default_factory=lambda: [0, 60, 300])
    warmup_multiplier: int = Field(default=DEFAULT_WARMUP_MULTIPLIER, ge=MIN_WARMUP_MULTIPLIER)
    train_months: int = Field(default=6, ge=1)
    test_months: int = Field(default=2, ge=1)
    min_trades: int = Field(default=30, ge=1)
    criteria: Criteria | None = None
    strategies: list[StrategyPlan] = Field(min_length=1)

    @model_validator(mode="after")
    def _validate(self) -> "BacktestPlan":
        if not self.warmup_start <= self.start < self.end:
            raise ValueError("expected warmup_start <= start < end")
        for plan in self.strategies:
            sets = plan.parameter_sets()
            if len(sets) > MAX_PARAMETER_SETS:
                raise ValueError(f"{plan.name}: {len(sets)} parameter sets, limit is 20")
            if plan.timeframe.minutes % self.execution_timeframe.minutes:
                raise ValueError("signal candles must be whole multiples of execution candles")
            for params in sets:
                create_strategy(plan.name, params, self.warmup_multiplier).window_bars(
                    plan.timeframe
                )
        return self

    @staticmethod
    def moment(day: date) -> datetime:
        return datetime.combine(day, time(0), tzinfo=UTC)

    def timeframes(self) -> list[Timeframe]:
        wanted = {self.execution_timeframe, *(s.timeframe for s in self.strategies)}
        return sorted(wanted, key=lambda t: t.minutes)

    def settings(self, latency_seconds: int | None = None) -> SimulationSettings:
        seconds = self.latency_seconds if latency_seconds is None else latency_seconds
        return SimulationSettings(
            self.initial_balance,
            SizingSettings(risk_percent=self.risk_percent, max_leverage=self.max_leverage),
            CostModel(self.fee_rate, self.slippage),
            timedelta(seconds=seconds),
        )


def load_plan(path: Path) -> BacktestPlan:
    return BacktestPlan.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
