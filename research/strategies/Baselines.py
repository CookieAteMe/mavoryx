"""Freqtrade research strategies. Only the offline runner initializes the simulation."""
from datetime import UTC, timedelta
from decimal import Decimal as D

from freqtrade.enums import RunMode
from freqtrade.persistence import LocalTrade
from freqtrade.strategy import IStrategy

from research.risk import COST, PAIRS, STOP, WALLET, Decision, assess, rules


def event_key(when, pair, side):
    if (when.utcoffset() != timedelta(0) or when.microsecond or int(when.timestamp()) % 900
            or pair not in PAIRS.values() or side not in ('long', 'short')):
        raise ValueError('invalid signal coordinates')
    return int(when.timestamp()), pair, side


class Flat(IStrategy):
    INTERFACE_VERSION = 3
    timeframe = '15m'
    startup_candle_count = 50
    can_short = True
    minimal_roi = {}
    stoploss = -float(STOP)
    position_adjustment_enable = False
    order_types = {'entry': 'market', 'exit': 'market', 'stoploss': 'market',
                   'stoploss_on_exchange': False}
    technical = False
    lag = 0

    def bot_start(self, **kwargs):
        self._ready = False
        c = self.config
        if (c.get('runmode') is not RunMode.BACKTEST or c.get('dry_run') is not True
                or c['dry_run_wallet'] != float(WALLET) or self.timeframe != '15m'
                or c['trading_mode'] != 'futures' or c['margin_mode'] != 'isolated'
                or c['exchange']['pair_whitelist'] != list(PAIRS.values())
                or c.get('stake_amount') != 'unlimited' or c['stake_currency'] != 'USDT'
                or c['fee'] not in (float(COST), float(COST * 2))
                or c['exchange']['name'] != 'binance' or c['exchange'].get('enable_ws') is not False
                or any(c.get(k, {}).get('enabled') for k in ('api_server', 'telegram', 'webhook'))
                or c.get('position_adjustment_enable') or self.order_types['entry'] != 'market'
                or c['max_open_trades'] != 1 or self.stoploss != -float(STOP)
                or c.get('force_entry_enable') or self.position_adjustment_enable):
            raise ValueError('offline simulation configuration required')
        self.markets = rules()
        self.events = {}
        self.pending = {}
        self.confirmed = {}
        self._ready = True

    def populate_indicators(self, dataframe, metadata):
        # 48 * (SMA12 - SMA48) in whole ticks. Equal means must compare equal.
        tick = self.markets[metadata['pair']].tick
        close = (dataframe['close'] / float(tick)).round().astype('int64')
        diff = 4 * close.rolling(12).sum() - close.rolling(48).sum()
        dataframe['up'] = ((diff > 0) & (diff.shift() <= 0)).shift(self.lag, fill_value=False)
        dataframe['down'] = ((diff < 0) & (diff.shift() >= 0)).shift(self.lag, fill_value=False)
        return dataframe

    def populate_entry_trend(self, dataframe, metadata):
        dataframe['enter_long'] = dataframe['enter_short'] = 0
        if self.technical and getattr(self, '_ready', False):
            for side, flag in [('long', 'up'), ('short', 'down')]:
                # Volume belongs to the signal bar, even in the latency experiment.
                mask = dataframe[flag] & (dataframe['volume'].shift(self.lag) > 0)
                dataframe.loc[mask, 'enter_' + side] = 1
                for candle in dataframe.loc[mask, 'date']:
                    key = event_key(candle + timedelta(minutes=15), metadata['pair'], side)
                    self.events.setdefault(key, 'not_evaluated')
        return dataframe

    def populate_exit_trend(self, dataframe, metadata):
        dataframe['exit_long'] = dataframe['down'].astype(int)
        dataframe['exit_short'] = dataframe['up'].astype(int)
        return dataframe

    def leverage(self, **kwargs):
        return 1.0

    def check(self, pair, side, rate, when, leverage, minimum, actual=None):
        # A stop triggered by the current high/low cannot free margin at this bar's open.
        losses, streak, counting = D(0), 0, True
        for trade in reversed(LocalTrade.bt_trades):
            if trade.close_date_utc == when and trade.exit_reason != 'exit_signal':
                return Decision('intrabar_exit')
            if trade.close_date_utc > when:
                raise ValueError('future trade')
            if trade.close_date_utc.astimezone(UTC).date() != when.astimezone(UTC).date():
                break
            profit = D(str(trade.close_profit_abs))
            if not profit.is_finite():
                raise ValueError('invalid ledger')
            losses += max(D(0), -profit)
            counting = counting and profit < 0
            if counting:
                streak += 1
        free = self.wallets.get_available_stake_amount()
        return assess(pair, side, rate, free, losses, streak, len(LocalTrade.bt_trades_open),
                      leverage, self.config['fee'], self.markets, min_stake=minimum, actual=actual)

    def custom_stake_amount(self, pair, current_time, current_rate, min_stake, max_stake,
                            leverage, side, **kwargs):
        try:
            key = event_key(current_time, pair, side)
            if not self._ready or self.events.get(key) != 'not_evaluated':
                return 0.0
            minimum = 0 if min_stake is None else min_stake
            result = self.check(pair, side, current_rate, current_time, leverage, minimum)
            if result.reason != 'allow':
                self.events[key] = result.reason
                return 0.0
            limit = D(str(max_stake))
            if not limit.is_finite() or result.stake > limit:
                self.events[key] = 'framework_maximum'
                return 0.0
            self.pending[key] = (result.quantity, current_rate, minimum)
            self.events[key] = 'proposed'
            return float(result.stake)
        except Exception:
            if hasattr(self, 'events') and 'key' in locals():
                self.events[key] = 'stake_error'
                self.pending.pop(key, None)
            return 0.0

    def confirm_trade_entry(self, pair, amount, rate, current_time, side, order_type, **kwargs):
        try:
            key = event_key(current_time, pair, side)
            proposal = self.pending.pop(key, None)
            if not self._ready or proposal is None or self.events.get(key) != 'proposed':
                return False
            self.events[key] = 'confirmation_error'
            if order_type != 'market' or rate != proposal[1] or D(str(amount)) > proposal[0]:
                self.events[key] = 'changed_order'
                return False
            result = self.check(pair, side, rate, current_time, 1, proposal[2], amount)
            self.events[key] = result.reason
            if result.reason != 'allow':
                return False
            self.confirmed[key] = (result.quantity, rate)
            return True
        except Exception:
            return False


class Trend(Flat):
    technical = True


class Delayed(Trend):
    lag = 1
