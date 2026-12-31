"""Public data contract tests. No sockets or account access."""

from dataclasses import replace
from decimal import Decimal as D
from io import BytesIO
from urllib.error import HTTPError

import pytest

from mavoryx.market import binance_public as api
from mavoryx.market.models import BAR_MS, SYMBOLS, Candle, Level, OrderBook

NOW = BAR_MS * 2_000_000 + 5000


def contract(symbol):
    lot = dict(minQty="0.01", maxQty="10", stepSize="0.01")
    return dict(
        symbol=symbol,
        status="TRADING",
        contractType="PERPETUAL",
        quoteAsset="USDT",
        marginAsset="USDT",
        filters=[
            dict(filterType="PRICE_FILTER", tickSize="0.01", minPrice="1", maxPrice="100000"),
            dict(filterType="LOT_SIZE", **lot),
            dict(filterType="MARKET_LOT_SIZE", **lot),
            dict(filterType="MIN_NOTIONAL", notional="5"),
            dict(filterType="PERCENT_PRICE", multiplierDown="0.97", multiplierUp="1.03"),
        ],
    )


@pytest.fixture
def feed(monkeypatch):
    rows = [
        [n * BAR_MS, "60", "61", "59", "60", "20", (n + 1) * BAR_MS - 1]
        for n in range(NOW // BAR_MS - 49, NOW // BAR_MS + 1)
    ]
    data = {
        api.INFO: {"symbols": [contract(s) for s in SYMBOLS]},
        api.TIME: {"serverTime": NOW},
        api.KLINES: rows,
        api.PRICE: {"price": "60", "time": NOW - 300},
        api.PREMIUM: dict(
            markPrice="60.2",
            indexPrice="60.1",
            lastFundingRate="-0.00001",
            nextFundingTime=NOW + 500000,
            time=NOW - 50,
        ),
        api.DEPTH: dict(T=NOW - 30, lastUpdateId=108, bids=[["60", "2"]], asks=[["60.01", "5"]]),
        api.FUNDING: [
            dict(symbol="BTCUSDT", fundingTime=NOW - 100, fundingRate="0.0002", markPrice="60")
        ],
    }

    def get(path, symbol=None, **kwargs):
        if path in (api.PRICE, api.PREMIUM):
            return {"symbol": symbol, **data[path]}
        return data[path]

    monkeypatch.setattr(api, "_request", get)
    monkeypatch.setattr(api, "millis", lambda: NOW)
    return data


def test_filtered_candles_and_actual_history(feed):
    snapshots = api.fetch_markets()
    assert tuple(s.quote.symbol for s in snapshots) == SYMBOLS
    assert all(len(s.candles) == 49 and s.boundary == NOW - 5000 for s in snapshots)
    assert snapshots[0].quote.funding_rate == D("-0.00001")
    assert not snapshots[0].quote.funding_schedule_complete
    assert api.fetch_funding("BTCUSDT", NOW - 100)[0].rate == D("0.0002")
    with pytest.raises(ValueError):
        api.fetch_funding("SOLUSDT", NOW - 100)


def test_public_quote_accepts_explicit_funding_schedule(feed):
    feed[api.PREMIUM]["fundingSchedule"] = [NOW + 1000, NOW + 500000, NOW + 14_401_000]
    snapshots = api.fetch_markets()
    assert snapshots[0].quote.funding_schedule_ms == (NOW + 1000, NOW + 500000, NOW + 14_401_000)
    assert snapshots[0].quote.funding_schedule_complete


def test_public_quote_rejects_malformed_funding_schedule(feed):
    feed[api.PREMIUM]["fundingSchedule"] = [NOW + 1000, NOW + 500]
    with pytest.raises(ValueError):
        api.fetch_markets()


@pytest.mark.parametrize(
    "change",
    [
        lambda f: f[api.TIME].update(serverTime=NOW + 60000),
        lambda f: f[api.KLINES][2].__setitem__(0, f[api.KLINES][1][0]),
        lambda f: f[api.KLINES][3].__setitem__(4, "NaN"),
        lambda f: f[api.INFO]["symbols"][1].update(status="BREAK"),
        lambda f: f[api.INFO]["symbols"][0]["filters"].pop(1),
        lambda f: f[api.INFO]["symbols"][0]["filters"][1].update(stepSize="0.001"),
        lambda f: f[api.INFO]["symbols"][0]["filters"].append({"filterType": "LOT_SIZE"}),
        lambda f: f[api.INFO]["symbols"][0]["filters"][0].update(tickSize="0"),
        lambda f: f[api.DEPTH].update(T=NOW - 11000),
        lambda f: f[api.DEPTH].update(asks=[["61.001", "1"]]),
        lambda f: f[api.PREMIUM].update(time=NOW + 10),
        lambda f: f[api.PREMIUM].update(markPrice="Infinity"),
        lambda f: f[api.PRICE].update(symbol="SOLUSDT"),
        lambda f: f[api.PRICE].update(time=NOW - 12000),
    ],
)
def test_incomplete_or_stale_scan_rejected(feed, change):
    change(feed)
    with pytest.raises((api.MarketDataError, ValueError, KeyError)):
        api.fetch_markets()


def test_bad_ohlc_and_book():
    bar = Candle(0, BAR_MS - 1, D("1"), D("2"), D("1"), D("2"), D("1"))
    with pytest.raises(ValueError):
        replace(bar, high=D("1.5"))
    bid, ask = Level(D("60"), D("2")), Level(D("61"), D("1"))
    for levels in [((ask,), (bid,)), ((bid, bid), (ask,)), ((), (ask,))]:
        with pytest.raises(ValueError):
            OrderBook(*levels, NOW, 1)


def test_public_only(monkeypatch):
    monkeypatch.setattr(api, "build_opener", lambda *args: pytest.fail("unexpected request"))
    for path in ["/fapi/v1/order", "/fapi/v3/account", api.TIME + "?a=b", "https://example.org"]:
        with pytest.raises(ValueError):
            api._request(path)
    with pytest.raises(ValueError):
        api._request(api.PRICE, "SOLUSDT&foo=1")
    assert api.NoRedirect().redirect_request(None) is None


def test_public_get_shape_and_retry_after(monkeypatch):
    class Transport:
        def open(self, request, timeout):
            assert timeout > 0 and request.get_method() == "GET"
            assert (
                request.full_url == "https://fapi.binance.com/fapi/v1/depth?symbol=BTCUSDT&limit=20"
            )
            assert list(request.headers) == ["User-agent"]
            raise HTTPError(request.full_url, 429, "error", {"Retry-After": "120"}, BytesIO())

    monkeypatch.setattr(api, "build_opener", lambda *args: Transport())
    with pytest.raises(api.MarketDataError, match="http_429") as info:
        api._request(api.DEPTH, "BTCUSDT")
    assert info.value.pause == 120


@pytest.mark.parametrize("bad", ["1_000", " 1", "1e100", "NaN", "+2", "Infinity", True, 123])
def test_unsafe_numeric_fields_are_rejected(bad):
    with pytest.raises(ValueError):
        api.number(bad)


def test_duplicate_response_keys_rejected():
    with pytest.raises(ValueError):
        api._unique_fields([("symbol", "ETHUSDT"), ("symbol", "SOLUSDT")])
