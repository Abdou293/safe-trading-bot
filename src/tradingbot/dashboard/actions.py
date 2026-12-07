"""What the dashboard may change: trade reports, notes, screenshots, pause and resume.

It deliberately offers no kill switch, account reset or strategy setting. In read-only mode
every action is refused here, not only hidden in the interface.
"""

from collections.abc import Callable
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from tradingbot.app.control import Controller, ReportError
from tradingbot.data.polling import utc_now
from tradingbot.persistence.store import Store
from tradingbot.risk.config import AccountConfig

MAX_SCREENSHOT_BYTES = 10 * 1024 * 1024
# The file type is taken from the content, never from the uploaded name.
IMAGE_TYPES = {b"\x89PNG\r\n\x1a\n": ".png", b"\xff\xd8\xff": ".jpg"}


class Actions:
    def __init__(
        self,
        store: Store,
        accounts: list[AccountConfig],
        screenshots: Path,
        *,
        read_only: bool,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._controller = Controller(store, accounts)
        self._screenshots = screenshots
        self._read_only = read_only
        self._clock = clock

    def fill(self, account: str, signal_id: str, qty: str, price: str) -> str:
        self._allowed()
        self._controller.report_fill(
            account, signal_id, _number(qty), _number(price), self._clock()
        )
        return "Fill recorded."

    def exit(self, account: str, signal_id: str, price: str, qty: str = "", fee: str = "") -> str:
        self._allowed()
        self._controller.report_exit(
            account,
            signal_id,
            _number(price),
            self._clock(),
            qty=_number(qty) if qty.strip() else None,
            fee=_number(fee) if fee.strip() else None,
        )
        return "Exit recorded."

    def skip(self, account: str, signal_id: str) -> str:
        self._allowed()
        self._controller.report_skip(account, signal_id, self._clock())
        return "Recorded as skipped."

    def note(self, signal_id: str, text: str) -> str:
        self._allowed()
        self._controller.add_note(signal_id, text, self._clock())
        return "Note saved."

    def screenshot(self, signal_id: str, content: bytes) -> str:
        self._allowed()
        if len(content) > MAX_SCREENSHOT_BYTES:
            raise ReportError("the image is too large")
        suffix = next((s for head, s in IMAGE_TYPES.items() if content.startswith(head)), None)
        if suffix is None:
            raise ReportError("only PNG and JPEG images are accepted")
        signal_id = self._controller.find_signal(signal_id)  # also keeps the file name safe
        at = self._clock()
        self._screenshots.mkdir(parents=True, exist_ok=True)
        path = self._screenshots / f"{signal_id}-{at:%Y%m%dT%H%M%S%f}{suffix}"
        path.write_bytes(content)
        self._controller.add_screenshot(signal_id, path.as_posix(), at)
        return "Screenshot saved."

    def pause(self) -> str:
        self._allowed()
        self._controller.pause(self._clock())
        return "Paused: no new signals. Follow-ups continue."

    def resume(self) -> str:
        self._allowed()
        if self._controller.resume(self._clock()):
            return "Resumed."
        return "Pause lifted, but the kill switch is still on."

    def _allowed(self) -> None:
        if self._read_only:
            raise ReportError("this dashboard is read-only")


def _number(text: str) -> Decimal:
    try:
        value = Decimal(text.strip())
    except InvalidOperation:
        raise ReportError(f"not a number: {text!r}") from None
    if not value.is_finite():
        raise ReportError(f"not a number: {text!r}")
    return value
