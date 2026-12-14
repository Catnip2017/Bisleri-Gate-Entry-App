# Pure-logic tests for the two catch-up scripts (no database needed).
from datetime import date, datetime

from app.ecosystem_sync.catchup_documents import find_differing_days
from app.ecosystem_sync.sync_last_login import plan_last_login_updates


def test_equal_counts_report_nothing():
    c = {date(2026, 12, 1): 10, date(2026, 12, 2): 5}
    assert find_differing_days(c, dict(c)) == []


def test_differing_days_listed_oldest_first_undated_last():
    src = {date(2026, 3, 1): 12, date(2026, 12, 1): 5, None: 2}
    tgt = {date(2026, 3, 1): 10, date(2026, 12, 1): 5}
    assert find_differing_days(src, tgt) == [(date(2026, 3, 1), 12, 10), (None, 2, 0)]


def test_day_only_in_source_counts_as_missing():
    assert find_differing_days({date(2026, 1, 5): 3}, {}) == [(date(2026, 1, 5), 3, 0)]


def test_since_filter_drops_older_days_and_undated():
    src = {date(2026, 1, 1): 2, date(2026, 6, 1): 2, None: 1}
    assert find_differing_days(src, {}, since=date(2026, 3, 1)) == [(date(2026, 6, 1), 2, 0)]


def test_last_login_only_moves_forward():
    src = [("a", datetime(2026, 12, 14, 9)), ("b", datetime(2026, 12, 1)), ("c", datetime(2026, 12, 14))]
    tgt = [("a", datetime(2026, 11, 27)), ("b", datetime(2026, 12, 5)), ("c", None)]
    updates, only_src = plan_last_login_updates(src, tgt)
    assert updates == [("a", datetime(2026, 11, 27), datetime(2026, 12, 14, 9)),
                       ("c", None, datetime(2026, 12, 14))]   # b: target is newer -> untouched
    assert only_src == []


def test_last_login_equal_is_not_updated_and_missing_users_are_listed_not_created():
    src = [("x", datetime(2026, 12, 1)), ("Zed", datetime(2026, 12, 2)), ("never", None)]
    tgt = [("x", datetime(2026, 12, 1))]
    updates, only_src = plan_last_login_updates(src, tgt)
    assert updates == []
    assert only_src == ["Zed"]
