"""Acceptance checks for the explicit funding schedule contract in 9edd1c4."""
from decimal import Decimal as D

import pytest

from mavoryx.market.models import Funding, SYNTHETIC
from mavoryx.report import report
from mavoryx.scenario import START, quote, scan
from mavoryx.storage import Ledger

FOUR_HOURS_MS = 14_400_000
EIGHT_HOURS_MS = 28_800_000


def open_position(ledger, schedule, observed_at):
    first_due = schedule[0]
    next_due = next(value for value in schedule if value > observed_at)
    ledger.add(START + 1_000, scan(due=first_due))
    ledger.add(
        START + 3_000,
        quote(START + 3_000, "60.60", due=first_due, funding_schedule=schedule),
    )
    ledger.add(
        observed_at,
        quote(observed_at, "60.60", due=next_due, funding_schedule=schedule),
    )
    return ledger.state.cash


def test_explicit_eight_hour_three_settlement_amounts_and_idempotency(tmp_path):
    first = START + 120_000
    second = first + EIGHT_HOURS_MS
    third = second + EIGHT_HOURS_MS
    next_due = third + EIGHT_HOURS_MS
    schedule = (first, second, third, next_due)
    database = tmp_path / "p0-three-settlement.sqlite3"

    with Ledger(database, SYNTHETIC) as ledger:
        before = open_position(ledger, schedule, third + 5_000)
        rows = (
            Funding("SOLUSDT", first + 2, D("0.001"), D("60")),
            Funding("SOLUSDT", second + 2, D("0.001"), D("59")),
            Funding("SOLUSDT", third + 2, D("0.001"), D("59")),
        )
        facts = ledger.add(third + 6_000, rows)
        amounts = [D(item["amount"]) for item in facts if item["kind"] == "funding"]
        assert amounts == [D("-0.02700"), D("-0.02655"), D("-0.02655")]
        assert sum(amounts, D(0)) == D("-0.08010")
        assert ledger.state.cash == before + D("-0.08010")
        settled_cash = ledger.state.cash
        assert ledger.add(third + 7_000, rows) == []
        assert ledger.state.cash == settled_cash


def test_explicit_four_hour_schedule_settles_all_rows(tmp_path):
    first = START + 120_000
    second = first + FOUR_HOURS_MS
    next_due = second + FOUR_HOURS_MS
    schedule = (first, second, next_due)
    with Ledger(tmp_path / "p0-four-hour.sqlite3", SYNTHETIC) as ledger:
        before = open_position(ledger, schedule, second + 5_000)
        rows = (
            Funding("SOLUSDT", first + 2, D("0.001"), D("60")),
            Funding("SOLUSDT", second + 2, D("0.001"), D("59")),
        )
        facts = ledger.add(second + 6_000, rows)
        assert [item["kind"] for item in facts] == ["funding", "funding"]
        assert ledger.state.cash == before - D("0.05355")


def test_explicit_uneven_schedule_rejects_missing_middle_then_fills(tmp_path):
    first = START + 120_000
    second = first + FOUR_HOURS_MS
    third = second + 7 * 60 * 60 * 1000
    next_due = third + 2 * 60 * 60 * 1000
    schedule = (first, second, third, next_due)
    with Ledger(tmp_path / "p0-uneven.sqlite3", SYNTHETIC) as ledger:
        before = open_position(ledger, schedule, third + 5_000)
        row1 = Funding("SOLUSDT", first + 2, D("0.001"), D("60"))
        row2 = Funding("SOLUSDT", second + 2, D("0.001"), D("59"))
        row3 = Funding("SOLUSDT", third + 2, D("0.001"), D("58"))
        with pytest.raises(ValueError):
            ledger.add(third + 6_000, (row1, row3))
        assert ledger.state.cash == before
        facts = ledger.add(third + 7_000, (row1, row2, row3))
        assert len([item for item in facts if item["kind"] == "funding"]) == 3


def test_late_observation_second_does_not_replace_settlement_second(tmp_path):
    first = START + 120_000
    second = first + EIGHT_HOURS_MS
    third = second + EIGHT_HOURS_MS
    next_due = third + EIGHT_HOURS_MS
    schedule = (first, second, third, next_due)
    with Ledger(tmp_path / "p0-observation-offset.sqlite3", SYNTHETIC) as ledger:
        before = open_position(ledger, schedule, third + 5_000)
        rows = (
            Funding("SOLUSDT", first + 2, D("0.001"), D("60")),
            Funding("SOLUSDT", second + 2, D("0.001"), D("59")),
            Funding("SOLUSDT", third + 2, D("0.001"), D("59")),
        )
        facts = ledger.add(third + 6_000, rows)
        assert len([item for item in facts if item["kind"] == "funding"]) == 3
        assert ledger.state.cash == before - D("0.08010")


def test_incomplete_schedule_stays_pending_across_restart_until_complete_snapshot(tmp_path):
    first = START + 120_000
    second = first + FOUR_HOURS_MS
    next_due = second + FOUR_HOURS_MS
    schedule = (first, second, next_due)
    database = tmp_path / "p0-incomplete-restart.sqlite3"
    rows = (
        Funding("SOLUSDT", first + 2, D("0.001"), D("60")),
        Funding("SOLUSDT", second + 2, D("0.001"), D("59")),
    )

    with Ledger(database, SYNTHETIC) as ledger:
        ledger.add(START + 1_000, scan(due=first))
        ledger.add(
            START + 3_000,
            quote(
                START + 3_000,
                "60.60",
                due=first,
                funding_schedule=(),
                funding_schedule_complete=False,
            ),
        )
        observed_at = second + 5_000
        ledger.add(
            observed_at,
            quote(
                observed_at,
                "60.60",
                due=next_due,
                funding_schedule=(),
                funding_schedule_complete=False,
            ),
        )
        before = ledger.state.cash
        with pytest.raises(ValueError):
            ledger.add(observed_at + 1_000, rows)
        assert ledger.state.cash == before

    with Ledger(database, SYNTHETIC) as reopened:
        assert reopened.state.position is not None
        reopened.add(
            second + 7_000,
            quote(second + 7_000, "60.60", due=next_due, funding_schedule=schedule),
        )
        facts = reopened.add(second + 8_000, rows)
        assert [item["kind"] for item in facts] == ["funding", "funding"]
        assert report(reopened)["funding_usdt"] == D("-0.05355")


def test_malformed_or_incomplete_schedule_fails_closed(tmp_path):
    first = START + 120_000
    second = first + FOUR_HOURS_MS
    with pytest.raises(ValueError):
        quote(
            START + 3_000,
            "60.60",
            due=first,
            funding_schedule=(second, first),
            funding_schedule_complete=True,
        )

    database = tmp_path / "p0-incomplete.sqlite3"
    with Ledger(database, SYNTHETIC) as ledger:
        ledger.add(START + 1_000, scan(due=first))
        ledger.add(
            START + 3_000,
            quote(
                START + 3_000,
                "60.60",
                due=first,
                funding_schedule=(),
                funding_schedule_complete=False,
            ),
        )
        observed_at = second + 5_000
        ledger.add(
            observed_at,
            quote(
                observed_at,
                "60.60",
                due=second + FOUR_HOURS_MS,
                funding_schedule=(),
                funding_schedule_complete=False,
            ),
        )
        with pytest.raises(ValueError):
            ledger.add(
                observed_at + 1_000,
                (Funding("SOLUSDT", first + 2, D("0.001"), D("60")),),
            )
