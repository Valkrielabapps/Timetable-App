from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.core.rate_limit import check_ai_quota
from app.services.smart_import import add_missing_subjects, build_preview, smart_rows
from app.services.uploads import read_upload
from app.services.smart_import import needs_ai_reading
from app.services import plans
from app.models.school import School
from app.services import aliases as short_forms
from app.core.access import require_in_school, require_school_access
from app.core.auth import get_current_user
from app.core.database import get_db
from app.models.school import (
    ClassGroup, ElectiveBlock, ElectiveOption, Period, Subject, SubjectRequirement, Teacher, TimetableEntry,
)
from app.models.user import User
from app.schemas.bulk_import import BulkCommitIn, BulkImportOut, BulkPreviewOut
from app.schemas.teacher import TeacherCreate, TeacherOut, TeacherUpdate
from app.services.bulk_import import TEMPLATES, import_teachers

router = APIRouter(prefix="/api/teachers", tags=["teachers"])

_TEACHER_FIELDS = ("name", "email", "max_periods_per_week", "qualified_subjects", "qualified_grades")


def _clean_teacher_rows(raw: list[dict]) -> tuple[list[dict], list[str]]:
    """The previewed staff rows, keeping only what a teacher has: a name
    under 100 characters, an email that is one, a workload that's one number.
    A grades value is kept even when empty - empty is "every grade" for a new
    teacher. Returns (rows, what was skipped and why)."""
    from app.services.smart_import import _EMAIL, _WORKLOAD

    rows, skipped = [], []
    for r in raw:
        row = {k: (r.get(k) or "").strip() for k in _TEACHER_FIELDS if k in r}
        name = row.get("name", "")
        if not name:
            skipped.append("A row with no teacher's name was skipped.")
            continue
        if len(name) > 100:
            skipped.append(f"“{name[:40]}…” is longer than 100 characters, so it was skipped.")
            continue
        if row.get("email") and not _EMAIL.fullmatch(row["email"]):
            skipped.append(f"{name}: “{row['email'][:60]}” isn't an email address, so none was saved.")
            del row["email"]
        load = row.get("max_periods_per_week", "")
        if load:
            m = _WORKLOAD.fullmatch(load)
            if m and 1 <= int(m.group(1)) <= 80:
                row["max_periods_per_week"] = m.group(1)
            else:
                skipped.append(f"{name}: workload “{load[:20]}” isn't a number of periods, so none was saved.")
                del row["max_periods_per_week"]
        rows.append(row)
    return rows, skipped


def _drop_stale_subjects(db: Session, ids, already: list[int] | None, school_id: int):
    """Drop subject ids the teacher already had that no longer exist.

    A subject deleted before deletion cleaned up teachers' lists left its id
    behind, and the next edit (adding ENG2, say) sent it straight back and
    was refused as "Subject not found". Only ids the teacher already had are
    forgiven; a new id that isn't this school's is still refused below."""
    if not ids or not already:
        return ids
    known = {i for (i,) in db.query(Subject.id).filter(Subject.id.in_(set(ids)), Subject.school_id == school_id)}
    return [i for i in dict.fromkeys(ids) if i in known or i not in set(already)]


