"""Run with python -m mavoryx. All money, orders and fills stay local."""

import argparse
import json
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

from . import scenario
from .market import binance_public as feed
from .market.models import BAR_MS, PUBLIC, SYNTHETIC
from .report import report
from .runner import DATA_ERRORS, poll
from .storage import Ledger, LedgerError, json_value
from .strategy import Strategy, analyze

BASE = Path("paper-data")
PROXY_HINT = "提示：联网读取 Binance 公开行情前，请先打开代理。"


def show(value):
    print(json.dumps(value, default=json_value, ensure_ascii=False, indent=2, allow_nan=False))


def notify(at, facts):
    print(json.dumps(dict(at_ms=at, facts=facts), ensure_ascii=False), file=sys.stderr, flush=True)


def brief(summary):
    source = "离线合成行情" if summary["source"] == SYNTHETIC else "Binance 公开行情"
    at = summary["as_of_ms"]
    stamp = datetime.fromtimestamp(at / 1000, UTC).isoformat() if at else "尚无记录"
    print(f"Mavoryx · 本地模拟 · {source} · {stamp}")
    print(
        f"余额 {summary['cash_usdt']}   权益 {summary['equity_usdt']}   净盈亏 {summary['net_usdt']} USDT"
    )
    print(
        f"已平仓 {summary['trades']} 笔   成交 {summary['fills']} 次   手续费 {summary['fees_usdt']} USDT"
    )
    if summary["position"]:
        p = summary["position"]
        plan = p.order.plan
        print(
            f"持仓 {plan.symbol} {plan.side} {p.remaining}   止损 {plan.stop}   止盈 {plan.target}"
        )
        if p.exit_reason:
            print(f"已触发 {p.exit_reason}，余仓尚未平完")
    elif summary["pending"]:
        print(f"待成交 {summary['pending'].order_id}")
    else:
        print("当前空仓")
    if summary["settlement_pending"]:
        print("资金费待核对，盈亏为暂估")
    if summary["halted"] or at < summary["blocked_until_ms"]:
        print("已暂停新增仓位")
    if summary["last_scan"]:
        print("最近一次扫描    最新价       趋势    信号         判定依据")
    for row in summary["last_scan"]:
        s = row["signal"]
        reason = s["reason"] if row["risk"] == "not_applicable" else row["risk"]
        print(
            f"{row['symbol']:<12} {row['last_price']!s:>10}     {s['regime']:<6} {s['side']:<11} {reason}"
        )
    for trade in summary["recent_trades"]:
        print(f"{trade['symbol']} {trade['side']}   {trade['reason']}   净盈亏 {trade['net']} USDT")
    for problem in summary["recent_problems"]:
        if problem["kind"] == "fault":
            print(f"近期异常 {problem['fault']['stage']} {problem['fault']['reason']}")
        else:
            print(f"近期取消 {problem['order_id']} {problem['reason']}")
    if summary.get("warning"):
        print(summary["warning"])
    print(f"账本 {summary['db']}")


def replay(ledger):
    if ledger.source != SYNTHETIC:
        raise ValueError("synthetic data only")
    for t, up, steps in (
        (
            scenario.START,
            True,
            [
                (3000, "60.60", "1.0"),
                (8000, "61.90", "5"),
                (10000, "61.85", "0.40"),
                (12000, "61.82", "5"),
            ],
        ),
        (
            scenario.START + BAR_MS,
            False,
            [(3000, "59.40", "5"), (8000, "60.01", "5"), (10000, "60.02", "5")],
        ),
    ):
        ledger.add(t + 1000, scenario.scan(t, up=up))
        for offset, price, size in steps:
            ledger.add(t + offset, scenario.quote(t + offset, price, size=size))


def market_view(m):
    q = m.quote
    return dict(
        symbol=q.symbol,
        observed_ms=q.observed_at_ms,
        closed_15m=len(m.candles),
        boundary_ms=m.boundary,
        last=m.last_price,
        mark=q.mark_price,
        index=q.index_price,
        bid=q.book.bids[0],
        ask=q.book.asks[0],
        funding_rate=q.funding_rate,
        next_funding_ms=q.next_funding_time_ms,
        minimum_usdt=m.rules.min_notional,
        signal=analyze(m),
    )


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="python -m mavoryx", description="Mavoryx ｜ 仅本地 Paper Trading，无交易所账户接口"
    )
    modes = parser.add_subparsers(dest="command", required=True)
    modes.add_parser("market", help="联网读取 Binance 三币公开行情，不模拟下单")
    offline = modes.add_parser("replay", help="离线演练两笔合成交易，重复运行不会追加同一笔")
    paper = modes.add_parser("paper", help="用 Binance 公开行情在本地模拟，前台限时运行")
    paper.add_argument("--seconds", type=int, default=30, help="前台采集秒数，默认 30")
    status = modes.add_parser("status", help="离线只读核验账本并显示统计")
    status.add_argument("--source", choices=("replay", "paper"), default="replay")
    output = status.add_mutually_exclusive_group()
    output.add_argument("--history", action="store_true", help="包含全部决定、订单、成交和异常")
    output.add_argument("--brief", action="store_true", help="中文摘要")
    for sub in (offline, paper):
        sub.add_argument("--brief", action="store_true", help="中文摘要")
    for sub in (offline, paper, status):
        sub.add_argument("--db", type=Path, help="独立 SQLite 账本路径")
    for sub in (paper, status):
        sub.add_argument("--fast", type=int, default=12, help="快均线周期")
        sub.add_argument("--slow", type=int, default=48, help="慢均线周期")
    args = parser.parse_args(argv)
    if args.command in ("market", "paper"):
        print(PROXY_HINT, file=sys.stderr, flush=True)
    try:
        if args.command == "market":
            show(
                dict(
                    source=PUBLIC,
                    exchange_orders=0,
                    markets=[market_view(m) for m in feed.fetch_markets()],
                )
            )
            return 0
        mode = args.source if args.command == "status" else args.command
        source = SYNTHETIC if mode == "replay" else PUBLIC
        db = args.db or BASE / f"{mode}.sqlite3"
        config = Strategy(getattr(args, "fast", 12), getattr(args, "slow", 48))
        if args.command == "paper" and args.seconds <= 0:
            parser.error("--seconds must be positive")
        with Ledger(db, source, config, readonly=args.command == "status") as ledger:
            healthy = True
            if args.command == "replay":
                replay(ledger)
            elif args.command == "paper":
                healthy = poll(ledger, args.seconds, notify)
            summary = dict(db=str(db), session_ok=healthy, **report(ledger))
            if args.command == "status" and args.history:
                summary["history"] = [dict(at_ms=at, **result) for at, result in ledger.results()]
            if ledger.state.active:
                summary["warning"] = (
                    "账本仍有未完成事项。进程退出后停止本地监控，请用相同参数继续 paper。"
                )
            if args.brief:
                brief(summary)
            else:
                show(summary)
            return 0 if healthy else 2
    except (*DATA_ERRORS, sqlite3.Error, LedgerError) as exc:
        reason = (
            str(exc) if isinstance(exc, (LedgerError, feed.MarketDataError)) else type(exc).__name__
        )
        print(
            f"Paper stopped: {reason}. Check the source, database, clock and network.",
            file=sys.stderr,
        )
        return 2
    except KeyboardInterrupt:
        print("Paper stopped. Local protection is inactive while offline.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
