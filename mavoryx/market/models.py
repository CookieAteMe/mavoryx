"""Validated inputs for the USD-M paper market. All timestamps are UTC milliseconds."""

from dataclasses import dataclass
from decimal import Decimal as D
from itertools import pairwise

SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT")
BAR_MS = 900_000
PUBLIC = "binance_usdm_public"
SYNTHETIC = "synthetic"
MAX_AGE_MS = 10_000


def integer(value: int) -> int:
    if type(value) is not int or not 0 <= value < 2**63:
        raise ValueError("invalid nonnegative integer")
    return value


def positive(*values: D) -> None:
    if not all(isinstance(v, D) and v.is_finite() and 0 < v <= D("1e15") for v in values):
        raise ValueError("invalid market value")


def check_rate(value: D) -> None:
    if not isinstance(value, D) or not value.is_finite() or abs(value) >= 1:
        raise ValueError("invalid funding rate")


@dataclass(frozen=True)
class Candle:
    open_time_ms: int
    close_time_ms: int
    open: D
    high: D
    low: D
    close: D
    volume: D

    def __post_init__(self) -> None:
        if (
            integer(self.open_time_ms) % BAR_MS
            or integer(self.close_time_ms) != self.open_time_ms + BAR_MS - 1
        ):
            raise ValueError("invalid 15m interval")
        positive(self.open, self.high, self.low, self.close)
        if not self.volume.is_finite() or self.volume < 0:
            raise ValueError("invalid volume")
        if not self.low <= min(self.open, self.close) <= max(self.open, self.close) <= self.high:
            raise ValueError("inconsistent candle range")


@dataclass(frozen=True)
class Level:
    price: D
    quantity: D

    def __post_init__(self) -> None:
        positive(self.price, self.quantity)


@dataclass(frozen=True)
class OrderBook:
    bids: tuple[Level, ...]
    asks: tuple[Level, ...]
    observed_at_ms: int
    update_id: int

    def __post_init__(self) -> None:
        integer(self.observed_at_ms)
        integer(self.update_id)
        if not self.bids or not self.asks or self.bids[0].price >= self.asks[0].price:
            raise ValueError("empty or crossed order book")
        for levels in (self.asks, self.bids[::-1]):
            if any(a.price >= b.price for a, b in pairwise(levels)):
                raise ValueError("unordered or repeated book levels")


@dataclass(frozen=True)
class SymbolRules:
    symbol: str
    tick_size: D
    min_price: D
    max_price: D
    market_step: D
    min_market_qty: D
    max_market_qty: D
    min_notional: D
    multiplier_down: D
    multiplier_up: D

    def __post_init__(self) -> None:
        positive(
            self.tick_size,
            self.min_price,
            self.max_price,
            self.market_step,
            self.min_market_qty,
            self.max_market_qty,
            self.min_notional,
            self.multiplier_down,
            self.multiplier_up,
        )
        if (
            self.symbol not in SYMBOLS
            or self.min_market_qty > self.max_market_qty
            or self.min_price >= self.max_price
            or not self.multiplier_down < 1 < self.multiplier_up
            or self.min_market_qty % self.market_step
            or self.min_price % self.tick_size
        ):
            raise ValueError("inconsistent market filters")

    def valid_price(self, price: D) -> bool:
        return self.min_price <= price <= self.max_price and not price % self.tick_size

    def check_book(self, book: OrderBook) -> None:
        for level in book.bids + book.asks:
            if not self.valid_price(level.price) or level.quantity % self.market_step:
                raise ValueError("off-grid book level")


@dataclass(frozen=True)
class Quote:
    source: str
    symbol: str
    observed_at_ms: int
    mark_at_ms: int
    mark_price: D
    index_price: D
    funding_rate: D
    next_funding_time_ms: int
    book: OrderBook
    funding_schedule_ms: tuple[int, ...] = ()
    funding_schedule_complete: bool = False

    def __post_init__(self) -> None:
        if self.source not in (PUBLIC, SYNTHETIC) or self.symbol not in SYMBOLS:
            raise ValueError("unexpected market")
        positive(self.mark_price, self.index_price)
        check_rate(self.funding_rate)
        integer(self.next_funding_time_ms)
        integer(self.mark_at_ms)
        if type(self.funding_schedule_complete) is not bool or not isinstance(
            self.funding_schedule_ms, tuple
        ) or self.funding_schedule_complete and not self.funding_schedule_ms:
            raise ValueError("invalid funding schedule")
        for t in self.funding_schedule_ms:
            integer(t)
        if any(b <= a for a, b in pairwise(self.funding_schedule_ms)):
            raise ValueError("invalid funding schedule")
        if self.funding_schedule_complete and self.next_funding_time_ms not in self.funding_schedule_ms:
            raise ValueError("funding schedule omits next funding")
        self.check_time(self.observed_at_ms)

    def check_time(self, now_ms: int) -> None:
        integer(now_ms)
        if now_ms < self.observed_at_ms or any(
            not 0 <= self.observed_at_ms - t <= now_ms - t <= MAX_AGE_MS
            for t in (self.mark_at_ms, self.book.observed_at_ms)
        ):
            raise ValueError("stale or future quote")


@dataclass(frozen=True)
class MarketSnapshot:
    quote: Quote
    rules: SymbolRules
    candles: tuple[Candle, ...]
    last_price: D
    last_at_ms: int
    server_ms: int

    @property
    def boundary(self) -> int:
        return self.candles[-1].close_time_ms + 1

    def __post_init__(self) -> None:
        q = self.quote
        positive(self.last_price)
        if q.symbol != self.rules.symbol or not self.rules.valid_price(self.last_price):
            raise ValueError("wrong symbol or last price")
        if not 0 <= q.observed_at_ms - integer(self.last_at_ms) <= MAX_AGE_MS:
            raise ValueError("stale or future trade price")
        self.rules.check_book(q.book)
        if not self.candles or any(
            b.open_time_ms != a.close_time_ms + 1 for a, b in pairwise(self.candles)
        ):
            raise ValueError("missing or unordered candles")
        if (
            not self.boundary
            <= integer(self.server_ms)
            <= q.observed_at_ms
            < self.boundary + BAR_MS
        ):
            raise ValueError("unclosed or outdated window")
        if any(not self.rules.valid_price(c.close) for c in self.candles):
            raise ValueError("off-grid closing price")


@dataclass(frozen=True)
class Funding:
    symbol: str
    time_ms: int
    rate: D
    mark_price: D
    source: str = SYNTHETIC

    def __post_init__(self) -> None:
        if self.symbol not in SYMBOLS or self.source not in (PUBLIC, SYNTHETIC):
            raise ValueError("unexpected settlement symbol")
        integer(self.time_ms)
        check_rate(self.rate)
        positive(self.mark_price)
