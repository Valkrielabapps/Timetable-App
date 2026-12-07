"""
Timetable generation, run as a background job.

Why a job instead of a plain request/response: solving a large school's
schedule can legitimately take up to a minute (see
app/core/config.py:solver_time_limit_seconds and the stress-test notes in
app/services/solver.py). Holding an HTTP request open that long is
fragile - browsers, reverse proxies, and hosting platforms all impose
their own timeouts well under that, and a stuck request gives the admin no
feedback in the meantime. So instead:

  1. POST /generate creates a Timetable row with status="generating" and
     returns immediately (202-style, though we return 201 since the row
     was created).
  2. A background thread does the actual solving and, when done, updates
     that same row's status to "draft" (success) or "failed".
  3. The frontend polls GET /{id} (see TimetableTab.jsx) until status is
     no longer "generating".

This uses a plain Python thread rather than a task queue (Celery/RQ +
Redis) - the right tradeoff for this project's current scale: zero new
infrastructure to run, at the cost of jobs not surviving a server restart
and not scaling across multiple backend processes. If this needs to run
behind multiple worker processes or survive restarts, swap this for a
real task queue; the job-row-plus-polling API shape wouldn't need to
change.
"""
from datetime import datetime, timedelta, timezone
import os
import threading
from dataclasses import replace

import sentry_sdk
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.core.access import require_in_school, require_school_access
from app.core.rate_limit import ai_budget_left, check_ai_quota, check_quota
from app.core.auth import get_current_user
from app.core.database import SessionLocal, get_db
from app.models.school import (
    School,
    ClassGroup,
    Constraint,
    ElectiveBlock,
    ElectiveOption,
    Period,
    Room,
    Subject,
    SubjectRequirement,
    Teacher,
    Timetable,
    TimetableEntry,
)
from app.models.user import User
from app.schemas.timetable import (
    EntryUpdateOut,
    ForecastRequest,
    LessonPlace,
    SlotLock,
    SlotMove,
    SlotMoveChain,
    SlotRemove,
    SlotRestore,
    SlotTargets,
    TimetableSummaryOut,
    EditCommandRequest,
    EditCommandResponse,
    TimetableEntryOut,
    TimetableEntryUpdate,
    TimetableOut,
    TimetableVersionUpdate,
)
from app.services.constraint_ir import IRError, rule_from_dict
from app.services.constraint_ir_checker import Placement, check_rules
from app.services.standard_checks import one_a_day_violations
from app.services.constraint_ir_compiler import SchoolIndex
from app.services.edit_command_parser import parse_edit_command_llm
from app.services import lesson_placing, plans, versions
from app.services.export import build_excel, build_pdf, build_student_excel, build_student_pdf
from app.services.student_combinations import TooManyCombinations, combinations_for
from app.services.subject_freezing import frozen_lessons_index
from app.services.infeasibility_explainer import explain_infeasibility
from app.services.solver import (
    KEEP_PLACED, _class_group_labels, find_blocking_rules, generate_school_timetable, generate_with_compromises,
)
from app.services.timetable_structure import grade_off_period_ids, lesson_numbers, zero_period_ids_for

router = APIRouter(prefix="/api/timetables", tags=["timetables"])


def _group_key(e) -> tuple | None:
    """Entries that are one lesson: the same group of a block, at one time."""
    if e.elective_option_id is None:
        return None
    return (e.timetable_id, e.period_id, e.elective_option_id)


def _group_sections(entries) -> dict[tuple, list[int]]:
    out: dict[tuple, list[int]] = {}
    for e in entries:
        key = _group_key(e)
        if key is not None:
            out.setdefault(key, []).append(e.class_group_id)
    return out


def _shared_with(e, group_sections: dict, class_groups: dict) -> dict:
    key = _group_key(e)
    others = [cid for cid in group_sections.get(key, []) if cid != e.class_group_id] if key else []
    names = []
    for cid in others:
        cg = class_groups.get(cid)
        if cg is not None:
            names.append(f"{cg.grade} {cg.name}" if cg.grade else cg.name)
    return {"shared_with_ids": others, "shared_with_names": names}


def _group_copies(db: Session, entry: TimetableEntry) -> list[TimetableEntry]:
    """The other sections' entries for the same lesson as this one."""
    if entry.elective_option_id is None:
        return []
    return (
        db.query(TimetableEntry)
        .filter(
            TimetableEntry.timetable_id == entry.timetable_id,
            TimetableEntry.period_id == entry.period_id,
            TimetableEntry.elective_option_id == entry.elective_option_id,
            TimetableEntry.id != entry.id,
        )
        .all()
    )


def _to_timetable_out(db: Session, timetable: Timetable) -> TimetableOut:
    """Attach human-readable names to each entry, since the DB only stores
    foreign keys. Done here (not in the DB model) to keep the model layer
    free of presentation concerns."""
    class_groups = {c.id: c for c in db.query(ClassGroup).filter(
        ClassGroup.school_id == timetable.school_id
    ).all()}
    subjects = {s.id: s for s in db.query(Subject).filter(
        Subject.school_id == timetable.school_id
    ).all()}
    teachers = {t.id: t for t in db.query(Teacher).filter(
        Teacher.school_id == timetable.school_id
    ).all()}
    periods = {p.id: p for p in db.query(Period).filter(
        Period.school_id == timetable.school_id
    ).all()}
    rooms = {r.id: r for r in db.query(Room).filter(
        Room.school_id == timetable.school_id
    ).all()}
    block_names = {b.id: b.name for b in db.query(ElectiveBlock).filter(
        ElectiveBlock.school_id == timetable.school_id
    ).all()}
    option_labels = {o.id: o.label for o in db.query(ElectiveOption).join(
        ElectiveBlock, ElectiveOption.block_id == ElectiveBlock.id
    ).filter(ElectiveBlock.school_id == timetable.school_id).all()}
    group_sections = _group_sections(timetable.entries)

    frozen_subjects, frozen_blocks = frozen_lessons_index(db, timetable.school_id)
    entries = []
    for e in timetable.entries:
        period = periods[e.period_id]
        room = rooms.get(e.room_id) if e.room_id else None
        entries.append({
            "id": e.id,
            "class_group_id": e.class_group_id,
            "class_group_name": class_groups[e.class_group_id].name,
            "subject_id": e.subject_id,
            "subject_name": subjects[e.subject_id].name,
            "teacher_id": e.teacher_id,
            "teacher_name": teachers[e.teacher_id].name if e.teacher_id in teachers else None,
            "assistant_teacher_id": e.assistant_teacher_id,
            "assistant_teacher_name": teachers[e.assistant_teacher_id].name if e.assistant_teacher_id else None,
            "period_id": e.period_id,
            "period_label": period.label,
            "day_of_week": period.day_of_week,
            "order": period.order,
            "room_id": e.room_id,
            "room_name": room.name if room else None,
            "locked": e.locked,
            "lab_batch": e.lab_batch,
            "elective_block_id": e.elective_block_id,
            "elective_block_name": block_names.get(e.elective_block_id),
            "subject_frozen": _subject_frozen_name(e, frozen_subjects, frozen_blocks) is not None,
            "elective_option_id": e.elective_option_id,
            "elective_option_label": option_labels.get(e.elective_option_id),
            **_shared_with(e, group_sections, class_groups),
        })

    return TimetableOut(
        id=timetable.id,
        school_id=timetable.school_id,
        status=timetable.status,
        solver_status=timetable.solver_status,
        error_message=timetable.error_message,
        error_explanation=timetable.error_explanation,
        version_number=timetable.version_number,
        name=timetable.name,
        created_at=timetable.created_at,
        is_current=(lambda c: c is not None and c.id == timetable.id)(versions.current_version(db, timetable.school_id)),
        generation_notes=list((timetable.generation_notes or {}).get("notes", [])),
        frozen_kept=list((timetable.generation_notes or {}).get("frozen_kept", [])),
        compromise=(timetable.generation_notes or {}).get("compromise"),
        update=(timetable.generation_notes or {}).get("update"),
        entries=entries,
        violations=_violations_for(db, timetable, class_groups, subjects, teachers, periods),
        pending_constraint_ids=sorted(
            c.id for c in db.query(Constraint).filter(Constraint.school_id == timetable.school_id).all()
            if _added_after(c, timetable)
        ) if timetable.status == "draft" else [],
    )


def _utc(moment):
    from datetime import timezone
    if moment is None:
        return None
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment.astimezone(timezone.utc)


def _added_after(constraint: Constraint, timetable: Timetable) -> bool:
    """Whether this rule was saved after the timetable was generated, and so
    played no part in it. Unknown either way (rows from before these times
    were recorded) counts as not after, which keeps the old behaviour."""
    if timetable.solver_status == "manual":
        return False  # built by hand: no solve to have missed it, so every rule counts
    made, saved = _utc(timetable.created_at), _utc(constraint.created_at)
    return made is not None and saved is not None and saved > made


def _violations_for(db: Session, timetable: Timetable, class_groups: dict,
                    subjects: dict, teachers: dict, periods: dict) -> list[dict]:
    """Which saved rules this timetable currently breaks.

    Computed on read rather than stored, because the thing that breaks a rule
    is a manual edit and there is no sensible moment to recompute a stored
    answer - every PATCH, every swap, every edit command would have to remember
    to. Reading is cheap: the entries are fixed, so a rule is filtering and
    counting with no solver involved.

    Only the general-representation rules are checked, plus the "one period
    of a subject a day" tick box (app/services/standard_checks.py). The nine
    legacy types have no checker and are skipped rather than reported as
    satisfied, which would be a claim this cannot make.
    """
    if timetable.status != "draft" or not timetable.entries:
        return []
    out = [vars(v) for v in one_a_day_violations(db, timetable, periods, class_groups, subjects)]
    setup = _rule_setup(db, timetable, class_groups, subjects, teachers, periods)
    if setup is None:
        return out
    rules, index = setup
    return [vars(v) for v in check_rules(_placements(timetable.entries, periods), rules, index)] + out


def _placements(entries, periods: dict, moved: dict | None = None) -> list[Placement]:
    """The checker's view of these entries; `moved` (entry id -> period id)
    places some of them somewhere else, for asking "what if"."""
    moved = moved or {}
    out = []
    for e in entries:
        pid = moved.get(e.id, e.period_id)
        out.append(Placement(
            entry_id=e.id, class_group_id=e.class_group_id, subject_id=e.subject_id,
            teacher_id=e.teacher_id, period_id=pid,
            day_of_week=periods[pid].day_of_week, order=periods[pid].order,
            occupies_teacher=e.teacher_id is not None,
        ))
    return out


