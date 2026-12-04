from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.core.rate_limit import check_ai_quota
from app.services.smart_import import build_preview, smart_rows
from app.services.uploads import read_upload
from app.services.smart_import import needs_ai_reading
from app.services import plans
from app.models.school import School
from app.services import aliases as short_forms
from app.core.access import require_school_access
from app.core.auth import get_current_user
from app.core.database import get_db
from app.models.school import (
    ClassGroup,
    ElectiveBlock, ElectiveOption, Subject, SubjectFreeze, SubjectRequirement, Teacher, TimetableEntry,
)
from app.models.user import User
from app.schemas.bulk_import import BulkCommitIn, BulkImportOut, BulkPreviewOut
from app.schemas.subject import SubjectCreate, SubjectOut, SubjectUpdate
from app.services.bulk_import import TEMPLATES, import_subjects

router = APIRouter(prefix="/api/subjects", tags=["subjects"])


@router.post("", response_model=SubjectOut, status_code=201)
def create_subject(payload: SubjectCreate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    require_school_access(db, current_user, payload.school_id, min_role="admin")
    subject = Subject(**payload.model_dump())
    db.add(subject)
    db.commit()
    db.refresh(subject)
    return subject


@router.get("", response_model=list[SubjectOut])
def list_subjects(school_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    require_school_access(db, current_user, school_id)
    return db.query(Subject).filter(Subject.school_id == school_id).all()


@router.get("/{subject_id}", response_model=SubjectOut)
def get_subject(subject_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    subject = db.get(Subject, subject_id)
    if not subject:
        raise HTTPException(status_code=404, detail="Subject not found")
    require_school_access(db, current_user, subject.school_id)
    return subject


@router.put("/{subject_id}", response_model=SubjectOut)
def update_subject(subject_id: int, payload: SubjectUpdate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    subject = db.get(Subject, subject_id)
    if not subject:
        raise HTTPException(status_code=404, detail="Subject not found")
    require_school_access(db, current_user, subject.school_id, min_role="admin")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(subject, field, value)
    db.commit()
    db.refresh(subject)
    return subject


@router.delete("/{subject_id}", status_code=204)
def delete_subject(subject_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    subject = db.get(Subject, subject_id)
    if not subject:
        raise HTTPException(status_code=404, detail="Subject not found")
    require_school_access(db, current_user, subject.school_id, min_role="admin")
    # SubjectRequirement.subject_id has no ORM-level relationship/cascade
    # back to Subject (only class_group_id does - see the model), so a
    # bare db.delete(subject) here left orphaned requirement rows behind:
    # invisible in the UI (DataEntryTab only iterates over subjects that
    # still exist), but still summed by the solver as real demand,
    # silently doubling a class group's actual periods/week and making
    # generation infeasible for no visible reason. Deleting them
    # explicitly here closes that gap. See dedupe_orphaned_requirements.py
    # for a one-off cleanup of any orphans a pre-fix delete already left.
    db.query(SubjectRequirement).filter(SubjectRequirement.subject_id == subject_id).delete()
    # Timetable entries reference the subject too, with no cascade. On
    # Postgres a subject that was ever scheduled could not be deleted at all -
    # the foreign key refused it and the request came back as a 500. Its
    # lessons go with it, as a deleted section's do.
    db.query(TimetableEntry).filter(TimetableEntry.subject_id == subject_id).delete(synchronize_session=False)
    # A frozen subject that no longer exists has nothing to keep.
    db.query(SubjectFreeze).filter(SubjectFreeze.subject_id == subject_id).delete()
    # Same orphan problem for block options, with a worse failure: a block
    # whose last option is gone would still reserve the section's periods for
    # nothing at all. Options go, and so does any block left empty by it. A
    # block left with one option still schedules correctly - it is just a
    # subject everyone in that block takes - so it is kept for the admin to see.
    affected_blocks = {
        o.block_id for o in db.query(ElectiveOption).filter(ElectiveOption.subject_id == subject_id).all()
    }
    option_ids = [o.id for o in db.query(ElectiveOption).filter(ElectiveOption.subject_id == subject_id).all()]
    if option_ids:
        db.query(TimetableEntry).filter(TimetableEntry.elective_option_id.in_(option_ids)).update(
            {TimetableEntry.elective_option_id: None}, synchronize_session=False,
        )
    db.query(ElectiveOption).filter(ElectiveOption.subject_id == subject_id).delete()
    for block_id in affected_blocks:
        remaining = db.query(ElectiveOption).filter(ElectiveOption.block_id == block_id).count()
        if remaining == 0:
            db.query(TimetableEntry).filter(TimetableEntry.elective_block_id == block_id).update(
                {TimetableEntry.elective_block_id: None}
            )
            db.query(ElectiveBlock).filter(ElectiveBlock.id == block_id).delete()
    # Teachers qualified in it: otherwise the deleted id stays in their list,
    # and the next edit to that teacher (adding a subject) sends it back and
    # is refused as "Subject not found".
    for t in db.query(Teacher).filter(Teacher.school_id == subject.school_id).all():
        if subject_id in (t.qualified_subject_ids or []):
            t.qualified_subject_ids = [i for i in t.qualified_subject_ids if i != subject_id]
    db.delete(subject)
    db.commit()


@router.get("/bulk-import/template")
def download_subjects_template():
    """A starter CSV - see app/services/bulk_import.py:TEMPLATES."""
    return Response(
        content=TEMPLATES["subjects"],
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="subjects_template.csv"'},
    )


@router.post("/bulk-import", response_model=BulkImportOut)
async def bulk_import_subjects(
    school_id: int = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Upload a CSV or .xlsx of subjects (columns: name, required_room_type)
    instead of adding them one at a time. Upserts by name - re-uploading
    after fixing a typo updates rather than duplicates. See
    app/services/bulk_import.py for the parsing/import logic and the
    best-effort error-handling philosophy (one bad row doesn't block the
    rest of the file).
    """
    require_school_access(db, current_user, school_id, min_role="admin")
    # Reading the sheet can call the AI model.
    check_ai_quota("ai-import", current_user.id, per_hour=30)
    if needs_ai_reading(file.filename):
        plans.require_ai(db, db.get(School, school_id))  # a PDF or photo is written out by the AI
    content = await read_upload(file)
    # The school's own sheet, whatever its layout - see app/services/smart_import.py.
    try:
        rows, info = smart_rows(
            "subjects", file.filename, content,
            school_subjects=[x.name for x in db.query(Subject).filter(Subject.school_id == school_id)],
            school_grades=sorted({g for (g,) in db.query(ClassGroup.grade).filter(ClassGroup.school_id == school_id) if g}),
            aliases=short_forms.for_school(db, school_id),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    new_subjects = []
    result = import_subjects(db, school_id, rows)
    return BulkImportOut(created=result.created, updated=result.updated, errors=result.errors,
                         sheet=info["sheet"], read_as=info["read_as"], matched=info["matched"],
                         new_subjects=new_subjects)


@router.post("/bulk-import/preview", response_model=BulkPreviewOut)
async def preview_subjects_import(
    school_id: int = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Read the school's sheet and show it as it would be saved, with
    anything doubtful flagged. Saves nothing - the school then clicks
    Import, which sends these rows to /bulk-import/commit."""
    require_school_access(db, current_user, school_id, min_role="admin")
    # Reading the sheet can call the AI model.
    check_ai_quota("ai-import", current_user.id, per_hour=30)
    if needs_ai_reading(file.filename):
        plans.require_ai(db, db.get(School, school_id))  # a PDF or photo is written out by the AI
    content = await read_upload(file)
    try:
        return build_preview(db, school_id, "subjects", file.filename, content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/bulk-import/commit", response_model=BulkImportOut)
def commit_subjects_import(
    payload: BulkCommitIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Save the rows the school saw in the preview, as they were shown -
    and only what a subject has: its name and room type. A row that can't be
    a subject is named back to the school, never dropped without a word."""
    school_id = payload.school_id
    require_school_access(db, current_user, school_id, min_role="admin")
    rows, skipped = [], []
    for r in payload.rows:
        name = (r.get("name") or "").strip()
        room = (r.get("required_room_type") or "").strip()
        if not name:
            skipped.append("A row with no subject name was skipped.")
        elif len(name) > 100:
            skipped.append(f"“{name[:40]}…” is longer than 100 characters, so it was skipped.")
        elif len(room) > 100:
            skipped.append(f"“{name}”: its room type is longer than 100 characters, so it was skipped.")
        else:
            rows.append({"name": name, "required_room_type": room})
    new_subjects = []
    result = import_subjects(db, school_id, rows)
    result.errors = skipped + result.errors
    # The short forms its answers confirmed, never asked about again.
    if payload.remember:
        short_forms.remember_many(db, school_id, payload.remember, source="subjects")
        db.commit()
    return BulkImportOut(created=result.created, updated=result.updated, errors=result.errors,
                         new_subjects=new_subjects)
