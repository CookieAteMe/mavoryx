"""Pure, simulation-only sizing. Nothing here can place orders or fetch account data."""
from dataclasses import dataclass
from decimal import Decimal as D, ROUND_DOWN, ROUND_HALF_UP
from hashlib import sha256
import json

from research.history import ROOT, SYMBOLS

WALLET = D('80')
STAKE = D('30')
RISK = D('0.40')
DAY_LIMIT = D('1.20')
STOP = D('0.01')
COST = D('0.001')  # one side: assumed 5 bp fee plus 5 bp friction
CARRY = D('0.0005')  # sizing allowance, not a cap on realized funding
PAIRS = {s: s[:-4] + '/USDT:USDT' for s in SYMBOLS}
SNAPSHOT = ROOT / 'poc/evidence/2026-12-30-public-rules.json'


@dataclass(frozen=True)
class Rule:
    tick: D
    price_min: D
    price_max: D
    step: D
    minimum: D
    maximum: D
    floor: D


SNAPSHOT_SHA256 = '7a7311456a549c86cfef077a7572165f1834210b2410dda01b1790e0e53dcd71'


def rules(path=SNAPSHOT):
    raw = path.read_bytes()
    if path == SNAPSHOT and sha256(raw).hexdigest() != SNAPSHOT_SHA256:
        raise ValueError('public rules changed since protocol freeze')
    [record] = [x for x in json.loads(raw)['results']
                if x['environment'] == 'live_public' and x['path'] == '/fapi/v1/exchangeInfo'
                and x['http_status'] == 200 and x['authenticated'] is False]
    result = {}
    for entry in record['sample']['symbols']:
        pair = PAIRS[entry['symbol']]
        if entry['status'] != 'TRADING' or pair in result:
            raise ValueError('invalid market snapshot')
        by_type = {x['filterType']: x for x in entry['filters']}
        if len(by_type) != len(entry['filters']):
            raise ValueError('duplicate market filter')
        p, lot, market = (by_type[k] for k in ('PRICE_FILTER', 'LOT_SIZE', 'MARKET_LOT_SIZE'))
        if D(lot['stepSize']) != D(market['stepSize']):
            raise ValueError('review divergent quantity steps')
        rule = Rule(D(p['tickSize']), D(p['minPrice']), D(p['maxPrice']),
                    D(lot['stepSize']), max(D(x['minQty']) for x in (lot, market)),
                    min(D(x['maxQty']) for x in (lot, market)),
                    D(by_type['MIN_NOTIONAL']['notional']))
        if (not all(v.is_finite() and v > 0 for v in vars(rule).values())
                or rule.minimum > rule.maximum or rule.price_min > rule.price_max):
            raise ValueError('invalid rule bounds')
        result[pair] = rule
    if set(result) != set(PAIRS.values()):
        raise ValueError('incomplete market snapshot')
    return result


@dataclass(frozen=True)
class Decision:
    reason: str
    quantity: D = D(0)
    stake: D = D(0)
    estimated_loss: D = D(0)


def snap_price(price, tick):
    """Nearest legal price tick under a frozen exchange-rule scenario."""
    px, step = D(str(price)), D(str(tick))
    if not px.is_finite() or px <= 0 or not step.is_finite() or step <= 0:
        raise ValueError('invalid price or tick')
    return (px / step).to_integral_value(rounding=ROUND_HALF_UP) * step


def assess(pair, side, price, free, losses, streak, positions, leverage, fee, markets,
           *, min_stake=0, actual=None):
    """Both order proposal and final framework quantity must pass. No upward rounding."""
    try:
        if pair not in PAIRS.values() or side not in ('long', 'short'):
            return Decision('unknown_signal')
        rule = markets[pair]
        px, cash, used, lev, friction, lower = (
            D(str(v)) for v in (price, free, losses, leverage, fee, min_stake))
        if not all(x.is_finite() and x >= 0 for x in (px, cash, used, lev, friction, lower)):
            return Decision('invalid_number')
        if not all(type(x) is int and x >= 0 for x in (streak, positions)):
            return Decision('invalid_state')
        if lev != 1 or positions or friction not in (COST, COST * 2):
            return Decision('exposure_or_cost')
        if streak >= 3 or used + RISK > DAY_LIMIT:
            return Decision('daily_brake')
        if not rule.price_min <= px <= rule.price_max or not rule.tick > 0:
            return Decision('price_range')
        if px % rule.tick:
            return Decision('off_price_tick')
        loss_fraction = STOP + friction * D('2.02') + CARRY + rule.tick / px
        budget = min(STAKE, cash * D('0.95'), RISK / loss_fraction)
        if budget < rule.floor:
            return Decision('below_notional')
        if budget < lower:
            return Decision('framework_minimum')
        qty = (budget / px / rule.step).to_integral_value(rounding=ROUND_DOWN) * rule.step
        if actual is not None:
            received = D(str(actual))
            if not received.is_finite() or received <= 0 or received % rule.step:
                return Decision('off_grid')
            if received > qty:
                return Decision('size_increase')
            qty = received
        notional = qty * px
        risk = notional * loss_fraction
        if not rule.minimum <= qty <= rule.maximum or notional < rule.floor:
            return Decision('below_min_or_over_max')
        if notional < lower:
            return Decision('framework_minimum')
        if risk > RISK or notional > budget:
            return Decision('budget')
        return Decision('allow', qty, notional, risk)
    except (KeyError, ArithmeticError, ValueError, TypeError, AttributeError):
        return Decision('invalid_state')
