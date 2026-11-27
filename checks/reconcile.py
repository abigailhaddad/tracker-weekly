"""Every item dated in the 12 weeks per today's data: was it in some Monday-run email (week or late)?"""
import datetime as dt, sys, json
from pathlib import Path
from tracker_weekly import data, select as sel
cache = Path("/Users/abigailhaddad/Documents/repos/tracker-weekly/cache")
weeks = [dt.date(2026,8,31)+dt.timedelta(days=7*i) for i in range(12)]
for slug in ("jones_act","pra"):
    latest = data.snapshot(slug, dt.datetime(2026,11,27,21,tzinfo=dt.timezone.utc), cache)
    emailed = set()
    snaps = {}
    for w in weeks + [weeks[-1]+dt.timedelta(days=7)]:
        asof = dt.datetime.combine(w+dt.timedelta(days=7), dt.time(15), dt.timezone.utc)
        try: snaps[w] = data.snapshot(slug, asof, cache)
        except data.NoSnapshot: snaps[w] = None
    for w in weeks:
        s = snaps[w]
        if s is None: continue
        prev = snaps.get(w-dt.timedelta(days=7))
        wk = sel.week(s, prev, w)
        for x in wk["actions"]+wk["late_actions"]:
            for a in x["actions"]: emailed.add(sel._action_id(x["bill"]["key"],a))
        for f in wk["floor"]+wk["late_floor"]: emailed.add(("F",f["granule_id"]))
        for x in wk["new_bills"]:
            emailed.add(("N",x["bill"]["key"]))
            for a in x["actions"]: emailed.add(sel._action_id(x["bill"]["key"],a))
    for w in weeks:
        wk = sel.week(latest, None, w)
        for x in wk["actions"]:
            for a in x["actions"]:
                k=sel._action_id(x["bill"]["key"],a)
                if k not in emailed: print(slug,w,"MISSED",k, x["bill"]["match_type"], x["bill"].get("first_seen_at"))
        for f in wk["floor"]:
            if ("F",f["granule_id"]) not in emailed: print(slug,w,"MISSED floor",f["granule_id"],f["date"],f["mention_kind"])
        for x in wk["new_bills"]:
            b=x["bill"]
            if ("N",b["key"]) not in emailed: print(slug,w,"MISSED new",b["key"],b["first_seen_at"])
            for a in x["actions"]:
                k=sel._action_id(b["key"],a)
                if k not in emailed: print(slug,w,"MISSED newbill action",k)
