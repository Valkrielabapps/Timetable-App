"""
What a subject list asks about instead of guessing, and what it must not
turn into a subject - from the subject-import evaluation: "Art & Craft"
split into "Craft", "Com" and "Sci" renamed with confidence, "Games" folded
into PE without asking, "Hindi Course-B" added beside Hindi without a word,
a teacher's name imported as a subject.
"""
from app.services.smart_import import _rule_subjects, build_preview, make_questions, smart_rows
from tests.conftest import create_school, signup
from tests.test_smart_import import FakeAI, NoAI

SCHOOL = ["English", "Hindi", "Mathematics", "Science", "Computer Science", "Physical Education", "Art Education",
          "Music"]


def _read(sheet: bytes, ai=None, school=SCHOOL):
    rows, info = smart_rows("subjects", "s.csv", sheet, school_subjects=school, ai=ai or NoAI())
    return rows, info, make_questions("subjects", rows, info, school)


def test_a_subject_with_and_in_its_name_stays_one_subject():
    doc = (b"Class I: English, Art & Craft, Health & PE, English Language & Literature\n"
           b"Class II: English, Art and Craft, Maths & Physics, Music / Dance\n")
    rows, _, _ = _read(doc.replace(b"\n", b"\r\n"))
    names = [r["name"] for r in rows]
    # Two spellings of one subject: one row, not "Art" and "Craft".
    assert ("Art & Craft" in names) != ("Art and Craft" in names)
    assert "English Language & Literature" in names
    assert "Physical Education" in names  # Health & PE
    assert {"Mathematics", "Physics", "Music", "Dance"} <= set(names)
    assert not {"Craft", "Health", "Literature", "Art"} & set(names)


def test_short_forms_that_name_several_subjects_are_kept_as_typed_and_flagged():
    rows, info, questions = _read(b"Subject\nCom\nLit\nSci\nLang\nPrac\nAct\nEng Lit\n")
    assert [r["name"] for r in rows] == ["Com", "Lit", "Sci", "Lang", "Prac", "Act", "English Literature"]
    assert info["unclear"]["Sci"] == "could mean more than one subject, so it's kept as typed"
    assert info["row_notes"][2] == ["“Sci” could mean more than one subject, so it's kept as typed"]
    assert not questions


def test_an_ai_reading_of_an_ambiguous_short_form_is_asked_not_applied():
    rows, info, questions = _read(b"Subject\nCom\nSci\n",
                                  ai=FakeAI(columns={0: "name"}, subjects={"Com": ["Computer Science"]}))
    assert [r["name"] for r in rows] == ["Com", "Sci"]
    assert [q["text"] for q in questions] == ["Is “Com” “Computer Science”?"]
    assert "Com" not in info["unclear"] and "Sci" in info["unclear"]


def test_usually_the_same_subject_is_a_suggestion_to_confirm():
    rows, info, questions = _read(b"Subject\nGames\nArt & Craft\nMaths\n", school=SCHOOL + ["Art"])
    assert [r["name"] for r in rows] == ["Games", "Art & Craft", "Mathematics"]
    texts = [q["text"] for q in questions]
    assert "Is “Games” “Physical Education”?" in texts and "Is “Art & Craft” “Art”?" in texts
    # A school that confirmed it before isn't asked again.
    rows, _ = smart_rows("subjects", "s.csv", b"Subject\nGames\n", school_subjects=SCHOOL, ai=NoAI(),
                         aliases={"subject": {"games": "Physical Education"}})
    assert [r["name"] for r in rows] == ["Physical Education"]


def test_a_course_or_level_of_a_subject_already_here_is_asked_about():
    rows, _, questions = _read(b"Subject\nHindi Course-B\nMathematics (Standard)\nMusic (Vocal)\n"
                               b"Computer Applications\nEnglish Literature\nHindi II\nScience Practical\n")
    assert [r["name"] for r in rows][:4] == ["Hindi Course-B", "Mathematics (Standard)", "Music (Vocal)",
                                             "Computer Applications"]
    asked = {q["text"] for q in questions}
    for sheet, here in (("Hindi Course-B", "Hindi"), ("Mathematics (Standard)", "Mathematics"),
                        ("Music (Vocal)", "Music"), ("Computer Applications", "Computer Science")):
        assert f"Is “{sheet}” in the sheet the same subject as “{here}”, which is already here?" in asked
    # Subjects taught as their own periods are not asked about.
    assert not any(x in t for t in asked for x in ("English Literature", "Hindi II", "Science Practical"))


