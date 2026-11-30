"""
Things Sam can do for an admin, always in two steps: propose, then confirm.

Sam calls a `propose_*` tool. The builder here works out exactly what would
change - resolving names ("8A", "Grade 8", "Priya") against the school,
checking what can't be done, and listing it in plain words - and changes
nothing. The proposal comes back to the browser as a card with Confirm and
Cancel, carrying a signed token (a JWT with its own audience, valid 15
minutes, bound to the school and the user). Nothing is stored server-side.

Confirm sends the token back; it is checked (signature, school, user, still
an admin) and the change is made through the same handlers the app's own
screens use (app/routers/*), so every rule, plan limit and validation that
applies to a click applies here too. Where a change can be put back, the
result carries an undo token of the same kind.

First batch: add sections, set the week, add / change subjects and
teachers, when a teacher isn't available, periods and teachers in the
weekly plans, copying a plan, adding rules, and generating.
"""
from __future__ import annotations

import difflib
import re
import uuid
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.school import (
    ClassGroup, Constraint, ElectiveBlock, Period, School, Subject, SubjectRequirement,
    Teacher, Timetable,
)
from app.models.user import User
from app.services import aliases as _aliases
from app.services import sam_language as _lang
from app.services.timetable_structure import lesson_numbers

AUDIENCE = "sam-action"
PROPOSAL_MINUTES = 15
UNDO_MINUTES = 60
MAX_ITEMS = 100

_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_ROMAN = {"i": "1", "ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7", "viii": "8",
          "ix": "9", "x": "10", "xi": "11", "xii": "12"}
_GRADE_WORDS = {"grade", "class", "std", "standard", "year", "section", "sec", "gr", "cl"}


class ActionError(Exception):
    """Something Sam should tell the user instead of proposing."""


# --- tokens -----------------------------------------------------------------

def _sign(kind: str, school_id: int, user_id: int, data: dict, minutes: int,
          title: str | None = None, summary: list[str] | None = None) -> str:
    """`jti` makes every proposal and undo usable once (see sam_audit.claim);
    `t` / `c` are what the card said, kept for the action log."""
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {"aud": AUDIENCE, "kind": kind, "sid": school_id, "uid": user_id, "data": data,
         "jti": uuid.uuid4().hex, "t": (title or "")[:200], "c": [str(x)[:200] for x in (summary or [])[:10]],
         "iat": now, "exp": now + timedelta(minutes=minutes)},
        settings.jwt_secret, algorithm=settings.jwt_algorithm,
    )


def read_token(token: str, school_id: int, user_id: int, with_claims: bool = False):
    try:
        claims = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm], audience=AUDIENCE)
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=410, detail="That was a while ago. Ask Sam again and confirm the new one.") from None
    except jwt.PyJWTError:
        raise HTTPException(status_code=400, detail="That confirmation isn't valid. Ask Sam again.") from None
    if claims.get("sid") != school_id or claims.get("uid") != user_id:
        raise HTTPException(status_code=403, detail="That confirmation was made for someone else.")
    if with_claims:
        return claims["kind"], claims.get("data") or {}, claims
    return claims["kind"], claims.get("data") or {}


def _proposal(kind: str, school: School, user: User, data: dict, title: str, changes: list[str],
              warnings: list[str] | None = None, undoable: bool = True, danger: bool = False) -> dict:
    """`danger`: deletes and the like - the card's button says so in red, and
    says it can't be undone."""
    return {
        "token": _sign(kind, school.id, user.id, data, PROPOSAL_MINUTES, title, changes),
        "kind": kind, "title": title, "changes": changes[:60],
        "more": max(0, len(changes) - 60), "warnings": (warnings or [])[:20], "undoable": undoable,
        "danger": danger,
    }


# Later batches register their own executors and undo steps here
# (app/services/sam_actions_more.py).
EXTRA_EXECUTE: dict = {}
EXTRA_UNDO: dict = {}


# --- finding things by the names people use ----------------------------------

def _tokens(text: str) -> list[str]:
    out = []
    for t in re.findall(r"[a-z]+|\d+", (text or "").lower()):
        if t in _GRADE_WORDS:
            continue
        if t in _ROMAN:
            out.append(_ROMAN[t])
        elif len(t) > 1 and t[:-1] in _ROMAN and t[-1].isalpha():
            out += [_ROMAN[t[:-1]], t[-1]]
        else:
            out.append(t)
    return out


def _grade_key(grade: str | None) -> str:
    return "".join(_tokens(grade or ""))


def _section_key(cg: ClassGroup) -> str:
    return "".join(_tokens(f"{cg.grade or ''} {cg.name}"))


def label(cg: ClassGroup) -> str:
    return f"{cg.grade} {cg.name}" if cg.grade else cg.name


def resolve_sections(db: Session, school_id: int, specs: list[str]) -> tuple[list[ClassGroup], list[str]]:
    """Sections named by label ("8A", "Grade 8 A", "VIII-A") or a whole grade
    ("Grade 8"), or "all". Returns (sections in school order, names not found)."""
    sections = db.query(ClassGroup).filter(ClassGroup.school_id == school_id).order_by(ClassGroup.id).all()
    found: dict[int, ClassGroup] = {}
    missing = []
    for spec in specs:
        if str(spec).strip().lower() in ("all", "every section", "all sections", "everyone"):
            found.update({c.id: c for c in sections})
            continue
        key = "".join(_tokens(str(spec)))
        if not key:
            missing.append(str(spec))
            continue
        exact = [c for c in sections if _section_key(c) == key]
        grade = [c for c in sections if _grade_key(c.grade) == key]
        hits = exact or grade
        if not hits:
            missing.append(str(spec))
        found.update({c.id: c for c in hits})
    return [c for c in sections if c.id in found], missing


def _resolve_named(db: Session, school_id: int, model, kind: str, name: str):
    """One subject or teacher by name: exact, a confirmed short form, then a
    single close spelling. Raises ActionError with suggestions otherwise."""
    rows = db.query(model).filter(model.school_id == school_id).all()
    if kind == "teacher":
        name = _lang.strip_honorifics(str(name or ""))
    q = " ".join(str(name or "").split()).lower()
    if not q:
        raise ActionError(f"Which {kind}?")
    by_name = {r.name.lower(): r for r in rows}
    if q in by_name:
        return by_name[q]
    meant = _aliases.meaning_of(_aliases.lookup(db, school_id, kind), name)
    if meant and meant.lower() in by_name:
        return by_name[meant.lower()]
    starts = [r for r in rows if r.name.lower().startswith(q) or q in r.name.lower().split()]
    if len(starts) == 1:
        return starts[0]
    close = difflib.get_close_matches(q, list(by_name), n=3, cutoff=0.8)
    if len(close) == 1:
        return by_name[close[0]]
    options = [r.name for r in starts] or [by_name[c].name for c in close]
    if options:
        raise ActionError(f"Which {kind} do you mean: {', '.join(options[:5])}?")
    raise ActionError(f"There's no {kind} called \"{name}\" yet.")


