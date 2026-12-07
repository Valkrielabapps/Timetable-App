import logging
import re
import time
from dataclasses import dataclass, field

from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.core.access import require_school_access
from app.core.rate_limit import check_ai_quota
from app.core.auth import get_current_user
from app.core.database import get_db
from app.models.school import ClassGroup, Constraint, Period, School, Subject, Teacher
from app.services import aliases as school_aliases, plans, rule_events, rule_questions
from app.services.rule_splitter import split_rules
from app.services.rule_text_hints import typed_short_forms
from app.models.user import User
from app.schemas.constraint import (
    ConstraintBatchParseRequest,
    ConstraintConfirmRequest,
    ConstraintCreate,
    ConstraintInterpretRequest,
    ConstraintInterpretResponse,
    ConstraintOut,
    ConstraintParseRequest,
    ConstraintParseResponse,
    ConstraintReparseRequest,
    ConstraintUpdate,
)
from app.services import constraint_parser as regex_parser
from app.services.constraint_about import about as constraint_about
from app.services.constraint_ir import IRError, referenced_names, rule_from_dict, rule_to_dict
from app.services.constraint_ir_english import render as render_rule
from app.services.llm_constraint_parser import (
    ParsedConstraint,
    parse_constraint_llm,
    parse_constraints_batch_llm,
)
from app.services.llm_ir_parser import parse_rule_llm
from app.services.timetable_structure import lesson_numbers

router = APIRouter(prefix="/api/constraints", tags=["constraints"])
logger = logging.getLogger(__name__)


def _is_enforced(constraint: Constraint) -> bool:
    """Whether this constraint row is actually read by the solver - see
    app/services/solver.py. Kept in one place so the API response
    (ConstraintOut.enforced) and the /parse endpoint agree, instead of two
    copies of this logic drifting apart.

    Always a real bool: several checks below are `a and (b or c.get(...))`,
    which hands back None or [] rather than False when a list is missing or
    empty - and ConstraintOut refuses anything but a bool, which turned one
    oddly-parsed availability rule into a 500 for a whole batch."""
    return bool(_is_enforced_raw(constraint))


def _is_enforced_raw(constraint: Constraint):
    p = constraint.parameters or {}
    if constraint.type == "ir":
        # An IR rule is compiled and run by the solver whatever its shape, so
        # "is this applied" reduces to "is it still a valid rule". The names it
        # references were checked against the school when it was confirmed; if
        # one is deleted later the solver reports it on the timetable rather
        # than here, since this function has no school to check against.
        try:
            rule_from_dict(p)
        except IRError:
            return False
        return True
    if constraint.type == "workload_limit":
        return "teacher_id" in p and "max_periods_per_week" in p
    if constraint.type == "availability":
        return "teacher_id" in p and (
            "day_of_week" in p or p.get("period_numbers") or p.get("period_orders")
        )
    if constraint.type in ("no_subject_period", "require_subject_period"):
        return "subject_id" in p and p.get("position") in ("first", "last")
    if constraint.type in ("no_subject_day", "require_subject_day"):
        return "subject_id" in p and isinstance(p.get("day_of_week"), int)
    if constraint.type == "max_consecutive_periods":
        max_consecutive = p.get("max_consecutive")
        has_target = "subject_id" in p or "teacher_id" in p
        return has_target and isinstance(max_consecutive, int) and max_consecutive >= 1
    if constraint.type == "max_subject_periods_per_day":
        max_per_day = p.get("max_per_day")
        return "subject_id" in p and isinstance(max_per_day, int) and max_per_day >= 1
    if constraint.type == "min_gap_between_subjects":
        min_gap = p.get("min_gap")
        return "first_subject_id" in p and "second_subject_id" in p and isinstance(min_gap, int) and min_gap >= 1
    if constraint.type == "subject_sequence":
        return "first_subject_id" in p and "second_subject_id" in p
    return False


def _scopes_overlap(a: list[int] | None, b: list[int] | None) -> bool:
    """None means "school-wide", which overlaps with any scope, including
    another school-wide constraint. Two specific scopes overlap if they
    share at least one class_group_id."""
    if a is None or b is None:
        return True
    return bool(set(a) & set(b))


def _find_placement_conflicts(
    db: Session, school_id: int, constraint_id: int | None, constraint_type: str, parameters: dict
) -> list[str]:
    """
    Flags the one placement contradiction that's cleanly detectable without
    needing the rest of the school's data: two 'require_subject_period'
    constraints on the same subject, with overlapping scope, but different
    positions ('first' vs 'last'). The solver intersects every 'require'
    constraint's eligible-period set for a given requirement (see
    generate_school_timetable in app/services/solver.py) - first-period and
    last-period sets don't overlap on any school with more than one period a
    day, so requiring both at once means that subject can NEVER be
    scheduled, no matter what else is true. Every other kind of
    contradiction (e.g. a workload cap that's too low given the school's
    actual current subject load) depends on data outside this one
    constraint and is handled instead by _diagnose_infeasibility at
    generation time (app/services/solver.py), not here.

    constraint_id is excluded from the comparison (None when checking a
    not-yet-saved constraint, e.g. from /parse) so a constraint never
    conflicts with itself.
    """
    if constraint_type != "require_subject_period":
        return []
    subject_id = parameters.get("subject_id")
    position = parameters.get("position")
    if not subject_id or position not in ("first", "last"):
        return []

    query = db.query(Constraint).filter(
        Constraint.school_id == school_id,
        Constraint.type == "require_subject_period",
    )
    if constraint_id is not None:
        query = query.filter(Constraint.id != constraint_id)
    others = query.all()
    conflicts = []
    for other in others:
        p = other.parameters or {}
        if p.get("subject_id") != subject_id:
            continue
        other_position = p.get("position")
        if other_position not in ("first", "last") or other_position == position:
            continue
        if not _scopes_overlap(parameters.get("class_group_ids"), p.get("class_group_ids")):
            continue
        conflicts.append(
            f"Contradicts constraint #{other.id} ('{other.description}'), which requires the same "
            f"subject to be the {other_position} period instead - a subject can't satisfy both at "
            f"once, so it will never be schedulable. Remove or rescope one of the two."
        )
    return conflicts


def _find_day_conflicts(
    db: Session, school_id: int, constraint_id: int | None, constraint_type: str, parameters: dict
) -> list[str]:
    """
    Same idea as _find_placement_conflicts but for the day-based placement
    types: 'require_subject_day' pins a subject to exactly one day of the
    week; two 'require_subject_day' rows for the same subject naming
    different days (with overlapping scope) can never both hold, and
    neither can a 'require_subject_day' plus a 'no_subject_day' for the
    SAME day (one says "only this day", the other says "never this day").
    Kept as a separate function rather than folded into
    _find_placement_conflicts since the two placement dimensions
    (position vs. day) don't interact with each other.
    """
    if constraint_type not in ("no_subject_day", "require_subject_day"):
        return []
    subject_id = parameters.get("subject_id")
    day_of_week = parameters.get("day_of_week")
    if not subject_id or not isinstance(day_of_week, int):
        return []

    query = db.query(Constraint).filter(
        Constraint.school_id == school_id,
        Constraint.type.in_(["no_subject_day", "require_subject_day"]),
    )
    if constraint_id is not None:
        query = query.filter(Constraint.id != constraint_id)
    others = query.all()
    conflicts = []
    for other in others:
        p = other.parameters or {}
        if p.get("subject_id") != subject_id:
            continue
        other_day = p.get("day_of_week")
        if not isinstance(other_day, int):
            continue
        if not _scopes_overlap(parameters.get("class_group_ids"), p.get("class_group_ids")):
            continue
        if constraint_type == "require_subject_day" and other.type == "require_subject_day" and other_day != day_of_week:
            conflicts.append(
                f"Contradicts constraint #{other.id} ('{other.description}'), which requires the same "
                f"subject on a different day instead - a subject can only be pinned to one day, so "
                f"it will never be schedulable. Remove or rescope one of the two."
            )
        elif {constraint_type, other.type} == {"no_subject_day", "require_subject_day"} and other_day == day_of_week:
            conflicts.append(
                f"Contradicts constraint #{other.id} ('{other.description}') - one requires this "
                f"subject on that day, the other bans it that same day. Remove or rescope one of the two."
            )
    return conflicts


