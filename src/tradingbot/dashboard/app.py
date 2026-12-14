"""The Streamlit interface. All numbers come from ``views``; all changes go to ``actions``.

Start it with ``python -m tradingbot.app.cli dashboard``, which binds it to this computer.
"""

import argparse
import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from tradingbot.app.config import AppConfig, load_config, with_overrides
from tradingbot.app.control import ReportError
from tradingbot.app.demo_data import build
from tradingbot.app.health import check
from tradingbot.dashboard import views
from tradingbot.dashboard.actions import Actions
from tradingbot.data.polling import utc_now
from tradingbot.journal.records import Record, to_csv
from tradingbot.persistence.store import Store

ROOT = Path(__file__).resolve().parents[3]
BADGE = {"ok": "✅ ok", "warning": "⚠️ warning", "blocked": "⛔ blocked", "info": "· info"}
BLUE, ORANGE = "#257de0", "#f47230"
DISCLAIMER = (
    "Not financial advice. Past performance does not predict future results. Trading can "
    "lose money. The strategies are educational examples."
)


@dataclass(frozen=True)
class Settings:
    config: Path
    database: Path
    demo: bool = False  # synthetic data, always read-only
    reports: Path = ROOT / "docs" / "backtest-report"


@st.cache_resource(show_spinner="Building the synthetic demo data (a few minutes, once)...")
def _demo_database(config: str, database: str) -> str:
    if not Path(database).exists():
        build(Path(database), load_config(Path(config)))
    return database


@st.cache_resource
def _store(database: str) -> Store:
    return Store.sqlite(Path(database))


def render(settings: Settings) -> None:
    st.set_page_config(page_title="Safe Trading Bot", layout="wide")
    st.title("Safe Trading Bot")
    st.caption(DISCLAIMER)

    if settings.demo:
        _demo_database(str(settings.config), str(settings.database))
        st.warning(
            "**DEMO - SYNTHETIC DATA.** Prices are a random walk and the trade reports are "
            "simulated. Nothing here is a market result. This view is read-only."
        )
    elif not settings.database.exists():
        st.info("No database yet. Start the signal process first, or run the demo (`--demo`).")
        return

    config = load_config(settings.config)
    store = _store(str(settings.database))
    with store.transaction() as tx:
        config, _ = with_overrides(config, tx.overrides())
        marks_time = max(tx.cursors().values(), default=None)
        signals = tx.signals()
        health_log = tx.journal("health")
    # The demo has no present: it is shown as of its last price.
    now = marks_time if settings.demo and marks_time else utc_now()
    rows = views.journal_rows(store, config)
    health = check(store, config, now)

    if health.killed:
        st.error("KILL SWITCH ON. It can only be lifted from the command line on the host.")
    elif health.paused:
        st.warning("Paused: no new signals.")
    if not settings.demo and health.status != "ok":
        st.error(f"Market data is {health.status}. Is the signal process running?")
    st.caption(f"As of {now:%Y-%m-%d %H:%M} UTC. Press R to refresh.")

    actions = Actions(
        store,
        config.accounts,
        settings.database.parent / "screenshots",
        read_only=settings.demo,
    )
    names = ["Today", "Journal", "Performance", "Risk rules", "Backtests", "Health"]
    if not settings.demo:
        names.append("Record a trade")
    tabs = st.tabs(names)
    with tabs[0]:
        _today(rows, now)
    with tabs[1]:
        _journal(rows)
    with tabs[2]:
        _performance(store, config, rows, signals)
    with tabs[3]:
        _risk(store, config, now)
    with tabs[4]:
        _backtests(settings.reports)
    with tabs[5]:
        _health(health, health_log, None if settings.demo else actions)
    if not settings.demo:
        with tabs[6]:
            _record(rows, actions)


MONEY = ("pnl", "assumed_pnl", "execution_pnl")


def _text(value: object, name: str = "") -> object:
    if value is None:
        return ""
    if isinstance(value, Decimal) and name in MONEY:
        return f"{value:,.2f}"
    if isinstance(value, Decimal):
        return f"{value:,.8f}".rstrip("0").rstrip(".")
    if isinstance(value, datetime):
        return f"{value:%m-%d %H:%M}"
    return value


def _table(items: Sequence[object], columns: Sequence[str], empty: str) -> None:
    if not items:
        st.info(empty)
        return
    data = [{name: _text(asdict(item)[name], name) for name in columns} for item in items]
    st.dataframe(pd.DataFrame(data).astype(str), hide_index=True, width="stretch")