def _day(value) -> int:
    v = str(value).strip().lower()
    if v.isdigit() and 0 <= int(v) <= 6:
        return int(v)
    if v in _lang.DAY_WORDS:
        return _lang.DAY_WORDS[v]
    for i, d in enumerate(_DAYS):
        if d.lower().startswith(v[:3]) and len(v) >= 2:
            return i
    raise ActionError(f"\"{value}\" isn't a day of the week.")


def _days_text(days) -> str:
    return ", ".join(_DAYS[d][:3] for d in sorted(days))


def _lesson_slots(db: Session, school_id: int) -> tuple[list[Period], dict[int, int]]:
    periods = db.query(Period).filter(Period.school_id == school_id).all()
    return periods, lesson_numbers(periods)


def _week_length(db: Session, school_id: int) -> int:
    return sum(1 for p in db.query(Period).filter(Period.school_id == school_id).all() if (p.kind or "lesson") == "lesson")


def _plan_total(db: Session, cg_id: int) -> int:
    reqs = db.query(SubjectRequirement).filter(SubjectRequirement.class_group_id == cg_id).all()
    blocks = db.query(ElectiveBlock).filter(ElectiveBlock.class_group_id == cg_id).all()
    return sum(r.periods_per_week or 0 for r in reqs) + sum(b.periods_per_week or 0 for b in blocks)


def _elective_subjects(db: Session, cg_id: int) -> set[int]:
    from app.services.elective_sections import blocks_for_sections
    return {o.subject_id for b in blocks_for_sections(db, [cg_id]) for o in b.options}


def _admin_only(role: str) -> None:
    if role not in ("owner", "admin"):
        raise ActionError("Only a school admin can make changes. You can ask one of your admins to do this.")


# --- builders: work out the change, change nothing ---------------------------

def propose_add_sections(db, school, user, role, args):
    _admin_only(role)
    wanted = args.get("sections") or []
    if not isinstance(wanted, list) or not wanted:
        raise ActionError("Which sections should I add? For example: Grade 6 with sections A and B.")
    existing = {_section_key(c) for c in db.query(ClassGroup).filter(ClassGroup.school_id == school.id)}
    new, skipped, seen = [], [], set()
    for item in wanted[: MAX_ITEMS * 2]:
        grade = str((item or {}).get("grade") or "").strip()[:60] or None
        name = str((item or {}).get("name") or "").strip()[:60]
        if not name:
            continue
        probe = ClassGroup(grade=grade, name=name)
        key = _section_key(probe)
        if key in existing or key in seen:
            skipped.append(label(probe))
            continue
        seen.add(key)
        new.append({"grade": grade, "name": name})
    if not new:
        raise ActionError("Those sections are already there." if skipped else "Which sections should I add?")
    if len(new) > MAX_ITEMS:
        raise ActionError(f"That's {len(new)} sections. Add up to {MAX_ITEMS} at a time.")
    from app.services import plans
    warnings = []
    if settings.plan_limits_enabled:
        left = plans.sections_remaining(db, school)
        if left is not None and len(new) > left:
            raise ActionError(plans.sections_limit_message(school))
    if skipped:
        warnings.append(f"Already there, so left out: {', '.join(skipped[:10])}")
    names = [label(ClassGroup(grade=n["grade"], name=n["name"])) for n in new]
    return _proposal("add_sections", school, user, {"sections": new},
                     f"Add {len(new)} section{'s' if len(new) != 1 else ''}", [f"Add {n}" for n in names], warnings)


def _dry_run_week(school_id: int, cfg) -> dict:
    """What saving this week would do, worked out on a separate session that
    is rolled back."""
    from app.core.database import SessionLocal
    from app.services.timetable_structure import apply
    s = SessionLocal()
    try:
        s.commit = s.flush  # apply() ends with a commit; here it must not stick
        return apply(s, school_id, cfg).model_dump()
    finally:
        s.rollback()
        s.close()


def propose_set_week(db, school, user, role, args):
    _admin_only(role)
    from app.schemas.timetable_structure import BreakSlot, TimetableStructure
    from app.services.timetable_structure import StructureError, infer
    current, _ = infer(db, school.id)
    days = sorted({_day(d) for d in (args.get("days") or [])}) or (current.days if current else None)
    ppd = args.get("periods_per_day") or (current.periods_per_day if current else None)
    if not days or not ppd:
        raise ActionError("Which days does the school run, and how many periods a day?")
    try:
        ppd = int(ppd)
    except (TypeError, ValueError):
        raise ActionError("How many periods a day?") from None
    if not 1 <= ppd <= 16:
        raise ActionError("A day can have 1 to 16 periods.")
    if "breaks" in args and args["breaks"] is not None:
        breaks = []
        for b in args["breaks"]:
            after = int((b or {}).get("after", 0) or 0)
            if not 1 <= after < ppd:
                raise ActionError(f"A break after period {after} doesn't fit a {ppd}-period day.")
            breaks.append(BreakSlot(after=after, label=str(b.get("label") or "Break")[:40]))
    else:
        breaks = list(current.breaks) if current else []
    short = {}
    for d, n in (args.get("short_days") or {}).items():
        short[_day(d)] = int(n)
    if not short and current and "short_days" not in args:
        short = dict(current.short_days)
    cfg = TimetableStructure(
        days=days, periods_per_day=ppd, short_days=short, breaks=sorted(breaks, key=lambda b: b.after),
        class_teacher_period=current.class_teacher_period if current else TimetableStructure.model_fields["class_teacher_period"].default,
        zero_period=current.zero_period if current else TimetableStructure.model_fields["zero_period"].default,
    )
    try:
        report = _dry_run_week(school.id, cfg)
    except StructureError as e:
        raise ActionError(str(e)) from None
    if not report.get("changed"):
        raise ActionError("That's already how your week is set up.")
    changes = [f"Days: {_days_text(days)}", f"{ppd} periods a day"]
    for d, n in sorted(short.items()):
        changes.append(f"{_DAYS[d]}: {n} periods")
    changes.append("Breaks: " + (", ".join(f"{b.label} after period {b.after}" for b in cfg.breaks) or "none"))
    warnings = []
    if report.get("timetable_entries_removed"):
        warnings.append(f"{report['timetable_entries_removed']} lessons in your timetable are in periods that "
                        "would go. Generate again afterwards.")
    elif report.get("timetable_outdated"):
        warnings.append("Your timetable was made for the old week. Generate again afterwards.")
    warnings += [f"{u}" for u in report.get("unavailability_removed", [])[:5]]
    warnings += [f"This rule names a period the week won't have: {r}" for r in report.get("rules_out_of_range", [])[:5]]
    return _proposal("set_week", school, user, {"structure": cfg.model_dump()}, "Set your school week",
                     changes, warnings, undoable=False)


