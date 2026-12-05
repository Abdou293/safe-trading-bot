"""Telegram: delivering messages and receiving commands from one private chat."""

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest, Forbidden, InvalidToken, NetworkError, RetryAfter
from telegram.ext import Application, CallbackQueryHandler, MessageHandler, filters

from tradingbot.app.control import ReportError
from tradingbot.notify.commands import Commands
from tradingbot.signals.outbox import Message, MessageKind, NotDelivered, Rejected

LIMIT = 4096
MAX_SCREENSHOT_BYTES = 10 * 1024 * 1024
# The request never left this machine, so sending again cannot duplicate it.
NEVER_LEFT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)

log = logging.getLogger(__name__)


def clip(text: str) -> str:
    return text if len(text) <= LIMIT else text[: LIMIT - 4] + "\n..."


class TelegramSender:
    def __init__(self, bot: Any, chat_id: int, ready: Callable[[], bool] = lambda: True) -> None:
        self._bot = bot
        self._chat_id = chat_id
        self._ready = ready

    async def send(self, message: Message) -> None:
        if not self._ready():
            raise NotDelivered("Telegram is not connected yet")
        markup = None
        if message.kind is MessageKind.SIGNAL and message.signal_id:
            button = InlineKeyboardButton("Skip", callback_data=f"skip:{message.signal_id}")
            markup = InlineKeyboardMarkup([[button]])
        try:
            await self._bot.send_message(self._chat_id, clip(message.text), reply_markup=markup)
        except BadRequest as error:  # a subclass of NetworkError: keep it first
            raise Rejected(str(error)) from error
        except (RetryAfter, Forbidden, InvalidToken) as error:
            # Refused as a whole (rate limit, blocked bot, wrong token): keep it queued.
            log.error("Telegram refused to deliver: %s", error)
            raise NotDelivered(str(error)) from error
        except NetworkError as error:
            if isinstance(error.__cause__, NEVER_LEFT):
                raise NotDelivered(str(error)) from error
            raise  # it may have arrived: the outbox marks it uncertain


class TelegramBot:
    """Handles updates. Anything not from the owner's private chat is ignored."""

    def __init__(
        self,
        commands: Commands,
        chat_id: int,
        screenshots: Path,
        *,
        on_action: Callable[[], None] = lambda: None,
    ) -> None:
        self._commands = commands
        self._chat_id = chat_id
        self._screenshots = screenshots
        self._on_action = on_action

    def register(self, application: Application) -> None:
        application.add_handler(MessageHandler(filters.ALL, self.on_message))
        application.add_handler(CallbackQueryHandler(self.on_callback))

    def _authorized(self, update: Any, at: datetime) -> bool:
        chat, user = update.effective_chat, update.effective_user
        owner = (
            chat is not None
            and user is not None
            and chat.id == self._chat_id
            and user.id == self._chat_id
            and chat.type == "private"
        )
        if not owner:
            self._commands.note_stranger(chat.id if chat else 0, at)
        return owner

    async def on_message(self, update: Update, context: Any) -> None:
        message = update.message
        if message is None:  # edits and channel posts are not commands
            return
        at = message.date
        if not self._authorized(update, at) or not self._commands.first_time(update.update_id, at):
            return
        if message.photo:
            reply = await self._screenshot(message, context)
        else:
            reply = self._commands.run(message.text or "", at)
        self._on_action()
        await message.reply_text(clip(reply))

    async def on_callback(self, update: Update, context: Any) -> None:
        query = update.callback_query
        # A button press has no date of its own.
        at = datetime.now(UTC)
        if query is None or not self._authorized(update, at):
            return
        action, _, signal_id = (query.data or "").partition(":")
        if action != "skip" or not self._commands.first_time(update.update_id, at):
            await query.answer()
            return
        try:
            skipped = self._commands.controller.skip_all(signal_id, at)
        except ReportError as error:
            await query.answer(f"Not done: {error}")
            return
        self._on_action()
        await query.answer(
            f"Skipped for: {', '.join(skipped)}" if skipped else "Nothing left to skip."
        )

    async def _screenshot(self, message: Any, context: Any) -> str:
        words = (message.caption or "").split(maxsplit=1)
        if not words:
            return "Send the photo with the signal ID as its caption."
        try:
            signal_id = self._commands.controller.find_signal(words[0].removeprefix("/note"))
        except ReportError as error:
            return f"Not done: {error}"
        photo = message.photo[-1]  # the largest size
        if (photo.file_size or 0) > MAX_SCREENSHOT_BYTES:
            return "Not done: the photo is too large."
        self._screenshots.mkdir(parents=True, exist_ok=True)
        path = self._screenshots / f"{signal_id}-{message.message_id}.jpg"
        file = await context.bot.get_file(photo.file_id)
        await file.download_to_drive(path)
        self._commands.controller.add_screenshot(signal_id, path.as_posix(), message.date)
        if len(words) > 1:
            self._commands.controller.add_note(signal_id, words[1], message.date)
        return f"Screenshot stored for {signal_id[:8]}."
