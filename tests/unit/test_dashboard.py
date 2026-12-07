"""Dashboard data, allowed actions, health check and demo data."""

from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from conftest import SYMBOL
from helpers import SIGNAL_TIME, Rig, account, d, minute
from tradingbot.api.health import create_app
from tradingbot.app.config import AppConfig, load_config
from tradingbot.app.control import ReportError
from tradingbot.app.demo_data import build
from tradingbot.app.health import check
from tradingbot.dashboard import views
from tradingbot.dashboard.actions import Actions
from tradingbot.persistence.store import Store

ROOT = Path(__file__).resolve().parents[2]
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 16
NOW = SIGNAL_TIME + timedelta(minutes=5)


def config(*accounts) -> AppConfig:
    return AppConfig.model_validate(
        {
            "accounts": [a.model_dump() for a in accounts] or [account().model_dump()],
            "strategies": [{"name": "sma_crossover", "symbol": SYMBOL, "timeframe": "5m"}],
        }
    )


@pytest.fixture
def rig(tmp_path):
    rig = Rig(tmp_path / "bot.db", [account(daily_loss_limit_percent=5, max_trades_per_day=1)])
    rig.first_signal()
    yield rig
    rig.store.close()


def actions(rig, tmp_path, read_only=False):
    return Actions(
        rig.store, rig.accounts, tmp_path / "shots", read_only=read_only, clock=lambda: NOW
    )


def signal_id(rig):
    return rig.read(lambda tx: tx.signals())[0].id


def test_reported_results_and_assumed_losses_stay_apart(rig, tmp_path):
    rig.feed(minute(1, 100), minute(2, 98))  # the market reaches the stop, no report
    rows = views.journal_rows(rig.store, config())
    performance = views.reported_performance(rows)[0]
    assert performance.closed == 0 and performance.pnl == 0
    assert performance.assumed_pnl < 0
    point = views.equity_curve(rig.store, rig.accounts[0])[-1]
    assert point.reported == d(10000)
    assert point.with_assumed < d(10000)
    market = views.market_outcomes(rig.read(lambda tx: tx.signals()))[0]
    assert (market.signals, market.stops, market.targets) == (1, 1, 0)


def test_a_report_made_here_appears_in_the_results(rig, tmp_path):
    act = actions(rig, tmp_path)
    act.fill("main", signal_id(rig), "1", "100")
    act.exit("main", signal_id(rig), "102", fee="0")
    rows = views.journal_rows(rig.store, config())
    assert views.reported_performance(rows)[0].pnl == d(2)
    assert views.equity_curve(rig.store, rig.accounts[0])[-1].reported == d(10002)


def test_rule_states_show_ok_and_blocked(rig):
    rules = {r.name: r for r in views.account_view(rig.store, rig.accounts[0], NOW).rules}
    assert rules["Daily loss"].state == "ok"
    assert rules["Trades today"].state == "blocked"  # one of one used


def test_todays_list_includes_what_was_blocked(tmp_path):
    paused = Rig(tmp_path / "paused.db")
    paused.control.pause(NOW - timedelta(hours=1))
    paused.first_signal()
    rows = views.journal_rows(paused.store, config())
    shown = {(r.status, r.reason) for r in views.todays(rows, NOW)}
    assert ("blocked", "paused") in shown
    assert views.todays(rows, NOW + timedelta(days=1)) == []
    paused.store.close()


@pytest.mark.parametrize(
    "call",
    [
        lambda a, i: a.fill("main", i, "1", "100"),
        lambda a, i: a.exit("main", i, "101"),
        lambda a, i: a.skip("main", i),
        lambda a, i: a.note(i, "x"),
        lambda a, i: a.screenshot(i, PNG),
        lambda a, i: a.pause(),
        lambda a, i: a.resume(),
    ],
)
def test_read_only_refuses_every_action(rig, tmp_path, call):
    before = views.journal_rows(rig.store, config())
    with pytest.raises(ReportError, match="read-only"):
        call(actions(rig, tmp_path, read_only=True), signal_id(rig))
    assert views.journal_rows(rig.store, config()) == before
    assert not (tmp_path / "shots").exists()
    assert not rig.control.paused()