def propose_add_subjects(db, school, user, role, args):
    _admin_only(role)
    items = args.get("subjects") or []
    have = {s.name.lower() for s in db.query(Subject).filter(Subject.school_id == school.id)}
    new, skipped, seen = [], [], set()
    for it in items[: MAX_ITEMS * 2]:
        it = it if isinstance(it, dict) else {"name": it}
        name = " ".join(str(it.get("name") or "").split())[:100]
        if not name:
            continue
        if name.lower() in have or name.lower() in seen:
            skipped.append(name)
            continue
        seen.add(name.lower())
        batches = it.get("batches")
        batches = int(batches) if batches and int(batches) >= 2 else None
        new.append({"name": name, "lab": bool(it.get("needs_lab")), "batches": batches})
    if not new:
        raise ActionError("Those subjects are already there." if skipped else "Which subjects should I add?")
    if len(new) > MAX_ITEMS:
        raise ActionError(f"Add up to {MAX_ITEMS} subjects at a time.")
    changes = [f"Add {n['name']}" + (" (needs a lab)" if n["lab"] else "")
               + (f", split into {n['batches']} batches" if n["batches"] else "") for n in new]
    warnings = [f"Already there, so left out: {', '.join(skipped[:10])}"] if skipped else []
    return _proposal("add_subjects", school, user, {"subjects": new},
                     f"Add {len(new)} subject{'s' if len(new) != 1 else ''}", changes, warnings)


def propose_change_subject(db, school, user, role, args):
    _admin_only(role)
    subj = _resolve_named(db, school.id, Subject, "subject", args.get("subject"))
    fields, changes = {}, []
    new_name = " ".join(str(args.get("rename_to") or "").split())[:100]
    if new_name and new_name != subj.name:
        clash = db.query(Subject).filter(Subject.school_id == school.id, Subject.id != subj.id).all()
        if any(s.name.lower() == new_name.lower() for s in clash):
            raise ActionError(f"There's already a subject called {new_name}.")
        fields["name"] = new_name
        changes.append(f"Rename {subj.name} to {new_name}")
    if "needs_lab" in args and args["needs_lab"] is not None:
        room = "lab" if args["needs_lab"] else None
        if room != subj.required_room_type:
            fields["required_room_type"] = room
            changes.append(f"{subj.name}: {'needs a lab' if room else 'any room'}")
    if "batches" in args and args["batches"] is not None:
        b = int(args["batches"])
        b = b if b >= 2 else None
        if b != subj.lab_batch_count:
            fields["lab_batch_count"] = b
            changes.append(f"{subj.name}: " + (f"split into {b} batches at the same time" if b else "not split into batches"))
    if not fields:
        raise ActionError(f"What should change about {subj.name}?")
    return _proposal("change_subject", school, user, {"id": subj.id, "fields": fields}, f"Change {subj.name}", changes)


def _subject_ids(db, school_id, names) -> list[int]:
    out = []
    for n in names or []:
        out.append(_resolve_named(db, school_id, Subject, "subject", n).id)
    return out


def propose_add_teachers(db, school, user, role, args):
    _admin_only(role)
    items = args.get("teachers") or []
    have = {t.name.lower() for t in db.query(Teacher).filter(Teacher.school_id == school.id)}
    subjects = {s.id: s.name for s in db.query(Subject).filter(Subject.school_id == school.id)}
    new, skipped, unknown, seen = [], [], [], set()
    for it in items[: MAX_ITEMS * 2]:
        it = it if isinstance(it, dict) else {"name": it}
        name = " ".join(str(it.get("name") or "").split())[:100]
        if not name:
            continue
        if name.lower() in have or name.lower() in seen:
            skipped.append(name)
            continue
        seen.add(name.lower())
        ids = []
        for s in it.get("subjects") or []:
            try:
                ids.append(_resolve_named(db, school.id, Subject, "subject", s).id)
            except ActionError:
                unknown.append(str(s))
        mx = it.get("max_periods_per_week")
        new.append({"name": name, "subject_ids": sorted(set(ids)),
                    "grades": [str(g)[:30] for g in (it.get("grades") or [])][:20],
                    "max": int(mx) if mx else None})
    if unknown:
        raise ActionError(f"These subjects aren't in Rivelle yet: {', '.join(sorted(set(unknown))[:10])}. "
                          "Add them first (I can do that), then the teachers.")
    if not new:
        raise ActionError("Those teachers are already there." if skipped else "Which teachers should I add?")
    if len(new) > MAX_ITEMS:
        raise ActionError(f"Add up to {MAX_ITEMS} teachers at a time.")
    changes = []
    for n in new:
        bits = [", ".join(subjects[i] for i in n["subject_ids"])] if n["subject_ids"] else []
        if n["grades"]:
            bits.append("grades " + ", ".join(n["grades"]))
        if n["max"]:
            bits.append(f"at most {n['max']} periods a week")
        changes.append(f"Add {n['name']}" + (f": {'; '.join(bits)}" if bits else ""))
    warnings = [f"Already there, so left out: {', '.join(skipped[:10])}"] if skipped else []
    return _proposal("add_teachers", school, user, {"teachers": new},
                     f"Add {len(new)} teacher{'s' if len(new) != 1 else ''}", changes, warnings)