TODAY = (
    "time", "signal_id", "account", "strategy", "symbol", "timeframe", "direction", "status",
    "reason", "reference_entry", "stop", "targets", "planned_qty", "market_outcome",
)  # fmt: skip
TRADES = (
    "time", "signal_id", "account", "strategy", "symbol", "direction", "status", "fill_qty",
    "fill_price", "exit_price", "pnl", "r_multiple", "assumed_pnl", "market_outcome", "notes",
)  # fmt: skip


AUTOMATIC = (
    "time", "signal_id", "account", "strategy", "symbol", "direction", "execution_source",
    "execution_state", "execution_pnl",
)  # fmt: skip


def _today(rows: Sequence[Record], now: datetime) -> None:
    st.subheader("Signals today (UTC)")
    st.caption("Includes ideas that were blocked or suppressed, with the reason.")
    _table(views.todays(rows, now), TODAY, "Nothing today.")


def _journal(rows: Sequence[Record]) -> None:
    newest = sorted(rows, key=lambda r: r.time, reverse=True)
    st.subheader("Open or not yet reported")
    st.caption("`assumed_pnl`: the price reached the stop and no exit was reported.")
    _table([r for r in newest if r.status in views.OPEN_STATUSES], TRADES, "No open trades.")
    st.subheader("Closed, skipped or not taken")
    _table([r for r in newest if r.status in views.CLOSED_STATUSES], TRADES, "None yet.")
    automatic = [r for r in newest if r.execution_source]
    if automatic:
        st.subheader("Automatic paper or testnet orders")
        st.caption("Simulated or fake money. Kept apart from your own reported results.")
        _table(automatic, AUTOMATIC, "None.")
    st.download_button("Download the whole journal (CSV)", to_csv(rows), "journal.csv", "text/csv")


def _performance(store, config: AppConfig, rows: Sequence[Record], signals) -> None:
    st.subheader("Realised balance")
    for account in config.accounts:
        points = views.equity_curve(store, account)
        st.markdown(f"**{account.name}** (initial balance {account.initial_balance:,.0f})")
        if not points:
            st.info("No results yet.")
            continue
        labels = {"reported": "Reported results", "with_assumed": "Including assumed losses"}
        data = pd.DataFrame(
            {"time": p.at, "line": label, "balance": float(getattr(p, name))}
            for p in points
            for name, label in labels.items()
        )
        chart = (
            alt.Chart(data)
            .mark_line(strokeWidth=2, interpolate="step-after")
            .encode(
                x=alt.X("time:T", title=None),
                y=alt.Y("balance:Q", title="Balance", scale=alt.Scale(zero=False)),
                color=alt.Color(
                    "line:N",
                    title=None,
                    scale=alt.Scale(domain=list(labels.values()), range=[BLUE, ORANGE]),
                    legend=alt.Legend(orient="top"),
                ),
                strokeDash=alt.StrokeDash(  # both stay visible where they overlap
                    "line:N",
                    legend=None,
                    scale=alt.Scale(domain=list(labels.values()), range=[[1, 0], [6, 4]]),
                ),
                tooltip=["time:T", "line:N", alt.Tooltip("balance:Q", format=",.2f")],
            )
            .properties(height=260)
        )
        st.altair_chart(chart, width="stretch")

    st.subheader("Your reported results")
    st.caption("From reported exits, after fees. Losses assumed for unreported stops are apart.")
    _table(
        views.reported_performance(rows),
        ("strategy", "symbol", "timeframe", "closed", "wins", "losses", "pnl", "average_r",
         "assumed_pnl"),
        "No results yet.",
    )  # fmt: skip
    st.subheader("What the market did after signals")
    st.caption("Counts per signal, whether or not anyone traded it. Not a profit figure.")
    _table(
        views.market_outcomes(signals),
        ("strategy", "symbol", "timeframe", "signals", "targets", "stops", "expired", "active"),
        "No signals yet.",
    )


def _risk(store, config: AppConfig, now: datetime) -> None:
    for account in config.accounts:
        view = views.account_view(store, account, now)
        st.subheader(view.name)
        columns = st.columns(4)
        columns[0].metric("Equity", f"{view.equity:,.2f}")
        columns[1].metric("Today", f"{view.day_pnl:+,.2f}")
        columns[2].metric("Open risk", f"{view.open_risk:,.2f}")
        columns[3].metric("Blocked by", ", ".join(view.locks) or "nothing")
        data = [{**asdict(rule), "state": BADGE[rule.state]} for rule in view.rules]
        st.dataframe(pd.DataFrame(data), hide_index=True, width="stretch")
    st.caption(
        "Marks are candle closes and unreported trades are judged pessimistically, so a "
        "firm's own numbers can differ."
    )