def _to_out(db: Session, constraint: Constraint, data: "_ResolutionData | None" = None) -> ConstraintOut:
    # Loaded once by list_constraints and passed in; a single-rule response
    # loads it here. Per rule, it was a handful of queries times every rule.
    if data is None:
        data = _load_resolution_data(db, constraint.school_id)
    conflicts = _find_placement_conflicts(
        db, constraint.school_id, constraint.id, constraint.type, constraint.parameters or {}
    ) + _find_day_conflicts(
        db, constraint.school_id, constraint.id, constraint.type, constraint.parameters or {}
    )
    return ConstraintOut(
        id=constraint.id,
        school_id=constraint.school_id,
        type=constraint.type,
        parameters=constraint.parameters or {},
        is_hard=constraint.is_hard,
        weight=constraint.weight,
        description=constraint.description,
        source_text=constraint.source_text,
        parsed_by=constraint.parsed_by,
        enforced=bool(_is_enforced(constraint) and not _names_missing(db, constraint, data)),
        conflicts=conflicts,
        about=constraint_about(
            constraint.type,
            constraint.parameters or {},
            teacher_names={t.id: t.name for t in data.teacher_by_name.values()},
            subject_names={sub.id: sub.name for sub in data.subject_by_name.values()},
            class_group_labels=data.section_labels,
        ),
    )


def _names_missing(db: Session, constraint: Constraint, data: "_ResolutionData | None" = None) -> list[str]:
    """Names an IR rule uses that this school no longer has.

    A rule is only applied for the teachers, subjects and sections it can
    resolve, so one naming somebody who has left matches nothing and does
    nothing - while still reporting itself as enforced, because validating the
    stored shape says nothing about whether the names in it still exist.

    Checked here rather than left to the solver because the card is where
    someone looks to find out whether a rule is working. The solver does report
    it, into TimetableSolveResult.warnings, which nothing reads.
    """
    if constraint.type != "ir":
        return []
    try:
        rule = rule_from_dict(constraint.parameters or {})
    except IRError:
        return []

    if data is None:
        data = _load_resolution_data(db, constraint.school_id)
    found = referenced_names(rule)
    return (
        [n for n in sorted(found["subject"]) if n not in data.subject_by_name]
        + [n for n in sorted(found["teacher"]) if n not in data.teacher_by_name]
        + [n for n in sorted(found["class_group"]) if n not in data.label_to_class_groups]
    )


def _adapt_legacy(legacy: regex_parser.ParsedConstraint) -> ParsedConstraint:
    """The regex fallback parser (app/services/constraint_parser.py)
    predates the unified LLM-parser output shape and still names its two
    placement types directly ("no_subject_period" / "require_subject_period")
    instead of type="subject_period_position" + mode. Translate so the rest
    of this router only has to handle one shape regardless of which parser
    produced it."""
    if legacy.type in ("no_subject_period", "require_subject_period"):
        return ParsedConstraint(
            type="subject_period_position",
            description=legacy.description,
            teacher_name=legacy.teacher_name,
            subject_name=legacy.subject_name,
            position=legacy.position,
            mode="exclude" if legacy.type == "no_subject_period" else "require",
        )
    if legacy.type in ("no_subject_day", "require_subject_day"):
        return ParsedConstraint(
            type="subject_day_position",
            description=legacy.description,
            subject_name=legacy.subject_name,
            day_of_week=legacy.day_of_week,
            mode="exclude" if legacy.type == "no_subject_day" else "require",
        )
    if legacy.type == "max_consecutive_periods":
        return ParsedConstraint(
            type="max_consecutive_periods",
            description=legacy.description,
            teacher_name=legacy.teacher_name,
            subject_name=legacy.subject_name,
            max_consecutive=legacy.max_consecutive,
        )
    if legacy.type == "min_gap_between_subjects":
        return ParsedConstraint(
            type="min_gap_between_subjects",
            description=legacy.description,
            first_subject_name=legacy.first_subject_name,
            second_subject_name=legacy.second_subject_name,
            min_gap=legacy.min_gap,
        )
    if legacy.type == "subject_sequence":
        return ParsedConstraint(
            type="subject_sequence",
            description=legacy.description,
            teacher_name=legacy.teacher_name,
            first_subject_name=legacy.first_subject_name,
            second_subject_name=legacy.second_subject_name,
        )
    return ParsedConstraint(
        type=legacy.type,
        description=legacy.description,
        teacher_name=legacy.teacher_name,
        subject_name=legacy.subject_name,
        max_periods_per_week=legacy.max_periods_per_week,
        day_of_week=legacy.day_of_week,
    )


