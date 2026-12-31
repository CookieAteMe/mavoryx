"""P0 funding settlement reproducer and boundary acceptance checks."""
from decimal import Decimal as D

import pytest

from mavoryx.market.models import Funding, SYNTHETIC
from mavoryx.report import report
from mavoryx.scenario import START, quote, scan
from mavoryx.storage import Ledger


EIGHT_HOURS_MS = 28_800_000
FOUR_HOURS_MS = 14_400_000


def reference_case():
    """Exact arithmetic fixture transcribed from the original reported reproduction."""
    opening_cash = D("79.54755625")
    quantity = D("0.5")
    first = -quantity * D("59.5") * D("0.0005")
    second = -quantity * D("59") * D("0.001")
    return {
        "full_funding": first + second,
        "full_cash": opening_cash + first + second,
        "partial_funding": first,
        "partial_cash": opening_cash + first,
        "missing_later": -second,
    }


def open_multi_due_position(ledger, observation_delay_ms):
    first_due = START + 120_000
    second_due = first_due + EIGHT_HOURS_MS
    third_due = second_due + EIGHT_HOURS_MS
    next_due = third_due + EIGHT_HOURS_MS
    ledger.add(START + 1_000, scan(due=first_due))
    ledger.add(START + 3_000, quote(START + 3_000, "60.60", due=first_due))
    observation_at = third_due + observation_delay_ms
    ledger.add(observation_at, quote(observation_at, "60.60", due=next_due))
    assert ledger.state.position is not None
    assert len(ledger.state.position.due) == 1
    rows = (
        Funding("SOLUSDT", first_due + 2, D("0.0001"), D("60")),
        Funding("SOLUSDT", second_due + 2, D("0.0002"), D("59.5")),
        Funding("SOLUSDT", third_due + 2, D("0.0003"), D("59")),
    )
    return observation_at, rows


def test_reported_original_p0_reference_arithmetic_is_exact():
    result = reference_case()
    assert result == {
        "full_funding": D("-0.0443750"),
        "full_cash": D("79.50318125"),
        "partial_funding": D("-0.0148750"),
        "partial_cash": D("79.53268125"),
        "missing_later": D("0.029500"),
    }


def test_reported_three_settlement_closed_fixture_arithmetic_is_exact():
    quantity = D("0.45")
    amounts = tuple(-quantity * mark * D("0.001") for mark in (D("60"), D("59"), D("59")))
    assert amounts == (D("-0.02700"), D("-0.02655"), D("-0.02655"))
    assert sum(amounts, D(0)) == D("-0.08010")
    assert D("79.21258775") + sum(amounts, D(0)) == D("79.13248775")


def test_delayed_complete_batch_follows_partial_fetch_and_retry_is_idempotent(tmp_path):
    """A partial history is rejected, then a later complete set settles exactly once."""
    database = tmp_path / "p0-delayed.sqlite3"
    with Ledger(database, SYNTHETIC) as ledger:
        at, rows = open_multi_due_position(ledger, observation_delay_ms=900)
        before = ledger.state.cash
        first_only = (rows[0],)
        with pytest.raises(ValueError):
            ledger.add(at + 1_000, first_only)
        assert ledger.state.cash == before
        assert len(ledger.state.position.due) == 1

    with Ledger(database, SYNTHETIC) as reopened:
        assert len(reopened.state.position.due) == 1
        complete = reopened.add(at + 2_000, rows)
        expected = -reopened.state.position.original * sum(
            (row.mark_price * row.rate for row in rows), D(0)
        )
        after_complete = reopened.state.cash
        assert [item["kind"] for item in complete] == ["funding", "funding", "funding"]
        assert after_complete == before + expected

    with Ledger(database, SYNTHETIC) as reopened:
        duplicate = reopened.add(at + 3_000, rows)
        assert duplicate == []
        assert reopened.state.cash == after_complete


