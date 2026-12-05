"""Secrets come from the environment or the git-ignored ``.env`` file, never from code."""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values


class MissingSecret(ValueError):
    pass


@dataclass(frozen=True)
class TelegramSecrets:
    token: str = field(repr=False)  # never printed
    chat_id: int | None


def telegram_secrets(
    env_file: Path = Path(".env"),
    environment: Mapping[str, str] | None = None,
    *,
    need_chat: bool = True,
) -> TelegramSecrets:
    values = {k: v for k, v in dotenv_values(env_file).items() if v}
    values.update({k: v for k, v in (environment or os.environ).items() if v})
    token = values.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = values.get("TELEGRAM_CHAT_ID", "").strip()
    if not token:
        raise MissingSecret(f"set TELEGRAM_BOT_TOKEN in {env_file}")
    if not chat:
        if need_chat:
            raise MissingSecret(f"set TELEGRAM_CHAT_ID in {env_file}")
        return TelegramSecrets(token, None)
    if not chat.isdigit():
        raise MissingSecret("TELEGRAM_CHAT_ID must be the numeric ID of your private chat")
    return TelegramSecrets(token, int(chat))
