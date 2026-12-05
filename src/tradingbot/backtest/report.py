"""Markdown report, summary CSV, trade CSV exports and equity charts.

Every run of the plan is reported, in plan order. Nothing is filtered or re-ranked.
"""

import csv
import subprocess
from collections.abc import Sequence
from dataclasses import asdict, fields
from datetime import timedelta
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from tradingbot.backtest.dataset import Dataset, slug
from tradingbot.backtest.experiment import RunResult
from tradingbot.backtest.metrics import Metrics
from tradingbot.backtest.plan import BacktestPlan, Criteria
from tradingbot.backtest.simulator import Trade
from tradingbot.domain.money import to_float

DISCLAIMER = (
    "This is a software engineering demonstration. It is **not financial advice** and makes "
    "**no promise of profit**. The strategies are educational examples. Past performance "
    "does not predict future results. Trading can lose money."
)

HEADERS = (
    "Strategy",
    "Symbol",
    "TF",
    "Trades",
    "Return %",
    "Max DD %",
    "Win %",
    "Profit factor",
    "Avg R",
    "Exposure %",
    "Sharpe-like",
)


def _number(value: float | None, digits: int = 2) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"


def _metric_cells(m: Metrics) -> list[str]:
    return [
        str(m.trades),
        _number(m.total_return_pct),
        _number(m.max_drawdown_pct),
        _number(m.win_rate_pct, 1),
        _number(m.profit_factor),
        _number(m.average_r, 3),
        _number(m.exposure_pct, 1),
        _number(m.sharpe),
    ]


def _table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(row) + " |" for row in rows]
    return "\n".join(lines)


def _identity(run: RunResult) -> list[str]:
    return [run.strategy, slug(run.series.symbol), run.series.timeframe.value]


def _name(run: RunResult) -> str:
    return f"{run.strategy}-{slug(run.series.symbol)}-{run.series.timeframe.value}"


def git_revision(root: Path) -> str:
    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=root, capture_output=True, text=True, check=True
        ).stdout.strip()

    try:
        commit = git("rev-parse", "--short", "HEAD")
        dirty = git("status", "--porcelain", "--", "src", "config", "pyproject.toml", "uv.lock")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return f"{commit} (with uncommitted code or config changes)" if dirty else commit


def write_chart(path: Path, run: RunResult, synthetic: bool) -> None:
    figure, axis = plt.subplots(figsize=(10, 4))
    for series, label in (
        (run.result.daily_equity, "default parameters, whole period"),
        (run.walk_forward.daily_equity, "walk-forward, out-of-sample only"),
    ):
        axis.plot([d for d, _ in series], [to_float(v) for _, v in series], label=label)
    axis.axhline(to_float(run.result.initial_balance), color="grey", linewidth=0.8)
    title = f"{run.strategy} {run.series}"
    axis.set_title(f"SYNTHETIC DATA - {title}" if synthetic else title)
    axis.set_ylabel("equity (USDT)")
    axis.legend()
    axis.grid(alpha=0.3)
    figure.autofmt_xdate()
    figure.tight_layout()
    figure.savefig(path, dpi=100)
    plt.close(figure)


def export_trades(path: Path, trades: Sequence[Trade]) -> None:
    names = [f.name for f in fields(Trade)]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=names, lineterminator="\n")
        writer.writeheader()
        for trade in trades:
            writer.writerow(asdict(trade))


def _assumptions(plan: BacktestPlan, data: Dataset) -> str:
    funding = ", ".join(f"{slug(s)}: {data.manifest['funding'][s]}" for s in plan.symbols)
    rows = [
        ["Account", f"{plan.initial_balance} USDT per run, runs are independent"],
        ["Sizing", f"{plan.risk_percent}% of equity at risk, notional <= {plan.max_leverage}x"],
        ["Taker fee", f"{plan.fee_rate * 100:f}% per side, entries, stops and targets"],
        ["Slippage", f"{plan.slippage * 100:f}% on market entries and stops"],
        ["Manual delay", f"{plan.latency_seconds} s after the signal candle closes"],
        ["Execution candles", plan.execution_timeframe.value],
        ["Funding", funding],
        ["Same candle", "stop before target; targets need one tick of trade-through"],
        ["Positions", "one per strategy and symbol; size split equally across targets"],
    ]
    return _table(("Assumption", "Value"), rows)


