"""
Undo an import of last year's timetable (or an allotment sheet), for a day.

One import touches a lot: it adds sections, teachers, subjects, plans, choice
blocks, rules, short forms, the week, a copy of last year's timetable, and it
changes some of what was there (a teacher's subjects, a class teacher, a
section's plan it replaced, fixed periods, shorter days). Rather than each
step remembering how to reverse itself, the school's setup is copied just
before and just after the import (snapshot), and undo compares those two with
how things are now:

  added by the import         removed, with whatever hangs off it
  changed by the import       put back, unless it has been changed again since
                              (then it's kept, and counted as kept)
  removed by the import       put back (a plan it replaced)

Undo is refused once a timetable has been made after the import: removing a
teacher or section it added would take lessons out of that timetable.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import insert, select, update
from sqlalchemy.orm import Session

UNDO_HOURS = 24

# What an import can add or change, in the order rows can be put back
# (a row before anything that points at it).
_SCHOOL_TABLES = ("subjects", "teachers", "class_groups", "periods", "constraints", "school_aliases", "timetables")
_ORDER = _SCHOOL_TABLES + ("subject_requirements", "elective_blocks", "elective_options", "elective_block_sections")
_SCHOOL_COLUMNS = ("fixed_periods", "grade_day_limits", "current_timetable_id")


class UndoError(ValueError):
    pass


def _tables():
    from app.core.database import Base
    import app.models.outreach  # noqa: F401 - every table known
    import app.models.payment  # noqa: F401
    import app.models.problems  # noqa: F401
    import app.models.user  # noqa: F401

    return Base.metadata.tables


def _plain(v):
    if isinstance(v, datetime):
        return {"__dt": v.isoformat()}
    return v


def _back(v):
    if isinstance(v, dict) and set(v) == {"__dt"}:
        return datetime.fromisoformat(v["__dt"])
    return v


def _row(r) -> dict:
    return {k: _plain(v) for k, v in r._mapping.items()}


def snapshot(db: Session, school_id: int) -> dict:
    """Every row an import can touch, as plain JSON: {table: {key: row}}."""
    t = _tables()
    db.flush()
    out: dict[str, dict] = {}
    for name in _SCHOOL_TABLES + ("elective_blocks",):
        out[name] = {str(r.id): _row(r) for r in db.execute(select(t[name]).where(t[name].c.school_id == school_id))}
    groups = [int(k) for k in out["class_groups"]]
    blocks = [int(k) for k in out["elective_blocks"]]
    req = t["subject_requirements"]
    out["subject_requirements"] = {str(r.id): _row(r) for r in db.execute(
        select(req).where(req.c.class_group_id.in_(groups)))} if groups else {}
    opt = t["elective_options"]
    out["elective_options"] = {str(r.id): _row(r) for r in db.execute(
        select(opt).where(opt.c.block_id.in_(blocks)))} if blocks else {}
    link = t["elective_block_sections"]
    out["elective_block_sections"] = {f"{r.block_id}:{r.class_group_id}": _row(r) for r in db.execute(
        select(link).where(link.c.block_id.in_(blocks)))} if blocks else {}
    school = db.execute(select(t["schools"]).where(t["schools"].c.id == school_id)).first()
    out["schools"] = {str(school_id): {c: _plain(getattr(school, c)) for c in _SCHOOL_COLUMNS}} if school else {}
    return out


def record(db: Session, school_id: int, user_id: int | None, before: dict, after: dict, summary: dict,
           file_name: str | None = None):
    """Keep this import so it can be undone. The caller commits."""
    from app.models.school import ClassPlanImport

    row = ClassPlanImport(school_id=school_id, user_id=user_id, file_name=(file_name or "")[:200] or None,
                          summary=summary, before=before, after=after,
                          undo_until=datetime.now(timezone.utc) + timedelta(hours=UNDO_HOURS))
    db.add(row)
    db.flush()
    return row


def _aware(d: datetime | None) -> datetime | None:
    return d.replace(tzinfo=timezone.utc) if d is not None and d.tzinfo is None else d


def last(db: Session, school_id: int):
    """The school's latest import that can still be undone, or None."""
    from app.models.school import ClassPlanImport

    row = (db.query(ClassPlanImport).filter(ClassPlanImport.school_id == school_id)
           .order_by(ClassPlanImport.id.desc()).first())
    if row is None or row.undone_at is not None or _aware(row.undo_until) < datetime.now(timezone.utc):
        return None
    return row


