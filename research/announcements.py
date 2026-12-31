from __future__ import annotations

import hashlib
import re
import sqlite3
from collections import defaultdict
from datetime import UTC, datetime

from research.news import eligible, scan_status, stamp

ASSET_TERMS = {
    "BTCUSDT": (("bitcoin", re.compile(r"\bbitcoin\b", re.I)), ("btc", re.compile(r"\bBTC\b"))),
    "ETHUSDT": (("ethereum", re.compile(r"\bethereum\b", re.I)), ("eth", re.compile(r"\bETH\b"))),
    "SOLUSDT": (("solana", re.compile(r"\bsolana\b", re.I)), ("sol", re.compile(r"\bSOL\b"))),
}

EVENT_PATTERNS = (
    ("delisting", "negative", re.compile(r"\b(?:delist|delisting|remove(?:s|d)? from trading)\b", re.I)),
    ("suspension", "negative", re.compile(r"\b(?:suspend|suspension|halt)\b", re.I)),
    ("listing", "positive", re.compile(r"\b(?:list|listing|launch(?:es|ed)? trading)\b", re.I)),
    ("resume", "positive", re.compile(r"\b(?:resume|resumes|reopen|reopens)\b", re.I)),
    ("market_move", "positive", re.compile(r"\b(?:rall(?:y|ies|ied)|rise|rises|rose|surge|surges|jump|jumps)\b", re.I)),
    ("market_move", "negative", re.compile(r"\b(?:fall|falls|fell|drop|drops|dropped|slump|slumps)\b", re.I)),
)

EVENT_TIME_TOKEN = re.compile(
    r"(?<!\d)(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:Z|[+-]\d{2}:\d{2})?)(?!\d)"
)


def _event_time(title: str) -> tuple[str | None, str | None, str]:
    tokens = EVENT_TIME_TOKEN.findall(title)
    if not tokens:
        return None, None, "not_present"
    if len(tokens) != 1:
        return None, " | ".join(tokens), "ambiguous"

    raw = tokens[0]
    if not (raw.endswith("Z") or re.search(r"[+-]\d{2}:\d{2}$", raw)):
        return None, raw, "timezone_missing"
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None, raw, "invalid"
    if parsed.utcoffset() is None:
        return None, raw, "timezone_missing"
    return parsed.astimezone(UTC).isoformat(timespec="microseconds"), raw, "title_iso8601_timezone"


def _asset_link(title: str) -> tuple[str | None, list[str], str]:
    matched: list[tuple[str, list[str]]] = []
    for symbol, terms in ASSET_TERMS.items():
        basis = [name for name, pattern in terms if pattern.search(title)]
        if basis:
            matched.append((symbol, basis))
    if len(matched) != 1:
        return None, [], "ambiguous_asset" if matched else "no_asset"
    symbol, basis = matched[0]
    return symbol, basis, "exact_text_match"


def _event(title: str) -> tuple[str | None, str | None, float]:
    for event_type, polarity, pattern in EVENT_PATTERNS:
        if pattern.search(title):
            return event_type, polarity, 0.9
    return None, None, 0.4


def _event_key(item: dict) -> str:
    material = "|".join((
        item["asset_symbol"], item["event_type"], item["polarity"],
        " ".join(item["announcement_text"].lower().split()),
    ))
    return hashlib.sha256(material.encode()).hexdigest()[:20]


def semantic_evidence(
    db: sqlite3.Connection,
    symbol: str,
    decision_at: str,
    *,
    limit: int | None = 8,
) -> tuple[str, list[dict]]:
    cutoff = stamp(decision_at)
    status = scan_status(db, cutoff)
    if status != "ok":
        return status, []

    rows = eligible(db, cutoff)
    parsed: list[dict] = []
    saw_ambiguous = False
    saw_low = False
    for row in rows:
        title = " ".join(row["title"].split())
        linked_symbol, basis, asset_reason = _asset_link(title)
        if asset_reason == "ambiguous_asset" and symbol in {
            candidate for candidate, terms in ASSET_TERMS.items()
            if any(pattern.search(title) for _, pattern in terms)
        }:
            saw_ambiguous = True
            continue
        if linked_symbol != symbol:
            continue
        event_type, polarity, confidence = _event(title)
        if confidence < 0.8 or event_type is None or polarity is None:
            saw_low = True
            continue
        event_time, event_time_text, event_time_basis = _event_time(title)
        story_id = str(row["evidence_id"].split(":", 3)[1])
        version_id = row["evidence_id"]
        item = {
            "id": row["evidence_id"],
            "source": row.get("source", "coindesk_rss"),
            "story_id": story_id,
            "announcement_id": story_id,
            "event_id": None,
            "version_id": version_id,
            "announcement_text": title,
            "published_at": row["published_at"],
            "event_time": event_time,
            "event_time_text": event_time_text,
            "event_time_basis": event_time_basis,
            "first_observed_at": row["first_seen_at"],
            "available_at": row["available_at"],
            "asset_symbol": linked_symbol,
            "asset_basis": basis,
            "asset_link_reason": asset_reason,
            "event_type": event_type,
            "polarity": polarity,
            "confidence": confidence,
        }
        event_id = _event_key(item)
        item["event_id"] = event_id
        parsed.append(item)

    if not parsed:
        if saw_ambiguous:
            return "ambiguous_asset", []
        if saw_low:
            return "low_confidence", []
        return "no_matching_news", []

    by_event: dict[str, list[dict]] = defaultdict(list)
    for item in parsed:
        by_event[item["event_id"]].append(item)

    deduped = []
    for group in by_event.values():
        representative = min(group, key=lambda item: (item["available_at"], item["story_id"]))
        deduped.append(dict(
            representative,
            duplicate_evidence_ids=sorted(item["id"] for item in group),
        ))

    polarities = {item["polarity"] for item in deduped}
    if len(polarities) > 1:
        return "conflicting_evidence", []

    deduped.sort(key=lambda item: (item["available_at"], item["story_id"]))
    if limit is not None:
        deduped = deduped[-limit:]
    return "eligible", deduped
