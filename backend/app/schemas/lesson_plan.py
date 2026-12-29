"""Pydantic schemas for lesson plans - see app/models/lesson_plan.py."""
from datetime import date as date_type
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_DAYS = 93  # a term-ish ceiling; plans are for a day or a week


class LessonPlanFileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    filename: str
    content_type: str
    size_bytes: int
    created_at: datetime


class LessonPlanCreate(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    date_from: date_type
    date_to: date_type | None = None  # a one-day plan
    content: str | None = Field(default=None, max_length=20000)
    # Whose plan this is. Left out, it is the teacher whose email is the
    # signed-in account's.
    teacher_id: int | None = None

    @model_validator(mode="after")
    def _dates(self):
        if self.date_to is None:
            self.date_to = self.date_from
        if self.date_to < self.date_from:
            raise ValueError("The plan can't end before it starts.")
        if (self.date_to - self.date_from).days >= MAX_DAYS:
            raise ValueError("A lesson plan can cover up to about three months.")
        return self


class LessonPlanUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=160)
    date_from: date_type | None = None
    date_to: date_type | None = None
    content: str | None = Field(default=None, max_length=20000)


class LessonPlanReview(BaseModel):
    decision: Literal["approve", "request_changes"]
    comment: str | None = Field(default=None, max_length=4000)


class LessonPlanOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    school_id: int
    teacher_id: int | None
    teacher_name: str
    title: str
    date_from: date_type
    date_to: date_type
    content: str | None
    status: str
    reviewer_comment: str | None
    reviewed_by_name: str | None
    reviewed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    files: list[LessonPlanFileOut]
    # True for the account that wrote it - the only one that can edit.
    is_mine: bool = False
