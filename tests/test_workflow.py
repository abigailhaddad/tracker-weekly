"""The weekly workflow: a held send still commits posts/, then fails the run."""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WF = yaml.safe_load((ROOT / ".github" / "workflows" / "weekly.yml").read_text())


def test_held_send_lets_the_loop_finish_commits_posts_then_fails():
    steps = WF["jobs"]["week"]["steps"]
    names = [s.get("name") for s in steps]
    build = steps[names.index("Build the week")]
    assert build["id"] == "build"
    assert "|| rc=$?" in build["run"]
    assert 'if [ "$rc" = 3 ]; then held="$held $issue"; elif [ "$rc" != 0 ]; then exit "$rc"; fi' in build["run"]
    assert 'echo "held=true" >> "$GITHUB_OUTPUT"' in build["run"]
    save = steps[names.index("Save sent editions for the site")]
    assert "!cancelled()" in save["if"] and "success()" not in save["if"]
    fail = names.index("Fail the run if a send was held")
    assert fail == len(steps) - 1 and names.index("Save sent editions for the site") < fail
    assert steps[fail]["if"] == "steps.build.outputs.held == 'true'" and "exit 1" in steps[fail]["run"]
    assert "return 3" in (ROOT / "src" / "tracker_weekly" / "run.py").read_text()


def test_notify_opens_an_issue_when_a_real_run_fails():
    n = WF["jobs"]["notify"]
    assert n["needs"] == "week"
    cond = n["if"]
    assert "always()" in cond and "needs.week.result == 'failure'" in cond and "needs.week.result == 'cancelled'" in cond
    assert "github.event_name == 'schedule'" in cond and "!inputs.example" in cond and "inputs.mode != 'dry-run'" in cond
    assert n["permissions"] == {"issues": "write"}
    run = n["steps"][0]["run"]
    assert "gh issue list" in run and "gh issue comment" in run and "gh issue create" in run
    assert WF["permissions"] == {"contents": "write"}   # the week job keeps what it had


def test_every_issue_is_in_the_scheduled_default():
    from tracker_weekly import run
    default = ",".join(run.ISSUES)                                   # jones_act,pra,privacy
    assert WF[True]["workflow_dispatch"]["inputs"]["issues"]["default"] == default   # yaml reads "on:" as True
    build = WF["jobs"]["week"]["steps"][[s.get("name") for s in WF["jobs"]["week"]["steps"]].index("Build the week")]
    assert f"inputs.issues || '{default}'" in build["run"]                # what a scheduled run builds