def _backtests(reports: Path) -> None:
    summary = reports / "summary.csv"
    if not summary.exists():
        st.info("No backtest report found.")
        return
    st.markdown(
        "Backtest on public historical data with fees, slippage and a manual-entry delay. "
        "Losing results are shown as they are."
    )
    data = pd.read_csv(summary, dtype=str)
    for sample, group in data.groupby("sample", sort=False):
        st.subheader(str(sample).replace("-", " "))
        st.dataframe(group.drop(columns="sample"), hide_index=True, width="stretch")
    for image in sorted(reports.glob("*.png")):
        st.image(str(image), caption=image.stem)


def _health(health, log, actions: Actions | None) -> None:
    columns = st.columns(4)
    columns[0].metric("Data", health.status)
    columns[1].metric("Messages waiting", health.pending)
    columns[2].metric("Delivery uncertain", health.uncertain)
    columns[3].metric("Delivery refused", health.failed)
    _table(health.series, ("symbol", "timeframe", "last_close", "stale"), "No series.")
    st.subheader("Data problems, newest first")
    _table(list(reversed(log))[:50], ("at", "symbol", "timeframe", "reason"), "None recorded.")
    if actions:
        st.subheader("Pause")
        left, right = st.columns(2)
        if left.button("Pause new signals"):
            _run(actions.pause)
        if right.button("Resume"):
            _run(actions.resume)


def _record(rows: Sequence[Record], actions: Actions) -> None:
    open_rows = [r for r in rows if r.status in views.OPEN_STATUSES]
    if open_rows:
        labels = {
            f"{r.signal_id[:8]} | {r.account} | {r.symbol} {r.direction} | {r.status}": r
            for r in reversed(open_rows)
        }
        row = labels[st.selectbox("Trade", list(labels))]
        st.caption(
            f"Entry {_text(row.reference_entry)}, stop {_text(row.stop)}, targets {row.targets}, "
            f"suggested size {_text(row.planned_qty)}."
        )
        with st.form("fill", clear_on_submit=True):
            st.markdown("**I entered**")
            qty = st.text_input("Quantity")
            price = st.text_input("Price")
            if st.form_submit_button("Record fill"):
                _run(lambda: actions.fill(row.account, row.signal_id, qty, price))
        with st.form("exit", clear_on_submit=True):
            st.markdown("**I exited**")
            price = st.text_input("Exit price")
            qty = st.text_input("Quantity (empty = all)")
            fee = st.text_input("Fees of both sides (empty = estimate)")
            if st.form_submit_button("Record exit"):
                _run(lambda: actions.exit(row.account, row.signal_id, price, qty, fee))
        if st.button("I did not take it"):
            _run(lambda: actions.skip(row.account, row.signal_id))
    else:
        st.info("No open or unreported trade.")

    with st.form("note", clear_on_submit=True):
        st.markdown("**Note or screenshot** (any signal)")
        signal_id = st.text_input("Signal ID (at least 4 characters)")
        text = st.text_area("Note")
        image = st.file_uploader("Screenshot (PNG or JPEG)", type=["png", "jpg", "jpeg"])
        if st.form_submit_button("Save"):
            if text.strip():
                _run(lambda: actions.note(_full(rows, signal_id), text))
            if image is not None:
                _run(lambda: actions.screenshot(signal_id, image.getvalue()))


def _full(rows: Sequence[Record], prefix: str) -> str:
    prefix = prefix.strip().lower()
    found = {r.signal_id for r in rows if len(prefix) >= 4 and r.signal_id.startswith(prefix)}
    if len(found) != 1:
        raise ReportError("give a signal ID, at least 4 characters, that matches one signal")
    return found.pop()


def _run(action: Callable[[], str]) -> None:
    try:
        st.success(action() + " Press R to refresh.")
    except ReportError as error:
        st.error(f"Not done: {error}")


def main(argv: Sequence[str]) -> None:
    parser = argparse.ArgumentParser(prog="dashboard")
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--demo", action="store_true")
    args = parser.parse_args(argv)
    render(Settings(args.config, args.database, demo=args.demo))


if __name__ == "__main__":
    main(sys.argv[1:])
