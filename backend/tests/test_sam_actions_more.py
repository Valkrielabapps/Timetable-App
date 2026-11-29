"""
Sam's second batch: deletes (with what goes with them, no undo), renames,
class teachers, rules (deleted and put back), replacing a teacher, moving
and locking lessons, versions and cover.
"""
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from app.core.database import SessionLocal
from app.models.school import (
    ClassGroup, Constraint, Period, School, Subject, SubjectRequirement, SubstitutionLog, Teacher, Timetable,
    TimetableEntry,
)
from app.models.user import User
from app.services import sam_actions as sa
from tests.conftest import create_school, signup


@pytest.fixture
def s(client):
    """Mon-Tue, 3 lessons a day; Grade 8 A and B; Maths (Anil) and English
    (Bina); a draft timetable with Maths for 8A on Monday P1."""
    _, h = signup(client)
    sid = create_school(client, h)["id"]
    db = SessionLocal()
    try:
        ps = {}
        for d in (0, 1):
            for o in range(3):
                p = Period(school_id=sid, day_of_week=d, order=o, label=f"P{o + 1}")
                db.add(p)
                db.flush()
                ps[(d, o + 1)] = p.id
        maths, eng = Subject(school_id=sid, name="Maths"), Subject(school_id=sid, name="English")
        db.add_all([maths, eng])
        db.flush()
        anil = Teacher(school_id=sid, name="Anil", qualified_subject_ids=[maths.id])
        bina = Teacher(school_id=sid, name="Bina", qualified_subject_ids=[eng.id])
        chitra = Teacher(school_id=sid, name="Chitra", qualified_subject_ids=[maths.id])
        a, b = ClassGroup(school_id=sid, grade="Grade 8", name="A"), ClassGroup(school_id=sid, grade="Grade 8", name="B")
        db.add_all([anil, bina, chitra, a, b])
        db.flush()
        db.add(SubjectRequirement(class_group_id=a.id, subject_id=maths.id, periods_per_week=2, preferred_teacher_id=anil.id))
        db.add(SubjectRequirement(class_group_id=b.id, subject_id=eng.id, periods_per_week=1, preferred_teacher_id=bina.id))
        tt = Timetable(school_id=sid, status="draft", solver_status="optimal", version_number=1)
        db.add(tt)
        db.flush()
        db.add(TimetableEntry(timetable_id=tt.id, class_group_id=a.id, subject_id=maths.id, teacher_id=anil.id, period_id=ps[(0, 1)]))
        db.add(TimetableEntry(timetable_id=tt.id, class_group_id=a.id, subject_id=maths.id, teacher_id=anil.id, period_id=ps[(1, 2)]))
        db.add(TimetableEntry(timetable_id=tt.id, class_group_id=b.id, subject_id=eng.id, teacher_id=bina.id, period_id=ps[(0, 1)]))
        db.add(Constraint(school_id=sid, type="custom", description="No PE after lunch", is_hard=True, weight=1))
        db.commit()
        ids = SimpleNamespace(tt=tt.id, a=a.id, b=b.id, anil=anil.id, bina=bina.id, chitra=chitra.id, maths=maths.id, ps=ps)
    finally:
        db.close()
    return SimpleNamespace(h=h, sid=sid, ids=ids)


def P(name, s, args):
    db = SessionLocal()
    try:
        return sa.BUILDERS[name](db, db.get(School, s.sid), db.query(User).filter_by(email="a@a.com").one(), "admin", args)
    finally:
        db.close()


def confirm(client, s, prop):
    r = client.post(f"/api/schools/{s.sid}/sam/actions/confirm", json={"token": prop["token"]}, headers=s.h)
    assert r.status_code == 200, r.text
    return r.json()


def undo(client, s, res):
    r = client.post(f"/api/schools/{s.sid}/sam/actions/undo", json={"token": res["undo_token"]}, headers=s.h)
    assert r.status_code == 200, r.text
    return r.json()


def q(fn):
    db = SessionLocal()
    try:
        return fn(db)
    finally:
        db.close()


def test_delete_teacher_lists_what_goes_and_cannot_be_undone(client, s):
    p = P("propose_delete_teachers", s, {"teachers": ["anil"]})
    assert p["danger"] is True and p["undoable"] is False
    assert p["changes"] == ["Delete Anil"]
    assert any("1 subject in the weekly plans" in w for w in p["warnings"])
    assert any("2 lessons stay in the timetable" in w for w in p["warnings"])
    res = confirm(client, s, p)
    assert res["message"] == "Deleted 1 teacher." and res["undo_token"] is None
    assert q(lambda db: db.query(Teacher).filter_by(name="Anil").count()) == 0


def test_delete_section_and_subject(client, s):
    p = P("propose_delete_sections", s, {"sections": ["8B"]})
    assert any("1 lesson in your timetables" in w for w in p["warnings"])
    confirm(client, s, p)
    assert q(lambda db: db.query(ClassGroup).filter_by(school_id=s.sid).count()) == 1
    p = P("propose_delete_subjects", s, {"subjects": ["Maths"]})
    assert any("1 section' weekly plans" in w or "1 section" in w for w in p["warnings"])
    confirm(client, s, p)
    assert q(lambda db: db.query(TimetableEntry).count()) == 0