def _rule_setup(db: Session, timetable: Timetable, class_groups: dict, subjects: dict, teachers: dict,
                periods: dict, include_newer: bool = False):
    """The rules this timetable is held to, and the names they resolve
    against - or None when there are none to check. `include_newer` adds rules
    saved since it was generated: someone placing a lesson by hand should hear
    about a rule they've just added, even though the timetable isn't blamed for
    not having followed it."""
    rows = (
        db.query(Constraint)
        .filter(Constraint.school_id == timetable.school_id, Constraint.type == "ir")
        .all()
    )
    if not rows:
        return None

    rules = []
    for row in rows:
        if not include_newer and _added_after(row, timetable):
            continue  # not part of this solve - shown as "generate again", not broken
        try:
            rule = rule_from_dict(row.parameters or {})
            # The warning quotes Constraint.description - the sentence the
            # admin was shown and agreed to - rather than the rule's own
            # embedded one. They are usually the same, but the row is the
            # authority: it is what the Constraints tab displays, and a warning
            # naming a rule differently from the card it refers to sends people
            # looking for a rule they do not have.
            rules.append((row.id, replace(rule, description=row.description or rule.description)))
        except IRError:
            # A stored rule that no longer validates is reported by the solver
            # on generation; repeating it on every read would be noise.
            continue
    if not rules:
        return None

    school_periods = list(periods.values())
    index = SchoolIndex(
        subject_ids={s.name: s.id for s in subjects.values()},
        teacher_ids={t.name: t.id for t in teachers.values()},
        class_group_ids=_class_group_labels(list(class_groups.values())),
        orders_by_day=_orders_by_day(school_periods),
        first_order_by_day=_edge_orders(school_periods, first=True),
        last_order_by_day=_edge_orders(school_periods, first=False),
    )
    return rules, index


def _violations_after_edit(db: Session, timetable: Timetable) -> list[dict]:
    """Recheck the whole timetable after one slot moved.

    Whole, not just the moved slot: a rule is about a group of lessons, so
    moving one can fix a violation elsewhere as easily as cause one here. The
    four lookups this loads are the cost of the check being honest - and the
    drag has already finished on screen by the time this runs, since the
    frontend moves the cell before the request goes out.
    """
    school_id = timetable.school_id
    return _violations_for(
        db, timetable,
        {c.id: c for c in db.query(ClassGroup).filter(ClassGroup.school_id == school_id).all()},
        {s.id: s for s in db.query(Subject).filter(Subject.school_id == school_id).all()},
        {t.id: t for t in db.query(Teacher).filter(Teacher.school_id == school_id).all()},
        {p.id: p for p in db.query(Period).filter(Period.school_id == school_id).all()},
    )


def _orders_by_day(school_periods: list[Period]) -> dict[int, list[int]]:
    """The lesson slots of each day - "period 5" is the fifth lesson, with
    breaks and the class teacher period between numbers. Mirrors the
    solver's own table so the check and the enforcement agree about it."""
    by_day: dict[int, list[int]] = {}
    for period in school_periods:
        if not period.is_break:
            by_day.setdefault(period.day_of_week, []).append(period.order)
    return {day: sorted(orders) for day, orders in by_day.items()}


def _edge_orders(school_periods: list[Period], first: bool) -> dict[int, int]:
    """The first or last TEACHING period of each day - "the last period" of a
    day means its last lesson slot, not lunch."""
    by_day: dict[int, list[int]] = {}
    for period in school_periods:
        if not period.is_break:
            by_day.setdefault(period.day_of_week, []).append(period.order)
    return {day: (min(orders) if first else max(orders)) for day, orders in by_day.items()}


# How many successful versions a school keeps; see app/services/versions.py.
KEEP_DRAFTS = versions.KEEP_VERSIONS


def _prune_old_timetables(db: Session, school_id: int) -> None:
    """Delete versions beyond the newest KEEP_VERSIONS - never the current one
    or one a frozen section is kept from. See app/services/versions.prune."""
    versions.prune(db, school_id)


# How many generations solve at once across the whole server. Each one uses
# several CPU cores for up to a minute or more, so without a cap a handful
# started together - by accident or on purpose - would starve every other
# school's requests. The rest wait their turn.
_GENERATION_SLOTS = threading.BoundedSemaphore(max(1, int(os.environ.get("MAX_CONCURRENT_GENERATIONS", "3"))))


def _run_generation_job(timetable_id: int, school_id: int, keep_placed: bool = False) -> None:
    """
    Runs on a background thread - must open its own DB session rather
    than reusing the request's (SQLAlchemy sessions aren't thread-safe,
    and the request's session is closed once the response is sent anyway,
    which happens well before this function finishes).
    """
    KEEP_PLACED.set(keep_placed)  # this thread's own context; nothing else sees it
    with _GENERATION_SLOTS:
        _generate(timetable_id, school_id)


def _generate(timetable_id: int, school_id: int, solve=None) -> None:
    """`solve(db)` makes the result; by default a full generation. The
    "update for changes" job passes its own (app/routers/timetable_updates.py)."""
    db = SessionLocal()
    try:
        result = solve(db) if solve is not None else generate_school_timetable(db, school_id)
        timetable = db.get(Timetable, timetable_id)
        if timetable is None:
            return  # deleted while generating; nothing to update

        timetable.solver_status = result.status

        # No timetable with every rule, and the rules are the reason: make one
        # anyway with those rules loosened, and say exactly what was given up
        # (app/services/solver.generate_with_compromises). A setup that can't
        # work even without rules (too few teachers, an overfull section)
        # still fails, with its diagnosis - loosening rules wouldn't help.
        compromise = None
        searched = False
        if not result.errors and result.status in ("infeasible", "unknown"):
            searched = True
            found: dict = {}
            result.errors = find_blocking_rules(db, school_id, found=found)
            if found.get("ids"):
                alt, loosened = generate_with_compromises(db, school_id, found["ids"])
                if alt.status in ("optimal", "feasible"):
                    compromise = {
                        "rules": [(c.description or c.source_text or "A rule").strip() for c in loosened],
                        "rule_ids": sorted(c.id for c in loosened),
                        "reason": list(result.errors) + (
                            [result.frozen_hint] if result.frozen_hint
                            and not any("frozen" in e for e in result.errors) else []),
                        "accepted": False,
                    }
                    result = alt
                    timetable.solver_status = alt.status

        if result.status in ("optimal", "feasible"):
            # (class_group_id, subject_id) -> assistant_teacher_id, from the
            # plan - not something the solver chooses, just carried over so
            # each generated entry can show who's assisting. A single query
            # up front rather than one per assignment, since a school-wide
            # generation can produce hundreds of entries.
            assistant_by_requirement = {
                (r.class_group_id, r.subject_id): r.assistant_teacher_id
                for r in db.query(SubjectRequirement)
                .join(ClassGroup, SubjectRequirement.class_group_id == ClassGroup.id)
                .filter(ClassGroup.school_id == school_id)
                .all()
                if r.assistant_teacher_id is not None
            }
            for a in result.assignments:
                key = (a["class_group_id"], a["subject_id"], a["teacher_id"], a["period_id"])
                db.add(TimetableEntry(
                    timetable_id=timetable.id,
                    class_group_id=a["class_group_id"],
                    subject_id=a["subject_id"],
                    teacher_id=a["teacher_id"],
                    # A frozen lesson keeps its own. Otherwise the plan's current
                    # assistant - but not for a lesson with no teacher yet,
                    # which isn't reserved, so nothing is carried onto it.
                    assistant_teacher_id=(
                        a.get("assistant_teacher_id") if a.get("frozen")
                        else assistant_by_requirement.get((a["class_group_id"], a["subject_id"]))
                        if a["teacher_id"] is not None else None
                    ),
                    period_id=a["period_id"],
                    room_id=a.get("room_id"),
                    lab_batch=a.get("batch"),
                    elective_block_id=a.get("elective_block_id"),
                    elective_option_id=a.get("elective_option_id"),
                    # Carries a lock forward from the previous timetable if
                    # this entry landed on the exact same (class group,
                    # subject, teacher, period) that was locked before - 
                    # see generate_school_timetable's locked-entry handling
                    # in app/services/solver.py. So an admin's lock sticks
                    # across regenerations instead of needing to be
                    # reapplied by hand every time.
                    locked=key in result.locked_keys,
                ))
            # Kept, not logged and lost: a freeze that didn't hold has to be
            # visible, or it looks exactly like one that did.
            frozen_cg = {a["class_group_id"] for a in result.assignments if a.get("frozen")}
            labels = {
                cg.id: (f"{cg.grade} - {cg.name}" if cg.grade else cg.name)
                for cg in db.query(ClassGroup).filter(ClassGroup.id.in_(frozen_cg)).all()
            } if frozen_cg else {}
            timetable.generation_notes = {
                "notes": list(result.warnings or []),
                "frozen_kept": sorted(labels.values()),
                **({"compromise": compromise} if compromise else {}),
            }
            timetable.status = "draft"
            if timetable.version_number is None:
                timetable.version_number = versions.next_version_number(db, school_id)
            # A new successful version is the one the school works from next.
            school_row = db.get(School, school_id)
            if school_row is not None:
                school_row.current_timetable_id = timetable.id
        else:
            timetable.status = "failed"
            # Newline-joined rather than "; " - result.errors may contain
            # several distinct diagnoses (see _diagnose_infeasibility in
            # app/services/solver.py), and the frontend renders each line
            # as its own bullet rather than running them together into one
            # sentence.
            if not result.errors and not searched and result.status in ("infeasible", "unknown"):
                # No direct cause found: switch rules off one at a time to find
                # which ones are to blame, so the message can name them.
                result.errors = find_blocking_rules(db, school_id)
            # Frozen sections as the cause is said last, once the rules have
            # been checked: a rule that frozen lessons can't meet is the
            # likelier fix, and naming it is more useful.
            if result.frozen_hint and not any("frozen" in e for e in result.errors):
                result.errors = [*result.errors, result.frozen_hint]
            if result.errors:
                timetable.error_message = "\n".join(result.errors)
                # Best-effort - see explain_infeasibility's docstring for
                # why this never raises and just leaves error_explanation
                # null on any failure (no API key, network issue, etc.).
                # Run once here, not on every GET, since this result never
                # changes for this timetable once computed. Skipped once the
                # site's AI allowance is used up - the errors still show.
                timetable.error_explanation = explain_infeasibility(result.errors) if ai_budget_left() else None
            elif result.status == "infeasible":
                # _diagnose_infeasibility ran and came up empty - a real
                # conflict exists, but it's an interaction between several
                # constraints rather than one single identifiable cause,
                # which is a genuinely hard problem (see the ARCHITECTURE.md
                # note on this). Say so honestly instead of pretending to
                # know, and give a concrete next step.
                timetable.error_message = (
                    "No feasible timetable found, and the specific cause couldn't be "
                    "automatically identified - it's likely an interaction between several "
                    "constraints rather than one on its own. Try temporarily removing your "
                    "most recently added constraint or subject requirement and regenerating, "
                    "to narrow down which one is conflicting."
                )
            else:
                timetable.error_message = (
                    "The solver couldn't reach a conclusive answer in time. "
                    "This usually means the school is very large - try generating "
                    "a smaller subset (e.g. one grade at a time) if this keeps happening."
                )

        db.commit()
        if timetable.status == "failed":
            _log_failed_generation(timetable, school_id)
        elif compromise:
            from app.services import problem_log
            problem_log.record(
                "generation_failed", "Generated with compromises: " + "; ".join(compromise["rules"])[:300],
                school_id=school_id, timetable_id=timetable.id, with_snapshot=True,
                detail={"reasons": compromise["reason"], "compromise": True},
            )
        # After the result is safely committed, and never allowed to undo it:
        # housekeeping failing is not a reason to report a generation as failed.
        try:
            _prune_old_timetables(db, school_id)
        except Exception as exc:  # noqa: BLE001
            sentry_sdk.capture_exception(exc)
            db.rollback()
    except Exception as exc:  # noqa: BLE001 - background job, must not crash silently
        # Report before the traceback is flattened into error_message below.
        # This runs on a background thread with no HTTP response to carry the
        # failure, so without this the only surviving trace of a solver crash
        # is str(exc) in a database column nobody is watching.
        sentry_sdk.capture_exception(exc)
        db.rollback()
        timetable = db.get(Timetable, timetable_id)
        if timetable is not None:
            timetable.status = "failed"
            timetable.error_message = f"Internal error during generation: {exc}"
            db.commit()
            _log_failed_generation(timetable, school_id)
    finally:
        db.close()


