"""Paper-only, deterministic entry and reduce-only checks. No network or strategy state."""

from dataclasses import dataclass
from decimal import ROUND_DOWN
from decimal import Decimal as D

from .market.models import Quote, SymbolRules, positive
from .strategy import LONG, SHORT

WALLET = D("80")
NOTIONAL_LIMIT = D("30")  # Single position, so symbol and portfolio limits coincide.
RISK = D("0.40")
DAY_LIMIT = D("1.20")
MAX_LOSS = D("4.00")
FEE = D("0.0005")
SLIPPAGE = D("0.0005")
CARRY = D("0.0005")
MAX_DRIFT = D("0.002")
MAX_SPREAD = D("0.001")
MIN_MARGIN_RESERVE = D("0.05")


@dataclass(frozen=True)
class Account:
    cash: D = WALLET
    daily_loss: D = D(0)
    streak: int = 0
    occupied: bool = False
    halted: bool = False


@dataclass(frozen=True)
class Plan:
    symbol: str
    side: str
    reference: D
    stop: D
    target: D
    leverage: int = 1


@dataclass(frozen=True)
class Verdict:
    reason: str
    quantity: D = D(0)
    estimated_loss: D = D(0)


def floor_grid(amount: D, step: D) -> D:
    return (amount / step).to_integral_value(rounding=ROUND_DOWN) * step


def assess(
    plan: Plan,
    account: Account,
    rules: SymbolRules,
    quote: Quote,
    *,
    actual: D | None = None,
    prices: tuple[D, ...] = (),
) -> Verdict:
    """Reserve conservatively at proposal. At execution verify every fill and total size again."""
    try:
        if (
            plan.symbol != rules.symbol
            or quote.symbol != plan.symbol
            or plan.side not in (LONG, SHORT)
        ):
            return Verdict("unknown_signal")
        if type(plan.leverage) is not int or plan.leverage != 1:
            return Verdict("leverage")
        if (
            type(account.streak) is not int
            or account.streak < 0
            or not account.daily_loss.is_finite()
            or account.daily_loss < 0
            or not account.cash.is_finite()
            or type(account.halted) is not bool
            or type(account.occupied) is not bool
        ):
            return Verdict("invalid_state")
        if account.halted:
            return Verdict("halted")
        if account.occupied:
            return Verdict("position_or_order_exists")
        if account.cash - RISK < WALLET - MAX_LOSS:
            return Verdict("loss_limit")
        if account.daily_loss + RISK > DAY_LIMIT or account.streak >= 3:
            return Verdict("daily_limit")
        if quote.next_funding_time_ms <= quote.observed_at_ms + 60_000:
            return Verdict("funding_window")
        rules.check_book(quote.book)
        bid, ask = quote.book.bids[0].price, quote.book.asks[0].price
        mark = quote.mark_price
        spread = (ask - bid) / bid
        if spread > MAX_SPREAD:
            return Verdict("wide_spread")
        if max(abs(mark / quote.index_price - 1), abs(mark / bid - 1), abs(mark / ask - 1)) > D(
            "0.005"
        ):
            return Verdict("basis")
        ref = plan.reference
        positive(ref, plan.stop, plan.target, *prices)
        if any(not rules.valid_price(x) for x in (ref, plan.stop, plan.target, *prices)):
            return Verdict("price_filter")
        if (actual is None) != (not prices):
            return Verdict("missing_fill_data")
        if any(
            not mark * rules.multiplier_down <= p <= mark * rules.multiplier_up
            for p in (ref, *prices)
        ):
            return Verdict("price_band")
        if any(abs(p / ref - 1) > MAX_DRIFT for p in prices):
            return Verdict("price_drift")
        sign = 1 if plan.side == LONG else -1
        if any(
            (p - plan.stop) * sign <= 0 or (plan.target - p) * sign <= 0
            for p in (ref, mark, *prices)
        ):
            return Verdict("invalid_protection")
        # Reserve for an adverse entry within the price collar, two fees, the exit
        # spread/impact, tick rounding and at least one funding allowance.
        upper = max(mark, ref * (1 + MAX_DRIFT))
        lower = min(mark, ref * (1 - MAX_DRIFT))
        exposure = min(NOTIONAL_LIMIT, account.cash * (1 - MIN_MARGIN_RESERVE))
        if exposure < rules.min_notional:
            return Verdict("below_notional")
        costs = FEE * D("2.02") + SLIPPAGE + spread + max(CARRY, abs(quote.funding_rate))
        unit_loss = abs(ref - plan.stop) + ref * MAX_DRIFT + upper * costs + rules.tick_size
        ceiling = floor_grid(
            min(exposure / upper, RISK / unit_loss, rules.max_market_qty), rules.market_step
        )
        qty = ceiling if actual is None else actual
        if not qty.is_finite() or qty <= 0 or qty % rules.market_step:
            return Verdict("quantity_filter")
        if qty > ceiling:
            return Verdict("size_increase")
        if qty < rules.min_market_qty or qty * lower < rules.min_notional:
            return Verdict("below_minimum")
        if qty * upper > exposure or qty * unit_loss > RISK:
            return Verdict("budget")
        return Verdict("allow", qty, qty * unit_loss)
    except (ArithmeticError, AttributeError, TypeError, ValueError):
        return Verdict("invalid_state")


def reduce_only(side: str, buy: bool, remaining: D, quantity: D, rules: SymbolRules) -> None:
    """No entry restrictions on reducing residual exposure, including dust after partials."""
    positive(remaining, quantity)
    if (
        side not in (LONG, SHORT)
        or type(buy) is not bool
        or buy != (side == SHORT)
        or quantity > min(remaining, rules.max_market_qty)
        or quantity % rules.market_step
    ):
        raise ValueError("invalid reduction")
