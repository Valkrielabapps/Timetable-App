"""
Sam's second batch of actions: deleting, renaming, changes to the timetable
itself, cover for absent teachers, and versions. Same propose -> confirm ->
(undo) flow as app/services/sam_actions.py, which this registers into.

Deletes can't be undone (sections, subjects and teachers take their plans
and lessons with them), so their cards are marked `danger`: the button says
Delete, in red, and the card lists what goes with it. Rules are the
exception - a deleted rule is put back exactly from its saved copy.

Cover is saved like the Substitutions screen saves it, for the date and the
whole school, merged with what was already saved for that date. Nothing is
emailed here; that is a separate step.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from app.models.school import (
    ClassGroup, Constraint, ElectiveOption, Period, School, Subject, SubjectRequirement, SubstitutionLog,
    Teacher, Timetable, TimetableEntry,
)
from app.services import sam_actions as base
from app.services.sam_actions import ActionError, _DAYS, _admin_only, _day, _done, _proposal, label

_TZ = ZoneInfo("Asia/Kolkata")


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _current(db, school_id: int) -> Timetable | None:
    from app.services import versions
    return versions.current_version(db, school_id)


def _editable_current(db, school, user) -> Timetable:
    tt = _current(db, school.id)
    if tt is None:
        raise ActionError("There's no timetable yet. Generate one first.")
    if tt.status != "draft":
        raise ActionError("The current timetable can't be edited right now.")
    return tt


def _slot(db, school_id: int, day_value, number) -> Period:
    d = _day(day_value)
    try:
        n = int(number)
    except (TypeError, ValueError):
        raise ActionError("Which period? Say its number, 1 for the first lesson.") from None
    periods, numbers = base._lesson_slots(db, school_id)
    hit = next((p for p in periods if p.day_of_week == d and numbers.get(p.id) == n), None)
    if hit is None:
        raise ActionError(f"There's no period {n} on {_DAYS[d]}.")
    return hit


def _one_section(db, school_id: int, spec) -> ClassGroup:
    found, missing = base.resolve_sections(db, school_id, [spec or ""])
    if missing or not found:
        raise ActionError(f"I couldn't find the section \"{spec}\".")
    if len(found) != 1:
        raise ActionError(f"\"{spec}\" is more than one section. Which one, e.g. {label(found[0])}?")
    return found[0]


def _names(db, model, school_id):
    return {o.id: o.name for o in db.query(model).filter(model.school_id == school_id)}


# --- sections, subjects, teachers: rename / delete / class teacher -------------

def propose_rename_section(db, school, user, role, args):
    _admin_only(role)
    cg = _one_section(db, school.id, args.get("section"))
    fields = {}
    if args.get("grade") is not None and str(args["grade"]).strip() != (cg.grade or ""):
        fields["grade"] = str(args["grade"]).strip()[:60] or None
    if args.get("name") and str(args["name"]).strip() != cg.name:
        fields["name"] = str(args["name"]).strip()[:60]
    if not fields:
        raise ActionError(f"What should {label(cg)} be called?")
    new = label(ClassGroup(grade=fields.get("grade", cg.grade), name=fields.get("name", cg.name)))
    others = [c for c in db.query(ClassGroup).filter(ClassGroup.school_id == school.id, ClassGroup.id != cg.id)
              if base._section_key(c) == base._section_key(ClassGroup(grade=fields.get("grade", cg.grade), name=fields.get("name", cg.name)))]
    if others:
        raise ActionError(f"There's already a section called {new}.")
    return _proposal("section_fields", school, user, {"id": cg.id, "fields": fields},
                     f"Rename {label(cg)}", [f"{label(cg)} becomes {new}"])


def propose_set_class_teacher(db, school, user, role, args):
    _admin_only(role)
    cg = _one_section(db, school.id, args.get("section"))
    if args.get("teacher"):
        t = base._resolve_named(db, school.id, Teacher, "teacher", args["teacher"])
        tid, line = t.id, f"{t.name} becomes class teacher of {label(cg)}"
    else:
        tid, line = None, f"{label(cg)} has no class teacher"
    if tid == cg.class_teacher_id:
        raise ActionError("That's already how it is.")
    return _proposal("section_fields", school, user, {"id": cg.id, "fields": {"class_teacher_id": tid}},
                     f"Class teacher of {label(cg)}", [line])


def _exec_section_fields(db, school, user, data):
    from app.routers import class_groups as cg_r
    from app.schemas.class_group import ClassGroupUpdate
    cg = db.get(ClassGroup, data["id"])
    if not cg or cg.school_id != school.id:
        raise HTTPException(status_code=404, detail="That section isn't there any more.")
    before = {k: getattr(cg, k) for k in data["fields"]}
    cg_r.update_class_group(cg.id, ClassGroupUpdate(**data["fields"]), db, user)
    return _done(f"{label(cg)} is updated.", [], base.undo_token(school, user, "restore_section", id=cg.id, fields=before),
                 {"tab": "entry", "subView": "plan"})


def _undo_section(db, school, user, data):
    from app.routers import class_groups as cg_r
    from app.schemas.class_group import ClassGroupUpdate
    cg_r.update_class_group(data["id"], ClassGroupUpdate(**data["fields"]), db, user)
    return _done("Undone: the section is back as it was.")


def propose_delete_sections(db, school, user, role, args):
    _admin_only(role)
    found, missing = base.resolve_sections(db, school.id, args.get("sections") or [])
    if missing:
        raise ActionError(f"I couldn't find these sections: {', '.join(missing[:8])}.")
    if not found:
        raise ActionError("Which sections should I delete?")
    ids = [c.id for c in found]
    plans = db.query(SubjectRequirement).filter(SubjectRequirement.class_group_id.in_(ids)).count()
    lessons = db.query(TimetableEntry).filter(TimetableEntry.class_group_id.in_(ids)).count()
    changes = [f"Delete {label(c)}" for c in found]
    warnings = ["This can't be undone."]
    if plans:
        warnings.append(f"Their weekly plans go too ({_plural(plans, 'subject')}).")
    if lessons:
        warnings.append(f"Their {_plural(lessons, 'lesson')} in your timetables go too.")
    return _proposal("delete_sections", school, user, {"ids": ids},
                     f"Delete {_plural(len(found), 'section')}", changes, warnings, undoable=False, danger=True)


def propose_delete_subjects(db, school, user, role, args):
    _admin_only(role)
    subs = [base._resolve_named(db, school.id, Subject, "subject", n) for n in (args.get("subjects") or [])]
    if not subs:
        raise ActionError("Which subjects should I delete?")
    ids = list({s.id for s in subs})
    sections = {r.class_group_id for r in db.query(SubjectRequirement).filter(SubjectRequirement.subject_id.in_(ids))}
    options = db.query(ElectiveOption).filter(ElectiveOption.subject_id.in_(ids)).count()
    lessons = db.query(TimetableEntry).filter(TimetableEntry.subject_id.in_(ids)).count()
    warnings = ["This can't be undone."]
    if sections:
        warnings.append(f"It's taken off {_plural(len(sections), 'section')}' weekly plans.")
    if options:
        warnings.append(f"It's taken out of {_plural(options, 'elective choice')}.")
    if lessons:
        warnings.append(f"Its {_plural(lessons, 'lesson')} in your timetables go too.")
    return _proposal("delete_subjects", school, user, {"ids": ids},
                     f"Delete {_plural(len(ids), 'subject')}", [f"Delete {s.name}" for s in subs], warnings,
                     undoable=False, danger=True)


def propose_delete_teachers(db, school, user, role, args):
    _admin_only(role)
    ts = [base._resolve_named(db, school.id, Teacher, "teacher", n) for n in (args.get("teachers") or [])]
    if not ts:
        raise ActionError("Which teachers should I delete?")
    ids = list({t.id for t in ts})
    pinned = db.query(SubjectRequirement).filter(SubjectRequirement.preferred_teacher_id.in_(ids)).count()
    lessons = db.query(TimetableEntry).filter(TimetableEntry.teacher_id.in_(ids)).count()
    ct = db.query(ClassGroup).filter(ClassGroup.class_teacher_id.in_(ids)).count()
    warnings = ["This can't be undone."]
    if pinned:
        warnings.append(f"{_plural(pinned, 'subject')} in the weekly plans had them as the teacher; "
                        "those go back to anyone qualified.")
    if lessons:
        warnings.append(f"Their {_plural(lessons, 'lesson')} stay in the timetable as \"No teacher yet\".")
    if ct:
        warnings.append(f"{_plural(ct, 'section')} lose their class teacher.")
    warnings.append("To give their lessons to someone else instead, ask me to replace the teacher.")
    return _proposal("delete_teachers", school, user, {"ids": ids},
                     f"Delete {_plural(len(ids), 'teacher')}", [f"Delete {t.name}" for t in ts], warnings,
                     undoable=False, danger=True)


def _deleter(model, handler_path, what):
    def run(db, school, user, data):
        import importlib
        mod, fn = handler_path.rsplit(".", 1)
        handler = getattr(importlib.import_module(mod), fn)
        n, failed = 0, []
        for i in data["ids"]:
            obj = db.get(model, i)
            if not obj or obj.school_id != school.id:
                continue
            try:
                handler(i, db, user)
                n += 1
            except HTTPException as e:
                failed.append(f"{getattr(obj, 'name', what)}: {base._detail(e)}")
                db.rollback()
        return _done(f"Deleted {_plural(n, what)}.", failed)
    return run


# --- rules ----------------------------------------------------------------------

def propose_delete_rules(db, school, user, role, args):
    _admin_only(role)
    rules = db.query(Constraint).filter(Constraint.school_id == school.id).order_by(Constraint.id).all()
    by_id = {r.id: r for r in rules}
    picked = []
    for ref in (args.get("rule_ids") or []):
        try:
            r = by_id.get(int(ref))
        except (TypeError, ValueError):
            r = None
        if r is None:
            raise ActionError("I couldn't find one of those rules. Ask me to list your rules first.")
        picked.append(r)
    if not picked:
        raise ActionError("Which rules? I can list them for you.")
    return _proposal("delete_rules", school, user, {"ids": [r.id for r in picked]},
                     f"Delete {_plural(len(picked), 'rule')}", [f"Delete: {(r.description or r.type)[:160]}" for r in picked])


def _exec_delete_rules(db, school, user, data):
    from app.routers import constraints as c_r
    saved, n, failed = [], 0, []
    for i in data["ids"]:
        r = db.get(Constraint, i)
        if not r or r.school_id != school.id:
            continue
        copy = {"type": r.type, "parameters": r.parameters, "is_hard": r.is_hard, "weight": r.weight,
                "description": r.description, "source_text": getattr(r, "source_text", None),
                "parsed_by": getattr(r, "parsed_by", None)}
        try:
            c_r.delete_constraint(i, db, user)
            saved.append(copy)
            n += 1
        except HTTPException as e:
            failed.append(base._detail(e))
            db.rollback()
    return _done(f"Deleted {_plural(n, 'rule')}.", failed,
                 base.undo_token(school, user, "restore_rules", rules=saved) if saved else None, {"tab": "constraints"})


def _undo_rules(db, school, user, data):
    for r in data["rules"]:
        c = Constraint(school_id=school.id, type=r["type"], parameters=r["parameters"], is_hard=r["is_hard"],
                       weight=r["weight"], description=r["description"])
        if hasattr(Constraint, "source_text"):
            c.source_text = r.get("source_text")
        if hasattr(Constraint, "parsed_by"):
            c.parsed_by = r.get("parsed_by")
        db.add(c)
    db.commit()
    return _done(f"Undone: {_plural(len(data['rules']), 'rule')} put back.", [], None, {"tab": "constraints"})


# --- replacing a teacher, moving and locking lessons -----------------------------

def propose_replace_teacher(db, school, user, role, args):
    _admin_only(role)
    old = base._resolve_named(db, school.id, Teacher, "teacher", args.get("from_teacher"))
    new = base._resolve_named(db, school.id, Teacher, "teacher", args.get("to_teacher"))
    if old.id == new.id:
        raise ActionError("Those are the same teacher.")
    only = None
    if args.get("sections"):
        found, missing = base.resolve_sections(db, school.id, args["sections"])
        if missing:
            raise ActionError(f"I couldn't find these sections: {', '.join(missing[:8])}.")
        only = [c.id for c in found]
    q = db.query(SubjectRequirement).join(ClassGroup, ClassGroup.id == SubjectRequirement.class_group_id).filter(
        ClassGroup.school_id == school.id, SubjectRequirement.preferred_teacher_id == old.id)
    if only:
        q = q.filter(SubjectRequirement.class_group_id.in_(only))
    plans = q.count()
    cur = _current(db, school.id)
    lessons = 0
    if cur:
        lq = db.query(TimetableEntry).filter(TimetableEntry.timetable_id == cur.id, TimetableEntry.teacher_id == old.id)
        if only:
            lq = lq.filter(TimetableEntry.class_group_id.in_(only))
        lessons = lq.count()
    if not plans and not lessons:
        raise ActionError(f"{old.name} has nothing to hand over" + (" in those sections." if only else "."))
    scope = " in " + ", ".join(label(c) for c in db.query(ClassGroup).filter(ClassGroup.id.in_(only))) if only else ""
    changes = [f"{new.name} takes {old.name}'s place{scope}"]
    if plans:
        changes.append(f"{_plural(plans, 'subject')} in the weekly plans")
    if lessons:
        changes.append(f"Up to {_plural(lessons, 'lesson')} in the current timetable, wherever {new.name} is free")
    warnings = [f"Lessons where {new.name} is busy stay with {old.name}; I'll say how many."]
    return _proposal("replace_teacher", school, user, {"old": old.id, "new": new.id, "only": only},
                     f"Replace {old.name} with {new.name}", changes, warnings, undoable=False)


def _exec_replace(db, school, user, data):
    from app.routers import timetable_updates as tu
    res = tu.replace_teacher(tu.ReplaceIn(school_id=school.id, from_teacher_id=data["old"], to_teacher_id=data["new"],
                                          class_group_ids=data["only"]), db, user)
    details = []
    if res.get("left"):
        details.append(f"{_plural(res['left'], 'lesson')} stayed with the old teacher (the new one is busy then).")
    return _done(f"Done: {_plural(res.get('plan', 0), 'plan entry')} and {_plural(res.get('swapped', 0), 'lesson')} changed.",
                 details, None, {"tab": "timetable"})


def _lesson_text(db, school_id, tt_id, cg_id, period_id) -> str:
    entries = db.query(TimetableEntry).filter(TimetableEntry.timetable_id == tt_id, TimetableEntry.class_group_id == cg_id,
                                              TimetableEntry.period_id == period_id).all()
    if not entries:
        return "free"
    subjects = _names(db, Subject, school_id)
    return " / ".join(sorted({subjects.get(e.subject_id, "?") for e in entries}))


def propose_move_lesson(db, school, user, role, args):
    _admin_only(role)
    tt = _editable_current(db, school, user)
    cg = _one_section(db, school.id, args.get("section"))
    src = _slot(db, school.id, args.get("from_day"), args.get("from_period"))
    dst = _slot(db, school.id, args.get("to_day"), args.get("to_period"))
    if src.id == dst.id:
        raise ActionError("That's the same period.")
    what = _lesson_text(db, school.id, tt.id, cg.id, src.id)
    if what == "free":
        raise ActionError(f"{label(cg)} has no lesson then.")
    from app.routers import timetables as tt_r
    verdict = tt_r._board(db, tt).judge(cg.id, src.id, dst.id)
    if verdict.status == "blocked":
        raise ActionError(f"That can't be moved there: {verdict.reason}. "
                          "In Timetable, \"Find a way\" can suggest a chain of moves.")
    there = _lesson_text(db, school.id, tt.id, cg.id, dst.id)
    _, numbers = base._lesson_slots(db, school.id)
    def when(p):
        return f"{_DAYS[p.day_of_week]} period {numbers[p.id]}"
    changes = [f"{label(cg)}: {what} moves from {when(src)} to {when(dst)}"]
    if there != "free":
        changes.append(f"{there} moves the other way, to {when(src)}")
    warnings = [verdict.reason] if verdict.status == "warn" and verdict.reason else []
    return _proposal("move_lesson", school, user, {"tt": tt.id, "cg": cg.id, "src": src.id, "dst": dst.id},
                     f"Move a lesson in {label(cg)}", changes, warnings)


def _exec_move(db, school, user, data, back=False):
    from app.routers import timetables as tt_r
    from app.schemas.timetable import SlotMove
    src, dst = (data["dst"], data["src"]) if back else (data["src"], data["dst"])
    out = tt_r.move_slot(data["tt"], SlotMove(class_group_id=data["cg"], from_period_id=src, to_period_id=dst), db, user)
    broken = [v.description for v in (getattr(out, "violations", None) or [])][:3]
    details = [f"The timetable now breaks: {b}" for b in broken]
    if back:
        return _done("Undone: the lesson is back where it was.", details, None, {"tab": "timetable"})
    return _done("Moved." if not broken else "Moved, but a rule is now broken.", details,
                 base.undo_token(school, user, "move_back", **data), {"tab": "timetable"})


def propose_lock_lessons(db, school, user, role, args):
    _admin_only(role)
    tt = _editable_current(db, school, user)
    cg = _one_section(db, school.id, args.get("section"))
    lock = args.get("lock", True) is not False
    slots = []
    for s in (args.get("slots") or [])[:40]:
        slots.append(_slot(db, school.id, s.get("day"), s.get("period")))
    if not slots:
        raise ActionError("Which periods? For example: Monday period 1.")
    _, numbers = base._lesson_slots(db, school.id)
    rows, changes = [], []
    for p in slots:
        entries = db.query(TimetableEntry).filter(TimetableEntry.timetable_id == tt.id, TimetableEntry.class_group_id == cg.id,
                                                  TimetableEntry.period_id == p.id).all()
        if not entries:
            continue
        if all(bool(e.locked) == lock for e in entries):
            continue
        rows.append(p.id)
        changes.append(f"{'Lock' if lock else 'Unlock'} {label(cg)} {_DAYS[p.day_of_week]} period {numbers[p.id]}: "
                       f"{_lesson_text(db, school.id, tt.id, cg.id, p.id)}")
    if not rows:
        raise ActionError("Nothing to change there: no lessons, or already like that.")
    note = ["Locked lessons stay where they are when you generate again."] if lock else []
    return _proposal("lock_lessons", school, user, {"tt": tt.id, "cg": cg.id, "periods": rows, "lock": lock},
                     f"{'Lock' if lock else 'Unlock'} lessons in {label(cg)}", changes, note)


def _exec_lock(db, school, user, data, back=False):
    from app.routers import timetables as tt_r
    from app.schemas.timetable import SlotLock
    lock = (not data["lock"]) if back else data["lock"]
    done, failed = 0, []
    for pid in data["periods"]:
        try:
            tt_r.lock_slot(data["tt"], SlotLock(class_group_id=data["cg"], period_id=pid, locked=lock), db, user)
            done += 1
        except HTTPException as e:
            failed.append(base._detail(e))
            db.rollback()
    if back:
        return _done("Undone.", failed, None, {"tab": "timetable"})
    return _done(f"{'Locked' if lock else 'Unlocked'} {_plural(done, 'lesson')}.", failed,
                 base.undo_token(school, user, "lock_back", **data) if done else None, {"tab": "timetable"})


def propose_update_timetable(db, school, user, role, args):
    _admin_only(role)
    from app.services import adjust
    cur = _current(db, school.id)
    if cur is None:
        raise ActionError("There's no timetable to update yet. Generate one first.")
    if db.query(Timetable).filter(Timetable.school_id == school.id, Timetable.status == "generating").first():
        raise ActionError("A timetable is already being made. Wait for it to finish.")
    left = adjust.plan_changes(db, school.id, cur).get("changes") or []
    if not left:
        raise ActionError("Your timetable already matches your plans; nothing to update.")
    changes = ["Make a new version that keeps every lesson that's still right and fits in the changes"]
    changes += [str(c.get("text") if isinstance(c, dict) else c)[:160] for c in left[:6]]
    return _proposal("update_timetable", school, user, {}, "Update the timetable", changes,
                     ["Your current version stays; the new one becomes a separate version."], undoable=False)


def _exec_update(db, school, user, data):
    from app.routers import timetable_updates as tu
    out = tu.update(school.id, db, user)
    n = getattr(out, "version_number", None)
    return _done(f"Making {'Version ' + str(n) if n else 'a new version'} now. It takes up to a minute.",
                 [], None, {"tab": "timetable"}) | {"watch": {"timetable_id": out.id,
                                                          "label": f"Version {n}" if n else "the new version"}}


# --- versions -------------------------------------------------------------------

def _find_version(db, school_id, ref) -> Timetable:
    rows = db.query(Timetable).filter(Timetable.school_id == school_id).order_by(Timetable.id).all()
    text = str(ref or "").strip().lower()
    digits = "".join(ch for ch in text if ch.isdigit())
    for t in rows:
        if (t.name and t.name.lower() == text) or (digits and t.version_number == int(digits)):
            return t
    if text in ("current", "this one", "the current one"):
        cur = _current(db, school_id)
        if cur:
            return cur
    raise ActionError(f"I couldn't find \"{ref}\". Versions: "
                      + ", ".join(base_label(t) for t in rows[-6:]) if rows else "There are no timetable versions yet.")


def base_label(t: Timetable) -> str:
    return t.name or (f"Version {t.version_number}" if t.version_number else f"Timetable {t.id}")


def propose_version(db, school, user, role, args):
    _admin_only(role)
    action = str(args.get("action") or "").lower()
    t = _find_version(db, school.id, args.get("version"))
    cur = _current(db, school.id)
    if action == "rename":
        name = str(args.get("name") or "").strip()[:80]
        if not name:
            raise ActionError("What should it be called?")
        return _proposal("version_rename", school, user, {"id": t.id, "name": name, "old": t.name},
                         f"Rename {base_label(t)}", [f"{base_label(t)} becomes \"{name}\""])
    if action in ("make_current", "open", "use"):
        if cur and cur.id == t.id:
            raise ActionError(f"{base_label(t)} is already the one in use.")
        return _proposal("version_current", school, user, {"id": t.id, "prev": cur.id if cur else None},
                         f"Use {base_label(t)}", [f"{base_label(t)} becomes the timetable you work from, export and share"])
    if action == "delete":
        warnings = ["This can't be undone."]
        if cur and cur.id == t.id:
            warnings.append("It's the one in use now; the newest other version takes its place.")
        lessons = db.query(TimetableEntry).filter(TimetableEntry.timetable_id == t.id).count()
        return _proposal("version_delete", school, user, {"id": t.id}, f"Delete {base_label(t)}",
                         [f"Delete {base_label(t)} and its {_plural(lessons, 'lesson')}"], warnings,
                         undoable=False, danger=True)
    raise ActionError("Should I rename, use or delete a version?")


def _exec_version(kind):
    def run(db, school, user, data):
        from app.routers import timetables as tt_r
        from app.schemas.timetable import TimetableVersionUpdate
        t = db.get(Timetable, data["id"])
        if not t or t.school_id != school.id:
            raise HTTPException(status_code=404, detail="That version isn't there any more.")
        if kind == "version_rename":
            tt_r.rename_version(t.id, TimetableVersionUpdate(name=data["name"]), db, user)
            return _done("Renamed.", [], base.undo_token(school, user, "version_name", id=t.id, name=data["old"]),
                         {"tab": "timetable"})
        if kind == "version_current":
            tt_r.make_current(t.id, db, user)
            return _done(f"{base_label(t)} is now the one in use.", [],
                         base.undo_token(school, user, "version_back", id=data["prev"]) if data.get("prev") else None,
                         {"tab": "timetable"})
        name = base_label(t)
        tt_r.delete_version(t.id, db, user)
        return _done(f"Deleted {name}.", [], None, {"tab": "timetable"})
    return run


def _undo_version_name(db, school, user, data):
    from app.routers import timetables as tt_r
    from app.schemas.timetable import TimetableVersionUpdate
    tt_r.rename_version(data["id"], TimetableVersionUpdate(name=data["name"] or ""), db, user)
    return _done("Undone: the old name is back.", [], None, {"tab": "timetable"})


def _undo_version_back(db, school, user, data):
    from app.routers import timetables as tt_r
    tt_r.make_current(data["id"], db, user)
    return _done("Undone: the previous version is in use again.", [], None, {"tab": "timetable"})


# --- cover for absent teachers ----------------------------------------------------

def _cover_date(value) -> date:
    today = datetime.now(_TZ).date()
    from app.services.sam_language import DATE_WORDS
    v = " ".join(str(value or "today").strip().lower().split())
    if v in DATE_WORDS:
        return today + timedelta(days=DATE_WORDS[v])
    try:
        return date.fromisoformat(v)
    except ValueError:
        pass
    d = _day(v)
    return today + timedelta(days=(d - today.weekday()) % 7)


def propose_cover(db, school, user, role, args):
    _admin_only(role)
    tt = _current(db, school.id)
    if tt is None:
        raise ActionError("There's no timetable yet, so there are no lessons to cover.")
    day = _cover_date(args.get("date"))
    wd = day.weekday()
    periods, numbers = base._lesson_slots(db, school.id)
    by_id = {p.id: p for p in periods}
    day_periods = {p.id for p in periods if p.day_of_week == wd and p.id in numbers}
    if not day_periods:
        raise ActionError(f"Your school doesn't run on {_DAYS[wd]} ({day.isoformat()}).")
    teachers = db.query(Teacher).filter(Teacher.school_id == school.id).all()
    t_by_id = {t.id: t for t in teachers}
    absences, away = [], {}
    for a in (args.get("absent") or [])[:20]:
        t = base._resolve_named(db, school.id, Teacher, "teacher", a.get("teacher"))
        if a.get("from_period") or a.get("to_period"):
            lo, hi = int(a.get("from_period") or 1), int(a.get("to_period") or 99)
            ids = sorted(pid for pid in day_periods if lo <= numbers[pid] <= hi)
        else:
            ids = None
        absences.append({"teacher_id": t.id, "period_ids": ids})
        away[t.id] = None if ids is None else set(ids)
    if not absences:
        raise ActionError("Who is absent, and on which day?")

    def is_away(tid, pid):
        return tid in away and (away[tid] is None or pid in away[tid])

    entries = db.query(TimetableEntry).filter(TimetableEntry.timetable_id == tt.id).all()
    load = {}
    for e in entries:
        if e.teacher_id:
            load[e.teacher_id] = load.get(e.teacher_id, 0) + 1
    busy = {}
    for e in entries:
        if e.teacher_id and e.period_id in day_periods:
            busy.setdefault(e.period_id, set()).add(e.teacher_id)
    # Cover already saved for this date counts as busy too.
    saved = db.query(SubstitutionLog).filter(SubstitutionLog.school_id == school.id, SubstitutionLog.date == day).all()
    for log in saved:
        for c in log.changes or []:
            if c.get("substituting_teacher_id"):
                busy.setdefault(c["period_id"], set()).add(c["substituting_teacher_id"])
    picks = {}
    for p in (args.get("picks") or [])[:40]:
        pid = _slot(db, school.id, wd, p.get("period")).id
        picks[pid] = base._resolve_named(db, school.id, Teacher, "teacher", p.get("teacher")).id

    todo = sorted((e for e in entries if e.teacher_id in away and e.period_id in day_periods and is_away(e.teacher_id, e.period_id)),
                  key=lambda e: (numbers[e.period_id], e.class_group_id))
    if not todo:
        raise ActionError(f"No lessons to cover: they have no lessons then on {_DAYS[wd]}.")
    sections = {c.id: c for c in db.query(ClassGroup).filter(ClassGroup.school_id == school.id)}
    subjects = _names(db, Subject, school.id)
    today_count = {}
    for e in entries:
        if e.teacher_id and e.period_id in day_periods:
            today_count[e.teacher_id] = today_count.get(e.teacher_id, 0) + 1
    rows, changes, warnings, taken = [], [], [], {}
    for e in todo:
        pid = e.period_id
        used = busy.get(pid, set()) | taken.get(pid, set())

        def free(t):
            return (t.id not in used and not is_away(t.id, pid) and pid not in (t.unavailable_period_ids or []))
        chosen = None
        if pid in picks:
            t = t_by_id[picks[pid]]
            if not free(t):
                warnings.append(f"{t.name} isn't free in period {numbers[pid]}; picked someone else.")
            else:
                chosen = t
        if chosen is None:
            cands = [t for t in teachers if free(t)]
            cands.sort(key=lambda t: (e.subject_id not in (t.qualified_subject_ids or []), load.get(t.id, 0), t.name))
            chosen = cands[0] if cands else None
        if chosen:
            taken.setdefault(pid, set()).add(chosen.id)
        cg = sections.get(e.class_group_id)
        who = t_by_id[e.teacher_id].name
        if chosen:
            fit = "teaches it" if e.subject_id in (chosen.qualified_subject_ids or []) else "free then"
            line = (f"P{numbers[pid]} {label(cg) if cg else ''} {subjects.get(e.subject_id, '')} ({who}) → "
                    f"{chosen.name} ({fit}, {_plural(today_count.get(chosen.id, 0), 'period')} that day)")
        else:
            line = f"P{numbers[pid]} {label(cg) if cg else ''} {subjects.get(e.subject_id, '')} ({who}) → nobody free"
        changes.append(" ".join(line.split()))
        rows.append({"period_id": pid, "absent_teacher_id": e.teacher_id,
                     "substituting_teacher_id": chosen.id if chosen else None,
                     "class_group_id": e.class_group_id, "subject_id": e.subject_id})
    if any(r["substituting_teacher_id"] is None for r in rows):
        warnings.append("Some lessons have nobody free. They're saved as \"not covered\".")
    warnings.append("Not emailed. To tell the teachers, use Send to teachers in Substitutions.")
    names = ", ".join(t_by_id[a["teacher_id"]].name for a in absences)
    return _proposal("cover", school, user, {"date": day.isoformat(), "absences": absences, "changes": rows},
                     f"Cover for {names}, {_DAYS[wd]} {day.strftime('%d %b')}", changes, warnings)


def _cover_log(db, school_id, day: date):
    return (db.query(SubstitutionLog)
            .filter(SubstitutionLog.school_id == school_id, SubstitutionLog.date == day, SubstitutionLog.category.is_(None))
            .order_by(SubstitutionLog.id.desc()).first())


def _exec_cover(db, school, user, data):
    from app.routers import substitutions as sub_r
    from app.schemas.substitutions import SubstitutionLogCreate
    day = date.fromisoformat(data["date"])
    log = _cover_log(db, school.id, day)
    before = {"absences": list(log.absences or []), "changes": [
        {k: c.get(k) for k in ("period_id", "absent_teacher_id", "substituting_teacher_id", "class_group_id", "subject_id")}
        for c in (log.changes or [])]} if log else None
    mine = {a["teacher_id"] for a in data["absences"]}
    absences = [a for a in (before or {}).get("absences", []) if a.get("teacher_id") not in mine] + data["absences"]
    key = lambda c: (c["period_id"], c["absent_teacher_id"], c["class_group_id"])  # noqa: E731
    new_keys = {key(c) for c in data["changes"]}
    changes = [c for c in (before or {}).get("changes", []) if key(c) not in new_keys] + data["changes"]
    sub_r.create_substitution(school.id, SubstitutionLogCreate(date=day, category=None, absences=absences,
                                                               changes=changes), db, user)
    covered = sum(1 for c in data["changes"] if c["substituting_teacher_id"])
    return _done(f"Cover saved: {covered} of {_plural(len(data['changes']), 'lesson')} covered.",
                 ["Open Substitutions to print it or send it to the teachers."],
                 base.undo_token(school, user, "cover_back", date=data["date"], before=before),
                 {"tab": "timetable"})


def _undo_cover(db, school, user, data):
    from app.routers import substitutions as sub_r
    from app.schemas.substitutions import SubstitutionLogCreate
    day = date.fromisoformat(data["date"])
    if data.get("before"):
        sub_r.create_substitution(school.id, SubstitutionLogCreate(date=day, category=None, **data["before"]), db, user)
    else:
        log = _cover_log(db, school.id, day)
        if log:
            db.delete(log)
            db.commit()
    return _done("Undone: the cover for that day is back as it was.")


# --- registration -------------------------------------------------------------------

_SECTIONS_ARG = base._SECTIONS_ARG
_SLOT = {"type": "object", "properties": {"day": {"type": "string"}, "period": {"type": "integer"}}, "required": ["day", "period"]}

base.BUILDERS.update({
    "propose_rename_section": propose_rename_section,
    "propose_set_class_teacher": propose_set_class_teacher,
    "propose_delete_sections": propose_delete_sections,
    "propose_delete_subjects": propose_delete_subjects,
    "propose_delete_teachers": propose_delete_teachers,
    "propose_delete_rules": propose_delete_rules,
    "propose_replace_teacher": propose_replace_teacher,
    "propose_move_lesson": propose_move_lesson,
    "propose_lock_lessons": propose_lock_lessons,
    "propose_update_timetable": propose_update_timetable,
    "propose_version": propose_version,
    "propose_cover": propose_cover,
})

base.TOOL_SPECS.update({
    "propose_rename_section": ("Rename a section (its grade and/or its name).", {
        "section": {"type": "string"}, "grade": {"type": "string"}, "name": {"type": "string"}}, ["section"]),
    "propose_set_class_teacher": ("Set (or clear, with no teacher) a section's class teacher.", {
        "section": {"type": "string"}, "teacher": {"type": "string"}}, ["section"]),
    "propose_delete_sections": ("Delete sections, with their plans and lessons. Can't be undone.", {
        "sections": _SECTIONS_ARG}, ["sections"]),
    "propose_delete_subjects": ("Delete subjects, everywhere they're used. Can't be undone.", {
        "subjects": {"type": "array", "items": {"type": "string"}}}, ["subjects"]),
    "propose_delete_teachers": ("Delete teachers. Their lessons stay as 'No teacher yet'. Can't be undone; "
                                "suggest replacing the teacher instead when someone takes over.", {
        "teachers": {"type": "array", "items": {"type": "string"}}}, ["teachers"]),
    "propose_delete_rules": ("Delete rules by their id from list_rules (list them first to get ids).", {
        "rule_ids": {"type": "array", "items": {"type": "integer"}}}, ["rule_ids"]),
    "propose_replace_teacher": ("Give one teacher's subjects and lessons to another, everywhere or in some sections.", {
        "from_teacher": {"type": "string"}, "to_teacher": {"type": "string"}, "sections": _SECTIONS_ARG},
        ["from_teacher", "to_teacher"]),
    "propose_move_lesson": ("Move (or swap) one lesson of a section in the current timetable to another period.", {
        "section": {"type": "string"}, "from_day": {"type": "string"}, "from_period": {"type": "integer"},
        "to_day": {"type": "string"}, "to_period": {"type": "integer"}},
        ["section", "from_day", "from_period", "to_day", "to_period"]),
    "propose_lock_lessons": ("Lock lessons so they stay put when generating again (lock=false to unlock).", {
        "section": {"type": "string"}, "slots": {"type": "array", "items": _SLOT}, "lock": {"type": "boolean"}},
        ["section", "slots"]),
    "propose_update_timetable": ("After plan changes, make a new version that keeps every lesson still right.", {}, []),
    "propose_version": ("Rename a timetable version, make it the one in use, or delete it.", {
        "action": {"type": "string", "enum": ["rename", "make_current", "delete"]},
        "version": {"type": "string", "description": "e.g. 'Version 3', '3', its name, or 'current'"},
        "name": {"type": "string"}}, ["action", "version"]),
    "propose_cover": ("Arrange cover for absent teachers on a day: finds each of their lessons and suggests a free "
                      "teacher (one who teaches the subject first, then the lightest-loaded). Saves the cover; "
                      "doesn't email anyone.", {
        "date": {"type": "string", "description": "'today', 'tomorrow', a weekday, or YYYY-MM-DD"},
        "absent": {"type": "array", "items": {"type": "object", "properties": {
            "teacher": {"type": "string"}, "from_period": {"type": "integer"},
            "to_period": {"type": "integer", "description": "leave both out for the whole day"}}, "required": ["teacher"]}},
        "picks": {"type": "array", "items": {"type": "object", "properties": {
            "period": {"type": "integer"}, "teacher": {"type": "string"}}},
            "description": "only when they named who should cover a period"}}, ["absent"]),
})

base.EXTRA_EXECUTE.update({
    "section_fields": _exec_section_fields,
    "delete_sections": _deleter(ClassGroup, "app.routers.class_groups.delete_class_group", "section"),
    "delete_subjects": _deleter(Subject, "app.routers.subjects.delete_subject", "subject"),
    "delete_teachers": _deleter(Teacher, "app.routers.teachers.delete_teacher", "teacher"),
    "delete_rules": _exec_delete_rules,
    "replace_teacher": _exec_replace,
    "move_lesson": _exec_move,
    "lock_lessons": _exec_lock,
    "update_timetable": _exec_update,
    "version_rename": _exec_version("version_rename"),
    "version_current": _exec_version("version_current"),
    "version_delete": _exec_version("version_delete"),
    "cover": _exec_cover,
})

base.EXTRA_UNDO.update({
    "restore_section": _undo_section,
    "restore_rules": _undo_rules,
    "move_back": lambda db, school, user, data: _exec_move(db, school, user, data, back=True),
    "lock_back": lambda db, school, user, data: _exec_lock(db, school, user, data, back=True),
    "version_name": _undo_version_name,
    "version_back": _undo_version_back,
    "cover_back": _undo_cover,
})