def _log_failed_generation(timetable: Timetable, school_id: int) -> None:
    """For the admin page's Problems list (app/services/problem_log.py),
    with the school's setup as it was, so the failure can be reproduced."""
    from app.services import problem_log
    lines = [l for l in (timetable.error_message or "").split("\n") if l.strip()]
    problem_log.record(
        "generation_failed", lines[0] if lines else "Generation failed",
        school_id=school_id, timetable_id=timetable.id, with_snapshot=True,
        detail={"reasons": lines, "solver_status": timetable.solver_status,
                "explanation": timetable.error_explanation},
    )


@router.post("/generate", response_model=TimetableOut, status_code=201)
def generate_timetable(school_id: int, keep_placed: bool = False, db: Session = Depends(get_db),
                       current_user: User = Depends(get_current_user)):
    """Kicks off generation and returns immediately with status=generating.
    Poll GET /api/timetables/{id} for the result.

    `keep_placed` fills the gaps around every lesson on the school's current
    version instead of rebuilding it. The result is a new version either way."""
    require_school_access(db, current_user, school_id, min_role="admin")
    _refuse_if_generating(db, school_id)
    # Generating is the heaviest work the server does, and every school shares
    # a few slots for it; far more than anyone needs while setting up.
    check_quota(f"generate:{school_id}", limit=30, window_seconds=3600)
    timetable = Timetable(school_id=school_id, status="generating",
                          version_number=versions.next_version_number(db, school_id))
    db.add(timetable)
    db.commit()
    db.refresh(timetable)

    thread = threading.Thread(
        target=_run_generation_job,
        args=(timetable.id, school_id, keep_placed),
        daemon=True,
    )
    thread.start()

    return _to_timetable_out(db, timetable)


def _refuse_if_generating(db: Session, school_id: int) -> None:
    """One at a time per school. A run whose thread died is marked failed
    first, so a restart mid-generation never leaves a school locked out."""
    for running in db.query(Timetable).filter(Timetable.school_id == school_id, Timetable.status == "generating"):
        _reap_if_dead(db, running)
        if running.status == "generating":
            raise HTTPException(
                status_code=409,
                detail="A timetable is already being generated for this school. Wait for it to finish.",
            )


