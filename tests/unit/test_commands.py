"""Chat commands, run-time settings and the journal."""

import csv
import io
from datetime import timedelta

import pytest

from conftest import SYMBOL, event
from helpers import SIGNAL_TIME, Rig, account, d, minute
from tradingbot.app.config import AppConfig, with_overrides
from tradingbot.journal.records import records, to_csv
from tradingbot.notify.commands import Commands
from tradingbot.risk.ledger import TradeStatus

NOW = SIGNAL_TIME + timedelta(minutes=1)


def configuration(accounts):
    return AppConfig.model_validate(
        {
            "accounts": [a.model_dump() for a in accounts],
            "strategies": [
                {"name": "sma_crossover", "symbol": SYMBOL, "timeframe": "5m"},
                {"name": "sma_crossover", "symbol": "ETH/USDT:USDT", "timeframe": "5m"},
            ],
        }
    )


class Chat:
    def __init__(self, path, accounts=None):
        self.rig = Rig(path, accounts)
        self.reloads = 0
        self.commands = Commands(
            self.rig.store, configuration(self.rig.accounts), on_settings_changed=self._reload
        )
        self.rig.first_signal()
        self.id = self.rig.read(lambda tx: tx.signals())[0].id

    def _reload(self):
        self.reloads += 1

    def __call__(self, text, at=NOW):
        return self.commands.run(text, at)

    def trade(self):
        return self.rig.read(lambda tx: tx.trades())[0]

    def overrides(self):
        return self.rig.read(lambda tx: tx.overrides())


@pytest.fixture
def chat(tmp_path):
    return Chat(tmp_path / "bot.db")


def test_information_commands(chat):
    chat.rig.feed(minute(0, 100))
    assert "running" in chat("/status") and "sma_crossover" in chat("/status")
    assert chat.id[:8] in chat("/signals")
    assert "[main]" in chat("/risk") and "open risk" in chat("/risk")
    assert "unreported" in chat("/journal")
    assert "/kill" in chat("/help")


def test_fill_exit_and_journal_with_a_short_id(chat):
    assert "filled" in chat(f"/fill {chat.id[:4]} 10 100.5")
    assert "exit stored" in chat(f"/exit {chat.id[:6].upper()} 102 10 0.5")
    trade = chat.trade()
    assert trade.status is TradeStatus.CLOSED and trade.exits[0].pnl == d("14.5")
    chat(f"/note {chat.id[:4]} =followed the plan")
    [row] = chat.rig.read(lambda tx: records(tx, chat.rig.accounts))[-1:]
    sheet = next(csv.DictReader(io.StringIO(to_csv([row]))))
    assert sheet["notes"] == "'=followed the plan"  # never a spreadsheet formula
    assert sheet["pnl"].startswith("14.5")


def test_journal_lists_taken_held_back_and_why(chat):
    chat.rig.feed(event(4))
    rows = chat.rig.read(lambda tx: records(tx, chat.rig.accounts))
    found = {(r.status, r.reason) for r in rows}
    assert {
        ("unreported", "test"),
        ("blocked", "signal-active"),
        ("suppressed", "warm-up"),
    } <= found
    assert rows[-1].time >= rows[0].time


def test_r_multiple_uses_the_planned_risk(chat):
    chat(f"/fill {chat.id} 10 100")
    chat(f"/exit {chat.id} 102 10 0")
    row = chat.rig.read(lambda tx: records(tx, chat.rig.accounts))[-1]
    assert (row.pnl, row.r_multiple, row.exit_price) == (d(20), d(2), d(102))


