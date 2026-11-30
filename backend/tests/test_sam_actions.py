"""
Sam's first actions: each is proposed (nothing changes), confirmed with the
signed token (the change is made through the app's own handlers), and where
it can be, undone.
"""
import json
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.school import ClassGroup, Constraint, Period, School, Subject, SubjectRequirement, Teacher, Timetable
from app.models.user import User
from app.services import sam_actions as sa
from tests.conftest import create_school, signup


@pytest.fixture
def school(client):
    _, h = signup(client)
    sid = create_school(client, h)["id"]
    return SimpleNamespace(h=h, sid=sid)


def _propose(name, sid, args, role="admin"):
    db = SessionLocal()
    try:
        school = db.get(School, sid)
        user = db.query(User).filter(User.email == "a@a.com").one()
        return sa.BUILDERS[name](db, school, user, role, args)
    finally:
        db.close()


def _confirm(client, s, prop):
    r = client.post(f"/api/schools/{s.sid}/sam/actions/confirm", json={"token": prop["token"]}, headers=s.h)
    assert r.status_code == 200, r.text
    return r.json()


def _undo(client, s, result):
    r = client.post(f"/api/schools/{s.sid}/sam/actions/undo", json={"token": result["undo_token"]}, headers=s.h)
    assert r.status_code == 200, r.text
    return r.json()


def _count(model, **f):
    db = SessionLocal()
    try:
        return db.query(model).filter_by(**f).count()
    finally:
        db.close()


def _week(client, s, days=5, ppd=6):
    p = _propose("propose_set_week", s.sid, {"days": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"][:days],
                                            "periods_per_day": ppd, "breaks": [{"after": 3, "label": "Lunch"}] if ppd > 3 else []})
    _confirm(client, s, p)


def test_add_sections_propose_confirm_undo(client, school):
    p = _propose("propose_add_sections", school.sid, {"sections": [
        {"grade": "Grade 6", "name": "A"}, {"grade": "Grade 6", "name": "B"}, {"grade": "Grade 6", "name": "A"}]})
    assert p["changes"] == ["Add Grade 6 A", "Add Grade 6 B"]
    assert _count(ClassGroup, school_id=school.sid) == 0  # proposing changes nothing
    res = _confirm(client, school, p)
    assert res["message"] == "Added 2 sections."
    assert _count(ClassGroup, school_id=school.sid) == 2
    # Proposing again: already there.
    with pytest.raises(sa.ActionError, match="already there"):
        _propose("propose_add_sections", school.sid, {"sections": [{"grade": "Grade 6", "name": "A"}]})
    assert _undo(client, school, res)["message"].startswith("Undone")
    assert _count(ClassGroup, school_id=school.sid) == 0


def test_viewers_cannot_be_offered_changes(client, school):
    with pytest.raises(sa.ActionError, match="Only a school admin"):
        _propose("propose_add_sections", school.sid, {"sections": [{"grade": "6", "name": "A"}]}, role="viewer")


def test_tokens_are_bound_to_the_school_and_the_user(client, school):
    p = _propose("propose_add_subjects", school.sid, {"subjects": [{"name": "Maths"}]})
    _, other = signup(client, email="b@b.com")
    other_sid = create_school(client, other, name="Other")["id"]
    assert client.post(f"/api/schools/{other_sid}/sam/actions/confirm", json={"token": p["token"]}, headers=other).status_code == 403
    assert client.post(f"/api/schools/{school.sid}/sam/actions/confirm", json={"token": "x" * 40}, headers=school.h).status_code == 400
    assert _count(Subject, school_id=school.sid) == 0


def test_set_week_shows_what_changes(client, school):
    p = _propose("propose_set_week", school.sid, {"days": ["mon", "tue", "wed", "thu", "fri"], "periods_per_day": 7,
                                                   "breaks": [{"after": 4, "label": "Lunch"}]})
    assert "Days: Mon, Tue, Wed, Thu, Fri" in p["changes"] and "7 periods a day" in p["changes"]
    assert _count(Period, school_id=school.sid) == 0
    _confirm(client, school, p)
    db = SessionLocal()
    try:
        lessons = [x for x in db.query(Period).filter_by(school_id=school.sid) if (x.kind or "lesson") == "lesson"]
        assert len(lessons) == 35
    finally:
        db.close()
    with pytest.raises(sa.ActionError, match="already"):
        _propose("propose_set_week", school.sid, {"periods_per_day": 7})


