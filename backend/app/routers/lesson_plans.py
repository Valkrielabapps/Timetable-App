"""
Lesson plans: a teacher writes one in the app or uploads documents (Word,
Excel, PDF...), and a school admin reads it and approves it or sends it back
with a comment. See app/models/lesson_plan.py.

Who can do what:
  - any member of the school (a teacher signs in as a viewer) can hand in a
    plan, and edit, add documents to or delete the ones they wrote. Editing a
    plan that was approved or sent back puts it back in the admin's queue.
  - a teacher sees only their own plans; an admin sees everyone's.
  - only an admin can approve a plan or ask for changes.

Documents are checked (type, size, and that the bytes match the type) and kept
in cloud storage; they are only ever read back through this API.
"""
import mimetypes
import re
import uuid
from datetime import datetime, timezone
from pathlib import PurePosixPath
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.access import require_in_school, require_school_access
from app.core.auth import get_current_user
from app.core.database import get_db
from app.core.rate_limit import check_quota
from app.models.lesson_plan import (
    STATUS_APPROVED, STATUS_CHANGES, STATUS_SUBMITTED, STATUSES, LessonPlan, LessonPlanFile,
)
from app.models.school import School, Teacher
from app.models.user import User
from app.schemas.lesson_plan import (
    LessonPlanCreate, LessonPlanFileOut, LessonPlanOut, LessonPlanReview, LessonPlanUpdate, MAX_DAYS,
)
from app.services import file_storage, plans

router = APIRouter(prefix="/api/schools/{school_id}/lesson-plans", tags=["lesson-plans"])

MAX_FILE_BYTES = 15 * 1024 * 1024
MAX_FILES_PER_PLAN = 5

_ZIP = (b"PK\x03\x04",)
_OLE = (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",)
# extension -> (content type, what the first bytes must be; None = anything)
ALLOWED_FILES: dict[str, tuple[str, tuple[bytes, ...] | None]] = {
    ".pdf": ("application/pdf", (b"%PDF",)),
    ".docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", _ZIP),
    ".xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", _ZIP),
    ".pptx": ("application/vnd.openxmlformats-officedocument.presentationml.presentation", _ZIP),
    ".doc": ("application/msword", _OLE),
    ".xls": ("application/vnd.ms-excel", _OLE),
    ".ppt": ("application/vnd.ms-powerpoint", _OLE),
    ".odt": ("application/vnd.oasis.opendocument.text", _ZIP),
    ".ods": ("application/vnd.oasis.opendocument.spreadsheet", _ZIP),
    ".odp": ("application/vnd.oasis.opendocument.presentation", _ZIP),
    ".rtf": ("application/rtf", (b"{\\rtf",)),
    ".txt": ("text/plain", None),
    ".csv": ("text/csv", None),
    ".png": ("image/png", (b"\x89PNG",)),
    ".jpg": ("image/jpeg", (b"\xff\xd8\xff",)),
    ".jpeg": ("image/jpeg", (b"\xff\xd8\xff",)),
}


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _clean_filename(raw: str | None) -> str:
    name = PurePosixPath((raw or "").replace("\\", "/")).name
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip().strip(".")
    return name[:120] or "document"


def _require_unlocked(db: Session, school_id: int) -> None:
    """A school whose free days are over is read-only for admins (see
    app/core/access.py); teachers handing in plans stop with it."""
    school = db.get(School, school_id)
    if school is not None and plans.is_locked(school):
        raise HTTPException(status_code=402, detail=plans.LOCKED_MESSAGE)


def _out(plan: LessonPlan, user: User) -> LessonPlanOut:
    out = LessonPlanOut.model_validate(plan)
    out.is_mine = plan.author_user_id == user.id
    return out


def _get_plan(db: Session, school_id: int, plan_id: int) -> LessonPlan:
    plan = db.get(LessonPlan, plan_id)
    if plan is None or plan.school_id != school_id:
        raise HTTPException(status_code=404, detail="Lesson plan not found")
    return plan


def _own_plan_or_403(plan: LessonPlan, user: User) -> None:
    if plan.author_user_id != user.id:
        raise HTTPException(status_code=403, detail="Only the person who wrote this lesson plan can change it.")


def _back_to_review(plan: LessonPlan) -> None:
    """Any change by the author puts the plan back in the admin's queue."""
    plan.status = STATUS_SUBMITTED
    plan.reviewer_comment = None
    plan.reviewed_by_user_id = None
    plan.reviewed_by_name = None
    plan.reviewed_at = None


