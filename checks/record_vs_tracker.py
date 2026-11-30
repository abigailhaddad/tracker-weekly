"""Compare the Record sections the tracker's data gave each issue with what floor.py finds on GovInfo.

    python checks/record_vs_tracker.py CACHE_DIR [--no-llm]     # writes CACHE_DIR/record_vs_tracker.json

Run 2026-11-30 for the weeks of Oct 19 - Nov 23, 2026: all 9 issue-section pairs the tracker had were found; the
content check kept S. 3923's Senate passage, amendments.py kept Senate Amendment 6881, and the rest were dropped as
passing mentions or another law. Ours matched 8 sections the tracker didn't have (not 11, as commit 70f6fd4's message
says): 7 dropped by the check (constitutional authority statements, a bill introduction, a message from the Senate,
a rule debate naming H.R. 1589) and 1 amendment text that amendments.py found does nothing to the statute.

Tracker side: the union of `speeches` dated in each week over the dataset snapshots taken after each week
(Tuesday 21:00 UTC after the week, and the newest), with their mention_kind.
Our side: floor.collect (cached zips), then floor.check (Claude) unless --no-llm, then amendments.classify.
"""
import datetime as dt
import json
import pathlib
import sys

ROOT = pathlib.Path(sys.argv[1])
from congress_common import http  # noqa: E402
from tracker_weekly import amendments, coming, data, floor, run  # noqa: E402

http.CACHE = ROOT / "govinfo"
HF = ROOT / "hf_cache"
WEEKS = [dt.date(2026, 10, 19) + dt.timedelta(days=7 * i) for i in range(6)]
ISSUES = ["jones_act", "pra", "privacy"]
use_llm = "--no-llm" not in sys.argv
NOW = dt.datetime(2026, 11, 30, 16, tzinfo=dt.timezone.utc)

commits = []
for w in WEEKS:
    t = dt.datetime.combine(w + dt.timedelta(days=8), dt.time(21), dt.timezone.utc)
    if t < NOW:
        commits.append(data.commit_at(t))
commits.append(data.commit_at(NOW))
print("commits", [c["date"] for c in commits], file=sys.stderr)

out = {"commits": commits, "rows": []}
USAGE = {"calls": 0, "in": 0, "out": 0}


def ask(system, user):
    from tracker_weekly import llm
    r = llm.client().beta.messages.parse(model=llm.MODEL, max_tokens=8000, system=system,
                                         messages=[{"role": "user", "content": user}], output_config={"effort": "medium"},
                                         output_format=floor.Verdicts, **llm.FALLBACK)
    USAGE["calls"] += 1
    USAGE["in"] += r.usage.input_tokens
    USAGE["out"] += r.usage.output_tokens
    if r.parsed_output is None:
        raise RuntimeError(r.stop_reason)
    return r.parsed_output
for slug in ISSUES:
    name = run.ISSUES[slug][1]
    cores = [data.load(c["id"], f"{slug}.json", HF) for c in commits]
    core = cores[-1]
    for w in WEEKS:
        end = w + dt.timedelta(days=6)
        trk = {}
        for c, cc in zip(commits, cores):
            for s in cc.get("speeches") or []:
                if str(w) <= s["date"] <= str(end):
                    trk.setdefault(s["granule_id"], {"granule_id": s["granule_id"], "date": s["date"], "title": s["title"],
                                                     "mention_kind": s["mention_kind"], "bills": s.get("bills"),
                                                     "first_in": c["date"]})
        as_of = dt.datetime.combine(end + dt.timedelta(days=2), dt.time(21), dt.timezone.utc)
        rec = floor.collect(core, w, max(as_of, NOW), fill=lambda m: m)
        am = [s for s in rec["sections"] if amendments.is_amendment_text(s)]
        other = [s for s in rec["sections"] if not amendments.is_amendment_text(s)]
        if use_llm:
            r = floor.check(slug, name, core, other, ask)
            probs = r["problems"]
        else:
            floor.unchecked(other, "no-llm")
            probs = []
        cl = amendments.classify(am, coming.patterns(core), read=lambda s: s["text"]) if am else {"qualifying": [], "generic": [], "unreadable": []}
        out["rows"].append({"issue": slug, "week": str(w), "days": rec["days"], "gaps": rec["gaps"], "errors": rec["errors"],
                            "granules": rec["granules"], "skipped": rec["skipped"], "check_problems": probs,
                            "tracker": list(trk.values()),
                            "ours": [floor.summary(s) | {"excerpt": s["excerpt"], "passages": s["passages"]} for s in rec["sections"]],
                            "amendments": cl})
        print(slug, w, "tracker", len(trk), "ours", len(rec["sections"]), "kept",
              sum(1 for s in other if s["check"]["status"] == "kept"), probs, file=sys.stderr, flush=True)
out["usage"] = USAGE | {"usd": USAGE["in"] * 4 / 1e6 + USAGE["out"] * 20 / 1e6}
print(out["usage"], file=sys.stderr)
(ROOT / "record_vs_tracker.json").write_text(json.dumps(out, indent=1, default=str))
