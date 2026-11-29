"""Save each sent edition as posts/<slug>/<week>.md for the Federal Data Stories site
(data-stories.abigailhaddad.com, repo abigailhaddad/data-stories), which reads this folder.

Only real sends are saved: not dry runs, drafts or examples. The body is exactly what was emailed. The front
matter also lists the tracker keys of the bills the email listed (`bills`, space-separated), which later runs read
to know what an issue has already emailed (emailed_bills; amendments.drop_repeats).
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

SENT = {"about_to_send", "in_flight", "sent", "scheduled", "imported"}


def write_post(root: Path, topic: str, slug: str, week: str, subject: str, body: str, sent_at: str | None = None,
               bills: list[str] | None = None) -> Path:
    sent_at = sent_at or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    path = root / "posts" / slug / f"{week}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    front = "\n".join([
        "---",
        f"topic: {json.dumps(topic, ensure_ascii=False)}",
        f"slug: {slug}",
        f"week: {week}",
        f"subject: {json.dumps(subject, ensure_ascii=False)}",
        f"sent_at: {sent_at}",
        f"bills: {' '.join(bills or [])}".rstrip(),
        "---",
    ])
    path.write_text(front + "\n" + body.rstrip("\n") + "\n", encoding="utf-8")
    return path


def front_matter(text: str) -> dict:
    """`key: value` lines between the --- fences (a double-quoted value is JSON, as write_post writes it)."""
    out = {}
    if not text.startswith("---\n") or (end := text.find("\n---\n", 3)) < 0:
        return out
    for line in text[4:end].split("\n"):
        k, _, v = line.partition(":")
        v = v.strip()
        out[k.strip()] = json.loads(v) if v.startswith('"') else v
    return out


def emailed_bills(root: Path, slug: str, before: str) -> dict[str, list[dict]]:
    """{bill key: [{"week", "sent_at", "post"}, ...]} for each bill listed in an edition of this topic sent for a week
    before `before` (posts/<slug>/<week>.md, newest first)."""
    out: dict[str, list[dict]] = {}
    for p in sorted((root / "posts" / slug).glob("*.md"), reverse=True):
        m = front_matter(p.read_text(encoding="utf-8"))
        if str(m.get("week", "")) >= before:
            continue
        for k in str(m.get("bills", "")).split():
            out.setdefault(k, []).append({"week": m.get("week"), "sent_at": m.get("sent_at"), "post": str(p)})
    return out


def was_sent(result: dict) -> bool:
    """topic-mail's result for a send: true when Buttondown has it sent or scheduled (or it already was)."""
    return (result.get("status") in SENT) or str(result.get("action", "")).startswith("skipped: already sent")
