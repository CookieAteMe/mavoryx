"""Independent offline fixtures for public-notice provenance and conflict contracts.

These fixtures define expectations for a future notice-aware recommender. Passing
these tests does not establish integration with research.agent.recommend.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json

import pytest


@dataclass(frozen=True)
class NoticeVersion:
    source: str
    event_id: str
    symbol: str
    published_at: datetime
    observed_at: datetime
    first_observed_at: datetime
    title: str
    confidence: float = 1.0


def notice(source, event_id, symbol, published, observed, title, confidence=1.0):
    published_at = datetime.fromisoformat(published).astimezone(UTC)
    observed_at = datetime.fromisoformat(observed).astimezone(UTC)
    return NoticeVersion(source, event_id, symbol, published_at, observed_at,
                         observed_at, title, confidence)


def fingerprint(item):
    content = json.dumps(
        [item.source, item.event_id, item.symbol, item.published_at.isoformat(), item.title],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return sha256(content.encode()).hexdigest()


def point_in_time(items, decision_at):
    return [item for item in items if item.observed_at <= decision_at
            and item.first_observed_at <= decision_at
            and item.published_at <= item.observed_at]


def deduplicate(items):
    unique = {}
    for item in items:
        unique.setdefault((item.source, item.event_id), item)
    return tuple(unique.values())


def linked_to_symbol(items, symbol):
    return tuple(item for item in items if item.symbol == symbol)


def fresh(items, decision_at, max_age=timedelta(minutes=60)):
    return tuple(item for item in items if decision_at - item.published_at <= max_age)


def conflicting(items):
    claims = {}
    for item in items:
        key = (item.symbol, item.event_id)
        claims.setdefault(key, set()).add(item.title.strip().casefold())
    return {key for key, versions in claims.items() if len(versions) > 1}


@dataclass(frozen=True)
class ModelAdvice:
    action: str
    confidence: float


def fixture_decision(baseline_action, items, advice, *, decision_at, threshold=0.7):
    """Expected policy fixture only. Product API and threshold remain unimplemented."""
    if not items or not advice:
        return "NO_TRADE"
    if any((item.symbol, item.event_id) in conflicting(items) for item in items):
        return "NO_TRADE"
    if advice.confidence < threshold or advice.action.upper() != baseline_action:
        return "NO_TRADE"
    return baseline_action


DECISION = datetime.fromisoformat("2026-12-30T03:15:00+00:00")


def test_notice_versions_are_gated_by_publication_observation_and_first_seen_time():
    eligible = notice("sample-rss", "n-1", "BTCUSDT", "2026-12-30T03:05:00+00:00",
                      "2026-12-30T03:10:00+00:00", "Bitcoin public notice")
    observed_after_decision = notice("sample-rss", "n-2", "BTCUSDT",
                                     "2026-12-30T03:12:00+00:00",
                                     "2026-12-30T03:16:00+00:00", "Later observation")
    future_publication = notice("sample-rss", "n-3", "BTCUSDT",
                                "2026-12-30T03:11:00+00:00",
                                "2026-12-30T03:10:00+00:00", "Future publication")
    assert point_in_time([eligible, observed_after_decision, future_publication], DECISION) == [eligible]
    assert eligible.first_observed_at == eligible.observed_at
    assert len(fingerprint(eligible)) == 64


def test_duplicate_notice_versions_collapse_by_source_and_event_identity():
    first = notice("sample-rss", "same-event", "BTCUSDT", "2026-12-30T03:05:00+00:00",
                   "2026-12-30T03:10:00+00:00", "Bitcoin notice")
    replay = notice("sample-rss", "same-event", "BTCUSDT", "2026-12-30T03:05:00+00:00",
                    "2026-12-30T03:12:00+00:00", "Bitcoin notice")
    assert deduplicate([first, replay]) == (first,)


def test_cross_symbol_mentions_are_not_implicitly_linked_to_one_asset():
    btc = notice("sample-rss", "cross", "BTCUSDT", "2026-12-30T03:05:00+00:00",
                 "2026-12-30T03:10:00+00:00", "Bitcoin and Ethereum notice")
    eth = NoticeVersion(**(btc.__dict__ | {"symbol": "ETHUSDT"}))
    assert linked_to_symbol([btc, eth], "BTCUSDT") == (btc,)
    assert linked_to_symbol([btc, eth], "SOLUSDT") == ()


def test_expired_publication_is_removed_before_model_policy():
    old = notice("sample-rss", "old", "BTCUSDT", "2026-12-30T02:14:59+00:00",
                 "2026-12-30T03:10:00+00:00", "Old notice")
    recent = notice("sample-rss", "recent", "BTCUSDT", "2026-12-30T02:15:00+00:00",
                    "2026-12-30T03:10:00+00:00", "Recent notice")
    assert fresh([old, recent], DECISION) == (recent,)


@pytest.mark.parametrize("advice", [None, ModelAdvice("LONG", 0.69)])
def test_model_fault_or_low_confidence_observes(advice):
    item = notice("sample-rss", "n-1", "BTCUSDT", "2026-12-30T03:05:00+00:00",
                  "2026-12-30T03:10:00+00:00", "Bitcoin notice")
    assert fixture_decision("LONG", [item], advice, decision_at=DECISION) == "NO_TRADE"


def test_conflicting_notice_versions_force_observation_in_policy_fixture():
    original = notice("sample-rss", "n-1", "BTCUSDT", "2026-12-30T03:05:00+00:00",
                      "2026-12-30T03:10:00+00:00", "Bitcoin confirms approval")
    correction = NoticeVersion(**(original.__dict__ | {
        "observed_at": datetime.fromisoformat("2026-12-30T03:12:00+00:00"),
        "title": "Bitcoin denies approval",
    }))
    assert conflicting([original, correction]) == {("BTCUSDT", "n-1")}
    advice = ModelAdvice("LONG", 0.95)
    assert fixture_decision("LONG", [original, correction], advice,
                            decision_at=DECISION) == "NO_TRADE"


def test_fixture_baseline_remains_independent_of_notice_filter_decision():
    action = "LONG"
    item = notice("sample-rss", "n-1", "BTCUSDT", "2026-12-30T03:05:00+00:00",
                  "2026-12-30T03:10:00+00:00", "Bitcoin notice")
    advice = ModelAdvice("SHORT", 0.99)
    assert fixture_decision(action, [item], advice, decision_at=DECISION) == "NO_TRADE"
    assert action == "LONG"


@pytest.mark.xfail(reason="research.agent has no public-notice version/conflict/threshold contract yet", strict=True)
def test_pending_product_adapter_contract():
    """Replace with real recommend integration when worker1 exposes the contract."""
    from research.agent import recommend_public_notices

    assert callable(recommend_public_notices)