def test_the_dashboard_cannot_kill_or_change_settings():
    offered = {name for name in vars(Actions) if not name.startswith("_")}
    assert offered == {"fill", "exit", "skip", "note", "screenshot", "pause", "resume"}


@pytest.mark.parametrize("text", ["", "abc", "NaN", "Infinity"])
def test_numbers_are_validated(rig, tmp_path, text):
    with pytest.raises(ReportError):
        actions(rig, tmp_path).fill("main", signal_id(rig), text, "100")


def test_screenshots_must_be_images_of_a_known_signal(rig, tmp_path):
    act = actions(rig, tmp_path)
    with pytest.raises(ReportError):
        act.screenshot(signal_id(rig), b"<svg onload=alert(1)>")
    with pytest.raises(ReportError):
        act.screenshot("../../etc", PNG)
    act.screenshot(signal_id(rig)[:6], PNG)
    stored = list((tmp_path / "shots").iterdir())
    assert len(stored) == 1 and stored[0].name.startswith(signal_id(rig))


def test_health_turns_stale_when_prices_stop(rig):
    rig.feed(minute(0))
    fresh = check(rig.store, config(), NOW - timedelta(minutes=4))
    assert fresh.status == "ok"
    later = check(rig.store, config(), NOW + timedelta(hours=1))
    assert later.status == "stale" and all(s.stale for s in later.series)


def test_health_endpoint_reports_and_exposes_nothing_private(rig):
    rig.feed(minute(0))
    app = create_app(config(), rig.path, clock=lambda: NOW - timedelta(minutes=4))
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    assert set(response.json()) == {
        "status", "paused", "killed", "series", "pending", "uncertain", "failed"
    }  # fmt: skip
    assert client.post("/health").status_code == 405
    assert client.get("/docs").status_code == 404


def test_health_endpoint_does_not_create_a_database(tmp_path):
    missing = tmp_path / "none.db"
    response = TestClient(create_app(config(), missing)).get("/health")
    assert response.status_code == 503 and response.json() == {"status": "no-data"}
    assert not missing.exists()


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    path = tmp_path_factory.mktemp("demo") / "demo.db"
    settings = load_config(ROOT / "config" / "demo.yaml")
    build(path, settings, duration=timedelta(hours=11))
    return path, settings


def test_demo_data_goes_through_the_real_service(demo):
    path, settings = demo
    store = Store.sqlite(path)
    rows = views.journal_rows(store, settings)
    assert {"closed", "blocked"} <= {r.status for r in rows}
    with store.transaction() as tx:
        last_price = max(tx.cursors().values())
    assert check(store, settings, last_price).status == "ok"
    store.close()
    assert not path.with_name("demo.db.partial").exists()


def test_dashboard_renders_the_demo_read_only(demo):
    path, _ = demo
    script = f"""
from pathlib import Path
from tradingbot.dashboard.app import Settings, render
render(Settings(Path({str(ROOT / "config" / "demo.yaml")!r}), Path({str(path)!r}), demo=True))
"""
    app = AppTest.from_string(script, default_timeout=120).run()
    assert not app.exception
    assert any("SYNTHETIC" in w.value for w in app.warning)
    assert [t.label for t in app.tabs] == [
        "Today", "Journal", "Performance", "Risk rules", "Backtests", "Health"
    ]  # fmt: skip
    assert not app.button  # nothing that changes data
    assert not app.text_input


def test_dashboard_offers_reports_on_a_real_database(rig):
    settings = rig.path.parent / "config.yaml"
    settings.write_text(config().model_dump_json(), encoding="utf-8")
    script = f"""
from pathlib import Path
from tradingbot.dashboard.app import Settings, render
render(Settings(Path({str(settings)!r}), Path({str(rig.path)!r})))
"""
    app = AppTest.from_string(script, default_timeout=120).run()
    assert not app.exception
    assert "Record a trade" in [t.label for t in app.tabs]
    labels = {b.label for b in app.button}
    assert "Pause new signals" in labels
    assert not any("kill" in label.lower() for label in labels)
    next(b for b in app.button if b.label == "Pause new signals").click().run()
    assert not app.exception
    assert rig.control.paused()
