"""
Last year's timetable, stage B: a subject two teachers took turns at in one
section (C.T in IV A: Subha on Mon, Tue and Fri, Deepa on Wed and Thu) is
shown with who had which days, and kept the way the school says - as rules
for each teacher's days, as each teacher's number of periods, or shared.
"""
from app.core.database import SessionLocal
from app.models.school import ClassGroup, Constraint, SubjectRequirement
from tests.conftest import create_school, signup
from tests.test_smart_import import xlsx

DAYS = ["Mon", "Tues", "Wed", "Thurs", "Frid"]


def _week(label, rows):
    return [[label], ["Days", 1, 2, 3, 4, 5, 6, 7]] + [[d] + r for d, r in zip(DAYS, rows)]


IV_A = _week("TEACHERS NAME : MRS.SUBHA        IV A", [
    ["ENG-ALICE", "MAT-ANITA", "SOC-MARY", "ENG-TONY", "SCI-SIVA", "C.T-SUBHA", "H.W-SUBHA"],
    ["HIN-MALAR", "ENG-ALICE", "SOC-MARY", "SCI-SIVA", "MAT-ANITA", "C.T-SUBHA", "H.W-SUBHA"],
    ["ENG-ALICE", "MAT-ANITA", "SOC-MARY", "SCI-SIVA", "TAM-KAVERI", "C.T-DEEPA", "H.W-DEEPA"],
    ["HIN-MALAR", "MAT-ANITA", "SOC-MARY", "TAM-KAVERI", "ENG-TONY", "C.T-DEEPA", "H.W-DEEPA"],
    ["HIN-MALAR", "MAT-ANITA", "TAM-KAVERI", "SCI-SIVA", "ENG-ALICE", "C.T-SUBHA", "H.W-SUBHA"],
])
IV_B = _week("TEACHERS NAME : MRS.DEEPA        IV B", [
    ["MAT-ANITA", "ENG-ROSE", "SCI-SIVA", "SOC-MARY", "HIN-MALAR", "C.T-DEEPA", "H.W-DEEPA"],
    ["MAT-ANITA", "ENG-ROSE", "SCI-SIVA", "SOC-MARY", "HIN-MALAR", "C.T-DEEPA", "H.W-DEEPA"],
    ["MAT-ANITA", "ENG-ROSE", "SCI-SIVA", "SOC-MARY", "TAM-KAVERI", "C.T-SUBHA", "H.W-SUBHA"],
    ["MAT-ANITA", "ENG-ROSE", "SCI-SIVA", "SOC-MARY", "TAM-KAVERI", "C.T-SUBHA", "H.W-SUBHA"],
    ["MAT-ANITA", "ENG-ROSE", "SCI-SIVA", "SOC-MARY", "TAM-KAVERI", "C.T-DEEPA", "H.W-DEEPA"],
])
FILE = xlsx(("IV", IV_A + [[]] + IV_B))


def _preview(client):
    _, h = signup(client)
    sid = create_school(client, h)["id"]
    r = client.post("/api/class-plan/preview", data={"school_id": sid}, headers=h,
                    files={"file": ("last year.xlsx", FILE, "application/octet-stream")})
    assert r.status_code == 200, r.text
    return sid, h, r.json()


