from dataclasses import replace
from decimal import Decimal as D

import pytest

from mavoryx.__main__ import replay
from mavoryx.market.models import BAR_MS, SYNTHETIC, Funding
from mavoryx.paper import DAY_MS, ENTRY_TTL_MS
from mavoryx.report import report
from mavoryx.risk import WALLET
from mavoryx.scenario import START, quote, scan
from mavoryx.storage import Fault, Ledger


@pytest.fixture
def ledger(tmp_path):
    with Ledger(tmp_path / "test.sqlite3", SYNTHETIC) as db:
        yield db


def add_quote(ledger, offset, price, **args):
    at = START + offset
    return ledger.add(at, quote(at, price, **args))


def test_replay_pnl_and_duplicate_events(ledger):
    replay(ledger)
    initial = report(ledger)
    replay(ledger)
    assert report(ledger) == initial
    assert (initial["events"], initial["trades"], initial["fills"]) == (9, 2, 5)
    assert initial["risk_rejections"] == {"below_notional": 2}
    assert initial["win_rate"] == D("0.5")
    assert initial["fees_usdt"] == D("0.04277290")
    assert initial["cash_usdt"] == initial["equity_usdt"] == D("79.91362710")
    assert initial["max_drawdown_fraction"] > 0 and initial["mean_win_to_loss"] < 1
    assert initial["by_symbol"]["SOLUSDT"]["net"] == initial["net_usdt"]
    assert initial["funding_usdt"] == 0 and not initial["agent_enabled"]
    assert initial["pending"] is initial["position"] is None
    trades = initial["recent_trades"]
    assert [t["reason"] for t in trades] == ["take_profit", "stop_loss"]
    facts = [fact for _, result in ledger.results() for fact in result["facts"]]
    assert len({f["fill_id"] for f in facts if f["kind"] == "fill"}) == 5
    assert sum(f.get("status") == "PARTIAL_CANCELED" for f in facts) == 2
    assert [D(t["net"]) for t in trades] == [D(".267696"), D("-.35406890")]


def test_reservation_excludes_second_signal_and_survives_copy(ledger):
    facts = ledger.add(START + 1000, scan(active=("ETHUSDT", "SOLUSDT")))
    assert facts[-1]["risk"] == "position_or_order_exists"
    assert ledger.state.pending.plan.symbol == "ETHUSDT"
    assert ledger.state.position is None
    snapshot = ledger.state
    snapshot.pending = None
    assert ledger.state.pending
    with pytest.raises(ValueError):
        add_quote(ledger, 3000, "60.60")
    assert ledger.count == 1
    add_quote(ledger, 3000, "1515", symbol="ETHUSDT")
    assert ledger.state.position.order.plan.symbol == "ETHUSDT"
    assert ledger.state.position.remaining == D(".018")


def test_new_book_required_for_entry_and_trigger_not_fill(ledger):
    ledger.add(START + 1000, scan())
    add_quote(ledger, 1000, "60.60")
    assert ledger.state.pending and ledger.state.cash == 80
    add_quote(ledger, 3000, "60.60")
    opened = ledger.state
    assert opened.position and opened.cash == D("79.98635375")
    assert add_quote(ledger, 3000, "60.60") == []
    trigger = add_quote(ledger, 8000, "60.01")
    assert [item["kind"] for item in trigger] == ["trigger"]
    assert ledger.state.position.exit_reason == "stop_loss"
    q = quote(START + 9000, "60.60")
    ledger.add(START + 9000, replace(q, book=replace(q.book, update_id=START + 8000)))
    assert ledger.state.position.remaining == opened.position.remaining
    facts = add_quote(ledger, 10000, "60.80", size="0.01")
    assert facts[0]["reason"] == "no_liquidity"
    assert ledger.state.position.remaining == opened.position.remaining
    add_quote(ledger, 11000, "60.50")
    assert ledger.state.position is None
    assert report(ledger)["recent_trades"][0]["reason"] == "stop_loss"


