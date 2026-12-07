"""Entry point for hosting the PUBLIC demo: synthetic data only, read-only.

It never opens a real database, whatever its environment contains.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from tradingbot.dashboard.app import Settings, render  # noqa: E402

render(Settings(ROOT / "config" / "demo.yaml", ROOT / "data" / "demo" / "demo.db", demo=True))
