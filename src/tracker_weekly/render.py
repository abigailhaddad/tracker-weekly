"""Markdown email bodies. The lists come from the tracker's data; the optional opening paragraph is
written by Claude and has already passed opening.problems() before it gets here."""
from __future__ import annotations

import datetime as dt
import re
import html
from urllib.parse import quote

from . import actions as acts

SITE = ""
REPO = "https://github.com/abigailhaddad/tracker-weekly"   # the one place the repo URL is written (email footer)
BILL_TYPES = {"hr": "H.R.", "s": "S.", "hres": "H.Res.", "sres": "S.Res.", "hjres": "H.J.Res.",
              "sjres": "S.J.Res.", "hconres": "H.Con.Res.", "sconres": "S.Con.Res."}
LOOKBACK_WORDS = "two weeks"  # select.LATE_LOOKBACK_DAYS = 14; a test keeps the two in step
CHAMBERS = {"HOUSE": "House", "SENATE": "Senate", "EXTENSIONS": "Extensions of Remarks", "DIGEST": "Daily Digest"}


def esc(s) -> str:
    """Text from the data, safe in a Markdown body that Buttondown renders as HTML:
    HTML-escaped first (a title with < or & can't open a tag), then Markdown's own
    punctuation backslash-escaped so it can't start emphasis, a link, or code."""
    s = html.escape(" ".join(str(s if s is not None else "").split()), quote=False)
    for ch in "\\*_[]`":
        s = s.replace(ch, "\\" + ch)
    return s


def url(u: str) -> str:
    """A URL safe inside Markdown's (...): spaces, parentheses and quotes percent-encoded."""
    return quote(str(u), safe=":/?#=&%@+,;~.-_!$")


def tracker_url(slug: str, kind: str, item_id: str) -> str:
    return f"{SITE}/#/issue/{slug}/{kind}/{quote(str(item_id), safe='')}"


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
        return f"{t} {b['number']}" + (f" ({ordinal(b.get('congress'))} Congress)" if old else "")
    return str(b.get("key"))


def week_label(start: dt.date) -> str:
    end = start + dt.timedelta(days=6)
    return (f"{start:%B} {start.day}–{end.day}, {end.year}" if start.month == end.month
            else f"{start:%B} {start.day} – {end:%B} {end.day}, {end.year}")


_LISTED = re.compile(r"^(Rep|Sen|Del|Res\.\s*Comm)\.?\s+([^,\[]+?),\s*([^\[]+?)\s*\[([A-Z]{1,2})-([A-Z]{2})(?:-\d+)?\]")


def member(listed: str | None) -> str:
    """Congress.gov's "Rep. Cloud, Michael [R-TX-27]" as "Rep. Michael Cloud (R-TX)"."""
    m = _LISTED.match(str(listed or "").strip())
    if not m:
        return str(listed or "")
    return f"{m.group(1)}. {m.group(3).strip()} {m.group(2).strip()} ({m.group(4)}-{m.group(5)})"


def short_date(d, year: int | None = None) -> str:
    """'2026-11-10' as 'Nov 10' (with the year when it isn't `year`)."""
    try:
        x = dt.date.fromisoformat(str(d)[:10])
    except ValueError:
        return str(d)
    return f"{x:%b} {x.day}" + (f", {x.year}" if year and x.year != year else "")


def short_week(start: dt.date) -> str:
    end = start + dt.timedelta(days=6)
    return (f"{start:%b} {start.day}–{end.day}, {end.year}" if start.month == end.month
            else f"{start:%b} {start.day} – {end:%b} {end.day}, {end.year}")


def bill_link(slug: str, b: dict) -> str:
    """One link per bill: Congress.gov when the data has it, else the tracker's page."""
    return b.get("congress_url") or tracker_url(slug, "bill", b["key"])


def bill_block(slug: str, item: dict, year: int, does: dict | None = None) -> list[str]:
    """- **[H.R. 7934](link)**, its title, from its sponsor; then what it does; then at most
    actions.MAX_LINES plain action lines."""
    b = item["bill"]
    head = f"- **[{esc(bill_label(b, year))}]({url(bill_link(slug, b))})**"
    if b.get("title"):
        head += f", {esc(b['title'])}"
    if b.get("sponsor_name"):
        head += f", from {esc(member(b['sponsor_name']))}"
    out = [head]
    if does and does.get(b["key"]):
        out[0] += "  "
        out.append(f"  {esc(does[b['key']])}")
    out += [f"  - {short_date(d, year)}: {esc(x)}" for d, x in acts.lines(item["actions"], b.get("bill_type") or "")]
    return out


