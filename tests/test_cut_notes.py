"""When congress_common.actions.MAX_LINES cuts a bill's actions, the bill says how many were not listed
(Abigail, Dec 1, 2026: say when a cap cuts). Nothing is added when all fit."""
from congress_common import actions as acts

from tracker_weekly import render

HEARING = {"date": "2026-11-16", "text": "Committee on Commerce, Science, and Transportation. Hearings held."}
APPROVED = {"date": "2026-11-18", "text": "Committee on Commerce, Science, and Transportation. Ordered to be reported "
                                          "with an amendment in the nature of a substitute favorably."}
PASSED = {"date": "2026-11-19", "text": "Passed Senate with an amendment by Yea-Nay Vote. 62 - 33. Record Vote Number: 270."}
RECEIVED = {"date": "2026-11-20", "text": "Received in the House."}
B = {"key": "119-s-1234", "bill_type": "s", "congress": 119, "number": 1234, "title": "A bill",
     "congress_url": "https://www.congress.gov/bill/119th-congress/senate-bill/1234"}


def block(actions):
    return render.bill_block("privacy", {"bill": B, "actions": actions}, 2026)


def test_one_cut_action_is_counted():
    lines = block([HEARING, APPROVED, PASSED])
    assert lines[-3:] == ["  - Nov 18: Approved by Senate Commerce, with changes",
                          "  - Nov 19: Passed the Senate with changes, 62–33",
                          "  - 1 more action not listed"]
    assert acts.MAX_LINES == 2                                   # counting left the shared limit as it was


def test_two_cut_actions_plural():
    assert block([HEARING, APPROVED, PASSED, RECEIVED])[-1] == "  - 2 more actions not listed"


def test_no_note_when_all_fit():
    for xs in ([APPROVED, PASSED], [PASSED], []):
        assert not any("not listed" in l for l in block(xs))
