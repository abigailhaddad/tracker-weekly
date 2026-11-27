"""Markdown email bodies. The lists come from the tracker's data; the optional opening paragraph is
written by Claude and has already passed opening.problems() before it gets here."""
from __future__ import annotations

import datetime as dt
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


def _bill_head(slug: str, b: dict) -> str:
    title = esc(b.get("title")) if b.get("title") else "(no title in the data)"
    out = f"**[{esc(bill_label(b))}]({url(tracker_url(slug, 'bill', b['key']))})** — {title}"
    if b.get("congress_url"):
        out += f" ([Congress.gov]({url(b['congress_url'])}))"
    return out


def new_bill_block(slug: str, item: dict, first_seen: str) -> list[str]:
    b = item["bill"]
    bits = []
    if b.get("introduced_date"):
        bits.append(f"Introduced {esc(b['introduced_date'])}" + (f" by {esc(b['sponsor_name'])}" if b.get("sponsor_name") else ""))
    bits.append(f"first found by the tracker {first_seen}")
    bits.append(f"tracker label: {esc(b.get('match_type'))}")
    if not item["actions"] and b.get("latest_action_date"):
        bits.append(f"latest action {esc(b['latest_action_date'])}: {esc(b.get('latest_action_text'))}")
    out = [f"- {_bill_head(slug, b)}  \n  " + "; ".join(bits) + "."]
    out += [f"  - {esc(str(a.get('date'))[:10])}: {esc(a.get('text'))}" for a in item["actions"]]
    return out


def action_block(slug: str, item: dict) -> list[str]:
    out = [f"- {_bill_head(slug, item['bill'])}"]
    for a in item["actions"]:
        out.append(f"  - {esc(str(a.get('date'))[:10])}: {esc(a.get('text'))}")
    return out


def _speaker(w: dict) -> str:
    tag = "-".join(x for x in (w.get("party"), w.get("state")) if x)
    return esc(w.get("name") or w.get("speaker")) + (f" ({esc(tag)})" if tag else "")


def floor_line(slug: str, s: dict) -> str:
    chamber = CHAMBERS.get(str(s.get("chamber") or "").upper(), s.get("chamber") or "")
    who = ("speaking: " + ", ".join(_speaker(w) for w in s.get("speakers") or [])
           if s.get("mention_kind") == "speech" else "text printed in the Record, not a member's remarks")
    out = (f"- {esc(s.get('date'))}, {esc(chamber)}: [{esc(s.get('title'))}]({url(tracker_url(slug, 'speech', s['granule_id']))})"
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
    if opening:
        out = [esc(opening), "",
               f"Everything the Legislative Issue Tracker recorded on the {esc(name)} from Monday, {start:%B} {start.day} "
               f"through Sunday, {end:%B} {end.day}, {end.year}, is below. "
               f"[All {esc(name)} bills on the tracker]({url(f'{SITE}/#/issue/{slug}')}).", ""]
    else:
        out = [f"What the Legislative Issue Tracker recorded on the {esc(name)} from Monday, {start:%B} {start.day} "
               f"through Sunday, {end:%B} {end.day}, {end.year}. "
               f"[All {esc(name)} bills on the tracker]({url(f'{SITE}/#/issue/{slug}')}).", ""]
    if wk["new_bills"]:
        out += [f"## New bills found ({len(wk['new_bills'])})", ""]
        for item in wk["new_bills"]:
            out += new_bill_block(slug, item, eastern_date(item["bill"].get("first_seen_at")).isoformat())
        out.append("")
    if wk["actions"]:
        out += [f"## Actions this week ({count_actions(wk['actions'])})", ""]
        for item in wk["actions"]:
            out += action_block(slug, item)
        out.append("")
    if wk["floor"]:
        out += [f"## Floor (Congressional Record) mentions ({len(wk['floor'])})", ""]
        out += [floor_line(slug, s) for s in wk["floor"]] + [""]
    if wk["late_actions"] or wk["late_floor"]:
        out += ["## Found this week, dated earlier", "",
                f"Dated in the {LOOKBACK_WORDS} before this week, but not in the tracker's data when the previous email "
                "was built: Congress posted it late, or the tracker's searches reached it late.", ""]
        if wk["late_actions"]:
            out += [f"Actions ({count_actions(wk['late_actions'])}):", ""]
            for item in wk["late_actions"]:
                out += action_block(slug, item)
            out.append("")
        if wk["late_floor"]:
            out += [f"Floor mentions ({len(wk['late_floor'])}):", ""]
            out += [floor_line(slug, s) for s in wk["late_floor"]] + [""]
    out += [f"*How this is made:* bills, actions and Congressional Record sections come from the "
            f"[Legislative Issue Tracker]({SITE}), which pulls them daily from Congress.gov and GovInfo. "
            "Actions and Record sections are listed by the date they happened; a newly found bill lists its "
            "actions from the past five weeks. Bills the tracker labels "
            "*related* (about a neighbouring statute) are left out, as are Record sections where every "
            "passage is about a neighbouring statute. The tracker label says how a bill touches the statute: "
            f"amends, exempts from, or references it. Data as of {esc(generated_at)}."
            + (" The opening paragraph is written by Claude, an AI model, from the items listed here. Code checks "
               "that every number, date, bill, name and committee in it appears in the tracker's data, and that each "
               "bill it mentions comes with a supporting quote from that bill's title, text or actions; a paragraph "
               "that fails is left out."
               if opening else "")]
    return "\n".join(out)
