"""The pre-send check that the email is built from the tracker's newest, recent data."""
import datetime as dt

from tracker_weekly import data

NOW = dt.datetime(2026, 11, 30, 23, 30, tzinfo=dt.timezone.utc)


def test_current_data_ok():
    f = data.freshness("abc", "2026-11-30T19:40:00Z", NOW, latest={"id": "abc", "date": "2026-11-30T19:40:00Z"})
    assert f["ok"] and f["problems"] == []


def test_stale_tracker_blocks():
    f = data.freshness("abc", "2026-11-27T19:40:00Z", NOW, latest={"id": "abc", "date": "2026-11-27T19:40:00Z"})
    assert not f["ok"] and "hours old" in f["problems"][0]


def test_not_newest_commit_blocks():
    f = data.freshness("old", "2026-11-29T19:40:00Z", NOW, latest={"id": "new", "date": "2026-11-30T19:40:00Z"})
    assert not f["ok"] and "newest is" in f["problems"][0]
