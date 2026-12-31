"""Local, finite-liquidity simulation. No network operations or persistent state."""

from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR
from decimal import Decimal as D

from .market.models import OrderBook, SymbolRules, positive
from .risk import FEE, SLIPPAGE, floor_grid

PARTICIPATION = D("0.25")


@dataclass(frozen=True)
class Fill:
    quantity: D
    book_price: D
    price: D
    fee: D


@dataclass(frozen=True)
class Match:
    fills: tuple[Fill, ...]

    @property
    def quantity(self) -> D:
        return sum((f.quantity for f in self.fills), D(0))

    @property
    def value(self) -> D:
        return sum((f.quantity * f.price for f in self.fills), D(0))

    @property
    def fee(self) -> D:
        return sum((f.fee for f in self.fills), D(0))


def preview(book: OrderBook, rules: SymbolRules, buy: bool, requested: D) -> Match:
    """Quote an immediate-or-cancel sweep. The caller must authorize the final fills."""
    positive(requested)
    rules.check_book(book)
    if type(buy) is not bool or requested % rules.market_step or requested > rules.max_market_qty:
        raise ValueError("invalid requested size or side")
    remaining, fills = requested, []
    rounding = ROUND_CEILING if buy else ROUND_FLOOR
    multiplier = 1 + SLIPPAGE if buy else 1 - SLIPPAGE
    for level in book.asks if buy else book.bids:
        available = floor_grid(level.quantity * PARTICIPATION, rules.market_step)
        quantity = min(remaining, available)
        if not quantity:
            continue
        price = (level.price * multiplier / rules.tick_size).to_integral_value(rounding=rounding)
        price *= rules.tick_size
        if not rules.valid_price(price):
            break
        fills.append(Fill(quantity, level.price, price, price * quantity * FEE))
        remaining -= quantity
        if not remaining:
            break
    return Match(tuple(fills))
