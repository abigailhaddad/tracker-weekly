"""Markdown email bodies. The bills and actions come from the tracker's data, the Record sections from GovInfo
(floor.py); the optional opening paragraph is written by Claude and has already passed opening.problems() before it
gets here."""
from __future__ import annotations

import datetime as dt
import re
from urllib.parse import quote

from topic_mail import footer, how_url

from congress_common import actions as acts
from congress_common import congress
from congress_common import upcoming
from congress_common.markdown import esc, short_date, url  # noqa: F401

from .llm import CONFIG
from .select import LATE_LOOKBACK_DAYS, only_cites

T = CONFIG["text"]            # every word below is in prompts.yaml (text)
REPO = "https://github.com/abigailhaddad/tracker-weekly"   # the one place the repo URL is written (email footer)
BILL_TYPES = {"hr": "H.R.", "s": "S.", "hres": "H.Res.", "sres": "S.Res.", "hjres": "H.J.Res.",
              "sjres": "S.J.Res.", "hconres": "H.Con.Res.", "sconres": "S.Con.Res."}
CHAMBERS = T["chambers"]


def govinfo_url(granule_id: str) -> str:
    """A Congressional Record section's GovInfo page (the package is the day: CREC-YYYY-MM-DD)."""
    return f"https://www.govinfo.gov/app/details/{granule_id[:15]}/{quote(str(granule_id), safe='')}"


def ordinal(n) -> str:
    n = int(n)
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def congress_of(year: int) -> int:
    """The Congress sitting in `year` (119 for 2025-2026)."""
    return (year - 1789) // 2 + 1


def bill_label(b: dict, year: int | None = None) -> str:
    """"H.R. 7934"; "(103rd Congress)" is added only for a bill from an earlier Congress than `year`'s."""
    t = BILL_TYPES.get(str(b.get("bill_type") or "").lower())
    if t and b.get("number") is not None:
        old = year and b.get("congress") and int(b["congress"]) != congress_of(year)
        return f"{t} {b['number']}" + (T["earlier_congress"].format(congress=ordinal(b.get("congress"))) if old else "")
    return str(b.get("key"))


# Congress.gov lists a member as "Rep. Cloud, Michael [R-TX-27]": surname, given names, then a suffix after a second
# comma ("Rep. Pallone, Frank, Jr. [D-NJ-6]"), and a district that may be "At Large" ("Rep. Hageman, Harriet M.
# [R-WY-At Large]"; "Rescom. Hernández, Pablo [D-PR-At Large]").
_LISTED = re.compile(r"^(Rep|Sen|Del|Rescom|Res\.\s*Comm)\.?\s+([^,\[]+?),\s*([^\[]+?)\s*\[([A-Z]{1,2})-([A-Z]{2})(?:-[^\]]*)?\]")
TITLES = {"Rep": "Rep.", "Sen": "Sen.", "Del": "Del.", "Rescom": "Resident Commissioner"}
SUFFIX = re.compile(r"^(?:Jr|Sr)\.?$|^(?:II|III|IV|V)$")


def parse_member(listed: str | None) -> dict | None:
    """{"title", "name" (given names, surname, suffix: "Frank Pallone Jr."), "surname", "party", "state"} from
    Congress.gov's listing, or None when it isn't in that form."""
    m = _LISTED.match(" ".join(str(listed or "").split()))
    if not m:
        return None
    surname = m.group(2).strip()
    parts = [p.strip() for p in m.group(3).split(",") if p.strip()]
    suffix = [p for p in parts[1:] if SUFFIX.match(p)]
    given = " ".join([parts[0]] + [p for p in parts[1:] if not SUFFIX.match(p)]) if parts else ""
    if suffix:
        suffix = [s if s.endswith(".") or not s.startswith(("Jr", "Sr")) else s + "." for s in suffix]
    name = " ".join(x for x in [given, surname] + suffix if x)
    title = TITLES.get(m.group(1), "Resident Commissioner")
    return {"title": title, "name": name, "surname": surname, "party": m.group(4), "state": m.group(5)}


def member(listed: str | None) -> str:
    """Congress.gov's "Rep. Cloud, Michael [R-TX-27]" as "Rep. Michael Cloud (R-TX)"; "Rep. Pallone, Frank, Jr.
    [D-NJ-6]" as "Rep. Frank Pallone Jr. (D-NJ)"."""
    p = parse_member(listed)
    if not p:
        return str(listed or "")
    return f"{p['title']} {p['name']} ({p['party']}-{p['state']})"


def short_week(start: dt.date) -> str:
    end = start + dt.timedelta(days=6)
    return (f"{start:%b} {start.day}–{end.day}, {end.year}" if start.month == end.month
            else f"{start:%b} {start.day} – {end:%b} {end.day}, {end.year}")


