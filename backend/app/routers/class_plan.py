"""
Every section's weekly plan from the school's allotment sheet - see
app/services/class_plan.py.

    POST /api/class-plan/preview   read the file: the plan and the questions (saves nothing)
    POST /api/class-plan/commit    save the previewed plan with the answers
    GET  /api/class-plan/status    what the school has set up already, and the import it can still undo
    POST /api/class-plan/undo      undo an import (for a day after it's made)
"""
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.access import require_school_access
from app.core.auth import get_current_user
from app.core.database import get_db
from app.models.user import User
from app.core.rate_limit import check_ai_quota
from app.models.school import School
from app.services import class_plan, plans, problem_log
from app.services.smart_import import needs_ai_reading, transcription_summary
from app.services.uploads import read_upload

router = APIRouter(prefix="/api/class-plan", tags=["class plan"])


@router.post("/preview")
async def preview_plan(
    school_id: int = Form(...),
    file: UploadFile = File(...),
    staff_file: UploadFile | None = File(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """staff_file: the school's staff list, optional - short names in the
    file (last year's timetable especially) are matched to the names on it,
    and everyone on it is added as a teacher."""
    require_school_access(db, current_user, school_id, min_role="admin")
    if needs_ai_reading(file.filename) or (staff_file and needs_ai_reading(staff_file.filename or "")):
        # A PDF or photo is written out by the AI first.
        plans.require_ai(db, db.get(School, school_id))
        check_ai_quota("ai-import", current_user.id, per_hour=30)
    content = await read_upload(file)
    staff = (staff_file.filename, await read_upload(staff_file)) if staff_file and staff_file.filename else None
    try:
        return class_plan.build_preview(db, school_id, file.filename, content, staff_file=staff)
    except ValueError as exc:
        # On the admin page: which file, and for a scan or photo what it was
        # read as - the one thing that can't be seen from outside.
        problem_log.record("import_failed", f"{file.filename}: {exc}", school_id=school_id, user_id=current_user.id,
                           detail={"file": file.filename, "message": str(exc),
                                   "read_as": transcription_summary(content) if needs_ai_reading(file.filename) else None})
        raise HTTPException(status_code=400, detail=str(exc))


class PlanCommitIn(BaseModel):
    school_id: int
    plan: dict
    answers: dict[str, str] = Field(default_factory=dict)
    file_name: str | None = Field(default=None, max_length=200)


@router.post("/commit")
def commit_plan(payload: PlanCommitIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    require_school_access(db, current_user, payload.school_id, min_role="admin")
    if len(payload.plan.get("tables", [])) > 300:
        raise HTTPException(status_code=400, detail="That plan is too big to save in one go.")
    try:
        return class_plan.commit(db, payload.school_id, payload.plan, payload.answers, user_id=current_user.id,
                                 file_name=payload.file_name)
    except class_plan.PlanError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/status")
def status(school_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """For the box before a file is read: the week, sections, teachers and
    subjects the school already has (so it can say what an import will and
    won't change), and the latest import that can still be undone."""
    from app.models.school import ClassGroup, Period, Subject, SubjectRequirement, Teacher
    from app.services import import_undo
    from app.services.timetable_structure import lesson_numbers

    require_school_access(db, current_user, school_id)
    periods = db.query(Period).filter(Period.school_id == school_id).all()
    per_day: dict[int, int] = {}
    numbers = lesson_numbers(periods)
    for p in periods:
        if p.id in numbers:
            per_day[p.day_of_week] = per_day.get(p.day_of_week, 0) + 1
    groups = [g.id for g in db.query(ClassGroup.id).filter(ClassGroup.school_id == school_id)]
    planned = {r for (r,) in db.query(SubjectRequirement.class_group_id).filter(
        SubjectRequirement.class_group_id.in_(groups)).distinct()} if groups else set()
    last = import_undo.last(db, school_id)
    return {
        "week": {"days": sorted(per_day), "periods": {str(d): n for d, n in sorted(per_day.items())}} if per_day else None,
        "sections": len(groups),
        "sections_with_plan": len(planned),
        "teachers": db.query(Teacher).filter(Teacher.school_id == school_id).count(),
        "subjects": db.query(Subject).filter(Subject.school_id == school_id).count(),
        "last_import": import_undo.describe(last) if last else None,
    }


class UndoIn(BaseModel):
    school_id: int
    import_id: int


@router.post("/undo")
def undo_import(payload: UndoIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    from app.services import import_undo

    require_school_access(db, current_user, payload.school_id, min_role="admin")
    try:
        return import_undo.undo(db, payload.school_id, payload.import_id)
    except import_undo.UndoError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
