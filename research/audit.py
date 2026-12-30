"""Cross-check signals, executed orders, risk, funding and costs without engine functions."""
from bisect import bisect_left, bisect_right
from collections import Counter
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D, ROUND_CEILING, ROUND_FLOOR
from math import isfinite

from research.risk import PAIRS, RISK, STAKE, STOP as PRICE_STOP, WALLET, assess, rules

START = '2025-01-01'
STOP = '2026-06-01'


def epoch(day):
    return int(datetime.fromisoformat(day).replace(tzinfo=UTC).timestamp())


def audit_signals(events, ledger, candles, strategy):
    """Recompute every cross with Python integer prefix sums, including rejected signals."""
    expected, crossings = set(), set()
    if strategy not in ('Flat', 'Trend', 'Delayed'):
        raise ValueError('unknown experiment')
    lag = int(strategy == 'Delayed')
    start, stop = epoch(START), epoch(STOP)
    if strategy != 'Flat':
        for pair, df in candles.items():
            tick = rules()[pair].tick
            sums = [0]
            previous = None
            for date, close, volume in zip(df.date, df.close, df.volume, strict=True):
                value = D(str(close)) / tick
                if value != int(value):
                    raise RuntimeError('signal input outside tick grid')
                sums.append(sums[-1] + int(value))
                if len(sums) < 49:
                    continue
                diff = 4 * (sums[-1] - sums[-13]) - (sums[-1] - sums[-49])
                if previous is not None and (diff > 0 >= previous or diff < 0 <= previous):
                    signal_time = int(date.timestamp()) + 900 * (1 + lag)
                    key = (signal_time, pair, 'long' if diff > 0 else 'short')
                    if start < signal_time <= stop:
                        crossings.add(key)
                        if volume > 0:
                            expected.add(key)
                previous = diff
    recorded = {k for k in events if start < k[0] <= stop}
    if recorded != expected:
        raise RuntimeError(f'signal timeline differs: {sorted(recorded ^ expected)[:3]}')
    for row in ledger:
        a = int(datetime.fromisoformat(row['entry']).timestamp())
        b = int(datetime.fromisoformat(row['exit']).timestamp())
        key = a, row['pair'], row['side']
        if key not in expected or events[key] != 'allow':
            raise RuntimeError('fill without closed-bar cross')
        opposite = 'short' if row['side'] == 'long' else 'long'
        if row['exit_reason'] == 'exit_signal' and (b, row['pair'], opposite) not in crossings:
            raise RuntimeError('exit without reverse cross')


def settlement_table(marks, rates):
    prices = {}
    for dt, price in zip(marks.date, marks.open, strict=True):
        t = int(dt.timestamp())
        px = D(str(price))
        if (dt.utcoffset() != timedelta(0) or dt.microsecond or t % 3600
                or t in prices or not px.is_finite() or px <= 0):
            raise ValueError('invalid settlement mark')
        prices[t] = px
    times, amounts = [], []
    for raw, value in zip(rates.calc_ms, rates.funding_rate, strict=True):
        t = int(raw) // 1000
        rate = D(str(value))
        if t not in prices or (times and t <= times[-1]) or not rate.is_finite() or abs(rate) > 1:
            raise ValueError('invalid settlement data')
        times.append(t)
        amounts.append(prices[t] * rate)
    if not times:
        raise ValueError('missing settlement data')
    return times, amounts


def order_prices(row, a, b):
    orders = row.get('orders')
    if not isinstance(orders, list) or len(orders) != 2:
        raise RuntimeError('missing entry/exit order ledger')
    sides = ('sell', 'buy') if row['side'] == 'short' else ('buy', 'sell')
    prices = []
    for order, side, time, entry in zip(orders, sides, (a, b), (True, False), strict=True):
        if (order.get('ft_is_entry') is not entry or order.get('ft_order_side') != side
                or order.get('order_filled_timestamp') != time * 1000
                or order.get('amount') != row['amount']):
            raise RuntimeError('entry/exit order ledger mismatch')
        price = D(str(order['safe_price']))
        if not price.is_finite() or price <= 0:
            raise RuntimeError('invalid execution price')
        prices.append(price)
    return prices


def candle_index(source, when):
    i = int((when - source.date.iloc[0]).total_seconds()) // 900
    if not 0 <= i < len(source) or source.date.iloc[i] != when:
        raise RuntimeError('timestamp does not match source candle')
    return i


