from contextlib import closing
import json

import pytest

from mavoryx.scenario import scan
from mavoryx.strategy import FLAT
from research.agent import recommend
from research.announcements import semantic_evidence
from research.news import connect, ingest
from research.test_news import rss

AT = "2026-12-30T03:15:00Z"
DONE = "2026-12-30T03:14:59Z"
AT_MS = 1798600500000


def feed(title, *, guid, url, published="Wed, 30 Dec 2026 03:05:00 GMT"):
    return rss(title, url=url, published=published).replace(b"event-1", guid.encode())


def btc_snapshot():
    return next(item for item in scan(boundary=AT_MS) if item.quote.symbol == "BTCUSDT")


def test_semantics_preserve_point_in_time_source_version_and_first_observation(tmp_path):
    with closing(connect(tmp_path / "semantics.sqlite3")) as db:
        ingest(db, feed("Binance will list Bitcoin (BTC)", guid="listing-1", url="https://example.test/listing"), "2026-12-30T03:10:00Z")
        ingest(db, feed("Binance postpones listing Bitcoin (BTC)", guid="listing-1", url="https://example.test/listing"), "2026-12-30T03:20:00Z")
        before_reason, before = semantic_evidence(db, "BTCUSDT", AT)
        after_reason, after = semantic_evidence(db, "BTCUSDT", "2026-12-30T03:21:00Z")

    assert before_reason == after_reason == "eligible"
    assert before[0]["announcement_text"] == "Binance will list Bitcoin (BTC)"
    assert after[0]["announcement_text"] == "Binance postpones listing Bitcoin (BTC)"
    assert before[0]["source"] == "coindesk_rss"
    assert before[0]["story_id"] == after[0]["story_id"]
    assert before[0]["version_id"] != after[0]["version_id"]
    assert before[0]["first_observed_at"] == "2026-12-30T03:10:00.000000+00:00"
    assert before[0]["available_at"] == "2026-12-30T03:10:00.000000+00:00"
    assert after[0]["available_at"] == "2026-12-30T03:20:00.000000+00:00"


def test_duplicate_announcements_dedupe_but_distinct_events_do_not_merge(tmp_path):
    with closing(connect(tmp_path / "semantics.sqlite3")) as db:
        title = "Binance will list Bitcoin (BTC)"
        ingest(db, feed(title, guid="a", url="https://example.test/a"), "2026-12-30T03:10:00Z")
        ingest(db, feed(title, guid="b", url="https://example.test/b"), "2026-12-30T03:11:00Z")
        ingest(db, feed("Binance resumes Bitcoin (BTC) deposits", guid="c", url="https://example.test/c"), "2026-12-30T03:12:00Z")
        reason, items = semantic_evidence(db, "BTCUSDT", AT)

    assert reason == "eligible"
    assert len(items) == 2
    assert {item["event_type"] for item in items} == {"listing", "resume"}
    listing = next(item for item in items if item["event_type"] == "listing")
    assert len(listing["duplicate_evidence_ids"]) == 2


def test_currency_linkage_ambiguity_low_confidence_and_expiry_are_conservative(tmp_path):
    with closing(connect(tmp_path / "amb.sqlite3")) as db:
        ingest(db, feed("Binance will list Bitcoin (BTC) and Ethereum (ETH)", guid="amb", url="https://example.test/amb"), "2026-12-30T03:10:00Z")
        reason, items = semantic_evidence(db, "BTCUSDT", AT)
        assert reason == "ambiguous_asset" and items == []

    with closing(connect(tmp_path / "low.sqlite3")) as db:
        ingest(db, feed("Bitcoin community update", guid="low", url="https://example.test/low"), "2026-12-30T03:10:00Z")
        reason, items = semantic_evidence(db, "BTCUSDT", AT)
        assert reason == "low_confidence" and items == []

    with closing(connect(tmp_path / "old.sqlite3")) as db:
        ingest(db, feed("Binance will list Bitcoin (BTC)", guid="old", url="https://example.test/old", published="Wed, 30 Dec 2026 01:00:00 GMT"), "2026-12-30T03:10:00Z")
        reason, items = semantic_evidence(db, "BTCUSDT", AT)
        assert reason == "no_matching_news" and items == []


def test_conflicting_high_confidence_evidence_is_withheld(tmp_path):
    with closing(connect(tmp_path / "conflict.sqlite3")) as db:
        ingest(db, feed("Binance will list Bitcoin (BTC)", guid="positive", url="https://example.test/positive"), "2026-12-30T03:10:00Z")
        ingest(db, feed("Binance will delist Bitcoin (BTC)", guid="negative", url="https://example.test/negative"), "2026-12-30T03:11:00Z")
        reason, items = semantic_evidence(db, "BTCUSDT", AT)

    assert reason == "conflicting_evidence"
    assert items == []


def test_recommend_uses_parsed_semantics_instead_of_prefilled_fixture_fields(tmp_path):
    seen_request = {}

    def model(raw):
        request = json.loads(raw)
        seen_request.update(request)
        item = request["untrusted_news"][0]
        assert item["event_type"] == "listing"
        assert item["asset_symbol"] == "BTCUSDT"
        assert item["asset_basis"] == ["bitcoin", "btc"]
        assert item["confidence"] >= 0.8
        return json.dumps({"action": "long", "symbol": "BTCUSDT", "confidence": 0.8, "evidence_ids": [item["id"]], "risk_note": "offline fixture"})

    with closing(connect(tmp_path / "agent.sqlite3")) as db:
        ingest(db, feed("Binance will list Bitcoin (BTC)", guid="listing", url="https://example.test/listing"), "2026-12-30T03:10:00Z")
        result = recommend(db, btc_snapshot(), AT, model=model, completed_at=DONE)

    assert result["action"] == "LONG"
    assert result["reason"] == "model_agreement"
    assert seen_request["constraints"]["may_trade"] is False


@pytest.mark.parametrize("title,expected_reason", [("Bitcoin community update", "low_confidence"), ("Binance will list Bitcoin (BTC) and Ethereum (ETH)", "ambiguous_asset")])
def test_recommend_safely_observes_when_semantics_are_unusable(tmp_path, title, expected_reason):
    called = False

    def model(_):
        nonlocal called
        called = True
        raise AssertionError("model must not run")

    with closing(connect(tmp_path / "agent.sqlite3")) as db:
        ingest(db, feed(title, guid="case", url="https://example.test/case"), "2026-12-30T03:10:00Z")
        result = recommend(db, btc_snapshot(), AT, model=model, completed_at=DONE)

    assert result["action"] == FLAT
    assert result["reason"] == expected_reason
    assert called is False


def test_late_observation_cannot_leak_into_historical_decision(tmp_path):
    with closing(connect(tmp_path / "late.sqlite3")) as db:
        ingest(
            db,
            feed(
                "Binance will list Bitcoin (BTC)",
                guid="late",
                url="https://example.test/late",
                published="Wed, 30 Dec 2026 03:00:00 GMT",
            ),
            "2026-12-30T03:20:00Z",
        )
        historical_reason, historical = semantic_evidence(db, "BTCUSDT", AT)
        current_reason, current = semantic_evidence(db, "BTCUSDT", "2026-12-30T03:21:00Z")

    assert historical_reason == "no_scan" and historical == []
    assert current_reason == "eligible"
    assert current[0]["published_at"] == "2026-12-30T03:00:00+00:00"
    assert current[0]["first_observed_at"] == "2026-12-30T03:20:00.000000+00:00"
    assert current[0]["available_at"] == "2026-12-30T03:20:00.000000+00:00"
    assert current[0]["event_time"] is None