def propose_change_teacher(db, school, user, role, args):
    _admin_only(role)
    t = _resolve_named(db, school.id, Teacher, "teacher", args.get("teacher"))
    subjects = {s.id: s.name for s in db.query(Subject).filter(Subject.school_id == school.id)}
    fields, changes = {}, []
    new_name = " ".join(str(args.get("rename_to") or "").split())[:100]
    if new_name and new_name != t.name:
        fields["name"] = new_name
        changes.append(f"Rename {t.name} to {new_name}")
    cur = list(t.qualified_subject_ids or [])
    add = _subject_ids(db, school.id, args.get("add_subjects"))
    remove = set(_subject_ids(db, school.id, args.get("remove_subjects")))
    nxt = [i for i in cur if i not in remove] + [i for i in add if i not in cur]
    if nxt != cur:
        fields["qualified_subject_ids"] = nxt
        if [i for i in add if i not in cur]:
            changes.append(f"{t.name} also teaches {', '.join(subjects[i] for i in add if i not in cur)}")
        if remove & set(cur):
            changes.append(f"{t.name} no longer teaches {', '.join(subjects[i] for i in remove if i in cur)}")
    if args.get("grades") is not None:
        g = [str(x)[:30] for x in args["grades"]][:20]
        if g != list(t.qualified_grades or []):
            fields["qualified_grades"] = g
            changes.append(f"{t.name} teaches " + (f"grades {', '.join(g)}" if g else "every grade"))
    if args.get("max_periods_per_week") is not None:
        m = int(args["max_periods_per_week"]) or None
        if m != t.max_periods_per_week:
            fields["max_periods_per_week"] = m
            changes.append(f"{t.name}: " + (f"at most {m} periods a week" if m else "no weekly limit"))
    if not fields:
        raise ActionError(f"What should change about {t.name}?")
    return _proposal("change_teacher", school, user, {"id": t.id, "fields": fields}, f"Change {t.name}", changes)


def propose_teacher_unavailable(db, school, user, role, args):
    _admin_only(role)
    t = _resolve_named(db, school.id, Teacher, "teacher", args.get("teacher"))
    periods, numbers = _lesson_slots(db, school.id)
    if not numbers:
        raise ActionError("Set your school week first, so there are periods to mark.")
    picked, lines = set(), []
    for slot in (args.get("times") or [])[:30]:
        d = _day(slot.get("day"))
        on_day = sorted((p for p in periods if p.day_of_week == d and p.id in numbers), key=lambda p: numbers[p.id])
        if not on_day:
            raise ActionError(f"Your school doesn't run on {_DAYS[d]}.")
        lo = int(slot.get("from_period") or 1)
        hi = int(slot.get("to_period") or numbers[on_day[-1].id])
        chosen = [p for p in on_day if lo <= numbers[p.id] <= hi]
        if not chosen:
            raise ActionError(f"{_DAYS[d]} has periods 1 to {numbers[on_day[-1].id]}.")
        picked |= {p.id for p in chosen}
        whole = lo <= 1 and hi >= numbers[on_day[-1].id]
        lines.append(f"{_DAYS[d]}: " + ("the whole day" if whole else (f"period {lo}" if lo == hi else f"periods {lo} to {hi}")))
    if not picked:
        raise ActionError(f"When isn't {t.name} available? For example: Friday, periods 5 to 8.")
    replace = bool(args.get("replace_existing"))
    cur = set(t.unavailable_period_ids or [])
    nxt = sorted(picked if replace else cur | picked)
    if set(nxt) == cur:
        raise ActionError(f"{t.name} is already marked as not available then.")
    changes = [f"{t.name} not available: {l}" for l in lines]
    if replace and cur - picked:
        changes.append(f"Other times {t.name} was marked unavailable are cleared")
    return _proposal("teacher_unavailable", school, user, {"id": t.id, "periods": nxt},
                     f"When {t.name} isn't available", changes)


def _plan_change(db, school, user, args, need_periods: bool):
    subj = _resolve_named(db, school.id, Subject, "subject", args.get("subject"))
    sections, missing = resolve_sections(db, school.id, args.get("sections") or [])
    if missing:
        raise ActionError(f"I couldn't find these sections: {', '.join(missing[:8])}.")
    if not sections:
        raise ActionError("Which sections? You can say a grade, like Grade 8, or sections like 8A, 8B.")
    if len(sections) > 200:
        raise ActionError("That's too many sections at once.")
    teacher = _resolve_named(db, school.id, Teacher, "teacher", args["teacher"]) if args.get("teacher") else None
    periods = args.get("periods_per_week")
    if need_periods:
        try:
            periods = int(periods)
        except (TypeError, ValueError):
            raise ActionError(f"How many periods a week of {subj.name}?") from None
        if not 0 < periods <= 40:
            raise ActionError("Periods a week should be between 1 and 40.")
    week = _week_length(db, school.id)
    rows, changes, warnings, skipped = [], [], [], []
    for cg in sections:
        if subj.id in _elective_subjects(db, cg.id):
            skipped.append(f"{label(cg)} (it's a choice in an elective block there)")
            continue
        req = db.query(SubjectRequirement).filter(
            SubjectRequirement.class_group_id == cg.id, SubjectRequirement.subject_id == subj.id).first()
        if not need_periods and req is None:
            skipped.append(f"{label(cg)} (no {subj.name} in its plan yet)")
            continue
        new_p = periods if need_periods else req.periods_per_week
        new_t = teacher.id if teacher else (req.preferred_teacher_id if req else None)
        if req and req.periods_per_week == new_p and req.preferred_teacher_id == new_t:
            continue
        rows.append({"cg": cg.id, "periods": new_p, "teacher": new_t})
        what = []
        if not req or req.periods_per_week != new_p:
            what.append(f"{new_p} periods a week" + (f" (was {req.periods_per_week})" if req else ""))
        if teacher and (not req or req.preferred_teacher_id != teacher.id):
            what.append(f"taught by {teacher.name}")
        changes.append(f"{label(cg)}: {subj.name}, {', '.join(what)}")
        if week:
            total = _plan_total(db, cg.id) - (req.periods_per_week if req else 0) + new_p
            if total > week:
                warnings.append(f"{label(cg)} would have {total} periods but the week has {week}")
    if skipped:
        warnings.insert(0, "Left out: " + "; ".join(skipped[:8]))
    if not rows:
        raise ActionError("Nothing to change: " + ("; ".join(skipped[:5]) if skipped else "it's already like that."))
    data = {"subject": subj.id, "rows": rows}
    if teacher and subj.id not in (teacher.qualified_subject_ids or []):
        data["qualify"] = teacher.id
        changes.append(f"Also mark {teacher.name} as teaching {subj.name}")
    return subj, teacher, data, changes, warnings


def propose_set_periods(db, school, user, role, args):
    _admin_only(role)
    subj, _, data, changes, warnings = _plan_change(db, school, user, args, need_periods=True)
    return _proposal("plan_rows", school, user, data, f"{subj.name} in the weekly plans", changes, warnings)


def propose_assign_teacher(db, school, user, role, args):
    _admin_only(role)
    if not args.get("teacher"):
        raise ActionError("Which teacher?")
    subj, teacher, data, changes, warnings = _plan_change(db, school, user, args, need_periods=False)
    return _proposal("plan_rows", school, user, data, f"{teacher.name} for {subj.name}", changes, warnings)


