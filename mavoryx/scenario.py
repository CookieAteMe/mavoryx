"""Explicitly synthetic fixtures for the offline CLI and tests. No Binance observations."""

from decimal import Decimal as D

from .market.models import (
    BAR_MS,
    SYMBOLS,
    SYNTHETIC,
    Candle,
    Level,
    MarketSnapshot,
    OrderBook,
    Quote,
    SymbolRules,
)

START = 1_800_000 * BAR_MS
PRICES = {"BTCUSDT": D("50000"), "ETHUSDT": D("1500"), "SOLUSDT": D("60")}


def rules(symbol: str) -> SymbolRules:
    step = D("0.01") if symbol == "SOLUSDT" else D("0.001")
    tick = D("0.1") if symbol == "BTCUSDT" else D("0.01")
    minimum = {"BTCUSDT": "50", "ETHUSDT": "20", "SOLUSDT": "5"}[symbol]
    return SymbolRules(
        symbol, tick, tick, D("1000000"), step, step, D("100"), D(minimum), D("0.97"), D("1.03")
    )


def quote(
    at: int,
    price: str,
    *,
    symbol="SOLUSDT",
    size="5",
    due=None,
    funding_schedule=None,
    funding_schedule_complete=None,
) -> Quote:
    mid, tick = D(price), rules(symbol).tick_size
    book = OrderBook((Level(mid - tick, D(size)),), (Level(mid + tick, D(size)),), at, at)
    next_due = due if due is not None else START + 28_800_000
    schedule = (
        tuple(funding_schedule)
        if funding_schedule is not None
        else ((due,) if due is not None else ())
    )
    complete = (
        funding_schedule_complete if funding_schedule_complete is not None else due is not None
    )
    return Quote(
        SYNTHETIC,
        symbol,
        at,
        at,
        mid,
        mid,
        D("0.0001"),
        next_due,
        book,
        schedule,
        complete,
    )


def scan(boundary=START, *, up=True, active=("BTCUSDT", "SOLUSDT"), due=None):
    result = []
    for symbol in SYMBOLS:
        base = PRICES[symbol]
        final = base * (D("1.01") if up else D("0.99")) if symbol in active else base
        candles = []
        for n in range(99, 0, -1):
            t = boundary - n * BAR_MS
            close = final if n == 1 else base
            candles.append(
                Candle(t, t + BAR_MS - 1, base, max(base, close), min(base, close), close, D("100"))
            )
        q = quote(boundary + 1000, str(final), symbol=symbol, due=due)
        result.append(
            MarketSnapshot(q, rules(symbol), tuple(candles), final, boundary + 1000, boundary)
        )
    return tuple(result)
