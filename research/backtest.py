"""Run fixed Freqtrade baselines on local verified archives. No network, config file or trade CLI."""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal as D
from hashlib import sha256
from importlib.metadata import version
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

from research.audit import START, STOP, epoch, reconcile, audit_signals
from research.history import DATA, HOUR, months, read, save_json
from research.risk import (
    PAIRS, STAKE, WALLET, RISK, COST, SNAPSHOT, STOP as PRICE_STOP, DAY_LIMIT, rules, snap_price,
)

HERE = Path(__file__).resolve().parent


EXPERIMENTS = (('Flat', COST), ('Trend', COST), ('Delayed', COST), ('Trend', COST * 2))


def consume_entry(strategy, trade, order, current_date):
    # A framework wrapper may substitute True if a callback itself raises.
    # Require a one-use independent record before the engine fills the entry.
    key = (int(current_date.timestamp()), trade.pair, 'short' if trade.is_short else 'long')
    permit = strategy.confirmed.pop(key, None)
    if (permit != (D(str(order.safe_amount)), order.ft_price)
            or strategy.events.get(key) != 'allow' or trade.leverage != 1
            or current_date != trade.open_date_utc or current_date.microsecond):
        raise RuntimeError('missing or changed pre-fill permit')


def block_network(event, args):
    if event in ('socket.connect', 'socket.getaddrinfo', 'socket.sendto', 'socket.gethostbyname'):
        raise PermissionError('offline research only')


def config(strategy, fee, work):
    from freqtrade.enums import RunMode
    if (strategy, fee) not in EXPERIMENTS:
        raise ValueError('unregistered experiment')
    return dict(runmode=RunMode.BACKTEST, strategy=strategy, strategy_path=str(HERE / 'strategies'),
                user_data_dir=work, datadir=work, timeframe='15m', dataformat_ohlcv='feather',
                timerange=START.replace('-', '') + '-' + STOP.replace('-', ''), trading_mode='futures', margin_mode='isolated',
                dry_run=True, dry_run_wallet=float(WALLET), stake_currency='USDT',
                # Let custom_stake_amount see any remaining free balance so it can
                # reduce a fixed notional ceiling after drawdowns.
                stake_amount='unlimited', max_open_trades=1, tradable_balance_ratio=1.0,
                fee=float(fee), force_entry_enable=False, position_adjustment_enable=False,
                exchange={'name':'binance', 'enable_ws':False, 'pair_whitelist':list(PAIRS.values()),
                          'pair_blacklist':[]},
                pairlists=[{'method':'StaticPairList'}],
                entry_pricing={'price_side':'other', 'use_order_book':True, 'order_book_top':1},
                exit_pricing={'price_side':'other', 'use_order_book':True, 'order_book_top':1},
                unfilledtimeout={'entry':10,'exit':10,'unit':'minutes'},
                export='none', config_files=[], internals={})


def offline_exchange(cfg):
    from freqtrade.exchange.binance import Binance

    class ArchiveOnly(Binance):
        def reload_markets(self, *args, **kwargs):
            raise RuntimeError('no remote markets')

    from freqtrade.enums import RunMode
    if cfg.get('dry_run') is not True or cfg.get('runmode') is not RunMode.BACKTEST:
        raise ValueError('offline backtest only')
    if set(cfg['exchange']) != {'name', 'enable_ws', 'pair_whitelist', 'pair_blacklist'}:
        raise ValueError('external exchange options prohibited')
    exchange = ArchiveOnly(cfg, validate=False, load_leverage_tiers=True)
    for pair, r in rules().items():
        exchange._markets[pair] = dict(
            symbol=pair, id=pair.split('/')[0] + 'USDT', base=pair.split('/')[0], quote='USDT',
            settle='USDT', active=True, swap=True, type='swap', linear=True, contract=True,
            contractSize=1.0, spot=False, inverse=False, taker=cfg['fee'], maker=cfg['fee'],
            precision=dict(price=float(r.tick), amount=float(r.step)),
            limits=dict(cost=dict(min=float(r.floor), max=None),
                        amount=dict(min=float(r.minimum), max=float(r.maximum)),
                        price=dict(min=float(r.price_min), max=float(r.price_max))))
    exchange._api.set_markets(list(exchange._markets.values()))
    if not set(PAIRS.values()).issubset(exchange._leverage_tiers):
        raise ValueError('missing dry-run leverage tiers')
    return exchange


