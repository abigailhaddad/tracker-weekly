"""A listed bill renamed since the text the tracker stored its passage from.

The tracker stores a passage from one text version of each bill (its govinfo_url) and Congress.gov's display title.
A bill number can be reused for new text: S. 1383, the Veterans Accessibility Advisory Committee Act as the Senate
passed it, came back from the House (Feb 11, 2026) as the SAVE America Act; H.R. 2347, the Survivor Justice Tax
Prevention Act, passed the Senate (Nov 19, 2026) as the Bipartisan American Affordability and Jobs Act of 2026. Two
things can then go wrong in a bill's line:
- the stored passage is from the earlier bill (Congress.gov lists the new version's titles a day or two after the
  vote; its text can take longer): the bill is shown under its current title with no "what it does" sentence, no
  sponsor (who introduced the earlier bill) and no part in the opening (congress_common.upcoming.renamed_since_text);
- the passage is current but the display title is still the earlier bill's (S. 1383's still is, Dec 1, 2026): the
  title of the passage's own text is shown instead (congress_common.upcoming.title_for_text).
Bills introduced in the week are not checked (one version). One bill whose titles can't be read is an item failure (llm.item_failed): it holds a send only if more than half the items fail.
"""
from __future__ import annotations

import html
import re

from congress_common import congress, http, upcoming


def titles(key: str) -> list[dict]:
    return congress.bill_title_rows(key)


def versions(key: str) -> dict[str, str]:
    c, t, n = key.split("-")
    return congress.text_versions(http.get(f"{congress.API}/bill/{c}/{t}/{n}/text", {"format": "json"}, key="congress"))


def plain(raw: str) -> str:
    return html.unescape(re.sub(r"(?s)<[^>]+>", " ", raw or ""))


def check(b: dict, fetch) -> dict:
    """{"renamed": bool, "title": the title to show, "old": the stored text's own title} for one tracker bill."""
    rows = titles(b["key"])
    pkg = b.get("govinfo_url")
    held = congress.version_code(pkg)
    display = b.get("title") or ""
    if not held:
        return {"renamed": False, "title": display, "old": display}
    vs = versions(b["key"])
    old = next((r["title"] for r in rows if r["version"] == held and "short" in r["type"].lower()), display)
    new = upcoming.renamed_since_text(rows, vs, pkg)
    if new:
        # the text's opening may already carry the new name (Congress.gov's titles lag the text): read it to be sure
        new = upcoming.renamed_since_text(rows, vs, pkg, plain(fetch(b)) or None)
    if new:
        return {"renamed": True, "title": new, "old": old}
    return {"renamed": False, "title": upcoming.title_for_text(display, rows, pkg), "old": old}


def mark(wk: dict, fetch) -> dict:
    """Checks every bill listed with actions (wk["actions"], wk["late_actions"]) and marks each in place: its title
    becomes the one to show; a renamed one gets renamed=True, stale_title and stale_text, and loses its passage, note,
    label and code sections (all from the earlier text) and its sponsor and cosponsor count (the earlier bill's).
    Returns what was found, for the run's meta; "hold" lists the bills whose titles could not be read (run.build records each as llm.item_failed)."""
    out = {"checked": 0, "renamed": [], "retitled": [], "hold": []}
    copies = {}                                         # the snapshot's own rows (Coming up, floor.py) stay as published
    for x in wk.get("actions", []) + wk.get("late_actions", []):
        k = x["bill"]["key"]
        if k in copies:
            x["bill"] = copies[k]
            continue
        b = x["bill"] = copies[k] = dict(x["bill"])
        try:
            c = check(b, fetch)
        except Exception as exc:  # noqa: BLE001 - not checked: the send is held
            out["hold"].append(f"titles of {b['key']} could not be read ({type(exc).__name__}: {exc}), so a rename "
                               f"since its stored text could not be ruled out")
            continue
        out["checked"] += 1
        if c["renamed"]:
            out["renamed"].append({"bill": b["key"], "title": c["title"], "stale_title": c["old"],
                                   "stale_text": b.get("govinfo_url")})
            for f in ("excerpt", "passage", "note", "match_type", "sections", "actor", "target", "caption", "usc_links",
                      "sponsor_name", "sponsor_party", "sponsor_state", "sponsor_bioguide", "cosponsor_count"):
                b.pop(f, None)
            b.update({"renamed": True, "stale_title": c["old"], "stale_text": b.get("govinfo_url")})
        elif c["title"] != b.get("title"):
            out["retitled"].append({"bill": b["key"], "title": c["title"], "display_title": b.get("title")})
        b["title"] = c["title"]
    return out
