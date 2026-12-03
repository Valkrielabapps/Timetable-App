"""
Last year's timetable, stage C: files that used to be refused outright.

- the years before Class 1 (LKG, UKG, Nursery, PP1), sections named by a word
  (VI Rose, XI Science) and sections past H (X K);
- old Excel files (.xls), merged doubles and all;
- numbered days (Day 1 to Day 6), read as Monday onwards and said so.
"""
import builtins
from pathlib import Path

import pytest

from app.core.database import SessionLocal
from app.models.school import ClassGroup
from app.services.smart_import import read_sheets
from app.services.timetable_reader import section_of, strip_section, read_timetable
from tests.conftest import create_school, signup
from tests.test_smart_import import xlsx

DAYS = ["Mon", "Tues", "Wed", "Thurs", "Frid"]
ROWS = [
    ["ENG-ALICE", "MAT-ANITA", "SOC-MARY", "ENG-TONY", "SCI-SIVA", "HIN-MALAR"],
    ["HIN-MALAR", "ENG-ALICE", "SOC-MARY", "SCI-SIVA", "MAT-ANITA", "TAM-KAVERI"],
    ["ENG-ALICE", "MAT-ANITA", "SOC-MARY", "SCI-SIVA", "TAM-KAVERI", "HIN-MALAR"],
    ["HIN-MALAR", "MAT-ANITA", "SOC-MARY", "TAM-KAVERI", "ENG-TONY", "SCI-SIVA"],
    ["HIN-MALAR", "MAT-ANITA", "TAM-KAVERI", "SCI-SIVA", "ENG-ALICE", "MAT-ANITA"],
]


def grids(*labels, days=DAYS):
    out = []
    for lab in labels:
        out += [[f"CLASS TEACHER: MRS.SUBHA   {lab}"], ["Days", 1, 2, 3, 4, 5, 6]]
        out += [[d] + r for d, r in zip(days, ROWS)] + [[]]
    return out


@pytest.mark.parametrize("text,want", [
    ("LKG A", ("LKG", "A")), ("L.K.G - B", ("LKG", "B")), ("UKG", ("UKG", "A")), ("Nursery", ("Nursery", "A")),
    ("PP1 A", ("PP1", "A")), ("VI Rose", ("VI", "Rose")), ("Class 6 Lotus", ("6", "Lotus")),
    ("XI Science", ("XI", "Science")), ("XI-Commerce", ("XI", "Commerce")), ("X K", ("X", "K")),
    ("TEACHERS NAME : MRS.SUBHA  VI Rose", ("VI", "Rose")), ("VII A", ("VII", "A")),
    # Not sections.
    ("XI", None), ("I TO V", None), ("Period 1", None), ("TGT: MATHS 2", None), ("Timetable 2026-27", None),
    ("PGT (Physics)", None), ("CLASS TEACHER – MR.IMRAN GEORGE", None), ("CLASS TEACHER – MR.ROHIT IYER", None), ("Mrs. Rose Mary, Monday to Friday, all classes from VI Monday", None),
])
def test_sections_read_from_a_heading(text, want):
    assert section_of(text) == want


def test_the_class_teachers_name_loses_a_word_section():
    assert strip_section("MRS.SUBHA   VI Rose").strip() == "MRS.SUBHA"


@pytest.mark.parametrize("labels,grade,names", [
    (["LKG A", "LKG B"], "LKG", {"A", "B"}),
    (["UKG-A", "UKG-B"], "UKG", {"A", "B"}),
    (["VI Rose", "VI Lily"], "Grade 6", {"Rose", "Lily"}),
    (["XI Science", "XI Commerce"], "Grade 11", {"Science", "Commerce"}),
    (["X K", "X L"], "Grade 10", {"K", "L"}),
])
def test_such_files_make_their_sections(client, labels, grade, names):
    _, h = signup(client)
    sid = create_school(client, h)["id"]
    r = client.post("/api/class-plan/preview", data={"school_id": sid}, headers=h, files={
        "file": ("last year.xlsx", xlsx(("T", grids(*labels))), "application/octet-stream")})
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["from_timetable"]
    answers = {q["id"]: q["suggested"] for q in p["questions"]}
    r = client.post("/api/class-plan/commit", json={"school_id": sid, "plan": p["plan"], "answers": answers},
                    headers=h)
    assert r.status_code == 200, r.text
    db = SessionLocal()
    try:
        made = {(g.grade, g.name) for g in db.query(ClassGroup).filter_by(school_id=sid)}
        assert made == {(grade, n) for n in names}
        assert all(g.class_teacher_id for g in db.query(ClassGroup).filter_by(school_id=sid))
    finally:
        db.close()


FIXTURE = Path(__file__).parent / "fixtures" / "last_year_merged.xls"


def test_an_old_excel_file_is_read_with_its_merged_double():
    pytest.importorskip("xlrd")
    r = read_timetable(read_sheets("last year.xls", FIXTURE.read_bytes(), "timetable"), [])
    t = r["tables"][0]
    assert t["label"] == "Class IV A" and t["class_teacher"] == "Subha"
    assert {code: int(n) for code, n, _ in t["items"]}["ELECTIVES"] == 2


def test_without_xlrd_an_old_excel_file_gets_a_plain_message(monkeypatch):
    real = builtins.__import__

    def no_xlrd(name, *a, **kw):
        if name == "xlrd":
            raise ImportError
        return real(name, *a, **kw)

    monkeypatch.setattr(builtins, "__import__", no_xlrd)
    with pytest.raises(ValueError, match=r"old Excel file \(\.xls\).*Save As"):
        read_sheets("last year.xls", FIXTURE.read_bytes(), "timetable")


def test_numbered_days_are_read_as_weekdays_and_said_so(client):
    _, h = signup(client)
    sid = create_school(client, h)["id"]
    file = xlsx(("T", grids("VII A", "VII B", days=[f"Day {n}" for n in range(1, 6)])))
    r = client.post("/api/class-plan/preview", data={"school_id": sid}, headers=h,
                    files={"file": ("cycle.xlsx", file, "application/octet-stream")})
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["week"]["days"] == [0, 1, 2, 3, 4]
    assert any("Day 1 to Day 5" in f and "Monday to Friday" in f for f in p["found"])
    # Weekday names: nothing said.
    r = client.post("/api/class-plan/preview", data={"school_id": sid}, headers=h,
                    files={"file": ("week.xlsx", xlsx(("T", grids("VII A", "VII B"))), "application/octet-stream")})
    assert not any("Day 1" in f for f in r.json()["found"])
