"""The one-off fix for fixed periods saved under the timetable's grade names
(scripts/fix_fixed_period_grades.py)."""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "fix_fixed", Path(__file__).resolve().parents[1] / "scripts" / "fix_fixed_period_grades.py")
fix = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fix)


def test_roman_and_bare_grades_are_matched_to_the_schools_own():
    fixed = [{"subject_id": 1, "grades": ["I", "II"], "period": 8, "days": None},
             {"subject_id": 2, "grades": ["Grade 3", "4"], "period": 5, "days": [0]}]
    out, changed, unsure = fix.plan(fixed, {"Grade 1", "Grade 2", "Grade 3", "Grade 4"})
    assert [r["grades"] for r in out] == [["Grade 1", "Grade 2"], ["Grade 3", "Grade 4"]]
    assert len(changed) == 3 and not unsure
    # Already right: nothing to do.
    assert fix.plan(out, {"Grade 1", "Grade 2", "Grade 3", "Grade 4"})[1] == []


def test_what_cant_be_matched_for_certain_is_left_alone():
    out, changed, unsure = fix.plan([{"subject_id": 1, "grades": ["IV", "LKG"], "period": 2}],
                                    {"Grade 4", "Class 4", "UKG"})
    assert out[0]["grades"] == ["IV", "LKG"] and not changed
    assert any("could be Class 4, Grade 4" in u for u in unsure) and any("no grade" in u for u in unsure)


def test_running_it_fixes_a_school_only_with_apply(client, monkeypatch, capsys):
    from app.core.database import SessionLocal
    from app.models.school import ClassGroup, School
    from tests.conftest import create_school, signup

    _, h = signup(client)
    sid = create_school(client, h)["id"]
    db = SessionLocal()
    try:
        db.add(ClassGroup(school_id=sid, grade="Grade 4", name="A"))
        db.get(School, sid).fixed_periods = [{"subject_id": 1, "grades": ["IV"], "period": 8, "days": None}]
        db.commit()
    finally:
        db.close()
    monkeypatch.setattr("sys.argv", ["fix"])
    fix.main()
    assert "IV -> Grade 4" in capsys.readouterr().out
    db = SessionLocal()
    try:
        assert db.get(School, sid).fixed_periods[0]["grades"] == ["IV"]   # a dry run changes nothing
    finally:
        db.close()
    monkeypatch.setattr("sys.argv", ["fix", "--apply"])
    fix.main()
    db = SessionLocal()
    try:
        assert db.get(School, sid).fixed_periods[0]["grades"] == ["Grade 4"]
    finally:
        db.close()
