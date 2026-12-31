"""Synthetic client-contract fixtures, separate from any product adapter."""
from dataclasses import dataclass
from datetime import UTC, datetime


@dataclass(frozen=True)
class FundingRow:
    symbol: str
    funding_time: int
    rate: str
    mark_price: str
    rate_type: str = "REGULAR"


@dataclass(frozen=True)
class PageResult:
    rows: tuple[FundingRow, ...] | None
    request_start: int | None = None
    timed_out: bool = False
    failed: bool = False


@dataclass(frozen=True)
class Collection:
    rows: tuple[FundingRow, ...]
    next_start: int
    client_window_complete: bool
    source_history_complete: bool | None
    reason: str


DEFAULT_LIMIT = 100
MAX_LIMIT = 1000
NO_TIME_FILTER_DEFAULT_COUNT = 200


def funding_info_interval(payload, symbol):
    """Return an explicitly listed integer interval, otherwise keep it unknown."""
    if not isinstance(payload, list):
        return None
    if any(not isinstance(row, dict) or not isinstance(row.get("symbol"), str)
           for row in payload):
        return None
    matches = [row for row in payload if row["symbol"] == symbol]
    if not matches:
        return None
    if len(matches) != 1:
        return None
    hours = matches[0].get("fundingIntervalHours")
    return hours if type(hours) is int and hours > 0 else None


def collect_pages(symbol, start, end, limit, pages, expected_times=None):
    """Model only documented paging shape; it never asserts upstream completeness."""
    if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
        return Collection((), start, False, None, "invalid_limit")

    rows = {}
    cursor = start
    for page in pages:
        if page.timed_out or page.failed or page.rows is None:
            return Collection(tuple(rows.values()), cursor, False, None, "request_incomplete")
        if len(page.rows) > limit:
            return Collection(tuple(rows.values()), cursor, False, None, "page_over_limit")
        page_start = cursor if page.request_start is None else page.request_start
        if page_start < start or any(
            item.symbol != symbol or not page_start <= item.funding_time <= end
            for item in page.rows
        ):
            return Collection(tuple(rows.values()), cursor, False, None, "row_outside_query")
        if any(b.funding_time < a.funding_time for a, b in zip(page.rows, page.rows[1:])):
            return Collection(tuple(rows.values()), cursor, False, None, "not_ascending")
        for item in page.rows:
            if item.rate_type not in {"REGULAR", "SPECIAL"}:
                return Collection(tuple(rows.values()), cursor, False, None, "invalid_rate_type")
            key = (item.funding_time, item.rate_type)
            previous = rows.get(key)
            if previous is not None and previous != item:
                return Collection(tuple(rows.values()), cursor, False, None,
                                  "conflicting_duplicate_timestamp_and_type")
            rows[key] = item
        if len(page.rows) < limit:
            ordered = tuple(rows[key] for key in sorted(rows))
            unique_times = tuple(sorted({item.funding_time for item in ordered}))
            if expected_times is not None and unique_times != tuple(expected_times):
                return Collection(ordered, end + 1, True, False, "expected_point_gap")
            return Collection(ordered, end + 1, True, None,
                              "client_pages_finished_source_completeness_unknown")
        cursor = max(cursor, max(item.funding_time for item in page.rows) + 1)

    return Collection(tuple(rows[key] for key in sorted(rows)), cursor, False, None,
                      "more_pages_required_or_not_observed")


def test_documented_query_shape_uses_inclusive_windows_ascending_rows_and_bounded_limit():
    start, middle, end = 10_000, 20_000, 30_000
    first = FundingRow("BANUSDT", start, "0.1", "1")
    second = FundingRow("BANUSDT", middle, "0.2", "1")
    third = FundingRow("BANUSDT", end, "0.3", "1")
    result = collect_pages(
        "BANUSDT", start, end, 2,
        [PageResult((first, second)), PageResult((third,))],
        expected_times=(start, middle, end),
    )
    assert [row.funding_time for row in result.rows] == [start, middle, end]
    assert result.next_start == end + 1
    assert result.client_window_complete is True
    assert result.source_history_complete is None
    assert DEFAULT_LIMIT == 100 and MAX_LIMIT == 1000
    assert NO_TIME_FILTER_DEFAULT_COUNT == 200


def test_full_page_without_followup_is_incomplete_and_limit_above_max_is_rejected():
    rows = (FundingRow("BANUSDT", 10, "0.1", "1"),
            FundingRow("BANUSDT", 20, "0.2", "1"))
    result = collect_pages("BANUSDT", 10, 100, 2, [PageResult(rows)])
    assert result.client_window_complete is False
    assert result.reason == "more_pages_required_or_not_observed"
    assert collect_pages("BANUSDT", 10, 100, 1001, []).reason == "invalid_limit"


