"""
Trust and control: Sam's boundaries in one place (shown per role), the
timetable check as the only basis for calling a timetable fine, rules
reported with whether Rivelle enforces them and whether the timetable in
use has them, cards that say who they affect, and a history of changes
with Undo where it's still possible.
"""
import json
from types import SimpleNamespace

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.school import Constraint, School, SchoolMembership
from app.models.user import User
from app.services import sam, sam_actions as sa
from tests.conftest import signup
from tests.test_sam_actions_more import P, confirm, q, s  # noqa: F401


def _viewer(client, s):
    _, vh = signup(client, email="v@v.com")
    db = SessionLocal()
    try:
        db.add(SchoolMembership(school_id=s.sid, user_id=db.query(User).filter_by(email="v@v.com").one().id, role="viewer"))
        db.commit()
    finally:
        db.close()
    return vh


def test_capabilities_fit_the_role(client, s):
    admin = client.get(f"/api/schools/{s.sid}/sam/capabilities", headers=s.h).json()
    assert admin["prepares"] and "Apply" in admin["applies_after_ok"]
    assert any(n["what"].startswith("Payments") for n in admin["not_sam"])
    viewer = client.get(f"/api/schools/{s.sid}/sam/capabilities", headers=_viewer(client, s)).json()
    assert viewer["prepares"] == [] and viewer["applies_after_ok"].startswith("Nothing")


def test_timetable_check_is_rivelles_own(client, s):
    db = SessionLocal()
    try:
        school = db.get(School, s.sid)
        out = sam.timetable_check(db, school, {})
        assert out["timetable"] == "Version 1" and out["rules_broken_count"] >= 0
        # The custom rule was added after Version 1 was made? It came first in the fixture, so it's in.
        assert "verdict" in out
    finally:
        db.close()


def test_rules_say_whether_they_are_enforced_and_in_the_timetable(client, s):
    db = SessionLocal()
    try:
        out = sam.list_rules(db, db.get(School, s.sid), {})
    finally:
        db.close()
    (r,) = out["rules"]
    assert r["rule"] == "No PE after lunch"
    assert r["enforced"] is False  # a free-text rule Rivelle can't apply as written
    assert "in_timetable_in_use" in r and "enforced=false" in out["note"]


def test_cards_say_who_they_affect(client, s, monkeypatch):
    calls, replies = [], [
        SimpleNamespace(content=[SimpleNamespace(type="tool_use", id="c1", name="propose_assign_teacher",
                                                 input={"understood": "Chitra takes Maths in 8A.", "subject": "Maths",
                                                        "teacher": "Chitra", "sections": ["8A"]})],
                        stop_reason="tool_use", usage=SimpleNamespace(input_tokens=1, output_tokens=1)),
        SimpleNamespace(content=[SimpleNamespace(type="text", text="Check it.")], stop_reason="end_turn",
                        usage=SimpleNamespace(input_tokens=1, output_tokens=1)),
    ]

    class Client:
        def __init__(self, **_):
            self.messages = SimpleNamespace(create=lambda **kw: (calls.append(kw), replies.pop(0))[1])

    import anthropic
    monkeypatch.setattr(anthropic, "Anthropic", Client)
    monkeypatch.setattr(settings, "anthropic_api_key", "k")
    body = client.post(f"/api/schools/{s.sid}/sam", headers=s.h,
                       json={"messages": [{"role": "user", "content": "chitra for 8a maths"}]}).json()
    (card,) = body["actions"]
    assert "Grade 8 A (section)" in card["affects"] and "Chitra (teacher)" in card["affects"]
    rules = calls[0]["system"][0]["text"]
    assert "Never say a timetable is valid" in rules and "Boundaries" in rules and "I'd suggest" in rules


def test_history_lists_changes_and_offers_undo_to_whoever_made_them(client, s):
    res = confirm(client, s, P("propose_add_sections", s, {"sections": [{"grade": "Grade 9", "name": "A"}]}))
    hist = client.get(f"/api/schools/{s.sid}/sam/history", headers=s.h).json()
    assert hist[0]["title"] == "Add 1 section" and hist[0]["undone"] is False and hist[0]["undo_token"]
    # Someone else sees it, without Undo.
    viewer_hist = client.get(f"/api/schools/{s.sid}/sam/history", headers=_viewer(client, s)).json()
    assert viewer_hist[0]["undo_token"] is None
    client.post(f"/api/schools/{s.sid}/sam/actions/undo", json={"token": res["undo_token"]}, headers=s.h)
    hist = client.get(f"/api/schools/{s.sid}/sam/history", headers=s.h).json()
    applied = next(h for h in hist if h["op"] == "apply")
    assert applied["undone"] is True and applied["undo_token"] is None
    assert any(h["op"] == "undo" for h in hist)