@pytest.mark.parametrize(
    "offset,price,size,reason",
    [
        (ENTRY_TTL_MS + 1000, "60.60", "5", "expired"),
        (3000, "60.60", "0.10", "below_minimum"),
        (3000, "60.60", "0.01", "no_liquidity"),
        (3000, "60.90", "5", "price_drift"),
    ],
)
def test_cancel_unsafe_entry(ledger, offset, price, size, reason):
    ledger.add(START + 1000, scan())
    facts = add_quote(ledger, offset, price, size=size)
    assert facts[0]["status"] == "CANCELED" and facts[0]["reason"] == reason
    assert ledger.state.active is None and ledger.state.cash == WALLET
    assert ledger.add(START + 1000, scan()) == []


def test_late_start_only_observes(ledger):
    windows = []
    at = START + 61000
    for m in scan():
        q = quote(at, str(m.last_price), symbol=m.quote.symbol)
        windows.append(replace(m, quote=q, last_at_ms=at))
    facts = ledger.add(at, tuple(windows))
    assert facts[-1]["risk"] == "late_signal" and ledger.state.active is None
    with pytest.raises(ValueError):
        ledger.add(START + BAR_MS + 15000, scan(START + BAR_MS))


def test_reversal_cannot_flip(ledger):
    ledger.add(START + 1000, scan())
    add_quote(ledger, 3000, "60.60")
    ledger.add(START + BAR_MS + 1000, scan(START + BAR_MS, up=False))
    assert ledger.state.position.exit_reason == "reversal"
    add_quote(ledger, BAR_MS + 3000, "60.50")
    assert ledger.state.active is None and report(ledger)["trades"] == 1


def test_fault_cancels_pending_but_existing_protection_continues(ledger):
    ledger.add(START + 1000, scan())
    fault = Fault("quote", "TimeoutError")
    ledger.add(START + 2000, fault)
    assert ledger.state.active is None
    add_quote(ledger, 3000, "60.60")
    assert ledger.state.active is None
    ledger.add(START + BAR_MS + 1000, scan(START + BAR_MS))
    add_quote(ledger, BAR_MS + 3000, "60.60")
    ledger.add(START + BAR_MS + 4000, fault)
    assert ledger.state.account().halted
    add_quote(ledger, BAR_MS + 5000, "59.00")
    add_quote(ledger, BAR_MS + 7000, "58.00")
    assert ledger.state.active is None and report(ledger)["recent_trades"][0]["over_budget"]


@pytest.mark.parametrize(
    "up,rate,sign", [(True, "0.0003", -1), (True, "-0.0003", 1), (False, "0.0003", 1)]
)
def test_funding_actual_rate_and_dedup(ledger, up, rate, sign):
    due = START + 120000
    px = "60.60" if up else "59.40"
    ledger.add(START + 1000, scan(up=up, due=due))
    add_quote(ledger, 3000, px, due=due)
    before = ledger.state.cash
    add_quote(ledger, 120900, px)
    assert ledger.state.position.due
    rows = (Funding("SOLUSDT", due + 2, D(rate), D("60.02")),)
    ledger.add(due + 4000, rows)
    expected = sign * ledger.state.position.original * D("60.02") * abs(D(rate))
    assert ledger.state.cash == before + expected
    assert not ledger.state.position.due
    assert ledger.add(due + 5000, rows) == []
    assert report(ledger)["funding_usdt"] == expected


def test_missing_settlement_does_not_block_exit_or_finalize_early(ledger):
    due = START + 120000
    ledger.add(START + 1000, scan(due=due))
    add_quote(ledger, 3000, "60.60", due=due)
    add_quote(ledger, 120002, "59.00", due=due)
    add_quote(ledger, 121000, "59.00", due=due)
    assert ledger.state.position.remaining == 0 and len(ledger.state.position.due) == 1
    assert report(ledger)["settlement_pending"] and report(ledger)["trades"] == 0
    row = Funding("SOLUSDT", due + 2, D(".001"), D("59.5"))
    for wrong in [
        (row, row),
        (replace(row, symbol="BTCUSDT"),),
        (replace(row, time_ms=due + 2000),),
    ]:
        with pytest.raises(ValueError):
            ledger.add(due + 3000, wrong)
    assert ledger.state.active
    ledger.add(due + 4000, (row,))
    assert ledger.state.active is None and report(ledger)["trades"] == 1
    trade = report(ledger)["recent_trades"][0]
    assert D(trade["net"]) == ledger.state.cash - WALLET