def test_subjects_and_teachers(client, school):
    p = _propose("propose_add_subjects", school.sid, {"subjects": [{"name": "Maths"}, {"name": "Chemistry", "needs_lab": True, "batches": 2}]})
    assert "Add Chemistry (needs a lab), split into 2 batches" in p["changes"]
    _confirm(client, school, p)
    with pytest.raises(sa.ActionError, match="aren't in Rivelle yet: Physics"):
        _propose("propose_add_teachers", school.sid, {"teachers": [{"name": "Priya", "subjects": ["Physics"]}]})
    p = _propose("propose_add_teachers", school.sid, {"teachers": [{"name": "Priya Raman", "subjects": ["maths"], "max_periods_per_week": 30}]})
    assert p["changes"] == ["Add Priya Raman: Maths; at most 30 periods a week"]
    _confirm(client, school, p)
    p = _propose("propose_change_teacher", school.sid, {"teacher": "Priya", "add_subjects": ["Chemistry"], "rename_to": "Priya R"})
    res = _confirm(client, school, p)
    db = SessionLocal()
    try:
        t = db.query(Teacher).filter_by(school_id=school.sid).one()
        assert t.name == "Priya R" and len(t.qualified_subject_ids) == 2
    finally:
        db.close()
    _undo(client, school, res)
    db = SessionLocal()
    try:
        t = db.query(Teacher).filter_by(school_id=school.sid).one()
        assert t.name == "Priya Raman" and len(t.qualified_subject_ids) == 1
    finally:
        db.close()
    p = _propose("propose_change_subject", school.sid, {"subject": "Chemistry", "batches": 0})
    assert p["changes"] == ["Chemistry: not split into batches"]


def test_teacher_unavailable(client, school):
    _week(client, school)
    _confirm(client, school, _propose("propose_add_teachers", school.sid, {"teachers": [{"name": "Ravi"}]}))
    p = _propose("propose_teacher_unavailable", school.sid, {"teacher": "ravi", "times": [
        {"day": "Friday", "from_period": 4}, {"day": "Monday"}]})
    assert p["changes"] == ["Ravi not available: Friday: periods 4 to 6", "Ravi not available: Monday: the whole day"]
    res = _confirm(client, school, p)
    db = SessionLocal()
    try:
        assert len(db.query(Teacher).filter_by(school_id=school.sid).one().unavailable_period_ids) == 9
    finally:
        db.close()
    _undo(client, school, res)
    db = SessionLocal()
    try:
        assert db.query(Teacher).filter_by(school_id=school.sid).one().unavailable_period_ids == []
    finally:
        db.close()


def test_periods_teachers_and_copying_plans(client, school):
    _week(client, school, days=5, ppd=6)  # 30 lessons
    _confirm(client, school, _propose("propose_add_sections", school.sid, {"sections": [
        {"grade": "Grade 8", "name": n} for n in "ABC"]}))
    _confirm(client, school, _propose("propose_add_subjects", school.sid, {"subjects": [{"name": "Maths"}, {"name": "English"}]}))
    _confirm(client, school, _propose("propose_add_teachers", school.sid, {"teachers": [{"name": "Anil", "subjects": ["Maths"]}, {"name": "Bina"}]}))

    p = _propose("propose_set_periods", school.sid, {"subject": "Maths", "periods_per_week": 6, "sections": ["8A", "VIII-B"], "teacher": "Anil"})
    assert p["changes"] == ["Grade 8 A: Maths, 6 periods a week, taught by Anil", "Grade 8 B: Maths, 6 periods a week, taught by Anil"]
    res = _confirm(client, school, p)
    assert _count(SubjectRequirement) == 2
    # Bina doesn't teach Maths yet: assigning her says so and adds it.
    p = _propose("propose_assign_teacher", school.sid, {"subject": "Maths", "teacher": "Bina", "sections": ["Grade 8"]})
    assert "Also mark Bina as teaching Maths" in p["changes"]
    assert any("Grade 8 C (no Maths in its plan yet)" in w for w in p["warnings"])
    _confirm(client, school, p)
    db = SessionLocal()
    try:
        bina = db.query(Teacher).filter_by(name="Bina").one()
        assert db.query(SubjectRequirement).filter_by(preferred_teacher_id=bina.id).count() == 2
        assert len(bina.qualified_subject_ids) == 1
    finally:
        db.close()
    # Too many periods for the week is a warning.
    p = _propose("propose_set_periods", school.sid, {"subject": "English", "periods_per_week": 30, "sections": ["8A"]})
    assert any("would have 36 periods but the week has 30" in w for w in p["warnings"])
    # Copy A's plan to C, then undo.
    p = _propose("propose_copy_plan", school.sid, {"from_section": "8A", "to_sections": ["8C"]})
    cres = _confirm(client, school, p)
    assert _count(SubjectRequirement) == 3
    _undo(client, school, cres)
    assert _count(SubjectRequirement) == 2
    # Undo the first plan change: both rows go.
    _undo(client, school, res)
    assert _count(SubjectRequirement) == 0
    with pytest.raises(sa.ActionError, match="couldn't find these sections: 9Z"):
        _propose("propose_set_periods", school.sid, {"subject": "Maths", "periods_per_week": 5, "sections": ["9Z"]})


