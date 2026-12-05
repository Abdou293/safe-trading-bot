"""Switching strategies and changing their parameters at run time."""

import json
from datetime import datetime
from typing import Any

from tradingbot.app.config import (
    AppConfig,
    StrategyConfig,
    entry_key,
    validate_strategy,
    with_overrides,
)
from tradingbot.persistence.store import JournalEntry, Store, Transaction
from tradingbot.strategies.registry import create_strategy


class SettingError(ValueError):
    """The change was refused and nothing was stored."""


class StrategySettings:
    def __init__(self, store: Store, config: AppConfig) -> None:
        self._store = store
        self._config = config

    def current(self) -> list[tuple[StrategyConfig, dict[str, Any]]]:
        """Every configured strategy as it runs now, with the changes made at run time."""
        with self._store.transaction() as tx:
            overrides = tx.overrides()
        config, _ = with_overrides(self._config, overrides)
        return [(entry, overrides.get(entry_key(entry), {})) for entry in config.strategies]

    def toggle(self, strategy: str, on: bool, at: datetime, symbol: str | None = None) -> list[str]:
        with self._store.transaction() as tx:
            entries = self._matching(strategy, symbol)
            for entry in entries:
                self._store_change(tx, entry, "enabled", on, at)
        return [f"{entry.symbol} {entry.timeframe.value}" for entry in entries]

    def set_param(
        self, strategy: str, name: str, text: str, at: datetime, symbol: str | None = None
    ) -> list[str]:
        """Validate for every matching entry first, then store. All or nothing."""
        with self._store.transaction() as tx:
            config, _ = with_overrides(self._config, tx.overrides())
            entries = self._matching(strategy, symbol, config)
            changes = []
            for entry in entries:
                known = create_strategy(
                    entry.name, entry.params, config.warmup_multiplier
                ).params.model_dump(mode="json")
                if name not in known:
                    raise SettingError(f"unknown parameter {name}; known: {', '.join(known)}")
                value = _parse(text, known[name])
                changed = entry.model_copy(update={"params": {**entry.params, name: value}})
                try:
                    validate_strategy(changed, config.warmup_multiplier)
                except ValueError as error:
                    raise SettingError(f"{name}={text} is not valid: {_short(error)}") from error
                changes.append((entry, value))
            for entry, value in changes:
                self._store_change(tx, entry, name, value, at)
        return [f"{entry.symbol} {entry.timeframe.value}" for entry in entries]

    def _matching(
        self, strategy: str, symbol: str | None, config: AppConfig | None = None
    ) -> list[StrategyConfig]:
        entries = (config or self._config).strategies
        found = [e for e in entries if e.name == strategy]
        if not found:
            names = sorted({e.name for e in entries})
            raise SettingError(f"unknown strategy {strategy}; configured: {', '.join(names)}")
        if symbol is not None:
            wanted = symbol.upper()
            found = [e for e in found if wanted in (e.symbol.upper(), e.symbol.split("/")[0])]
            if not found:
                raise SettingError(f"{strategy} is not configured for {symbol}")
        return found

    @staticmethod
    def _store_change(
        tx: Transaction, entry: StrategyConfig, name: str, value: Any, at: datetime
    ) -> None:
        tx.set_override(entry_key(entry), name, value, at)
        text = f"{name}={json.dumps(value)}"
        key = f"setting:{':'.join(entry_key(entry))}:{text}:{at.isoformat()}"
        tx.record(
            JournalEntry(
                key[:200],
                at,
                "control",
                text,
                entry.symbol,
                strategy=entry.name,
                timeframe=entry.timeframe.value,
            )
        )


def _parse(text: str, current: Any) -> Any:
    """Lists are written as JSON; other values are left to the parameter validation."""
    if isinstance(current, list):
        try:
            return json.loads(text if text.startswith("[") else f"[{text}]")
        except json.JSONDecodeError as error:
            raise SettingError(f"expected a list such as [1,2], got {text}") from error
    if isinstance(current, bool):
        if text.lower() not in ("true", "false", "on", "off"):
            raise SettingError("expected true or false")
        return text.lower() in ("true", "on")
    for kind in (int, float):
        if isinstance(current, kind):
            try:
                return kind(text)
            except ValueError as error:
                raise SettingError(f"expected a number, got {text}") from error
    return text


def _short(error: ValueError) -> str:
    return " ".join(str(error).split())[:200]