def propose_copy_plan(db, school, user, role, args):
    _admin_only(role)
    src, missing = resolve_sections(db, school.id, [args.get("from_section") or ""])
    if missing or len(src) != 1:
        raise ActionError("Which one section should I copy from? For example: 8A.")
    src = src[0]
    targets, missing = resolve_sections(db, school.id, args.get("to_sections") or [])
    if missing:
        raise ActionError(f"I couldn't find these sections: {', '.join(missing[:8])}.")
    targets = [c for c in targets if c.id != src.id]
    if not targets:
        raise ActionError("Which sections should get the copy?")
    reqs = [r for r in db.query(SubjectRequirement).filter(SubjectRequirement.class_group_id == src.id) if r.periods_per_week]
    from app.services.elective_sections import blocks_for_sections
    blocks = blocks_for_sections(db, [src.id])
    if not reqs and not blocks:
        raise ActionError(f"{label(src)} has no plan yet to copy.")
    subjects = {s.id: s.name for s in db.query(Subject).filter(Subject.school_id == school.id)}
    planned = [label(c) for c in targets if db.query(SubjectRequirement).filter(SubjectRequirement.class_group_id == c.id).count()]
    changes = [f"Copy {label(src)}'s plan to {', '.join(label(c) for c in targets[:12])}"
               + (f" and {len(targets) - 12} more" if len(targets) > 12 else ""),
               "Subjects: " + ", ".join(f"{subjects.get(r.subject_id, '?')} {r.periods_per_week}" for r in reqs)]
    if blocks:
        changes.append("Elective blocks: " + ", ".join(b.name for b in blocks))
    warnings = []
    if planned:
        warnings.append(f"Already have a plan, so their periods change to match (their teachers stay): {', '.join(planned[:8])}")
    return _proposal("copy_plan", school, user, {"src": src.id, "targets": [c.id for c in targets]},
                     f"Copy {label(src)}'s plan", changes, warnings, undoable=not blocks)


def propose_add_rules(db, school, user, role, args):
    _admin_only(role)
    text = str(args.get("text") or "").strip()
    if not text:
        raise ActionError("What rule should I add?")
    from app.routers import constraints as c_router
    from app.schemas.constraint import ConstraintInterpretRequest
    from app.services.rule_splitter import split_rules
    data = c_router._load_resolution_data(db, school.id)
    pieces = split_rules(text[:2000], data.teacher_names, data.subject_names)[:10] or [text[:2000]]
    rules, changes, unclear = [], [], []
    for piece in pieces:
        res = c_router.interpret_constraint(ConstraintInterpretRequest(school_id=school.id, text=piece), db, user)
        if res.understood and res.rule:
            rules.append({"rule": res.rule, "source": piece})
            strength = str((res.rule or {}).get("strength") or "required")
            label = {"required": "must", "strong_preference": "strong preference", "preference": "preference"}.get(strength, strength)
            changes.append(f"{res.sentence or piece} ({label})")
            if res.unknown_names:
                unclear.append(f"\"{piece}\" mentions {', '.join(res.unknown_names)}, which the school doesn't have")
        else:
            unclear.append(f"\"{piece}\": " + (res.question or res.explanation or "couldn't be read"))
    if not rules:
        raise ActionError("I couldn't turn that into a rule. " + " ".join(unclear[:3]))
    return _proposal("add_rules", school, user, {"rules": rules},
                     f"Add {len(rules)} rule{'s' if len(rules) != 1 else ''}", changes,
                     [f"Not added (Rivelle can't use it as written): {u}" for u in unclear]
                     + _related_rules(db, school.id, changes))


def _related_rules(db, school_id: int, sentences: list[str]) -> list[str]:
    """Existing rules about the same teacher, subject or section as the new
    ones - worth a look in case they pull against each other."""
    names = ([t.name for t in db.query(Teacher).filter(Teacher.school_id == school_id)]
             + [s.name for s in db.query(Subject).filter(Subject.school_id == school_id)]
             + [label(c) for c in db.query(ClassGroup).filter(ClassGroup.school_id == school_id)])
    text = " ".join(sentences).lower()
    mentioned = {n.lower() for n in names if len(n) > 2 and re.search(r"(?<!\w)" + re.escape(n.lower()) + r"(?!\w)", text)}
    out = []
    for r in db.query(Constraint).filter(Constraint.school_id == school_id):
        d = (r.description or "").strip()
        if d and any(re.search(r"(?<!\w)" + re.escape(n) + r"(?!\w)", d.lower()) for n in mentioned):
            out.append(f"Check it doesn't clash with your rule: {d[:150]}")
        if len(out) >= 3:
            break
    return out


_STRENGTH_WORDS = {"must": ("required", True, 1), "strong": ("strong_preference", False, 5),
                   "preference": ("preference", False, 1)}


def propose_rule_strength(db, school, user, role, args):
    _admin_only(role)
    try:
        r = db.get(Constraint, int(args.get("rule_id")))
    except (TypeError, ValueError):
        r = None
    if not r or r.school_id != school.id:
        raise ActionError("I couldn't find that rule. Ask me to list your rules first.")
    want = str(args.get("strength") or "").lower()
    key = "must" if want.startswith("must") or want in ("required", "hard") else "strong" if "strong" in want else "preference"
    ir_strength, hard, weight = _STRENGTH_WORDS[key]
    now = "must" if r.is_hard else "preference"
    if hard == bool(r.is_hard) and (hard or (r.weight or 1) == weight):
        raise ActionError(f"That rule is already a {now}.")
    word = {"must": "a must (always kept)", "strong": "a strong preference", "preference": "a preference (kept when possible)"}[key]
    return _proposal("rule_strength", school, user, {"id": r.id, "strength": ir_strength, "hard": hard, "weight": weight},
                     "Change how strict a rule is", [f"{(r.description or r.type)[:150]}: becomes {word}"])


def propose_generate(db, school, user, role, args):
    _admin_only(role)
    from app.services.setup_check import check_setup
    if db.query(Timetable).filter(Timetable.school_id == school.id, Timetable.status == "generating").first():
        raise ActionError("A timetable is already being made. Wait for it to finish.")
    check = check_setup(db, school.id)
    if check["errors"]:
        raise ActionError("These must be fixed before a timetable can be made: "
                          + " | ".join(e["message"] for e in check["errors"][:5]))
    changes = ["Make a new timetable version from your current setup (takes up to a minute)",
               "Your current timetable stays as it is; you choose which version to use"]
    warnings = [w["message"] for w in check["warnings"][:5]]
    return _proposal("generate", school, user, {}, "Generate a timetable", changes, warnings, undoable=False)