@router.post("/blank", response_model=TimetableOut, status_code=201)
def start_blank(school_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """A new, empty version to build by hand. It becomes the one the school
    works from, and earlier versions stay on the Dashboard."""
    require_school_access(db, current_user, school_id, min_role="admin")
    _refuse_if_generating(db, school_id)
    timetable = Timetable(school_id=school_id, status="draft", solver_status="manual",
                          version_number=versions.next_version_number(db, school_id))
    db.add(timetable)
    db.flush()
    db.get(School, school_id).current_timetable_id = timetable.id
    db.commit()
    db.refresh(timetable)
    _prune_old_timetables(db, school_id)
    return _to_timetable_out(db, timetable)


@router.get("/lessons")
def list_lessons(school_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Every lesson the school's plan asks for and who can take it: the cards
    in the workspace. See app/services/lesson_placing.py."""
    require_school_access(db, current_user, school_id)
    return lesson_placing.lessons_for_school(db, school_id)


# When this server process started. A generation runs on a thread inside the
# process that started it, so one created before this moment belonged to a
# process that has since gone - a deploy or a restart - and will never finish.
_PROCESS_STARTED = datetime.now(timezone.utc)
# Longer than any real generation takes (the solve plus, when it fails, the
# search for which rule is to blame), with room to spare.
_GENERATION_GIVE_UP = timedelta(minutes=10)


def _reap_if_dead(db: Session, timetable: Timetable) -> None:
    """Mark a generation failed if its job can no longer be running.

    Without this the timetable stays "generating" forever and the tab polls
    a spinner that never stops - the job's thread died with the old process,
    so nothing is left to update the row."""
    if timetable.status != "generating":
        return
    made = _utc(timetable.created_at)
    now = datetime.now(timezone.utc)
    if made is not None and made >= _PROCESS_STARTED and now - made < _GENERATION_GIVE_UP:
        return
    timetable.status = "failed"
    timetable.error_message = (
        "This generation was interrupted - the server restarted while it was running, usually "
        "because an update was being deployed. Nothing was changed. Click Generate again."
        if made is None or made < _PROCESS_STARTED else
        "This generation took far longer than it should and was stopped. Click Generate again; "
        "if it happens again, contact support."
    )
    db.commit()


@router.get("/{timetable_id}", response_model=TimetableOut)
def get_timetable(timetable_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    timetable = db.get(Timetable, timetable_id)
    if not timetable:
        raise HTTPException(status_code=404, detail="Timetable not found")
    require_school_access(db, current_user, timetable.school_id)
    _reap_if_dead(db, timetable)
    return _to_timetable_out(db, timetable)


@router.get("", response_model=list[TimetableSummaryOut])
def list_timetables(school_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Every timetable this school has generated, WITHOUT their entries.

    Callers use this to find one timetable - the newest, or the draft - and
    then fetch that one by id. Returning entries here meant pulling every entry
    of every timetable ever generated, with resolved names, to read an id; see
    TimetableSummaryOut for what that cost.
    """
    require_school_access(db, current_user, school_id)
    # Columns only: not touching `.entries` leaves the relationship unloaded,
    # so no per-timetable query is issued for them.
    rows = db.query(Timetable).filter(Timetable.school_id == school_id).all()
    current = versions.current_version(db, school_id)
    current_id = current.id if current else None
    return [
        TimetableSummaryOut(
            id=t.id, school_id=t.school_id, status=t.status, solver_status=t.solver_status,
            error_message=t.error_message, error_explanation=t.error_explanation,
            version_number=t.version_number, name=t.name, created_at=t.created_at,
            is_current=t.id == current_id,
        )
        for t in rows
    ]


@router.post("/{timetable_id}/make-current", response_model=TimetableSummaryOut)
def make_current(timetable_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Open an older version: it becomes the one the school works from - shown
    and edited on the Timetable tab, exported, and used by the next Generate
    for its locked slots."""
    timetable = db.get(Timetable, timetable_id)
    if not timetable:
        raise HTTPException(status_code=404, detail="Timetable not found")
    require_school_access(db, current_user, timetable.school_id, min_role="admin")
    try:
        versions.set_current(db, timetable)
    except versions.VersionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return _summary(db, timetable)


@router.patch("/{timetable_id}", response_model=TimetableSummaryOut)
def rename_version(timetable_id: int, payload: TimetableVersionUpdate, db: Session = Depends(get_db),
                   current_user: User = Depends(get_current_user)):
    timetable = db.get(Timetable, timetable_id)
    if not timetable:
        raise HTTPException(status_code=404, detail="Timetable not found")
    require_school_access(db, current_user, timetable.school_id, min_role="admin")
    timetable.name = (payload.name or "").strip() or None
    db.commit()
    return _summary(db, timetable)


@router.delete("/{timetable_id}", status_code=204)
def delete_version(timetable_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    timetable = db.get(Timetable, timetable_id)
    if not timetable:
        raise HTTPException(status_code=404, detail="Timetable not found")
    require_school_access(db, current_user, timetable.school_id, min_role="admin")
    try:
        versions.delete_version(db, timetable)
    except versions.VersionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


def _summary(db: Session, t: Timetable) -> TimetableSummaryOut:
    current = versions.current_version(db, t.school_id)
    return TimetableSummaryOut(
        id=t.id, school_id=t.school_id, status=t.status, solver_status=t.solver_status,
        error_message=t.error_message, error_explanation=t.error_explanation,
        version_number=t.version_number, name=t.name, created_at=t.created_at,
        is_current=current is not None and current.id == t.id,
    )


def _check_slot_conflict(
    db: Session,
    timetable_id: int,
    class_group_id: int,
    new_period_id: int,
    new_teacher_id: int,
    new_room_id: int | None,
    exclude_entry_ids: set[int],
    check_class_group: bool = True,
) -> None:
    """
    Raises a 400 if placing (class_group_id, new_teacher_id, new_room_id)
    at new_period_id would double-book the class group, the teacher, or
    the room against some *other* entry already in this timetable at that
    period. `exclude_entry_ids` leaves out the entry (or entries, for a
    swap) being moved, so an entry doesn't conflict with its own old slot
    or with the other entry it's being swapped against.

    `check_class_group` is off when the entry is staying in its period and
    only its teacher or room is changing. A slot can legitimately hold several
    entries for one section - an elective block's options, a split lab's
    batches - and with the check on, giving one of them a different teacher
    was refused as the section being "already scheduled" in its own period.
    """
    siblings = (
        db.query(TimetableEntry)
        .filter(
            TimetableEntry.timetable_id == timetable_id,
            TimetableEntry.id.notin_(exclude_entry_ids),
            TimetableEntry.period_id == new_period_id,
        )
        .all()
    )
    for s in siblings:
        if check_class_group and s.class_group_id == class_group_id:
            raise HTTPException(
                status_code=400,
                detail="This class group already has something scheduled in that period.",
            )
        if new_teacher_id is not None and s.teacher_id == new_teacher_id:
            raise HTTPException(
                status_code=400,
                detail="This teacher is already scheduled in that period.",
            )
        if new_room_id is not None and s.room_id == new_room_id:
            raise HTTPException(
                status_code=400,
                detail="This room is already booked in that period.",
            )


@router.patch("/entries/{entry_id}", response_model=EntryUpdateOut)
def update_entry(entry_id: int, payload: TimetableEntryUpdate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """
    Manual editing of one already-generated slot: lock/unlock it, and/or
    move it to a different period/teacher/room by hand (used by
    TimetableTab.jsx's drag-to-move and lock toggle).

    Locking doesn't do anything by itself here - it's read back by
    app/services/solver.py the next time this school's timetable is
    regenerated, which forces that exact (class group, subject, teacher,
    period) combination to stay fixed instead of being re-solved. Editing
    is only allowed on a "draft" timetable (a completed, successful
    generation) - not one that's still generating or that failed, since
    there's nothing coherent to edit in those states.

    Conflict checking: any change to period_id/teacher_id/room_id is
    checked against every other entry already in this same timetable at
    the target period, so a manual move can't silently double-book the
    class group, the teacher, or the room. locked-only edits skip this
    check entirely since nothing about the schedule is actually moving.

    Note: this rejects moving a slot onto a period some *other* entry
    already occupies for the same class group - including when the intent
    was really "swap these two slots". Use POST
    /entries/{entry_id}/swap-with/{other_entry_id} for that instead; it's
    a different operation because it has to move both entries in one
    transaction to avoid a spurious conflict against each other.
    """
    entry = db.get(TimetableEntry, entry_id)
    if not entry:
        raise HTTPException(status_code=404, detail="Timetable entry not found")

    timetable = db.get(Timetable, entry.timetable_id)
    require_school_access(db, current_user, timetable.school_id, min_role="admin")
    if timetable.status != "draft":
        raise HTTPException(
            status_code=400,
            detail=f"This timetable isn't editable right now (status: {timetable.status}).",
        )

    data = payload.model_dump(exclude_unset=True)
    updated = _apply_entry_update(db, entry, data)
    return EntryUpdateOut(entries=[updated], violations=_violations_after_edit(db, timetable))


_NO_LESSONS_IN = {
    "break": "a break",
    "class_teacher": "the class teacher period",
    "zero": "the zero period",
}


def _check_lesson_slot(db: Session, period_id: int, class_group_id: int) -> None:
    """Refuse a lesson in a slot that has none: a break, the class teacher
    period, a zero period - including a zero period kept free for just this
    section's grade, which is an ordinary slot for everyone else."""
    period = db.get(Period, period_id)
    if period is None:
        raise HTTPException(status_code=404, detail="Period not found")
    if period.is_break:
        raise HTTPException(
            status_code=400,
            detail=f"Nothing can be scheduled in {_NO_LESSONS_IN.get(period.kind, 'a break')}.",
        )
    class_group = db.get(ClassGroup, class_group_id)
    grade = class_group.grade if class_group else None
    if period_id in zero_period_ids_for(db, period.school_id, grade):
        whose = grade or "this section"
        raise HTTPException(
            status_code=400,
            detail=f"That's {whose}'s zero period - no lessons are scheduled in it.",
        )
    if grade:
        school = db.get(School, period.school_id)
        all_periods = db.query(Period).filter(Period.school_id == period.school_id).all()
        if period_id in grade_off_period_ids(all_periods, school.grade_day_limits if school else None).get(grade, set()):
            raise HTTPException(
                status_code=400,
                detail=f"{grade}'s school day is over by then - no lessons are scheduled in it.",
            )


def _subject_frozen_name(entry: TimetableEntry, by_subject: dict, by_block: dict) -> str | None:
    """The frozen subject keeping this lesson fixed, if one is."""
    return by_subject.get((entry.class_group_id, entry.subject_id)) or (
        by_block.get((entry.class_group_id, entry.elective_block_id)) if entry.elective_block_id else None
    )


def _refuse_if_subject_frozen(db: Session, entries: list[TimetableEntry]) -> None:
    """A frozen subject's lessons don't change until it is unfrozen - nor
    anything moved with them, like the other lesson in a swap. See
    app/services/subject_freezing.py."""
    if not entries:
        return
    by_subject, by_block = frozen_lessons_index(db, entries[0].timetable.school_id)
    for entry in entries:
        name = _subject_frozen_name(entry, by_subject, by_block)
        if name:
            raise HTTPException(
                status_code=400,
                detail=f"{name} is frozen, so this lesson stays where it is. Unfreeze {name} to change it.",
            )


def _require_slot(db: Session, timetable: Timetable, class_group_id: int, *period_ids: int) -> None:
    """The section and periods a slot edit names are this timetable's school's.
    Checked before anything reads them, so another school's section can't be
    probed through the replies (its name, or whether it's frozen)."""
    require_in_school(db, ClassGroup, class_group_id, timetable.school_id, "Section")
    require_in_school(db, Period, list(period_ids), timetable.school_id, "Period")


def _refuse_if_frozen(db: Session, class_group_id: int) -> None:
    """A frozen section's timetable doesn't change - by drag, lock, swap or the
    edit box - until it is unfrozen. See app/services/freezing.py."""
    class_group = db.get(ClassGroup, class_group_id)
    if class_group is not None and class_group.frozen:
        name = f"{class_group.grade} {class_group.name}" if class_group.grade else class_group.name
        raise HTTPException(
            status_code=400,
            detail=f"{name} is frozen. Unfreeze it to change its timetable.",
        )


def _apply_entry_update(db: Session, entry: TimetableEntry, data: dict) -> TimetableEntryOut:
    """The actual mutation behind PATCH /entries/{id} - factored out so
    POST /timetables/{id}/edit-command (conversational editing) performs
    the EXACT same conflict-checked update instead of a second copy of
    this logic. Callers are responsible for auth/status checks; this just
    validates the slot and applies the change."""
    _refuse_if_frozen(db, entry.class_group_id)
    _refuse_if_subject_frozen(db, [entry])
    # The new teacher, room and period must be this school's own - see
    # require_in_school. Shared by the edit box, so it is checked here once.
    school_id = entry.timetable.school_id
    require_in_school(db, Teacher, data.get("teacher_id"), school_id, "Teacher")
    require_in_school(db, Room, data.get("room_id"), school_id, "Room")
    require_in_school(db, Period, data.get("period_id"), school_id, "Period")
    if "period_id" in data and entry.elective_block_id is not None \
            and data["period_id"] != entry.period_id:
        raise HTTPException(
            status_code=400,
            detail=(
                "This lesson is part of an elective block, whose subjects always run "
                "together. Move the whole block instead."
            ),
        )
    if "period_id" in data and data["period_id"] != entry.period_id:
        _check_lesson_slot(db, data["period_id"], entry.class_group_id)
    # A group taught to several sections is one lesson: its teacher, room and
    # lock are the same in every section, so a change to one is a change to all.
    copies = _group_copies(db, entry)
    for c in copies:
        _refuse_if_frozen(db, c.class_group_id)
    if "period_id" in data or "teacher_id" in data or "room_id" in data:
        new_period_id = data.get("period_id", entry.period_id)
        new_teacher_id = data.get("teacher_id", entry.teacher_id)
        new_room_id = data.get("room_id", entry.room_id)
        _check_slot_conflict(
            db, entry.timetable_id, entry.class_group_id,
            new_period_id, new_teacher_id, new_room_id,
            exclude_entry_ids={entry.id, *(c.id for c in copies)},
            check_class_group=new_period_id != entry.period_id,
        )

    for field, value in data.items():
        setattr(entry, field, value)
        if field in ("teacher_id", "room_id", "locked"):
            for c in copies:
                setattr(c, field, value)
    db.commit()
    db.refresh(entry)

    return _entry_out(db, entry)


@router.post("/entries/{entry_id}/swap-with/{other_entry_id}", response_model=EntryUpdateOut)
def swap_entries(entry_id: int, other_entry_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """
    Swaps two entries' periods in one transaction - what actually happens
    when you drag one filled slot in TimetableTab.jsx onto another filled
    slot. A plain PATCH .../period_id move would reject this: moving entry
    A into entry B's period looks like a double-booking until B has also
    moved out of the way, and PATCH only moves one entry at a time. Doing
    both moves together, in a single conflict check that excludes both
    entries from each other, avoids that false rejection while still
    catching a real conflict (e.g. either entry's teacher is already
    booked elsewhere at the other's period).

    Refuses to swap a locked entry - a lock means "don't move this until
    I unlock it", and a swap is a move just like a drag.
    """
    entry = db.get(TimetableEntry, entry_id)
    other = db.get(TimetableEntry, other_entry_id)
    if not entry or not other:
        raise HTTPException(status_code=404, detail="Timetable entry not found")
    timetable = db.get(Timetable, entry.timetable_id)
    require_school_access(db, current_user, timetable.school_id, min_role="admin")
    # Not found, the same as a missing one, so this can't confirm that an id
    # from another school exists.
    if entry.timetable_id != other.timetable_id:
        raise HTTPException(status_code=404, detail="Timetable entry not found")
    if timetable.status != "draft":
        raise HTTPException(
            status_code=400,
            detail=f"This timetable isn't editable right now (status: {timetable.status}).",
        )
    if entry.locked or other.locked:
        raise HTTPException(status_code=400, detail="Can't swap a locked slot - unlock it first.")
    if entry.period_id == other.period_id:
        raise HTTPException(status_code=400, detail="These are already in the same period.")

    return EntryUpdateOut(
        entries=_apply_entry_swap(db, entry, other),
        violations=_violations_after_edit(db, timetable),
    )


def _apply_entry_swap(db: Session, entry: TimetableEntry, other: TimetableEntry) -> list[TimetableEntryOut]:
    """The actual mutation behind POST /entries/{id}/swap-with/{id} - 
    factored out for the same reason as _apply_entry_update above.
    Callers are responsible for auth/status/locked/same-timetable checks."""
    if entry.elective_block_id is not None or other.elective_block_id is not None:
        raise HTTPException(
            status_code=400,
            detail=(
                "One of these lessons is part of an elective block, whose subjects always "
                "run together. Move the whole block instead."
            ),
        )
    _refuse_if_frozen(db, entry.class_group_id)
    _refuse_if_frozen(db, other.class_group_id)
    _refuse_if_subject_frozen(db, [entry, other])
    both_ids = {entry.id, other.id}
    _check_lesson_slot(db, other.period_id, entry.class_group_id)
    _check_lesson_slot(db, entry.period_id, other.class_group_id)
    _check_slot_conflict(
        db, entry.timetable_id, entry.class_group_id,
        other.period_id, entry.teacher_id, entry.room_id,
        exclude_entry_ids=both_ids,
    )
    _check_slot_conflict(
        db, other.timetable_id, other.class_group_id,
        entry.period_id, other.teacher_id, other.room_id,
        exclude_entry_ids=both_ids,
    )

    entry.period_id, other.period_id = other.period_id, entry.period_id
    db.commit()
    db.refresh(entry)
    db.refresh(other)

    return [_entry_out(db, entry), _entry_out(db, other)]


def _editable_timetable(db: Session, timetable_id: int, current_user: User) -> Timetable:
    timetable = db.get(Timetable, timetable_id)
    if not timetable:
        raise HTTPException(status_code=404, detail="Timetable not found")
    require_school_access(db, current_user, timetable.school_id, min_role="admin")
    if timetable.status != "draft":
        raise HTTPException(
            status_code=400,
            detail=f"This timetable isn't editable right now (status: {timetable.status}).",
        )
    return timetable


def _slot_entries(db: Session, timetable_id: int, class_group_id: int, period_id: int) -> list[TimetableEntry]:
    return (
        db.query(TimetableEntry)
        .filter(
            TimetableEntry.timetable_id == timetable_id,
            TimetableEntry.class_group_id == class_group_id,
            TimetableEntry.period_id == period_id,
        )
        .all()
    )


def _sections_moving_together(db: Session, timetable_id: int, class_group_id: int, *period_ids: int) -> list[int]:
    """The sections whose slots in these periods have to move as one: this
    one, plus every section sharing a block with it in either period - and,
    in turn, the sections those share a block with there."""
    sections = [class_group_id]
    i = 0
    while i < len(sections):
        sid = sections[i]
        i += 1
        for period_id in period_ids:
            block_ids = {e.elective_block_id for e in _slot_entries(db, timetable_id, sid, period_id)
                         if e.elective_block_id is not None}
            if not block_ids:
                continue
            for (other,) in db.query(TimetableEntry.class_group_id).filter(
                TimetableEntry.timetable_id == timetable_id,
                TimetableEntry.period_id == period_id,
                TimetableEntry.elective_block_id.in_(block_ids),
            ).distinct():
                if other not in sections:
                    sections.append(other)
    return sections


_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def _locked_slots_message(db: Session, entries: list[TimetableEntry]) -> str:
    """'Grade 12 B, Tuesday Period 3 (Physics) is locked ...' - one item per
    locked slot, so the person knows which cell to click."""
    slots: dict[tuple[int, int], list[str]] = {}
    for e in entries:
        names = slots.setdefault((e.class_group_id, e.period_id), [])
        subject = db.get(Subject, e.subject_id)
        if subject and subject.name not in names:
            names.append(subject.name)
    parts = []
    for (cg_id, period_id), subjects in slots.items():
        cg = db.get(ClassGroup, cg_id)
        period = db.get(Period, period_id)
        day = _WEEKDAYS[period.day_of_week] if period and 0 <= period.day_of_week < 7 else ""
        where = f"{day} {period.label}".strip() if period else "a period"
        name = (f"{cg.grade} {cg.name}" if cg.grade else cg.name) if cg else "another section"
        parts.append(f"{name}, {where} ({', '.join(subjects)})")
    many = len(parts) > 1
    return (
        f"Can't move this: {'; '.join(parts)} {'are' if many else 'is'} locked. "
        f"Click the red slot{'s' if many else ''} there to unlock, then move again."
    )


def _apply_slot_move(db: Session, timetable: Timetable, payload: SlotMove) -> list[TimetableEntry]:
    """The checks and the change behind move-slot, without committing, so
    move-chain can make several in one all-or-nothing transaction. Raises a
    400 naming the problem if the move isn't allowed."""
    _require_slot(db, timetable, payload.class_group_id, payload.from_period_id, payload.to_period_id)
    _refuse_if_frozen(db, payload.class_group_id)
    if payload.from_period_id == payload.to_period_id:
        raise HTTPException(status_code=400, detail="That's the same period.")
    for period_id in (payload.from_period_id, payload.to_period_id):
        period = db.get(Period, period_id)
        if not period or period.school_id != timetable.school_id:
            raise HTTPException(status_code=404, detail="Period not found")
        if period.is_break:
            raise HTTPException(
                status_code=400,
                detail=f"Nothing can be scheduled in {_NO_LESSONS_IN.get(period.kind, 'a break')}.",
            )

    # A block shared with other sections moves for all of them, and whatever
    # those sections have in the target period comes back the other way.
    sections = _sections_moving_together(
        db, timetable.id, payload.class_group_id, payload.from_period_id, payload.to_period_id,
    )
    source = [e for sid in sections for e in _slot_entries(db, timetable.id, sid, payload.from_period_id)]
    target = [e for sid in sections for e in _slot_entries(db, timetable.id, sid, payload.to_period_id)]
    if not source:
        raise HTTPException(status_code=400, detail="There's nothing in that slot to move.")
    _refuse_if_subject_frozen(db, source + target)
    for sid in sections:
        if sid != payload.class_group_id:
            _refuse_if_frozen(db, sid)
        if any(e.class_group_id == sid for e in source):
            _check_lesson_slot(db, payload.to_period_id, sid)
        if any(e.class_group_id == sid for e in target):
            _check_lesson_slot(db, payload.from_period_id, sid)
    locked = [e for e in source + target if e.locked]
    if locked:
        # Name the slot: with a shared block, the locked one is often in the
        # other section, which isn't on the screen the drag started from.
        raise HTTPException(status_code=400, detail=_locked_slots_message(db, locked))

    moving_ids = {e.id for e in source + target}
    for entry in source:
        _check_slot_conflict(db, timetable.id, entry.class_group_id, payload.to_period_id,
                             entry.teacher_id, entry.room_id, exclude_entry_ids=moving_ids)
    for entry in target:
        _check_slot_conflict(db, timetable.id, entry.class_group_id, payload.from_period_id,
                             entry.teacher_id, entry.room_id, exclude_entry_ids=moving_ids)

    for entry in source:
        entry.period_id = payload.to_period_id
    for entry in target:
        entry.period_id = payload.from_period_id
    db.flush()
    return source + target


@router.post("/{timetable_id}/move-slot", response_model=EntryUpdateOut)
def move_slot(
    timetable_id: int, payload: SlotMove, db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Move everything in one section's period to another, swapping with
    whatever is already there.

    The drag unit is the slot, not the entry. A slot can hold several entries
    - an elective block has one per option, a split lab one per batch - and
    they always move together: moving one alone would leave a block's options
    in different periods, which is no longer a block. Handling every case as
    "exchange two slots" covers a single lesson moving into an empty cell, two
    lessons swapping, and a block swapping with a lesson or with another block,
    with one set of checks.

    All-or-nothing. Every teacher and room arriving in a period is checked
    against everything already there that is not itself moving; if any one
    would double-book, nothing moves.
    """
    timetable = _editable_timetable(db, timetable_id, current_user)
    moved = _apply_slot_move(db, timetable, payload)
    db.commit()
    for entry in moved:
        db.refresh(entry)

    return EntryUpdateOut(
        entries=[_entry_out(db, e) for e in moved],
        violations=_violations_after_edit(db, timetable),
    )


@router.post("/{timetable_id}/lock-slot", response_model=EntryUpdateOut)
def lock_slot(
    timetable_id: int, payload: SlotLock, db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Lock or unlock a whole slot.

    A block is locked as a unit: locking two of its three options would pin
    the block's period anyway - they all run together - while leaving it
    unclear which teachers were meant to stay.
    """
    timetable = _editable_timetable(db, timetable_id, current_user)
    _require_slot(db, timetable, payload.class_group_id, payload.period_id)
    _refuse_if_frozen(db, payload.class_group_id)
    sections = _sections_moving_together(db, timetable.id, payload.class_group_id, payload.period_id)
    # A frozen section sharing the block is kept as it is either way; its own
    # copies aren't touched.
    frozen_ids = {cg.id for cg in db.query(ClassGroup).filter(ClassGroup.id.in_(sections), ClassGroup.frozen.is_(True))}
    entries = [e for sid in sections if sid not in frozen_ids or sid == payload.class_group_id
               for e in _slot_entries(db, timetable.id, sid, payload.period_id)]
    if not entries:
        raise HTTPException(status_code=400, detail="There's nothing in that slot to lock.")
    _refuse_if_subject_frozen(db, entries)
    if payload.locked and any(e.lab_batch is not None for e in entries):
        # The solver re-places every batch of a split lab on each regeneration
        # (see the lock handling in app/services/solver.py), so accepting the
        # lock would promise something the next generate would not keep.
        # Unlocking stays allowed, so an old lock can still be cleared.
        raise HTTPException(
            status_code=400,
            detail="Split labs can't be locked yet - regenerating re-places every batch.",
        )
    for entry in entries:
        entry.locked = payload.locked
    db.commit()
    for entry in entries:
        db.refresh(entry)
    return EntryUpdateOut(
        entries=[_entry_out(db, e) for e in entries],
        violations=_violations_after_edit(db, timetable),
    )


@router.post("/{timetable_id}/accept-compromise", response_model=TimetableOut)
def accept_compromise(timetable_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Keep a timetable made with compromises as it is: the notice that some
    rules were loosened is put away. The broken rules still show on the grid
    and the Constraints page, as for any rule a timetable breaks."""
    timetable = _editable_timetable(db, timetable_id, current_user)
    notes = dict(timetable.generation_notes or {})
    if not notes.get("compromise"):
        raise HTTPException(status_code=400, detail="This timetable wasn't made with compromises.")
    notes["compromise"] = {**notes["compromise"], "accepted": True}
    timetable.generation_notes = notes
    db.commit()
    db.refresh(timetable)
    return _to_timetable_out(db, timetable)


def _board(db: Session, timetable: Timetable, include_newer: bool = False):
    from app.services.slot_board import Board
    school_id = timetable.school_id
    cgs = {c.id: c for c in db.query(ClassGroup).filter(ClassGroup.school_id == school_id).all()}
    subjects = {s.id: s for s in db.query(Subject).filter(Subject.school_id == school_id).all()}
    teachers = {t.id: t for t in db.query(Teacher).filter(Teacher.school_id == school_id).all()}
    periods = {p.id: p for p in db.query(Period).filter(Period.school_id == school_id).all()}
    return Board(db, timetable, rules=_rule_setup(db, timetable, cgs, subjects, teachers, periods, include_newer))


@router.post("/{timetable_id}/move-targets")
def move_targets(
    timetable_id: int, payload: SlotTargets, db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Where a picked-up slot could be dropped, for colouring the grid while
    it is dragged: every other lesson period of the section, each one

        ok       - move-slot would accept it
        warn     - it would accept it, but a rule (or a teacher's marked
                   unavailability) would be broken
        blocked  - it would refuse, with the reason ("Vivek teaches 11 A then")

    The same checks as move_slot, run in memory (app/services/slot_board.py)
    for every target at once, and nothing is saved.
    """
    timetable = _editable_timetable(db, timetable_id, current_user)
    _require_slot(db, timetable, payload.class_group_id, payload.from_period_id)
    board = _board(db, timetable)
    src = payload.from_period_id
    if src not in board.periods:
        raise HTTPException(status_code=404, detail="Period not found")
    out = []
    for p in board.periods.values():
        if p.is_break or p.id == src:
            continue
        v = board.judge(payload.class_group_id, src, p.id)
        out.append({"period_id": p.id, "status": v.status, "reason": v.reason})
    return {"from_period_id": src, "targets": out}


@router.post("/{timetable_id}/forecast")
def forecast(
    timetable_id: int, payload: ForecastRequest, db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Which rules this teacher's lessons would break in each period, asked
    for when the teacher is selected so the colours are ready before a lesson
    is picked up. Nothing is saved."""
    timetable = _editable_timetable(db, timetable_id, current_user)
    require_in_school(db, Teacher, [payload.teacher_id], timetable.school_id, "teacher")
    return lesson_placing.forecast(db, timetable, _board(db, timetable, include_newer=True), payload.teacher_id)


def _refuse_if_taken(db: Session, timetable: Timetable, section_id: int, period_id: int, teacher_ids: list[int]) -> None:
    """The section has to be free then, and so do these teachers."""
    here = db.query(TimetableEntry).filter(
        TimetableEntry.timetable_id == timetable.id, TimetableEntry.period_id == period_id,
    ).all()
    if any(e.class_group_id == section_id for e in here):
        raise HTTPException(status_code=400, detail="This section already has a lesson in that period.")
    for e in here:
        if e.teacher_id is not None and e.teacher_id in teacher_ids:
            teacher = db.get(Teacher, e.teacher_id)
            raise HTTPException(status_code=400, detail=f"{teacher.name} is already teaching in that period.")


def _place_subject(db: Session, timetable: Timetable, payload: LessonPlace, period: Period) -> list[TimetableEntry]:
    require_in_school(db, ClassGroup, [payload.class_group_id], timetable.school_id, "section")
    require_in_school(db, Subject, [payload.subject_id], timetable.school_id, "subject")
    requirement = db.query(SubjectRequirement).filter(
        SubjectRequirement.class_group_id == payload.class_group_id,
        SubjectRequirement.subject_id == payload.subject_id,
    ).first()
    if requirement is None:
        raise HTTPException(status_code=400, detail="This section's plan doesn't include that subject.")
    section, subject = db.get(ClassGroup, payload.class_group_id), db.get(Subject, payload.subject_id)
    if (subject.lab_batch_count or 1) > 1:
        raise HTTPException(status_code=400, detail="Split labs are placed by Generate, since each batch needs its own teacher.")
    existing = db.query(TimetableEntry).filter(
        TimetableEntry.timetable_id == timetable.id,
        TimetableEntry.class_group_id == payload.class_group_id,
        TimetableEntry.subject_id == payload.subject_id,
    ).all()
    if len(existing) >= requirement.periods_per_week:
        raise HTTPException(status_code=400, detail=f"All of {section.name}'s {subject.name} lessons are placed already.")
    holder = next((e.teacher_id for e in existing if e.teacher_id is not None), None)
    if holder is not None and holder != payload.teacher_id:
        raise HTTPException(status_code=400, detail=f"{db.get(Teacher, holder).name} already teaches this subject in this section.")
    lesson = next(
        (x for x in lesson_placing.lessons_for_school(db, timetable.school_id) if x["key"] == f"r{requirement.id}"), None,
    )
    if lesson is None or payload.teacher_id not in lesson["teacher_ids"]:
        raise HTTPException(status_code=400, detail="That teacher isn't set up to teach this subject in this section.")
    if lesson["frozen"]:
        raise HTTPException(status_code=400, detail=f"{lesson['frozen']} is frozen.")
    _refuse_if_frozen(db, payload.class_group_id)
    _check_lesson_slot(db, period.id, payload.class_group_id)
    _refuse_if_taken(db, timetable, payload.class_group_id, period.id, [payload.teacher_id])
    entry = TimetableEntry(
        timetable_id=timetable.id, class_group_id=payload.class_group_id, subject_id=payload.subject_id,
        teacher_id=payload.teacher_id, period_id=period.id, assistant_teacher_id=requirement.assistant_teacher_id,
        room_id=lesson_placing.room_for(db, timetable, subject, section, period.id, set()),
    )
    db.add(entry)
    return [entry]


def _place_block(db: Session, timetable: Timetable, payload: LessonPlace, period: Period) -> list[TimetableEntry]:
    require_in_school(db, ElectiveBlock, [payload.block_id], timetable.school_id, "block")
    lesson = next(
        (x for x in lesson_placing.lessons_for_school(db, timetable.school_id) if x["key"] == f"b{payload.block_id}"), None,
    )
    if lesson is None or payload.teacher_id not in lesson["teacher_ids"]:
        raise HTTPException(status_code=400, detail="That teacher isn't set up to teach in this block.")
    if lesson["frozen"]:
        raise HTTPException(status_code=400, detail=f"{lesson['frozen']} is frozen.")
    existing = db.query(TimetableEntry).filter(
        TimetableEntry.timetable_id == timetable.id, TimetableEntry.elective_block_id == payload.block_id,
    ).all()
    if len({e.period_id for e in existing}) >= lesson["periods_per_week"]:
        raise HTTPException(status_code=400, detail=f"All of {lesson['label']}'s lessons are placed already.")
    for sid in lesson["section_ids"]:
        _refuse_if_frozen(db, sid)
        _check_lesson_slot(db, period.id, sid)
    busy = {e.teacher_id for e in db.query(TimetableEntry).filter(
        TimetableEntry.timetable_id == timetable.id, TimetableEntry.period_id == period.id,
    ) if e.teacher_id is not None}
    # Each group keeps the teacher it already has. Otherwise the plan's choice,
    # then the teacher doing the dragging, then anyone qualified who's free. A
    # group with nobody free is placed with no teacher yet, as the solver does.
    chosen: dict[int, int | None] = {}
    used: set[int] = set()
    for option in lesson["options"]:
        held = next((e.teacher_id for e in existing if e.elective_option_id == option["option_id"] and e.teacher_id), None)
        fixed = held or option["preferred_teacher_id"]
        if fixed:
            chosen[option["option_id"]] = fixed
            used.add(fixed)
    if payload.teacher_id not in used:
        for option in lesson["options"]:
            if option["option_id"] not in chosen and payload.teacher_id in option["teacher_ids"]:
                chosen[option["option_id"]] = payload.teacher_id
                used.add(payload.teacher_id)
                break
    if payload.teacher_id not in used:
        raise HTTPException(status_code=400, detail="Another teacher already teaches that group in this block.")
    for option in lesson["options"]:
        if option["option_id"] not in chosen:
            pick = next((t for t in option["teacher_ids"] if t not in busy and t not in used), None)
            chosen[option["option_id"]] = pick
            if pick is not None:
                used.add(pick)
    for sid in lesson["section_ids"]:
        _refuse_if_taken(db, timetable, sid, period.id, [t for t in chosen.values() if t])
    subjects = {s.id: s for s in db.query(Subject).filter(Subject.school_id == timetable.school_id).all()}
    sections = {c.id: c for c in db.query(ClassGroup).filter(ClassGroup.id.in_(lesson["section_ids"])).all()}
    rooms: set[int] = set()
    made = []
    for option in lesson["options"]:
        members = option["section_ids"]
        if not members:
            continue
        room = lesson_placing.room_for(db, timetable, subjects.get(option["subject_id"]), sections[members[0]], period.id, rooms)
        if room:
            rooms.add(room)
        for sid in members:
            made.append(TimetableEntry(
                timetable_id=timetable.id, class_group_id=sid, subject_id=option["subject_id"],
                teacher_id=chosen[option["option_id"]], period_id=period.id, room_id=room,
                elective_block_id=payload.block_id, elective_option_id=option["option_id"],
            ))
    db.add_all(made)
    return made


@router.post("/{timetable_id}/place-lesson", response_model=EntryUpdateOut)
def place_lesson(
    timetable_id: int, payload: LessonPlace, db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Put one lesson on the timetable by hand. Refused if it would put a
    teacher, a section or a frozen lesson in two places; a rule it breaks is
    allowed, and comes back in `violations`, as for a move."""
    timetable = _editable_timetable(db, timetable_id, current_user)
    require_in_school(db, Period, [payload.period_id], timetable.school_id, "period")
    require_in_school(db, Teacher, [payload.teacher_id], timetable.school_id, "teacher")
    period = db.get(Period, payload.period_id)
    if period.is_break:
        raise HTTPException(status_code=400, detail=f"Nothing can be scheduled in {_NO_LESSONS_IN.get(period.kind, 'a break')}.")
    if payload.block_id is not None:
        made = _place_block(db, timetable, payload, period)
    elif payload.class_group_id is not None and payload.subject_id is not None:
        made = _place_subject(db, timetable, payload, period)
    else:
        raise HTTPException(status_code=400, detail="Say which lesson to place.")
    db.commit()
    for entry in made:
        db.refresh(entry)
    db.refresh(timetable)
    return EntryUpdateOut(entries=[_entry_out(db, e) for e in made], violations=_violations_after_edit(db, timetable))


@router.post("/{timetable_id}/remove-slot", response_model=EntryUpdateOut)
def remove_slot(
    timetable_id: int, payload: SlotRemove, db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Take a slot off the timetable, back to the lesson cards. A block goes
    for every section sharing it. Frozen and locked lessons stay."""
    timetable = _editable_timetable(db, timetable_id, current_user)
    _require_slot(db, timetable, payload.class_group_id, payload.period_id)
    sections = _sections_moving_together(db, timetable.id, payload.class_group_id, payload.period_id)
    entries = [e for sid in sections for e in _slot_entries(db, timetable.id, sid, payload.period_id)]
    if not entries:
        raise HTTPException(status_code=400, detail="There's nothing in that slot to take off.")
    for sid in sections:
        _refuse_if_frozen(db, sid)
    _refuse_if_subject_frozen(db, entries)
    locked = [e for e in entries if e.locked]
    if locked:
        raise HTTPException(status_code=400, detail=_locked_slots_message(db, locked))
    removed = [e.id for e in entries]
    for entry in entries:
        db.delete(entry)
    db.commit()
    db.refresh(timetable)
    return EntryUpdateOut(entries=[], removed_ids=removed, violations=_violations_after_edit(db, timetable))


@router.post("/{timetable_id}/restore-slot", response_model=EntryUpdateOut)
def restore_slot(
    timetable_id: int, payload: SlotRestore, db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Put lessons back as they were, undoing remove-slot. All or nothing:
    refused if something else has taken the place since."""
    timetable = _editable_timetable(db, timetable_id, current_user)
    if not payload.entries:
        raise HTTPException(status_code=400, detail="Nothing to put back.")
    school_id = timetable.school_id
    require_in_school(db, ClassGroup, [e.class_group_id for e in payload.entries], school_id, "section")
    require_in_school(db, Subject, [e.subject_id for e in payload.entries], school_id, "subject")
    require_in_school(db, Period, [e.period_id for e in payload.entries], school_id, "period")
    people = [t for e in payload.entries for t in (e.teacher_id, e.assistant_teacher_id) if t is not None]
    if people:
        require_in_school(db, Teacher, people, school_id, "teacher")
    rooms = [e.room_id for e in payload.entries if e.room_id is not None]
    if rooms:
        require_in_school(db, Room, rooms, school_id, "room")
    blocks = [e.elective_block_id for e in payload.entries if e.elective_block_id is not None]
    if blocks:
        require_in_school(db, ElectiveBlock, blocks, school_id, "block")
    for e in payload.entries:
        _refuse_if_frozen(db, e.class_group_id)
        _check_lesson_slot(db, e.period_id, e.class_group_id)
        _check_slot_conflict(db, timetable.id, e.class_group_id, e.period_id, e.teacher_id, e.room_id, exclude_entry_ids=set())
    made = [TimetableEntry(timetable_id=timetable.id, **e.model_dump()) for e in payload.entries]
    db.add_all(made)
    db.commit()
    for entry in made:
        db.refresh(entry)
    db.refresh(timetable)
    return EntryUpdateOut(entries=[_entry_out(db, e) for e in made], violations=_violations_after_edit(db, timetable))


@router.post("/{timetable_id}/suggest-move")
def suggest_move(
    timetable_id: int, payload: SlotMove, db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """A blocked move, made possible: "Physics can't go to Tue P3 because
    Vivek teaches 11 A then. Move 11 A's Physics from Tue P3 to Wed P2 as
    well?" Tries moving the lesson in the way (and the one in its way) to
    every other period, up to three moves in all. Nothing is saved - apply
    one with move-chain."""
    timetable = _editable_timetable(db, timetable_id, current_user)
    _require_slot(db, timetable, payload.class_group_id, payload.from_period_id, payload.to_period_id)
    board = _board(db, timetable)
    if payload.from_period_id not in board.periods or payload.to_period_id not in board.periods:
        raise HTTPException(status_code=404, detail="Period not found")
    verdict, suggestions = board.suggest(payload.class_group_id, payload.from_period_id, payload.to_period_id)
    if verdict.status == "blocked":
        from app.services import problem_log
        problem_log.record(
            "move_blocked", verdict.reason, school_id=timetable.school_id, user_id=current_user.id,
            timetable_id=timetable.id,
            detail={"section": board.label(payload.class_group_id),
                    "from": board.when(payload.from_period_id), "to": board.when(payload.to_period_id),
                    "lesson": board.slot_name(payload.class_group_id, payload.from_period_id),
                    "fixes_found": len(suggestions)},
        )
    return {
        "status": verdict.status,
        "reason": verdict.reason,
        "suggestions": [
            {
                "status": s.status, "summary": s.summary, "warnings": s.warnings,
                "steps": [{"class_group_id": st.class_group_id, "from_period_id": st.from_period_id,
                           "to_period_id": st.to_period_id, "text": st.text} for st in s.steps],
            }
            for s in suggestions
        ],
    }


@router.post("/{timetable_id}/move-chain", response_model=EntryUpdateOut)
def move_chain(
    timetable_id: int, payload: SlotMoveChain, db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Several slot moves in order, all or nothing - a suggested fix applied.
    Each is checked exactly as move-slot checks it, against the board as the
    moves before it left it; if any is refused, none happen."""
    timetable = _editable_timetable(db, timetable_id, current_user)
    if not payload.steps:
        raise HTTPException(status_code=400, detail="Nothing to move.")
    touched: dict[int, TimetableEntry] = {}
    try:
        for n, step in enumerate(payload.steps, start=1):
            try:
                for e in _apply_slot_move(db, timetable, step):
                    touched[e.id] = e
            except HTTPException as exc:
                prefix = f"Move {n} of {len(payload.steps)} can't be made: " if len(payload.steps) > 1 else ""
                raise HTTPException(status_code=exc.status_code, detail=f"{prefix}{exc.detail}") from exc
    except HTTPException:
        db.rollback()
        raise
    db.commit()
    for e in touched.values():
        db.refresh(e)
    return EntryUpdateOut(
        entries=[_entry_out(db, e) for e in touched.values()],
        violations=_violations_after_edit(db, timetable),
    )


def _entry_out(db: Session, entry: TimetableEntry) -> TimetableEntryOut:
    """Builds a single TimetableEntryOut with human-readable names, same
    lookups as _to_timetable_out but for one entry - used by the PATCH
    endpoint so it doesn't have to rebuild the whole timetable's entry
    list just to return the one row that changed."""
    school_id = entry.timetable.school_id

    def own(model, row_id):
        # Only this school's rows are named, whatever the entry points at.
        row = db.get(model, row_id) if row_id is not None else None
        return row if row is not None and row.school_id == school_id else None

    class_group = own(ClassGroup, entry.class_group_id)
    subject = own(Subject, entry.subject_id)
    teacher = own(Teacher, entry.teacher_id)
    period = own(Period, entry.period_id)
    room = own(Room, entry.room_id)
    return TimetableEntryOut(
        id=entry.id,
        class_group_id=entry.class_group_id,
        class_group_name=class_group.name if class_group else "?",
        subject_id=entry.subject_id,
        subject_name=subject.name if subject else "?",
        teacher_id=entry.teacher_id,
        teacher_name=teacher.name if teacher else None,
        period_id=entry.period_id,
        period_label=period.label if period else None,
        day_of_week=period.day_of_week if period else 0,
        order=period.order if period else 0,
        room_id=entry.room_id,
        room_name=room.name if room else None,
        locked=entry.locked,
        lab_batch=entry.lab_batch,
        elective_block_id=entry.elective_block_id,
        elective_block_name=(
            block.name if (block := db.get(ElectiveBlock, entry.elective_block_id)) else None
        ) if entry.elective_block_id else None,
        subject_frozen=_subject_frozen_name(entry, *frozen_lessons_index(db, entry.timetable.school_id)) is not None,
        elective_option_id=entry.elective_option_id,
        elective_option_label=(
            option.label if (option := db.get(ElectiveOption, entry.elective_option_id)) else None
        ) if entry.elective_option_id else None,
        **_shared_with(
            entry,
            _group_sections([entry, *_group_copies(db, entry)]),
            {cg.id: cg for cg in db.query(ClassGroup).filter(
                ClassGroup.id.in_([c.class_group_id for c in _group_copies(db, entry)])
            ).all()},
        ),
    )


@router.post("/{timetable_id}/edit-command", response_model=EditCommandResponse)
def edit_command(timetable_id: int, payload: EditCommandRequest, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """
    Conversational counterpart to drag-and-drop editing: plain-English
    text (e.g. "move Grade 8's Math to period 2 on Wednesdays", "lock
    Mrs. Sharma's Monday classes") is resolved via
    app/services/edit_command_parser.py into one of the same lock/move/
    swap operations the PATCH/swap-with endpoints perform, and applied
    through the exact same conflict-checked mutation functions
    (_apply_entry_update / _apply_entry_swap below) - this endpoint never
    mutates anything on its own, it only decides WHICH of those two
    functions to call and with what arguments.

    Unlike constraint parsing, there's no non-LLM fallback here (see
    edit_command_parser.py's module docstring for why): if no
    ANTHROPIC_API_KEY is configured, or the call fails for any reason,
    this returns 503 telling the admin to use drag-and-drop instead of
    silently doing nothing. Every id the model returns is re-validated
    against this timetable's actual entries/periods/teachers before use - 
    a hallucinated id is treated as an ordinary "couldn't resolve that"
    failure (422), never trusted.
    """
    timetable = db.get(Timetable, timetable_id)
    if not timetable:
        raise HTTPException(status_code=404, detail="Timetable not found")
    require_school_access(db, current_user, timetable.school_id, min_role="admin")
    if timetable.status != "draft":
        raise HTTPException(
            status_code=400,
            detail=f"This timetable isn't editable right now (status: {timetable.status}).",
        )
    # Sends the timetable's entries as context on every call, so this is a
    # larger prompt than constraint parsing and worth its own allowance.
    check_ai_quota("llm-edit", current_user.id, per_hour=40)
    plans.require_ai(db, db.get(School, timetable.school_id))

    entries = db.query(TimetableEntry).filter(TimetableEntry.timetable_id == timetable_id).all()
    if not entries:
        raise HTTPException(status_code=400, detail="This timetable has no entries to edit yet.")

    class_groups = {c.id: c for c in db.query(ClassGroup).filter(ClassGroup.school_id == timetable.school_id).all()}
    subjects = {s.id: s for s in db.query(Subject).filter(Subject.school_id == timetable.school_id).all()}
    teachers = {t.id: t for t in db.query(Teacher).filter(Teacher.school_id == timetable.school_id).all()}
    periods = {p.id: p for p in db.query(Period).filter(Period.school_id == timetable.school_id).all()}
    numbers = lesson_numbers(periods.values())

    def _class_group_label(cg) -> str:
        return f"{cg.grade} - {cg.name}" if cg.grade else cg.name

    entries_context = [
        {
            "id": e.id,
            "class_group_name": _class_group_label(class_groups[e.class_group_id]) if e.class_group_id in class_groups else "?",
            "subject_name": subjects[e.subject_id].name if e.subject_id in subjects else "?",
            "teacher_name": teachers[e.teacher_id].name if e.teacher_id in teachers else None,
            "day_of_week": periods[e.period_id].day_of_week if e.period_id in periods else None,
            # The number a person says - "period 5" is the fifth lesson, with
            # breaks and the class teacher period between numbers.
            "period_number": numbers.get(e.period_id),
            "period_label": periods[e.period_id].label if e.period_id in periods else None,
            "locked": e.locked,
        }
        for e in entries
    ]
    # Lesson slots only: a lesson can't be moved into a break or the class
    # teacher period, so offering them would only invite a refused edit.
    periods_context = [
        {"id": p.id, "day_of_week": p.day_of_week, "period_number": numbers[p.id], "label": p.label}
        for p in periods.values() if p.id in numbers
    ]
    teachers_context = [{"id": t.id, "name": t.name} for t in teachers.values()]

    parsed = parse_edit_command_llm(payload.text, entries_context, periods_context, teachers_context)
    if parsed is None:
        raise HTTPException(
            status_code=503,
            detail="Conversational editing isn't available right now - try dragging the entry instead.",
        )

    action = parsed.get("action")
    description = parsed.get("description") or "Edit applied."
    unresolved_detail = "Couldn't confidently resolve that - try rephrasing, or use drag-and-drop."

    if action == "unresolved" or action not in ("move", "lock", "unlock", "swap"):
        raise HTTPException(status_code=422, detail=description or unresolved_detail)

    entry = next((e for e in entries if e.id == parsed.get("entry_id")), None)
    if entry is None:
        raise HTTPException(status_code=422, detail=unresolved_detail)

    if action in ("lock", "unlock"):
        updated = _apply_entry_update(db, entry, {"locked": action == "lock"})
        return EditCommandResponse(action=action, description=description, entries=[updated],
                                  violations=_violations_after_edit(db, timetable))

    if action == "move":
        if entry.locked:
            raise HTTPException(status_code=400, detail="That slot is locked - unlock it first.")
        target_period_id = parsed.get("target_period_id")
        if target_period_id not in periods:
            raise HTTPException(status_code=422, detail=unresolved_detail)
        data = {"period_id": target_period_id}
        target_teacher_id = parsed.get("target_teacher_id")
        if target_teacher_id is not None:
            if target_teacher_id not in teachers:
                raise HTTPException(status_code=422, detail=unresolved_detail)
            data["teacher_id"] = target_teacher_id
        updated = _apply_entry_update(db, entry, data)
        return EditCommandResponse(action=action, description=description, entries=[updated],
                                  violations=_violations_after_edit(db, timetable))

    # action == "swap"
    other = next((e for e in entries if e.id == parsed.get("other_entry_id")), None)
    if other is None:
        raise HTTPException(status_code=422, detail=unresolved_detail)
    if entry.locked or other.locked:
        raise HTTPException(status_code=400, detail="Can't swap a locked slot - unlock it first.")
    if entry.period_id == other.period_id:
        raise HTTPException(status_code=400, detail="These are already in the same period.")
    updated = _apply_entry_swap(db, entry, other)
    return EditCommandResponse(action=action, description=description, entries=updated,
                               violations=_violations_after_edit(db, timetable))


_EXPORT_CONTENT_TYPES = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pdf": "application/pdf",
}


def _ids(text: str | None) -> set[int]:
    """"3,7,12" -> {3, 7, 12}; anything that isn't a number is ignored."""
    return {int(x) for x in (text or "").split(",") if x.strip().isdigit()}


def _export_selection(db: Session, timetable: Timetable, sections: str | None, teachers: str | None,
                      categories: str | None, parts: str | None) -> tuple[dict | None, str]:
    """Which pages an export holds, and a name for the file. Nothing chosen:
    the whole school (None). A school category ("primary", "middle"...) adds
    its sections and every teacher who teaches them or is their class teacher.
    `parts` keeps only class timetables ("classes") or teacher timetables
    ("teachers"); both by default."""
    from app.services.school_categories import CATEGORY_KEYS, CATEGORY_LABELS, category_of

    want_sections, want_teachers = _ids(sections), _ids(teachers)
    cats = [c for c in (categories or "").split(",") if c in CATEGORY_KEYS]
    parts = parts if parts in ("classes", "teachers") else "both"
    if not (want_sections or want_teachers or cats) and parts == "both":
        return None, ""

    school = db.get(School, timetable.school_id)
    all_sections = db.query(ClassGroup).filter(ClassGroup.school_id == timetable.school_id).all()
    all_teachers = {t.id for t in db.query(Teacher.id).filter(Teacher.school_id == timetable.school_id)}
    whole = not (want_sections or want_teachers or cats)
    if whole:
        want_sections, want_teachers = {c.id for c in all_sections}, set(all_teachers)
    if cats:
        overrides = (school.grade_categories if school else None) or {}
        in_cats = {c.id for c in all_sections if category_of(c.grade, overrides) in cats}
        want_sections |= in_cats
        want_teachers |= {e.teacher_id for e in timetable.entries if e.class_group_id in in_cats and e.teacher_id}
        want_teachers |= {c.class_teacher_id for c in all_sections if c.id in in_cats and c.class_teacher_id}
    sections_here = {c.id for c in all_sections}
    only = {"sections": want_sections & sections_here if parts != "teachers" else set(),
            "teachers": want_teachers & all_teachers if parts != "classes" else set()}
    if not (only["sections"] or only["teachers"]):
        raise HTTPException(status_code=400, detail="Nothing to export: choose at least one class or teacher.")
    if cats and not _ids(sections) and not _ids(teachers):
        name = "_".join(CATEGORY_LABELS[c] for c in cats)
    elif whole:
        name = "whole_school"
    elif len(only["sections"]) + len(only["teachers"]) == 1:
        if only["sections"]:
            cg = next(c for c in all_sections if c.id in only["sections"])
            name = f"{cg.grade}_{cg.name}" if cg.grade else cg.name
        else:
            name = db.get(Teacher, next(iter(only["teachers"]))).name
    else:
        name = "selection"
    if parts != "both":
        name += f"_{parts}"
    safe = "".join(ch if ch.isalnum() else "_" for ch in name).strip("_") or "selection"
    return only, safe


@router.get("/{timetable_id}/export")
def export_timetable(
    timetable_id: int,
    format: str = "xlsx",
    class_group_id: int | None = None,
    student_combinations: bool = False,
    # False leaves the Rivelle name off the page - a paid-plan option.
    branding: bool = True,
    # Part of the school only: section ids, teacher ids, school categories
    # (comma-separated), and which kind of page - see _export_selection.
    sections: str | None = None,
    teachers: str | None = None,
    categories: str | None = None,
    parts: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Downloads a printable version of a generated timetable - one sheet
    (Excel) or page (PDF) per section, followed by one per teacher, so
    the same file can be handed to a class or a teacher. See
    app/services/export.py for how the grids are built; both formats
    share the same underlying data so they can't disagree with each other
    or with what the Timetable tab shows on screen.
    """
    if format not in _EXPORT_CONTENT_TYPES:
        raise HTTPException(status_code=400, detail="format must be 'xlsx' or 'pdf'")

    timetable = db.get(Timetable, timetable_id)
    if not timetable:
        raise HTTPException(status_code=404, detail="Timetable not found")
    require_school_access(db, current_user, timetable.school_id)
    if timetable.status != "draft":
        raise HTTPException(
            status_code=400,
            detail=f"This timetable isn't ready to export yet (status: {timetable.status}).",
        )
    if not branding:
        school = db.get(School, timetable.school_id)
        if school is not None and not plans.clean_exports(school):
            raise plans.plan_limit(
                "Exporting without the Rivelle watermark is part of every paid plan. "
                "Choose a plan in Settings > Plan & billing."
            )

    if student_combinations:
        # One timetable per combination of elective choices, for one section -
        # what a student actually attends. A separate, deliberate export rather
        # than part of the whole-school one, which would otherwise grow by a
        # page per combination per section.
        if class_group_id is None:
            raise HTTPException(status_code=400, detail="Choose a section to export student timetables for.")
        class_group = db.get(ClassGroup, class_group_id)
        if not class_group or class_group.school_id != timetable.school_id:
            raise HTTPException(status_code=404, detail="Section not found")
        try:
            combinations = combinations_for(db, class_group.id)
        except TooManyCombinations as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        if not combinations:
            raise HTTPException(
                status_code=400,
                detail="This section has no elective blocks, so its timetable is the same for every student.",
            )
        build = build_student_excel if format == "xlsx" else build_student_pdf
        content = build(db, timetable, class_group, combinations, branded=branding)
        label = (f"{class_group.grade}_{class_group.name}" if class_group.grade else class_group.name)
        safe = "".join(c if c.isalnum() else "_" for c in label).strip("_") or "section"
        filename = f"student_timetables_{safe}.{format}"
    else:
        only, scope = _export_selection(db, timetable, sections, teachers, categories, parts)
        build = build_excel if format == "xlsx" else build_pdf
        content = build(db, timetable, branded=branding, only=only)
        filename = f"timetable_{scope}.{format}" if scope else f"timetable_{timetable_id}.{format}"
    return Response(
        content=content,
        media_type=_EXPORT_CONTENT_TYPES[format],
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
