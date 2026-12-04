"""
Subject lists the importer misread in the subject-import evaluation: short
forms ending in a full stop dropped as notes, a Room column taken for the
subjects, the first subject taken for a heading, a cell listing several
subjects dropped as a sentence, and an empty result shown without a word.
"""
import pytest

from app.services.smart_import import is_label, smart_rows
from tests.test_smart_import import FakeAI, NoAI, xlsx


def _names(rows):
    return [r["name"] for r in rows]


def test_short_forms_ending_in_a_full_stop_are_subjects_not_notes():
    sheet = []
    for cls in ("Class VI-A", "Class VI-B"):
        sheet += [[cls, ""], ["Subject", "Periods / Week"], ["English", "6"], ["G.K.", "1"], ["P.E.", "2"],
                  ["Value Edu.", "1"], ["E.V.S.", "3"], ["Total", "13"], ["", ""]]
    rows, info = smart_rows("subjects", "a.xlsx", xlsx(("Allotment", sheet)), ai=NoAI())
    assert info["layout"] == "class_tables"
    assert _names(rows) == ["English", "General Knowledge", "Physical Education", "Value Edu",
                            "Environmental Studies"]


def test_a_sentence_ending_in_a_full_stop_is_still_a_note():
    for note in ("Note: Music is optional.", "Dance in place of Music.", "Prepared by the Examination Cell."):
        assert is_label(note, short_ok=True), note
    # Teachers' sheets are read as before.
    assert is_label("G.K.") and not is_label("G.K.", short_ok=True)


def test_a_headed_list_is_not_mistaken_for_class_tables_of_its_rooms():
    sheet = [["MAYURPANKH PUBLIC SCHOOL"], ["SUBJECT LIST - SECONDARY (IX & X)   Academic Year 2026-27"], [],
             ["S.No", "Name of the Subject", "Code", "Room", "Periods/Week"],
             ["1.", "Sanskrit", "122", "Classroom", "3"], ["2.", "Science", "086", "Science Lab", "6"],
             ["3.", "Home Science", "064", "Lab", "2"], ["4.", "Art Education", "", "Art Room", "1"],
             [], ["Prepared by: Examination Cell", "", "", "Checked:", ""]]
    rows, info = smart_rows("subjects", "s.xlsx", xlsx(("Sheet1", sheet)), ai=NoAI())
    assert info["layout"] == "rows"
    assert rows == [{"name": "Sanskrit", "required_room_type": "Classroom"},
                    {"name": "Science", "required_room_type": "Science Lab"},
                    {"name": "Home Science", "required_room_type": "Lab"},
                    {"name": "Art Education", "required_room_type": "Art Room"}]


def test_real_class_tables_under_a_subject_heading_are_still_class_tables():
    sheet = [["Class VI", ""], ["Subject", "Periods"], ["English", "6"], ["Maths", "7"], ["Total", "13"], [],
             ["Class VII", ""], ["Subject", "Periods"], ["English", "6"], ["Science", "6"], ["Total", "12"]]
    rows, info = smart_rows("subjects", "c.xlsx", xlsx(("S", sheet)), ai=NoAI())
    assert info["layout"] == "class_tables"
    assert _names(rows) == ["English", "Maths", "Science"]


def test_the_first_subject_of_a_list_with_no_heading_is_kept_when_the_ai_calls_it_one():
    sheet = b"English\nHindi\nSanskrit\nMaths\n"
    rows, _ = smart_rows("subjects", "p.csv", sheet, school_subjects=["Mathematics"], ai=FakeAI(columns={0: "name"}))
    assert _names(rows) == ["English", "Hindi", "Sanskrit", "Mathematics"]
    # A real heading the AI found is still a heading.
    rows, _ = smart_rows("subjects", "p.csv", b"Our subjects\nEnglish\nHindi\n", ai=FakeAI(columns={0: "name"}))
    assert _names(rows) == ["English", "Hindi"]


def test_a_cell_listing_several_subjects_and_an_elective_column_are_all_read():
    sheet = (b"Stream,Compulsory Subjects,Elective (any one)\n"
             b"Science (Medical),\"English Core, Physics, Chemistry, Biology\",Physical Education / Psychology\n"
             b"Commerce,\"English Core, Accountancy, Business Studies\",Mathematics / Applied Mathematics\n")
    rows, _ = smart_rows("subjects", "s.csv", sheet, school_subjects=["Mathematics", "Physical Education"], ai=NoAI())
    assert _names(rows) == ["English Core", "Physics", "Chemistry", "Biology", "Physical Education", "Psychology",
                            "Accountancy", "Business Studies", "Mathematics", "Applied Mathematics"]


def test_a_note_with_commas_is_not_split_into_subjects():
    sheet = b"Subject\nEnglish\nNote: Art, Music and Dance are taught in rotation\nHindi\n"
    rows, _ = smart_rows("subjects", "n.csv", sheet, ai=NoAI())
    assert _names(rows) == ["English", "Hindi"]


def test_a_short_heading_is_not_a_subject():
    rows, _ = smart_rows("subjects", "s.csv", b"Sub,Classes\nEng Lit,IX-X\nGK,I-V\n", ai=NoAI())
    assert _names(rows) == ["English Literature", "General Knowledge"]


def test_a_file_with_no_subjects_in_it_says_so():
    with pytest.raises(ValueError, match="Couldn't read any subject names from this file"):
        smart_rows("subjects", "e.csv", b"Subject\nTotal\n1\n2\n", ai=NoAI())