BUILDERS = {
    "propose_add_sections": propose_add_sections,
    "propose_set_week": propose_set_week,
    "propose_add_subjects": propose_add_subjects,
    "propose_change_subject": propose_change_subject,
    "propose_add_teachers": propose_add_teachers,
    "propose_change_teacher": propose_change_teacher,
    "propose_teacher_unavailable": propose_teacher_unavailable,
    "propose_set_periods": propose_set_periods,
    "propose_assign_teacher": propose_assign_teacher,
    "propose_copy_plan": propose_copy_plan,
    "propose_add_rules": propose_add_rules,
    "propose_generate": propose_generate,
    "propose_rule_strength": propose_rule_strength,
}

_SECTIONS_ARG = {"type": "array", "items": {"type": "string"},
                 "description": "Sections like '8A', 'Grade 8 B', or a whole grade like 'Grade 8', or 'all'"}

TOOL_SPECS = {
    "propose_add_sections": ("Add sections (classes). Expand ranges yourself: 'Grades 6 to 8, A and B' is six items.", {
        "sections": {"type": "array", "items": {"type": "object", "properties": {
            "grade": {"type": "string", "description": "e.g. 'Grade 6' (use the school's own style if it has one)"},
            "name": {"type": "string", "description": "the section, e.g. 'A'"}}, "required": ["name"]}}}, ["sections"]),
    "propose_set_week": ("Set the school week: working days, periods a day, breaks. Leave out what shouldn't change.", {
        "days": {"type": "array", "items": {"type": "string"}, "description": "e.g. ['Monday', ..., 'Saturday']"},
        "periods_per_day": {"type": "integer"},
        "breaks": {"type": "array", "items": {"type": "object", "properties": {
            "after": {"type": "integer", "description": "after which period"}, "label": {"type": "string"}}}},
        "short_days": {"type": "object", "description": "day name -> periods that day, e.g. {'Saturday': 4}"}}, []),
    "propose_add_subjects": ("Add subjects.", {
        "subjects": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string"}, "needs_lab": {"type": "boolean"},
            "batches": {"type": "integer", "description": "split into this many groups at the same time (labs)"}},
            "required": ["name"]}}}, ["subjects"]),
    "propose_change_subject": ("Rename a subject, or change whether it needs a lab or is split into batches.", {
        "subject": {"type": "string"}, "rename_to": {"type": "string"}, "needs_lab": {"type": "boolean"},
        "batches": {"type": "integer"}}, ["subject"]),
    "propose_add_teachers": ("Add teachers, with the subjects they teach (must already exist), grades and weekly maximum.", {
        "teachers": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string"}, "subjects": {"type": "array", "items": {"type": "string"}},
            "grades": {"type": "array", "items": {"type": "string"}},
            "max_periods_per_week": {"type": "integer"}}, "required": ["name"]}}}, ["teachers"]),
    "propose_change_teacher": ("Rename a teacher, add or remove subjects they teach, set their grades or weekly maximum.", {
        "teacher": {"type": "string"}, "rename_to": {"type": "string"},
        "add_subjects": {"type": "array", "items": {"type": "string"}},
        "remove_subjects": {"type": "array", "items": {"type": "string"}},
        "grades": {"type": "array", "items": {"type": "string"}, "description": "[] = every grade"},
        "max_periods_per_week": {"type": "integer", "description": "0 = no limit"}}, ["teacher"]),
    "propose_teacher_unavailable": ("Mark when a teacher isn't available. Periods are lesson numbers (1 = first lesson).", {
        "teacher": {"type": "string"},
        "times": {"type": "array", "items": {"type": "object", "properties": {
            "day": {"type": "string"}, "from_period": {"type": "integer"},
            "to_period": {"type": "integer", "description": "leave both out for the whole day"}},
            "required": ["day"]}},
        "replace_existing": {"type": "boolean", "description": "true only if they said to clear the old times"}},
        ["teacher", "times"]),
    "propose_set_periods": ("Set how many periods a week of a subject some sections get (adds the subject to their plan if needed), optionally with the teacher.", {
        "subject": {"type": "string"}, "periods_per_week": {"type": "integer"}, "sections": _SECTIONS_ARG,
        "teacher": {"type": "string"}}, ["subject", "periods_per_week", "sections"]),
    "propose_assign_teacher": ("Set which teacher takes a subject in some sections' plans.", {
        "subject": {"type": "string"}, "teacher": {"type": "string"}, "sections": _SECTIONS_ARG},
        ["subject", "teacher", "sections"]),
    "propose_copy_plan": ("Copy one section's weekly plan (subjects, periods, elective blocks) to other sections.", {
        "from_section": {"type": "string"}, "to_sections": _SECTIONS_ARG}, ["from_section", "to_sections"]),
    "propose_add_rules": ("Add one or more rules written in plain English, e.g. 'Ravi is off on Friday afternoons'. Pass their words.", {
        "text": {"type": "string"}}, ["text"]),
    "propose_generate": ("Make a new timetable from the current setup, after checking nothing stops it.", {}, []),
    "propose_rule_strength": ("Make a rule a must (always kept), a strong preference, or a preference (kept when "
                              "possible). Use the rule's id from list_rules.", {
        "rule_id": {"type": "integer"}, "strength": {"type": "string", "enum": ["must", "strong preference", "preference"]}},
        ["rule_id", "strength"]),
}


UNDERSTOOD = {
    "type": "string",
    "description": ("In one short, plain sentence, what you understood they want, in their terms, e.g. "
                    "'Ravi can't take any class on Friday after lunch.' Shown at the top of the card."),
}


def tools() -> list[dict]:
    return [
        {"name": name, "description": desc + " Shows the user a card to confirm; changes nothing by itself.",
         "input_schema": {"type": "object", "properties": {"understood": UNDERSTOOD, **props},
                          "required": ["understood", *req]}}
        for name, (desc, props, req) in TOOL_SPECS.items()
    ]


# --- carrying out a confirmed proposal ----------------------------------------

def _detail(e: HTTPException) -> str:
    return e.detail if isinstance(e.detail, str) else "That couldn't be done."


def _done(message, details=None, undo=None, navigate=None) -> dict:
    return {"message": message, "details": details or [], "undo_token": undo, "navigate": navigate}


