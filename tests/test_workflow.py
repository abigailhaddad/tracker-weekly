"""The weekly workflow: a held send still commits posts/, then fails the run."""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WF = yaml.safe_load((ROOT / ".github" / "workflows" / "weekly.yml").read_text())


SHA = "403906cd2f21644cdf8ec2ed8371ce395027fd9c"   # GitHub needs the full commit in uses:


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
    assert "return 3" in (ROOT / "src" / "tracker_weekly" / "run.py").read_text()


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


def test_scheduled_tuesday_2100_utc_like_the_congress_emails_with_a_2330_retry():
    assert WF[True]["schedule"] == [{"cron": "0 21 * * 2"}, {"cron": "30 23 * * 2"}]
    build = next(s for s in WF["jobs"]["week"]["steps"] if s.get("id") == "build")
    # only the 23:30 run skips issues already sent; it sends what 21:00 held back (topic-mail never sends twice)
    assert build["env"]["RETRY"] == "${{ (github.event.schedule == '30 23 * * 2' || inputs.retry) && '1' || '' }}"
    assert "${RETRY:+--skip-if-sent}" in build["with"]["run"]


def test_tuesday_runs_use_mondays_data_before_tuesdays_lands():
    """At Tuesday 21:00 UTC the newest data may still be Monday's (lands 17-22 UTC): collected after the week ended."""
    import datetime as dt
    from zoneinfo import ZoneInfo
    from tracker_weekly import data
    now = dt.datetime(2026, 12, 1, 21, 0, tzinfo=dt.timezone.utc)
    monday_early = {"id": "m", "date": "2026-11-30T14:00:00Z"}
    week_end = dt.datetime(2026, 11, 30, tzinfo=ZoneInfo("America/New_York"))
    assert data.freshness("m", monday_early["date"], now, latest=monday_early, week_end=week_end)["ok"]


def test_a_scheduled_dispatch_acts_as_the_scheduled_run_and_retry():
    # The newsletter-cron Worker (abigailhaddad/topic-mail cron-trigger/) starts both Tuesday runs with dispatches
    # because GitHub's schedule fired hours late or not at all: 21:00 with scheduled: true, 23:30 with scheduled: true
    # and retry: true. send-mode gives scheduled the scheduled run's arguments, notify treats it as a real run, and
    # retry adds --skip-if-sent exactly as the 23:30 schedule does. The dispatch's issues default is every issue.
    inputs = WF[True]["workflow_dispatch"]["inputs"]
    assert inputs["scheduled"] == {
        "description": "Act as the scheduled run (used by the newsletter-cron Worker)", "type": "boolean", "default": False}
    assert inputs["retry"]["type"] == "boolean" and inputs["retry"]["default"] is False
    build = WF["jobs"]["week"]["steps"][[s.get("name") for s in WF["jobs"]["week"]["steps"]].index("Build the week")]
    assert build["with"]["scheduled"] == "${{ inputs.scheduled }}"
    assert WF["jobs"]["notify"]["with"]["scheduled"] == "${{ inputs.scheduled == true }}"
    text = (ROOT / ".github" / "workflows" / "weekly.yml").read_text()
    assert "event_name" not in text and text.count("github.event.schedule") == 1   # only RETRY, which takes inputs.retry