def test_multi_settlement_batch_waits_for_complete_history_and_deduplicates(ledger):
    first_due = START + 120000
    second_due = first_due + 28_800_000
    next_due = second_due + 28_800_000
    schedule = (first_due, second_due, next_due)
    ledger.add(START + 1000, scan(due=first_due))
    add_quote(ledger, 3000, "60.60", due=first_due, funding_schedule=schedule)
    add_quote(
        ledger,
        second_due - START + 900,
        "60.60",
        due=next_due,
        funding_schedule=schedule,
    )
    assert len(ledger.state.position.due) == 1
    add_quote(
        ledger,
        second_due - START + 2000,
        "59.00",
        due=next_due,
        funding_schedule=schedule,
    )
    add_quote(
        ledger,
        second_due - START + 4000,
        "59.00",
        due=next_due,
        funding_schedule=schedule,
    )
    assert ledger.state.position.remaining == 0
    assert report(ledger)["trades"] == 0
    before_settlement = ledger.state.cash

    first = Funding("SOLUSDT", first_due + 2, D(".001"), D("60"))
    second = Funding("SOLUSDT", second_due + 2, D(".001"), D("59"))
    expected = -(D("60") + D("59")) * ledger.state.position.original * D(".001")

    with pytest.raises(ValueError):
        ledger.add(second_due + 5000, (first,))
    assert ledger.state.cash == before_settlement
    assert len(ledger.state.position.due) == 1
    assert report(ledger)["trades"] == 0

    facts = ledger.add(second_due + 6000, (first, second))
    assert [fact["kind"] for fact in facts] == ["funding", "funding", "trade"]
    assert [D(fact["amount"]) for fact in facts[:2]] == [D("-.02700"), D("-.02655")]
    assert ledger.state.cash == before_settlement + expected
    assert ledger.state.position is None
    assert report(ledger)["funding_usdt"] == expected
    assert report(ledger)["trades"] == 1

    assert ledger.add(second_due + 7000, (first, second)) == []
    assert ledger.state.cash == before_settlement + expected


def test_funding_settlement_accepts_late_observation_after_legal_row(ledger):
    due = START + 120000
    ledger.add(START + 1000, scan(due=due))
    add_quote(ledger, 3000, "60.60", due=due)
    add_quote(ledger, 123000, "59.00", due=due)
    add_quote(ledger, 125000, "59.00", due=due)
    assert ledger.state.position.remaining == 0
    before = ledger.state.cash
    row = Funding("SOLUSDT", due + 2, D(".001"), D("59"))
    facts = ledger.add(due + 5000, (row,))
    assert ledger.state.position is None
    assert [D(fact["amount"]) for fact in facts if fact["kind"] == "funding"] == [D("-.02655")]
    assert report(ledger)["funding_usdt"] == D("-.02655")
    assert ledger.state.cash == before + D("-.02655")