def describe(row) -> dict:
    return {"id": row.id, "file_name": row.file_name, "summary": row.summary or {},
            "created_at": _aware(row.created_at).isoformat() if row.created_at else None,
            "undo_until": _aware(row.undo_until).isoformat()}


def undo(db: Session, school_id: int, import_id: int) -> dict:
    """Put the school back as it was before the import (see the module
    docstring). Commits. Returns {"removed": {table: n}, "restored": n, "kept": n}."""
    from app.models.school import ClassPlanImport
    from app.services.erase import erase

    row = db.get(ClassPlanImport, import_id)
    if row is None or row.school_id != school_id:
        raise UndoError("There's no such import.")
    if row.undone_at is not None:
        raise UndoError("This import has already been undone.")
    if _aware(row.undo_until) < datetime.now(timezone.utc):
        raise UndoError("An import can be undone for a day after it's made, and this one is older. "
                        "Change or delete what it added by hand instead.")
    newer = db.query(ClassPlanImport.id).filter(ClassPlanImport.school_id == school_id,
                                                ClassPlanImport.id > row.id,
                                                ClassPlanImport.undone_at.is_(None)).first()
    if newer:
        raise UndoError("Another file was imported after this one. Undo that one first.")
    before, after, now = row.before, row.after, snapshot(db, school_id)
    made_since = set(now.get("timetables", {})) - set(after.get("timetables", {})) - set(before.get("timetables", {}))
    if made_since:
        raise UndoError("A timetable has been made since this import, and undoing it would take lessons out of "
                        "that timetable. Delete that version first, or change what the import added by hand.")

    t = _tables()
    restored = kept = 0
    # Changed or removed by the import: put back, unless changed again since.
    for name in _ORDER:
        b, a, n = before.get(name, {}), after.get(name, {}), now.get(name, {})
        table = t[name]
        for key, old in b.items():
            if key in a and a[key] != old:
                if key in n and n[key] == a[key]:
                    vals = {c: _back(v) for c, v in old.items() if c != "id"}
                    db.execute(update(table).where(table.c.id == int(key)).values(vals))
                    restored += 1
                elif key in n:
                    kept += 1
            elif key not in a and key not in n:
                db.execute(insert(table).values({c: _back(v) for c, v in old.items()}))
                restored += 1
    school_b = before.get("schools", {}).get(str(school_id))
    school_a = after.get("schools", {}).get(str(school_id))
    school_n = now.get("schools", {}).get(str(school_id))
    if school_b and school_a and school_n:
        vals = {}
        for c in _SCHOOL_COLUMNS:
            if school_a.get(c) != school_b.get(c):
                if school_n.get(c) == school_a.get(c):
                    vals[c] = _back(school_b.get(c))
                else:
                    kept += 1
        if vals:
            db.execute(update(t["schools"]).where(t["schools"].c.id == school_id).values(vals))
            restored += len(vals)
    row.undone_at = datetime.now(timezone.utc)
    db.flush()
    # Added by the import: removed, with what hangs off them (the copy of
    # last year's timetable takes its lessons with it).
    seeds = []
    for name in _ORDER:
        if name == "elective_block_sections":
            continue
        ids = [int(k) for k in set(after.get(name, {})) - set(before.get(name, {})) if k in now.get(name, {})]
        if ids:
            seeds.append((name, ids))
    removed = erase(db, seeds[0][0], seeds[0][1], seeds[1:]) if seeds else {}
    db.commit()
    return {"removed": removed, "restored": restored, "kept": kept}