def test_batch_with_missing_middle_settlement_is_rejected(tmp_path):
    database = tmp_path / "p0-missing-middle.sqlite3"
    with Ledger(database, SYNTHETIC) as ledger:
        at, rows = open_multi_due_position(ledger, observation_delay_ms=900)
        before = ledger.state.cash
        first_and_last = (rows[0], rows[2])
        with pytest.raises(ValueError):
            ledger.add(at + 1_000, first_and_last)
        assert ledger.state.cash == before
        assert len(ledger.state.position.due) == 1
        assert report(ledger)["funding_usdt"] == 0


def test_complete_settlement_rows_need_not_match_market_observation_second(tmp_path):
    database = tmp_path / "p0-observation-vs-settlement.sqlite3"
    with Ledger(database, SYNTHETIC) as ledger:
        at, rows = open_multi_due_position(ledger, observation_delay_ms=4_000)
        before = ledger.state.cash
        complete = ledger.add(at + 1_000, rows)
        expected = -ledger.state.position.original * sum(
            (row.mark_price * row.rate for row in rows), D(0)
        )
        assert [item["kind"] for item in complete] == ["funding", "funding", "funding"]
        assert ledger.state.cash == before + expected


def test_reported_closed_position_fixture_matches_funding_and_cash_exactly(tmp_path):
    """Keep the developer's closed-position fixture distinct from other P0 cases."""
    first_due = START + 120_000
    second_due = first_due + EIGHT_HOURS_MS
    next_due = second_due + EIGHT_HOURS_MS
    database = tmp_path / "p0-closed-position-reference.sqlite3"
    with Ledger(database, SYNTHETIC) as ledger:
        ledger.add(START + 1_000, scan(due=first_due))
        ledger.add(START + 3_000, quote(START + 3_000, "60.60", due=first_due))
        add_at = second_due + 900
        ledger.add(add_at, quote(add_at, "60.60", due=next_due))
        close_at = second_due + 2_000
        ledger.add(close_at, quote(close_at, "59.00", due=next_due))
        ledger.add(second_due + 4_000, quote(second_due + 4_000, "59.00", due=next_due))
        before_settlement = ledger.state.cash
        assert before_settlement == D("79.21258775")
        assert ledger.state.position.remaining == 0

        first = Funding("SOLUSDT", first_due + 2, D("0.001"), D("60"))
        second = Funding("SOLUSDT", second_due + 2, D("0.001"), D("59"))
        incomplete = (first,)
        with pytest.raises(ValueError):
            ledger.add(second_due + 5_000, incomplete)
        assert ledger.state.cash == D("79.21258775")

        full = (first, second)
        facts = ledger.add(second_due + 6_000, full)
        assert [item["kind"] for item in facts] == ["funding", "funding", "trade"]
        assert report(ledger)["funding_usdt"] == D("-0.05355")
        assert ledger.state.cash == D("79.15903775")
        assert ledger.add(second_due + 7_000, full) == []
        assert ledger.state.cash == D("79.15903775")


def test_four_hour_schedule_does_not_skip_a_settlement(tmp_path):
    """A variable funding interval must not silently lose a due settlement."""
    first_due = START + 120_000
    second_due = first_due + FOUR_HOURS_MS
    third_due = second_due + FOUR_HOURS_MS
    database = tmp_path / "p0-four-hour-schedule.sqlite3"
    with Ledger(database, SYNTHETIC) as ledger:
        ledger.add(START + 1_000, scan(due=first_due))
        ledger.add(START + 3_000, quote(START + 3_000, "60.60", due=first_due))
        observation_at = second_due + 900
        ledger.add(observation_at, quote(observation_at, "60.60", due=third_due))
        before = ledger.state.cash
        rows = (
            Funding("SOLUSDT", first_due + 2, D("0.001"), D("60")),
            Funding("SOLUSDT", second_due + 2, D("0.001"), D("59")),
        )
        facts = ledger.add(observation_at + 1_000, rows)
        expected = -ledger.state.position.original * D("0.001") * (D("60") + D("59"))
        assert [item["kind"] for item in facts] == ["funding", "funding"]
        assert ledger.state.cash == before + expected
        assert report(ledger)["funding_usdt"] == expected