def test_funding_batch_rejects_missing_middle_settlement(ledger):
    first_due = START + 120000
    second_due = first_due + 28_800_000
    third_due = second_due + 28_800_000
    next_due = third_due + 28_800_000
    schedule = (first_due, second_due, third_due, next_due)
    ledger.add(START + 1000, scan(due=first_due))
    add_quote(ledger, 3000, "60.60", due=first_due, funding_schedule=schedule)
    add_quote(
        ledger,
        third_due - START + 500,
        "59.00",
        due=next_due,
        funding_schedule=schedule,
    )
    add_quote(
        ledger,
        third_due - START + 2000,
        "59.00",
        due=next_due,
        funding_schedule=schedule,
    )
    assert ledger.state.position.remaining == 0
    before = ledger.state.cash
    first = Funding("SOLUSDT", first_due + 2, D(".001"), D("60"))
    third = Funding("SOLUSDT", third_due + 2, D(".001"), D("59"))
    with pytest.raises(ValueError):
        ledger.add(third_due + 3000, (first, third))
    assert ledger.state.cash == before
    assert ledger.state.position is not None
    assert report(ledger)["trades"] == 0


@pytest.mark.parametrize("interval", [4 * 60 * 60 * 1000, 8 * 60 * 60 * 1000])
def test_funding_explicit_schedule_supports_four_and_eight_hours(ledger, interval):
    first_due = START + 120000
    second_due = first_due + interval
    next_due = second_due + interval
    schedule = (first_due, second_due, next_due)
    ledger.add(START + 1000, scan(due=first_due))
    add_quote(ledger, 3000, "60.60", due=first_due, funding_schedule=schedule)
    add_quote(
        ledger,
        second_due - START + 500,
        "59.00",
        due=next_due,
        funding_schedule=schedule,
    )
    add_quote(
        ledger,
        second_due - START + 2000,
        "59.00",
        due=next_due,
        funding_schedule=schedule,
    )
    before = ledger.state.cash
    rows = (
        Funding("SOLUSDT", first_due + 2, D(".001"), D("60")),
        Funding("SOLUSDT", second_due + 2, D(".001"), D("59")),
    )
    facts = ledger.add(second_due + 3000, rows)
    assert [D(fact["amount"]) for fact in facts if fact["kind"] == "funding"] == [
        D("-.02700"),
        D("-.02655"),
    ]
    assert ledger.state.position is None
    assert ledger.state.cash == before - D(".05355")


def test_funding_explicit_uneven_schedule_rejects_missing_middle_then_fills(ledger):
    first_due = START + 120000
    second_due = first_due + 4 * 60 * 60 * 1000
    third_due = second_due + 7 * 60 * 60 * 1000
    next_due = third_due + 2 * 60 * 60 * 1000
    schedule = (first_due, second_due, third_due, next_due)
    ledger.add(START + 1000, scan(due=first_due))
    add_quote(ledger, 3000, "60.60", due=first_due, funding_schedule=schedule)
    add_quote(
        ledger,
        third_due - START + 500,
        "59.00",
        due=next_due,
        funding_schedule=schedule,
    )
    add_quote(
        ledger,
        third_due - START + 2000,
        "59.00",
        due=next_due,
        funding_schedule=schedule,
    )
    before = ledger.state.cash
    first = Funding("SOLUSDT", first_due + 2, D(".001"), D("60"))
    third = Funding("SOLUSDT", third_due + 2, D(".001"), D("59"))
    with pytest.raises(ValueError):
        ledger.add(third_due + 3000, (first, third))
    assert ledger.state.cash == before
    second = Funding("SOLUSDT", second_due + 2, D(".001"), D("59"))
    facts = ledger.add(third_due + 4000, (first, second, third))
    assert len([fact for fact in facts if fact["kind"] == "funding"]) == 3
    assert ledger.state.position is None


def test_funding_without_complete_schedule_is_rejected(ledger):
    due = START + 120000
    ledger.add(START + 1000, scan(due=due))
    add_quote(ledger, 3000, "60.60", due=due, funding_schedule=(), funding_schedule_complete=False)
    add_quote(ledger, 123000, "59.00", due=due, funding_schedule=(), funding_schedule_complete=False)
    add_quote(ledger, 125000, "59.00", due=due, funding_schedule=(), funding_schedule_complete=False)
    row = Funding("SOLUSDT", due + 2, D(".001"), D("59"))
    with pytest.raises(ValueError):
        ledger.add(due + 5000, (row,))
    assert ledger.state.position is None or ledger.state.position.due


