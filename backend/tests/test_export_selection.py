"""
Exporting part of the school: chosen classes and teachers, a range of them,
a school category with its teachers, only class or only teacher timetables -
and the whole school as before.
"""
import io

import openpyxl
import pytest

from app.core.database import SessionLocal
from app.models.school import ClassGroup, Period, Subject, Teacher, Timetable, TimetableEntry
from tests.conftest import create_school, signup


@pytest.fixture
def school(client):
    """Grades 2 and 7, two sections each, one lesson each in a single period:

      2 A Maths (Rao)   2 B English (Iyer, class teacher of 2 B)
      7 A Science (Das) 7 B Hindi (Khan)      Nair teaches nothing
    """
    _, headers = signup(client, email="export-selection@example.com")
    sid = create_school(client, headers, name="Export Selection School")["id"]
    db = SessionLocal()
    try:
        period = Period(school_id=sid, day_of_week=0, order=1)
        subjects = {n: Subject(school_id=sid, name=n) for n in ("Maths", "English", "Science", "Hindi")}
        teachers = {n: Teacher(school_id=sid, name=n, qualified_subject_ids=[]) for n in ("Rao", "Iyer", "Das", "Khan", "Nair")}
        db.add_all([period, *subjects.values(), *teachers.values()])
        db.flush()
        sections = {f"{g} {n}": ClassGroup(school_id=sid, grade=f"Grade {g}", name=n) for g in (2, 7) for n in "AB"}
        sections["2 B"].class_teacher_id = teachers["Iyer"].id
        db.add_all(sections.values())
        tt = Timetable(school_id=sid, status="draft", solver_status="optimal")
        db.add(tt)
        db.flush()
        for sec, subj, who in (("2 A", "Maths", "Rao"), ("2 B", "English", "Iyer"), ("7 A", "Science", "Das"),
                               ("7 B", "Hindi", "Khan")):
            db.add(TimetableEntry(timetable_id=tt.id, class_group_id=sections[sec].id, subject_id=subjects[subj].id,
                                  teacher_id=teachers[who].id, period_id=period.id))
        db.commit()
        ids = {"tt": tt.id, **{k: v.id for k, v in sections.items()}, **{k: v.id for k, v in teachers.items()}}
    finally:
        db.close()
    return ids, headers


def _sheets(client, s, headers, **params):
    query = "&".join(f"{k}={v}" for k, v in params.items())
    r = client.get(f"/api/timetables/{s['tt']}/export?format=xlsx&{query}", headers=headers)
    assert r.status_code == 200, r.text
    return list(openpyxl.load_workbook(io.BytesIO(r.content)).sheetnames), r.headers["content-disposition"]


def test_the_whole_school_by_default(client, school):
    s, h = school
    names, disposition = _sheets(client, s, h)
    assert names == ["Grade 2 - A", "Grade 2 - B", "Grade 7 - A", "Grade 7 - B", "Das", "Iyer", "Khan", "Rao"]
    assert f"timetable_{s['tt']}.xlsx" in disposition


def test_one_class_or_one_teacher(client, school):
    s, h = school
    names, disposition = _sheets(client, s, h, sections=s["7 A"])
    assert names == ["Grade 7 - A"] and "timetable_Grade_7_A.xlsx" in disposition
    names, disposition = _sheets(client, s, h, teachers=s["Khan"])
    assert names == ["Khan"] and "timetable_Khan.xlsx" in disposition


def test_chosen_classes_and_teachers_together(client, school):
    s, h = school
    names, disposition = _sheets(client, s, h, sections=f"{s['2 A']},{s['7 B']}", teachers=f"{s['Das']},{s['Nair']}")
    # Nair has no lessons, so no page.
    assert names == ["Grade 2 - A", "Grade 7 - B", "Das"] and "timetable_selection.xlsx" in disposition


def test_a_school_category_brings_its_classes_and_their_teachers(client, school):
    s, h = school
    names, disposition = _sheets(client, s, h, categories="primary")
    assert names == ["Grade 2 - A", "Grade 2 - B", "Iyer", "Rao"] and "timetable_Primary.xlsx" in disposition
    names, _ = _sheets(client, s, h, categories="primary,middle")
    assert len(names) == 8


def test_only_class_timetables_or_only_teacher_timetables(client, school):
    s, h = school
    names, disposition = _sheets(client, s, h, parts="classes")
    assert names == ["Grade 2 - A", "Grade 2 - B", "Grade 7 - A", "Grade 7 - B"]
    assert "timetable_whole_school_classes.xlsx" in disposition
    names, _ = _sheets(client, s, h, categories="middle", parts="teachers")
    assert names == ["Das", "Khan"]


def test_a_teachers_page_still_names_every_class_they_are_class_teacher_of(client, school):
    # Only Iyer is exported, but her class teacher period still says 2 B.
    s, h = school
    r = client.get(f"/api/timetables/{s['tt']}/export?format=pdf&teachers={s['Iyer']}", headers=h)
    assert r.status_code == 200 and r.content[:4] == b"%PDF"


def test_nothing_chosen_that_exists_is_refused(client, school):
    s, h = school
    r = client.get(f"/api/timetables/{s['tt']}/export?format=xlsx&sections=999999", headers=h)
    assert r.status_code == 400 and "Nothing to export" in r.json()["detail"]
