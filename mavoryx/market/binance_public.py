"""Only public, unsigned GETs to USD-M. No URL, credentials or redirect handling from callers."""

import errno
import json
import re
import socket
import ssl
import time
from decimal import Decimal as D
from http.client import HTTPException, IncompleteRead, InvalidURL
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .models import (
    BAR_MS,
    PUBLIC,
    SYMBOLS,
    Candle,
    Funding,
    Level,
    MarketSnapshot,
    OrderBook,
    Quote,
    SymbolRules,
    integer,
)

HOST = "fapi.binance.com"
TIME = "/fapi/v1/time"
INFO = "/fapi/v1/exchangeInfo"
KLINES = "/fapi/v1/klines"
PRICE = "/fapi/v2/ticker/price"
PREMIUM = "/fapi/v1/premiumIndex"
DEPTH = "/fapi/v1/depth"
FUNDING = "/fapi/v1/fundingRate"
MAX_BODY = 4_000_000
TIMEOUT_SECONDS = 6
RETRYABLE = frozenset({"timeout", "dns_temporary", "connection_reset", "incomplete_response"})
RESTRICTED = {401, 403, 407, 418, 429, 451}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class MarketDataError(RuntimeError):
    """Sanitized network failure, possibly with a mandatory pause."""

    def __init__(self, reason: str, pause: int = 0, *, endpoint: str = ""):
        super().__init__(reason)
        self.pause = pause
        self.endpoint = endpoint


