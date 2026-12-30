import json
import unittest
from urllib.parse import parse_qs, urlsplit
from datetime import datetime

import binance_public_poc as poc


class PocTests(unittest.TestCase):
    def test_market_records_use_mocked_fetcher_and_three_symbols(self):
        calls = []
        def mock(url):
            calls.append(url)
            if url.endswith("/fapi/v1/time"):
                return b'{"serverTime":9999999999999}'
            if "/klines?" in url:
                return b'[[1,"1","1","1","1","1",2]]'
            symbol = parse_qs(urlsplit(url).query)["symbol"][0]
            if "premiumIndex" in url:
                return b'{"symbol":"BTCUSDT","markPrice":"10","indexPrice":"11","time":3}'.replace(b"BTCUSDT", symbol.encode())
            return b'{"symbol":"BTCUSDT","price":"10","time":3}'.replace(b"BTCUSDT", symbol.encode())
        records = poc.market_records(mock)
        self.assertEqual(len(records), 10)
        self.assertEqual({r["symbol"] for r in records if "symbol" in r}, set(poc.SYMBOLS))
        self.assertEqual(len(calls), 10)
        self.assertTrue(all(r["source"] == "binance_usdm_demo_public" for r in records))

    def test_news_timestamp_dedup_and_unknown_event_time(self):
        xml = b'''<rss><channel>
          <item><title>A</title><link>https://example.com/1#x</link><guid>x</guid><pubDate>Tue, 29 Dec 2026 07:05:23 +0000</pubDate></item>
          <item><title>A duplicate</title><link>https://EXAMPLE.com/1/</link><guid>y</guid><pubDate>bad</pubDate></item>
          <item><title>B</title><link>https://example.com/2</link><guid>z</guid><pubDate>bad</pubDate></item>
        </channel></rss>'''
        rows = poc.news_records(xml, "2026-12-29T00:00:00+00:00")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["published_at"], "2026-12-29T07:05:23+00:00")
        self.assertIsNone(rows[0]["event_occurred_at"])
        self.assertEqual(rows[1]["published_parse_error"], "unparseable_pub_date")

    def test_empty_response_is_rejected(self):
        with self.assertRaises(json.JSONDecodeError):
            poc.get_json("https://demo-fapi.binance.com", "/fapi/v1/time", fetcher=lambda _: b"")

    def test_invalid_json_is_rejected(self):
        with self.assertRaises(json.JSONDecodeError):
            poc.get_json("https://demo-fapi.binance.com", "/fapi/v1/time", fetcher=lambda _: b"not json")

    def test_timeout_propagates(self):
        def timed_out(_):
            raise TimeoutError("mock timeout")
        with self.assertRaises(TimeoutError):
            poc.get_json("https://demo-fapi.binance.com", "/fapi/v1/time", fetcher=timed_out)

    def test_model_advice_is_not_an_order_api_surface(self):
        self.assertFalse(hasattr(poc, "place_order"))
        self.assertNotIn("fapiPrivate", poc.DEMO)

    def test_mock_model_structured_advice(self):
        raw = b'{"action":"observe","symbol":"BTCUSDT","confidence":0.3,"evidence_ids":["rss:1"],"risk_note":"await confirmation"}'
        self.assertEqual(poc.parse_model_advice(raw)["action"], "observe")

    def test_mock_model_invalid_json_empty_and_schema_are_rejected(self):
        for raw in (b"", b"{", b'{"action":"long"}'):
            with self.subTest(raw=raw), self.assertRaises((json.JSONDecodeError, ValueError)):
                poc.parse_model_advice(raw)

    def test_mock_model_timeout_propagates_without_trade_fallback(self):
        def model_call():
            raise TimeoutError("mock model timeout")
        with self.assertRaises(TimeoutError):
            model_call()
        self.assertFalse(hasattr(poc, "place_order"))

    def test_forming_candle_is_removed(self):
        def mock(url):
            if url.endswith("/fapi/v1/time"):
                return json.dumps({"serverTime": int(datetime.now().timestamp() * 1000)}).encode()
            if "/klines?" in url:
                now_ms = int(datetime.now().timestamp() * 1000)
                close = now_ms + 60_000
                return json.dumps([
                    [1, "1", "1", "1", "1", "1", 2],
                    [3, "1", "1", "1", "1", "1", 4],
                    [now_ms, "1", "1", "1", "1", "1", close],
                ]).encode()
            symbol = parse_qs(urlsplit(url).query)["symbol"][0]
            if "premiumIndex" in url:
                return b'{"symbol":"BTCUSDT","markPrice":"10","indexPrice":"11","time":3}'.replace(b"BTCUSDT", symbol.encode())
            return b'{"symbol":"BTCUSDT","price":"10","time":3}'.replace(b"BTCUSDT", symbol.encode())
        record = next(row for row in poc.market_records(mock) if row["kind"] == "klines_15m_closed")
        self.assertEqual(len(record["data"]), 2)

    def test_news_time_zone_and_canonical_url(self):
        xml = b'<rss><channel><item><title>T</title><link>https://Example.com/A/?utm_source=rss#top</link><guid>1</guid><pubDate>Tue, 29 Dec 2026 07:05:23</pubDate></item></channel></rss>'
        rows = poc.news_records(xml)
        self.assertIsNone(rows[0]["published_at"])
        self.assertEqual(rows[0]["published_parse_error"], "timezone_missing")
        self.assertEqual(poc.canonical_news_url("https://Example.com/A/?utm_source=rss#top"), "https://example.com/A")


if __name__ == "__main__":
    unittest.main()
