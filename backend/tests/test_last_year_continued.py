"""
A section's week carried over to the next page - Rivelle's own class
timetable PDF puts periods 5 to 9 of a tall week (one with language blocks
written out) on a second page with only the school's name above it. Read as
the rest of that section's week, not dropped. And, when sections already
have a plan, the question says what keeping it would keep that the file
doesn't have.
"""
from app.core.database import SessionLocal
from app.models.school import ClassGroup, Subject, SubjectRequirement
from app.services.timetable_reader import read_timetable
from tests.conftest import create_school, signup
from tests.test_last_year_splits import FILE as SPLIT_FILE

HEAD = ["Period", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]


def page(title_lines, periods):
    rows = [[t] for t in title_lines] + [HEAD]
    for n in periods:
        rows.append([f"Period {n}"] + [f"Maths\nAnita" if n % 2 else f"English\nSarah"] * 5)
    return rows


def test_the_rest_of_a_week_on_the_next_page_is_read_with_it():
    sheets = [
        ("page 1", page(["Rivelle Keren Public School", "Grade 7 - A", "Class timetable"], [1, 2, 3, 4])),
        ("page 2", page(["Rivelle Keren Public School"], [5, 6, 7, 8, 9])),
        ("page 3", page(["Rivelle Keren Public School", "Grade 7 - B", "Class timetable"], range(1, 10))),
    ]
    r = read_timetable(sheets, [])
    totals = {t["label"]: sum(int(n) for _, n, _ in t["items"]) for t in r["tables"]}
    assert totals == {"Class VII A": 45, "Class VII B": 45}
    assert r["week"]["periods"] == 9


def test_a_second_page_that_starts_again_isnt_joined():
    # Periods 1 to 9 again with no section: not the rest of the week before.
    sheets = [
        ("page 1", page(["Grade 7 - A"], range(1, 10))),
        ("page 2", page(["Rivelle Keren Public School"], range(1, 10))),
    ]
    r = read_timetable(sheets, [])
    assert [sum(int(n) for _, n, _ in t["items"]) for t in r["tables"]] == [45]


def test_keeping_an_existing_plan_says_what_it_keeps(client):
    _, h = signup(client)
    sid = create_school(client, h)["id"]
    db = SessionLocal()
    try:
        g = ClassGroup(school_id=sid, grade="Grade 4", name="A")
        sub = Subject(school_id=sid, name="Drawing")
        db.add_all([g, sub])
        db.flush()
        db.add(SubjectRequirement(class_group_id=g.id, subject_id=sub.id, periods_per_week=1))
        db.commit()
    finally:
        db.close()
    r = client.post("/api/class-plan/preview", data={"school_id": sid}, headers=h,
                    files={"file": ("last year.xlsx", SPLIT_FILE, "application/octet-stream")})
    q = next(q for q in r.json()["questions"] if q["id"] == "existing")
    assert q["details"] == ["Grade 4 A: Drawing (1)"] and "more periods" in q["note"]