def _teacher_for(db: Session, school_id: int, user: User, teacher_id: int | None) -> Teacher:
    if teacher_id is not None:
        require_in_school(db, Teacher, teacher_id, school_id, "Teacher")
        return db.get(Teacher, teacher_id)
    teacher = (
        db.query(Teacher)
        .filter(Teacher.school_id == school_id, func.lower(Teacher.email) == (user.email or "").lower())
        .first()
    )
    if teacher is None:
        raise HTTPException(
            status_code=422,
            detail="Choose which teacher this lesson plan is for - your email isn't on a teacher in this school.",
        )
    return teacher


@router.get("", response_model=list[LessonPlanOut])
def list_lesson_plans(
    school_id: int,
    status: str | None = None,
    teacher_id: int | None = None,
    mine: bool = False,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """A teacher gets their own plans; an admin gets everyone's (or, with
    mine=true, only their own). Latest first."""
    role = require_school_access(db, current_user, school_id)
    if status is not None and status not in STATUSES:
        raise HTTPException(status_code=422, detail=f"Unknown status: {status!r}.")
    q = db.query(LessonPlan).filter(LessonPlan.school_id == school_id)
    if role != "admin" or mine:
        q = q.filter(LessonPlan.author_user_id == current_user.id)
    if status:
        q = q.filter(LessonPlan.status == status)
    if teacher_id is not None:
        q = q.filter(LessonPlan.teacher_id == teacher_id)
    rows = q.order_by(LessonPlan.date_from.desc(), LessonPlan.id.desc()).limit(500).all()
    return [_out(p, current_user) for p in rows]


@router.post("", response_model=LessonPlanOut, status_code=201)
def create_lesson_plan(
    school_id: int,
    data: LessonPlanCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    require_school_access(db, current_user, school_id)
    _require_unlocked(db, school_id)
    check_quota(f"lesson-plan:{current_user.id}", limit=100, window_seconds=3600)
    teacher = _teacher_for(db, school_id, current_user, data.teacher_id)
    plan = LessonPlan(
        school_id=school_id,
        teacher_id=teacher.id,
        teacher_name=teacher.name,
        author_user_id=current_user.id,
        title=data.title.strip(),
        date_from=data.date_from,
        date_to=data.date_to,
        content=(data.content or "").strip() or None,
        status=STATUS_SUBMITTED,
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)
    return _out(plan, current_user)


@router.get("/{plan_id}", response_model=LessonPlanOut)
def get_lesson_plan(
    school_id: int,
    plan_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    role = require_school_access(db, current_user, school_id)
    plan = _get_plan(db, school_id, plan_id)
    if role != "admin" and plan.author_user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Lesson plan not found")
    return _out(plan, current_user)


@router.patch("/{plan_id}", response_model=LessonPlanOut)
def update_lesson_plan(
    school_id: int,
    plan_id: int,
    data: LessonPlanUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    require_school_access(db, current_user, school_id)
    _require_unlocked(db, school_id)
    plan = _get_plan(db, school_id, plan_id)
    _own_plan_or_403(plan, current_user)
    fields = data.model_dump(exclude_unset=True)
    if fields.get("title") is not None:
        plan.title = fields["title"].strip()
    if "content" in fields:
        plan.content = (fields["content"] or "").strip() or None
    start = fields.get("date_from") or plan.date_from
    end = fields.get("date_to") or plan.date_to
    if "date_from" in fields and "date_to" not in fields and end < start:
        end = start  # moving a one-day plan moves its end with it
    if end < start:
        raise HTTPException(status_code=422, detail="The plan can't end before it starts.")
    if (end - start).days >= MAX_DAYS:
        raise HTTPException(status_code=422, detail="A lesson plan can cover up to about three months.")
    plan.date_from, plan.date_to = start, end
    _back_to_review(plan)
    db.commit()
    db.refresh(plan)
    return _out(plan, current_user)


@router.delete("/{plan_id}", status_code=204)
def delete_lesson_plan(
    school_id: int,
    plan_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """The author, or an admin, can remove a plan (and its documents)."""
    role = require_school_access(db, current_user, school_id)
    plan = _get_plan(db, school_id, plan_id)
    if role != "admin":
        _own_plan_or_403(plan, current_user)
    keys = [f.storage_key for f in plan.files]
    db.delete(plan)
    db.commit()
    for key in keys:
        file_storage.delete(key)
    return Response(status_code=204)


@router.post("/{plan_id}/files", response_model=LessonPlanFileOut, status_code=201)
def upload_lesson_plan_file(
    school_id: int,
    plan_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    require_school_access(db, current_user, school_id)
    _require_unlocked(db, school_id)
    plan = _get_plan(db, school_id, plan_id)
    _own_plan_or_403(plan, current_user)
    check_quota(f"lesson-plan-upload:{current_user.id}", limit=60, window_seconds=3600)
    if len(plan.files) >= MAX_FILES_PER_PLAN:
        raise HTTPException(status_code=422, detail=f"A lesson plan can have up to {MAX_FILES_PER_PLAN} documents.")
    if not file_storage.configured():
        raise HTTPException(
            status_code=503,
            detail="Uploading documents isn't switched on yet. You can still write the lesson plan in the app.",
        )

    filename = _clean_filename(file.filename)
    ext = PurePosixPath(filename).suffix.lower()
    if ext not in ALLOWED_FILES:
        raise HTTPException(
            status_code=422,
            detail="That kind of file can't be uploaded. Use Word, Excel, PowerPoint, PDF, a picture, or a text file.",
        )
    content_type, signature = ALLOWED_FILES[ext]
    data = file.file.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail=f"That file is over {MAX_FILE_BYTES // (1024 * 1024)} MB.")
    if not data:
        raise HTTPException(status_code=422, detail="That file is empty.")
    if signature is not None and not data.startswith(signature):
        raise HTTPException(status_code=422, detail="That file doesn't look like a real " + ext.lstrip(".").upper() + " file.")

    key = f"lesson-plans/{school_id}/{plan.id}/{uuid.uuid4().hex}{ext}"
    try:
        file_storage.put(key, data, content_type)
    except file_storage.StorageNotConfigured:
        raise HTTPException(status_code=503, detail="Uploading documents isn't switched on yet.")
    except Exception:  # noqa: BLE001 - the storage service is down or misconfigured
        raise HTTPException(status_code=502, detail="The file couldn't be saved just now. Please try again.")
    row = LessonPlanFile(plan_id=plan.id, filename=filename, content_type=content_type, size_bytes=len(data), storage_key=key)
    db.add(row)
    _back_to_review(plan)
    db.commit()
    db.refresh(row)
    return row


def _get_file(plan: LessonPlan, file_id: int) -> LessonPlanFile:
    f = next((f for f in plan.files if f.id == file_id), None)
    if f is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return f


@router.get("/{plan_id}/files/{file_id}")
def download_lesson_plan_file(
    school_id: int,
    plan_id: int,
    file_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    role = require_school_access(db, current_user, school_id)
    plan = _get_plan(db, school_id, plan_id)
    if role != "admin" and plan.author_user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Lesson plan not found")
    f = _get_file(plan, file_id)
    try:
        data = file_storage.get(f.storage_key)
    except file_storage.StorageNotConfigured:
        raise HTTPException(status_code=503, detail="Documents aren't available right now.")
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=502, detail="The document couldn't be fetched just now. Please try again.")
    return Response(
        content=data,
        media_type=f.content_type or mimetypes.guess_type(f.filename)[0] or "application/octet-stream",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(f.filename)}",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


@router.delete("/{plan_id}/files/{file_id}", status_code=204)
def delete_lesson_plan_file(
    school_id: int,
    plan_id: int,
    file_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    require_school_access(db, current_user, school_id)
    _require_unlocked(db, school_id)
    plan = _get_plan(db, school_id, plan_id)
    _own_plan_or_403(plan, current_user)
    f = _get_file(plan, file_id)
    key = f.storage_key
    plan.files.remove(f)
    _back_to_review(plan)
    db.commit()
    file_storage.delete(key)
    return Response(status_code=204)


@router.post("/{plan_id}/review", response_model=LessonPlanOut)
def review_lesson_plan(
    school_id: int,
    plan_id: int,
    data: LessonPlanReview,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """An admin approves a plan, or sends it back with a comment."""
    require_school_access(db, current_user, school_id, min_role="admin")
    plan = _get_plan(db, school_id, plan_id)
    comment = (data.comment or "").strip() or None
    if data.decision == "request_changes" and comment is None:
        raise HTTPException(status_code=422, detail="Say what needs to change, so the teacher knows.")
    plan.status = STATUS_APPROVED if data.decision == "approve" else STATUS_CHANGES
    plan.reviewer_comment = comment
    plan.reviewed_by_user_id = current_user.id
    plan.reviewed_by_name = current_user.name or current_user.email
    plan.reviewed_at = _now()
    db.commit()
    db.refresh(plan)
    return _out(plan, current_user)
