"""Delivery of queued messages, at most once.

A message is marked ``sending`` before it leaves. If the process dies, or the sender
cannot tell whether it arrived, it becomes ``uncertain``: it is never sent again and the
user is alerted instead.
"""

import asyncio
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Protocol


class MessageKind(StrEnum):
    SIGNAL = "signal"
    FOLLOW_UP = "follow-up"
    RISK = "risk"
    HEALTH = "health"
    CONTROL = "control"


class MessageStatus(StrEnum):
    PENDING = "pending"
    SENDING = "sending"
    SENT = "sent"
    UNCERTAIN = "uncertain"
    EXPIRED = "expired"  # too old to be useful before it could be delivered
    CANCELLED = "cancelled"
    FAILED = "failed"  # refused by the service: sending it again cannot work


DROPPED = (MessageStatus.EXPIRED, MessageStatus.CANCELLED, MessageStatus.FAILED)


@dataclass(frozen=True)
class Message:
    key: str
    kind: MessageKind
    text: str
    status: MessageStatus
    created_at: datetime
    expires_at: datetime | None = None
    signal_id: str | None = None
    attempts: int = 0


class NotDelivered(Exception):
    """The sender is certain the message did not arrive, so it is safe to try again."""


class Rejected(Exception):
    """The service refused this message. Nothing arrived and a retry would not help."""


class Sender(Protocol):
    async def send(self, message: Message) -> None:
        """Raise ``NotDelivered`` or ``Rejected`` only if nothing was delivered."""
        ...


class ConsoleSender:
    def __init__(self, write: Callable[[str], None] = print) -> None:
        self._write = write

    async def send(self, message: Message) -> None:
        self._write(message.text + "\n")


class OutboxStore(Protocol):
    def transaction(self) -> AbstractContextManager[Any]: ...


def signal_key(signal_id: str) -> str:
    return f"signal:{signal_id}"


class Dispatcher:
    def __init__(self, store: OutboxStore, sender: Sender) -> None:
        self._store = store
        self._sender = sender
        self._lock = asyncio.Lock()  # one flush at a time keeps the order

    def recover(self, now: datetime) -> int:
        """Call once at start-up: deliveries cut off by a crash are of unknown outcome."""
        with self._store.transaction() as tx:
            interrupted = tx.messages(MessageStatus.SENDING)
            for message in interrupted:
                self._mark_uncertain(tx, message, now)
        return len(interrupted)

    async def flush(self, now: datetime) -> int:
        """Deliver pending messages in order. Returns how many were sent."""
        async with self._lock:
            return await self._flush(now)

    async def _flush(self, now: datetime) -> int:
        sent = 0
        done: set[str] = set()
        while True:
            message = self._claim(now, done)
            if message is None:
                return sent
            done.add(message.key)
            try:
                await self._sender.send(message)
            except NotDelivered:
                with self._store.transaction() as tx:
                    tx.set_message_status(message.key, MessageStatus.PENDING, now)
                return sent  # keep the order: try again on the next flush
            except Rejected as error:
                with self._store.transaction() as tx:
                    self._fail(tx, message, str(error), now)
                continue
            except Exception:
                with self._store.transaction() as tx:
                    self._mark_uncertain(tx, message, now)
                continue
            with self._store.transaction() as tx:
                tx.set_message_status(message.key, MessageStatus.SENT, now)
            sent += 1

    def _claim(self, now: datetime, done: set[str]) -> Message | None:
        """Mark the next deliverable message as being sent, in its own transaction."""
        with self._store.transaction() as tx:
            while True:
                waiting = [m for m in tx.messages(MessageStatus.PENDING) if m.key not in done]
                if not waiting:
                    return None
                message = waiting[0]
                if message.expires_at is not None and now >= message.expires_at:
                    self._expire(tx, message, now)  # may queue a notice: look again
                    continue
                if message.kind is MessageKind.FOLLOW_UP and message.signal_id:
                    parent = tx.message(signal_key(message.signal_id))
                    if parent is not None and parent.status in DROPPED:
                        tx.set_message_status(message.key, MessageStatus.CANCELLED, now)
                        continue
                tx.set_message_status(message.key, MessageStatus.SENDING, now, attempted=True)
                return message

    @staticmethod
    def _fail(tx: Any, message: Message, reason: str, now: datetime) -> None:
        tx.set_message_status(message.key, MessageStatus.FAILED, now)
        if message.kind is MessageKind.SIGNAL and message.signal_id:
            tx.release_reservations(message.signal_id)
        if not message.key.startswith(("uncertain:", "failed:")):
            tx.enqueue(
                f"failed:{message.key}",
                MessageKind.HEALTH,
                f"A {message.kind.value} message was refused and will not be sent: {reason}",
                now,
            )

    @staticmethod
    def _expire(tx: Any, message: Message, now: datetime) -> None:
        tx.set_message_status(message.key, MessageStatus.EXPIRED, now)
        if message.kind is MessageKind.SIGNAL and message.signal_id:
            tx.release_reservations(message.signal_id)
            tx.enqueue(
                f"expired-unsent:{message.signal_id}",
                MessageKind.HEALTH,
                f"Signal {message.signal_id} could not be delivered before it expired. "
                "It was not sent.",
                now,
            )

    @staticmethod
    def _mark_uncertain(tx: Any, message: Message, now: datetime) -> None:
        tx.set_message_status(message.key, MessageStatus.UNCERTAIN, now)
        if message.key.startswith("uncertain:"):
            return  # no alerts about alerts
        tx.enqueue(
            f"uncertain:{message.key}",
            MessageKind.HEALTH,
            f"Delivery of a {message.kind.value} message is uncertain, so it will not be "
            f"sent again. Please check that you received it:\n{message.text}",
            now,
        )
