"""Offline event-time normalization demo using synthetic announcement titles."""

from contextlib import closing
import json
from pathlib import Path
import tempfile

from research.announcements import semantic_evidence
from research.demo_announcements import synthetic_feed
from research.news import connect, ingest


def item_for(items, title):
    return next((item for item in items if item["announcement_text"] == title), None)


def simple_cases(folder: Path) -> list[dict]:
    cases = (
        ("explicit_timezone", "Binance will list Bitcoin (BTC) at 2026-12-31T12:30:00+08:00"),
        ("missing", "Binance will list Bitcoin (BTC)"),
        ("timezone_missing", "Binance will list Bitcoin (BTC) at 2026-12-31T04:30:00"),
        ("invalid", "Binance will list Bitcoin (BTC) at 2026-99-31T04:30:00+00:00"),
        ("ambiguous", "Binance will list Bitcoin (BTC) at 2026-12-31T04:30:00+00:00 or 2026-12-31T05:30:00+00:00"),
    )
    output = []
    with closing(connect(folder / "simple.sqlite3")) as db:
        for index, (name, title) in enumerate(cases):
            observed_at = f"2026-12-30T03:10:0{index}Z"
            ingest(db, synthetic_feed(title, f"synthetic-{name}"), observed_at)
            reason, items = semantic_evidence(db, "BTCUSDT", "2026-12-30T03:15:00Z")
            item = item_for(items, title)
            output.append({
                "case": name,
                "semantic_reason": reason,
                "event_time": item["event_time"],
                "event_time_text": item["event_time_text"],
                "event_time_basis": item["event_time_basis"],
                "published_at": item["published_at"],
                "first_observed_at": item["first_observed_at"],
                "available_at": item["available_at"],
            })
    return output


def observation_gate_case(folder: Path) -> dict:
    title = "Binance will list Bitcoin (BTC) at 2027-01-02T09:00:00+00:00"
    with closing(connect(folder / "observation-gate.sqlite3")) as db:
        ingest(db, synthetic_feed(title, "synthetic-future-planned"), "2026-12-30T03:20:00Z")
        before_reason, before = semantic_evidence(db, "BTCUSDT", "2026-12-30T03:15:00Z")
        after_reason, after = semantic_evidence(db, "BTCUSDT", "2026-12-30T03:21:00Z")
        item = item_for(after, title)
        return {
            "case": "future_planned_observation_gate",
            "before_observation": {"reason": before_reason, "evidence_count": len(before)},
            "after_observation": {
                "reason": after_reason,
                "event_time": item["event_time"],
                "available_at": item["available_at"],
            },
        }


def revision_case(folder: Path) -> dict:
    first_title = "Binance will list Bitcoin (BTC) at 2026-12-31T12:30:00+08:00"
    revised_title = "Binance will list Bitcoin (BTC) at 2026-12-31T14:00:00+08:00"
    with closing(connect(folder / "revision.sqlite3")) as db:
        ingest(db, synthetic_feed(first_title, "synthetic-revision"), "2026-12-30T03:10:00Z")
        ingest(db, synthetic_feed(revised_title, "synthetic-revision"), "2026-12-30T03:20:00Z")
        before_reason, before = semantic_evidence(db, "BTCUSDT", "2026-12-30T03:15:00Z")
        after_reason, after = semantic_evidence(db, "BTCUSDT", "2026-12-30T03:21:00Z")
        return {
            "case": "historical_version_isolation",
            "before_revision": {
                "reason": before_reason,
                "event_time": before[0]["event_time"],
                "event_time_text": before[0]["event_time_text"],
                "available_at": before[0]["available_at"],
                "version_id": before[0]["version_id"],
            },
            "after_revision": {
                "reason": after_reason,
                "event_time": after[0]["event_time"],
                "event_time_text": after[0]["event_time_text"],
                "available_at": after[0]["available_at"],
                "version_id": after[0]["version_id"],
            },
        }


def main() -> None:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)
        print(json.dumps({
            "fixture": {
                "license": "synthetic",
                "source": "inline example.test RSS",
                "external_calls": False,
            },
            "time_parse_cases": simple_cases(path),
            "observation_gate": observation_gate_case(path),
            "revision": revision_case(path),
        }, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
