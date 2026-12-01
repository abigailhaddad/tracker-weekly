import pytest


@pytest.fixture(autouse=True)
def no_live_coming_up(monkeypatch, request):
    """Tests never query Congress.gov or the House floor schedule: Coming up is empty unless a test supplies it."""
    if "real_collect" in request.keywords:
        return
    from tracker_weekly import coming
    monkeypatch.setattr(coming, "collect", lambda core, now=None: {
        "items": [], "as_of": "2026-11-28T12:00:00+00:00", "meetings_checked": False, "note": None, "errors": [],
        "excluded": {}, "rechecked_at": None, "changes": [], "considered": []})


@pytest.fixture(autouse=True)
def no_live_amendment_text(monkeypatch, request):
    """Tests never fetch Record text from GovInfo; a test that needs it supplies `read`."""
    from tracker_weekly import amendments
    def refuse(s):
        raise RuntimeError("no network in tests")
    monkeypatch.setattr(amendments, "fetch", refuse)


@pytest.fixture(autouse=True)
def no_live_record(monkeypatch, request):
    """Tests never read the Congressional Record from GovInfo: the week's matching sections are the core's
    test-only "record_sections" (none unless a test supplies them); test_floor.py tests floor.collect itself."""
    if "real_collect" in request.keywords:
        return
    from tracker_weekly import floor
    real = floor.collect
    monkeypatch.setattr(floor, "collect", lambda core, start, as_of, **k: real(
        core, start, as_of, list_issues=lambda a, b: [], read_day=lambda d: []) | {"sections": list(core.get("record_sections") or [])})


@pytest.fixture(autouse=True)
def no_live_subject_call(monkeypatch):
    """Tests never call the model for the subject line (congress_common.subject.ask): the subject falls back to the
    opening's text unless a test supplies its own."""
    from congress_common import subject

    def refuse(*a, **k):
        raise RuntimeError("no model call in tests")
    monkeypatch.setattr(subject, "ask", refuse)


@pytest.fixture(autouse=True)
def no_live_titles(monkeypatch):
    """Tests never ask Congress.gov for a bill's titles or text versions (renamed.py): no titles listed, so no bill is
    renamed or retitled unless a test supplies its own."""
    from tracker_weekly import renamed
    monkeypatch.setattr(renamed, "titles", lambda key: [])
    monkeypatch.setattr(renamed, "versions", lambda key: {})