def _network_error(exc, path: str, via_proxy: bool) -> MarketDataError:
    """Keep stable codes only. Exception text can contain proxy credentials or response data."""
    cause = exc.reason if isinstance(exc, URLError) else exc
    if isinstance(cause, ssl.SSLCertVerificationError):
        reason = "tls_certificate"
    elif isinstance(cause, ssl.SSLError):
        reason = "tls_handshake"
    elif isinstance(cause, socket.gaierror):
        reason = "dns_temporary" if cause.errno == socket.EAI_AGAIN else "dns_failure"
    elif isinstance(cause, TimeoutError):
        reason = "timeout"
    elif isinstance(cause, ConnectionRefusedError):
        reason = "proxy_refused" if via_proxy else "connection_refused"
    elif isinstance(cause, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
        reason = "connection_reset"
    elif isinstance(cause, IncompleteRead):
        reason = "incomplete_response"
    elif isinstance(cause, InvalidURL):
        reason = "proxy_config"
    elif isinstance(cause, OSError) and cause.errno in (errno.ENETUNREACH, errno.EHOSTUNREACH):
        reason = "network_unreachable"
    elif isinstance(cause, OSError) and (match := re.match(
        r"Tunnel connection failed: ([1-5][0-9]{2})\b", str(cause)
    )):
        code = int(match[1])
        return MarketDataError(f"proxy_http_{code}", 60 if code in RESTRICTED else 0, endpoint=path)
    else:
        reason = "network_error"
    return MarketDataError(reason, endpoint=path)


def millis() -> int:
    return time.time_ns() // 1_000_000


def _unique_fields(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("duplicate market field")
    return data


def _request(path: str, symbol: str | None = None, *, start_ms: int | None = None):
    if path not in (TIME, INFO, KLINES, PRICE, PREMIUM, DEPTH, FUNDING):
        raise ValueError("not a public market endpoint")
    if path in (TIME, INFO):
        if symbol is not None:
            raise ValueError("unexpected symbol")
        params = {}
    else:
        if symbol not in SYMBOLS:
            raise ValueError("unsupported symbol")
        params = {"symbol": symbol}
    if path == KLINES:
        params.update(interval="15m", limit=100)
    if path == DEPTH:
        params.update(limit=20)
    if path == FUNDING:
        params.update(startTime=integer(start_ms), limit=100)
    elif start_ms is not None:
        raise ValueError("unexpected time parameter")
    target = path + ("?" + urlencode(params) if params else "")
    request = Request(
        f"https://{HOST}{target}", headers={"User-Agent": "Mavoryx public-market-research"}
    )
    try:
        with build_opener(NoRedirect).open(request, timeout=TIMEOUT_SECONDS) as response:
            if response.status != 200 or response.geturl() != request.full_url:
                raise MarketDataError("unexpected_public_response", endpoint=path)
            raw = response.read(MAX_BODY + 1)
    except HTTPError as exc:
        exc.close()
        delay = (exc.headers or {}).get("Retry-After", "").strip()
        pause = int(delay) if delay.isdecimal() and len(delay) < 10 else 0
        if exc.code in RESTRICTED:
            pause = max(pause, 60)
        raise MarketDataError(f"http_{exc.code}", pause, endpoint=path) from None
    except (HTTPException, OSError) as exc:
        raise _network_error(exc, path, request.host != HOST) from None
    except ValueError:
        raise MarketDataError("proxy_config", endpoint=path) from None
    if len(raw) > MAX_BODY:
        raise MarketDataError("body_too_large", endpoint=path)
    try:
        return json.loads(raw, object_pairs_hook=_unique_fields)
    except (ValueError, RecursionError):
        raise MarketDataError("invalid_public_json", endpoint=path) from None


def number(raw: str) -> D:
    if (
        not isinstance(raw, str)
        or len(raw) > 40
        or not re.fullmatch(r"-?[0-9]+(?:[.][0-9]+)?", raw)
    ):
        raise ValueError("expected decimal string")
    value = D(raw)
    if not value.is_finite() or abs(value.as_tuple().exponent) > 20:
        raise ValueError("invalid decimal")
    return value


def parse_rules(info: dict, symbol: str) -> SymbolRules:
    [item] = [v for v in info["symbols"] if v["symbol"] == symbol]
    if (
        item["status"] != "TRADING"
        or item["contractType"] != "PERPETUAL"
        or item["marginAsset"] != "USDT"
        or item["quoteAsset"] != "USDT"
    ):
        raise ValueError("unsupported contract")
    filters = {v["filterType"]: v for v in item["filters"]}
    if len(filters) != len(item["filters"]):
        raise ValueError("duplicate filters")
    price, lot, market = (filters[k] for k in ("PRICE_FILTER", "LOT_SIZE", "MARKET_LOT_SIZE"))
    if number(lot["stepSize"]) != number(market["stepSize"]):
        raise ValueError("review divergent lot grids")
    band = filters["PERCENT_PRICE"]
    return SymbolRules(
        symbol,
        number(price["tickSize"]),
        number(price["minPrice"]),
        number(price["maxPrice"]),
        number(market["stepSize"]),
        max(number(row["minQty"]) for row in (lot, market)),
        min(number(row["maxQty"]) for row in (lot, market)),
        number(filters["MIN_NOTIONAL"]["notional"]),
        number(band["multiplierDown"]),
        number(band["multiplierUp"]),
    )


def clock() -> int:
    start = millis()
    server = integer(_request(TIME)["serverTime"])
    end = millis()
    if end - start > 4000 or not start - 1000 <= server <= end + 1000:
        raise MarketDataError("clock_skew", endpoint=TIME)
    return server


def fetch_rules() -> dict[str, SymbolRules]:
    info = _request(INFO)
    return {symbol: parse_rules(info, symbol) for symbol in SYMBOLS}


def fetch_quote(symbol: str) -> Quote:
    mark = _request(PREMIUM, symbol)
    if mark["symbol"] != symbol:
        raise ValueError("wrong mark symbol")
    depth = _request(DEPTH, symbol)
    if depth.get("symbol", symbol) != symbol:
        raise ValueError("wrong depth symbol")
    schedule = mark.get("fundingSchedule")
    if schedule is None:
        schedule, schedule_complete = (), False
    elif isinstance(schedule, list):
        schedule, schedule_complete = tuple(schedule), True
    else:
        raise ValueError("invalid funding schedule")

    def levels(key):
        return tuple(Level(number(p), number(q)) for p, q in depth[key])

    return Quote(
        PUBLIC,
        symbol,
        millis(),
        mark["time"],
        number(mark["markPrice"]),
        number(mark["indexPrice"]),
        number(mark["lastFundingRate"]),
        mark["nextFundingTime"],
        OrderBook(levels("bids"), levels("asks"), depth["T"], depth["lastUpdateId"]),
        schedule,
        schedule_complete,
    )


def fetch_markets() -> tuple[MarketSnapshot, ...]:
    """A single complete universe. Never combine a partial scan with old snapshots."""
    rules = fetch_rules()
    server = clock()
    windows = {}
    for symbol in SYMBOLS:
        rows = _request(KLINES, symbol)
        candles = tuple(
            Candle(row[0], row[6], *map(number, row[1:6]))
            for row in rows
            if integer(row[6]) < server
        )
        if len(candles) < 49 or server - candles[-1].close_time_ms > BAR_MS:
            raise ValueError("insufficient or stale candle history")
        windows[symbol] = candles
    snapshots = []
    for symbol in SYMBOLS:
        ticker = _request(PRICE, symbol)
        if ticker["symbol"] != symbol:
            raise ValueError("wrong trade symbol")
        snapshots.append(
            MarketSnapshot(
                fetch_quote(symbol),
                rules[symbol],
                windows[symbol],
                number(ticker["price"]),
                ticker["time"],
                server,
            )
        )
    return tuple(snapshots)


def fetch_funding(symbol: str, start_ms: int) -> tuple[Funding, ...]:
    rows = _request(FUNDING, symbol, start_ms=start_ms)
    if not isinstance(rows, list) or len(rows) >= 100:
        raise ValueError("invalid or truncated settlement history")
    history = tuple(
        Funding(
            row["symbol"],
            row["fundingTime"],
            number(row["fundingRate"]),
            number(row["markPrice"]),
            PUBLIC,
        )
        for row in rows
    )
    if any(item.symbol != symbol or not start_ms <= item.time_ms <= millis() for item in history):
        raise ValueError("settlement outside request")
    return history
