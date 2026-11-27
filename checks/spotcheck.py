"""Compare sampled email items against Congress's BILLSTATUS XML (GovInfo bulk data), field by field,
both directions: every action in the email must be in BILLSTATUS with the same date and text; every
BILLSTATUS action in the email's window for that bill must be in the email."""
import datetime as dt, json, random, re, sys, time, xml.etree.ElementTree as ET
from pathlib import Path
import requests
from tracker_weekly import data, select as sel

OUT = Path(sys.argv[1]); OUT.mkdir(parents=True, exist_ok=True)
cache = Path("/Users/abigailhaddad/Documents/repos/tracker-weekly/cache")
norm = lambda s: re.sub(r"\s+", " ", (s or "")).strip()

def monday_run(slug, w):
    a = dt.datetime.combine(w + dt.timedelta(days=7), dt.time(15), dt.timezone.utc)
    s = data.snapshot(slug, a, cache)
    try: p = data.snapshot(slug, a - dt.timedelta(days=7), cache)
    except data.NoSnapshot: p = None
    return s, sel.week(s, p, w)

def billstatus(key):
    c, t, n = key.split("-")
    p = OUT / f"BILLSTATUS-{c}{t}{n}.xml"
    if not p.exists():
        r = requests.get(f"https://www.govinfo.gov/bulkdata/BILLSTATUS/{c}/{t}/BILLSTATUS-{c}{t}{n}.xml",
                         headers={"Accept": "application/xml", "User-Agent": "spotcheck"}, timeout=60)
        r.raise_for_status(); p.write_bytes(r.content)
    root = ET.parse(p).getroot().find("bill")
    acts = {(a.findtext("actionDate"), norm(a.findtext("text"))) for a in root.find("actions").findall("item")}
    sp = root.find("sponsors/item")
    return {"title": norm(root.findtext("title")), "introduced": root.findtext("introducedDate"),
            "sponsor": norm(sp.findtext("fullName")) if sp is not None else None,
            "update": root.findtext("updateDate"), "actions": acts, "file": p.name}

samples = []  # (slug, week, section, item, window)
plan = [("jones_act", dt.date(2026,10,5)), ("jones_act", dt.date(2026,11,9)), ("pra", dt.date(2026,11,16)),
        ("pra", dt.date(2026,9,21)), ("pra", dt.date(2026,9,14)), ("pra", dt.date(2026,11,9)), ("pra", dt.date(2026,8,31))]
rng = random.Random(20261127)
for slug, w in plan:
    s, wk = monday_run(slug, w)
    lo, hi = sel.week_bounds(w)
    items = [("new_bills", x, (w - dt.timedelta(days=28), hi)) for x in wk["new_bills"]] + \
            [("actions", x, (lo, hi)) for x in wk["actions"]] + \
            [("late_actions", x, None) for x in wk["late_actions"]]
    if slug == "pra" and w in (dt.date(2026,9,14), dt.date(2026,11,9), dt.date(2026,8,31)):
        items = rng.sample(items, min(2, len(items)))  # random draw from the busier weeks
    samples += [(slug, w, sec, x, win) for sec, x, win in items]

rows = []
for slug, w, sec, x, win in samples:
    b = x["bill"]; src = billstatus(b["key"])
    ours = {(a["date"][:10], norm(a["text"])) for a in x["actions"]}
    missing_in_src = sorted(ours - src["actions"])
    extra_in_src = sorted(a for a in src["actions"] if win and win[0].isoformat() <= a[0] <= win[1].isoformat()) 
    extra_in_src = [a for a in extra_in_src if a not in ours]
    row = {"issue": slug, "week": str(w), "section": sec, "bill": b["key"],
           "title_ours": b.get("title"), "title_src": src["title"], "title_ok": norm(b.get("title")) == src["title"],
           "introduced_ours": b.get("introduced_date"), "introduced_src": src["introduced"],
           "introduced_ok": b.get("introduced_date") == src["introduced"],
           "sponsor_ours": b.get("sponsor_name"), "sponsor_src": src["sponsor"],
           "actions_in_email": len(ours), "email_actions_not_in_billstatus": missing_in_src,
           "billstatus_actions_in_window_not_in_email": extra_in_src,
           "billstatus_updated": src["update"], "source": f"https://www.govinfo.gov/bulkdata/BILLSTATUS/{b['key'].split('-')[0]}/{b['key'].split('-')[1]}/{src['file']}",
           "email_actions": sorted(ours)}
    rows.append(row)
    print(json.dumps({k: row[k] for k in ("issue","week","section","bill","title_ok","introduced_ok","actions_in_email",
                      "email_actions_not_in_billstatus","billstatus_actions_in_window_not_in_email")}))
(OUT / "spotcheck_bills.json").write_text(json.dumps(rows, indent=2, default=str))