# Words kept capitalised when an ALL-CAPS Record title is put in sentence case.
KEEP_CAPS = ["Congress", "House", "Senate", "United States", "U.S.", "American", "America", "Coast Guard",
             "Paperwork Reduction Act", "Jones Act", "Merchant Marine Act", "National Defense Authorization Act"]


def sentence_case(title: str, names: list[str]) -> str:
    """'SETTLEMENT AGREEMENT INFORMATION DATABASE ACT OF 2026' -> 'Settlement Agreement Information Database
    Act of 2026' when that is a bill title in the email, else 'Settlement agreement information ...'.
    Titles that aren't all caps are left alone."""
    t = " ".join(str(title or "").split())
    if not t or t != t.upper():
        return t
    out = t.lower()
    out = out[:1].upper() + out[1:]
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
    """One link per Record section: GovInfo when the data has it, else the tracker's page."""
    chamber = CHAMBERS.get(str(s.get("chamber") or "").upper(), s.get("chamber") or "")
    who = ("speaking: " + ", ".join(_speaker(w) for w in s.get("speakers") or [])
           if s.get("mention_kind") == "speech" else "text printed in the Record, not a member's remarks")
    link = s.get("url") or tracker_url(slug, "speech", s["granule_id"])
    return (f"- {short_date(s.get('date'), year)}, {esc(chamber)}: "
            f"[{esc(sentence_case(s.get('title'), names or []))}]({url(link)}) — {who}")


def lead_and_rest(slug: str, opening: str | None, wk: dict, year: int) -> tuple[str | None, dict]:
    """The lead (escaped), with its bill's ID linked, and the week without that bill, so nothing in the lead is
    listed again below. Only when the lead names exactly one of the week's bills; a Record section about that bill
    alone goes too. Otherwise the lead is shown as is and the lists are unchanged."""
    if not opening:
        return None, wk
    text = esc(opening)
    items = wk["new_bills"] + wk["actions"] + wk["late_actions"]
    pat = lambda b: re.compile(rf"(?<![\w.]){re.escape(bill_label(b, year))}(?![\w])")  # noqa: E731
    cited = {x["bill"]["key"]: x["bill"] for x in items if pat(x["bill"]).search(text)}
    if len(cited) != 1:
        return text, wk
    key, b = next(iter(cited.items()))
    text = pat(b).sub(lambda m: f"[{m.group(0)}]({url(bill_link(slug, b))})", text, count=1)
    rest = dict(wk)
    for k in ("new_bills", "actions", "late_actions"):
        rest[k] = [x for x in wk[k] if x["bill"]["key"] != key]
    for k in ("floor", "late_floor"):
        rest[k] = [s for s in wk[k] if set(s.get("bills") or []) != {key}]
    return text, rest


def body(slug: str, name: str, start: dt.date, wk: dict, generated_at: str, eastern_date,
         opening: str | None = None, does: dict | None = None) -> str:
    """does: {bill key: plain sentence} from does.py (checked), or None. The footer says "Written with Claude"
    only when the email has Claude's text in it (the opening or a sentence other than does.NO_TEXT)."""
    from .does import NO_TEXT
    end = start + dt.timedelta(days=6)
    y = end.year
    all_bills = f"[All {esc(name)} bills on the tracker]({url(f'{SITE}/#/issue/{slug}')})"
    items = wk["new_bills"] + wk["actions"] + wk["late_actions"]
    names = [str(x["bill"].get("title") or "") for x in items] + [name]
    lead, wk = lead_and_rest(slug, opening, wk, y)
    out = ([lead, ""] if lead else []) + [all_bills + ".", ""]   # the subject already gives the week
    if wk["new_bills"]:
        out += ["## New bills", ""]
        for item in wk["new_bills"]:
            out += bill_block(slug, item, y, does)
        out.append("")
    if wk["actions"]:
        out += ["## What happened this week", ""]
        for item in wk["actions"]:
            out += bill_block(slug, item, y, does)
        out.append("")
    if wk["floor"]:
        out += ["## On the floor (Congressional Record)", ""]
        out += [floor_line(slug, s, y, names) for s in wk["floor"]] + [""]
    if wk["late_actions"] or wk["late_floor"]:
        out += ["## Found this week, dated earlier", "",
                f"Dated in the {LOOKBACK_WORDS} before this week; Congress posted it late, or the tracker found it late.", ""]
        for item in wk["late_actions"]:
            out += bill_block(slug, item, y, does)
        out += [floor_line(slug, s, y, names) for s in wk["late_floor"]]
        out.append("")
    how = f"[How this is made](https://data-stories.abigailhaddad.com/{slug.replace('_', '-')}/#how) · [Code]({REPO})"
    claude = bool(opening) or any(v and v != NO_TEXT for v in (does or {}).values())
    out += [("Written with Claude. " if claude else "") + how]
    return "\n".join(out)