def failures(metrics: Metrics, criteria: Criteria) -> list[str]:
    """Why a run misses the criteria. An empty list means it passes."""
    found = []
    if metrics.net_pnl <= 0:
        found.append("net result not above zero")
    if metrics.max_drawdown_pct >= criteria.max_drawdown_pct:
        found.append(f"drawdown not below {criteria.max_drawdown_pct:g}%")
    if metrics.trades < criteria.min_trades:
        found.append(f"fewer than {criteria.min_trades} trades")
    return found


def _verdicts(results: Sequence[RunResult], criteria: Criteria) -> list[str]:
    rows, passed = [], {}
    for run in results:
        forward = criteria.sample == "walk-forward"
        metrics = run.walk_forward.out_of_sample if forward else run.metrics
        reasons = failures(metrics, criteria)
        passed[run.strategy] = passed.get(run.strategy, True) and not reasons
        rows.append([*_identity(run), "FAIL: " + "; ".join(reasons) if reasons else "pass"])
    return [
        "## Pre-registered pass criteria",
        "",
        f"Judged on the {criteria.sample} results. A strategy passes only if every symbol passes.",
        "",
        _table(("Strategy", "Symbol", "TF", "Result"), rows),
        "",
        *[f"- **{name}: {'PASSED' if ok else 'FAILED'}**" for name, ok in passed.items()],
        "",
    ]


def _run_section(run: RunResult, plan: BacktestPlan, synthetic: bool) -> list[str]:
    m, forward = run.metrics, run.walk_forward
    counts = lambda c: ", ".join(f"{k}: {v}" for k, v in sorted(c.items())) or "none"  # noqa: E731
    capped = sum(t.size_capped for t in run.result.trades)
    parts = [
        f"## {run.strategy} - {run.series}",
        "",
        f"Default parameters: `{run.params}`",
        "",
        f"![equity]({_name(run)}.png)",
        "",
        f"- Net result: {m.net_pnl:.2f} USDT after fees of {m.fees:.2f} and a net funding "
        f"cost of {m.funding:.2f} (negative means funding was received)",
        f"- Signals skipped by the simulator: {counts(run.skipped)}",
        f"- Ideas suppressed by the engine: {counts(run.suppressed)}",
        f"- Breaks in signal history (warm-up restarted): {run.history_breaks}",
        f"- Trades whose size was reduced by the leverage cap: {capped}",
        "",
        "### Manual execution delay",
        "",
        _table(
            ("Delay (s)", "Trades", "Return %", "Max DD %", "Avg R"),
            [
                [
                    str(seconds),
                    str(x.trades),
                    _number(x.total_return_pct),
                    _number(x.max_drawdown_pct),
                    _number(x.average_r, 3),
                ]
                for seconds, x in run.latency
            ],
        ),
        "",
        f"### Walk-forward ({plan.train_months} months selection, {plan.test_months} months "
        f"test, {forward.sets_tried} parameter sets)",
        "",
    ]
    parts += [f"> **{warning}**" + "\n>" for warning in forward.warnings]
    if forward.warnings:
        parts[-1] = parts[-1].removesuffix("\n>")
        parts.append("")
    out = forward.out_of_sample
    parts += [
        f"Average R in sample: {_number(forward.in_sample_average_r, 3)}. Out of sample: "
        f"{_number(out.average_r, 3)} over {out.trades} trades, return "
        f"{_number(out.total_return_pct)}%, max drawdown {_number(out.max_drawdown_pct)}%.",
        "",
        _table(
            ("Test period", "Chosen parameters", "Train avg R", "Test trades", "Test avg R"),
            [
                [
                    f"{f.fold.train_end:%Y-%m-%d} to "
                    f"{f.fold.test_end - timedelta(days=1):%Y-%m-%d}",
                    f"`{f.params}`" + ("" if f.selected else " (default)"),
                    _number(f.train.average_r, 3),
                    str(f.test.trades),
                    _number(f.test.average_r, 3),
                ]
                for f in forward.folds
            ],
        ),
        "",
    ]
    return parts


