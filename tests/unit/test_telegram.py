"""Telegram edge: who may talk to the bot, and what a failed delivery means."""

import asyncio
import logging
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TimedOut
from test_commands import configuration

from helpers import SIGNAL_TIME, Rig
from tradingbot.app.logs import FORMAT, RedactingFormatter
from tradingbot.app.secrets import MissingSecret, telegram_secrets
from tradingbot.notify.commands import Commands
from tradingbot.notify.telegram import LIMIT, TelegramBot, TelegramSender, clip
from tradingbot.risk.ledger import TradeStatus
from tradingbot.signals.outbox import Dispatcher, MessageStatus

NOW = SIGNAL_TIME + timedelta(seconds=5)
OWNER = 4242
FAKE_TOKEN = "123456789:" + "x" * 35


class FakeBot:
    def __init__(self, *failures):
        self.failures = list(failures)
        self.sent = []

    async def send_message(self, chat_id, text, reply_markup=None):
        if self.failures:
            raise self.failures.pop(0)
        self.sent.append((chat_id, text, reply_markup))


def caused(error, cause):
    error.__cause__ = cause
    return error


@pytest.fixture
def rig(tmp_path):
    rig = Rig(tmp_path / "bot.db")
    rig.first_signal()
    return rig


def deliver(rig, bot, **sender):
    dispatcher = Dispatcher(rig.store, TelegramSender(bot, OWNER, **sender))
    asyncio.run(dispatcher.flush(NOW))
    return rig.messages("signal:")[0].status


def test_signal_goes_to_the_owner_with_a_skip_button(rig):
    bot = FakeBot()
    assert deliver(rig, bot) is MessageStatus.SENT
    [(chat, text, markup)] = bot.sent
    button = markup.inline_keyboard[0][0]
    assert chat == OWNER and text.startswith("SIGNAL")
    assert button.callback_data.startswith("skip:") and len(button.callback_data) <= 64


@pytest.mark.parametrize(
    "error",
    [
        RetryAfter(3),
        Forbidden("bot was blocked"),
        caused(NetworkError("down"), httpx.ConnectError("refused")),
        caused(TimedOut(), httpx.ConnectTimeout("slow")),
        caused(TimedOut(), httpx.PoolTimeout("busy")),
    ],
)
def test_certainly_undelivered_messages_stay_queued(rig, error):
    assert deliver(rig, FakeBot(error)) is MessageStatus.PENDING
    assert deliver(rig, FakeBot()) is MessageStatus.SENT


@pytest.mark.parametrize(
    "error",
    [caused(TimedOut(), httpx.ReadTimeout("no answer")), NetworkError("Bad Gateway")],
)
def test_an_unclear_outcome_is_never_resent(rig, error):
    bot = FakeBot(error)
    assert deliver(rig, bot) is MessageStatus.UNCERTAIN
    assert [text for _, text, _ in bot.sent if text.startswith("SIGNAL")] == []


def test_a_refused_message_does_not_block_the_queue(rig):
    bot = FakeBot(BadRequest("message is not valid"))
    assert deliver(rig, bot) is MessageStatus.FAILED
    assert "refused" in bot.sent[0][1]
    assert rig.read(lambda tx: tx.trades())[0].status is TradeStatus.RELEASED


def test_nothing_is_attempted_before_telegram_is_connected(rig):
    bot = FakeBot()
    assert deliver(rig, bot, ready=lambda: False) is MessageStatus.PENDING
    assert not bot.sent


def test_long_messages_are_clipped():
    assert len(clip("x" * 10_000)) == LIMIT


# -- incoming ------------------------------------------------------------------------------


class Incoming:
    def __init__(self, rig, tmp_path):
        self.actions = 0
        commands = Commands(rig.store, configuration(rig.accounts))
        self.bot = TelegramBot(commands, OWNER, tmp_path / "shots", on_action=self._acted)
        self.replies = []
        self.update_id = 0

    def _acted(self):
        self.actions += 1

    def _update(self, chat, user, kind):
        self.update_id += 1
        return SimpleNamespace(
            update_id=self.update_id,
            effective_chat=SimpleNamespace(id=chat, type=kind),
            effective_user=SimpleNamespace(id=user),
            message=None,
            callback_query=None,
        )

    async def _reply(self, text):
        self.replies.append(text)

    def say(self, text, chat=OWNER, user=OWNER, kind="private", *, photo=(), context=None):
        update = self._update(chat, user, kind)
        update.message = SimpleNamespace(
            text=text,
            caption=text if photo else None,
            photo=photo,
            date=NOW,
            message_id=9,
            reply_text=self._reply,
        )
        asyncio.run(self.bot.on_message(update, context))
        return update

    def press(self, data, chat=OWNER, user=OWNER):
        update = self._update(chat, user, "private")
        update.callback_query = SimpleNamespace(data=data, answer=self._reply)
        asyncio.run(self.bot.on_callback(update, None))


