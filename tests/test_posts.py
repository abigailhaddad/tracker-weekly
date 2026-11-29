"""Posts for the Federal Data Stories site: topic-mail writes them (topic_mail.posts); every saved post meets the
hub's contract, its topic the issue's Buttondown tag."""
from pathlib import Path

import topic_mail.posts
from topic_mail import checks

from tracker_weekly import llm, run

ROOT = Path(__file__).resolve().parents[1]


def test_run_writes_posts_with_topic_mail():
    assert run.posts is topic_mail.posts


def test_posts_meet_the_hub_contract():
    tags = {slug.replace("_", "-"): v["tag"] for slug, v in llm.CONFIG["issues"].items()}   # posts/<slug>, slug with -
    assert not checks.post_problems(ROOT, tags)
