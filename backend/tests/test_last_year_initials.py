"""Last year's timetable: teachers written with an initial several ways, and a
class title left at the foot of a PDF page with its grid on the next."""
import io

from app.services.smart_import import _timetables_from, pdf_tables


def _block(sec, cells):
    return {"section": sec, "class_teacher": "", "cells": cells, "days": {d for d, _ in cells},
            "bells": {}, "breaks": [], "sure": True}


def _teachers(tables):
    return {t for tb in tables for l in tb["lessons"] for t in l["teachers"]}


def test_one_person_three_ways_and_two_people_one_letter_apart():
    a = _block(("6", "A"), {
        (0, 1): "SST (F. Joseph)", (0, 2): "SST (Joseph F.)", (0, 3): "SST (Farzana J)",
        (0, 4): "ENG (Joseph K)", (0, 5): "ENG (J. Krishnan)", (0, 6): "ENG (Krishnan J.)",
    })
    b = _block(("7", "A"), {
        (0, 1): "ENG (Joseph K)", (0, 2): "SST (Joseph F.)", (0, 3): "ENG (J. Krishnan)",
        (0, 4): "SST (F. Joseph)", (0, 5): "MAT (Abirami)", (0, 6): "MAT (Abirami)",
    })
    names = _teachers(_timetables_from([a, b]))
    # "Joseph F." is never taken for "Joseph K": they're two people.
    assert names == {"Farzana Joseph", "Joseph Krishnan", "Abirami"}


def test_letters_that_fit_two_people_are_left_apart():
    # "Mary N" could be Mary Natarajan or Mary Nair: two dotted forms fit.
    a = _block(("6", "A"), {(0, 1): "LIB (Mary N)", (0, 2): "LIB (M. Natarajan)", (0, 3): "ART (M. Nair)"})
    b = _block(("7", "A"), {(0, 1): "LIB (Mary N)", (0, 2): "ART (Nair M.)", (0, 3): "LIB (Natarajan M.)"})
    names = _teachers(_timetables_from([a, b]))
    # Each surname's two spellings are still one person; Mary N is asked about, not guessed.
    assert "Mary N" in names
    assert len(names) == 3


def _pdf_title_at_foot():
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from reportlab.lib.styles import getSampleStyleSheet

    style = getSampleStyleSheet()["Normal"]
    days = ["Period", "Monday", "Tuesday"]

    def grid(sub):
        t = Table([days] + [[str(p), f"{sub} (Abirami)", f"ENG (Vidya)"] for p in range(1, 9)])
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, "black")]))
        return t

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4))
    story = [Paragraph("Time Table - 6-A", style), grid("MAT"), Spacer(1, 250),
             Paragraph("Time Table - 7-A", style), PageBreak(), grid("SCI")]
    doc.build(story)
    return buf.getvalue()


def test_a_title_at_the_foot_of_a_page_starts_a_new_class():
    sheets = pdf_tables(_pdf_title_at_foot())
    assert len(sheets) == 2
    assert sheets[1][1][0] == ["Time Table - 7-A"]
    assert any("SCI" in c for r in sheets[1][1] for c in r)
    assert not any("SCI" in c for r in sheets[0][1] for c in r)


def test_block_groups_in_another_order_keep_their_teachers():
    # 7 B writes Hindi first; the commonest spelling is Tamil/Hindi.
    a = _block(("7", "A"), {(0, 1): ("Tamil/Hindi", ["Beaula", "Sabina"]), (1, 1): ("Tamil/Hindi", ["Beaula", "Sabina"]),
                            (0, 2): "ENG (Vidya)"})
    b = _block(("7", "B"), {(0, 1): ("Hindi/Tamil", ["Sabina", "Abirami"]), (0, 2): "ENG (Vidya)"})
    tables = _timetables_from([a, b])
    seven_b = next(t for t in tables if t["label"].endswith("B"))
    lesson = next(l for l in seven_b["lessons"] if l["period"] == 1)
    assert lesson["subject"] == "Tamil/Hindi"
    assert lesson["teachers"] == ["Abirami", "Sabina"]


def test_no_class_in_rivelles_own_export_is_not_a_subject():
    a = _block(("7", "A"), {(0, 1): "ENG (Vidya)", (0, 2): "MAT (Abirami)", (0, 3): "ENG (Vidya)"})
    b = _block(("UKG", "A"), {(0, 1): "EVS (Rose)", (0, 2): "No class", (0, 3): "No class"})
    tables = _timetables_from([a, b])
    ukg = next(t for t in tables if "UKG" in t["label"])
    assert [l["subject"] for l in ukg["lessons"]] == ["EVS"]


def test_two_surnames_with_initials_are_never_joined_and_a_class_teachers_full_name_is_used():
    # "K. Agarwal" and "A. Kulkarni" are two people (both a first initial
    # and a surname); "R. Pillai" in the cells is the class teacher Rina Pillai.
    a = _block(("1", "A"), {(1, 2): "Dance\nMrs. K. Agarwal", (0, 1): "Maths\nMrs. R. Pillai",
                            (0, 2): "Hindi\nMr. T. Reddy"})
    a["class_teacher"] = "Rina Pillai"
    b = _block(("5", "B"), {(1, 2): "Maths\nMrs. A. Kulkarni", (0, 1): "Hindi\nMr. T. Reddy",
                            (0, 2): "Maths\nMrs. A. Kulkarni"})
    names = _teachers(_timetables_from([a, b]))
    assert {"K. Agarwal", "A. Kulkarni", "Rina Pillai", "T. Reddy"} == names


def test_a_master_timetable_in_codes_is_read_with_its_key_sheets():
    from app.services.timetable_reader import read_timetable
    cycle = ["HIN/MS", "ACT/DB", "MAT/md", "ENG/RJ", "MAT/MD", "HIN/MS", "ENG/RJ", "MAT/MD"]
    master = [["Taruvar International"], [],
              ["CLASS", "MON"] + [""] * 5 + ["TUE"] + [""] * 5 + ["WED"] + [""] * 5,
              [""] + [str(p) for p in range(1, 7)] * 3]
    for i, sec in enumerate(["I-A", "I-B", "II-A", "II-B"]):
        master.append([sec] + [cycle[(i + j) % len(cycle)] for j in range(18)])
    teachers = [["Code", "Name", "Subject"], ["MS", "Mrs. Meera Sharma", "Hindi"],
                ["MD", "Mr. Mohan Das", "Mathematics"], ["DB", "Mrs. Divya Banerjee", "Activity"],
                ["RJ", "Mr. Rahul Jain", "English"]]
    subjects = [["Code", "Subject"], ["HIN", "Hindi"], ["MAT", "Mathematics"], ["ACT", "Activity"], ["ENG", "English"]]
    r = read_timetable([("MASTER", master), ("Teacher Codes", teachers), ("Subject Codes", subjects)], [])
    got = {(s["label"], l["day"], l["period"]): (l["subject"], l["teachers"]) for s in r["sections"] for l in s["lessons"]}
    assert got[("Class I A", 0, 1)] == ("Hindi", ["Meera Sharma"])
    assert got[("Class I A", 0, 2)] == ("Activity", ["Divya Banerjee"])
    assert got[("Class I A", 0, 3)] == ("Mathematics", ["Mohan Das"])
    assert not r["blocks"]