def test_add_rules_reads_then_saves(client, school, monkeypatch):
    from app.routers import constraints as c_router
    _confirm(client, school, _propose("propose_add_teachers", school.sid, {"teachers": [{"name": "Ravi"}]}))
    monkeypatch.setattr(settings, "anthropic_api_key", "k")
    rule = {"form": "availability", "strength": "must"}
    monkeypatch.setattr(c_router, "interpret_constraint", lambda payload, db, user: c_router.ConstraintInterpretResponse(
        understood=True, sentence="Ravi is never free on Friday.", rule=rule, unknown_names=[], confident=True))
    p = _propose("propose_add_rules", school.sid, {"text": "Ravi is off on Friday"})
    assert p["changes"] == ["Ravi is never free on Friday. (must)"]
    saved = []
    monkeypatch.setattr(c_router, "confirm_constraint", lambda payload, db, user: saved.append(payload) or SimpleNamespace(id=1))
    _confirm(client, school, p)
    assert saved[0].rule == rule and saved[0].source_text == "Ravi is off on Friday"


def test_generate_is_refused_while_setup_has_problems(client, school):
    _week(client, school, days=1, ppd=2)
    _confirm(client, school, _propose("propose_add_sections", school.sid, {"sections": [{"grade": "Grade 8", "name": "A"}]}))
    _confirm(client, school, _propose("propose_add_subjects", school.sid, {"subjects": [{"name": "Maths"}]}))
    _confirm(client, school, _propose("propose_set_periods", school.sid, {"subject": "Maths", "periods_per_week": 5, "sections": ["8A"]}))
    with pytest.raises(sa.ActionError, match="must be fixed"):
        _propose("propose_generate", school.sid, {})


def test_sam_turns_a_request_into_a_card(client, school, monkeypatch):
    calls, replies = [], []

    def resp(*blocks):
        stop = "tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn"
        return SimpleNamespace(content=list(blocks), stop_reason=stop, usage=SimpleNamespace(input_tokens=1, output_tokens=1))

    class Client:
        def __init__(self, **_):
            self.messages = SimpleNamespace(create=lambda **kw: (calls.append(kw), replies.pop(0))[1])

    import anthropic
    monkeypatch.setattr(anthropic, "Anthropic", Client)
    monkeypatch.setattr(settings, "anthropic_api_key", "k")
    replies += [
        resp(SimpleNamespace(type="tool_use", id="c1", name="propose_add_sections",
                             input={"sections": [{"grade": "Grade 6", "name": "A"}, {"grade": "Grade 6", "name": "B"}]})),
        resp(SimpleNamespace(type="text", text="Check the two sections below and press Confirm.")),
    ]
    r = client.post(f"/api/schools/{school.sid}/sam", json={"messages": [{"role": "user", "content": "add grade 6 A and B"}]}, headers=school.h)
    body = r.json()
    assert body["reply"] == "Check the two sections below and press Confirm."
    (card,) = body["actions"]
    assert card["title"] == "Add 2 sections" and card["changes"] == ["Add Grade 6 A", "Add Grade 6 B"]
    told = json.loads(calls[1]["messages"][-1]["content"][0]["content"])
    assert told["nothing_changed_yet"] is True
    assert _count(ClassGroup, school_id=school.sid) == 0
    assert any(t["name"] == "propose_add_sections" for t in calls[0]["tools"])
    _confirm(client, school, card)
    assert _count(ClassGroup, school_id=school.sid) == 2


def test_generate_starts_a_new_version(client, school, monkeypatch):
    from app.routers import timetables as tt_router
    started = []
    monkeypatch.setattr(tt_router.threading, "Thread", lambda target, args, daemon: SimpleNamespace(start=lambda: started.append(args)))
    _week(client, school, days=5, ppd=6)
    _confirm(client, school, _propose("propose_add_sections", school.sid, {"sections": [{"grade": "Grade 8", "name": "A"}]}))
    _confirm(client, school, _propose("propose_add_subjects", school.sid, {"subjects": [{"name": "Maths"}]}))
    _confirm(client, school, _propose("propose_add_teachers", school.sid, {"teachers": [{"name": "Anil", "subjects": ["Maths"]}]}))
    _confirm(client, school, _propose("propose_set_periods", school.sid, {"subject": "Maths", "periods_per_week": 5, "sections": ["8A"], "teacher": "Anil"}))
    p = _propose("propose_generate", school.sid, {})
    assert p["undoable"] is False
    res = _confirm(client, school, p)
    assert res["message"].startswith("Making Version 1")
    assert res["navigate"] == {"tab": "timetable"} and len(started) == 1
    assert _count(Timetable, school_id=school.sid, status="generating") == 1
