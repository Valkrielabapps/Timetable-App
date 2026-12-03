"""
One-off fix: fixed periods saved under the wrong grade name.

Before 2026-12-03, importing last year's timetable saved its fixed periods
(the class teacher's period last thing every day, say) under the grade as
the timetable wrote it - "IV" - while the sections were made as "Grade 4".
The solver matches fixed periods to sections by grade name exactly, so those
fixed periods were never applied.

This renames each such grade in School.fixed_periods to the school's own
grade with the same number ("IV" -> "Grade 4"), where exactly one fits.
Anything it can't match for certain is listed and left alone.

Usage, from the backend/ folder, with DATABASE_URL pointing at the database:
    python scripts/fix_fixed_period_grades.py            # shows what it would change, changes nothing
    python scripts/fix_fixed_period_grades.py --apply    # makes the changes

Safe to run more than once: a school already fixed has nothing to change.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def grade_no(name: str) -> int | None:
    """"IV", "4", "Grade 4", "Class IV", "Std 4" -> 4."""
    from app.services.timetable_reader import grade_number

    t = re.sub(r"^\s*(?:grade|class|std\.?|standard)\s*[-:]?\s*", "", str(name or ""), flags=re.I).strip()
    return grade_number(t)


def plan(fixed: list, grades: set[str]) -> tuple[list, list[str], list[str]]:
    """(the fixed periods with grade names fixed, what changed, what couldn't be matched)."""
    by_no: dict[int, list[str]] = {}
    for g in grades:
        n = grade_no(g)
        if n is not None:
            by_no.setdefault(n, []).append(g)
    changed, unsure, out = [], [], []
    for rule in fixed or []:
        rule = dict(rule)
        new_grades = []
        for g in rule.get("grades") or []:
            if g in grades:
                new_grades.append(g)
                continue
            n = grade_no(g)
            fits = by_no.get(n, []) if n is not None else []
            if len(fits) == 1:
                new_grades.append(fits[0])
                changed.append(f"{g} -> {fits[0]} (period {rule.get('period')})")
            else:
                new_grades.append(g)
                unsure.append(f"{g} (period {rule.get('period')}): "
                              + ("no grade with that number" if not fits else f"could be {', '.join(sorted(fits))}"))
        rule["grades"] = list(dict.fromkeys(new_grades))
        out.append(rule)
    return out, changed, unsure


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="make the changes (without it, nothing is changed)")
    args = ap.parse_args()

    from app.core.database import SessionLocal
    from app.models import outreach, payment, problems, user  # noqa: F401 - every table known to SQLAlchemy
    from app.models.school import ClassGroup, School

    db = SessionLocal()
    try:
        schools = [s for s in db.query(School).all() if s.fixed_periods]
        total = 0
        for s in schools:
            grades = {g for (g,) in db.query(ClassGroup.grade).filter(ClassGroup.school_id == s.id) if g}
            fixed, changed, unsure = plan(s.fixed_periods, grades)
            if not changed and not unsure:
                continue
            print(f"School {s.id} ({s.name}):")
            for line in changed:
                print(f"  fix   {line}")
            for line in unsure:
                print(f"  leave {line}")
            if changed:
                total += len(changed)
                if args.apply:
                    s.fixed_periods = fixed
        if args.apply:
            db.commit()
            print(f"\nDone: {total} grade names fixed.")
        else:
            print(f"\n{total} grade names would be fixed. Nothing was changed; run with --apply to make the changes.")
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