def _save(client, sid, h, p, how):
    answers = {q["id"]: q["suggested"] for q in p["questions"]}
    answers["splits:all"] = how
    r = client.post("/api/class-plan/commit", json={"school_id": sid, "plan": p["plan"], "answers": answers},
                    headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def test_who_had_which_days_is_shown_and_asked(client):
    _, _, p = _preview(client)
    q = next(q for q in p["questions"] if q["id"] == "splits:all")
    assert q["suggested"] == "keep"
    assert "C.T in Class IV A: Subha 3 (Mon, Tue, Fri), Deepa 2 (Wed, Thu)" in q["details"]
    assert "ENG in Class IV A: Alice 4 (Mon, Tue, Wed, Fri), Tony 2 (Mon, Thu)" in q["details"]
    ct = next(it for t in p["plan"]["tables"] if t["label"] == "Class IV A" for it in t["items"] if it["raw"] == "C.T")
    assert [(x["name"], x["periods"]) for x in ct["split"]] == [("Subha", 3), ("Deepa", 2)]


def test_keep_makes_a_rule_for_each_teachers_days(client):
    sid, h, p = _preview(client)
    res = _save(client, sid, h, p, "keep")
    db = SessionLocal()
    try:
        rules = [c.description for c in db.query(Constraint).filter_by(school_id=sid)]
        # Days that divide cleanly: each teacher kept off the other's days.
        # C.T (read as the class teacher period) and H.W, same days: one rule.
        assert "No Class Teacher Period or H.W for Grade 4 - A with Deepa on Monday, Tuesday or Friday." in rules
        assert any("Subha" in r and "Wednesday" in r and "Thursday" in r and "Grade 4 - A" in r for r in rules)
        # Both on Monday for English: the number of periods each.
        eng = [c for c in db.query(Constraint).filter_by(school_id=sid)
               if "English" in c.parameters["selector"].get("subjects", [])]
        assert sorted((c.parameters["selector"]["teachers"][0], c.parameters["value"]) for c in eng) == [
            ("Alice", 4), ("Tony", 2)]
        assert res["rules"] == len(rules)
        # The plan itself still shares the subject between them.
        g = db.query(ClassGroup).filter_by(school_id=sid, grade="Grade 4", name="A").one()
        assert any(r.allowed_teacher_ids and len(r.allowed_teacher_ids) == 2
                   for r in db.query(SubjectRequirement).filter_by(class_group_id=g.id))
    finally:
        db.close()
    # Reading and saving the same file again adds no second copy.
    _, _, p2 = sid, h, client.post("/api/class-plan/preview", data={"school_id": sid}, headers=h, files={
        "file": ("last year.xlsx", FILE, "application/octet-stream")}).json()
    answers = {q["id"]: q["suggested"] for q in p2["questions"]}
    r = client.post("/api/class-plan/commit", json={"school_id": sid, "plan": p2["plan"], "answers": answers},
                    headers=h)
    assert r.status_code == 200, r.text
    assert r.json().get("rules", 0) == 0


def test_counts_and_share(client):
    sid, h, p = _preview(client)
    _save(client, sid, h, p, "counts")
    db = SessionLocal()
    try:
        rules = db.query(Constraint).filter_by(school_id=sid).all()
        assert rules and all(c.parameters["relation"] == "==" and c.parameters["value"] > 0 for c in rules)
    finally:
        db.close()



def test_share_adds_no_rules(client):
    sid, h, p = _preview(client)
    res = _save(client, sid, h, p, "share")
    assert res.get("rules", 0) == 0


def test_a_new_timetable_keeps_each_teacher_on_their_days(client):
    import time

    from app.models.school import Period, Teacher

    sid, h, p = _preview(client)
    _save(client, sid, h, p, "keep")
    res = client.post(f"/api/timetables/generate?school_id={sid}", headers=h)
    assert res.status_code == 201, res.text
    tid = res.json()["id"]
    for _ in range(600):
        got = client.get(f"/api/timetables/{tid}", headers=h).json()
        if got["status"] != "generating":
            break
        time.sleep(0.1)
    assert got["status"] == "draft", got.get("error_message")
    db = SessionLocal()
    try:
        day = {x.id: x.day_of_week for x in db.query(Period).filter_by(school_id=sid)}
        name = {t.id: t.name for t in db.query(Teacher).filter_by(school_id=sid)}
        a = db.query(ClassGroup).filter_by(school_id=sid, grade="Grade 4", name="A").one()
        ct = {(name.get(e["teacher_id"]), day[e["period_id"]]) for e in got["entries"]
              if e["class_group_id"] == a.id and e["teacher_id"] in name and name[e["teacher_id"]] in ("Subha", "Deepa")
              and e["subject_id"] in {r.subject_id for r in db.query(SubjectRequirement).filter_by(class_group_id=a.id)
                                       if r.allowed_teacher_ids}}
        assert ct and all((t == "Subha") == (d in (0, 1, 4)) for t, d in ct)
    finally:
        db.close()