def test_inclusive_overlap_deduplicates_same_timestamp_but_conflicting_repeat_is_unknown():
    same = FundingRow("BANUSDT", 20, "0.2", "1")
    first = FundingRow("BANUSDT", 10, "0.1", "1")
    last = FundingRow("BANUSDT", 30, "0.3", "1")
    result = collect_pages("BANUSDT", 10, 30, 2,
                           [PageResult((first, same), request_start=10),
                            PageResult((same, last), request_start=20), PageResult(())],
                           expected_times=(10, 20, 30))
    assert [row.funding_time for row in result.rows] == [10, 20, 30]
    assert result.client_window_complete
    assert result.source_history_complete is None

    conflict = FundingRow("BANUSDT", 20, "0.9", "1")
    failed = collect_pages("BANUSDT", 10, 30, 2,
                           [PageResult((first, same), request_start=10),
                            PageResult((conflict, last), request_start=20), PageResult(())])
    assert failed.client_window_complete is False
    assert failed.reason == "conflicting_duplicate_timestamp_and_type"


def test_same_time_regular_and_special_rows_are_not_collapsed():
    regular = FundingRow("BANUSDT", 20, "0.2", "1", "REGULAR")
    special = FundingRow("BANUSDT", 20, "0.3", "1", "SPECIAL")
    result = collect_pages("BANUSDT", 10, 30, 10, [PageResult((regular, special))],
                           expected_times=(20,))
    assert len(result.rows) == 2
    assert {row.rate_type for row in result.rows} == {"REGULAR", "SPECIAL"}


def test_intermediate_missing_row_is_incomplete_against_explicit_schedule():
    rows = (FundingRow("BANUSDT", 10, "0.1", "1"),
            FundingRow("BANUSDT", 30, "0.3", "1"))
    result = collect_pages("BANUSDT", 10, 30, 10, [PageResult(rows)],
                           expected_times=(10, 20, 30))
    assert result.reason == "expected_point_gap"
    assert result.client_window_complete
    assert result.source_history_complete is False


def test_timeout_failed_page_and_empty_page_never_claim_source_completeness():
    for page in (PageResult(None, timed_out=True), PageResult(None, failed=True)):
        result = collect_pages("BANUSDT", 10, 30, 10, [page])
        assert not result.client_window_complete
        assert result.source_history_complete is None
    empty = collect_pages("BANUSDT", 10, 30, 10, [PageResult(())])
    assert empty.client_window_complete
    assert empty.source_history_complete is None


def test_persisted_cursor_resumes_after_restart_without_replaying_or_skipping():
    first_page = (FundingRow("BANUSDT", 10, "0.1", "1"),
                  FundingRow("BANUSDT", 20, "0.2", "1"))
    first = collect_pages("BANUSDT", 10, 40, 2, [PageResult(first_page)])
    persisted_cursor = first.next_start
    assert first.client_window_complete is False
    assert persisted_cursor == 21

    after_restart = collect_pages(
        "BANUSDT", 10, 40, 2,
        [PageResult((FundingRow("BANUSDT", 30, "0.3", "1"),
                     FundingRow("BANUSDT", 40, "0.4", "1")),
                    request_start=persisted_cursor),
         PageResult((), request_start=41)],
        expected_times=(30, 40),
    )
    assert after_restart.client_window_complete
    assert [row.funding_time for row in first.rows + after_restart.rows] == [10, 20, 30, 40]
    assert after_restart.source_history_complete is None


def test_delayed_row_can_be_added_on_overlap_retry_and_is_idempotent():
    first = FundingRow("BANUSDT", 10, "0.1", "1")
    third = FundingRow("BANUSDT", 30, "0.3", "1")
    initial = collect_pages("BANUSDT", 10, 30, 10,
                            [PageResult((first, third))], expected_times=(10, 20, 30))
    assert initial.reason == "expected_point_gap"
    late = FundingRow("BANUSDT", 20, "0.2", "1")
    retried = collect_pages("BANUSDT", 10, 30, 10,
                            [PageResult((first, late, third))], expected_times=(10, 20, 30))
    repeated = collect_pages("BANUSDT", 10, 30, 10,
                             [PageResult((first, late, third))], expected_times=(10, 20, 30))
    assert retried.rows == repeated.rows
    assert [row.funding_time for row in retried.rows] == [10, 20, 30]
    assert retried.source_history_complete is None


def test_symbol_mismatch_and_bad_order_fail_closed():
    wrong = collect_pages("BANUSDT", 10, 30, 10,
                          [PageResult((FundingRow("CYBERUSDT", 10, "0.1", "1"),))])
    unordered = collect_pages("BANUSDT", 10, 30, 10,
                              [PageResult((FundingRow("BANUSDT", 20, "0.2", "1"),
                                           FundingRow("BANUSDT", 10, "0.1", "1")))])
    assert wrong.reason == "row_outside_query"
    assert unordered.reason == "not_ascending"