def bill_link(slug: str, b: dict) -> str:
    """One link per bill, always Congress.gov. The emails link only to the source (Congress.gov, GovInfo) and our own
    pages, never to the issue tracker's site (2026-11-30)."""
    return b.get("congress_url") or congress.bill_url(b["key"])


def title_in_line(title: str) -> str:
    """A bill's official title as it reads inside a line: a closing period goes ("..., and for other purposes., from"
    would follow), unless it ends an abbreviation ("U.S.", "D.C.", "etc.") or an ellipsis."""
    t = " ".join(str(title or "").split())
    if t.endswith(".") and not re.search(r"(?:\b[A-Za-z]\.|\betc\.|\.\.)$", t):
        t = t[:-1]
    return t


def bill_block(slug: str, item: dict, year: int, does: dict | None = None) -> list[str]:
    """- **[H.R. 7934](link)**, its title, from its sponsor; then what it does; then at most
    actions.MAX_LINES plain action lines."""
    b = item["bill"]
    head = f"- **[{esc(bill_label(b, year))}]({url(bill_link(slug, b))})**"
    if b.get("title"):
        head += f", {esc(title_in_line(b['title']))}"
    if b.get("sponsor_name"):
        head += T["sponsor"].format(member=esc(member(b["sponsor_name"])))
    out = [head]
    if does and does.get(b["key"]):
        out[0] += "  "
        out.append(f"  {esc(does[b['key']])}")
    shown = acts.lines(item["actions"], b.get("bill_type") or "")
    out += [f"  - {short_date(d, year)}: {esc(x)}" for d, x in shown]
    more = actions_cut(item["actions"], b.get("bill_type") or "", len(shown))
    if more:
        out.append(f"  - {esc(T['more_actions'].format(n=more, actions='action' if more == 1 else 'actions'))}")
    return out


def cites_lines(slug: str, items: list[dict], year: int) -> list[str]:
    """One line per bill that only cites the statute: its number, title and latest action. 2026-12-30: the Privacy Act
    email gave three lines each to bills that name the Act among laws to follow, one "in passing"."""
    by_bill: dict[str, tuple[dict, list]] = {}
    for x in items:
        b, got = by_bill.setdefault(x["bill"]["key"], (x["bill"], []))
        got += acts.lines(x["actions"], b.get("bill_type") or "")
    out = []
    for b, got in by_bill.values():
        line = f"- **[{esc(bill_label(b, year))}]({url(bill_link(slug, b))})**"
        if b.get("title"):
            line += f", {esc(title_in_line(b['title']))}"
        if got:
            d, what = max(got, key=lambda g: g[0])
            line += f". {short_date(d, year)}: {esc(what)}"
        out.append(line)
    return out


def actions_cut(actions: list[dict], bill_type: str, shown: int) -> int:
    """How many plain action lines acts.lines would give without its MAX_LINES limit, beyond the ones shown (0 when
    all fit). Same rules, limit lifted: the count can't drift from what lines() picks."""
    keep = acts.MAX_LINES
    try:
        acts.MAX_LINES = 10**6
        return max(0, len(acts.lines(actions, bill_type)) - shown)
    finally:
        acts.MAX_LINES = keep


# Words kept capitalised when an ALL-CAPS Record title is put in sentence case.
KEEP_CAPS = ["Congress", "House", "Senate", "United States", "U.S.", "American", "America", "Coast Guard",
             "Paperwork Reduction Act", "Jones Act", "Merchant Marine Act", "National Defense Authorization Act"]


# A heading (or part of one) that is a law's or bill's name keeps Title Case, as congress-ai-weekly's ACT_NAME does:
# "WEATHER RESEARCH AND FORECASTING INNOVATION REAUTHORIZATION ACT OF 2026" was "Weather research and forecasting
# innovation reauthorization act of 2026" in the Nov 16 PRA example (a bill not in the email's own list).
ACT_NAME = re.compile(r"(?i)\bact(?: of \d{4})?\.?$")
SMALL_WORDS = {"a", "an", "and", "as", "at", "by", "for", "from", "in", "of", "on", "or", "the", "to", "with"}


def act_case(seg: str) -> str:
    """'weather research and forecasting innovation reauthorization act of 2026' -> 'Weather Research and
    Forecasting Innovation Reauthorization Act of 2026'; any other segment is returned as it is."""
    if not ACT_NAME.search(seg.strip()):
        return seg
    words = seg.split(" ")
    return " ".join(w if (i and w.lower() in SMALL_WORDS) else "-".join(p[:1].upper() + p[1:] for p in w.split("-"))
                    for i, w in enumerate(words))


