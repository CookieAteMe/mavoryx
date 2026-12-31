from contextlib import closing
import json

import pytest

from mavoryx.scenario import scan
from mavoryx.strategy import FLAT
from research.agent import recommend
from research.news import connect, ingest
from research.test_news import rss

AT = "2026-12-30T03:15:00Z"
DONE = "2026-12-30T03:14:59Z"
AT_MS = 1798600500000


@pytest.fixture
def db(tmp_path):
    with closing(connect(tmp_path / "agent.sqlite3")) as conn:
        ingest(conn, rss("Bitcoin rallies"), "2026-12-30T03:10:00Z")
        yield conn


def btc_snapshot():
    return next(item for item in scan(boundary=AT_MS) if item.quote.symbol == "BTCUSDT")


def agreeing_model(raw):
    request = json.loads(raw)
    assert request["constraints"] == {
        "read_only": True,
        "may_trade": False,
        "may_change_risk": False,
        "allowed_action": "LONG",
        "deadline_at": "2026-12-30T03:15:00.000000+00:00",
        "max_tool_calls": 3,
    }
    assert request["technical_baseline"]["action"] == "LONG"
    evidence_id = request["untrusted_news"][0]["id"]
    return json.dumps({
        "action": "long",
        "symbol": "BTCUSDT",
        "confidence": 0.8,
        "evidence_ids": [evidence_id],
        "risk_note": "offline fixture",
    })


def test_structured_advice_keeps_same_technical_baseline_and_evidence(db):
    result = recommend(db, btc_snapshot(), AT, model=agreeing_model, completed_at=DONE)
    assert result["baseline_action"] == result["baseline"]["action"] == "LONG"
    assert result["action"] == "LONG"
    assert result["reason"] == "model_agreement"
    assert result["evidence_ids"][0].startswith("rss:")
    assert result["model_calls"] == 1 and result["tool_calls"] == 3
    assert result["read_only"] is True


@pytest.mark.parametrize(
    "model,done,reason",
    [
        (lambda _: (_ for _ in ()).throw(TimeoutError()), DONE, "agent_error"),
        (lambda _: "{}", DONE, "agent_error"),
        (agreeing_model, "2026-12-30T03:15:01Z", "outside_window"),
    ],
)
def test_timeout_invalid_or_late_model_safely_observes(db, model, done, reason):
    result = recommend(db, btc_snapshot(), AT, model=model, completed_at=done)
    assert result["baseline_action"] == "LONG"
    assert result["action"] == FLAT
    assert result["reason"] == reason


def test_missing_or_stale_evidence_safely_observes(db):
    later = next(
        item for item in scan(boundary=AT_MS + 30 * 60_000) if item.quote.symbol == "BTCUSDT"
    )
    result = recommend(
        db,
        later,
        "2026-12-30T03:45:00Z",
        model=agreeing_model,
        completed_at="2026-12-30T03:44:59Z",
    )
    assert result["action"] == FLAT and result["reason"] == "stale_scan"


def test_wrong_direction_or_reference_cannot_promote_baseline(db):
    def wrong_direction(raw):
        response = json.loads(agreeing_model(raw))
        response["action"] = "short"
        return json.dumps(response)

    def wrong_reference(raw):
        response = json.loads(agreeing_model(raw))
        response["evidence_ids"] = ["rss:unknown"]
        return json.dumps(response)

    opposite = recommend(db, btc_snapshot(), AT, model=wrong_direction, completed_at=DONE)
    bad_ref = recommend(db, btc_snapshot(), AT, model=wrong_reference, completed_at=DONE)
    assert opposite["reason"] == "no_agreement" and opposite["action"] == FLAT
    assert bad_ref["reason"] == "wrong_reference" and bad_ref["action"] == FLAT


def test_model_is_not_called_when_technical_baseline_has_no_trade(db):
    eth = next(item for item in scan(boundary=AT_MS) if item.quote.symbol == "ETHUSDT")
    called = False

    def model(_):
        nonlocal called
        called = True
        raise AssertionError

    result = recommend(db, eth, AT, model=model, completed_at=DONE)
    assert result["baseline_action"] == FLAT and result["action"] == FLAT
    assert result["model_calls"] == 0 and called is False


def test_mismatched_market_time_or_future_paper_state_safely_observes(db):
    old_market = next(item for item in scan() if item.quote.symbol == "BTCUSDT")
    result = recommend(db, old_market, AT, model=agreeing_model, completed_at=DONE)
    assert result["action"] == FLAT and result["reason"] == "bad_snapshot"

    result = recommend(
        db,
        btc_snapshot(),
        AT,
        model=agreeing_model,
        completed_at=DONE,
        paper_state={"as_of_ms": AT_MS + 1, "cash_usdt": "80"},
    )
    assert result["action"] == FLAT and result["reason"] == "agent_error"