def check_prices(row, source, tick, entry, exit_at, op, cl):
    i, j = candle_index(source, entry), candle_index(source, exit_at)
    if op % tick or op != D(str(row['open_rate'])) or op != D(str(source.open.iloc[i])):
        raise RuntimeError('entry price mismatch')
    low, high, opening = (D(str(col.iloc[j])) for col in (source.low, source.high, source.open))
    if cl % tick or cl != D(str(row['close_rate'])) or not low <= cl <= high:
        raise RuntimeError('exit price mismatch')
    reason = row['exit_reason']
    long = row['side'] == 'long'
    trigger = op * (1 - PRICE_STOP if long else 1 + PRICE_STOP) / tick
    trigger = trigger.to_integral_value(rounding=ROUND_CEILING if long else ROUND_FLOOR) * tick
    if reason == 'stop_loss':
        # The fixed engine uses the open if a gap puts the stop outside the whole bar.
        want = trigger if low <= trigger <= high else opening
        if cl != want or (low > trigger if long else high < trigger):
            raise RuntimeError('unmatched stop')
    elif reason in ('exit_signal', 'force_exit'):
        if cl != opening or (reason == 'force_exit' and j != len(source) - 1):
            raise RuntimeError('non-opening exit')
    else:
        raise RuntimeError('unknown exit reason')


def reconcile(ledger, candles, carry, fee):
    """Funding includes both boundary settlements to match the frozen engine convention."""
    markets = rules()
    settlements = {p: settlement_table(*pair_data) for p, pair_data in carry.items()}
    balance = WALLET
    gross = costs = funding = max_error = max_stake = max_risk = D(0)
    day, streak, losses, last, last_reason = None, 0, D(0), None, None
    sides, exits = Counter(), Counter()
    small_wallet = 0
    for row in ledger:
        entry, exit_at = (datetime.fromisoformat(row[k]) for k in ('entry', 'exit'))
        if any(t.utcoffset() != timedelta(0) or t.microsecond for t in (entry, exit_at)):
            raise RuntimeError('timestamps must be UTC seconds')
        a, b = int(entry.timestamp()), int(exit_at.timestamp())
        pair, side = row['pair'], row['side']
        if (a % 900 or b % 900 or not epoch(START) <= a <= b < epoch(STOP)
                or pair not in PAIRS.values() or side not in ('short', 'long')
                or (last is not None and (last > a or (last == a and last_reason != 'exit_signal')))):
            raise RuntimeError('noncausal or overlapping fill')
        op, cl = order_prices(row, a, b)
        check_prices(row, candles[pair], markets[pair].tick, entry, exit_at, op, cl)
        if day != entry.date():
            day, streak, losses = entry.date(), 0, D(0)
        qty = D(str(row['amount']))
        decision = assess(pair, side, op, balance, losses, streak, 0, 1, fee, markets, actual=qty)
        if decision.reason != 'allow':
            raise RuntimeError('independent review failed: ' + decision.reason)
        if decision.stake > min(STAKE, balance * D('.95')) or decision.estimated_loss > RISK:
            raise RuntimeError('independent budget exceeded')
        small_wallet += int(balance < STAKE)
        max_stake = max(max_stake, decision.stake)
        max_risk = max(max_risk, decision.estimated_loss)
        times, amounts = settlements[pair]
        direction = 1 if side == 'long' else -1
        payment = -direction * qty * sum(amounts[bisect_left(times, a):bisect_right(times, b)])
        change = direction * qty * (cl - op)
        friction = qty * (op + cl) * D(str(fee))
        pnl = D(str(row['pnl']))
        recorded = D(str(row['funding']))
        if not all(map(isfinite, (pnl, recorded))):
            raise RuntimeError('non-finite trade result')
        error = abs(change - friction + payment - pnl)
        if error > D('1e-7') or abs(payment - recorded) > D('1e-8'):
            raise RuntimeError(f'funding or net pnl differs {pair} {entry.isoformat()} error={error}')
        gross += change
        costs += friction
        funding += payment
        max_error = max(max_error, error)
        balance += pnl
        if day != exit_at.date():
            day, streak, losses = exit_at.date(), 0, D(0)
        losses += max(D(0), -pnl)
        streak = streak + 1 if pnl < 0 else 0
        last, last_reason = b, row['exit_reason']
        sides[side] += 1
        exits[last_reason] += 1
    return dict(gross_usdt=round(float(gross), 8), friction_usdt=round(float(costs), 8),
                funding_check_usdt=round(float(funding), 8), max_pnl_error=round(float(max_error), 11),
                max_stake_usdt=round(float(max_stake), 8), max_estimated_loss=round(float(max_risk), 8),
                entries_below_30_balance=small_wallet, sides=dict(sides), exits=dict(exits))