def write_report(
    directory: Path,
    plan: BacktestPlan,
    data: Dataset,
    results: Sequence[RunResult],
    *,
    trades_directory: Path,
    revision: str,
) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    trades_directory.mkdir(parents=True, exist_ok=True)
    synthetic = bool(data.manifest["synthetic"])
    for run in results:
        write_chart(directory / f"{_name(run)}.png", run, synthetic)
        export_trades(trades_directory / f"{_name(run)}.csv", run.result.trades)

    summary = [[*_identity(r), *_metric_cells(r.metrics)] for r in results]
    out_of_sample = [[*_identity(r), *_metric_cells(r.walk_forward.out_of_sample)] for r in results]
    with (directory / "summary.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["sample", *HEADERS])
        writer.writerows(["whole-period-default", *row] for row in summary)
        writer.writerows(["walk-forward-out-of-sample", *row] for row in out_of_sample)

    losing = sum(r.metrics.net_pnl < 0 for r in results)
    losing_forward = sum(r.walk_forward.out_of_sample.net_pnl < 0 for r in results)
    title = "# Backtest report" + (" - SYNTHETIC DATA, not market results" if synthetic else "")
    parts = [
        title,
        "",
        f"> {DISCLAIMER}",
        "",
        f"- Period: {plan.start} to {plan.end - timedelta(days=1)} (UTC)",
        f"- Data: {data.manifest['source']}; retrieved {data.manifest['created_at']}",
        f"- Code and settings revision: `{revision}`",
        f"- **{losing} of {len(results)} runs lose money with default parameters; "
        f"{losing_forward} of {len(results)} lose money out of sample.**",
        "",
        "## Default parameters, whole period",
        "",
        _table(HEADERS, summary),
        "",
        "## Walk-forward, out-of-sample periods only",
        "",
        _table(HEADERS, out_of_sample),
        "",
        *(_verdicts(results, plan.criteria) if plan.criteria else []),
        "## Assumptions",
        "",
        _assumptions(plan, data),
        "",
        "## Definitions",
        "",
        "- **Max DD**: largest fall from a running equity peak, marked to market at each "
        "execution candle close while a position is open.",
        "- **R**: net result of a trade divided by the risk planned from the reference entry "
        "to the stop.",
        "- **Sharpe-like**: mean over standard deviation of daily marked-to-market returns, "
        "annualised with 365 days, zero risk-free rate.",
        "- **Exposure**: share of execution candles with an open position.",
        "",
    ]
    for run in results:
        parts += _run_section(run, plan, synthetic)
    parts += [
        "## Limitations",
        "",
        "- Candle data cannot show the order of prices inside a candle, queue position or "
        "order book depth.",
        "- Fees and slippage are assumptions, not a measured account. Funding is valued at "
        "the candle open rather than the mark price.",
        "- A human trader may miss signals, hesitate or deviate from them.",
        "- Each run has its own account; combined portfolio risk is not modelled.",
        "- Two symbols over one period are a small sample. Results can differ elsewhere.",
        "",
        "## Data files",
        "",
        _table(
            ("File", "Rows", "SHA-256"),
            [
                [name, str(info["rows"]), f"`{info['sha256']}`"]
                for name, info in data.manifest["files"].items()
            ],
        ),
        "",
    ]
    path = directory / "README.md"
    path.write_text("\n".join(parts), encoding="utf-8", newline="\n")
    return path