@pytest.fixture
def incoming(rig, tmp_path):
    return Incoming(rig, tmp_path)


@pytest.mark.parametrize(
    "who",
    [
        {"chat": 1, "user": 1},
        {"chat": OWNER, "user": 1},
        {"chat": -100, "user": OWNER, "kind": "group"},
        {"kind": "group"},
    ],
)
def test_strangers_are_ignored_silently(rig, incoming, who):
    incoming.say("/kill", **who)
    assert incoming.replies == [] and incoming.actions == 0
    assert not incoming.bot._commands.controller.killed()
    assert "ignored" in rig.journal("chat")[-1].reason


def test_a_stranger_cannot_press_the_button(rig, incoming):
    [trade] = rig.read(lambda tx: tx.trades())
    incoming.press(f"skip:{trade.signal.id}", chat=1, user=1)
    assert rig.read(lambda tx: tx.trades())[0].status is TradeStatus.RESERVED


def test_owner_commands_and_skip_button(rig, incoming):
    incoming.say("/pause")
    assert "Paused" in incoming.replies[-1] and incoming.actions == 1
    [trade] = rig.read(lambda tx: tx.trades())
    incoming.press(f"skip:{trade.signal.id}")
    assert incoming.replies[-1] == "Skipped for: main"
    incoming.press(f"skip:{trade.signal.id}")
    assert incoming.replies[-1] == "Nothing left to skip."


def test_a_redelivered_update_does_nothing(rig, incoming):
    update = incoming.say("/pause")
    incoming.bot._commands.controller.resume(NOW)
    asyncio.run(incoming.bot.on_message(update, None))
    assert not incoming.bot._commands.controller.paused()


def test_a_photo_with_a_signal_id_is_stored_as_a_screenshot(rig, incoming):
    class File:
        async def download_to_drive(self, path):
            path.write_bytes(b"jpg")

    async def get_file(file_id):
        return File()

    [trade] = rig.read(lambda tx: tx.trades())
    photo = (SimpleNamespace(file_id="f", file_size=3),)
    context = SimpleNamespace(bot=SimpleNamespace(get_file=get_file))
    incoming.say(f"{trade.signal.id[:5]} entry chart", photo=photo, context=context)
    kinds = {a.kind: a.value for a in rig.read(lambda tx: tx.annotations())}
    assert kinds["note"] == "entry chart" and kinds["screenshot"].endswith("-9.jpg")
    incoming.say("../../etc", photo=photo, context=context)
    assert incoming.replies[-1].startswith("Not done")


# -- secrets -------------------------------------------------------------------------------


def test_secrets_come_from_the_env_file_and_are_never_shown(tmp_path):
    env = tmp_path / ".env"
    env.write_text(f"TELEGRAM_BOT_TOKEN={FAKE_TOKEN}\nTELEGRAM_CHAT_ID={OWNER}\n")
    secrets = telegram_secrets(env, {"UNRELATED": "1"})
    assert secrets.chat_id == OWNER and FAKE_TOKEN not in repr(secrets)


@pytest.mark.parametrize("content", ["", "TELEGRAM_BOT_TOKEN=a\n", "TELEGRAM_CHAT_ID=1\n"])
def test_missing_secrets_are_reported(tmp_path, content):
    env = tmp_path / ".env"
    env.write_text(content)
    with pytest.raises(MissingSecret):
        telegram_secrets(env, {"UNRELATED": "1"})


def test_tokens_are_removed_from_logs():
    try:
        raise ValueError(f"https://api.telegram.org/bot{FAKE_TOKEN}/getMe failed")
    except ValueError:
        record = logging.LogRecord("t", logging.ERROR, "f", 1, "boom %s", (FAKE_TOKEN,), True)
        import sys

        record.exc_info = sys.exc_info()
    text = RedactingFormatter(FORMAT).format(record)
    assert FAKE_TOKEN not in text and "<token>" in text
