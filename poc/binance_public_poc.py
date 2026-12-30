"""Public-only Binance USDⓈ-M Demo and RSS collection PoC.

No credentials, signed endpoints, or order methods are present by design.
"""
from __future__ import annotations

import email.utils
import hashlib
import json
import math
from pathlib import Path
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

DEMO = "https://demo-fapi.binance.com"
NEWS = "https://www.coindesk.com/arc/outboundfeeds/rss/"
SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch(url: str, timeout: float = 12.0) -> bytes:
    parsed = urlsplit(url)
    paths = {"/fapi/v1/time", "/fapi/v2/ticker/price", "/fapi/v1/premiumIndex", "/fapi/v1/klines"}
    if url != NEWS and (parsed.scheme != "https" or parsed.netloc != "demo-fapi.binance.com"
                        or parsed.path not in paths or parsed.fragment):
        raise ValueError("unapproved public route")
    request = urllib.request.Request(url, headers={"User-Agent": "futures-ecosystem-poc/0.1"})
    with urllib.request.build_opener(NoRedirect).open(request, timeout=timeout) as response:
        body = response.read(2_000_001)
        if len(body) > 2_000_000:
            raise ValueError("body exceeds PoC limit")
        return body


def get_json(base: str, path: str, params: dict[str, Any] | None = None,
             fetcher: Callable[[str], bytes] = fetch) -> Any:
    query = urllib.parse.urlencode(params or {})
    url = f"{base}{path}" + (f"?{query}" if query else "")
    return json.loads(fetcher(url))


def market_records(fetcher: Callable[[str], bytes] = fetch) -> list[dict[str, Any]]:
    records = []
    server_clock = get_json(DEMO, "/fapi/v1/time", fetcher=fetcher)
    server_time_ms = server_clock["serverTime"]
    records.append({"schema_version": 1, "source": "binance_usdm_demo_public",
                    "kind": "server_time", "retrieved_at": datetime.now(timezone.utc).isoformat(),
                    "source_time_ms": server_time_ms, "data": server_clock})
    for symbol in SYMBOLS:
        for endpoint, kind in (("/fapi/v2/ticker/price", "last_price"),
                               ("/fapi/v1/premiumIndex", "mark_index_funding")):
            data = get_json(DEMO, endpoint, {"symbol": symbol}, fetcher)
            if data.get("symbol") != symbol:
                raise ValueError("unexpected symbol")
            records.append({"schema_version": 1, "source": "binance_usdm_demo_public",
                            "kind": kind, "symbol": symbol, "retrieved_at": datetime.now(timezone.utc).isoformat(),
                            "source_time_ms": data.get("time"), "data": data})
        klines = get_json(DEMO, "/fapi/v1/klines",
                          {"symbol": symbol, "interval": "15m", "limit": 3}, fetcher)
        # Futures kline endpoints include the currently forming candle. Avoid
        # handing that incomplete candle to a closed-bar strategy/backtest.
        closed_klines = [row for row in klines if int(row[6]) < server_time_ms]
        if not closed_klines:
            raise ValueError("missing closed bar")
        records.append({"schema_version": 1, "source": "binance_usdm_demo_public",
                        "kind": "klines_15m_closed", "symbol": symbol, "retrieved_at": datetime.now(timezone.utc).isoformat(),
                        "source_time_ms": closed_klines[-1][6] if closed_klines else None,
                        "data": closed_klines})
    return records


