"""Live signals with Telegram delivery and control, in one process."""

import asyncio
import contextlib
import logging
from pathlib import Path

from telegram.error import InvalidToken, TelegramError
from telegram.ext import Application

from tradingbot.app.config import AppConfig
from tradingbot.app.live import run_live
from tradingbot.app.secrets import TelegramSecrets
from tradingbot.data.base import CandleFetcher
from tradingbot.data.polling import utc_now
from tradingbot.execution.executor import Executor
from tradingbot.notify.commands import Commands
from tradingbot.notify.telegram import TelegramBot, TelegramSender
from tradingbot.persistence.store import Store
from tradingbot.signals.outbox import Dispatcher

RETRY_SECONDS = 5

log = logging.getLogger(__name__)


async def run_with_telegram(
    config: AppConfig,
    store: Store,
    fetcher: CandleFetcher,
    secrets: TelegramSecrets,
    screenshots: Path,
    executor: Executor | None = None,
) -> None:
    """Signals keep being produced and queued while Telegram is unreachable."""
    assert secrets.chat_id is not None
    application = Application.builder().token(secrets.token).build()
    connected = asyncio.Event()
    wake = asyncio.Event()
    reload = asyncio.Event()
    dispatcher = Dispatcher(
        store, TelegramSender(application.bot, secrets.chat_id, connected.is_set)
    )
    commands = Commands(store, config, on_settings_changed=reload.set)
    TelegramBot(commands, secrets.chat_id, screenshots, on_action=wake.set).register(application)
    application.add_error_handler(_log_error)

    async def deliver() -> None:
        """Replies queued by commands, and retries, without waiting for market data."""
        while True:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(wake.wait(), RETRY_SECONDS)
            wake.clear()
            if executor:  # a command such as /kill takes effect immediately
                await executor.sync(utc_now())
            await dispatcher.flush(utc_now())

    async def connect() -> None:
        while True:
            try:
                await application.initialize()
                await application.start()
                assert application.updater is not None
                await application.updater.start_polling()
                break
            except InvalidToken:
                raise
            except TelegramError as error:
                log.error("cannot reach Telegram, retrying: %s", error)
                await asyncio.sleep(RETRY_SECONDS)
        log.info("Telegram connected")
        connected.set()
        wake.set()

    signals = asyncio.create_task(
        run_live(config, store, fetcher, dispatcher, reload=reload, executor=executor)
    )
    tasks = [signals, asyncio.create_task(connect()), asyncio.create_task(deliver())]
    try:
        pending = set(tasks)
        while not signals.done():
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()  # a failure in any part stops the process
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await _disconnect(application)


async def _disconnect(application: Application) -> None:
    with contextlib.suppress(RuntimeError, TelegramError):
        if application.updater and application.updater.running:
            await application.updater.stop()
        if application.running:
            await application.stop()
        await application.shutdown()


async def _log_error(update: object, context) -> None:
    log.error("Telegram handler failed", exc_info=context.error)