def sentence_case(title: str, names: list[str]) -> str:
    """'SETTLEMENT AGREEMENT INFORMATION DATABASE ACT OF 2026' -> 'Settlement Agreement Information Database
    Act of 2026' when that is a bill title in the email, else 'Settlement agreement information ...'.
    Titles that aren't all caps are left alone."""
    t = " ".join(str(title or "").split())
    if not t or t != t.upper():
        return t
    out = t.lower()
    out = out[:1].upper() + out[1:]
    out = " — ".join(act_case(seg) for seg in re.split(r"\s*(?:--|—)\s*", out))
    for n in sorted(set(names) | set(KEEP_CAPS) | set(STATE_NAMES), key=len, reverse=True):
        if n:
            out = re.sub(rf"(?<![\w]){re.escape(n.lower())}(?![\w])", lambda m, n=n: n, out, flags=re.I)
    return out


STATE_NAMES = ["Alabama", "Alaska", "Arizona", "Arkansas", "California", "Colorado", "Connecticut", "Delaware",
               "Florida", "Georgia", "Hawaii", "Idaho", "Illinois", "Indiana", "Iowa", "Kansas", "Kentucky",
               "Louisiana", "Maine", "Maryland", "Massachusetts", "Michigan", "Minnesota", "Mississippi", "Missouri",
               "Montana", "Nebraska", "Nevada", "New Hampshire", "New Jersey", "New Mexico", "New York",
               "North Carolina", "North Dakota", "Ohio", "Oklahoma", "Oregon", "Pennsylvania", "Rhode Island",
               "South Carolina", "South Dakota", "Tennessee", "Texas", "Utah", "Vermont", "Virginia", "Washington",
               "West Virginia", "Wisconsin", "Wyoming", "Puerto Rico", "Guam"]


def _speaker(w: dict) -> str:
    tag = "-".join(x for x in (w.get("party"), w.get("state")) if x)
    return esc(w.get("name") or w.get("speaker")) + (f" ({esc(tag)})" if tag else "")


def floor_line(slug: str, s: dict, year: int | None = None, names: list[str] | None = None) -> str:
    """One link per Record section, always GovInfo."""
    chamber = CHAMBERS.get(str(s.get("chamber") or "").upper(), s.get("chamber") or "")
    who = (T["speaking"].format(speakers=", ".join(_speaker(w) for w in s.get("speakers") or []))
           if s.get("mention_kind") == "speech" else T["printed_text"])
    link = s.get("url") or govinfo_url(s["granule_id"])
    return (f"- {short_date(s.get('date'), year)}, {esc(chamber)}: "
            f"[{esc(sentence_case(s.get('title'), names or []))}]({url(link)}) — {who}")


def amendment_block(e: dict, year: int, does: dict | None = None) -> list[str]:
    """- Nov 10, Senate: [Senate Amendment 6881](Record) to [S. 3923](Congress.gov); then what it does."""
    from .does import NO_TEXT
    to = ""
    if e.get("bill"):
        to = T["amendment_to"].format(bill=f"[{esc(e['bill'])}]({url(congress.bill_url(e['bill_key']))})" if e.get("bill_key")
                                      else esc(e["bill"]))
    amendment = T["amendment"].format(chamber=esc(e["chamber"]), number=e["number"])
    head = f"- {short_date(e.get('date'), year)}, {esc(e['chamber'])}: [{amendment}]({url(e['url'])}){to}"
    line = (does or {}).get(e["key"])
    return [head + "  ", f"  {esc(line)}"] if line and line != NO_TEXT else [head]


def lead_and_rest(slug: str, opening: str | None, wk: dict, year: int) -> tuple[str | None, dict]:
    """The lead (escaped), with its bill's ID linked, and the week without that bill, so nothing in the lead is
    listed again below. Only when the lead names exactly one of the week's bills; a Record section about that bill
    alone goes too. Otherwise the lead is shown as is and the lists are unchanged."""
    if not opening:
        return None, wk
    text = esc(opening)
    items = wk["new_bills"] + wk["actions"]     # the lead is about the week's own items (opening.facts)
    pat = lambda b: re.compile(rf"(?<![\w.]){re.escape(bill_label(b, year))}(?![\w])")  # noqa: E731
    cited = {x["bill"]["key"]: x["bill"] for x in items if pat(x["bill"]).search(text)}
    if len(cited) != 1:
        return text, wk
    key, b = next(iter(cited.items()))
    text = pat(b).sub(lambda m: f"[{m.group(0)}]({url(bill_link(slug, b))})", text, count=1)
    rest = dict(wk)
    for k in ("new_bills", "actions"):   # the bill's late lines (dated before the week) stay in their own section
        rest[k] = [x for x in wk[k] if x["bill"]["key"] != key]
    rest["floor"] = [s for s in wk["floor"] if set(s.get("bills") or []) != {key}]
    return text, rest


