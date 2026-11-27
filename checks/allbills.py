import datetime as dt, json, re, sys, xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import requests
from tracker_weekly import data, select as sel
OUT=Path(sys.argv[1]); OUT.mkdir(parents=True, exist_ok=True)
cache=Path("/Users/abigailhaddad/Documents/repos/tracker-weekly/cache")
lo,hi="2026-11-16","2026-11-22"
def fetch(key):
    c,t,n=key.split("-"); p=OUT/f"BILLSTATUS-{c}{t}{n}.xml"
    if not p.exists():
        r=requests.get(f"https://www.govinfo.gov/bulkdata/BILLSTATUS/{c}/{t}/BILLSTATUS-{c}{t}{n}.xml",headers={"Accept":"application/xml","User-Agent":"spotcheck"},timeout=60)
        if r.status_code!=200: return key,None
        p.write_bytes(r.content)
    root=ET.parse(p).getroot().find("bill")
    return key,[(a.findtext("actionDate"),re.sub(r"\s+"," ",a.findtext("text") or "").strip()) for a in root.find("actions").findall("item")]
for slug in ("jones_act","pra"):
    s=data.snapshot(slug,dt.datetime(2026,11,27,21,tzinfo=dt.timezone.utc),cache)
    keys=[k for k,b in sel.tracked_bills(s["core"]).items() if b.get("congress")==119]
    with ThreadPoolExecutor(8) as ex: res=dict(ex.map(fetch,keys))
    ours={sel._action_id(k,a) for k,v in s["actions"].items() for a in v}
    failed=[k for k,v in res.items() if v is None]
    inweek=[(k,d,t) for k,v in res.items() if v for d,t in v if lo<=d<=hi]
    notours=[x for x in inweek if sel._action_id(x[0],{"date":x[1],"text":x[2]}) not in ours]
    print(slug,"119th tracked bills",len(keys),"fetch failed",failed,"BILLSTATUS actions dated in week",len(inweek),"not in tracker data",notours)
    print("   bills with actions in week:",sorted({x[0] for x in inweek}))
