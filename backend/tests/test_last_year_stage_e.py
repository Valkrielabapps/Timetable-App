"""
Last year's timetable, stage E: questions that ask about each thing.

- fixed periods are ticked one by one, starting with only the ones schools
  keep at a set time on purpose (the class teacher's period, homework);
  Maths in the same period every day isn't kept unless ticked;
- an "ELECTIVES" block the timetable doesn't spell out is asked about: its
  subjects typed in make a choice block, "later" leaves it out, "one" keeps
  it as one subject.
"""
from app.core.database import SessionLocal
from app.models.school import ElectiveBlock, School, Subject, SubjectRequirement
from tests.conftest import create_school, signup
from tests.test_import_last_year import FILE


def _preview(client):
    _, h = signup(client)
    sid = create_school(client, h)["id"]
    r = client.post("/api/class-plan/preview", data={"school_id": sid}, headers=h,
                    files={"file": ("last year.xlsx", FILE, "application/octet-stream")})
    assert r.status_code == 200, r.text
    return sid, h, r.json()


def _save(client, sid, h, p, **extra):
    answers = {q["id"]: q["suggested"] for q in p["questions"]}
    answers.update({"same:Swathy": "one", "same:Krithika": "one"}, **extra)
    r = client.post("/api/class-plan/commit", json={"school_id": sid, "plan": p["plan"], "answers": answers},
                    headers=h)
    return r


def test_fixed_periods_start_with_only_the_routine_ones_ticked(client):
    sid, h, p = _preview(client)
    q = next(q for q in p["questions"] if q["id"] == "fixed:all")
    labels = {c["key"]: c["label"] for c in q["choices"]}
    ticked = {labels[k] for k in q["suggested"][5:].split(",")}
    assert any(x.startswith("Class Teacher Period") for x in ticked) and any(x.startswith("H.W") for x in ticked)
    assert not any(x.startswith("Maths") or x.startswith("English") for x in ticked)
    assert _save(client, sid, h, p).status_code == 200
    db = SessionLocal()
    try:
        subs = {s.id: s.name for s in db.query(Subject).filter_by(school_id=sid)}
        kept = {subs[f["subject_id"]] for f in db.get(School, sid).fixed_periods}
        assert "Maths" not in kept and "Class Teacher Period" in kept
    finally:
        db.close()


def test_one_fixed_period_can_be_picked_alone(client):
    sid, h, p = _preview(client)
    q = next(q for q in p["questions"] if q["id"] == "fixed:all")
    maths = next(c["key"] for c in q["choices"] if c["label"].startswith("Maths"))
    assert _save(client, sid, h, p, **{"fixed:all": f"pick:{maths}"}).status_code == 200
    db = SessionLocal()
    try:
        subs = {s.id: s.name for s in db.query(Subject).filter_by(school_id=sid)}
        assert [subs[f["subject_id"]] for f in db.get(School, sid).fixed_periods] == ["Maths"]
    finally:
        db.close()


def _electives(p):
    return [q for q in p["questions"] if q["id"].startswith("what:")]


def test_electives_typed_in_make_a_choice_block(client):
    sid, h, p = _preview(client)
    q = _electives(p)[0]
    assert "ELECTIVES" in q["text"] and q["suggested"] == "later"
    others = {x["id"]: "later" for x in _electives(p)[1:]}
    r = _save(client, sid, h, p, **{q["id"]: "text:Computer Science, Art ,Music,", **others})
    assert r.status_code == 200, r.text
    db = SessionLocal()
    try:
        blocks = db.query(ElectiveBlock).filter_by(school_id=sid).all()
        typed = [b for b in blocks if "Art" in b.name]
        assert len(typed) == 1
        subs = {s.id: s.name for s in db.query(Subject).filter_by(school_id=sid)}
        assert sorted(subs[o.subject_id] for o in typed[0].options) == ["Art", "Computer Science", "Music"]
        assert typed[0].periods_per_week >= 1
        assert not any(b.name.endswith("ELECTIVES") for b in blocks)
    finally:
        db.close()


def test_electives_later_or_as_one_subject(client):
    sid, h, p = _preview(client)
    assert _save(client, sid, h, p, asis="no").status_code == 200   # suggested: later
    db = SessionLocal()
    try:
        assert not any("ELECTIVES" in (b.name or "") for b in db.query(ElectiveBlock).filter_by(school_id=sid))
        # Nothing in the plan for it (the copy of last year's timetable, if
        # kept, still shows it where it was).
        assert not db.query(Subject).filter_by(school_id=sid, name="ELECTIVES").first()
    finally:
        db.close()
    sid, h, p = _fresh(client)
    assert _save(client, sid, h, p, **{q["id"]: "one" for q in _electives(p)}).status_code == 200
    db = SessionLocal()
    try:
        assert db.query(Subject).filter_by(school_id=sid, name="ELECTIVES").first()
    finally:
        db.close()


def _fresh(client):
    import uuid

    _, h = signup(client, email=f"{uuid.uuid4().hex[:8]}@example.com")
    sid = create_school(client, h)["id"]
    r = client.post("/api/class-plan/preview", data={"school_id": sid}, headers=h,
                    files={"file": ("last year.xlsx", FILE, "application/octet-stream")})
    return sid, h, r.json()


def test_a_typed_answer_with_nothing_in_it_is_refused(client):
    sid, h, p = _preview(client)
    r = _save(client, sid, h, p, **{q["id"]: "text: , " for q in _electives(p)})
    assert r.status_code == 400 and "Type the subjects" in r.json()["detail"]
