"""The weekly workflow: a held send still commits posts/, then fails the run."""
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WF = yaml.safe_load((ROOT / ".github" / "workflows" / "weekly.yml").read_text())


SHA = "15335284bae4b61bf3212f8d4fb349de39259eed"   # GitHub needs the full commit in uses:


def test_held_send_lets_the_loop_finish_commits_posts_then_fails():
    steps = WF["jobs"]["week"]["steps"]
    names = [s.get("name") for s in steps]
    build = steps[names.index("Build the week")]
    assert build["id"] == "build" and build["uses"] == "abigailhaddad/topic-mail/.github/actions/send-mode@" + SHA
    w = build["with"]
    assert w["on-held"] == "continue" and "held-exit" not in w            # 3, send-mode's default
    assert "|| rc=$?" in w["run"] and '"$@"' in w["run"] and "${{" not in w["run"]
    assert 'if [ "$rc" = 3 ]; then held="$held $issue"; elif [ "$rc" != 0 ]; then exit "$rc"; fi' in w["run"]
    assert 'exit 3; fi' in w["run"]                                     # held after the loop: send-mode records held=true
    save = steps[names.index("Save sent editions for the site")]
    assert "!cancelled()" in save["if"] and "success()" not in save["if"]
    fail = names.index("Fail the run if a send was held")
    assert fail == len(steps) - 1 and names.index("Save sent editions for the site") < fail
    assert steps[fail]["if"] == "steps.build.outputs.held == 'true'" and "exit 1" in steps[fail]["run"]
    import topic_mail
    assert topic_mail.HELD_EXIT == 3 and "return HELD_EXIT" in (ROOT / "src" / "tracker_weekly" / "run.py").read_text()


def test_notify_opens_an_issue_when_a_real_run_fails():
    n = WF["jobs"]["notify"]
    assert n["needs"] == "week" and n["if"] == "always()"
    assert n["uses"] == "abigailhaddad/topic-mail/.github/workflows/notify.yml@" + SHA
    assert n["permissions"] == {"issues": "write"}
    w = n["with"]
    assert w["result"] == "${{ needs.week.result }}" and w["title"] == "Weekly tracker topics run failed"
    assert w["example"] == "${{ inputs.example == true }}" and w["mode"] == "${{ inputs.mode || '' }}"
    assert WF["permissions"] == {"contents": "write"}   # the week job keeps what it had


def test_every_issue_is_in_the_scheduled_default():
    from tracker_weekly import run
    default = ",".join(run.ISSUES)                                   # jones_act,pra,privacy
    assert WF[True]["workflow_dispatch"]["inputs"]["issues"]["default"] == default   # yaml reads "on:" as True
    build = WF["jobs"]["week"]["steps"][[s.get("name") for s in WF["jobs"]["week"]["steps"]].index("Build the week")]
    assert build["env"]["ISSUES"] == f"${{{{ inputs.issues || '{default}' }}}}"   # what a scheduled run builds


def test_no_schedule_trigger_the_worker_dispatches_wednesday_with_a_retry():
    # Wednesdays 7:00 am Eastern like the Congress emails, retry 9:30 am, both dispatched by the newsletter-cron Worker
    assert list(WF[True]) == ["workflow_dispatch"]
    build = next(s for s in WF["jobs"]["week"]["steps"] if s.get("id") == "build")
    # only the retry skips issues already sent; it sends what 7:00 held back (topic-mail never sends twice)
    assert build["env"]["RETRY"] == "${{ inputs.retry && '1' || '' }}"
    assert "${RETRY:+--skip-if-sent}" in build["with"]["run"]


def test_wednesday_runs_pass_freshness_with_tuesdays_or_mondays_data():
    """At Wednesday 7:00 am Eastern the newest data is Tuesday's (lands 17-22 UTC), or Monday's if a day was missed:
    either was collected after the week ended. (It ran Tuesday 21:00 UTC until 2026-12-01; that case still holds.)"""
    import datetime as dt
    from zoneinfo import ZoneInfo
    from tracker_weekly import data
    now = dt.datetime(2026, 12, 1, 21, 0, tzinfo=dt.timezone.utc)
    monday_early = {"id": "m", "date": "2026-11-30T14:00:00Z"}
    week_end = dt.datetime(2026, 11, 30, tzinfo=ZoneInfo("America/New_York"))
    assert data.freshness("m", monday_early["date"], now, latest=monday_early, week_end=week_end)["ok"]
    wednesday_7am = dt.datetime(2026, 12, 2, 7, 0, tzinfo=ZoneInfo("America/New_York"))
    tuesday = {"id": "t", "date": "2026-12-01T19:40:00Z"}
    for latest in (tuesday, monday_early):
        assert data.freshness(latest["id"], latest["date"], wednesday_7am, latest=latest, week_end=week_end)["ok"]
    from tracker_weekly import select
    assert select.last_full_week(dt.date(2026, 12, 2)) == dt.date(2026, 11, 23)   # Wednesday: the previous Mon-Sun


def test_a_scheduled_dispatch_acts_as_the_scheduled_run_and_retry():
    # The newsletter-cron Worker (abigailhaddad/topic-mail cron-trigger/) starts both Wednesday runs with dispatches
    # because GitHub's schedule fired hours late or not at all: 7:00 am Eastern with scheduled: true, 9:30 am with
    # scheduled: true and retry: true. send-mode gives scheduled the scheduled run's arguments, notify treats it as a real run, and
    # retry adds --skip-if-sent as the old 23:30 UTC schedule did. The dispatch's issues default is every issue.
    inputs = WF[True]["workflow_dispatch"]["inputs"]
    assert inputs["scheduled"] == {
        "description": "Act as the scheduled run (used by the newsletter-cron Worker)", "type": "boolean", "default": False}
    assert inputs["retry"]["type"] == "boolean" and inputs["retry"]["default"] is False
    build = WF["jobs"]["week"]["steps"][[s.get("name") for s in WF["jobs"]["week"]["steps"]].index("Build the week")]
    assert build["with"]["scheduled"] == "${{ inputs.scheduled }}"
    assert WF["jobs"]["notify"]["with"]["scheduled"] == "${{ inputs.scheduled == true }}"
    text = (ROOT / ".github" / "workflows" / "weekly.yml").read_text()
    assert "event_name" not in text and "github.event.schedule" not in text


def test_concurrent_runs_queue_instead_of_overlapping():
    assert WF["concurrency"] == {"group": "${{ github.workflow }}", "cancel-in-progress": False}


def test_every_topic_mail_pin_is_the_same_commit():
    text = (ROOT / ".github" / "workflows" / "weekly.yml").read_text() + (ROOT / "pyproject.toml").read_text()
    pins = set(re.findall(r"topic-mail[^@\s]*@([0-9a-f]{40})", text))
    assert pins == {SHA}, pins
