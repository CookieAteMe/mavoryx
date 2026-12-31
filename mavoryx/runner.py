"""Public paper loop. Only the main thread can write to the local ledger."""

import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from .market import binance_public as feed
from .market.models import BAR_MS, PUBLIC
from .paper import ENTRY_TTL_MS
from .storage import Fault, Ledger, LedgerError

ORDER_MS = 2000
MONITOR_MS = 5000
SETTLEMENT_MS = 30_000
MAX_MONITOR_GAP_MS = 30_000
DATA_ERRORS = (
    feed.MarketDataError,
    OSError,
    ArithmeticError,
    KeyError,
    ValueError,
    IndexError,
    AttributeError,
    TypeError,
)


def settlement(symbol, due):
    rows = feed.fetch_funding(symbol, due.start_ms)
    return tuple(r for r in rows if r.time_ms // 1000 <= due.end_ms // 1000)


def poll(ledger: Ledger, seconds: int, notify) -> bool:
    """Bounded foreground session. A slow scan cannot block protective quote fetches."""
    if ledger.source != PUBLIC or type(seconds) is not int or seconds <= 0:
        raise ValueError("require public ledger and positive duration")
    state = ledger.state
    if feed.millis() < max(state.retry_after, state.last_ms):
        raise LedgerError("public cooldown or local clock moved backwards")
    stop = time.monotonic() + seconds
    last_scan, next_quote, next_funding = state.last_boundary, 0, 0
    jobs = {}
    healthy = True
    with ThreadPoolExecutor(max_workers=3) as workers:
        while time.monotonic() < stop or jobs:
            now = feed.millis()
            state = ledger.state
            if state.pending and now - state.pending.created_ms >= ENTRY_TTL_MS:
                notify(now, ledger.add(now, Fault("order", "entry_timeout")))
                state = ledger.state
                healthy = False
            pos = state.position
            if (
                pos
                and pos.remaining
                and not pos.exit_reason
                and now - pos.mark_at_ms >= MAX_MONITOR_GAP_MS
            ):
                notify(now, ledger.add(now, Fault("quote", "monitor_gap")))
                pos = ledger.state.position
                healthy = False
            boundary = now // BAR_MS * BAR_MS
            if time.monotonic() < stop:
                if (
                    state.active
                    and (not pos or pos.remaining)
                    and "quote" not in jobs
                    and now >= next_quote
                ):
                    symbol = state.active.plan.symbol
                    jobs["quote"] = workers.submit(feed.fetch_quote, symbol)
                    next_quote = now + (ORDER_MS if not pos or pos.exit_reason else MONITOR_MS)
                if pos and pos.due and "settle" not in jobs and now >= next_funding:
                    jobs["settle"] = workers.submit(settlement, pos.order.plan.symbol, pos.due[0])
                    next_funding = now + SETTLEMENT_MS
                if "scan" not in jobs and boundary > last_scan and now >= boundary + 1500:
                    jobs["scan"] = workers.submit(feed.fetch_markets)
                    last_scan = boundary
            if not jobs:
                time.sleep(0.2)
                continue
            finished, _ = wait(jobs.values(), timeout=0.2, return_when=FIRST_COMPLETED)
            for stage in tuple(jobs):
                if jobs[stage] not in finished:
                    continue
                job = jobs.pop(stage)
                at = feed.millis()
                if at < ledger.state.last_ms:
                    raise LedgerError("clock moved backwards during session")
                try:
                    event = job.result()
                    facts = ledger.add(at, event)
                except DATA_ERRORS as exc:
                    # Never log the request, exception body or arbitrary external text.
                    fault = Fault(stage, type(exc).__name__)
                    if isinstance(exc, feed.MarketDataError):
                        fault = Fault(stage, str(exc), exc.pause)
                    facts = ledger.add(at, fault)
                    healthy = False
                    if fault.pause_seconds:
                        notify(at, facts)
                        return False
                    if stage == "quote":
                        next_quote = at + MONITOR_MS
                if any(f["kind"] == "trigger" for f in facts):
                    next_quote = at + ORDER_MS
                elif any(f["kind"] == "protection" for f in facts):
                    next_quote = at + MONITOR_MS
                elif any(f.get("status") == "NEW" for f in facts):
                    next_quote = at + ORDER_MS
                if facts:
                    notify(at, facts)
    return healthy
