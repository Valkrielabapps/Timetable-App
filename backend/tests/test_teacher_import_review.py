"""
A staff list read for the coordinator to check (the teachers import's
preview). From the teacher-import evaluation: the AI's "EVS" as Science and
"ESK" as English + Sanskrit saved unless someone said no, "28 periods" shown
but never saved, "N/A" saved as an email, an unknown grade widening a
teacher to every grade, "K. Rao" added beside Kavitha Rao without a word,
"Ramu (Driver)" imported as a teacher.
"""
from app.services.smart_import import apply_edits, make_questions, smart_rows
from tests.conftest import create_school, signup
from tests.test_smart_import import FakeAI, NoAI, xlsx

SUBJECTS = ["English", "Hindi", "Mathematics", "Science", "Physics", "Computer Science", "Physical Education"]
GRADES = [f"Grade {n}" for n in range(1, 13)]


def _read(sheet: bytes, ai=None, review=True, name="t.csv"):
    rows, info = smart_rows("teachers", name, sheet, school_subjects=SUBJECTS, school_grades=GRADES,
                            ai=ai or NoAI(), review=review)
    return rows, info


def test_the_ai_cannot_turn_one_qualification_into_another_and_no_keeps_the_rest():
    ai = FakeAI(columns={0: "name", 1: "qualified_subjects"}, subjects={"Physics": ["Science"], "EVS": ["Science"]})
    rows, info = _read(b"Name,Subjects\nMeena Iyer,\"Physics, Science\"\nNeha Gupta,\"EVS, Hindi\"\n", ai)
    assert rows[0]["qualified_subjects"] == "Physics;Science"
    assert rows[1]["qualified_subjects"] == "Environmental Studies;Hindi"
    assert not info["doubtful_items"]


def test_a_reading_only_the_ai_made_is_a_suggestion_until_yes():
    ai = FakeAI(columns={0: "name", 1: "qualified_subjects"},
                subjects={"ESK": ["English", "Sanskrit"], "Info Tech": ["Computer Science"]})
    rows, info = _read(b"Name,Subjects\nRitu Verma,\"ESK, Hindi\"\nKiran Bedi,\"Info Tech, Science\"\n", ai)
    assert rows[0]["qualified_subjects"] == "ESK;Hindi" and rows[1]["qualified_subjects"] == "Info Tech;Science"
    questions = {q["id"]: q for q in make_questions("teachers", rows, info, SUBJECTS)}
    yes, no = questions["meaning:Info Tech"]["options"]
    assert apply_edits(rows, yes["edits"])[1]["qualified_subjects"] == "Science;Computer Science"
    assert apply_edits(rows, no["edits"])[1]["qualified_subjects"] == "Info Tech;Science"
    yes, _ = questions["meaning:ESK"]["options"]
    assert apply_edits(rows, yes["edits"])[0]["qualified_subjects"] == "Hindi;English;Sanskrit"


def test_ambiguous_and_unknown_short_forms_are_kept_as_typed_and_noted():
    rows, info = _read(b"Name,Subjects\nSana Ali,Com\nRitu Verma,ESK\n", FakeAI(columns={0: "name", 1: "qualified_subjects"}))
    assert [r["qualified_subjects"] for r in rows] == ["Com", "ESK"]
    assert info["unclear"]["Com"] == "could mean more than one subject, so it's kept as typed"
    assert info["unclear"]["ESK"] == "is a short form we don't recognise, so it's kept as typed"


def test_workload_and_email_are_read_as_values_or_left_empty_with_a_note():
    sheet = (b"Name,Workload,Email\nPriya Sharma,28 periods,priya@school.test\nImran Sheikh,28-30,imran@school\n"
             b"Neha Gupta,32,N/A\n")
    rows, info = _read(sheet, FakeAI(columns={0: "name", 1: "max_periods_per_week", 2: "email"}))
    assert rows[0] == {"name": "Priya Sharma", "max_periods_per_week": "28", "email": "priya@school.test"}
    assert rows[1] == {"name": "Imran Sheikh"}
    assert info["row_notes"][1] == ["“imran@school” isn't an email address, so none is saved",
                                    "Workload “28-30” isn't one number, so no weekly maximum is set"]
    assert rows[2] == {"name": "Neha Gupta", "max_periods_per_week": "32"} and info["row_notes"][2] == []


def test_an_unknown_grade_is_shown_as_what_will_be_saved_and_all_means_every_grade():
    rows, info = _read(b"Name,Subjects,Grades\nHari Om,Hindi,Pre-primary\nGita Rao,English,All\nDinesh Pal,Science,6 to 8\n",
                       FakeAI(columns={0: "name", 1: "qualified_subjects", 2: "qualified_grades"}))
    assert [r["qualified_grades"] for r in rows] == ["", "", "Grade 6;Grade 7;Grade 8"]
    assert info["row_notes"][0][0].startswith("“Pre-primary” isn't one of the school's grades: a new teacher would be "
                                              "eligible for every grade")
    assert info["row_notes"][1] == ["Every grade"]


def test_people_who_dont_teach_are_left_out_and_named():
    sheet = (b"Name,Designation,Subjects\nDr. S. Menon,Principal,\nRita Das,TGT (Maths),\nRamu (Driver),,\n"
             b"Vacant,,Science\nTBA,,Hindi\n")
    rows, info = _read(sheet, FakeAI(columns={0: "name", 1: "designation", 2: "qualified_subjects"}))
    assert [r["name"] for r in rows] == ["Rita Das"]
    assert info["left_out"][:2] == ["S. Menon (Principal)", "Ramu (Driver)"]
    assert any(x.startswith("Vacant") for x in info["left_out"])


