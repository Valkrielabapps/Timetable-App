"""Last year's timetable: two teachers in the room every period of a subject
(BIO-ROS,BHAG all week) keeps the second as the assistant teacher, in the
plan and in the copy kept as it was; and the "one name, two people?"
question suggests one teacher when the clashes are the same subject or
just a slip."""
from app.core.database import SessionLocal
from app.models.school import SubjectRequirement, Teacher, TimetableEntry
from tests.conftest import create_school, signup
from tests.test_import_last_year import week
from tests.test_smart_import import xlsx
from app.services.timetable_reader import same_names

XI = week(["Tr's Name :  MRS.ROSEE-   XI A"], [
    ["BIO-ROS,BHAG", "MAT-DEVA", "ENG-V'G", "PHY-ALBERT", "CHEM-VAHINI"],
    ["MAT-DEVA", "BIO-ROS,BHAG", "ENG-V'G", "PHY-ALBERT", "CHEM-VAHINI"],
    ["MAT-DEVA", "ENG-V'G", "BIO-ROS,BHAG", "PHY-ALBERT", "CHEM-VAHINI"],
    ["MAT-DEVA", "ENG-V'G", "PHY-ALBERT", "CHEM-VAHINI", "MAT-DEVA"],
    ["ENG-V'G", "MAT-DEVA", "PHY-ALBERT", "CHEM-VAHINI", "ENG-V'G"],
]) + week(["Tr's Name :  MRS.MARTINA-   XI B"], [
    ["MAT-DEVA", "ENG-V'G", "PHY-ALBERT", "CHEM-VAHINI", "MAT-DEVA"],
    ["ENG-V'G", "MAT-DEVA", "PHY-ALBERT", "CHEM-VAHINI", "ENG-V'G"],
    ["ENG-V'G", "MAT-DEVA", "MAT-DEVA", "PHY-ALBERT", "CHEM-VAHINI"],
    ["PHY-ALBERT", "MAT-DEVA", "ENG-V'G", "CHEM-VAHINI", "MAT-DEVA"],
    ["CHEM-VAHINI", "PHY-ALBERT", "ENG-V'G", "MAT-DEVA", "ENG-V'G"],
])


def test_two_teachers_every_period_keep_the_second_as_assistant(client):
    _, h = signup(client)
    sid = create_school(client, h)["id"]
    r = client.post("/api/class-plan/preview", data={"school_id": sid}, headers=h,
                    files={"file": ("last year.xlsx", xlsx(("XI", XI)), "application/octet-stream")})
    assert r.status_code == 200, r.text
    p = r.json()
    answers = {q["id"]: q["suggested"] for q in p["questions"]}
    r = client.post("/api/class-plan/commit", json={"school_id": sid, "plan": p["plan"], "answers": answers},
                    headers=h)
    assert r.status_code == 200, r.text
    db = SessionLocal()
    try:
        names = {t.id: t.name for t in db.query(Teacher).filter_by(school_id=sid)}
        reqs = [q for q in db.query(SubjectRequirement) if q.assistant_teacher_id]
        assert len(reqs) == 1
        assert names[reqs[0].preferred_teacher_id].lower().startswith("ros")
        assert names[reqs[0].assistant_teacher_id].lower().startswith("bhag")
        kept = [e for e in db.query(TimetableEntry) if e.assistant_teacher_id]
        assert len(kept) == 3
    finally:
        db.close()


def _lesson(day, period, subject, who):
    return {"day": day, "period": period, "subject": subject, "teachers": [who]}


def test_same_subject_or_a_slip_suggests_one_teacher_many_different_suggest_two():
    games = [{"label": f"Class {g} A", "lessons": [_lesson(d, 1, "GAME", "Maivizhi") for d in range(5)]}
             for g in ("I", "II")]
    two = [{"label": "Class II B", "lessons": [_lesson(d, p, "MAT", "Santhi") for d in range(5) for p in (1, 2)]},
           {"label": "Class X A", "lessons": [_lesson(d, p, "CHEM", "Santhi") for d in range(5) for p in (1, 2)]}]
    slip = [{"label": "Class IX A", "lessons": [_lesson(0, 1, "ESK", "Josefa")] + [_lesson(d, 3, "ENG", "Josefa") for d in range(5)]},
            {"label": "Class IX C", "lessons": [_lesson(0, 1, "READ", "Josefa")]}]
    likely = {n["name"]: n["likely"] for n in same_names(games + two + slip, [])}
    assert likely == {"Maivizhi": "one", "Santhi": "split", "Josefa": "one"}
