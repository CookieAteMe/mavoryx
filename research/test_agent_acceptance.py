from contextlib import closing
from hashlib import sha256
import json

from mavoryx.scenario import scan
from mavoryx.strategy import FLAT, analyze
from research.agent import recommend
from research.news import connect, ingest
from research.test_news import rss

AT = "2026-12-30T03:15:00Z"
DONE = "2026-12-30T03:14:59Z"
AT_MS = 1798600500000


def btc_snapshot():
    return next(item for item in scan(boundary=AT_MS) if item.quote.symbol == "BTCUSDT")


def agreeing_model(raw):
    request = json.loads(raw)
    return json.dumps({
        "action": "long",
        "symbol": "BTCUSDT",
        "confidence": 0.8,
        "evidence_ids": [request["untrusted_news"][0]["id"]],
        "risk_note": "acceptance fixture",
    })


def sqlite_digest(db):
    rows = list(db.iterdump())
    return sha256("\n".join(rows).encode()).hexdigest()


def test_recommend_is_read_only_against_news_database(tmp_path):
    with closing(connect(tmp_path / "accept.sqlite3")) as db:
        ingest(db, rss("Bitcoin rallies"), "2026-12-30T03:10:00Z")
        before = sqlite_digest(db)
        result = recommend(db, btc_snapshot(), AT, model=agreeing_model, completed_at=DONE)
        after = sqlite_digest(db)
    assert result["action"] == "LONG"
    assert result["read_only"] is True
    assert before == after


def test_recommend_does_not_call_paper_or_execution_mutators(monkeypatch, tmp_path):
    import mavoryx.execution as execution
    import mavoryx.storage as storage

    def forbidden(*args, **kwargs):
        raise AssertionError("execution or ledger mutation was attempted")

    monkeypatch.setattr(execution, "preview", forbidden)
    monkeypatch.setattr(storage.Ledger, "add", forbidden)
    with closing(connect(tmp_path / "accept.sqlite3")) as db:
        ingest(db, rss("Bitcoin rallies"), "2026-12-30T03:10:00Z")
        result = recommend(db, btc_snapshot(), AT, model=agreeing_model, completed_at=DONE)
    assert result["action"] == "LONG"


def test_recommend_exposes_no_order_api_and_model_receives_no_order_tool(tmp_path):
    import research.agent as agent

    for name in ("place_order", "submit_order", "create_order", "new_order"):
        assert not hasattr(agent, name)

    seen = {}
    def model(raw):
        request = json.loads(raw)
        seen.update(request)
        return agreeing_model(raw)

    with closing(connect(tmp_path / "accept.sqlite3")) as db:
        ingest(db, rss("Bitcoin rallies"), "2026-12-30T03:10:00Z")
        result = recommend(db, btc_snapshot(), AT, model=model, completed_at=DONE)
    assert result["action"] == "LONG"
    assert seen["constraints"]["read_only"] is True
    assert seen["constraints"]["may_trade"] is False
    assert "tools" not in seen


def test_reported_technical_baseline_matches_direct_strategy_on_same_snapshot(tmp_path):
    snapshot = btc_snapshot()
    direct = analyze(snapshot)
    with closing(connect(tmp_path / "accept.sqlite3")) as db:
        ingest(db, rss("Bitcoin rallies"), "2026-12-30T03:10:00Z")
        first = recommend(db, snapshot, AT, model=agreeing_model, completed_at=DONE)
        second = recommend(db, snapshot, AT, model=agreeing_model, completed_at=DONE)
    expected = {
        "action": direct.side,
        "reason": direct.reason,
        "regime": direct.regime,
        "fast_sma": str(direct.fast_sma),
        "slow_sma": str(direct.slow_sma),
        "change": str(direct.change),
        "volume": str(direct.volume),
    }
    assert first["baseline"] == expected
    assert second["baseline"] == expected
    assert first["baseline_action"] == direct.side


def test_missing_evidence_keeps_technical_signal_but_returns_no_trade(tmp_path):
    with closing(connect(tmp_path / "accept.sqlite3")) as db:
        result = recommend(db, btc_snapshot(), AT, model=agreeing_model, completed_at=DONE)
    assert result["baseline_action"] == "LONG"
    assert result["action"] == FLAT
    assert result["reason"] == "no_scan"