def test_rules_are_deleted_and_put_back(client, s):
    rid = q(lambda db: db.query(Constraint).filter_by(school_id=s.sid).one().id)
    p = P("propose_delete_rules", s, {"rule_ids": [rid]})
    assert p["changes"] == ["Delete: No PE after lunch"]
    res = confirm(client, s, p)
    assert q(lambda db: db.query(Constraint).filter_by(school_id=s.sid).count()) == 0
    undo(client, s, res)
    assert q(lambda db: db.query(Constraint).filter_by(school_id=s.sid).one().description) == "No PE after lunch"
    with pytest.raises(sa.ActionError, match="list your rules"):
        P("propose_delete_rules", s, {"rule_ids": [99999]})


def test_rename_section_and_class_teacher(client, s):
    p = P("propose_rename_section", s, {"section": "8A", "name": "Rose"})
    assert p["changes"] == ["Grade 8 A becomes Grade 8 Rose"]
    res = confirm(client, s, p)
    assert q(lambda db: db.get(ClassGroup, s.ids.a).name) == "Rose"
    undo(client, s, res)
    assert q(lambda db: db.get(ClassGroup, s.ids.a).name) == "A"
    with pytest.raises(sa.ActionError, match="already a section called Grade 8 B"):
        P("propose_rename_section", s, {"section": "8A", "name": "B"})
    confirm(client, s, P("propose_set_class_teacher", s, {"section": "8B", "teacher": "Bina"}))
    assert q(lambda db: db.get(ClassGroup, s.ids.b).class_teacher_id) == s.ids.bina


def test_move_lesson_checks_then_moves_and_moves_back(client, s):
    # Maths 8A Mon P1 -> Mon P3: free, fine.
    p = P("propose_move_lesson", s, {"section": "8A", "from_day": "Monday", "from_period": 1, "to_day": "Monday", "to_period": 3})
    assert p["changes"] == ["Grade 8 A: Maths moves from Monday period 1 to Monday period 3"]
    res = confirm(client, s, p)
    where = lambda: q(lambda db: sorted(e.period_id for e in db.query(TimetableEntry).filter_by(class_group_id=s.ids.a)))  # noqa: E731
    assert s.ids.ps[(0, 3)] in where()
    undo(client, s, res)
    assert s.ids.ps[(0, 1)] in where()
    with pytest.raises(sa.ActionError, match="has no lesson then"):
        P("propose_move_lesson", s, {"section": "8A", "from_day": "Monday", "from_period": 2, "to_day": "Monday", "to_period": 3})


def test_lock_and_unlock(client, s):
    p = P("propose_lock_lessons", s, {"section": "8A", "slots": [{"day": "Monday", "period": 1}, {"day": "Monday", "period": 2}]})
    assert p["changes"] == ["Lock Grade 8 A Monday period 1: Maths"]
    res = confirm(client, s, p)
    locked = lambda: q(lambda db: db.query(TimetableEntry).filter_by(class_group_id=s.ids.a, period_id=s.ids.ps[(0, 1)]).one().locked)  # noqa: E731
    assert locked() is True
    undo(client, s, res)
    assert locked() is False


def test_replace_teacher(client, s):
    p = P("propose_replace_teacher", s, {"from_teacher": "Anil", "to_teacher": "Chitra"})
    assert p["undoable"] is False and "Chitra takes Anil's place" in p["changes"]
    confirm(client, s, p)
    assert q(lambda db: db.query(SubjectRequirement).filter_by(preferred_teacher_id=s.ids.chitra).count()) == 1


def test_versions(client, s):
    db = SessionLocal()
    try:
        db.add(Timetable(school_id=s.sid, status="draft", solver_status="optimal", version_number=2))
        db.commit()
    finally:
        db.close()
    p = P("propose_version", s, {"action": "rename", "version": "Version 2", "name": "Term 2"})
    res = confirm(client, s, p)
    assert q(lambda db: db.query(Timetable).filter_by(version_number=2).one().name) == "Term 2"
    undo(client, s, res)
    assert q(lambda db: db.query(Timetable).filter_by(version_number=2).one().name) is None
    p = P("propose_version", s, {"action": "delete", "version": "2"})
    assert p["danger"] is True
    confirm(client, s, p)
    assert q(lambda db: db.query(Timetable).filter_by(school_id=s.sid).count()) == 1


def test_cover_suggests_a_teacher_who_teaches_the_subject_and_saves(client, s):
    monday = date.today() + timedelta(days=(0 - date.today().weekday()) % 7 or 7)
    p = P("propose_cover", s, {"date": monday.isoformat(), "absent": [{"teacher": "Anil"}]})
    # Anil's Monday lesson is Maths 8A P1: Chitra teaches Maths and is free (Bina teaches 8B then).
    assert p["changes"] == ["P1 Grade 8 A Maths (Anil) → Chitra (teaches it, 0 periods that day)"]
    assert any("Not emailed" in w for w in p["warnings"])
    res = confirm(client, s, p)
    log = q(lambda db: db.query(SubstitutionLog).filter_by(school_id=s.sid, date=monday).one())
    assert log.changes[0]["substituting_teacher_id"] == s.ids.chitra
    assert log.absences == [{"teacher_id": s.ids.anil, "period_ids": None}]
    # Chitra is now taken for Monday P1: another absence that period can't get her.
    undo(client, s, res)
    assert q(lambda db: db.query(SubstitutionLog).filter_by(school_id=s.sid, date=monday).count()) == 0
    with pytest.raises(sa.ActionError, match="doesn't run on"):
        P("propose_cover", s, {"date": "Sunday", "absent": [{"teacher": "Anil"}]})