def execute(db: Session, school: School, user: User, kind: str, data: dict) -> dict:
    from app.routers import class_groups as cg_r, constraints as c_r, subjects as s_r, teachers as t_r
    from app.routers import timetable_structure as ts_r, timetables as tt_r
    from app.schemas.class_group import ClassGroupCreate, SubjectRequirementCreate
    from app.schemas.constraint import ConstraintConfirmRequest
    from app.schemas.subject import SubjectCreate, SubjectUpdate
    from app.schemas.teacher import TeacherCreate, TeacherUpdate
    from app.schemas.timetable_structure import TimetableStructure

    sid, uid = school.id, user.id
    if kind in EXTRA_EXECUTE:
        return EXTRA_EXECUTE[kind](db, school, user, data)

    def undo(op, **d):
        return _sign("undo", sid, uid, {"op": op, **d}, UNDO_MINUTES)

    if kind == "add_sections":
        made, failed = [], []
        for s in data["sections"]:
            try:
                cg = cg_r.create_class_group(ClassGroupCreate(school_id=sid, grade=s["grade"], name=s["name"]), db, user)
                made.append(cg)
            except HTTPException as e:
                failed.append(f"{s['grade'] or ''} {s['name']}: {_detail(e)}".strip())
                db.rollback()
                if e.status_code == 402:
                    break
        return _done(f"Added {len(made)} section{'s' if len(made) != 1 else ''}.", failed,
                     undo("delete_sections", ids=[c.id for c in made]) if made else None)

    if kind == "set_week":
        out = ts_r.save_structure(sid, TimetableStructure(**data["structure"]), db, user)
        rep = out.report
        details = []
        if rep.timetable_entries_removed:
            details.append(f"{rep.timetable_entries_removed} lessons were in periods that are gone. Generate again.")
        return _done("Your week is saved.", details, None, {"tab": "entry", "subView": "setup"})

    if kind == "add_subjects":
        made, failed = [], []
        for s in data["subjects"]:
            try:
                made.append(s_r.create_subject(SubjectCreate(
                    school_id=sid, name=s["name"], required_room_type="lab" if s["lab"] else None,
                    lab_batch_count=s["batches"]), db, user))
            except HTTPException as e:
                failed.append(f"{s['name']}: {_detail(e)}")
                db.rollback()
        return _done(f"Added {len(made)} subject{'s' if len(made) != 1 else ''}.", failed,
                     undo("delete_subjects", ids=[m.id for m in made]) if made else None)

    if kind == "change_subject":
        subj = db.get(Subject, data["id"])
        if not subj or subj.school_id != sid:
            raise HTTPException(status_code=404, detail="That subject isn't there any more.")
        before = {k: getattr(subj, k) for k in data["fields"]}
        s_r.update_subject(subj.id, SubjectUpdate(**data["fields"]), db, user)
        return _done(f"{subj.name} is updated.", [], undo("restore_subject", id=subj.id, fields=before))

    if kind == "add_teachers":
        made, failed = [], []
        for t in data["teachers"]:
            try:
                made.append(t_r.create_teacher(TeacherCreate(
                    school_id=sid, name=t["name"], qualified_subject_ids=t["subject_ids"],
                    qualified_grades=t["grades"], max_periods_per_week=t["max"]), db, user))
            except HTTPException as e:
                failed.append(f"{t['name']}: {_detail(e)}")
                db.rollback()
        return _done(f"Added {len(made)} teacher{'s' if len(made) != 1 else ''}.", failed,
                     undo("delete_teachers", ids=[m.id for m in made]) if made else None)

    if kind in ("change_teacher", "teacher_unavailable"):
        t = db.get(Teacher, data["id"])
        if not t or t.school_id != sid:
            raise HTTPException(status_code=404, detail="That teacher isn't there any more.")
        fields = data["fields"] if kind == "change_teacher" else {"unavailable_period_ids": data["periods"]}
        before = {k: getattr(t, k) for k in fields}
        t_r.update_teacher(t.id, TeacherUpdate(**fields), db, user)
        return _done(f"{t.name} is updated.", [], undo("restore_teacher", id=t.id, fields=before))

    if kind == "plan_rows":
        subj_id = data["subject"]
        cg_ids = [r["cg"] for r in data["rows"]]
        before = _plan_snapshot(db, cg_ids)
        failed = []
        if data.get("qualify"):
            t = db.get(Teacher, data["qualify"])
            if t and t.school_id == sid and subj_id not in (t.qualified_subject_ids or []):
                t_r.update_teacher(t.id, TeacherUpdate(qualified_subject_ids=list(t.qualified_subject_ids or []) + [subj_id]), db, user)
        done = 0
        for r in data["rows"]:
            cg = db.get(ClassGroup, r["cg"])
            if not cg or cg.school_id != sid:
                continue
            existing = db.query(SubjectRequirement).filter(
                SubjectRequirement.class_group_id == cg.id, SubjectRequirement.subject_id == subj_id).first()
            try:
                cg_r.add_requirement(cg.id, SubjectRequirementCreate(
                    class_group_id=cg.id, subject_id=subj_id, periods_per_week=r["periods"],
                    preferred_teacher_id=r["teacher"],
                    assistant_teacher_id=existing.assistant_teacher_id if existing else None), db, user)
                done += 1
            except HTTPException as e:
                failed.append(f"{label(cg)}: {_detail(e)}")
                db.rollback()
        return _done(f"Updated {done} section plan{'s' if done != 1 else ''}.", failed,
                     undo("restore_plans", sections=cg_ids, subjects=[subj_id], before=before),
                     {"tab": "entry", "subView": "plan"})

    if kind == "copy_plan":
        before = _plan_snapshot(db, data["targets"])
        res = cg_r.copy_requirements(data["src"], cg_r.CopyRequirementsIn(target_ids=data["targets"]), db, user)
        details = [f"Skipped: {s}" for s in (res.get("skipped") or [])][:10] if isinstance(res, dict) else []
        has_blocks = isinstance(res, dict) and (res.get("blocks_created") or res.get("blocks_updated") or res.get("blocks_joined"))
        subjects = sorted({r["subject"] for r in _plan_snapshot(db, [data["src"]])})
        return _done(f"Copied to {len(data['targets'])} section{'s' if len(data['targets']) != 1 else ''}.", details,
                     None if has_blocks else undo("restore_plans", sections=data["targets"], subjects=subjects, before=before),
                     {"tab": "entry", "subView": "plan"})

    if kind == "add_rules":
        made, failed = [], []
        for r in data["rules"]:
            try:
                made.append(c_r.confirm_constraint(ConstraintConfirmRequest(
                    school_id=sid, rule=r["rule"], source_text=r["source"]), db, user))
            except HTTPException as e:
                failed.append(f"\"{r['source']}\": {_detail(e)}")
                db.rollback()
        return _done(f"Added {len(made)} rule{'s' if len(made) != 1 else ''}.", failed,
                     undo("delete_rules", ids=[m.id for m in made]) if made else None, {"tab": "constraints"})

    if kind == "rule_strength":
        from app.schemas.constraint import ConstraintUpdate
        from app.services.constraint_ir import rule_from_dict
        from app.services.constraint_ir_english import render as render_rule
        r = db.get(Constraint, data["id"])
        if not r or r.school_id != sid:
            raise HTTPException(status_code=404, detail="That rule isn't there any more.")
        before = {"parameters": r.parameters, "is_hard": r.is_hard, "weight": r.weight, "description": r.description}
        fields = {"is_hard": data["hard"], "weight": data["weight"]}
        if r.type == "ir" and isinstance(r.parameters, dict):
            params = {**r.parameters, "strength": data["strength"]}
            fields["parameters"] = params
            try:
                fields["description"] = render_rule(rule_from_dict(params))
            except Exception:  # noqa: BLE001 - keep the old wording if it can't be re-rendered
                pass
        c_r.update_constraint(r.id, ConstraintUpdate(**fields), db, user)
        return _done("The rule is updated.", [], undo("restore_rule", id=r.id, fields=before), {"tab": "constraints"})

    if kind == "generate":
        tt = tt_r.generate_timetable(school_id=sid, keep_placed=False, db=db, current_user=user)
        n = getattr(tt, "version_number", None)
        return _done(f"Making {'Version ' + str(n) if n else 'a new version'} now. It takes up to a minute.",
                     [], None, {"tab": "timetable"}) | {"watch": {"timetable_id": tt.id,
                                                              "label": f"Version {n}" if n else "the new version"}}

    raise HTTPException(status_code=400, detail="Sam can't do that yet.")