def news_records(xml_bytes: bytes, fetched_at: str | None = None) -> list[dict[str, Any]]:
    retrieved = fetched_at or datetime.now(timezone.utc).isoformat()
    root = ET.fromstring(xml_bytes)
    seen: set[str] = set()
    result: list[dict[str, Any]] = []
    for item in root.findall("./channel/item"):
        title = (item.findtext("title") or "").strip()
        url = (item.findtext("link") or "").strip()
        guid = (item.findtext("guid") or url or title).strip()
        canonical = canonical_news_url(url) if url else ""
        keys = {"guid:" + guid}
        if canonical:
            keys.add("url:" + canonical)
        if not title or not keys.isdisjoint(seen):
            continue
        seen.update(keys)
        published = item.findtext("pubDate")
        try:
            parsed = email.utils.parsedate_to_datetime(published) if published else None
            if parsed is not None and parsed.utcoffset() is None:
                raise ValueError("pubDate is missing a timezone")
            published_at = parsed.astimezone(timezone.utc).isoformat() if parsed else None
            published_parse_error = None if published else "missing_pub_date"
        except (TypeError, ValueError, OverflowError) as error:
            published_at = None
            published_parse_error = "timezone_missing" if "timezone" in str(error).lower() else "unparseable_pub_date"
        result.append({"schema_version": 1, "source": "coindesk_rss",
                       "kind": "news", "title": title, "url": url, "guid": guid,
                       "published_at": published_at, "published_parse_error": published_parse_error,
                       "event_occurred_at": None, "event_time_status": "not_supplied_by_feed",
                       "retrieved_at": retrieved})
    return result


def canonical_news_url(url: str) -> str:
    parsed = urlsplit(url.strip())
    host = parsed.netloc.lower()
    path = parsed.path.rstrip("/") or "/"
    tracking = {"fbclid", "gclid", "ref", "source"}
    query_parts = [(key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True)
                   if not key.lower().startswith("utm_") and key.lower() not in tracking]
    return urlunsplit((parsed.scheme.lower(), host, path, urlencode(query_parts, doseq=True), ""))


def parse_model_advice(raw: bytes | str) -> dict[str, Any]:
    """Validate a mocked or future model response. This is not an execution API."""
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("duplicate JSON key")
        return obj

    if not isinstance(raw, (bytes, str)) or len(raw) > 4096:
        raise ValueError("invalid model payload")
    value = json.loads(raw, object_pairs_hook=unique)
    keys = {"action", "symbol", "confidence", "evidence_ids", "risk_note"}
    if not isinstance(value, dict) or set(value) != keys:
        raise ValueError("model response keys do not match advice schema")
    if not isinstance(value["action"], str) or value["action"] not in {"long", "short", "observe"}:
        raise ValueError("invalid action")
    if value["symbol"] not in SYMBOLS:
        raise ValueError("invalid symbol")
    if (isinstance(value["confidence"], bool) or not isinstance(value["confidence"], (int, float))
            or not 0 <= value["confidence"] <= 1 or not math.isfinite(value["confidence"])):
        raise ValueError("invalid confidence")
    if (not isinstance(value["evidence_ids"], list)
            or not 1 <= len(value["evidence_ids"]) <= 8
            or not all(isinstance(item, str) and 1 <= len(item.strip()) <= 100
                       for item in value["evidence_ids"])
            or len(set(value["evidence_ids"])) != len(value["evidence_ids"])):
        raise ValueError("invalid evidence_ids")
    if not isinstance(value["risk_note"], str) or not 1 <= len(value["risk_note"].strip()) <= 300:
        raise ValueError("invalid risk_note")
    return value


def main() -> None:
    market = market_records()
    run_id = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H%M%S%fZ")
    directory = Path(__file__).resolve().parent / "evidence"
    directory.mkdir(exist_ok=True)
    output = directory / f"{run_id}-public-snapshot.jsonl"
    news, error, digest = [], None, None
    try:
        buf = fetch(NEWS)
        received = datetime.now(timezone.utc).isoformat()
        digest = hashlib.sha256(buf).hexdigest()
        news = news_records(buf, received)
        if not news:
            error = {"type": "empty_feed"}
    except (OSError, ValueError, ET.ParseError) as exc:
        error = {"type": type(exc).__name__}
        if isinstance(exc, urllib.error.HTTPError):
            error["http_status"] = exc.code
        elif isinstance(exc, ET.ParseError):
            error["xml_error_code"] = exc.code
    with output.open("x", encoding="utf-8") as stream:
        for record in market + news:
            print(json.dumps(record, ensure_ascii=False, allow_nan=False), file=stream)
    summary = dict(status="partial" if error else "complete", credentialed=False,
                   orders_submitted=False, market_records=len(market), news_records=len(news),
                   news_feed_sha256=digest, news_error=error, output="poc/evidence/" + output.name)
    with (directory / f"{run_id}-summary.json").open("x", encoding="utf-8") as stream:
        json.dump(summary, stream, ensure_ascii=False, indent=2)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
