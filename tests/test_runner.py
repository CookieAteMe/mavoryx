"""Use a virtual clock and an offline feed for real scheduler/SQLite transitions."""

from dataclasses import replace

import pytest

from mavoryx import runner
from mavoryx.market.models import BAR_MS, PUBLIC
from mavoryx.report import report
from mavoryx.scenario import START, quote, scan
from mavoryx.storage import Ledger, LedgerError


class Clock:
    def __init__(self):
        self.now = START + 2000

    def millis(self):
        return self.now

    def monotonic(self):
        return (self.now - START) / 1000

    def sleep(self, seconds):
        self.now += int(seconds * 1000)


def windows(t=START, **opts):
    return tuple(replace(s, quote=replace(s.quote, source=PUBLIC)) for s in scan(t, **opts))


def fresh(now, price):
    return replace(quote(now, price), source=PUBLIC)


@pytest.fixture
def session(tmp_path, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(runner, "time", clock)
    monkeypatch.setattr(runner.feed, "millis", clock.millis)
    monkeypatch.setattr(runner.feed, "_request", lambda *a, **k: pytest.fail("network"))
    with Ledger(tmp_path / "paper.db", PUBLIC) as ledger:
        yield ledger, clock


def test_quote_and_scan_have_independent_cadence(session, monkeypatch):
    ledger, clock = session
    observations = []
    analyses = []
    prices = iter(["60.60", "59.88", "59.87"])

    def fetch_quote(symbol):
        assert symbol == "SOLUSDT"
        observations.append(clock.now - START)
        return fresh(clock.now, next(prices))

    def fetch_markets():
        analyses.append(clock.now - START)
        return windows(
            clock.now // BAR_MS * BAR_MS, active=("SOLUSDT",) if len(analyses) == 1 else ()
        )

    monkeypatch.setattr(runner.feed, "fetch_quote", fetch_quote)
    monkeypatch.setattr(runner.feed, "fetch_markets", fetch_markets)
    assert runner.poll(ledger, 902, lambda *_: None)
    assert observations == [4000, 9000, 11000]
    assert analyses == [2000, BAR_MS + 1600]
    assert report(ledger)["trades"] == 1 and ledger.count == 5


def test_failed_quote_cancels_order_and_does_not_log_external_text(session, monkeypatch):
    ledger, _ = session
    monkeypatch.setattr(runner.feed, "fetch_markets", windows)

    def timeout(_):
        raise TimeoutError("private diagnostic text")

    monkeypatch.setattr(runner.feed, "fetch_quote", timeout)
    assert not runner.poll(ledger, 10, lambda *_: None)
    assert not ledger.state.active and ledger.state.blocked_until == START + BAR_MS
    assert ledger.state.cash == 80 and "private diagnostic text" not in str(list(ledger.results()))


def test_cooldown_survives_loop_restart(session, monkeypatch):
    ledger, clock = session

    def fail():
        raise runner.feed.MarketDataError("http_429", 120)

    monkeypatch.setattr(runner.feed, "fetch_markets", fail)
    assert not runner.poll(ledger, 60, lambda *_: None)
    assert ledger.state.retry_after == clock.now + 120000
    with pytest.raises(LedgerError):
        runner.poll(ledger, 3, lambda *_: None)


def test_stalled_quote_id_expires_even_without_new_tick(session, monkeypatch):
    ledger, _ = session
    monkeypatch.setattr(runner.feed, "fetch_markets", windows)
    monkeypatch.setattr(runner.feed, "fetch_quote", lambda _: fresh(START + 1000, "60.60"))
    runner.poll(ledger, 36, lambda *_: None)
    assert not ledger.state.active and ledger.state.cash == 80
    assert report(ledger)["recent_problems"][0]["reason"] == "expired"


def test_slow_scan_cannot_prevent_existing_exit(session, monkeypatch):
    import threading

    ledger, clock = session
    ledger.add(START + 2000, windows())
    ledger.add(START + 4000, fresh(START + 4000, "60.60"))
    ledger.add(START + BAR_MS - 2000, fresh(START + BAR_MS - 2000, "60.60"))
    clock.now += BAR_MS
    exit_requested = threading.Event()

    def held_scan():
        assert exit_requested.wait(timeout=3)
        return windows(START + BAR_MS, active=())

    def notify(_, facts):
        if any(e["kind"] == "trigger" for e in facts):
            exit_requested.set()

    monkeypatch.setattr(runner.feed, "fetch_markets", held_scan)
    monkeypatch.setattr(runner.feed, "fetch_quote", lambda _: fresh(clock.now, "59.89"))
    assert runner.poll(ledger, 10, notify)
    assert report(ledger)["recent_trades"][0]["reason"] == "stop_loss"


def test_restart_after_monitor_gap_latches_reduction(session, monkeypatch):
    ledger, clock = session
    ledger.add(START + 2000, windows())
    ledger.add(START + 4000, fresh(START + 4000, "60.60"))
    clock.now = START + 60_000
    monkeypatch.setattr(runner.feed, "fetch_quote", lambda _: fresh(clock.now, "60.61"))
    assert not runner.poll(ledger, 6, lambda *_: None)
    result = report(ledger)
    assert result["trades"] == 1 and result["recent_trades"][0]["reason"] == "monitor_failure"
    assert result["recent_problems"][0]["fault"]["reason"] == "monitor_gap"
    assert result["position"] is None
