"""Read-only statistics from the same committed records used by the simulator."""

from collections import Counter, deque
from decimal import Decimal as D

from .market.models import SYMBOLS
from .risk import WALLET
from .storage import Ledger


def report(ledger: Ledger) -> dict:
    state = ledger.state
    peak, drawdown = WALLET, D(0)
    fees = funding = gains = losses = slippage = D(0)
    wins = lost = count = fill_count = 0
    symbols = {s: dict(trades=0, net=D(0)) for s in SYMBOLS}
    recent, decisions, problems = deque(maxlen=5), deque(maxlen=3), deque(maxlen=3)
    rejected = Counter()
    for at, result in ledger.results():
        equity = D(result["equity"])
        peak = max(peak, equity)
        drawdown = max(drawdown, (peak - equity) / peak)
        for item in result["facts"]:
            kind = item["kind"]
            if kind == "decision":
                decisions.append(dict(at_ms=at, **item))
                if item["risk"] not in ("allow", "not_applicable", "pending_exit_check"):
                    rejected[item["risk"]] += 1
            elif kind == "fill":
                fill = item["fill"]
                fees += D(fill["fee"])
                slippage += abs(D(fill["price"]) - D(fill["book_price"])) * D(fill["quantity"])
                fill_count += 1
            elif kind == "funding":
                funding += D(item["amount"])
            elif kind == "trade":
                recent.append(item)
                net = D(item["net"])
                count += 1
                stats = symbols[item["symbol"]]
                stats["net"] += net
                stats["trades"] += 1
                if net > 0:
                    wins += 1
                    gains += net
                elif net < 0:
                    lost += 1
                    losses -= net
            elif kind == "fault" or item.get("status") == "CANCELED":
                problems.append(dict(at_ms=at, **item))
    position = state.position
    margin = position.margin if position else D(0)
    reserved = state.pending.quantity * state.pending.plan.reference if state.pending else D(0)
    pending_cost = bool(position and position.due)
    for item, market in zip(decisions, ledger.latest_markets(), strict=True):
        q = market.quote
        item.update(
            boundary_ms=market.boundary,
            last_price=market.last_price,
            mark_price=q.mark_price,
            funding_rate=q.funding_rate,
        )
    return dict(
        mode="PAPER",
        source=ledger.source,
        as_of_ms=state.last_ms,
        events=ledger.count,
        exchange_orders=0,
        agent_enabled=False,
        initial_usdt=WALLET,
        cash_usdt=state.cash,
        equity_usdt=state.equity,
        unrealized_usdt=position.unrealized if position else D(0),
        margin_usdt=margin,
        pending_notional_usdt=reserved,
        available_usdt=max(D(0), min(state.equity, state.cash) - margin - reserved),
        net_usdt=state.equity - WALLET,
        return_fraction=state.equity / WALLET - 1,
        utc_day_pnl=state.equity - state.day_start,
        daily_loss=state.daily_loss,
        max_drawdown_fraction=drawdown,
        fees_usdt=fees,
        fees_over_initial=fees / WALLET,
        slippage_usdt=slippage,
        funding_usdt=funding,
        settlement_pending=pending_cost,
        pending=state.pending,
        position=position if position and position.remaining else None,
        due_settlements=position.due if position else [],
        halted=state.halted,
        blocked_until_ms=state.blocked_until,
        public_retry_after_ms=state.retry_after,
        fills=fill_count,
        trades=count,
        win_rate=D(wins) / count if count else None,
        mean_win_to_loss=(gains / wins) / (losses / lost) if wins and lost else None,
        by_symbol=symbols,
        risk_rejections=dict(rejected),
        last_scan=list(decisions),
        recent_trades=list(recent),
        recent_problems=list(problems),
    )
