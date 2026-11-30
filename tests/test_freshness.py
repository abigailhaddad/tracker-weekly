"""The pre-send check: the email is built from the tracker's newest data, collected after the week ended."""
import datetime as dt
from zoneinfo import ZoneInfo

from tracker_weekly import data

NOW = dt.datetime(2026, 12, 1, 21, 0, tzinfo=dt.timezone.utc)                      # Tuesday 21:00 UTC
WEEK_END = dt.datetime(2026, 11, 30, 0, 0, tzinfo=ZoneInfo("America/New_York"))   # week of Nov 23 ends


def check(built, latest_date, latest_id=None):
    return data.freshness(built, latest_date, NOW, latest={"id": latest_id or built, "date": latest_date},
                          week_end=WEEK_END)


def test_mondays_data_is_enough():
    f = check("abc", "2026-11-30T19:40:00Z")      # Monday's daily commit, after the week ended
    assert f["ok"] and f["problems"] == []


def test_data_from_before_the_week_ended_blocks():
    f = check("abc", "2026-11-29T19:40:00Z")      # Sunday 14:40 Eastern: the week isn't over
    assert not f["ok"] and "before the week ended" in f["problems"][0]


def test_just_after_midnight_eastern_counts():
    assert check("abc", "2026-11-30T05:01:00Z")["ok"]       # 00:01 Eastern Monday
    assert not check("abc", "2026-11-30T04:59:00Z")["ok"]   # 23:59 Eastern Sunday


def test_not_newest_commit_blocks():
    f = check("old", "2026-12-01T19:40:00Z", latest_id="new")
    assert not f["ok"] and "newest is" in f["problems"][0]
