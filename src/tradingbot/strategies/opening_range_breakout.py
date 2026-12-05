"""EDUCATIONAL EXAMPLE: opening range breakout. Not designed to be profitable.

The session start is a wall-clock time in an IANA time zone, so daylight saving changes
move the UTC open automatically. Only the first breakout of a session is reported.
"""

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator

from tradingbot.domain.ideas import Direction, TradeIdea
from tradingbot.domain.instrument import Instrument
from tradingbot.domain.timeframe import Timeframe
from tradingbot.strategies.base import CandleWindow, Strategy, StrategyParams, build_idea


class OpeningRangeParams(StrategyParams):
    session_start: time = time(0, 0)
    timezone: str = "UTC"
    range_minutes: int = Field(default=30, ge=1)
    trade_window_minutes: int = Field(default=240, ge=1)

    @field_validator("session_start")
    @classmethod
    def _local_time_only(cls, value: time) -> time:
        if value.tzinfo is not None:
            raise ValueError("give the session start without an offset and set 'timezone'")
        return value

    @field_validator("timezone")
    @classmethod
    def _known_zone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise ValueError(f"unknown IANA time zone: {value}") from error
        return value

    @property
    def session_length(self) -> timedelta:
        return timedelta(minutes=self.range_minutes + self.trade_window_minutes)


class OpeningRangeBreakout(Strategy):
    name = "opening_range_breakout"
    params_model = OpeningRangeParams
    params: OpeningRangeParams

    def min_bars(self, timeframe: Timeframe) -> int:
        self._check_timeframe(timeframe)
        return self.params.range_minutes // timeframe.minutes + 1

    def window_bars(self, timeframe: Timeframe) -> int:
        """The window must reach back from the end of the trade window to the open."""
        self._check_timeframe(timeframe)
        total = self.params.range_minutes + self.params.trade_window_minutes
        return -(-total // timeframe.minutes)

    def session_open(self, moment: datetime) -> datetime | None:
        """UTC open of the session containing ``moment``, if any."""
        zone = ZoneInfo(self.params.timezone)
        local_date = moment.astimezone(zone).date()
        for day in (local_date, local_date - timedelta(days=1)):
            local_open = datetime.combine(day, self.params.session_start, tzinfo=zone)
            start = local_open.astimezone(UTC)
            if start <= moment < start + self.params.session_length:
                return start
        return None

    def on_candle(self, window: CandleWindow, instrument: Instrument) -> TradeIdea | None:
        candle = window.last
        start = self.session_open(candle.open_time)
        if start is None:
            return None
        range_end = start + timedelta(minutes=self.params.range_minutes)
        if candle.open_time < range_end:
            return None
        opening = [c for c in window.candles if start <= c.open_time < range_end]
        if len(opening) != self.params.range_minutes // window.series.timeframe.minutes:
            return None  # the opening range is incomplete: never guess it
        high = max(c.high for c in opening)
        low = min(c.low for c in opening)
        earlier = (c for c in window.candles if range_end <= c.open_time < candle.open_time)
        if any(c.close > high or c.close < low for c in earlier):
            return None  # this session already broke out
        if candle.close > high:
            direction, stop, reason = Direction.LONG, low, "close above the opening range"
        elif candle.close < low:
            direction, stop, reason = Direction.SHORT, high, "close below the opening range"
        else:
            return None
        return build_idea(
            direction=direction,
            entry=candle.close,
            stop=stop,
            params=self.params,
            instrument=instrument,
            reason=reason,
        )

    def _check_timeframe(self, timeframe: Timeframe) -> None:
        if timeframe is Timeframe.D1 or self.params.range_minutes % timeframe.minutes:
            raise ValueError(
                f"range of {self.params.range_minutes} minutes does not fit timeframe "
                f"{timeframe.value}"
            )
        start = self.params.session_start
        if (start.hour * 60 + start.minute) % min(timeframe.minutes, 60):
            raise ValueError(f"session start {start} is not aligned to {timeframe.value}")