def prepare():
    import pandas as pd
    candles, carry, normalization = {}, {}, {}
    market_rules = rules()
    locks = json.loads((HERE / 'archive-lock.json').read_bytes())
    for symbol, pair in PAIRS.items():
        prices, marks, rates = [], [], []
        for period in months('2024-12', STOP[:7]):
            for kind, target in [('klines', prices), ('markPriceKlines', marks), ('fundingRate', rates)]:
                rows, source = read(symbol, kind, period)
                for file in [source, *source['supplements']]:
                    if locks[file['path']] != file['sha256']:
                        raise ValueError('unregistered source')
                if kind == 'fundingRate':
                    target.extend((int(r[0]), float(r[2])) for r in rows)
                else:
                    target.extend((int(r[0]), *map(float, r[1:6])) for r in rows)
        df = pd.DataFrame(prices, columns=['date','open','high','low','close','volume'])
        df['date'] = pd.to_datetime(df.date, unit='ms', utc=True)
        tick = market_rules[pair].tick
        changes = {}
        for column in ('open', 'high', 'low', 'close'):
            original = df[column].tolist()
            normalized = [float(snap_price(value, tick)) for value in original]
            changes[column] = dict(
                changed=sum(D(str(before)) != D(str(after))
                            for before, after in zip(original, normalized, strict=True)),
                max_abs_delta=str(max((abs(D(str(before)) - D(str(after)))
                                       for before, after in zip(original, normalized, strict=True)),
                                      default=D(0))),
            )
            df[column] = normalized
        normalization[pair] = changes
        if ((df['low'] > df[['open', 'close']].min(axis=1)).any()
                or (df['high'] < df[['open', 'close']].max(axis=1)).any()
                or (df['low'] > df['high']).any()):
            raise ValueError('OHLC range invalid after tick normalization')
        expected = pd.date_range('2024-12-01', STOP, freq='15min', inclusive='left', tz='UTC')
        if not pd.DatetimeIndex(df.date).as_unit('ms').equals(expected.as_unit('ms')) or [x[0] for x in prices] != [x[0] for x in marks]:
            raise ValueError('unexpected UTC timeline')
        candles[pair] = df.loc[df.date >= pd.Timestamp(START, tz='UTC') - pd.Timedelta(minutes=15*50)].reset_index(drop=True)
        mark = pd.DataFrame([(t, px) for t, px, *_ in marks if t % HOUR == 0], columns=['date','open'])
        mark['date'] = pd.to_datetime(mark.date, unit='ms', utc=True)
        funding = pd.DataFrame(rates, columns=['calc_ms','funding_rate'])
        funding['date'] = pd.to_datetime(funding.calc_ms, unit='ms', utc=True).dt.floor('s')
        if funding.date.duplicated().any() or not funding.date.isin(mark.date).all():
            raise ValueError('unmatched settlement')
        carry[pair] = (mark, funding)
    return candles, carry, normalization


def run(candles, carry, strategy, cost):
    from freqtrade.optimize.backtesting import Backtesting
    class ObservedBacktest(Backtesting):
        # Observe the engine's actual rejections instead of inferring from open dates.
        def _collate_rejected(self, pair, row):
            key = (int(row[0].timestamp()), pair, self.check_for_trade_entry(row))
            self.strategy.events[key] = 'portfolio_full'
            return super()._collate_rejected(pair, row)

        def _try_close_open_order(self, order, trade, current_date, row):
            if order and order.ft_order_side == trade.entry_side:
                consume_entry(self.strategy, trade, order, current_date)
            return super()._try_close_open_order(order, trade, current_date, row)

        def _enter_trade(self, pair, row, direction, *args, **kwargs):
            key = (int(row[0].timestamp()), pair, direction)
            result = super()._enter_trade(pair, row, direction, *args, **kwargs)
            if result is None and self.strategy.events.get(key) == 'not_evaluated':
                raise RuntimeError(f'framework skipped risk sizing {key}')
            return result

    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / 'strategies').mkdir()
        cfg = config(strategy, cost, work)
        ex = offline_exchange(cfg)
        try:
            bt = ObservedBacktest(cfg, exchange=ex)
            if bt.pairlists.whitelist != list(PAIRS.values()):
                raise ValueError('pair order changed')
            bt.available_pairs = list(candles)
            # Fixed tick scenario. Avoid Freqtrade's monthly forward-looking precision inference.
            bt.price_pair_prec = {}
            bt.funding_fee_timeframe_secs = 3600
            for pair, (mark, funding) in carry.items():
                merged = ex.combine_funding_and_mark(funding, mark)
                if len(merged) != len(funding):
                    raise ValueError('missing funding cost')
                bt.futures_data[pair] = merged
            strat = bt.strategylist[0]
            lo, hi = bt.backtest_one_strategy(strat, {k:v.copy() for k,v in candles.items()}, bt.timerange)
            if str(lo.date()) != START or hi != candles[bt.available_pairs[0]].date.iloc[-1]:
                raise ValueError(f'unexpected run period {lo} {hi}')
            res = bt.all_bt_content[strategy]
            if not getattr(strat, '_ready', False) or strat.pending or strat.confirmed:
                raise RuntimeError('risk initialization or permit consumption failed')
            return summarize(res, strat.events, strategy, cost, candles, carry)
        finally:
            Backtesting.cleanup()
            ex.close()