@pytest.mark.parametrize(
    "text",
    [
        "/fill",
        "/fill {id} ten 100",
        "/fill {id} -1 100",
        "/fill ab 1 100",
        "/fill ffffffffffff 1 100",
        "/exit {id} 100",
        "/exit {id} NaN",
        "/skip {id} nobody",
        "/note {id}",
        "/toggle nothing on",
        "/toggle sma_crossover maybe",
        "/toggle sma_crossover on DOGE",
        "/set sma_crossover speed 3",
        "/set sma_crossover fast many",
        "/set sma_crossover fast 500",
        "/journal x",
    ],
)
def test_bad_input_changes_nothing(chat, text):
    before = (chat.trade(), chat.overrides())
    reply = chat(text.format(id=chat.id))
    assert reply.startswith("Not done:"), reply
    assert (chat.trade(), chat.overrides()) == before and chat.reloads == 0


def test_unlifting_the_kill_switch_is_not_a_chat_command(chat):
    chat("/kill")
    for text in ("/unkill", "/reset-account main", "/reset_account main"):
        assert chat(text).startswith("Unknown command")
    assert "KILL SWITCH" in chat("/resume") and "KILL SWITCH ON" in chat("/status")


def test_pause_and_resume(chat):
    assert "Paused" in chat("/pause")
    assert "paused" in chat("/status")
    assert chat("/resume") == "Resumed."


def test_account_must_be_named_when_there_are_several(tmp_path):
    chat = Chat(tmp_path / "bot.db", [account(name="a"), account(name="b")])
    assert "which account" in chat(f"/skip {chat.id}")
    assert "skipped" in chat(f"/skip {chat.id} b")
    assert chat.commands.controller.skip_all(chat.id, NOW) == ["a"]


def test_set_is_validated_stored_and_asks_for_a_restart(chat):
    reply = chat("/set sma_crossover fast 10 BTC")
    assert reply.startswith("Stored") and chat.reloads == 1
    assert chat.overrides() == {("sma_crossover", SYMBOL, "5m"): {"fast": 10}}
    chat("/set sma_crossover reward_multiples 1,3")
    assert len(chat.overrides()) == 2
    assert "fast=10" in chat("/status")


def test_set_is_all_or_nothing_across_symbols(chat):
    chat("/set sma_crossover slow 100 BTC")
    # 60 is a valid fast period for BTC (slow 100) but not for ETH (slow 50).
    assert chat("/set sma_crossover fast 60").startswith("Not done:")
    assert list(chat.overrides()) == [("sma_crossover", SYMBOL, "5m")]


def test_toggle_applies_to_the_matching_symbols_only(chat):
    assert "ETH/USDT:USDT" in chat("/toggle sma_crossover off eth")
    assert chat.overrides() == {("sma_crossover", "ETH/USDT:USDT", "5m"): {"enabled": False}}
    status = chat("/status")
    assert f"{SYMBOL} 5m: on" in status and "ETH/USDT:USDT 5m: off" in status


def test_a_switched_off_strategy_is_held_back_at_once_and_after_a_restart(tmp_path):
    rig = Rig(tmp_path / "bot.db")
    with rig.store.transaction() as tx:
        tx.set_override(("always_long", SYMBOL, "5m"), "enabled", False, NOW)
    rig.first_signal()
    rig.restart()
    rig.warm(4)
    rig.feed(event(4))
    assert [e.reason for e in rig.journal("blocked")] == ["disabled", "disabled"]
    assert not rig.messages("signal:")
    with rig.store.transaction() as tx:
        tx.set_override(("always_long", SYMBOL, "5m"), "enabled", True, NOW)
    rig.feed(event(5))
    assert len(rig.messages("signal:")) == 1


def test_an_invalid_stored_change_is_ignored_not_fatal(chat):
    config = configuration(chat.rig.accounts)
    stored = {("sma_crossover", SYMBOL, "5m"): {"fast": 999, "slow": 80}}
    applied, problems = with_overrides(config, stored)
    assert applied.strategies[0].params == {"slow": 80} and "fast=999" in problems[0]


def test_an_update_is_handled_once(chat):
    assert chat.commands.first_time(7, NOW)
    assert not chat.commands.first_time(7, NOW)
