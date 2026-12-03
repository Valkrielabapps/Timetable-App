"""
Last year's timetable, stage A of the reader's improvements: what used to be
saved wrong without a word.

- fixed periods are saved under the grade the sections are made with
  ("Grade 1", not "I"), so the solver applies them;
- a lesson merged over two periods (a double) counts as two, in Excel and Word;
- a cell that can't be read is named under "Worth checking", not dropped;
- the plan saved is the one the preview made: a changed or unsigned plan is
  refused with a plain message, never a server error.
"""
import io

import openpyxl

from app.core.database import SessionLocal
from app.models.school import ClassGroup, School
from app.services.smart_import import read_sheets
from app.services.timetable_reader import read_timetable
from tests.conftest import create_school, signup
from tests.test_import_last_year import FILE
from tests.test_import_word import cell, docx, para, table

DAYS = ["Mon", "Tues", "Wed", "Thurs", "Frid"]
WEEK = [
    ["ENG-ALICE", "TAM-KAVERI", "SOC-MARY", "ENG-TONY", "COM-ABI", "MAT-ANITA"],
    ["HIN-MALAR", "ENG-ALICE", "SOC-MARY", "SCI-SIVA", "GAME-MAIVIZHI", "MAT-ANITA"],
    ["ENG-ALICE", "MAT-ANITA", "SOC-MARY", "GAME-MAIVIZHI", "TAM-KAVERI", "SCI-SIVA"],
    ["HIN-MALAR", "MAT-ANITA", "SOC-MARY", "TAM-KAVERI", "ENG-TONY", "SCI-SIVA"],
    ["HIN-MALAR", "MAT-ANITA", "TAM-KAVERI", "SCI-SIVA", "ELECTIVES", None],
]


def _items(reading):
    return {code: int(n) for code, n, _ in reading["tables"][0]["items"]}


def test_a_double_merged_over_two_periods_counts_twice_in_excel():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["TEACHERS NAME : MRS.SUBHA        IV A"])
    ws.append(["Days", 1, 2, 3, 4, 5, 6])
    for d, r in zip(DAYS, WEEK):
        ws.append([d] + r)
    ws.merge_cells("F7:G7")  # ELECTIVES over periods 5 and 6 on Friday
    ws.merge_cells("A1:G1")  # the title over the whole width: nothing changes
    buf = io.BytesIO()
    wb.save(buf)
    r = read_timetable(read_sheets("t.xlsx", buf.getvalue(), "timetable"), [])
    assert _items(r)["ELECTIVES"] == 2
    assert r["tables"][0]["class_teacher"] == "Subha"
    # Other importers still see a merged cell as empty.
    rows = read_sheets("t.xlsx", buf.getvalue(), "teachers")[0][1]
    assert rows[6][6] == ""


def test_a_double_spanning_two_columns_counts_twice_in_word():
    rows = [["Days", "1", "2", "3", "4", "5", "6"]]
    for d, r in zip(DAYS, WEEK):
        cells = [d] + [x or "" for x in r]
        if d == "Frid":
            cells = cells[:5] + [cell("ELECTIVES", span=2)]
        rows.append(cells)
    doc = docx(para("TEACHERS NAME : MRS.SUBHA        IV A"), table(rows))
    r = read_timetable(read_sheets("t.docx", doc, "timetable"), [])
    assert _items(r)["ELECTIVES"] == 2


def test_a_cell_that_cant_be_read_is_named_not_dropped():
    rows = [["TEACHERS NAME : MRS.SUBHA        IV A"], ["Days", 1, 2, 3, 4, 5, 6]]
    for d, r in zip(DAYS, WEEK):
        rows.append([d] + list(r))
    rows[2][2] = "MAT-LEKAREAD-JENITA"
    r = read_timetable([("t", [[("" if v is None else str(v)) for v in x] for x in rows])], [])
    assert any("Couldn't read 1 cell" in c and "Monday period 2" in c and "MAT-LEKAREAD-JENITA" in c
               for c in r["checks"])


def _preview(client):
    _, h = signup(client)
    sid = create_school(client, h)["id"]
    r = client.post("/api/class-plan/preview", data={"school_id": sid}, headers=h,
                    files={"file": ("last year.xlsx", FILE, "application/octet-stream")})
    assert r.status_code == 200, r.text
    p = r.json()
    answers = {q["id"]: q["suggested"] for q in p["questions"]}
    answers.update({"same:Swathy": "one", "same:Krithika": "one"})
    return sid, h, p, answers


def test_fixed_periods_are_saved_under_the_sections_grades(client):
    sid, h, p, answers = _preview(client)
    r = client.post("/api/class-plan/commit", json={"school_id": sid, "plan": p["plan"], "answers": answers},
                    headers=h)
    assert r.status_code == 200, r.text
    db = SessionLocal()
    try:
        grades = {g.grade for g in db.query(ClassGroup).filter_by(school_id=sid)}
        fixed = db.get(School, sid).fixed_periods
        assert fixed and all(set(f["grades"]) <= grades for f in fixed)
        assert any("Grade 1" in f["grades"] for f in fixed)
    finally:
        db.close()


def test_a_changed_plan_is_refused_plainly(client):
    sid, h, p, answers = _preview(client)
    changed = dict(p["plan"])
    changed["tables"] = [dict(changed["tables"][0], items=[
        {"id": "x", "raw": "M", "subjects": ["M"], "periods": "abc", "teachers": []}])]
    for plan in (changed, {k: v for k, v in p["plan"].items() if k != "sig"}):
        r = client.post("/api/class-plan/commit", json={"school_id": sid, "plan": plan, "answers": answers},
                        headers=h)
        assert r.status_code == 400 and "Read the file again" in r.json()["detail"]
    # Another school's preview can't be saved here either.
    _, h2 = signup(client, email="other@example.com")
    sid2 = create_school(client, h2)["id"]
    r = client.post("/api/class-plan/commit", json={"school_id": sid2, "plan": p["plan"], "answers": answers},
                    headers=h2)
    assert r.status_code == 400
    # Crossing off a new teacher is the one change the page may make.
    plan = {**p["plan"], "skip_teachers": ["Deva"]}
    r = client.post("/api/class-plan/commit", json={"school_id": sid, "plan": plan, "answers": answers}, headers=h)
    assert r.status_code == 200, r.text
    assert "Deva" not in r.json()["teachers"]
