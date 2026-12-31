"""Product-adapter acceptance checks using synthetic RSS and a fixed Mock."""
from contextlib import closing
import json

from mavoryx.scenario import scan
from research.agent import recommend
from research.announcements import semantic_evidence
from research.news import connect, ingest
from research.test_news import rss

DECISION_AT = "2026-12-30T03:15:00Z"
DECISION_MS = 1798600500000
COMPLETED_AT = "2026-12-30T03:14:59Z"


def feed(title, *, guid, url, published="Wed, 30 Dec 2026 03:05:00 GMT"):
    return rss(title, url=url, published=published).replace(b"event-1", guid.encode())


def test_cross_source_duplicate_is_removed_by_product_semantic_evidence(tmp_path):
    title = "Binance will list Bitcoin (BTC)"
    with closing(connect(tmp_path / "cross-source.sqlite3")) as db:
        ingest(db, feed(title, guid="source-a", url="https://example.test/a"), "2026-12-30T03:10:00Z")
        ingest(db, feed(title, guid="source-b", url="https://example.test/b"), "2026-12-30T03:11:00Z")
        rows = db.execute("SELECT story, observed, payload FROM versions ORDER BY observed").fetchall()
        second = json.loads(rows[1][2])
        second["source"] = "independent_sample_source"
        db.execute(
            "UPDATE versions SET payload=? WHERE story=? AND observed=?",
            (json.dumps(second), rows[1][0], rows[1][1]),
        )
        reason, items = semantic_evidence(db, "BTCUSDT", DECISION_AT)

    assert reason == "eligible"
    assert len(items) == 1
    assert items[0]["source"] == "coindesk_rss"
    assert len(items[0]["duplicate_evidence_ids"]) == 2


def test_product_semantics_link_btc_eth_and_sol_independently(tmp_path):
    examples = (
        ("BTCUSDT", "Binance will list Bitcoin (BTC)"),
        ("ETHUSDT", "Binance will list Ethereum (ETH)"),
        ("SOLUSDT", "Binance will list Solana (SOL)"),
    )
    with closing(connect(tmp_path / "symbols.sqlite3")) as db:
        for index, (_, title) in enumerate(examples):
            ingest(
                db,
                feed(title, guid=f"asset-{index}", url=f"https://example.test/{index}"),
                f"2026-12-30T03:{10 + index:02d}:00Z",
            )
        for symbol, _ in examples:
            reason, items = semantic_evidence(db, symbol, DECISION_AT)
            assert reason == "eligible"
            assert all(item["asset_symbol"] == symbol for item in items)
            assert len(items) == 1


def test_event_time_does_not_replace_first_observation_or_availability(tmp_path):
    title = "Binance will list Bitcoin (BTC) at 2026-12-31T12:30:00+08:00"
    with closing(connect(tmp_path / "availability.sqlite3")) as db:
        ingest(db, feed(title, guid="planned", url="https://example.test/planned"), "2026-12-30T03:10:00Z")
        before_reason, before = semantic_evidence(db, "BTCUSDT", "2026-12-30T03:09:59Z")
        current_reason, current = semantic_evidence(db, "BTCUSDT", "2026-12-30T03:10:00Z")

    assert before_reason == "no_scan" and before == []
    assert current_reason == "eligible"
    item = current[0]
    assert item["event_time"] == "2026-12-31T04:30:00.000000+00:00"
    assert item["event_time_text"] == "2026-12-31T12:30:00+08:00"
    assert item["event_time_basis"] == "title_iso8601_timezone"
    assert item["first_observed_at"] == "2026-12-30T03:10:00.000000+00:00"
    assert item["available_at"] == "2026-12-30T03:10:00.000000+00:00"


def test_recommend_adapter_is_read_only_and_preserves_technical_baseline(tmp_path):
    captured = {}

    def model(raw):
        request = json.loads(raw)
        captured.update(request)
        item = request["untrusted_news"][0]
        return json.dumps({
            "action": "long",
            "symbol": "BTCUSDT",
            "confidence": 0.8,
            "evidence_ids": [item["id"]],
            "risk_note": "synthetic acceptance fixture",
        })

    snapshot = next(
        item for item in scan(boundary=DECISION_MS) if item.quote.symbol == "BTCUSDT"
    )
    with closing(connect(tmp_path / "readonly.sqlite3")) as db:
        ingest(
            db,
            feed("Binance will list Bitcoin (BTC) at 2026-12-31T12:30:00+08:00",
                 guid="read-only", url="https://example.test/read-only"),
            "2026-12-30T03:10:00Z",
        )
        changes_before = db.total_changes
        result = recommend(
            db,
            snapshot,
            DECISION_AT,
            model=model,
            completed_at=COMPLETED_AT,
            paper_state={"as_of_ms": DECISION_MS, "cash_usdt": "80"},
        )

        assert db.total_changes == changes_before

    assert result["read_only"] is True
    assert result["baseline_action"] == captured["technical_baseline"]["action"] == "LONG"
    assert result["action"] == "LONG"
    assert captured["constraints"]["may_trade"] is False
    assert captured["untrusted_news"][0]["event_time"] == "2026-12-31T04:30:00.000000+00:00"
    assert captured["untrusted_news"][0]["available_at"] == "2026-12-30T03:10:00.000000+00:00"


def test_product_recommendation_observes_for_expired_low_confidence_and_conflict(tmp_path):
    cases = (
        ("expired", "Binance will list Bitcoin (BTC)", "Wed, 30 Dec 2026 01:00:00 GMT", None),
        ("low", "Bitcoin community update", "Wed, 30 Dec 2026 03:05:00 GMT", None),
        ("conflict", "Binance will list Bitcoin (BTC)", "Wed, 30 Dec 2026 03:05:00 GMT",
         "Binance will delist Bitcoin (BTC)"),
    )
    snapshot = next(
        item for item in scan(boundary=DECISION_MS) if item.quote.symbol == "BTCUSDT"
    )

    for name, title, published, conflicting_title in cases:
        called = False

        def model(_):
            nonlocal called
            called = True
            raise AssertionError("unusable notice evidence must not call model")

        with closing(connect(tmp_path / f"{name}.sqlite3")) as db:
            ingest(
                db,
                feed(title, guid=f"{name}-a", url=f"https://example.test/{name}-a",
                     published=published),
                "2026-12-30T03:10:00Z",
            )
            expected_reason = {
                "expired": "no_matching_news",
                "low": "low_confidence",
                "conflict": "conflicting_evidence",
            }[name]
            if conflicting_title:
                ingest(
                    db,
                    feed(conflicting_title, guid=f"{name}-b",
                         url=f"https://example.test/{name}-b", published=published),
                    "2026-12-30T03:11:00Z",
                )
            result = recommend(
                db, snapshot, DECISION_AT, model=model, completed_at=COMPLETED_AT
            )

        assert result["action"] == "NO_TRADE"
        assert result["reason"] == expected_reason
        assert called is False
