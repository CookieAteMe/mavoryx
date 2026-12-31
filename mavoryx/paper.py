"""Deterministic paper transitions. Storage publishes a transition only after commit."""

from dataclasses import dataclass, field
from decimal import Decimal as D
from itertools import pairwise

from .execution import Match, preview
from .market.models import (
    MAX_AGE_MS,
    SYMBOLS,
    Funding,
    MarketSnapshot,
    Quote,
    SymbolRules,
)
from .risk import DAY_LIMIT, MAX_LOSS, RISK, WALLET, Account, Plan, assess, reduce_only
from .strategy import FLAT, LONG, SHORT, Strategy, analyze, bracket

DAY_MS = 86_400_000
ENTRY_TTL_MS = 30_000
SCAN_WINDOW_MS = 60_000


@dataclass(frozen=True)
class Reservation:
    order_id: str
    plan: Plan
    rules: SymbolRules
    created_ms: int
    book_id: int
    quantity: D
    budget: D


@dataclass(frozen=True)
class Due:
    start_ms: int
    end_ms: int
    quantity: D
    schedule_ms: tuple[int, ...] = ()
    schedule_complete: bool = False


@dataclass
class Position:
    order: Reservation
    entered_ms: int
    original: D
    remaining: D
    entry_value: D
    mark: D
    book_id: int
    mark_at_ms: int
    next_funding_ms: int
    fees: D
    estimated_loss: D
    opening_cash: D
    exit_value: D = D(0)
    funding: D = D(0)
    exit_reason: str = ""
    exit_after_ms: int = 0
    closed_ms: int = 0
    due: list[Due] = field(default_factory=list)
    funding_schedule_ms: tuple[int, ...] = ()
    funding_schedule_complete: bool = False

    @property
    def sign(self) -> int:
        return 1 if self.order.plan.side == LONG else -1

    @property
    def unrealized(self) -> D:
        return self.sign * (self.mark * self.remaining - self.margin)

    @property
    def margin(self) -> D:
        return self.entry_value * self.remaining / self.original

    @property
    def gross(self) -> D:
        # The open fraction can repeat in decimal. It must never enter a closed trade's basis.
        return self.sign * (self.exit_value - (self.entry_value - self.margin))

    @property
    def net(self) -> D:
        return self.gross - self.fees + self.funding

    def trigger(self, reason: str, at: int, facts: list):
        if self.remaining and not self.exit_reason:
            self.exit_reason = reason
            self.exit_after_ms = at
            facts.append(
                dict(
                    kind="trigger",
                    entry_id=self.order.order_id,
                    reason=reason,
                    remaining=self.remaining,
                )
            )

    def observe_funding(self, quote: Quote, at: int):
        # The quantity before this tick's reductions was held through all missed settlements.
        self.funding_schedule_complete |= quote.funding_schedule_complete
        known = sorted(set(self.funding_schedule_ms).union(quote.funding_schedule_ms))
        if self.next_funding_ms:
            known = [t for t in known if t >= self.next_funding_ms]
            if self.next_funding_ms not in known:
                known.insert(0, self.next_funding_ms)
            passed = [t for t in known if t <= at]
            if passed:
                self.due.append(
                    Due(
                        passed[0],
                        passed[-1],
                        self.remaining,
                        tuple(passed),
                        self.funding_schedule_complete,
                    )
                )
                known = [t for t in known if t > at]
                self.next_funding_ms = known[0] if known else 0
        self.funding_schedule_ms = tuple(known)
        if quote.funding_schedule_complete:
            for index, due in enumerate(self.due):
                if due.schedule_complete:
                    continue
                schedule = tuple(t for t in quote.funding_schedule_ms if due.start_ms <= t <= at)
                if schedule and schedule[0] == due.start_ms:
                    self.due[index] = Due(
                        due.start_ms,
                        schedule[-1],
                        due.quantity,
                        schedule,
                        True,
                    )


