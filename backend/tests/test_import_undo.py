"""
Undoing an import of last year's timetable (app/services/import_undo.py):
what it added goes, what it changed or replaced comes back, changes made
since are kept, and it can't be undone once a timetable has been made after
it, or after a day.
"""
from datetime import datetime, timedelta, timezone

from app.core.database import SessionLocal
from app.models.school import (
    ClassGroup, ClassPlanImport, Constraint, Period, School, Subject, SubjectRequirement, Teacher, Timetable,
)
from tests.conftest import create_school, signup
from tests.test_import_last_year import FILE
from tests.test_last_year_splits import FILE as SPLIT_FILE


def _import(client, sid, h, content=FILE, **extra):
    r = client.post("/api/class-plan/preview", data={"school_id": sid}, headers=h,
                    files={"file": ("last year.xlsx", content, "application/octet-stream")})
    assert r.status_code == 200, r.text
    p = r.json()
    answers = {q["id"]: q["suggested"] for q in p["questions"]}
    answers.update({k: v for k, v in {"same:Swathy": "one", "same:Krithika": "one"}.items() if k in answers}, **extra)
    r = client.post("/api/class-plan/commit", json={"school_id": sid, "plan": p["plan"], "answers": answers,
                                                    "file_name": "last year.xlsx"}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def _counts(sid):
    db = SessionLocal()
    try:
        groups = [g.id for g in db.query(ClassGroup).filter_by(school_id=sid)]
        return {
            "sections": len(groups),
            "teachers": db.query(Teacher).filter_by(school_id=sid).count(),
            "subjects": db.query(Subject).filter_by(school_id=sid).count(),
            "periods": db.query(Period).filter_by(school_id=sid).count(),
            "rules": db.query(Constraint).filter_by(school_id=sid).count(),
            "versions": db.query(Timetable).filter_by(school_id=sid).count(),
            "plans": db.query(SubjectRequirement).filter(SubjectRequirement.class_group_id.in_(groups)).count()
            if groups else 0,
            "fixed": len(db.get(School, sid).fixed_periods or []),
        }
    finally:
        db.close()


def test_status_says_what_the_school_has_and_the_import_to_undo(client):
    _, h = signup(client)
    sid = create_school(client, h)["id"]
    st = client.get(f"/api/class-plan/status?school_id={sid}", headers=h).json()
    assert st["week"] is None and st["sections"] == 0 and st["last_import"] is None
    res = _import(client, sid, h)
    assert res["import"]["file_name"] == "last year.xlsx" and res["import"]["undo_until"]
    st = client.get(f"/api/class-plan/status?school_id={sid}", headers=h).json()
    assert st["week"] == {"days": [0, 1, 2, 3, 4], "periods": {str(d): 5 for d in range(5)}}
    assert st["sections"] > 0 and st["sections_with_plan"] == st["sections"] and st["teachers"] > 0
    assert st["last_import"]["id"] == res["import"]["id"]


def test_undo_takes_an_import_into_an_empty_school_back_to_empty(client):
    _, h = signup(client)
    sid = create_school(client, h)["id"]
    empty = _counts(sid)
    res = _import(client, sid, h)
    assert _counts(sid) != empty
    r = client.post("/api/class-plan/undo", json={"school_id": sid, "import_id": res["import"]["id"]}, headers=h)
    assert r.status_code == 200, r.text
    assert _counts(sid) == empty
    st = client.get(f"/api/class-plan/status?school_id={sid}", headers=h).json()
    assert st["last_import"] is None
    # Once is enough.
    r = client.post("/api/class-plan/undo", json={"school_id": sid, "import_id": res["import"]["id"]}, headers=h)
    assert r.status_code == 400 and "already" in r.json()["detail"]


def test_undo_puts_back_what_the_import_replaced_and_keeps_later_changes(client):
    _, h = signup(client)
    sid = create_school(client, h)["id"]
    _import(client, sid, h, SPLIT_FILE, **{"splits:all": "share"})
    db = SessionLocal()
    try:
        a = db.query(ClassGroup).filter_by(school_id=sid, grade="Grade 4", name="A").one()
        plan_before = sorted((r.subject_id, r.periods_per_week, r.preferred_teacher_id, r.allowed_teacher_ids)
                             for r in db.query(SubjectRequirement).filter_by(class_group_id=a.id))
        ct_before = a.class_teacher_id
        teacher = db.query(Teacher).filter_by(school_id=sid, name="Alice").one()
        quals_before = list(teacher.qualified_subject_ids or [])
    finally:
        db.close()
    counts_before = _counts(sid)
    # The same file again, replacing the plans, keeping the split as rules.
    res = _import(client, sid, h, SPLIT_FILE, existing="replace", **{"splits:all": "keep"})
    assert _counts(sid)["rules"] > counts_before["rules"]
    # A change made since, to something the import changed: kept.
    db = SessionLocal()
    try:
        b = db.query(ClassGroup).filter_by(school_id=sid, grade="Grade 4", name="B").one()
        b.class_teacher_id = db.query(Teacher).filter_by(school_id=sid, name="Malar").one().id
        db.commit()
        b_id, malar = b.id, b.class_teacher_id
    finally:
        db.close()
    r = client.post("/api/class-plan/undo", json={"school_id": sid, "import_id": res["import"]["id"]}, headers=h)
    assert r.status_code == 200, r.text
    assert _counts(sid) == counts_before
    db = SessionLocal()
    try:
        a = db.query(ClassGroup).filter_by(school_id=sid, grade="Grade 4", name="A").one()
        assert sorted((r.subject_id, r.periods_per_week, r.preferred_teacher_id, r.allowed_teacher_ids)
                      for r in db.query(SubjectRequirement).filter_by(class_group_id=a.id)) == plan_before
        assert a.class_teacher_id == ct_before
        assert list(db.query(Teacher).filter_by(school_id=sid, name="Alice").one().qualified_subject_ids or []) \
            == quals_before
        assert db.get(ClassGroup, b_id).class_teacher_id == malar
    finally:
        db.close()


def test_no_undo_after_a_new_timetable_or_after_a_day(client):
    _, h = signup(client)
    sid = create_school(client, h)["id"]
    res = _import(client, sid, h)
    db = SessionLocal()
    try:
        db.add(Timetable(school_id=sid, status="draft", version_number=99))
        db.commit()
    finally:
        db.close()
    r = client.post("/api/class-plan/undo", json={"school_id": sid, "import_id": res["import"]["id"]}, headers=h)
    assert r.status_code == 400 and "timetable has been made since" in r.json()["detail"]

    _, h2 = signup(client, email="b@b.com")
    sid2 = create_school(client, h2)["id"]
    res2 = _import(client, sid2, h2)
    db = SessionLocal()
    try:
        db.get(ClassPlanImport, res2["import"]["id"]).undo_until = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    finally:
        db.close()
    r = client.post("/api/class-plan/undo", json={"school_id": sid2, "import_id": res2["import"]["id"]}, headers=h2)
    assert r.status_code == 400 and "for a day" in r.json()["detail"]
    # Another school's import can't be undone from here.
    r = client.post("/api/class-plan/undo", json={"school_id": sid, "import_id": res2["import"]["id"]}, headers=h)
    assert r.status_code == 400
