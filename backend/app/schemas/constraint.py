from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ConstraintCreate(BaseModel):
    school_id: int
    type: str
    parameters: dict[str, Any] = {}
    is_hard: bool = True
    weight: int = 1
    description: str | None = Field(default=None, max_length=2000)


class ConstraintUpdate(BaseModel):
    type: str | None = None
    parameters: dict[str, Any] | None = None
    is_hard: bool | None = None
    weight: int | None = None
    description: str | None = Field(default=None, max_length=2000)


class ConstraintAbout(BaseModel):
    """Who and what a rule is about - see app/services/constraint_about.py.
    The Constraints tab groups rules by this."""

    teachers: list[str] = []
    subjects: list[str] = []
    class_groups: list[str] = []
    # Dimensions the rule applies to one at a time without naming any:
    # "teacher" for "no teacher teaches more than 6 a day".
    every: list[str] = []


class ConstraintOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    school_id: int
    type: str
    parameters: dict[str, Any]
    is_hard: bool
    weight: int
    description: str | None
    # What the admin typed, and which parser read it. Exposed so the
    # "which phrasings are we failing to understand" question can be
    # answered from the API rather than needing database access.
    source_text: str | None = None
    parsed_by: str | None = None
    # Whether this specific constraint row is actually applied by the
    # solver (not just "is this type supported in general" - e.g. an
    # availability constraint with no matched teacher/day is still
    # recorded but not enforced). Computed from `parameters`, not stored,
    # so the UI can be honest without a DB column to keep in sync.
    enforced: bool = False
    # Human-readable warnings about this constraint contradicting another
    # one already saved - see _find_placement_conflicts in
    # app/routers/constraints.py. Informational, not blocking: a
    # contradictory constraint is still saved (the solver will just end up
    # unable to satisfy it), so the admin can see and fix it rather than
    # the save silently succeeding with no way to know something's wrong.
    conflicts: list[str] = []
    about: ConstraintAbout = ConstraintAbout()


class ConstraintParseRequest(BaseModel):
    school_id: int
    text: str = Field(max_length=2000)


class ConstraintBatchParseRequest(BaseModel):
    """See POST /api/constraints/batch - same idea as ConstraintParseRequest
    but `text` can contain several rules at once (one per line, or a
    paragraph naming multiple rules) instead of exactly one."""

    school_id: int
    text: str = Field(max_length=20000)


class ConstraintReparseRequest(BaseModel):
    """Re-parses new text into an EXISTING constraint row (same id),
    instead of creating a new one - see PUT /api/constraints/{id}/reparse.
    Lets an admin fix a typo or reword a rule without losing its identity
    (and without a stray delete+recreate in the UI's list ordering)."""

    text: str = Field(max_length=2000)


class ConstraintParseResponse(BaseModel):
    constraint: ConstraintOut
    # True if this constraint is actually enforced by the solver (currently
    # only workload_limit constraints with a matched teacher are). Lets the
    # UI be honest about which parsed rules actually affect generation.
    enforced: bool


# ---------------------------------------------------------------------------
# The general rule representation (see app/services/constraint_ir.py)
# ---------------------------------------------------------------------------


class RuleClarification(BaseModel):
    """The admin's answer to the one question asked about a sentence - a
    choice they clicked or a few words they typed. Read together with the
    sentence, so the rule is never retyped to give one missing detail."""

    question: str = Field(max_length=500)
    answer: str = Field(min_length=1, max_length=500)


class ConstraintInterpretRequest(BaseModel):
    school_id: int
    text: str = Field(max_length=2000)
    clarification: RuleClarification | None = None


class ConstraintInterpretResponse(BaseModel):
    """What one sentence was understood to mean, BEFORE anything is saved.

    Split from the old parse-and-save because the IR removed the signal that
    used to make a misreading visible. With nine fixed types, a rule the parser
    couldn't place landed in `scheduling_rule` and sat in the UI marked
    unenforced. With the IR, almost anything produces a valid rule - so a
    misread sentence becomes a constraint that the solver applies faithfully
    and the timetable is wrong with nothing anywhere to show it.

    `sentence` is the rule rendered back into English. It is not a nicety: it
    is the only thing the admin can check, and confirming it is what turns a
    guess into an instruction.
    """

    # Exactly one of these two paths is populated.
    understood: bool
    # --- when understood ---
    sentence: str | None = None
    rule: dict[str, Any] | None = None
    # Names the rule used that this school doesn't have. Non-empty means it
    # cannot be saved as-is, whatever else looks right.
    unknown_names: list[str] = []
    # Nothing in the reading is a guess - every name it uses is in the
    # sentence and no check corrected it - so it can be saved straight away,
    # with the sentence shown afterwards and an undo, rather than asked about.
    confident: bool = False
    # --- when not understood ---
    # several | ambiguous | too_vague | unknown_reference | not_a_rule |
    # contradictory | not_supported | parser_failed (services/rule_questions.py)
    reason: str | None = None
    explanation: str | None = None
    # At most one, and only when the answer changes the rule.
    question: str | None = None
    # Choices the admin can click, each a complete answer to the question
    # (for "several", the separate rules found).
    readings: list[str] = []
    # Names the admin typed that match nothing, with the school's names they
    # most likely mean - only where the school's data supports one. Filled
    # for unknown names whether or not the rest of the rule was understood.
    suggestions: dict[str, list[str]] = {}
    # Whether a typed answer to `question` is worth offering.
    can_answer: bool = False


class ConstraintConfirmRequest(BaseModel):
    """Save a rule the admin has just been shown and accepted.

    Takes the rule back rather than re-parsing the text: re-parsing could
    return something different from what was displayed, and then the sentence
    they agreed to would not be the rule that was stored.
    """

    school_id: int
    rule: dict[str, Any]
    # Kept so "which phrasings do we read well" stays answerable - see
    # Constraint.source_text.
    source_text: str