@dataclass
class State:
    cash: D = WALLET
    day_start: D = WALLET
    daily_loss: D = D(0)
    streak: int = 0
    last_ms: int = 0
    last_boundary: int = 0
    blocked_until: int = 0
    retry_after: int = 0
    halted: bool = False
    pending: Reservation | None = None
    position: Position | None = None

    @property
    def equity(self) -> D:
        p = self.position
        if not p:
            return self.cash
        gross = p.sign * (p.exit_value + p.mark * p.remaining - p.entry_value)
        return p.opening_cash + gross - p.fees + p.funding

    @property
    def active(self) -> Reservation | None:
        return self.position.order if self.position else self.pending

    def account(self, *, recheck=False) -> Account:
        occupied = bool(self.position or (self.pending and not recheck))
        return Account(
            self.cash,
            self.daily_loss,
            self.streak,
            occupied,
            self.halted or self.last_ms < self.blocked_until,
        )

    def cancel(self, reason: str, facts: list) -> None:
        if self.pending:
            facts.append(
                dict(
                    kind="order",
                    order_id=self.pending.order_id,
                    status="CANCELED",
                    reason=reason,
                    unfilled=self.pending.quantity,
                )
            )
            self.pending = None

    def advance(self, at: int, facts: list) -> None:
        if at < self.last_ms:
            raise ValueError("out of order event")
        if at // DAY_MS != self.last_ms // DAY_MS:
            self.day_start = self.equity
            self.daily_loss, self.streak = D(0), 0
        self.last_ms = at
        if self.pending and at - self.pending.created_ms >= ENTRY_TTL_MS:
            self.cancel("expired", facts)

    def scan(self, markets: tuple[MarketSnapshot, ...], strategy: Strategy, facts: list):
        at = self.last_ms
        boundary = markets[0].boundary
        if (
            tuple(m.quote.symbol for m in markets) != SYMBOLS
            or boundary <= self.last_boundary
            or any(m.boundary != boundary for m in markets)
        ):
            raise ValueError("inconsistent universe or boundary")
        for market in markets:
            market.quote.check_time(at)
            if at - market.last_at_ms > MAX_AGE_MS:
                raise ValueError("stale last price")
        self.last_boundary = boundary
        for m in markets:
            q, rules = m.quote, m.rules
            signal = analyze(m, strategy)
            decision = dict(
                kind="decision",
                symbol=q.symbol,
                signal=signal,
                agent=None,
                risk="not_applicable",
                action=FLAT,
            )
            facts.append(decision)
            if signal.side == FLAT:
                continue
            if at - boundary > SCAN_WINDOW_MS:
                decision.update(risk="late_signal")
                continue
            if (
                self.position
                and self.position.order.plan.symbol == q.symbol
                and signal.side != self.position.order.plan.side
                and self.position.remaining
            ):
                self.position.trigger("reversal", at, facts)
                decision.update(action="REDUCE_ONLY", risk="pending_exit_check")
                continue
            price = (q.book.asks if signal.side == LONG else q.book.bids)[0].price
            stop, target = bracket(price, rules.tick_size, signal.side, strategy)
            plan = Plan(q.symbol, signal.side, price, stop, target)
            verdict = assess(plan, self.account(), rules, q)
            decision.update(plan=plan, risk=verdict.reason)
            if verdict.reason != "allow":
                continue
            oid = f"{boundary}/{q.symbol}/entry"
            self.pending = Reservation(
                oid, plan, rules, at, q.book.update_id, verdict.quantity, verdict.estimated_loss
            )
            decision.update(action="PENDING", order_id=oid)
            facts.append(dict(kind="order", order_id=oid, status="NEW", intent=self.pending))

    def on_quote(self, q: Quote, facts: list) -> None:
        at = self.last_ms
        q.check_time(at)
        order = self.active
        if not order:
            return
        if order.plan.symbol != q.symbol:
            raise ValueError("wrong monitor symbol")
        order.rules.check_book(q.book)
        if self.pending:
            if (
                min(q.mark_at_ms, q.book.observed_at_ms) > order.created_ms
                and q.book.update_id > order.book_id
            ):
                self.enter(order, q, facts)
            return
        p = self.position
        if not p.remaining:
            return
        if q.mark_at_ms < p.mark_at_ms or q.book.update_id < p.book_id:
            raise ValueError("out of order quote")
        p.observe_funding(q, at)
        p.mark, p.mark_at_ms = q.mark_price, q.mark_at_ms
        if p.exit_reason:
            if q.book.update_id > p.book_id and q.book.observed_at_ms > p.exit_after_ms:
                self.reduce(p, q, facts)
        elif (p.mark - order.plan.stop) * p.sign <= 0:
            p.trigger("stop_loss", at, facts)
        elif (p.mark - order.plan.target) * p.sign >= 0:
            p.trigger("take_profit", at, facts)
        p.book_id = q.book.update_id

    def enter(self, order: Reservation, q: Quote, facts: list):
        buy = order.plan.side == LONG
        match = preview(q.book, order.rules, buy, order.quantity)
        if not match.fills:
            self.cancel("no_liquidity", facts)
            return
        verdict = assess(
            order.plan,
            self.account(recheck=True),
            order.rules,
            q,
            actual=match.quantity,
            prices=tuple(f.price for f in match.fills),
        )
        if verdict.reason != "allow" or verdict.quantity > order.quantity:
            self.cancel(verdict.reason if verdict.reason != "allow" else "size_increase", facts)
            return
        # Commit protection and actual position in the same transition as the entry fills.
        self.position = Position(
            order,
            self.last_ms,
            match.quantity,
            match.quantity,
            match.value,
            q.mark_price,
            q.book.update_id,
            q.mark_at_ms,
            q.next_funding_time_ms,
            match.fee,
            verdict.estimated_loss,
            self.cash,
            funding_schedule_ms=q.funding_schedule_ms,
            funding_schedule_complete=q.funding_schedule_complete,
        )
        self.pending = None
        self.cash -= match.fee
        record_match(facts, order.order_id, order.order_id, order.quantity, buy, match, "entry")
        facts.append(
            dict(
                kind="protection",
                entry_id=order.order_id,
                quantity=match.quantity,
                stop=order.plan.stop,
                target=order.plan.target,
                risk=verdict,
            )
        )

    def reduce(self, p: Position, q: Quote, facts: list):
        buy = p.order.plan.side == SHORT
        match = preview(q.book, p.order.rules, buy, p.remaining)
        oid = f"{p.order.order_id}/exit/{q.book.update_id}"
        if not match.fills:
            facts.append(
                dict(
                    kind="order",
                    order_id=oid,
                    status="CANCELED",
                    reason="no_liquidity",
                    unfilled=p.remaining,
                )
            )
            return
        reduce_only(p.order.plan.side, buy, p.remaining, match.quantity, p.order.rules)
        record_match(facts, oid, p.order.order_id, p.remaining, buy, match, p.exit_reason)
        p.exit_value += match.value
        p.fees += match.fee
        p.remaining -= match.quantity
        self.cash = p.opening_cash + p.net
        if not p.remaining:
            p.closed_ms = self.last_ms
            self.finalize(p, facts)

    def settle(self, rows: tuple[Funding, ...], facts: list):
        p = self.position
        if not p or not p.due or not rows:
            raise ValueError("no matching liability or settlement")
        due = p.due[0]
        if not due.schedule_complete or not due.schedule_ms:
            raise ValueError("incomplete funding schedule")
        if (
            len(rows) != len(due.schedule_ms)
            or any(b.time_ms <= a.time_ms for a, b in pairwise(rows))
        ):
            raise ValueError("missing or duplicate settlement")
        for index, row in enumerate(rows):
            expected_second = due.schedule_ms[index] // 1000
            if (
                row.symbol != p.order.plan.symbol
                or row.time_ms < due.start_ms
                or row.time_ms // 1000 != expected_second
                or row.time_ms > self.last_ms
            ):
                raise ValueError("unexpected funding event")
            amount = -p.sign * due.quantity * row.mark_price * row.rate
            p.funding += amount
            self.cash = p.opening_cash + p.net
            facts.append(
                dict(
                    kind="funding",
                    entry_id=p.order.order_id,
                    amount=amount,
                    time_ms=row.time_ms,
                    quantity=due.quantity,
                )
            )
        p.due.pop(0)
        self.finalize(p, facts)

    def finalize(self, p: Position, facts: list):
        if p.remaining or p.due:
            return
        net = p.net
        self.daily_loss += max(D(0), -net)
        self.streak = self.streak + 1 if net < 0 else 0
        facts.append(
            dict(
                kind="trade",
                entry_id=p.order.order_id,
                symbol=p.order.plan.symbol,
                side=p.order.plan.side,
                entered_ms=p.entered_ms,
                closed_ms=p.closed_ms,
                quantity=p.original,
                reason=p.exit_reason,
                gross=p.gross,
                fees=p.fees,
                funding=p.funding,
                net=net,
                estimated_loss=p.estimated_loss,
                over_estimate=-net > p.estimated_loss,
                over_budget=-net > RISK,
            )
        )
        self.position = None

    def brakes(self, facts: list):
        if WALLET - self.equity >= MAX_LOSS:
            self.halted = True
        if self.halted or self.day_start - self.equity >= DAY_LIMIT:
            self.blocked_until = max(self.blocked_until, (self.last_ms // DAY_MS + 1) * DAY_MS)
            self.cancel("loss_limit", facts)
            if self.position:
                self.position.trigger("loss_limit", self.last_ms, facts)


def record_match(
    facts: list, oid: str, entry_id: str, requested: D, buy: bool, match: Match, reason: str
) -> None:
    partial = match.quantity < requested
    facts.append(
        dict(
            kind="order",
            order_id=oid,
            entry_id=entry_id,
            reason=reason,
            status="PARTIAL_CANCELED" if partial else "FILLED",
            requested=requested,
            filled=match.quantity,
            unfilled=requested - match.quantity,
        )
    )
    for index, fill in enumerate(match.fills):
        facts.append(
            dict(
                kind="fill",
                order_id=oid,
                fill_id=f"{oid}/{index}",
                side="BUY" if buy else "SELL",
                fill=fill,
            )
        )
