from dataclasses import replace
from decimal import Decimal as D

import pytest

from mavoryx.execution import preview
from mavoryx.market.models import Level
from mavoryx.risk import RISK, Account, Plan, assess, reduce_only
from mavoryx.scenario import scan
from mavoryx.strategy import FLAT, LONG, SHORT, Strategy, analyze, bracket


def case(up=True):
    m = scan(up=up)[-1]
    side = LONG if up else SHORT
    price = (m.quote.book.asks if up else m.quote.book.bids)[0].price
    return m, Plan(
        m.quote.symbol, side, price, *bracket(price, m.rules.tick_size, side, Strategy())
    )


@pytest.mark.parametrize(
    "up, side, reason", [(True, LONG, "cross_up"), (False, SHORT, "cross_down")]
)
def test_equal_previous_sma_then_cross(up, side, reason):
    market, plan = case(up)
    signal = analyze(market)
    assert (signal.side, signal.reason) == (side, reason)
    assert signal.fast_sma == sum(c.close for c in market.candles[-12:]) / 12
    assert analyze(market, Strategy(separation=D("0.01"))).side == FLAT
    assert analyze(scan()[1]).regime == "RANGE"
    last = replace(market.candles[-1], volume=D("0"))
    assert analyze(replace(market, candles=(*market.candles[:-1], last))).reason == "no_volume"
    verdict = assess(plan, Account(), market.rules, market.quote)
    assert 0 < verdict.estimated_loss <= RISK
    assert verdict.quantity * plan.reference <= 30
    assert verdict.quantity % market.rules.market_step == 0
    assert market.rules.valid_price(plan.stop) and market.rules.valid_price(plan.target)


def test_deny_unknown_or_changed_inputs():
    market, plan = case()
    q, rules = market.quote, market.rules
    for change, reason in [
        ({"leverage": True}, "leverage"),
        ({"leverage": 2}, "leverage"),
        ({"side": "buy"}, "unknown_signal"),
        ({"symbol": "BTCUSDT"}, "unknown_signal"),
        ({"target": plan.stop}, "invalid_protection"),
        ({"stop": plan.reference}, "invalid_protection"),
        ({"stop": D("52.001")}, "price_filter"),
        ({"reference": D("NaN")}, "invalid_state"),
    ]:
        assert assess(replace(plan, **change), Account(), rules, q).reason == reason
    for change, reason in [
        ({"cash": D("76.39")}, "loss_limit"),
        ({"occupied": True}, "position_or_order_exists"),
        ({"daily_loss": D("0.800001")}, "daily_limit"),
        ({"streak": 3}, "daily_limit"),
        ({"halted": True}, "halted"),
        ({"cash": D("NaN")}, "invalid_state"),
        ({"occupied": 0}, "invalid_state"),
    ]:
        assert assess(plan, Account(**change), rules, q).reason == reason
    eligible = Account(cash=D("76.40"), daily_loss=D("0.80"), streak=2)
    size = assess(plan, eligible, rules, q).quantity
    assert size > 0
    for qty, price, reason in [
        (size + rules.market_step, plan.reference, "size_increase"),
        (D("0.011"), plan.reference, "quantity_filter"),
        (D("0.01"), plan.reference, "below_minimum"),
        (size, D("61.00"), "price_drift"),
    ]:
        assert assess(plan, eligible, rules, q, actual=qty, prices=(price,)).reason == reason
    assert assess(plan, eligible, rules, q, actual=size).reason == "missing_fill_data"
    assert (
        assess(plan, eligible, rules, replace(q, next_funding_time_ms=q.observed_at_ms)).reason
        == "funding_window"
    )
    assert assess(plan, eligible, rules, replace(q, index_price=D("58"))).reason == "basis"
    assert (
        assess(plan, eligible, rules, replace(q, funding_rate=D("0.1"))).reason == "below_minimum"
    )


def test_btc_not_rounded_up_to_exchange_minimum():
    market = scan()[0]
    plan = Plan("BTCUSDT", LONG, D("50500.10"), D("50000"), D("51500"))
    assert assess(plan, Account(), market.rules, market.quote).reason == "below_notional"


def test_sweep_uses_only_visible_capacity_and_adverse_ticks():
    m, _ = case()
    asks = (Level(D("60.61"), D(".12")), Level(D("60.63"), D(".13")))
    book = replace(m.quote.book, asks=asks)
    match = preview(book, m.rules, True, D(".40"))
    assert [x.quantity for x in match.fills] == [D(".03"), D(".03")]
    assert [x.price for x in match.fills] == [D("60.65"), D("60.67")]
    assert match.fee == match.value * D(".0005")
    sell = preview(book, m.rules, False, D(".40"))
    assert sell.fills[0].price < sell.fills[0].book_price
    reduce_only(LONG, False, D(".40"), D(".01"), m.rules)
    for buy, qty in [(True, ".01"), (False, ".41"), (False, ".011")]:
        with pytest.raises(ValueError):
            reduce_only(LONG, buy, D(".40"), D(qty), m.rules)
