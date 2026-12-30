"""Run with the locked backtest interpreter via python -m research.check_engine."""
from datetime import UTC, datetime, timedelta
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from research.backtest import block_network, config, offline_exchange
from research.risk import COST, PAIRS

if __name__ == '__main__':
    sys.addaudithook(block_network)

import pandas as pd
from freqtrade.persistence import LocalTrade
from research.strategies.Baselines import Delayed, Flat, Trend

PAIR = PAIRS['SOLUSDT']
AT = datetime(2025, 1, 5, 12, tzinfo=UTC)
KEY = (int(AT.timestamp()), PAIR, 'long')


def make(cls=Trend, cash=80):
    strategy = cls(config(cls.__name__, COST, Path('.')))
    strategy.bot_start()
    strategy.wallets = SimpleNamespace(get_available_stake_amount=lambda: cash)
    return strategy


class ResearchTests(unittest.TestCase):
    def setUp(self):
        self.s = make()
        self.s.events[KEY] = 'not_evaluated'

    def propose(self, when=AT):
        return self.s.custom_stake_amount(PAIR, when, 100, 5, 80, 1, 'long')

    def confirm(self, amount=.30, when=AT, rate=100):
        return self.s.confirm_trade_entry(PAIR, amount, rate, when, 'long', 'market')

    def test_no_proposal_and_duplicate_callbacks(self):
        self.assertFalse(self.confirm())
        self.assertEqual(self.propose(), 30)
        self.assertEqual(self.propose(), 0)
        self.assertTrue(self.confirm())
        self.assertFalse(self.confirm())
        self.assertEqual(self.propose(), 0)

    def test_changed_quantity_or_rate_burns_permit(self):
        for kwargs in [dict(amount=.31), dict(rate=101), dict(amount=.299)]:
            self.setUp()
            self.assertEqual(self.propose(), 30)
            self.assertFalse(self.confirm(**kwargs))
            self.assertFalse(self.confirm())

    def test_faults_and_balance_change_fail_closed(self):
        with patch.object(self.s, 'check', side_effect=TimeoutError):
            self.assertEqual(self.propose(), 0)
            self.assertFalse(self.confirm())
        self.setUp()
        self.assertEqual(self.propose(), 30)
        with patch.object(self.s, 'check', side_effect=RuntimeError):
            self.assertFalse(self.confirm())
        self.assertFalse(self.confirm())
        self.setUp()
        self.assertEqual(self.propose(), 30)
        self.s.wallets.get_available_stake_amount = lambda: 29.71
        self.assertFalse(self.confirm())
        self.s.events[KEY] = 'not_evaluated'
        self.assertEqual(self.propose(), 28)
        self.assertTrue(self.confirm(amount=.28))

    def test_late_or_naive_clock_cannot_use_permit(self):
        self.assertEqual(self.propose(), 30)
        for when in [AT + timedelta(minutes=15), AT + timedelta(microseconds=1),
                     AT.replace(tzinfo=None)]:
            self.assertFalse(self.confirm(when=when))

    def test_intrabar_stop_and_day_boundary(self):
        trade = SimpleNamespace(close_date_utc=AT, exit_reason='stop_loss', close_profit_abs=-.1)
        with patch.object(LocalTrade, 'bt_trades', [trade] * 3):
            self.assertEqual(self.propose(), 0)
            self.assertEqual(self.s.events[KEY], 'intrabar_exit')
            trade.close_date_utc -= timedelta(minutes=15)
            self.s.events[KEY] = 'not_evaluated'
            self.assertEqual(self.propose(), 0)
            self.assertEqual(self.s.events[KEY], 'daily_brake')
            trade.close_date_utc -= timedelta(days=1)
            self.s.events[KEY] = 'not_evaluated'
            self.assertEqual(self.propose(), 30)

    def test_only_backtest_and_approved_settings(self):
        for overrides in [dict(dry_run=False), dict(runmode='live'), dict(force_entry_enable=True),
                          dict(telegram=dict(enabled=True)), dict(position_adjustment_enable=True),
                          dict(stake_amount=30), dict(max_open_trades=2)]:
            self.s.config = config('Trend', COST, Path('.')) | overrides
            with self.assertRaises(ValueError):
                self.s.bot_start()
            self.assertEqual(self.propose(), 0)
        cfg = config('Trend', COST, Path('.'))
        cfg['exchange']['unexpected'] = True
        with self.assertRaises(ValueError):
            offline_exchange(cfg)

    def test_only_closed_input_drives_signal_and_delay(self):
        df = pd.DataFrame(dict(close=[100.] * 48 + [102., 99., 95., 101.],
                               volume=[1.] * 49 + [0., 1., 1.],
                               date=pd.date_range(AT, periods=52, freq='15min')))
        def calculate(cls, source):
            s = make(cls)
            x = s.populate_indicators(source.copy(), dict(pair=PAIR))
            s.populate_entry_trend(x, dict(pair=PAIR))
            s.populate_exit_trend(x, {})
            return x, s.events
        technical, events = calculate(Trend, df)
        delayed, delayed_events = calculate(Delayed, df)
        for value, index, seen in [(technical, 48, events), (delayed, 49, delayed_events)]:
            self.assertEqual(value.enter_long.tolist().index(1), index)
            self.assertIn((int(df.date[index + 1].timestamp()), PAIR, 'long'), seen)
        self.assertFalse(calculate(Flat, df)[1])
        df.loc[50:, 'close'] = 9000
        pd.testing.assert_frame_equal(technical.iloc[:50], calculate(Trend, df)[0].iloc[:50])

    def test_equal_price_sums_do_not_cross(self):
        df = pd.DataFrame(dict(close=[100.01] * 48 + [100.02, 100., 99.99]))
        result = self.s.populate_indicators(df, dict(pair=PAIR))
        self.assertEqual(result.up.iloc[-3:].tolist(), [True, False, False])
        self.assertEqual(result.down.iloc[-3:].tolist(), [False, False, True])

    def test_offline_guard(self):
        for event in ['socket.connect', 'socket.getaddrinfo', 'socket.sendto']:
            with self.assertRaises(PermissionError):
                block_network(event, ())


if __name__ == '__main__':
    unittest.main()
