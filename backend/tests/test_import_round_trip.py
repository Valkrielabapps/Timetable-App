"""
A timetable Rivelle exported, read back in through "Start from last year's
timetable", comes back exactly: every section, lesson, plan, block (with
which sections' students are in each group), the week, every teacher by
full name and every class teacher. Both the PDF and the Excel export.

The school is made up here; scripts/import_corpus/roundtrip.py does the same
over the whole test corpus.
"""
import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "roundtrip", Path(__file__).resolve().parents[1] / "scripts" / "import_corpus" / "roundtrip.py")


def _rt():
    rt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rt)
    return rt


TEACHERS = {
    "7A": {"English": "Vidya", "Mathematics": "Vidya Bose", "Social Science": "Farzana Joseph",
           "Games": "Kalkath/Joseph", "EVS": "Persis", "Class Teacher Period": "Persis"},
    "7B": {"English": "Mary", "Mathematics": "Anita", "Social Science": "Rekha", "Games": "Ravi",
           "EVS": "Ruth", "Class Teacher Period": "Anita"},
    "7C": {"English": "Sarah", "Mathematics": "Deva", "Social Science": "Usha", "Games": "Meena",
           "EVS": "Lily", "Class Teacher Period": "Sarah"},
}
COUNTS = [("English", 6), ("Mathematics", 6), ("Social Science", 5), ("Games", 3), ("EVS", 3),
          ("Class Teacher Period", 2)]
GROUPS = [{"subject": "Tamil", "label": "Group 1", "teacher": "Beaula"},
          {"subject": "Tamil", "label": "Group 2", "teacher": "Abirami"},
          {"subject": "Hindi", "label": "Group 3", "teacher": "Sabina"}]


def truth():
    lessons, plan = [], []
    for k, sec in enumerate(TEACHERS):
        order = [s for s, n in COUNTS for _ in range(n)]
        order = order[k * 4:] + order[:k * 4]
        slots = [(d, p) for d in range(5) for p in range(2, 7)]
        for (d, p), subj in zip(slots, order):
            lessons.append({"section": sec, "day": d, "period": p, "subject": subj,
                            "teacher": TEACHERS[sec][subj], "block": None, "group": None})
        for d in range(5):
            for g in GROUPS:
                lessons.append({"section": sec, "day": d, "period": 1, "subject": g["subject"],
                                "teacher": g["teacher"], "block": "Grade 7 Second Language", "group": g["label"]})
        plan += [{"section": sec, "subject": s, "periods": n, "teacher": TEACHERS[sec][s], "block": None}
                 for s, n in COUNTS]
    names = sorted({t for v in TEACHERS.values() for t in v.values()} | {g["teacher"] for g in GROUPS})
    return {
        "school": "Round Trip School", "days": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"],
        "periods_per_day": 6, "breaks": [{"after_period": 3, "name": "Lunch"}], "bell_times": [],
        "sections": list(TEACHERS), "subjects": [s for s, _ in COUNTS] + ["Tamil", "Hindi"],
        "teachers": [{"name": n, "class_teacher_of": next((s for s, v in TEACHERS.items()
                                                           if v["Class Teacher Period"] == n), None)} for n in names],
        "plan": plan, "lessons": lessons, "fixed_periods": [],
        "blocks": [{"name": "Grade 7 Second Language", "grade": 7, "sections": list(TEACHERS), "periods": 5,
                    "groups": GROUPS}],
    }


@pytest.mark.parametrize("fmt", ["pdf", "xlsx"])
@pytest.mark.parametrize("partial", [False, True])
def test_an_exported_timetable_comes_back_exactly(client, tmp_path, fmt, partial):
    import json

    rt = _rt()
    path = tmp_path / "school.json"
    path.write_text(json.dumps(truth()))
    scores, notes = rt.run(path, fmt, partial)
    assert all(v == 100.0 for v in scores.values()), (scores, notes[:10])


def test_a_group_two_teachers_took_turns_at_is_one_group():
    """Computer Science with Priyanka on some days and Vignesh on others, at
    the block's periods, Biology with Rosee each time: two groups, the first
    shared by two teachers - not three groups."""
    from app.services.timetable_reader import find_blocks

    lessons = [{"day": d, "period": 2, "subject": "Computer Science/Biology",
                "teachers": ["Priyanka" if d < 3 else "Vignesh", "Rosee"], "heading": "BIO/CS"} for d in range(5)]
    blocks = find_blocks([{"label": "Class XII A", "lessons": lessons},
                          {"label": "Class XII B", "lessons": [dict(l) for l in lessons]}])
    b = next(b for b in blocks if b["code"] == "Computer Science/Biology")
    assert b["name"] == "BIO/CS" and b["periods"] == 5
    assert b["options"] == [{"subject": "Computer Science", "teacher": "", "teachers": ["Priyanka", "Vignesh"]},
                            {"subject": "Biology", "teacher": "Rosee"}]
