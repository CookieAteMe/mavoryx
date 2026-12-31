"""Fully offline Phase 2 research-agent demo with synthetic market data and a fixed Mock."""

from contextlib import closing
from datetime import UTC, datetime
import json
from pathlib import Path
import tempfile

from mavoryx.scenario import scan
from research.agent import recommend
from research.news import connect, ingest

DECISION_AT = "2026-12-30T03:15:00Z"
DECISION_MS = int(datetime.fromisoformat(DECISION_AT.replace("Z", "+00:00")).timestamp() * 1000)
OBSERVED_AT = "2026-12-30T03:10:00Z"
COMPLETED_AT = "2026-12-30T03:14:59Z"


def rss() -> bytes:
    published = datetime(2026, 12, 30, 3, 5, tzinfo=UTC).strftime("%a, %d %b %Y %H:%M:%S GMT")
    return f"""<?xml version="1.0" encoding="utf-8"?>
    <rss version="2.0"><channel><item>
      <title>Binance will list Bitcoin (BTC)</title>
      <link>https://example.test/btc-update</link>
      <guid>offline-phase2-btc</guid>
      <pubDate>{published}</pubDate>
    </item></channel></rss>""".encode()


def mock(raw: str) -> str:
    request = json.loads(raw)
    return json.dumps(
        {
            "action": "long",
            "symbol": request["symbol"],
            "confidence": 0.8,
            "evidence_ids": [request["untrusted_news"][0]["id"]],
            "risk_note": "fixed offline mock agrees with the technical baseline",
        }
    )


def timeout(_: str) -> str:
    raise TimeoutError("offline timeout fixture")


def main() -> None:
    with tempfile.TemporaryDirectory() as folder:
        with closing(connect(Path(folder) / "observations.sqlite3")) as db:
            ingest(db, rss(), OBSERVED_AT)
            btc = next(item for item in scan(boundary=DECISION_MS) if item.quote.symbol == "BTCUSDT")
            valid = recommend(db, btc, DECISION_AT, model=mock, completed_at=COMPLETED_AT)
            failed = recommend(db, btc, DECISION_AT, model=timeout, completed_at=COMPLETED_AT)
            print(
                json.dumps(
                    {
                        "mode": "offline_mock",
                        "provider_called": False,
                        "orders_submitted": False,
                        "valid": valid,
                        "timeout": failed,
                    },
                    indent=2,
                    ensure_ascii=False,
                )
            )


if __name__ == "__main__":
    main()
