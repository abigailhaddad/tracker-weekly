"""Reads the legislative issue tracker's published site JSON from HuggingFace.

The tracker  publishes its site data to the public
dataset abigailhaddad/legislative-issue-tracker once a day; the live site at
the tracker's website reads the same files. Every daily publish is a dataset
commit, so a snapshot as of any past moment can be read by commit id. That is what lets a run
see what the data looked like when the previous email went out (see select.late_*).
"""
from __future__ import annotations

import datetime as dt
import json
import time
from pathlib import Path

import requests

HF_REPO = "abigailhaddad/legislative-issue-tracker"
COMMITS_API = f"https://huggingface.co/api/datasets/{HF_REPO}/commits/main"
FILE_URL = "https://huggingface.co/datasets/" + HF_REPO + "/resolve/{rev}/site/{name}"
UA = {"User-Agent": "tracker-weekly"}


class NoSnapshot(RuntimeError):
    """The dataset has no commit (or no file for this issue) at the requested moment."""


def _get(url: str, params: dict | None = None) -> requests.Response:
    last = None
    for i in range(4):
        try:
            r = requests.get(url, params=params, headers=UA, timeout=120)
        except requests.RequestException as exc:
            last = type(exc).__name__
        else:
            if r.status_code == 200:
                return r
            last = f"HTTP {r.status_code}"
            if r.status_code == 404:
                raise NoSnapshot(f"GET {url}: 404")
            if r.status_code < 500 and r.status_code != 429:
                break
        time.sleep(3 * (i + 1))
    raise RuntimeError(f"GET {url} failed: {last}")


def _parse_ts(s: str) -> dt.datetime:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def commit_at(as_of: dt.datetime) -> dict:
    """The newest dataset commit at or before as_of (UTC-aware): {"id", "date"}."""
    page = 0
    while True:
        rows = _get(COMMITS_API, {"p": page}).json()
        if not rows:
            raise NoSnapshot(f"no dataset commit at or before {as_of.isoformat()}")
        for c in rows:  # newest first
            if _parse_ts(c["date"]) <= as_of:
                return {"id": c["id"], "date": c["date"]}
        page += 1


def load(rev: str, name: str, cache: Path | None = None) -> dict:
    """One site JSON file at a dataset commit. Commit ids are immutable, so caching by id is safe."""
    if cache is not None:
        p = cache / rev / name
        if p.exists():
            return json.loads(p.read_text())
    r = _get(FILE_URL.format(rev=rev, name=name))
    d = r.json()
    if cache is not None:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(r.text)
    return d


def snapshot(slug: str, as_of: dt.datetime, cache: Path | None = None) -> dict:
    """The issue's core JSON and its per-bill actions as published at as_of."""
    c = commit_at(as_of)
    core = load(c["id"], f"{slug}.json", cache)
    actions = load(c["id"], f"{slug}.actions.json", cache)
    return {"commit": c["id"], "commit_date": c["date"], "generated_at": core.get("generated_at"),
            "core": core, "actions": actions}


def freshness(commit_id: str, commit_date: str, now: dt.datetime | None = None,
              latest: dict | None = None, *, week_end: dt.datetime) -> dict:
    """Before a send: is this email built from the dataset's newest commit, collected after the week ended?

    Both must hold. week_end is the moment the email's week is over (the Monday after it, 00:00 Eastern): data
    committed before then can't hold the whole week, whether the tracker's daily run stalled or it just hasn't run
    yet. A commit that lands while the email is building means it isn't built from the newest data.
    """
    now = now or dt.datetime.now(dt.timezone.utc)
    latest = latest or commit_at(now)
    collected = _parse_ts(latest["date"])
    problems = []
    if commit_id != latest["id"]:
        problems.append(f"built from commit {commit_id[:10]} ({commit_date}), but the newest is "
                        f"{latest['id'][:10]} ({latest['date']})")
    if collected <= week_end:
        problems.append(f"the newest tracker data ({latest['date']}) was collected before the week ended "
                        f"({week_end.isoformat(timespec='minutes')}), so it can't hold the whole week")
    return {"ok": not problems, "problems": problems, "latest_commit": latest["id"], "latest_date": latest["date"],
            "week_end": week_end.isoformat(timespec="seconds"), "checked_at": now.isoformat(timespec="seconds")}
