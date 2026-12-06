from pydantic import BaseModel, Field


class BulkImportOut(BaseModel):
    """Result of one bulk-import upload - see app/services/bulk_import.py.
    Shared across the subjects/rooms/teachers/class-groups routers since
    they all report the same shape."""

    created: int
    updated: int
    errors: list[str]
    # How a school's own sheet was read (subjects and teachers - see
    # app/services/smart_import.py): which sheet, and each heading as what.
    sheet: str | None = None
    read_as: list[str] = []
    # Values read as something else: "“Maths” as Mathematics", "“IX” as Grade 9".
    matched: list[str] = []
    # Subjects a teacher sheet named that didn't exist yet, now added.
    new_subjects: list[str] = []


class BulkPreviewOut(BaseModel):
    """A school's own sheet as it would be saved - nothing saved yet. See
    app/services/smart_import.py:build_preview."""

    kind: str
    total: int
    subject_count: int
    will_update: int
    rows: list[dict[str, str]]
    # Per row: doubtful readings ("“Comp Sci” → Computer Science?") and
    # what the checks found ("No subjects").
    row_notes: list[list[str]]
    sheet: str | None = None
    read_as: list[str] = []
    matched: list[str] = []
    doubtful: list[str] = []
    checks: list[str] = []
    # Asked before saving - each option carries the edits to the rows above.
    # See app/services/smart_import.py:make_questions.
    questions: list[dict] = []
    new_subjects: list[str] = []
    # A subject list: the school's subjects now, so each row can say whether
    # it's already here or new as the school edits it; and whether the AI
    # took part (False: read by the built-in rules alone).
    existing_subjects: list[str] = []
    used_ai: bool | None = None
    # A staff list: each teacher already here as they are now ({name:
    # {subjects, grades, email, max_periods_per_week}}), so each row can say
    # whether it's new or what it adds to someone already here.
    existing_teachers: dict[str, dict] = {}


class BulkCommitIn(BaseModel):
    """The previewed rows, saved as shown."""

    school_id: int
    rows: list[dict[str, str]] = Field(max_length=5000)
    # Short forms confirmed by the answers to the preview's questions
    # ({kind, text, meaning}), kept for the school - services/aliases.py.
    remember: list[dict[str, str]] = Field(default_factory=list, max_length=500)