@router.post("", response_model=TeacherOut, status_code=201)
def create_teacher(payload: TeacherCreate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    require_school_access(db, current_user, payload.school_id, min_role="admin")
    require_in_school(db, Subject, payload.qualified_subject_ids, payload.school_id, "Subject")
    require_in_school(db, Period, payload.unavailable_period_ids, payload.school_id, "Period")
    plans.require_teacher_capacity(db, db.get(School, payload.school_id))
    teacher = Teacher(**payload.model_dump())
    db.add(teacher)
    db.commit()
    db.refresh(teacher)
    return teacher


@router.get("", response_model=list[TeacherOut])
def list_teachers(school_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    require_school_access(db, current_user, school_id)
    return db.query(Teacher).filter(Teacher.school_id == school_id).all()


@router.get("/{teacher_id}", response_model=TeacherOut)
def get_teacher(teacher_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    teacher = db.get(Teacher, teacher_id)
    if not teacher:
        raise HTTPException(status_code=404, detail="Teacher not found")
    require_school_access(db, current_user, teacher.school_id)
    return teacher


@router.put("/{teacher_id}", response_model=TeacherOut)
def update_teacher(teacher_id: int, payload: TeacherUpdate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    teacher = db.get(Teacher, teacher_id)
    if not teacher:
        raise HTTPException(status_code=404, detail="Teacher not found")
    require_school_access(db, current_user, teacher.school_id, min_role="admin")
    changes = payload.model_dump(exclude_unset=True)
    if changes.get("qualified_subject_ids") is not None:
        changes["qualified_subject_ids"] = _drop_stale_subjects(
            db, changes["qualified_subject_ids"], teacher.qualified_subject_ids, teacher.school_id)
    require_in_school(db, Subject, changes.get("qualified_subject_ids"), teacher.school_id, "Subject")
    require_in_school(db, Period, changes.get("unavailable_period_ids"), teacher.school_id, "Period")
    for field, value in changes.items():
        setattr(teacher, field, value)
    db.commit()
    db.refresh(teacher)
    return teacher


@router.delete("/{teacher_id}", status_code=204)
def delete_teacher(teacher_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    teacher = db.get(Teacher, teacher_id)
    if not teacher:
        raise HTTPException(status_code=404, detail="Teacher not found")
    require_school_access(db, current_user, teacher.school_id, min_role="admin")
    # A pin to a teacher who no longer exists doesn't fall back to "anyone
    # qualified" - the solver reads it as "only this teacher", finds nobody,
    # and fails with "no qualified teacher found", which points the admin at
    # qualifications rather than at the teacher they deleted. Clearing the pin
    # restores the normal choice among qualified staff.
    db.query(SubjectRequirement).filter(SubjectRequirement.preferred_teacher_id == teacher_id).update(
        {SubjectRequirement.preferred_teacher_id: None}
    )
    db.query(ElectiveOption).filter(ElectiveOption.preferred_teacher_id == teacher_id).update(
        {ElectiveOption.preferred_teacher_id: None}
    )
    # The database clears this too (ON DELETE SET NULL), but SQLite only does
    # when foreign keys are switched on - doing it here doesn't depend on that.
    db.query(ClassGroup).filter(ClassGroup.class_teacher_id == teacher_id).update(
        {ClassGroup.class_teacher_id: None}
    )
    db.query(SubjectRequirement).filter(SubjectRequirement.assistant_teacher_id == teacher_id).update(
        {SubjectRequirement.assistant_teacher_id: None}
    )
    # A shortlist ("Priya or Joseph") naming them would otherwise show an
    # "Unknown teacher" on the plan. One name left is a pin to that teacher.
    sections = db.query(ClassGroup.id).filter(ClassGroup.school_id == teacher.school_id)
    for r in db.query(SubjectRequirement).filter(SubjectRequirement.class_group_id.in_(sections)).all():
        if r.allowed_teacher_ids and teacher_id in r.allowed_teacher_ids:
            left = [t for t in r.allowed_teacher_ids if t != teacher_id]
            if len(left) >= 2:
                r.allowed_teacher_ids = left
            else:
                r.allowed_teacher_ids = None
                if left and r.preferred_teacher_id is None:
                    r.preferred_teacher_id = left[0]
    blocks = db.query(ElectiveBlock.id).filter(ElectiveBlock.school_id == teacher.school_id)
    for o in db.query(ElectiveOption).filter(ElectiveOption.block_id.in_(blocks)).all():
        if o.allowed_teacher_ids and teacher_id in o.allowed_teacher_ids:
            left = [t for t in o.allowed_teacher_ids if t != teacher_id]
            if len(left) >= 2:
                o.allowed_teacher_ids = left
            else:
                o.allowed_teacher_ids = None
                if left and o.preferred_teacher_id is None:
                    o.preferred_teacher_id = left[0]
    # Their lessons in generated timetables stay, as "No teacher yet" - on
    # Postgres the foreign key otherwise refuses to delete a teacher who was
    # ever timetabled.
    db.query(TimetableEntry).filter(TimetableEntry.teacher_id == teacher_id).update(
        {TimetableEntry.teacher_id: None}, synchronize_session=False,
    )
    db.query(TimetableEntry).filter(TimetableEntry.assistant_teacher_id == teacher_id).update(
        {TimetableEntry.assistant_teacher_id: None}, synchronize_session=False,
    )
    db.delete(teacher)
    db.commit()


@router.get("/bulk-import/template")
def download_teachers_template():
    return Response(
        content=TEMPLATES["teachers"],
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="teachers_template.csv"'},
    )


@router.post("/bulk-import", response_model=BulkImportOut)
async def bulk_import_teachers(
    school_id: int = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Upload a CSV or .xlsx of teachers (columns: name, email,
    max_periods_per_week, qualified_subjects - subject names separated by
    ';' or ',') instead of adding them one at a time. Subjects should be
    imported/added first so qualified_subjects can resolve against them;
    see app/services/bulk_import.py for what happens to an unresolvable
    subject name (the teacher still gets created, with a warning).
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
            "teachers", file.filename, content,
            school_subjects=[x.name for x in db.query(Subject).filter(Subject.school_id == school_id)],
            school_grades=sorted({g for (g,) in db.query(ClassGroup.grade).filter(ClassGroup.school_id == school_id) if g}),
            aliases=short_forms.for_school(db, school_id),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    new_subjects = add_missing_subjects(db, school_id, rows)
    school = db.get(School, school_id)
    result = import_teachers(db, school_id, rows, max_new=plans.teachers_remaining(db, school),
                             limit_message=plans.teachers_limit_message(school))
    return BulkImportOut(created=result.created, updated=result.updated, errors=result.errors,
                         sheet=info["sheet"], read_as=info["read_as"], matched=info["matched"],
                         new_subjects=new_subjects)


@router.post("/bulk-import/preview", response_model=BulkPreviewOut)
async def preview_teachers_import(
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
        return build_preview(db, school_id, "teachers", file.filename, content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/bulk-import/commit", response_model=BulkImportOut)
def commit_teachers_import(
    payload: BulkCommitIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Save the rows the school saw in the preview, as they were shown - and
    only what a teacher has. A row or value that can't be saved is named back
    to the school, never dropped without a word."""
    school_id = payload.school_id
    require_school_access(db, current_user, school_id, min_role="admin")
    rows, skipped = _clean_teacher_rows(payload.rows)
    new_subjects = add_missing_subjects(db, school_id, rows)
    school = db.get(School, school_id)
    result = import_teachers(db, school_id, rows, max_new=plans.teachers_remaining(db, school),
                             limit_message=plans.teachers_limit_message(school))
    result.errors = skipped + result.errors
    # The short forms its answers confirmed, never asked about again.
    if payload.remember:
        short_forms.remember_many(db, school_id, payload.remember, source="teachers")
        db.commit()
    return BulkImportOut(created=result.created, updated=result.updated, errors=result.errors,
                         new_subjects=new_subjects)
