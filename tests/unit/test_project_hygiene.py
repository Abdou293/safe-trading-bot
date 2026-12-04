"""Repository safety checks."""

import subprocess
from pathlib import Path

import pytest

import tradingbot

ROOT = Path(__file__).resolve().parents[2]
SECRET_MARKERS = ("TOKEN", "KEY", "SECRET", "PASSWORD", "CHAT_ID")


def _is_ignored(path: str) -> bool:
    result = subprocess.run(["git", "check-ignore", "-q", "--no-index", path], cwd=ROOT)
    assert result.returncode in (0, 1), "git check-ignore failed"
    return result.returncode == 0


def test_package_exposes_version() -> None:
    assert tradingbot.__version__


@pytest.mark.parametrize("path", [".env", ".env.local", "private/notes.md", "bot.db"])
def test_sensitive_files_are_ignored(path: str) -> None:
    assert _is_ignored(path)


def test_env_example_is_tracked() -> None:
    assert not _is_ignored(".env.example")


def test_env_example_contains_no_secret_values() -> None:
    lines = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    entries = [line.split("=", 1) for line in lines if "=" in line and not line.startswith("#")]
    secrets = {key: value for key, value in entries if any(m in key for m in SECRET_MARKERS)}
    assert secrets, "expected secret placeholders in .env.example"
    assert all(value.strip() == "" for value in secrets.values())