def test_streak_and_utc_day_limit(ledger):
    for i in range(3):
        start = i * BAR_MS
        ledger.add(START + start + 1000, scan(START + start))
        add_quote(ledger, start + 3000, "60.60")
        add_quote(ledger, start + 8000, "60.00")
        add_quote(ledger, start + 10000, "60.30")
    assert ledger.state.streak == 3 and ledger.state.daily_loss < D("0.80")
    facts = ledger.add(START + 3 * BAR_MS + 1000, scan(START + 3 * BAR_MS))
    assert facts[-1]["risk"] == "daily_limit"
    new_day = (START // DAY_MS + 1) * DAY_MS
    ledger.add(new_day + 1000, scan(new_day, due=new_day + 3_600_000))
    assert ledger.state.pending and ledger.state.streak == ledger.state.daily_loss == 0


def test_total_loss_brake_keeps_reducing(ledger):
    ledger.add(START + 1000, scan())
    add_quote(ledger, 3000, "60.60")
    add_quote(ledger, 5000, "48.00")
    assert ledger.state.halted
    add_quote(ledger, 7000, "47.00")
    assert ledger.state.active is None
    new_day = (START // DAY_MS + 1) * DAY_MS
    facts = ledger.add(new_day + 1000, scan(new_day, due=new_day + 3_600_000))
    assert facts[-1]["risk"] == "halted" and ledger.state.halted


def test_ledger_reports_reserved_then_occupied_margin(ledger):
    ledger.add(START + 1000, scan())
    initial = report(ledger)
    assert initial["pending_notional_usdt"] == D("60.61") * D(".45")
    assert initial["available_usdt"] == WALLET - initial["pending_notional_usdt"]
    add_quote(ledger, 3000, "60.60")
    entered = report(ledger)
    assert entered["margin_usdt"] == D("60.65") * D(".45")
    assert entered["unrealized_usdt"] == D("-.05") * D(".45")
    assert entered["available_usdt"] == entered["equity_usdt"] - entered["margin_usdt"]
    assert entered["pending_notional_usdt"] == 0
    assert entered["slippage_usdt"] == D(".04") * D(".45")


@pytest.mark.parametrize(
    "up,first,parts",
    [
        (True, 10, [16, 5, 5, 18, 1]),
        (False, 43, [5, 15, 12, 1, 12, 6]),
    ],
)
def test_multiple_levels_reconcile_exact_cashflows(ledger, up, first, parts):
    from mavoryx.market.models import Level

    ledger.add(START + 1000, scan(up=up))
    q = quote(START + 3000, "60.60" if up else "59.40")
    # Multiple entry prices produce a repeating average. Exit cost must still sum exactly.
    levels = (
        Level(D("60.61" if up else "59.39"), first * D(".04")),
        Level(D("60.62" if up else "59.38"), D("2.00")),
    )
    book = replace(q.book, asks=levels) if up else replace(q.book, bids=levels)
    ledger.add(START + 3000, replace(q, book=book))
    assert ledger.state.position is not None
    price = "62" if up else "58"
    add_quote(ledger, 5000, price)
    for n, size in enumerate(parts):
        add_quote(ledger, 7000 + n * 2000, price, size=size * D(".04"))
    assert ledger.state.active is None
    signed_qty, gross, fees = D(0), D(0), D(0)
    for _, result in ledger.results():
        for fact in result["facts"]:
            if fact["kind"] != "fill":
                continue
            fill = fact["fill"]
            qty = D(fill["quantity"]) * (1 if fact["side"] == "BUY" else -1)
            signed_qty += qty
            gross -= qty * D(fill["price"])
            fees += D(fill["fee"])
    trade = report(ledger)["recent_trades"][0]
    assert signed_qty == 0
    assert D(trade["fees"]) == fees
    assert D(trade["gross"]) == gross
    assert D(trade["net"]) == gross - fees
    assert ledger.state.cash == WALLET + gross - fees