@router.post("", response_model=ConstraintOut, status_code=201)
def create_constraint(payload: ConstraintCreate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    require_school_access(db, current_user, payload.school_id, min_role="admin")
    constraint = Constraint(**payload.model_dump())
    db.add(constraint)
    db.commit()
    db.refresh(constraint)
    return _to_out(db, constraint)


@router.get("", response_model=list[ConstraintOut])
def list_constraints(school_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    require_school_access(db, current_user, school_id)
    query = db.query(Constraint).filter(Constraint.school_id == school_id)
    data = _load_resolution_data(db, school_id)
    return [_to_out(db, c, data) for c in query.all()]


@router.get("/{constraint_id}", response_model=ConstraintOut)
def get_constraint(constraint_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    constraint = db.get(Constraint, constraint_id)
    if not constraint:
        raise HTTPException(status_code=404, detail="Constraint not found")
    require_school_access(db, current_user, constraint.school_id)
    return _to_out(db, constraint)


@router.put("/{constraint_id}", response_model=ConstraintOut)
def update_constraint(constraint_id: int, payload: ConstraintUpdate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """
    Direct field edit - most useful for adjusting `parameters.class_group_ids`
    (the scope of a placement/consecutive/sequence constraint) without
    re-typing and re-parsing the whole rule, e.g. TimetableTab's scope
    picker sends {"parameters": {...same dict, class_group_ids: [...]}}. For
    changing the rule's actual meaning from new free text, use
    PUT /{constraint_id}/reparse instead.
    """
    constraint = db.get(Constraint, constraint_id)
    if not constraint:
        raise HTTPException(status_code=404, detail="Constraint not found")
    require_school_access(db, current_user, constraint.school_id, min_role="admin")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(constraint, field, value)
    db.commit()
    db.refresh(constraint)
    return _to_out(db, constraint)


def _periods_numbered(db: Session, school_id: int, day: int | None, numbers) -> list[Period]:
    """The lesson periods called "period N" for the given numbers - on one day,
    or every day. Numbered the way the timetable shows them: lessons only, so
    the class teacher period or lunch before them doesn't shift the count."""
    wanted = set(numbers)
    periods = db.query(Period).filter(Period.school_id == school_id).all()
    numbered = lesson_numbers(periods)
    return [
        p for p in periods
        if numbered.get(p.id) in wanted and (day is None or p.day_of_week == day)
    ]


def _availability_period_ids(db: Session, school_id: int, params: dict) -> set[int]:
    """The period ids an availability rule blocked, rebuilt from its stored
    parameters with the same day / period filters used when it was created.
    A rule that stored neither (it matched nothing) blocked nothing.

    Rules store `period_numbers` ("period 5", as the timetable shows it).
    Older ones stored `period_orders`, matched against the raw row position at
    the time; those are rebuilt the same way, so deleting one frees exactly
    the periods it took."""
    day = params.get("day_of_week")
    if params.get("period_numbers"):
        return {p.id for p in _periods_numbered(db, school_id, day, params["period_numbers"])}
    orders = params.get("period_orders")
    if day is None and not orders:
        return set()
    query = db.query(Period).filter(Period.school_id == school_id)
    if day is not None:
        query = query.filter(Period.day_of_week == day)
    if orders:
        query = query.filter(Period.order.in_(orders))
    return {p.id for p in query.all()}


def _revert_teacher_side_effects(db: Session, constraint: Constraint) -> None:
    """Undo what a workload or availability rule wrote onto its Teacher row.

    Those two types are enforced by editing the Teacher (max_periods_per_week,
    unavailable_period_ids), not by the Constraint row, which is only the
    record shown in the UI. So removing or rewording the row on its own left
    the teacher blocked / capped and the solver kept honouring a rule that no
    longer existed.

    Anything another remaining rule for the same teacher still needs is kept:
    a workload cap falls back to the newest other cap (else unlimited), and a
    period stays blocked while any other availability rule covers it.
    """
    if constraint.type not in ("workload_limit", "availability"):
        return
    teacher_id = (constraint.parameters or {}).get("teacher_id")
    teacher = db.get(Teacher, teacher_id) if teacher_id else None
    if teacher is None:
        return

    others = [
        c
        for c in db.query(Constraint)
        .filter(
            Constraint.school_id == constraint.school_id,
            Constraint.type == constraint.type,
            Constraint.id != constraint.id,
        )
        .order_by(Constraint.id)
        .all()
        if (c.parameters or {}).get("teacher_id") == teacher_id
    ]

    if constraint.type == "workload_limit":
        teacher.max_periods_per_week = next(
            (c.parameters.get("max_periods_per_week") for c in reversed(others) if c.parameters.get("max_periods_per_week")),
            None,
        )
        return

    release = _availability_period_ids(db, constraint.school_id, constraint.parameters or {})
    for c in others:
        release -= _availability_period_ids(db, c.school_id, c.parameters or {})
    teacher.unavailable_period_ids = sorted(set(teacher.unavailable_period_ids or []) - release)


def _record_quick_delete(constraint: Constraint, user_id: int) -> None:
    """A rule deleted soon after it was saved was most likely misread."""
    from datetime import datetime, timezone
    created = constraint.created_at
    if created is None or not constraint.source_text:
        return
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    age_minutes = (datetime.now(timezone.utc) - created).total_seconds() / 60
    if age_minutes <= rule_events.QUICK_DELETE_MINUTES:
        rule_events.record(
            "quick_delete", constraint.source_text, school_id=constraint.school_id, user_id=user_id,
            constraint_id=constraint.id,
            detail={"description": constraint.description, "type": constraint.type,
                    "parameters": constraint.parameters, "minutes_after_saving": round(age_minutes, 1)},
        )


@router.delete("/{constraint_id}", status_code=204)
def delete_constraint(constraint_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    constraint = db.get(Constraint, constraint_id)
    if not constraint:
        raise HTTPException(status_code=404, detail="Constraint not found")
    require_school_access(db, current_user, constraint.school_id, min_role="admin")
    _record_quick_delete(constraint, current_user.id)
    _revert_teacher_side_effects(db, constraint)
    db.delete(constraint)
    db.commit()


class ConstraintBatchResponse(BaseModel):
    created: list[ConstraintParseResponse]
    # Lines that weren't added, each with why - usually a question the rule
    # parser wants answered, which only the one-at-a-time flow can ask.
    unread: list[dict] = []


class _DeleteManyIn(BaseModel):
    school_id: int
    ids: list[int] = Field(min_length=1, max_length=1000)


@router.post("/delete-many")
def delete_many_constraints(
    payload: _DeleteManyIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)
):
    """Delete several rules in one request and one transaction - the Select
    mode on the Constraints tab. One request per rule fired at once is what
    ran the database out of connections on copy-to-sections.

    Each rule is undone exactly as a single delete would be: a workload or
    availability rule gives back what it wrote onto its teacher. Flushed one
    at a time so that, with two copies of the same availability rule, the
    second one's release sees the first already gone and frees the periods."""
    require_school_access(db, current_user, payload.school_id, min_role="admin")
    rows = (
        db.query(Constraint)
        .filter(Constraint.id.in_(set(payload.ids)), Constraint.school_id == payload.school_id)
        .all()
    )
    for constraint in rows:
        _record_quick_delete(constraint, current_user.id)
        _revert_teacher_side_effects(db, constraint)
        db.delete(constraint)
        db.flush()
    db.commit()
    return {"deleted": len(rows)}


# How firm a parsed rule is, as (is_hard, weight). Weights are only
# compared against each other, so the absolute numbers matter less than the
# gap between them: a strong preference should outrank several mild ones.
_STRENGTH = {
    "required": (True, 1),
    "strong_preference": (False, 5),
    "preference": (False, 1),
}


@dataclass
class _ResolvedConstraint:
    """What a piece of constraint text resolved to, ready to become a row.

    A named shape rather than a tuple because it grew past three fields once
    `source_text` and `parsed_by` were recorded, and `(str, dict, str, str,
    str)` at three call sites is a positional-argument bug waiting to happen.
    """

    db_type: str
    parameters: dict
    description: str
    source_text: str | None
    parsed_by: str | None
    is_hard: bool
    weight: int


@dataclass
class _ResolutionData:
    """Everything needed to turn a ParsedConstraint's *names* (teacher_name,
    subject_name, ...) into this school's actual row ids - fetched once
    per request (not once per rule) so a batch of N rules costs one set of
    three queries, not N."""

    teacher_by_name: dict[str, Teacher]
    subject_by_name: dict[str, Subject]
    # A "class group label" can name a whole grade (matches every section
    # in it) or one specific section, so constraint text can say either
    # "Grade 3" or "Grade 3 - A" and both resolve.
    label_to_class_groups: dict[str, list[ClassGroup]]
    # One label per section, by id: "Grade 11 - A", never the grade alone.
    section_labels: dict[int, str]
    teacher_names: list[str]
    subject_names: list[str]
    class_group_labels: list[str]
    # (day_of_week, order, label) per period, for the LLM prompt's timetable
    # structure summary - see _period_summary in llm_constraint_parser.py.
    periods: list[tuple[int, int, str | None, bool]]
    # Short forms the school confirmed in its imports ("BEAUL" is Beula Rao),
    # {"subject": {key: name}, "teacher": {key: name}} - services/aliases.py.
    short_forms: dict = field(default_factory=dict)


def _load_resolution_data(db: Session, school_id: int) -> _ResolutionData:
    teachers = db.query(Teacher).filter(Teacher.school_id == school_id).all()
    subjects = db.query(Subject).filter(Subject.school_id == school_id).all()
    class_groups = db.query(ClassGroup).filter(ClassGroup.school_id == school_id).all()
    periods = db.query(Period).filter(Period.school_id == school_id).all()

    label_to_class_groups: dict[str, list[ClassGroup]] = {}
    for grade in sorted({cg.grade for cg in class_groups if cg.grade}):
        label_to_class_groups[grade] = [cg for cg in class_groups if cg.grade == grade]
    section_labels: dict[int, str] = {}
    for cg in class_groups:
        label = f"{cg.grade} - {cg.name}" if cg.grade else cg.name
        label_to_class_groups[label] = [cg]
        section_labels[cg.id] = label

    return _ResolutionData(
        teacher_by_name={t.name: t for t in teachers},
        subject_by_name={s.name: s for s in subjects},
        label_to_class_groups=label_to_class_groups,
        section_labels=section_labels,
        teacher_names=[t.name for t in teachers],
        subject_names=[s.name for s in subjects],
        class_group_labels=list(label_to_class_groups.keys()),
        periods=[(p.day_of_week, p.order, p.label, p.kind) for p in periods],
        short_forms=school_aliases.for_school(db, school_id),
    )


def _parse_text_to_constraint(text: str, data: _ResolutionData, allow_llm: bool = True) -> ParsedConstraint:
    """Parsing tries Claude first (app/services/llm_constraint_parser.py),
    which understands far more phrasing and constraint types than the
    regex parser. If no ANTHROPIC_API_KEY is configured, or the API call
    fails for any reason, it falls back to the regex parser
    (app/services/constraint_parser.py) - via _adapt_legacy, since that
    parser predates the unified output shape - so constraint entry never
    just breaks because of an LLM/network issue."""
    # allow_llm=False when the school's plan has used its monthly AI
    # allowance (app/services/plans.py): the rule still gets read, by the
    # regex parser, rather than being refused.
    parsed = parse_constraint_llm(
        text, data.teacher_names, data.subject_names, data.class_group_labels, data.periods
    ) if allow_llm else None
    if parsed is None:
        legacy = regex_parser.parse_constraint(text, data.teacher_names, data.subject_names)
        parsed = _adapt_legacy(legacy)
        # Tagged here rather than inside _adapt_legacy, which has several
        # return points and would need the same line on each.
        parsed.parsed_by = "regex"
    return parsed


def _apply_parsed_constraint(
    db: Session,
    school_id: int,
    parsed: ParsedConstraint,
    data: _ResolutionData,
    source_text: str | None = None,
) -> _ResolvedConstraint:
    """
    Turns one already-parsed ParsedConstraint into (db_type, parameters,
    description) - the second half of what used to be
    _resolve_constraint_text, split out so both the single-constraint path
    (_resolve_constraint_text below) and the batch path
    (_resolve_constraints_batch_text) can resolve N parsed rules against
    the SAME pre-fetched teacher/subject/class-group lookups (`data`),
    instead of re-querying the database once per rule.

    Types and how they're wired:
      - workload_limit    -> Teacher.max_periods_per_week
      - availability      -> adds the matched periods to
                             Teacher.unavailable_period_ids. The match is
                             day_of_week (whole day), period_orders (those
                             periods on every day), or both (those periods
                             on that day).
      - subject_period_position (mode=require|exclude) -> stored as
                             Constraint(type="require_subject_period" or
                             "no_subject_period", parameters={subject_id,
                             position, class_group_ids?}); read directly by
                             the solver. class_group_ids scopes the rule to
                             specific sections/grades; omitted = school-wide.
      - max_consecutive_periods -> stored as parameters={subject_id,
                             max_consecutive, class_group_ids?} (subject
                             variant) or {teacher_id, max_consecutive}
                             (teacher variant - not scoped to class groups,
                             since it caps that teacher's whole schedule);
                             read directly by the solver.
      - subject_day_position (mode=require|exclude) -> stored as
                             Constraint(type="require_subject_day" or
                             "no_subject_day", parameters={subject_id,
                             day_of_week, class_group_ids?}); read directly
                             by the solver, same require/exclude shape as
                             subject_period_position but for a whole day
                             instead of first/last period.
      - min_gap_between_subjects -> stored as parameters={
                             first_subject_id, second_subject_id, min_gap,
                             class_group_ids?}; read directly by the
                             solver.
      - subject_sequence  -> stored as parameters={first_subject_id,
                             second_subject_id, class_group_ids?}; read
                             directly by the solver (forbids
                             second_subject from the period right after
                             first_subject, same class, any day).

    Anything else (no match, or the catch-all scheduling_rule bucket) is
    still returned and shown in the UI, just not applied to the solve.
    """
    teacher_by_name = data.teacher_by_name
    subject_by_name = data.subject_by_name
    label_to_class_groups = data.label_to_class_groups

    matched_teacher = teacher_by_name.get(parsed.teacher_name) if parsed.teacher_name else None
    matched_subject = subject_by_name.get(parsed.subject_name) if parsed.subject_name else None
    matched_class_groups = label_to_class_groups.get(parsed.class_group_name) if parsed.class_group_name else None
    matched_first_subject = subject_by_name.get(parsed.first_subject_name) if parsed.first_subject_name else None
    matched_second_subject = subject_by_name.get(parsed.second_subject_name) if parsed.second_subject_name else None

    parameters: dict = {}
    db_type = parsed.type

    if parsed.type == "workload_limit" and matched_teacher and parsed.max_periods_per_week:
        matched_teacher.max_periods_per_week = parsed.max_periods_per_week
        parameters = {"teacher_id": matched_teacher.id, "max_periods_per_week": parsed.max_periods_per_week}

    elif parsed.type == "availability" and matched_teacher and (
        parsed.day_of_week is not None or parsed.period_orders
    ):
        # Three shapes, and the difference between them is not cosmetic:
        # "away on Tuesday" frees eight slots, "can't take first period on
        # Tuesday" frees one, and "never takes the last period" frees one a
        # day. Until period_orders existed only the first was sayable, so the
        # second arrived as the first and quietly cost the teacher the day -
        # while the UI reported it as enforced. See
        # docs/research/constraint-catalogue.tsv R005.
        # "Period 5" is the fifth lesson, as the timetable numbers them and as
        # the prompt describes the day - not the fifth row.
        if parsed.period_orders:
            matched_period_ids = [
                p.id for p in _periods_numbered(db, school_id, parsed.day_of_week, parsed.period_orders)
            ]
        else:
            query = db.query(Period).filter(Period.school_id == school_id)
            if parsed.day_of_week is not None:
                query = query.filter(Period.day_of_week == parsed.day_of_week)
            matched_period_ids = [p.id for p in query.all()]

        existing = set(matched_teacher.unavailable_period_ids or [])
        matched_teacher.unavailable_period_ids = sorted(existing | set(matched_period_ids))
        parameters = {"teacher_id": matched_teacher.id}
        if parsed.day_of_week is not None:
            parameters["day_of_week"] = parsed.day_of_week
        if parsed.period_orders:
            # Recorded even when it matched nothing, so a rule naming period 9
            # in an 8-period school reads as "asked for 9, blocked nothing"
            # rather than looking like a whole-day rule that did nothing.
            parameters["period_numbers"] = sorted(parsed.period_orders)

    elif parsed.type == "subject_period_position":
        db_type = {"exclude": "no_subject_period", "require": "require_subject_period"}.get(parsed.mode, "scheduling_rule")
        if matched_subject and parsed.position and parsed.mode in ("require", "exclude"):
            parameters = {"subject_id": matched_subject.id, "position": parsed.position}
            if matched_class_groups:
                parameters["class_group_ids"] = [cg.id for cg in matched_class_groups]
        elif matched_subject:
            parameters = {"subject_id": matched_subject.id}

    elif parsed.type == "subject_day_position":
        db_type = {"exclude": "no_subject_day", "require": "require_subject_day"}.get(parsed.mode, "scheduling_rule")
        if matched_subject and parsed.day_of_week is not None and parsed.mode in ("require", "exclude"):
            parameters = {"subject_id": matched_subject.id, "day_of_week": parsed.day_of_week}
            if matched_class_groups:
                parameters["class_group_ids"] = [cg.id for cg in matched_class_groups]
        elif matched_subject:
            parameters = {"subject_id": matched_subject.id}

    elif parsed.type == "max_consecutive_periods":
        # Teacher variant caps that teacher's own back-to-back periods
        # across their whole schedule (any subject/class), so it's not
        # scoped to class groups - only the subject variant is.
        if matched_teacher and not matched_subject and parsed.max_consecutive and parsed.max_consecutive >= 1:
            parameters = {"teacher_id": matched_teacher.id, "max_consecutive": parsed.max_consecutive}
        elif matched_subject and parsed.max_consecutive and parsed.max_consecutive >= 1:
            parameters = {"subject_id": matched_subject.id, "max_consecutive": parsed.max_consecutive}
            if matched_class_groups:
                parameters["class_group_ids"] = [cg.id for cg in matched_class_groups]
        elif matched_subject:
            parameters = {"subject_id": matched_subject.id}
        elif matched_teacher:
            parameters = {"teacher_id": matched_teacher.id}

    elif parsed.type == "max_subject_periods_per_day":
        # "Both PE periods can't be on the same day" - a cap on how many times
        # one subject may appear in a single day for a class group. Defaults to
        # 1, which is what the phrasing almost always means; the model only
        # sends a number when the sentence gives one ("no more than 2 Maths a
        # day").
        if matched_subject:
            parameters = {
                "subject_id": matched_subject.id,
                "max_per_day": parsed.max_per_day if (parsed.max_per_day and parsed.max_per_day >= 1) else 1,
            }
            if matched_class_groups:
                parameters["class_group_ids"] = [cg.id for cg in matched_class_groups]

    elif parsed.type == "min_gap_between_subjects":
        if matched_first_subject and matched_second_subject and parsed.min_gap and parsed.min_gap >= 1:
            parameters = {
                "first_subject_id": matched_first_subject.id,
                "second_subject_id": matched_second_subject.id,
                "min_gap": parsed.min_gap,
            }
            if matched_class_groups:
                parameters["class_group_ids"] = [cg.id for cg in matched_class_groups]
        else:
            if matched_first_subject:
                parameters["first_subject_id"] = matched_first_subject.id
            if matched_second_subject:
                parameters["second_subject_id"] = matched_second_subject.id

    elif parsed.type == "subject_sequence":
        if matched_first_subject and matched_second_subject:
            parameters = {
                "first_subject_id": matched_first_subject.id,
                "second_subject_id": matched_second_subject.id,
            }
            if matched_class_groups:
                parameters["class_group_ids"] = [cg.id for cg in matched_class_groups]
        else:
            if matched_first_subject:
                parameters["first_subject_id"] = matched_first_subject.id
            if matched_second_subject:
                parameters["second_subject_id"] = matched_second_subject.id

    else:
        if matched_teacher:
            parameters["teacher_id"] = matched_teacher.id
        if matched_subject:
            parameters["subject_id"] = matched_subject.id
        if matched_class_groups:
            parameters["class_group_ids"] = [cg.id for cg in matched_class_groups]

    # An unhedged sentence is a requirement; only explicit preference
    # language relaxes a rule, so an unrecognised strength falls back to hard
    # rather than quietly making something optional.
    is_hard, weight = _STRENGTH.get(parsed.strength, (True, 1))
    return _ResolvedConstraint(
        db_type=db_type,
        parameters=parameters,
        description=parsed.description,
        source_text=source_text,
        parsed_by=parsed.parsed_by,
        is_hard=is_hard,
        weight=weight,
    )


def _resolve_constraint_text(db: Session, school_id: int, text: str, allow_llm: bool = True) -> _ResolvedConstraint:
    """
    Shared by both POST /parse (new constraint) and PUT /{id}/reparse
    (editing an existing one's text in place): turns plain-English text
    into (db_type, parameters, description) - load the school's
    teacher/subject/class-group names once, parse the one rule, then
    resolve it. See _apply_parsed_constraint for what each constraint
    type resolves to.
    """
    data = _load_resolution_data(db, school_id)
    parsed = _parse_text_to_constraint(text, data, allow_llm)
    return _apply_parsed_constraint(db, school_id, parsed, data, source_text=text)


def _resolve_constraints_batch_text(db: Session, school_id: int, text: str, allow_llm: bool = True) -> list[_ResolvedConstraint]:
    """
    Batch counterpart to _resolve_constraint_text, used by POST
    /api/constraints/batch: turns a whole block of text - several rules
    written together, one per line or run into a paragraph - into a list
    of (db_type, parameters, description) tuples, one per distinct rule
    found.

    Tries parse_constraints_batch_llm first, which sees the whole block at
    once and can split it into rules more intelligently than a naive
    split (e.g. a rule that wraps across two lines, or several rules
    separated by commas in one sentence). If that's unavailable (no
    ANTHROPIC_API_KEY, package missing, or the call failed) or the model
    returned nothing usable, falls back to treating each non-empty line as
    its own rule and running it through the same single-constraint
    pipeline every /parse request already uses (LLM-per-line, then regex)
 - a reasonable assumption for a fallback path, since the batch-entry
    UI's placeholder text encourages one rule per line anyway.
    """
    data = _load_resolution_data(db, school_id)

    parsed_list = parse_constraints_batch_llm(
        text, data.teacher_names, data.subject_names, data.class_group_labels, data.periods
    ) if allow_llm else None
    if not parsed_list:
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        # The per-line fallback knows exactly which line produced which rule,
        # so each row records its own sentence rather than the whole paste.
        return [
            _apply_parsed_constraint(db, school_id, _parse_text_to_constraint(line, data, allow_llm), data, source_text=line)
            for line in lines
        ]

    # The batch model splits the block itself, so there is no per-rule
    # sentence to attribute - every row records the paste it came from.
    for parsed in parsed_list:
        parsed.parsed_by = "llm"
    return [
        _apply_parsed_constraint(db, school_id, parsed, data, source_text=text)
        for parsed in parsed_list
    ]


@router.post("/parse", response_model=ConstraintParseResponse, status_code=201)
def parse_and_create_constraint(payload: ConstraintParseRequest, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Take plain-English constraint text, parse it (see
    _resolve_constraint_text), and save it as a new Constraint row."""
    require_school_access(db, current_user, payload.school_id, min_role="admin")
    # Per-user, not per-IP: this spends Anthropic credit per call, and the
    # realistic overspend is one authenticated client looping, not anonymous
    # abuse. Generous enough that entering rules by hand never trips it.
    check_ai_quota("llm", current_user.id, per_hour=60)
    allow_llm = plans.use_ai(db, db.get(School, payload.school_id))
    resolved = _resolve_constraint_text(db, payload.school_id, payload.text, allow_llm)

    constraint = Constraint(
        school_id=payload.school_id,
        type=resolved.db_type,
        parameters=resolved.parameters,
        is_hard=resolved.is_hard,
        weight=resolved.weight,
        description=resolved.description,
        source_text=resolved.source_text,
        parsed_by=resolved.parsed_by,
    )
    db.add(constraint)
    db.commit()
    db.refresh(constraint)

    out = _to_out(db, constraint)
    if not out.enforced:
        rule_events.record(
            "not_applied", payload.text, school_id=payload.school_id, user_id=current_user.id,
            constraint_id=constraint.id,
            detail={"description": constraint.description, "type": constraint.type, "parsed_by": constraint.parsed_by},
        )
    return ConstraintParseResponse(constraint=out, enforced=out.enforced)


# A batch longer than this goes through the single-call path instead of one
# call per line - a pasted document is not a list of rules.
_MAX_BATCH_LINES = 40


def _norm(text: str | None) -> str:
    return " ".join((text or "").lower().replace("\u2019", "'").split()).rstrip(".")


def _rule_key(kind: str, parameters: dict | None) -> tuple:
    import json
    return (kind, json.dumps(parameters or {}, sort_keys=True))


def _batch_rows_via_ir(db, school_id, lines, data, seen_text, seen_rule, unread: list | None = None) -> list[Constraint]:
    """One rule per line, read by the IR parser - the same one that reads a
    rule typed on its own - so a pasted list can express everything a single
    rule can ("right after lunch", "more than 6 in a day", several days).

    The batch path used to go through the older nine-type parser, which has
    nowhere to put those: they were saved as "not applied when generating".
    A line the IR parser can't read (unclear, unsupported, or naming someone
    the school doesn't have) still falls back to the older parser, so nothing
    a batch used to manage is lost.

    Lines are read three at a time: in parallel so a 14-line paste isn't 14
    calls end to end, but not all at once, since every call carries the full
    prompt and a burst of them is what trips the API's rate limit.
    """
    from concurrent.futures import ThreadPoolExecutor

    todo = [line for line in lines if _norm(line) not in seen_text]
    # The same line twice in one paste is one rule.
    todo = list(dict.fromkeys(todo))

    def read(line):
        # One retry: with a dozen lines going out at once, a single call
        # hitting the rate limit or timing out is the likeliest failure, and
        # it used to send that line silently to the older parser.
        for attempt in range(2):
            try:
                result = parse_rule_llm(line, data.teacher_names, data.subject_names, data.class_group_labels, data.periods,
                                        short_forms=data.short_forms)
            except Exception:  # one bad call must not sink the whole paste
                result = None
            if result is not None:
                return result
            if attempt == 0:
                time.sleep(1.5)
        return None

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(read, todo))

    rows: list[Constraint] = []
    names = (data.teacher_names, data.subject_names, data.class_group_labels)
    for line, result in zip(todo, results):
        row = None
        why = None
        if result is not None and result.rule is not None:
            unknown = _unknown_names(result.rule, data)
            if unknown:
                why = (f"It mentions {', '.join(unknown)}, which isn't in your school's data. "
                       "Add it on its own to pick the right name.")
            elif result.adjusted or not _plainly_read(result.rule, line, data.short_forms):
                # The same safeguard as a rule typed on its own: a reading that
                # rests on a guess at a name, or that a check had to correct,
                # is shown before it is saved - never saved unseen in a batch.
                why = f"Please check this one on its own. We read it as: “{result.sentence}”"
            else:
                is_hard, weight = _STRENGTH.get(result.rule.strength, (True, 1))
                row = Constraint(
                    school_id=school_id, type="ir", parameters=rule_to_dict(result.rule),
                    is_hard=is_hard, weight=weight, description=render_rule(result.rule),
                    source_text=line, parsed_by="llm-ir",
                )
        elif result is not None:
            # The rule parser answered but couldn't settle on a rule - it had a
            # question, or the rule can't be applied. The older parser's guess
            # would be just that, so the line is handed back with what was
            # found, in plain words, to be added on its own.
            if result.unclear is not None:
                shown = rule_questions.finalise(result.unclear, line, *names)
                why = shown["question"] or shown["explanation"]
            else:
                why = "We couldn't read this one. Please add it on its own."
        else:
            # No reading at all (the AI was unavailable for this line): the
            # older parser, so nothing a batch used to manage is lost.
            item = _apply_parsed_constraint(db, school_id, _parse_text_to_constraint(line, data, True), data, source_text=line)
            row = Constraint(
                school_id=school_id, type=item.db_type, parameters=item.parameters,
                is_hard=item.is_hard, weight=item.weight, description=item.description,
                source_text=item.source_text, parsed_by=item.parsed_by,
            )
        if row is None:
            if unread is not None:
                unread.append({"text": line, "reason": why or "This one needs to be added on its own."})
                logger.info("batch line not saved: %r (%s)", line, why)
            continue
        key = _rule_key(row.type, row.parameters)
        if key in seen_rule:
            continue
        seen_rule.add(key)
        seen_text.add(_norm(line))
        rows.append(row)
    return rows


@router.post("/batch", response_model=ConstraintBatchResponse, status_code=201)
def parse_and_create_constraints_batch(
    payload: ConstraintBatchParseRequest, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)
):
    """
    Batch counterpart to POST /parse: takes a whole block of free text - 
    several rules an admin pasted or typed together, e.g. one per line - 
    and creates one Constraint row per distinct rule found, instead of
    requiring a separate request (and a separate round of typing) per
    sentence. See _resolve_constraints_batch_text for how the text gets
    split into individual rules, with and without an LLM available.

    Every row is created and committed before any conflict-checking
    happens (`_to_out` below), so a rule that contradicts another rule
    from the SAME batch gets flagged exactly like it would if the two had
    been entered one at a time in separate requests - conflict detection
    is DB-driven (queries every constraint of this type for the school),
    not batch-scoped, so there's no special-casing needed here for
    "conflicts with a sibling from this same paste" versus "conflicts
    with something already saved."
    """
    require_school_access(db, current_user, payload.school_id, min_role="admin")
    # Tighter than /parse: a batch sends a whole pasted block in one prompt,
    # so each call costs several times what a single-sentence parse does.
    check_ai_quota("llm-batch", current_user.id, per_hour=20)
    allow_llm = plans.use_ai(db, db.get(School, payload.school_id))
    data = _load_resolution_data(db, payload.school_id)

    # Rules already on the school, so pasting the same list twice (or again
    # after an error part-way through) doesn't add every rule a second time.
    existing = db.query(Constraint).filter(Constraint.school_id == payload.school_id).all()
    seen_text = {_norm(c.source_text) for c in existing if c.source_text} | {
        _norm(c.description) for c in existing if c.description
    }
    seen_rule = {_rule_key(c.type, c.parameters) for c in existing}

    # One rule a piece: a forwarded message's timestamp, greeting and sign-off
    # left out, two rules on one line cut apart - see services/rule_splitter.py.
    lines = split_rules(payload.text, data.teacher_names, data.subject_names) or \
        [line.strip() for line in payload.text.splitlines() if line.strip()]
    rows: list[Constraint] = []
    unread: list[dict] = []
    if allow_llm and lines and len(lines) <= _MAX_BATCH_LINES:
        rows = _batch_rows_via_ir(db, payload.school_id, lines, data, seen_text, seen_rule, unread)
    else:
        # No AI on this plan, or an unusually long paste: the older path,
        # which splits and reads the block in one call (or by regex).
        for item in _resolve_constraints_batch_text(db, payload.school_id, "\n".join(lines), allow_llm):
            key = _rule_key(item.db_type, item.parameters)
            if key in seen_rule or _norm(item.description) in seen_text:
                continue
            seen_rule.add(key)
            rows.append(Constraint(
                school_id=payload.school_id, type=item.db_type, parameters=item.parameters,
                is_hard=item.is_hard, weight=item.weight, description=item.description,
                source_text=item.source_text, parsed_by=item.parsed_by,
            ))

    for item in unread:
        rule_events.record(
            "batch_unread", item.get("text"), school_id=payload.school_id, user_id=current_user.id,
            detail={"reason": item.get("reason")},
        )
    if not rows and unread:
        return ConstraintBatchResponse(created=[], unread=unread)
    if not rows:
        if lines and all(_norm(line) in seen_text for line in lines):
            raise HTTPException(status_code=400, detail="Those rules have already been added.")
        if not lines:
            raise HTTPException(
                status_code=400,
                detail="Couldn't find any constraints in that text. Try one clear rule per line.",
            )
        raise HTTPException(status_code=400, detail="Those rules are already in place - nothing new to add.")

    created = rows
    for constraint in created:
        db.add(constraint)
    db.commit()
    for constraint in created:
        db.refresh(constraint)

    responses = []
    for constraint in created:
        out = _to_out(db, constraint)
        if not out.enforced:
            rule_events.record(
                "not_applied", constraint.source_text or constraint.description, school_id=payload.school_id,
                user_id=current_user.id, constraint_id=constraint.id,
                detail={"description": constraint.description, "type": constraint.type,
                        "parsed_by": constraint.parsed_by, "via": "batch"},
            )
        responses.append(ConstraintParseResponse(constraint=out, enforced=out.enforced))
    return ConstraintBatchResponse(created=responses, unread=unread)


@router.put("/{constraint_id}/reparse", response_model=ConstraintParseResponse)
def reparse_constraint(constraint_id: int, payload: ConstraintReparseRequest, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """
    Re-parses new text into an EXISTING constraint row instead of creating
    a new one - what TimetableTab.jsx's "Edit" affordance calls when you
    fix a typo or reword a rule, so its id (and position in the list)
    stays stable instead of a delete-then-recreate. Goes through the same
    _resolve_constraint_text as a brand-new constraint, so an edited rule
    behaves identically to one typed fresh.
    """
    constraint = db.get(Constraint, constraint_id)
    if not constraint:
        raise HTTPException(status_code=404, detail="Constraint not found")
    require_school_access(db, current_user, constraint.school_id, min_role="admin")

    # The old rule's effect on the teacher goes first; resolving the new text
    # below re-applies whatever the reworded rule still asks for.
    rule_events.record(
        "reworded", constraint.source_text or constraint.description, school_id=constraint.school_id,
        user_id=current_user.id, constraint_id=constraint.id,
        detail={"was": constraint.description, "reworded_to": payload.text, "after_saving": True},
    )
    _revert_teacher_side_effects(db, constraint)
    allow_llm = plans.use_ai(db, db.get(School, constraint.school_id))
    resolved = _resolve_constraint_text(db, constraint.school_id, payload.text, allow_llm)
    constraint.type = resolved.db_type
    constraint.parameters = resolved.parameters
    constraint.is_hard = resolved.is_hard
    constraint.weight = resolved.weight
    constraint.description = resolved.description
    # A reword replaces the rule, so the recorded input replaces it too -
    # keeping the original would attribute the new type to text that never
    # produced it.
    constraint.source_text = resolved.source_text
    constraint.parsed_by = resolved.parsed_by
    db.commit()
    db.refresh(constraint)

    out = _to_out(db, constraint)
    return ConstraintParseResponse(constraint=out, enforced=out.enforced)


# ---------------------------------------------------------------------------
# The general rule representation
# ---------------------------------------------------------------------------
#
# Deliberately separate endpoints rather than a change to /parse. The nine
# named types still work exactly as they did, so nothing in production moves
# until a client calls these - which is what lets the IR be exercised against
# real schools without putting every rule that already works behind the new
# path's bugs.
#
# The split into interpret-then-confirm is not a UI nicety either. With nine
# fixed types, a rule the parser couldn't place landed in `scheduling_rule` and
# sat in the UI marked unenforced, so a misreading was visible. The IR removes
# that signal: nearly any sentence yields a valid rule, so a misread one
# becomes a constraint the solver applies faithfully while the timetable is
# quietly wrong. Rendering the rule back into English and having a person agree
# to it is what replaces the signal.


def _unknown_names(rule, data: _ResolutionData) -> list[str]:
    """Names in a rule that this school doesn't have.

    Checked here, before the rule is ever shown, so "there is no Mr. Verma on
    staff" reaches the admin while they are still looking at the sentence they
    typed - rather than at solve time, where it becomes a warning on a
    timetable that has already been generated.
    """
    found = referenced_names(rule)
    missing = []
    missing += [n for n in sorted(found["subject"]) if n not in data.subject_by_name]
    missing += [n for n in sorted(found["teacher"]) if n not in data.teacher_by_name]
    missing += [n for n in sorted(found["class_group"]) if n not in data.label_to_class_groups]
    return missing


_TITLES = {"mr", "mrs", "ms", "miss", "dr", "smt", "shri", "sri", "fr", "sr", "rev", "prof", "madam", "maam", "sir"}
_ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9, "x": 10,
          "xi": 11, "xii": 12}


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _name_in_text(kind: str, name: str, text: str) -> bool:
    """Whether the sentence plainly names what the rule picked - so the reading
    isn't resting on a guess at who or what was meant."""
    words = set(_words(text))
    low = " ".join(_words(text))
    if kind == "teacher":
        parts = [w for w in _words(name) if w not in _TITLES and len(w) >= 3]
        return bool(parts) and any(p in words for p in parts)
    if kind == "subject":
        return " ".join(_words(name)) in low
    # A grade ("Grade 12") or a section ("Grade 12 - A"): the number must be
    # there (12, 12th, XII), and for a section its letter right after it.
    m = re.search(r"(\d+)\s*(?:-\s*)?([A-Za-z])?\s*$", name.strip())
    if not m:
        return " ".join(_words(name)) in low
    number, section = m.group(1), (m.group(2) or "").lower()
    numerals = {number, *[r for r, n in _ROMAN.items() if str(n) == number]}
    words = _words(text)
    for i, w in enumerate(words):
        bare = re.sub(r"(?<=\d)(st|nd|rd|th)$", "", w)
        if not section and bare in numerals:
            return True
        if section and (w in {f"{n}{section}" for n in numerals}
                        or (bare in numerals and i + 1 < len(words) and words[i + 1] == section)):
            return True
    return False


def _plainly_read(rule, text: str, short_forms: dict | None = None) -> bool:
    """Every teacher, subject and class the rule uses is named in the
    sentence - in full, or by a short form the school confirmed before."""
    found = referenced_names(rule)
    typed = typed_short_forms(text, short_forms)
    return all(_name_in_text(kind, name, text) or name.lower() in typed
               for kind, names in found.items() for name in names)


@router.post("/interpret", response_model=ConstraintInterpretResponse)
def interpret_constraint(
    payload: ConstraintInterpretRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Read one sentence into a rule and say what it was understood to mean.

    Saves nothing. The response is either a rule plus the English to confirm,
    or a reason it could not be read - which the parser is given a tool to say
    rather than having to guess. See app/services/llm_ir_parser.py.
    """
    require_school_access(db, current_user, payload.school_id, min_role="admin")
    check_ai_quota("llm", current_user.id, per_hour=60)
    plans.require_ai(db, db.get(School, payload.school_id))

    def log(kind, detail):
        rule_events.record(kind, payload.text, school_id=payload.school_id, user_id=current_user.id, detail=detail)

    try:
        return _interpret(payload, db, log)
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001 - never a 500 for a sentence; logged in full
        # Our failure, not the admin's: said plainly, and logged with the
        # sentence so it can be reproduced.
        logger.exception("interpreting a rule failed for %r", payload.text)
        log("invalid", {"error": "exception while interpreting (see server log)"})
        return ConstraintInterpretResponse(understood=False, reason="parser_failed", explanation=_PARSER_FAILED)


_PARSER_FAILED = (
    "Something went wrong on our side while reading this rule. Nothing was saved. "
    "Please try again. If it happens again, try saying it in a shorter way."
)


def _interpret(payload: ConstraintInterpretRequest, db: Session, log) -> ConstraintInterpretResponse:
    data = _load_resolution_data(db, payload.school_id)
    names = (data.teacher_names, data.subject_names, data.class_group_labels)
    clarification = (payload.clarification.question, payload.clarification.answer) if payload.clarification else None

    # Two rules typed in one go ("Priya is off on Monday and leaves after lunch
    # on Friday") are added together, each read on its own. Not after an
    # answer: the question was about this sentence as one rule.
    pieces = [] if clarification else split_rules(payload.text, data.teacher_names, data.subject_names)
    if len(pieces) >= 2:
        return ConstraintInterpretResponse(
            understood=False, reason="several", readings=pieces,
            explanation=(
                f"Your message has {len(pieces)} separate rules. Add them all and each one is read "
                "on its own. Any rule we can't be sure about comes back to you to check."
            ),
        )

    def parse(answer):
        return parse_rule_llm(
            payload.text, data.teacher_names, data.subject_names,
            data.class_group_labels, data.periods, short_forms=data.short_forms, clarification=answer,
        )

    result = parse(clarification)
    if result is None:
        # No key, or the call failed. Saying so beats falling back to the regex
        # parser here: this endpoint's contract is "what did you understand",
        # and a regex guess dressed up as an interpretation is the opposite of
        # what the confirmation step is for.
        raise HTTPException(
            status_code=503,
            detail="We can't read rules right now. Nothing was saved. Please try again in a minute.",
        )

    # A question with a standard answer - "which classes?" about a rule that
    # names none - is answered here and the sentence read again, once,
    # rather than being put to the admin.
    if result.unclear is not None and clarification is None:
        asked = result.unclear.question
        auto = rule_questions.standard_answer(result.unclear.reason, asked, payload.text, data.teacher_names)
        if auto:
            log("auto_answered", {"question": asked, "answer": auto})
            again = parse((asked, auto))
            if again is not None and again.rule is not None:
                # Shown for confirmation rather than saved straight away: the
                # admin should see the reading the standard answer gave.
                result, clarification = again, (asked, auto)

    if result.invalid is not None:
        log("invalid", {"error": str(result.invalid)[:500]})
        # The model answered, was told why its rule was refused, and still sent
        # one the schema would not take (see parse_rule_llm's retry). That is a
        # defect on our side, logged as one - not the admin's sentence being
        # unclear, and not "this kind of rule isn't supported", which would be
        # a claim nobody checked.
        return ConstraintInterpretResponse(understood=False, reason="parser_failed", explanation=(
            "We couldn't turn this into a rule this time. Nothing was saved. Try saying it a little "
            "differently, or as two shorter rules. We've noted it so we can fix it."
        ))

    if result.unclear is not None:
        u = result.unclear
        shown = rule_questions.finalise(u, payload.text, *names)
        log("unclear", {"reason": u.reason, "explanation": u.explanation, "question": u.question,
                        "readings": list(u.readings or []), "shown": shown})
        return ConstraintInterpretResponse(understood=False, **shown)

    unknown = _unknown_names(result.rule, data)
    # Saved without a "did you mean" when nothing about the reading is a guess:
    # every name it uses is in the sentence, and no check had to correct it.
    # Anything else is shown first - and so is any rule read with an answer,
    # since the answer may have been read differently from how it was meant.
    read_text = f"{payload.text} {clarification[1]}" if clarification else payload.text
    confident = (not unknown and not result.adjusted and clarification is None
                 and _plainly_read(result.rule, read_text, data.short_forms))
    log("interpreted", {"sentence": result.sentence, "rule": rule_to_dict(result.rule), "unknown_names": unknown,
                        "confident": confident, "clarification": list(clarification) if clarification else None})
    return ConstraintInterpretResponse(
        understood=True,
        sentence=result.sentence,
        rule=rule_to_dict(result.rule),
        unknown_names=unknown,
        suggestions=rule_questions.suggestions_for(unknown, *names) if unknown else {},
        confident=confident,
    )


@router.post("/confirm", response_model=ConstraintOut, status_code=201)
def confirm_constraint(
    payload: ConstraintConfirmRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Save a rule the admin has been shown and accepted.

    Takes the rule itself rather than re-parsing the text, so the rule that is
    stored is the one they read. Re-parsing could return something different,
    and then the sentence they agreed to would not be the rule in the database.
    """
    require_school_access(db, current_user, payload.school_id, min_role="admin")

    try:
        rule = rule_from_dict(payload.rule)
    except IRError as exc:
        raise HTTPException(status_code=422, detail=f"Not a valid rule: {exc}") from None

    data = _load_resolution_data(db, payload.school_id)
    missing = _unknown_names(rule, data)
    if missing:
        raise HTTPException(
            status_code=422,
            detail=(
                f"This rule mentions {', '.join(missing)}, which this school "
                f"doesn't have. Add them on the Data tab, or reword the rule."
            ),
        )

    is_hard, weight = _STRENGTH.get(rule.strength, (True, 1))
    constraint = Constraint(
        school_id=payload.school_id,
        type="ir",
        parameters=rule_to_dict(rule),
        is_hard=is_hard,
        weight=weight,
        # The confirmed sentence, not the parser's own summary - it is what the
        # admin agreed to, so it is what the UI should keep showing them.
        description=render_rule(rule),
        source_text=payload.source_text,
        parsed_by="llm-ir",
    )
    db.add(constraint)
    db.commit()
    db.refresh(constraint)
    rule_events.record(
        "confirmed", payload.source_text or constraint.description, school_id=payload.school_id,
        user_id=current_user.id, constraint_id=constraint.id,
        detail={"sentence": constraint.description, "rule": constraint.parameters},
    )
    return _to_out(db, constraint)


class _FeedbackIn(BaseModel):
    school_id: int
    text: str = Field(min_length=1, max_length=2000)
    # What the admin did with what the parser showed them.
    action: str = Field(pattern="^(cancelled|reworded)$")
    # What they were looking at: the sentence, or the question asked.
    shown: str | None = Field(default=None, max_length=2000)
    reworded_to: str | None = Field(default=None, max_length=2000)


@router.post("/feedback", status_code=204)
def rule_feedback(payload: _FeedbackIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """The Constraints tab reports a reading the admin turned down - Cancel, or
    Reword it. Recorded for the Rivelle team only; changes nothing."""
    require_school_access(db, current_user, payload.school_id, min_role="admin")
    rule_events.record(
        payload.action, payload.text, school_id=payload.school_id, user_id=current_user.id,
        detail={k: v for k, v in {"shown": payload.shown, "reworded_to": payload.reworded_to}.items() if v},
    )
