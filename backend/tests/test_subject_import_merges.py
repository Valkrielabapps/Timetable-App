"""
A subject list never loses a subject to the AI tidying it into a related
one. Taken from the subject-import evaluation, where the AI read Physics,
Chemistry and Biology as "Science" and Geography as "Social Science", and
answering every question "No" still saved the wrong subjects.
"""
from app.services.smart_import import apply_edits, make_questions, smart_rows
from tests.test_smart_import import FakeAI

SCHOOL = ["English", "Mathematics", "Science", "Social Science", "Computer Science", "Physical Education"]


def _csv(*names):
    return ("Subject\n" + "\n".join(names) + "\n").encode()


def _read(names, folded):
    rows, info = smart_rows("subjects", "s.csv", _csv(*names), school_subjects=SCHOOL,
                            ai=FakeAI(columns={0: "name"}, subjects=folded))
    return rows, info


def test_the_ai_cannot_read_a_known_subject_as_a_different_one():
    folded = {"Physics": ["Science"], "Chemistry": ["Science"], "Biology": ["Science"], "Bio": ["Science"],
              "Geography": ["Social Science"], "History & Civics": ["Social Science"],
              "Chemistry Practical": ["Science Practical"]}
    rows, info = _read(list(folded), folded)
    names = [r["name"] for r in rows]
    for kept in ("Physics", "Chemistry", "Biology", "Geography", "History & Civics", "Chemistry Practical"):
        assert kept in names, (kept, names)
    assert "Science" not in names and "Social Science" not in names
    # Bio is Biology by the built-in short forms: one subject, not two.
    assert names.count("Biology") == 1
    assert info["doubtful_items"] == {}


def test_short_forms_and_spellings_still_take_the_schools_name():
    folded = {"Maths": ["Mathematics"], "Eng": ["English"], "Comp": ["Computer Science"], "PT": ["Physical Education"],
              "SST": ["Social Science"], "Phy": ["Physics"]}
    rows, _ = _read(list(folded), folded)
    assert [r["name"] for r in rows] == ["Mathematics", "English", "Computer Science", "Physical Education",
                                         "Social Science", "Physics"]


def test_a_reading_only_the_ai_made_waits_for_a_yes():
    folded = {"Info Tech": ["Computer Science"], "Comp Apps": ["Computer Science"]}
    rows, info = _read(["Info Tech", "Comp Apps", "Mathematics"], folded)
    # Two typed names the AI reads as one subject stay two rows, as typed.
    assert [r["name"] for r in rows] == ["Info Tech", "Comp Apps", "Mathematics"]
    assert info["row_notes"][0] == ["“Info Tech” → Computer Science?"]
    questions = {q["id"]: q for q in make_questions("subjects", rows, info, SCHOOL)}
    yes, no = questions["meaning:Info Tech"]["options"]
    assert yes["label"] == "Yes" and no["label"] == "No, keep “Info Tech” as its own subject"
    # Yes makes the rename; No leaves the row as typed; the other row is untouched either way.
    assert [r["name"] for r in apply_edits(rows, yes["edits"])] == ["Computer Science", "Comp Apps", "Mathematics"]
    assert [r["name"] for r in apply_edits(rows, no["edits"])] == ["Info Tech", "Comp Apps", "Mathematics"]
    assert yes["remember"] == [{"kind": "subject", "text": "Info Tech", "meaning": "Computer Science"}]
    # Answering No to both keeps both subjects.
    both = apply_edits(rows, questions["meaning:Comp Apps"]["options"][1]["edits"] + no["edits"])
    assert [r["name"] for r in both] == ["Info Tech", "Comp Apps", "Mathematics"]


def test_the_ai_keeping_a_name_as_typed_is_not_a_question():
    # The built-in short forms read Moral Science as Value Education; the AI
    # keeps it as typed. That's no rename, so nothing to ask ("Is “Moral
    # Science” “Moral Science”?" was asked before) and it stays its own subject.
    rows, info = _read(["Moral Science", "Value Education"], {"Moral Science": ["Moral Science"]})
    assert [r["name"] for r in rows] == ["Moral Science", "Value Education"]
    assert not any(q["id"].startswith("meaning:") for q in make_questions("subjects", rows, info, SCHOOL))


def test_a_teachers_sheet_is_read_as_before():
    # Teacher importing is unchanged: the AI's reading of a subject a teacher
    # teaches is applied, and No is the answer that undoes it.
    sheet = b"Name,Subjects\nPriya Sharma,Info Tech\n"
    rows, info = smart_rows("teachers", "t.csv", sheet, school_subjects=SCHOOL,
                            ai=FakeAI(columns={0: "name", 1: "qualified_subjects"},
                                      subjects={"Info Tech": ["Computer Science"]}))
    assert rows[0]["qualified_subjects"] == "Computer Science"
    (q,) = [q for q in make_questions("teachers", rows, info, SCHOOL) if q["id"].startswith("meaning:")]
    assert q["options"][0]["edits"] == []
    assert apply_edits(rows, q["options"][1]["edits"])[0]["qualified_subjects"] == "Info Tech"