def test_teacher_lists_read_computer_applications_as_before():
    assert _rule_subjects(["Computer Applications"], ["Computer Science"]) == {
        "Computer Applications": ["Computer Science"]}
    assert _rule_subjects(["Health & PE"], ["Physical Education"]) == {"Health & PE": ["Health & PE"]}


def test_a_person_in_a_subject_list_is_not_a_subject():
    rows, _, _ = _read(b"Subject\nEnglish\nMS Office\n- Mrs. K. Fernandes\nDr. A. Rao\n")
    assert [r["name"] for r in rows] == ["English", "MS Office"]


def test_serial_numbers_are_not_classes():
    sheet = b"Class V - Subjects\n1.,English\n2.,Hindi\n7.,Sanskrit,(from Class VI)\n9.,Music / Dance\n"
    rows, info, _ = _read(sheet, ai=FakeAI(columns={0: "ignore", 1: "name"}))
    assert info["layout"] == "rows"
    assert [r["name"] for r in rows] == ["English", "Hindi", "Sanskrit", "Music", "Dance"]


def test_a_schools_own_code_is_kept_as_typed_and_noted():
    rows, info, _ = _read(b"Subject\nESK\nMSC\nEVS\nSUPW\n")
    assert [r["name"] for r in rows][:2] == ["ESK", "MSC"]
    assert info["unclear"]["ESK"] == "is a short form we don't recognise, so it's kept as typed"
    assert "EVS" not in info["unclear"] and "SUPW" not in info["unclear"]


def test_a_language_slot_is_named_to_the_school():
    rows, info, _ = _read(b"Subject\n2nd Lang\nEnglish\n")
    assert info["unclear"]["2nd Lang"].startswith("is a language slot, not one subject")


def test_the_preview_says_which_room_types_would_change(client):
    _, h = signup(client, email="room-change@example.com")
    sid = create_school(client, h, name="Room Change School")["id"]
    client.post("/api/subjects", json={"school_id": sid, "name": "Science", "required_room_type": "Science Lab"},
                headers=h)
    sheet = b"Subject,Room\nScience,Classroom\nMaths,\n"
    p = client.post("/api/subjects/bulk-import/preview", data={"school_id": sid},
                    files={"file": ("s.csv", sheet, "text/csv")}, headers=h).json()
    assert "1 subject already here would get a different room type: Science (Science Lab → Classroom)." in p["checks"]
    assert "Room type changes: Science Lab → Classroom" in p["row_notes"][0]


def test_the_preview_lists_the_schools_subjects_and_says_if_the_ai_read_it(client):
    _, h = signup(client, email="preview-fields@example.com")
    sid = create_school(client, h, name="Preview Fields School")["id"]
    client.post("/api/subjects", json={"school_id": sid, "name": "Mathematics"}, headers=h)
    p = client.post("/api/subjects/bulk-import/preview", data={"school_id": sid},
                    files={"file": ("s.csv", b"Subject\nMaths\nDance\n", "text/csv")}, headers=h).json()
    assert p["existing_subjects"] == ["Mathematics"]
    assert p["used_ai"] is False  # the test suite runs without an API key
    assert [r["name"] for r in p["rows"]] == ["Mathematics", "Dance"]


def test_commit_saves_only_what_a_subject_has_and_names_what_it_skips(client):
    _, h = signup(client, email="commit-checks@example.com")
    sid = create_school(client, h, name="Commit Checks School")["id"]
    rows = [{"name": " Art ", "required_room_type": "Art Room", "school_id": "999", "id": "5"},
            {"name": "x" * 101}, {"name": "  "}, {"name": "Dance"}]
    r = client.post("/api/subjects/bulk-import/commit", json={"school_id": sid, "rows": rows}, headers=h).json()
    assert (r["created"], r["updated"]) == (2, 0)
    assert r["errors"] == ["“xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx…” is longer than 100 characters, so it was skipped.",
                           "A row with no subject name was skipped."]
    subjects = {s["name"]: s["required_room_type"] for s in client.get(f"/api/subjects?school_id={sid}", headers=h).json()}
    assert subjects == {"Art": "Art Room", "Dance": None}