def lead_names_a_bill(opening: str | None, wk: dict, year: int) -> bool:
    """Whether the lead names any of the week's bills (then the list below is "what else happened")."""
    if not opening:
        return False
    items = wk["new_bills"] + wk["actions"]
    return any(re.search(rf"(?<![\w.]){re.escape(bill_label(x['bill'], year))}(?![\w])", opening) for x in items)


def body(slug: str, name: str, start: dt.date, wk: dict, generated_at: str, eastern_date,
         opening: str | None = None, does: dict | None = None, coming: list | None = None, in_scope=None) -> str:
    """does: {bill key: plain sentence} from does.py (checked), or None. The footer says "Written with Claude"
    only when the email has Claude's text in it (the opening or a sentence other than does.NO_TEXT).
    coming: Coming up items (coming.shown), one line each, no description; in_scope: the issue's text patterns,
    used to shorten long meeting titles."""
    from .does import NO_TEXT
    end = start + dt.timedelta(days=6)
    y = end.year
    items = wk["new_bills"] + wk["actions"] + wk["late_actions"]
    names = [str(x["bill"].get("title") or "") for x in items] + [name]
    what = T["what_else_happened"] if lead_names_a_bill(opening, wk, y) else T["what_happened"]
    above = {x["bill"]["key"] for x in wk["new_bills"] + wk["actions"]}   # the lead's bill included
    lead, wk = lead_and_rest(slug, opening, wk, y)
    led = above - {x["bill"]["key"] for x in wk["new_bills"] + wk["actions"]}              # the lead's own bill
    # a bill that only cites the statute has one line near the end, whichever list it came from
    cites = [x for k in ("new_bills", "actions", "late_actions") for x in wk[k]
             if only_cites(x["bill"]) and not (k == "late_actions" and lead and x["bill"]["key"] in led)]
    wk = {**wk, **{k: [x for x in wk[k] if not only_cites(x["bill"])] for k in ("new_bills", "actions", "late_actions")}}
    out = [f"## {T['top_item']}", "", lead, ""] if lead else []
    if wk["new_bills"]:
        out += [f"## {T['new_bills']}", ""]
        for item in wk["new_bills"]:
            out += bill_block(slug, item, y, does)
        out.append("")
    if wk["actions"]:
        out += [f"## {what}", ""]
        for item in wk["actions"]:
            out += bill_block(slug, item, y, does)
        out.append("")
    # a Record section or amendment dated before the week goes with the late items, under its date (the Nov 16 PRA
    # example listed "Nov 10, Senate: Senate Amendment 6881 to S. 3923" in the week's own floor section)
    early = lambda x: str(x.get("date") or "")[:10] < start.isoformat()  # noqa: E731
    floor_now = [s for s in wk["floor"] if not early(s)]
    amend_now = [e for e in wk.get("amendments", []) if not early(e)]
    floor_late = [s for s in wk["floor"] if early(s)]
    amend_late = [e for e in wk.get("amendments", []) if early(e)]
    if floor_now or amend_now:
        out += [f"## {T['on_the_floor']}", ""]
        out += [floor_line(slug, s, y, names) for s in floor_now]
        for e in amend_now:
            out += amendment_block(e, y, does)
        out.append("")
    if wk["late_actions"] or floor_late or amend_late:
        # dated before the week, added to the data since the last email (select.late_actions); never the lead
        out += [f"## {T['late_heading']}", "", T["late_note"].format(days=LATE_LOOKBACK_DAYS), ""]
        for item in wk["late_actions"]:   # a bill already listed above keeps its "what it does" sentence there only
            out += bill_block(slug, item, y, None if item["bill"]["key"] in above else does)
        out += [floor_line(slug, s, y, names) for s in floor_late]
        for e in amend_late:
            out += amendment_block(e, y, does)
        out.append("")
    if cites:
        out += [f"## {T['only_cites'].format(name=name)}", ""] + cites_lines(slug, cites, y) + [""]
    if coming:
        out += [f"## {upcoming.HEADING}", ""] + [l for x in coming for l in upcoming.coming_up_block(x, "", in_scope)] + [""]
    claude = bool(opening) or any(v and v != NO_TEXT for v in (does or {}).values())
    out += [footer(how_url(slug.replace("_", "-")), REPO, claude)]
    return "\n".join(out)