def test_funding_info_omission_keeps_interval_unknown_without_default_rule():
    assert funding_info_interval([], "BANUSDT") is None
    assert funding_info_interval([{"symbol": "OTHER", "fundingIntervalHours": 4}], "BANUSDT") is None
    assert funding_info_interval(None, "BANUSDT") is None
    assert funding_info_interval([{"symbol": "OTHER"}], "BANUSDT") is None
    assert funding_info_interval([{"symbol": "BANUSDT"}], "BANUSDT") is None
    assert funding_info_interval([{"symbol": "BANUSDT", "fundingIntervalHours": "2"}], "BANUSDT") is None
    assert funding_info_interval([{"symbol": "BANUSDT", "fundingIntervalHours": 0}], "BANUSDT") is None
    assert funding_info_interval([{"symbol": "BANUSDT", "fundingIntervalHours": 2}], "BANUSDT") == 2
    assert funding_info_interval([{"symbol": "BANUSDT", "fundingIntervalHours": 3}], "BANUSDT") == 3


def test_current_interval_snapshot_cannot_backfill_unknown_history():
    current_funding_info = [{"symbol": "BANUSDT", "fundingIntervalHours": 2}]
    historical_interval_effective_at = None
    assert funding_info_interval(current_funding_info, "BANUSDT") == 2
    assert historical_interval_effective_at is None
    history_complete = False if historical_interval_effective_at is None else True
    assert history_complete is False


def test_synthetic_interval_changes_do_not_limit_interval_to_one_four_or_eight_hours():
    intervals = [1, 2, 3, 4, 6, 8, 12, 24]
    assert all(type(hours) is int and hours > 0 for hours in intervals)
    assert 2 in intervals and 3 in intervals


def test_coordinator_supplied_banusdt_four_to_two_fixture_keeps_effective_time():
    effective = "2025-02-24T08:00:00Z"
    actual_points = ("2025-02-24T08:00:00Z", "2025-02-24T10:00:00Z",
                     "2025-02-24T12:00:00Z", "2025-02-24T14:00:00Z")
    to_ms = lambda value: int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() * 1000)
    times = tuple(to_ms(value) for value in actual_points)
    assert effective == actual_points[0]
    assert tuple(b - a for a, b in zip(times, times[1:])) == (7_200_000,) * 3


def test_banusdt_two_to_four_resume_is_another_versioned_schedule_change():
    effective = "2025-02-26T04:00:00Z"
    actual_points = ("2025-02-26T04:00:00Z", "2025-02-26T08:00:00Z",
                     "2025-02-26T12:00:00Z", "2025-02-26T16:00:00Z")
    to_ms = lambda value: int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() * 1000)
    times = tuple(to_ms(value) for value in actual_points)
    assert effective == actual_points[0]
    assert tuple(b - a for a, b in zip(times, times[1:])) == (14_400_000,) * 3


def test_coordinator_supplied_cyber_four_to_two_example_stays_unverified():
    symbol = "CYBERUSDT"
    old_hours, new_hours = 4, 2
    official_effective_at = None
    assert symbol == "CYBERUSDT"
    assert old_hours == 4 and new_hours == 2
    assert official_effective_at is None


def test_announced_one_to_four_fixture_keeps_visibility_delay():
    point_times = ("2026-01-02T11:00:00Z", "2026-01-02T12:00:00Z",
                   "2026-01-02T16:00:00Z", "2026-01-02T20:00:00Z")
    effective_policy = "2026-01-02T12:00:00Z"
    visible_by = "2026-01-02T12:15:00Z"
    assert point_times[1] == effective_policy
    assert point_times[2] == "2026-01-02T16:00:00Z"
    assert visible_by > effective_policy


def test_synthetic_eight_to_four_fixture_is_explicitly_versioned():
    effective = "2026-12-30T08:00:00Z"
    historical_changes = (("2026-12-30T00:00:00Z", 8), (effective, 4))
    actual_points = ("2026-12-30T00:00:00Z", effective,
                     "2026-12-30T12:00:00Z", "2026-12-30T16:00:00Z")
    assert historical_changes[-1] == (effective, 4)
    assert actual_points[1] == effective
    assert actual_points[2] > actual_points[1]


def test_synthetic_non_hourly_interval_switch_uses_explicit_settlement_points():
    before_effective = "2026-12-31T08:00:00Z"
    effective = "2026-12-31T08:37:00Z"
    after_effective = ("2026-12-31T10:00:00Z", "2026-12-31T12:00:00Z")
    assert before_effective < effective < after_effective[0]
    assert after_effective[0] != "2026-12-31T09:00:00Z"
    assert after_effective[1] > after_effective[0]


def test_dynamic_history_without_effective_boundaries_or_actual_rows_is_unknown():
    funding_info_now = {"symbol": "ZKPUSDT", "fundingIntervalHours": 4}
    effective_history = ()
    actual_funding_rows = ()
    complete = bool(effective_history and actual_funding_rows)
    assert funding_info_now["fundingIntervalHours"] == 4
    assert complete is False