def _plan_snapshot(db: Session, cg_ids: list[int]) -> list[dict]:
    rows = db.query(SubjectRequirement).filter(SubjectRequirement.class_group_id.in_(cg_ids)).all() if cg_ids else []
    return [{"cg": r.class_group_id, "subject": r.subject_id, "periods": r.periods_per_week,
             "teacher": r.preferred_teacher_id, "assistant": r.assistant_teacher_id,
             "allowed": r.allowed_teacher_ids} for r in rows]


def undo(db: Session, school: School, user: User, data: dict) -> dict:
    from app.routers import class_groups as cg_r, constraints as c_r, subjects as s_r, teachers as t_r
    from app.schemas.subject import SubjectUpdate
    from app.schemas.teacher import TeacherUpdate

    op, sid = data.get("op"), school.id
    if op in EXTRA_UNDO:
        return EXTRA_UNDO[op](db, school, user, data)
    failed: list[str] = []

    def delete_all(ids, model, handler, what):
        n = 0
        for i in ids:
            obj = db.get(model, i)
            if not obj or obj.school_id != sid:
                continue
            try:
                handler(i, db, user)
                n += 1
            except HTTPException as e:
                failed.append(f"{getattr(obj, 'name', what)}: {_detail(e)}")
                db.rollback()
        return n

    if op == "delete_sections":
        n = delete_all(data["ids"], ClassGroup, cg_r.delete_class_group, "section")
        return _done(f"Undone: removed {n} section{'s' if n != 1 else ''}.", failed)
    if op == "delete_subjects":
        n = delete_all(data["ids"], Subject, s_r.delete_subject, "subject")
        return _done(f"Undone: removed {n} subject{'s' if n != 1 else ''}.", failed)
    if op == "delete_teachers":
        n = delete_all(data["ids"], Teacher, t_r.delete_teacher, "teacher")
        return _done(f"Undone: removed {n} teacher{'s' if n != 1 else ''}.", failed)
    if op == "delete_rules":
        n = delete_all(data["ids"], Constraint, c_r.delete_constraint, "rule")
        return _done(f"Undone: removed {n} rule{'s' if n != 1 else ''}.", failed)
    if op == "restore_rule":
        from app.schemas.constraint import ConstraintUpdate
        c_r.update_constraint(data["id"], ConstraintUpdate(**data["fields"]), db, user)
        return _done("Undone: the rule is back as it was.", [], None, {"tab": "constraints"})
    if op == "restore_subject":
        s_r.update_subject(data["id"], SubjectUpdate(**data["fields"]), db, user)
        return _done("Undone: the subject is back as it was.")
    if op == "restore_teacher":
        t_r.update_teacher(data["id"], TeacherUpdate(**data["fields"]), db, user)
        return _done("Undone: the teacher is back as it was.")
    if op == "restore_plans":
        cg_ids = [i for i in data["sections"] if (cg := db.get(ClassGroup, i)) and cg.school_id == sid]
        subjects = set(data.get("subjects") or [])
        before = {(r["cg"], r["subject"]): r for r in data["before"]}
        for req in db.query(SubjectRequirement).filter(SubjectRequirement.class_group_id.in_(cg_ids)).all():
            if subjects and req.subject_id not in subjects:
                continue
            old = before.get((req.class_group_id, req.subject_id))
            if old is None:
                db.delete(req)
            else:
                req.periods_per_week = old["periods"]
                req.preferred_teacher_id = old["teacher"]
                req.assistant_teacher_id = old["assistant"]
                req.allowed_teacher_ids = old["allowed"]
        present = {(r.class_group_id, r.subject_id) for r in
                   db.query(SubjectRequirement).filter(SubjectRequirement.class_group_id.in_(cg_ids)).all()}
        for (cg, subj), old in before.items():
            if cg in cg_ids and (cg, subj) not in present and (not subjects or subj in subjects):
                db.add(SubjectRequirement(class_group_id=cg, subject_id=subj, periods_per_week=old["periods"],
                                          preferred_teacher_id=old["teacher"], assistant_teacher_id=old["assistant"],
                                          allowed_teacher_ids=old["allowed"]))
        db.commit()
        return _done("Undone: the plans are back as they were.", [], None, {"tab": "entry", "subView": "plan"})
    raise HTTPException(status_code=400, detail="That can't be undone.")


def undo_token(school: School, user: User, op: str, **data) -> str:
    return _sign("undo", school.id, user.id, {"op": op, **data}, UNDO_MINUTES)


# The second batch registers itself into BUILDERS, TOOL_SPECS and the EXTRA_
# tables; imported last, once everything above exists.
from app.services import sam_actions_more  # noqa: E402,F401
from app.services import sam_actions_comms  # noqa: E402,F401