def test_a_department_heading_says_where_the_subject_came_from():
    rows, info = _read(b"Name,Subjects\nSCIENCE DEPARTMENT,\nKavita Rao,\n", FakeAI(columns={0: "name", 1: "qualified_subjects"}))
    assert rows == [{"name": "Kavita Rao", "qualified_subjects": "Science"}]
    assert info["row_notes"][0] == ["Subjects from the heading above: SCIENCE"]


def test_grade_ticks_and_teachers_across_the_top_are_read_without_the_ai():
    grid = [["Teacher", "English", "Mathematics", "Class 6", "Class 7"], ["Arjun Mehta", "✓", "", "✓", ""],
            ["Farah Khan", "", "Y", "", "✓"]]
    rows, _ = _read(xlsx(("Grid", grid)), name="g.xlsx")
    assert rows == [{"name": "Arjun Mehta", "qualified_subjects": "English", "qualified_grades": "Grade 6"},
                    {"name": "Farah Khan", "qualified_subjects": "Mathematics", "qualified_grades": "Grade 7"}]
    across = [["Subject", "Lakshmi Narayan", "Joseph Fernandes"], ["English", "✓", ""], ["Mathematics", "", "✓"],
              ["Computer Science", "", "✓"]]
    rows, info = _read(xlsx(("Across", across)), name="a.xlsx")
    assert info["layout"] == "teachers_across"
    assert rows == [{"name": "Lakshmi Narayan", "qualified_subjects": "English"},
                    {"name": "Joseph Fernandes", "qualified_subjects": "Mathematics;Computer Science"}]


def test_last_years_reader_still_reads_a_staff_list_as_before():
    # smart_rows without review - as the class plan (last year's timetable) calls it.
    ai = FakeAI(columns={0: "name", 1: "qualified_subjects", 2: "max_periods_per_week"},
                subjects={"Info Tech": ["Computer Science"]})
    rows, info = _read(b"Name,Subjects,Workload\nKiran Bedi,Info Tech,28 periods\n", ai, review=False)
    assert rows == [{"name": "Kiran Bedi", "qualified_subjects": "Computer Science", "max_periods_per_week": "28 periods"}]
    assert "left_out" in info and info["left_out"] == []


def test_initials_are_asked_about_against_a_teacher_already_here_even_when_the_sheet_names_them(client):
    _, h = signup(client, email="k-rao@example.com")
    sid = create_school(client, h, name="K Rao School")["id"]
    client.post("/api/teachers", json={"school_id": sid, "name": "Kavitha Rao"}, headers=h)
    sheet = b"Name,Subjects\nKavitha Rao,English\nK. Rao,Music\n"
    p = client.post("/api/teachers/bulk-import/preview", data={"school_id": sid},
                    files={"file": ("t.csv", sheet, "text/csv")}, headers=h).json()
    assert "Is “K. Rao” in the sheet the same teacher as “Kavitha Rao”, who is already here?" in [
        q["text"] for q in p["questions"]]


def test_the_preview_shows_each_teacher_already_here_as_they_are_now(client):
    _, h = signup(client, email="teachers-now@example.com")
    sid = create_school(client, h, name="Teachers Now School")["id"]
    sub = client.post("/api/subjects", json={"school_id": sid, "name": "English"}, headers=h).json()
    client.post("/api/teachers", json={"school_id": sid, "name": "Kavitha Rao", "qualified_subject_ids": [sub["id"]],
                                       "max_periods_per_week": 30}, headers=h)
    p = client.post("/api/teachers/bulk-import/preview", data={"school_id": sid},
                    files={"file": ("t.csv", b"Name,Subjects\nKavitha Rao,Hindi\nTBA,Maths\n", "text/csv")}, headers=h).json()
    assert p["existing_teachers"]["Kavitha Rao"] == {"subjects": ["English"], "grades": [], "email": "",
                                                     "max_periods_per_week": 30}
    assert any("TBA (not a person's name)" in c for c in p["checks"])


def test_commit_saves_only_what_a_teacher_has_and_names_what_it_skips(client):
    _, h = signup(client, email="teacher-commit@example.com")
    sid = create_school(client, h, name="Teacher Commit School")["id"]
    rows = [{"name": "Priya Sharma", "email": "priya@school.test", "max_periods_per_week": "28 periods", "id": "7",
             "school_id": "999"},
            {"name": "Imran Sheikh", "email": "imran@school", "max_periods_per_week": "28-30"},
            {"name": "x" * 101}, {"name": " "}]
    r = client.post("/api/teachers/bulk-import/commit", json={"school_id": sid, "rows": rows}, headers=h).json()
    assert (r["created"], r["updated"]) == (2, 0)
    assert r["errors"] == ["Imran Sheikh: “imran@school” isn't an email address, so none was saved.",
                           "Imran Sheikh: workload “28-30” isn't a number of periods, so none was saved.",
                           "“xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx…” is longer than 100 characters, so it was skipped.",
                           "A row with no teacher's name was skipped."]
    saved = {t["name"]: (t["email"], t["max_periods_per_week"]) for t in
             client.get(f"/api/teachers?school_id={sid}", headers=h).json()}
    assert saved == {"Priya Sharma": ("priya@school.test", 28), "Imran Sheikh": (None, None)}