def summarize(res, events, strategy, cost, candles, carry):
    trades = res['results']
    balance = peak = float(WALLET)
    drawdown = funding = 0.0
    last = None
    fills = set()
    ledger = []
    for row in trades.itertuples(index=False):
        side = 'short' if row.is_short else 'long'
        key = (int(row.open_date.timestamp()), row.pair, side)
        if (key in fills or events.get(key) != 'allow' or row.leverage != 1
                or row.is_open or row.fee_open != float(cost) or row.fee_close != float(cost)
                or not isfinite(row.stake_amount) or row.stake_amount > float(STAKE) + 1e-8
                or abs(row.amount * row.open_rate - row.stake_amount) > 1e-8
                or (last and row.open_date < last)):
            raise RuntimeError(f'unapproved simulated fill {key}')
        fills.add(key)
        last = row.close_date
        balance += row.profit_abs
        peak = max(peak, balance)
        drawdown = max(drawdown, 1 - balance / peak)
        funding += row.funding_fees
        ledger.append(dict(pair=row.pair, side=side, entry=row.open_date.isoformat(),
                           exit=row.close_date.isoformat(), exit_reason=row.exit_reason,
                           amount=row.amount, open_rate=row.open_rate, close_rate=row.close_rate,
                           pnl=row.profit_abs, funding=row.funding_fees,
                           orders=row.orders))
    if (abs(res['final_balance'] - balance) > 1e-5 or not all(map(isfinite, (balance, funding, res['final_balance'])))
            or len(fills) != list(events.values()).count('allow') or (strategy == 'Flat' and fills)):
        raise RuntimeError('simulated ledger mismatch')
    check = reconcile(ledger, candles, carry, cost)
    audit_signals(events, ledger, candles, strategy)
    for key, reason in events.items():
        if reason == 'not_evaluated' and key[0] >= epoch(STOP) - 900:
            events[key] = 'end_of_sample'
        if reason == 'not_evaluated' and key[0] <= epoch(START):
            events[key] = 'warmup'
    if list(events.values()).count('portfolio_full') != res['rejected_signals']:
        raise RuntimeError('portfolio rejection count mismatch')
    pnl = [r['pnl'] for r in ledger]
    audit = [dict(time=datetime.fromtimestamp(t,UTC).isoformat(), pair=p, side=d, outcome=v)
             for (t,p,d),v in sorted(events.items()) if epoch(START) < t <= epoch(STOP)]
    explained = {'allow', 'portfolio_full', 'intrabar_exit', 'daily_brake', 'below_notional',
                 'below_min_or_over_max', 'framework_minimum', 'framework_maximum', 'end_of_sample'}
    unexpected = Counter(x['outcome'] for x in audit if x['outcome'] not in explained)
    if unexpected:
        raise RuntimeError(f'unexplained outcomes {unexpected}')
    label = strategy + ('-double' if cost != COST else '')
    artifacts = {
        f'{label}-trades.jsonl': ''.join(json.dumps(r, allow_nan=False)+'\n' for r in ledger),
        f'{label}-decisions.jsonl': ''.join(json.dumps(r, allow_nan=False)+'\n' for r in audit),
    }
    return dict(_artifacts=artifacts, **check, group=label, fee=float(cost), count=len(fills), final_usdt=round(balance,8),
                net_usdt=round(balance-float(WALLET),8), realized_drawdown=round(drawdown,8),
                worst_usdt=min(pnl, default=None), loss_over_plan=sum(x < -float(RISK) for x in pnl),
                win_rate=round(sum(x>0 for x in pnl)/len(pnl),6) if pnl else None,
                funding_usdt=round(funding,8), by_pair=dict(Counter(x['pair'] for x in ledger)),
                decisions=dict(Counter(x['outcome'] for x in audit)),
                engine_rejections=res['rejected_signals'])


