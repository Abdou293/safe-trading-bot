"""Account and prop-firm style rule settings.

All percentages are of the account's initial balance, except the consistency rule, which
is a share of total profit.
"""

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import StrEnum
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from tradingbot.risk.sizing import SizingMode, SizingSettings

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _zone(name: str) -> str:
    try:
        ZoneInfo(name)
    except Exception as error:
        raise ValueError(f"unknown time zone: {name}") from error
    return name


class SizingConfig(_Strict):
    mode: SizingMode = SizingMode.RISK_PERCENT
    risk_percent: Decimal = Field(default=Decimal(1), gt=0, le=100)
    fixed_qty: Decimal | None = Field(default=None, gt=0)
    max_leverage: Decimal = Field(default=Decimal(3), gt=0)

    @model_validator(mode="after")
    def _fixed_needs_quantity(self) -> "SizingConfig":
        self.settings()
        return self

    def settings(self) -> SizingSettings:
        return SizingSettings(self.mode, self.risk_percent, self.fixed_qty, self.max_leverage)


class DrawdownMode(StrEnum):
    STATIC = "static"  # measured from the initial balance
    TRAILING_EOD = "trailing-eod"  # follows the highest end-of-day equity
    TRAILING_INTRADAY = "trailing-intraday"  # follows the highest equity at any candle close


class DrawdownConfig(_Strict):
    mode: DrawdownMode = DrawdownMode.STATIC
    limit_percent: Decimal = Field(gt=0, le=100)
    lock_at_initial: bool = False  # a trailing floor never rises above the initial balance


class TradingHours(_Strict):
    """Signals are allowed only inside a window. A window may cross midnight."""

    timezone: str = "UTC"
    days: tuple[str, ...] = WEEKDAYS  # day on which the window starts
    windows: tuple[str, ...] = Field(min_length=1)  # "07:00-16:00", local time

    @field_validator("timezone")
    @classmethod
    def _known_zone(cls, value: str) -> str:
        return _zone(value)

    @field_validator("days")
    @classmethod
    def _known_days(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        unknown = set(value) - set(WEEKDAYS)
        if unknown:
            raise ValueError(f"unknown days: {sorted(unknown)}")
        return value

    @field_validator("windows")
    @classmethod
    def _readable(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for window in value:
            start, end = _parse_window(window)
            if start == end:
                raise ValueError(f"empty trading window: {window}")
        return value

    def contains(self, moment: datetime) -> bool:
        local = moment.astimezone(ZoneInfo(self.timezone))
        now = local.time()
        for window in self.windows:
            start, end = _parse_window(window)
            if start < end:
                if start <= now < end and self._allowed(local.date()):
                    return True
            elif now >= start:
                if self._allowed(local.date()):
                    return True
            elif now < end and self._allowed(local.date() - timedelta(days=1)):
                return True
        return False

    def _allowed(self, day: date) -> bool:
        return WEEKDAYS[day.weekday()] in self.days


def _parse_window(window: str) -> tuple[time, time]:
    try:
        start, end = window.split("-")
        return time.fromisoformat(start.strip()), time.fromisoformat(end.strip())
    except ValueError as error:
        raise ValueError(f"trading window must look like 07:00-16:00, got {window!r}") from error


class AccountConfig(_Strict):
    name: str = Field(pattern=r"^[A-Za-z0-9_-]+$")
    initial_balance: Decimal = Field(gt=0)
    sizing: SizingConfig = Field(default_factory=SizingConfig)
    fee_rate: Decimal = Field(default=Decimal("0.0005"), ge=0)  # per side, for estimates

    day_timezone: str = "UTC"
    day_reset: time = time(0, 0)
    warn_at_percent: Decimal = Field(default=Decimal(80), gt=0, lt=100)

    daily_loss_limit_percent: Decimal | None = Field(default=None, gt=0, le=100)
    max_drawdown: DrawdownConfig | None = None
    max_position_notional: Decimal | None = Field(default=None, gt=0)
    max_trades_per_day: int | None = Field(default=None, ge=1)
    trading_hours: TradingHours | None = None
    consistency_max_day_percent: Decimal | None = Field(default=None, gt=0, le=100)
    profit_target_percent: Decimal | None = Field(default=None, gt=0)
    min_trading_days: int = Field(default=0, ge=0)

    @field_validator("day_timezone")
    @classmethod
    def _known_zone(cls, value: str) -> str:
        return _zone(value)

    def trading_day(self, moment: datetime) -> date:
        """The account's day containing ``moment``; it starts at ``day_reset`` local time."""
        local = moment.astimezone(ZoneInfo(self.day_timezone))
        if local.time() < self.day_reset:
            return local.date() - timedelta(days=1)
        return local.date()

    def amount(self, percent: Decimal) -> Decimal:
        return self.initial_balance * percent / 100
