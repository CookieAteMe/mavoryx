from datetime import UTC, datetime
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from research.audit import reconcile
from research.risk import COST, PAIRS, snap_price


class Column:
    def __init__(self, values):
        self.values = values

    @property
    def iloc(self):
        return self

    def __getitem__(self, index):
        return self.values[index]

    def __len__(self):
        return len(self.values)


class Candles(SimpleNamespace):
    def __len__(self):
        return len(self.date)


def fixture_ledger(pnl=None, entry_timestamp=None):
    pair = PAIRS['SOLUSDT']
    entry = datetime(2025, 1, 1, 0, 0, tzinfo=UTC)
    exit_at = datetime(2025, 1, 1, 0, 15, tzinfo=UTC)
    entry_ms = int(entry.timestamp() * 1000)
    exit_ms = int(exit_at.timestamp() * 1000)
    market_open = 100.0
    close = 101.0
    amount = 0.1
    calculated = amount * (close - market_open) - amount * (close + market_open) * float(COST)
    row = dict(
        pair=pair, side='long', entry=entry.isoformat(), exit=exit_at.isoformat(),
        exit_reason='exit_signal', amount=amount, open_rate=100.0, close_rate=close,
        pnl=calculated if pnl is None else pnl, funding=0.0,
        orders=[
            dict(amount=amount, safe_price=market_open, ft_order_side='buy',
                 order_filled_timestamp=entry_ms if entry_timestamp is None else entry_timestamp,
                 ft_is_entry=True),
            dict(amount=amount, safe_price=close, ft_order_side='sell',
                 order_filled_timestamp=exit_ms, ft_is_entry=False),
        ],
    )
    source = Candles(
        date=Column([entry, exit_at]), open=Column([market_open, close]),
        low=Column([99.0, 99.5]), high=Column([100.5, 102.0]),
    )
    settlement = datetime(2025, 1, 1, 8, 0, tzinfo=UTC)
    marks = SimpleNamespace(date=[settlement], open=[100.0])
    rates = SimpleNamespace(calc_ms=[int(settlement.timestamp() * 1000)], funding_rate=[0.0])
    return row, {pair: source}, {pair: (marks, rates)}


def test_reconcile_uses_exact_execution_prices_recorded_on_orders():
    row, candles, carry = fixture_ledger()
    result = reconcile([row], candles, carry, COST)
    assert result['max_pnl_error'] <= 1e-11


def test_price_normalization_uses_nearest_tick():
    assert snap_price('100.004', '0.01') == D('100.00')
    assert snap_price('100.006', '0.01') == D('100.01')


def test_reconcile_rejects_net_profit_that_does_not_match_order_fills():
    row, candles, carry = fixture_ledger(pnl=0.08)
    with pytest.raises(RuntimeError, match='funding or net pnl differs'):
        reconcile([row], candles, carry, COST)


def test_reconcile_rejects_entry_order_timestamp_mismatch():
    row, candles, carry = fixture_ledger(entry_timestamp=0)
    with pytest.raises(RuntimeError, match='order ledger mismatch'):
        reconcile([row], candles, carry, COST)


@pytest.mark.parametrize('side,rate', [('long', '0.0001'), ('short', '-0.0002'), ('short', '0.0003')])
def test_settlement_sign_and_millisecond_alignment(side, rate):
    row, candles, carry = fixture_ledger()
    marks, rates = carry[row['pair']]
    entry = datetime.fromisoformat(row['entry'])
    marks.date[0] = entry
    rates.calc_ms[0] = int(entry.timestamp()) * 1000 + 26
    rates.funding_rate[0] = float(rate)
    row['side'] = side
    direction = 1 if side == 'long' else -1
    if side == 'short':
        row['orders'][0]['ft_order_side'], row['orders'][1]['ft_order_side'] = 'sell', 'buy'
    row['funding'] = -direction * 10 * float(rate)
    row['pnl'] = direction * .1 - .0201 + row['funding']
    assert reconcile([row], candles, carry, COST)['funding_check_usdt'] == pytest.approx(row['funding'])
    row['funding'] *= -1
    with pytest.raises(RuntimeError, match='funding'):
        reconcile([row], candles, carry, COST)


@pytest.mark.parametrize('fault', ['entry_tick', 'exit_summary', 'exit_tick', 'exit_reason',
                                   'naive', 'overlap', 'nan', 'wrong_side', 'missing_order'])
def test_invalid_ledger_stops_publication(fault):
    row, candles, carry = fixture_ledger()
    if fault == 'entry_tick':
        row['orders'][0]['safe_price'] += .001
    elif fault == 'exit_summary':
        row['close_rate'] += .01
    elif fault == 'exit_tick':
        row['orders'][1]['safe_price'] += .001
    elif fault == 'exit_reason':
        row['exit_reason'] = 'stop_loss'
    elif fault == 'naive':
        row['entry'] = row['entry'].split('+')[0]
    elif fault == 'nan':
        row['pnl'] = float('nan')
    elif fault == 'wrong_side':
        row['orders'][0]['ft_order_side'] = 'sell'
    elif fault == 'missing_order':
        row['orders'].pop()
    with pytest.raises(RuntimeError):
        reconcile([row] * (2 if fault == 'overlap' else 1), candles, carry, COST)
