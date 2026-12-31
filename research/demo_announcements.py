"""Offline announcement-semantics demo using synthetic, explicitly labeled fixtures."""

from contextlib import closing
from datetime import UTC, datetime
import json
from pathlib import Path
import tempfile

from mavoryx.scenario import scan
from research.agent import recommend
from research.announcements import semantic_evidence
from research.news import connect, ingest

DECISION_AT = "2026-12-30T03:15:00Z"
DECISION_MS = int(datetime.fromisoformat(DECISION_AT.replace("Z", "+00:00")).timestamp() * 1000)
OBSERVED_AT = "2026-12-30T03:10:00Z"
COMPLETED_AT = "2026-12-30T03:14:59Z"


def synthetic_feed(title: str, guid: str) -> bytes:
    published = datetime(2026, 12, 30, 3, 5, tzinfo=UTC).strftime("%a, %d %b %Y %H:%M:%S GMT")
    return f'''<?xml version="1.0" encoding="utf-8"?>
    <rss version="2.0"><channel><item>
      <title>{title}</title>
      <link>https://example.test/{guid}</link>
      <guid>{guid}</guid>
      <pubDate>{published}</pubDate>
    </item></channel></rss>'''.encode()


def mock(raw: str) -> str:
    request = json.loads(raw)
    item = request["untrusted_news"][0]
    return json.dumps({
        "action": "long",
        "symbol": request["symbol"],
        "confidence": 0.8,
        "evidence_ids": [item["id"]],
        "risk_note": "synthetic offline fixture",
    })


def main() -> None:
    with tempfile.TemporaryDirectory() as folder:
        with closing(connect(Path(folder) / "observations.sqlite3")) as db:
            ingest(db, synthetic_feed("Binance will list Bitcoin (BTC)", "synthetic-listing"), OBSERVED_AT)
            reason, semantics = semantic_evidence(db, "BTCUSDT", DECISION_AT)
            btc = next(item for item in scan(boundary=DECISION_MS) if item.quote.symbol == "BTCUSDT")
            result = recommend(db, btc, DECISION_AT, model=mock, completed_at=COMPLETED_AT)
            print(json.dumps({
                "fixture": {
                    "license": "synthetic",
                    "source": "inline example.test RSS",
                    "external_calls": False,
                },
                "semantic_reason": reason,
                "semantic_evidence": semantics,
                "recommendation": result,
            }, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
