"""
The journey from setup to everyday upkeep: why each step matters, records
that are missing or don't add up, rules shown as must or preference with
related rules flagged and their strictness changeable, a section's week in
the timetable, and what a moved lesson breaks.
"""
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.school import ClassGroup, Constraint, School, Subject, Teacher
from app.models.user import User
from app.services import sam, sam_actions as sa
from tests.test_sam_actions_more import P, confirm, q, s, undo  # noqa: F401


def _db_school(s):
    db = SessionLocal()
    return db, db.get(School, s.sid)


def test_steps_say_why_they_matter(client, s):
    body = client.get(f"/api/schools/{s.sid}/sam/next", headers=s.h).json()
    week = next(st for st in body["steps"] if st["title"] == "Set your school week")
    assert "grid every lesson has to fit into" in week["matters"]


def test_find_gaps_names_the_records(client, s):
    db, school = _db_school(s)
    try:
        db.add(Teacher(school_id=s.sid, name="Devi"))
        db.add(Subject(school_id=s.sid, name="Art"))
        db.add(ClassGroup(school_id=s.sid, grade="Grade 9", name="A"))
        db.commit()
        g = sam.find_gaps(db, school, {})
    finally:
        db.close()
    assert g["sections_without_a_plan"] == ["Grade 9 A"]
    assert "Devi" in g["teachers_with_no_subjects"] and "Devi" in g["teachers_not_in_any_plan"]
    assert g["subjects_in_no_plan"] == ["Art"]
    assert g["sections_over_the_week"] == []  # 8A has 2 of 6


def test_a_sections_week_comes_from_the_timetable(client, s):
    db, school = _db_school(s)
    try:
        sec = sam.find_section(db, school, {"name": "8A"})["sections"][0]
    finally:
        db.close()
    assert sec["week_in_current_timetable"] == {"timetable": "Version 1", "days": {
        "Monday": ["P1 Maths (Anil)"], "Tuesday": ["P2 Maths (Anil)"]}}


def test_rules_show_how_strict_flag_related_ones_and_can_change_strictness(client, s, monkeypatch):
    from app.routers import constraints as c_router
    db = SessionLocal()
    try:
        db.add(Constraint(school_id=s.sid, type="custom", description="Anil teaches only in the morning", is_hard=True, weight=1))
        db.commit()
    finally:
        db.close()
    monkeypatch.setattr(settings, "anthropic_api_key", "k")
    monkeypatch.setattr(c_router, "interpret_constraint", lambda payload, db, user: c_router.ConstraintInterpretResponse(
        understood=True, sentence="Anil is never free on Friday.", rule={"form": "availability", "strength": "preference"},
        unknown_names=[], confident=True))
    p = P("propose_add_rules", s, {"text": "Anil off on friday if possible"})
    assert p["changes"] == ["Anil is never free on Friday. (preference)"]
    assert any("Anil teaches only in the morning" in w for w in p["warnings"])
    rid = q(lambda db: db.query(Constraint).filter_by(description="Anil teaches only in the morning").one().id)
    p = P("propose_rule_strength", s, {"rule_id": rid, "strength": "preference"})
    assert p["changes"] == ["Anil teaches only in the morning: becomes a preference (kept when possible)"]
    res = confirm(client, s, p)
    assert q(lambda db: db.get(Constraint, rid).is_hard) is False
    undo(client, s, res)
    assert q(lambda db: db.get(Constraint, rid).is_hard) is True
    with pytest.raises(sa.ActionError, match="already a must"):
        P("propose_rule_strength", s, {"rule_id": rid, "strength": "must"})


def test_a_moved_lesson_says_what_it_now_breaks(client, s, monkeypatch):
    from app.routers import timetables as tt_r
    monkeypatch.setattr(tt_r, "move_slot", lambda *a, **k: SimpleNamespace(
        violations=[SimpleNamespace(description="Maths only in the first 2 periods")]))
    p = P("propose_move_lesson", s, {"section": "8A", "from_day": "Monday", "from_period": 1, "to_day": "Monday", "to_period": 3})
    res = confirm(client, s, p)
    assert res["message"] == "Moved, but a rule is now broken."
    assert res["details"] == ["The timetable now breaks: Maths only in the first 2 periods"]


def test_sam_is_guided_through_the_journey(client, s, monkeypatch):
    calls = []

    class Client:
        def __init__(self, **_):
            self.messages = SimpleNamespace(create=lambda **kw: (calls.append(kw), SimpleNamespace(
                content=[SimpleNamespace(type="text", text="Hi")], stop_reason="end_turn",
                usage=SimpleNamespace(input_tokens=1, output_tokens=1)))[1])

    import anthropic
    monkeypatch.setattr(anthropic, "Anthropic", Client)
    monkeypatch.setattr(settings, "anthropic_api_key", "k")
    client.post(f"/api/schools/{s.sid}/sam", headers=s.h, json={"messages": [{"role": "user", "content": "hi"}]})
    rules = calls[0]["system"][0]["text"]
    assert "Through the journey" in rules and "find_gaps" in rules
    assert "## Which file to upload, and where" in rules
    assert any(t["name"] == "find_gaps" for t in calls[0]["tools"])
    assert any(t["name"] == "propose_rule_strength" for t in calls[0]["tools"])