def build_report(candles, normalization, staged_results):
    return dict(start=START, stop_exclusive=STOP,
                engine=version('freqtrade'), ccxt=version('ccxt'),
                timeframe='15m', dry_run=True, mode='backtest', margin='isolated',
                wallet_usdt=float(WALLET), max_notional_usdt=float(STAKE), leverage=1,
                max_open_trades=1, symbols=list(PAIRS), model_calls=0,
                signal_windows=[12, 48], stoploss=float(PRICE_STOP),
                max_trade_risk_usdt=float(RISK), daily_loss_budget_usdt=float(DAY_LIMIT),
                stake_amount='unlimited', max_free_fraction=0.95, force_entry_enable=False,
                position_adjustment_enable=False, orders_submitted=0,
                bars_per_pair=len(next(iter(candles.values()))) - 50,
                rules_sha256=sha256(SNAPSHOT.read_bytes()).hexdigest(),
                archives_sha256=sha256((HERE/'archive-lock.json').read_bytes()).hexdigest(),
                price_normalization=normalization,
                results=staged_results)


GROUPS = ('Flat', 'Trend', 'Delayed', 'Trend-double')
LEDGERS = {f'{label}-{kind}.jsonl' for label in GROUPS for kind in ('trades', 'decisions')}


def publish(directory, report, artifacts):
    """Only baselines.json is mutable. Every reader can pin one complete run."""
    if set(artifacts) != LEDGERS or tuple(r['group'] for r in report['results']) != GROUPS:
        raise ValueError('incomplete experiment set')
    checksums = {name: sha256(body.encode()).hexdigest() for name, body in artifacts.items()}
    summary = dict(report, ledgers_sha256=checksums)
    run_id = datetime.now(UTC).strftime('%Y%m%dT%H%M%S.%fZ')
    directory.mkdir(parents=True, exist_ok=True)
    published = directory / ('run-' + run_id)
    with TemporaryDirectory(dir=directory, prefix='.staged-') as tmp:
        stage = Path(tmp)
        for name, body in artifacts.items():
            (stage / name).write_bytes(body.encode())
        save_json(stage / 'manifest.json', summary)
        os.replace(stage, published)
    save_json(directory / 'baselines.json', dict(summary, run_id=run_id, artifact_dir=published.name))
    return summary


def read_published(directory):
    """Verify the selected local result, never mix in files from another run."""
    selection = json.loads((directory / 'baselines.json').read_bytes())
    name = selection.pop('artifact_dir')
    if name != 'run-' + selection.pop('run_id') or Path(name).name != name:
        raise ValueError('invalid result path')
    run_dir = directory / name
    if selection != json.loads((run_dir / 'manifest.json').read_bytes()):
        raise ValueError('summary differs from manifest')
    checksums = selection['ledgers_sha256']
    if set(checksums) != LEDGERS or tuple(r['group'] for r in selection['results']) != GROUPS:
        raise ValueError('incomplete experiment set')
    for name, expected in checksums.items():
        if sha256((run_dir / name).read_bytes()).hexdigest() != expected:
            raise ValueError('ledger checksum mismatch: ' + name)
    return selection


def batch(directory):
    candles, carry, normalization = prepare()
    results, artifacts = [], {}
    for name, fee in EXPERIMENTS:
        result = run(candles, carry, name, fee)
        artifacts.update(result.pop('_artifacts'))
        results.append(result)
    report = build_report(candles, normalization, results)
    return publish(directory, report, artifacts)


def main():
    sys.addaudithook(block_network)
    if any(k.upper().startswith('FREQTRADE__') for k in os.environ):
        raise RuntimeError('remove external framework overrides')
    if version('freqtrade') != '2026.11' or version('ccxt') != '4.6.0':
        raise RuntimeError('use the locked research environment')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify', action='store_true',
                        help='check the published ledgers and compare with the reference, without rerunning')
    args = parser.parse_args()
    directory = DATA / 'results'
    if args.verify:
        summary = read_published(directory)
        if summary != json.loads((HERE / 'baseline-summary.json').read_bytes()):
            raise ValueError('published run differs from the reference')
        print('Verified four groups and eight ledgers against the reference.')
    else:
        summary = batch(directory)
        for result in summary['results']:
            print(json.dumps(result, allow_nan=False))


if __name__ == '__main__':
    main()
