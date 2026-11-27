"""Markdown email bodies. The lists come from the tracker's data; the optional opening paragraph is
written by Claude and has already passed opening.problems() before it gets here."""
from __future__ import annotations

import datetime as dt
import re
import html
from urllib.parse import quote

SITE = ""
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


def bill_label(b: dict) -> str:
    t = BILL_TYPES.get(str(b.get("bill_type") or "").lower())
    if t and b.get("number") is not None:
        return f"{t} {b['number']} ({ordinal(b.get('congress'))} Congress)"
    return str(b.get("key"))


def week_label(start: dt.date) -> str:
    end = start + dt.timedelta(days=6)
    return (f"{start:%B} {start.day}–{end.day}, {end.year}" if start.month == end.month
            else f"{start:%B} {start.day} – {end:%B} {end.day}, {end.year}")


_LISTED = re.compile(r"^(Rep|Sen|Del|Res\.\s*Comm)\.?\s+([^,\[]+?),\s*([^\[]+?)\s*\[([A-Z]{1,2})-([A-Z]{2})(?:-\d+)?\]")
LABEL_WORDS = {"amends": "amends", "exempts": "exempts from", "references": "references"}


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


def _bill_head(slug: str, b: dict) -> str:
    title = esc(b.get("title")) if b.get("title") else "(no title in the data)"
    out = f"**[{esc(bill_label(b))}]({url(tracker_url(slug, 'bill', b['key']))})** — {title}"
    if b.get("congress_url"):
        out += f" ([Congress.gov]({url(b['congress_url'])}))"
    return out


def new_bill_block(slug: str, item: dict, name: str, year: int) -> list[str]:
    b = item["bill"]
    bits = []
    if b.get("sponsor_name"):
        bits.append(esc(member(b["sponsor_name"])))
    if b.get("introduced_date"):
        bits.append(f"introduced {short_date(b['introduced_date'], year)}")
    if LABEL_WORDS.get(b.get("match_type")):
        bits.append(f"{LABEL_WORDS[b['match_type']]} the {esc(name)}")
    if not item["actions"] and b.get("latest_action_date"):
        bits.append(f"latest: {short_date(b['latest_action_date'], year)}, {esc(b.get('latest_action_text'))}")
    out = [f"- {_bill_head(slug, b)}  \n  " + " · ".join(bits)]
    out += [f"  - {short_date(a.get('date'), year)}: {esc(a.get('text'))}" for a in item["actions"]]
    return out


def action_block(slug: str, item: dict, year: int | None = None) -> list[str]:
    out = [f"- {_bill_head(slug, item['bill'])}"]
    for a in item["actions"]:
        out.append(f"  - {short_date(a.get('date'), year)}: {esc(a.get('text'))}")
    return out


def _speaker(w: dict) -> str:
    tag = "-".join(x for x in (w.get("party"), w.get("state")) if x)
    return esc(w.get("name") or w.get("speaker")) + (f" ({esc(tag)})" if tag else "")


def floor_line(slug: str, s: dict, year: int | None = None) -> str:
    chamber = CHAMBERS.get(str(s.get("chamber") or "").upper(), s.get("chamber") or "")
    who = ("speaking: " + ", ".join(_speaker(w) for w in s.get("speakers") or [])
           if s.get("mention_kind") == "speech" else "text printed in the Record, not a member's remarks")
    out = (f"- {short_date(s.get('date'), year)}, {esc(chamber)}: [{esc(s.get('title'))}]({url(tracker_url(slug, 'speech', s['granule_id']))})"
           f" — {who}")
    if s.get("url"):
        out += f" ([GovInfo]({url(s['url'])}))"
    return out


def count_actions(items: list[dict]) -> str:
    n = sum(len(x["actions"]) for x in items)
    return f"{n} action{'s' if n != 1 else ''} on {len(items)} bill{'s' if len(items) != 1 else ''}"


def body(slug: str, name: str, start: dt.date, wk: dict, generated_at: str, eastern_date,
         opening: str | None = None) -> str:
    end = start + dt.timedelta(days=6)
    y = end.year
    all_bills = f"[All {esc(name)} bills on the tracker]({url(f'{SITE}/#/issue/{slug}')})"
    out = ([esc(opening), ""] if opening else []) + [all_bills + ".", ""]   # the subject already gives the week
    if wk["new_bills"]:
        out += ["## New bills", ""]
        for item in wk["new_bills"]:
            out += new_bill_block(slug, item, name, y)
        out.append("")
    if wk["actions"]:
        out += ["## What happened this week", ""]
        for item in wk["actions"]:
            out += action_block(slug, item, y)
        out.append("")
    if wk["floor"]:
        out += ["## On the floor (Congressional Record)", ""]
        out += [floor_line(slug, s, y) for s in wk["floor"]] + [""]
    if wk["late_actions"] or wk["late_floor"]:
        out += ["## Found this week, dated earlier", "",
                f"Dated in the {LOOKBACK_WORDS} before this week; Congress posted it late, or the tracker found it late.", ""]
        for item in wk["late_actions"]:
            out += action_block(slug, item, y)
        out += [floor_line(slug, s, y) for s in wk["late_floor"]]
        out.append("")
    slug_site = slug.replace("_", "-")
    if opening:
        out += ["*Opening paragraph written by Claude, an AI model; every number, date, bill, name and committee "
                "in it is checked in code against the tracker's data.*", ""]
    out += [f"*How this is made, and past editions: https://data-stories.abigailhaddad.com/{slug_site}/#how*"]
    return "\n".join(out)
