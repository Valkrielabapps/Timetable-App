"""
Lesson plans teachers hand in for a day or a week, and the documents they
attach, so a coordinator or admin can read and approve them.

A plan is either written straight into the app (`content`), or carries
uploaded documents (LessonPlanFile - Word, Excel, PDF and so on, kept in
cloud storage, see app/services/file_storage.py), or both. See
app/routers/lesson_plans.py for who can do what.
"""
from datetime import datetime, timezone

from sqlalchemy import Column, Date, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import relationship

from app.core.database import Base


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


STATUS_SUBMITTED = "submitted"
STATUS_APPROVED = "approved"
STATUS_CHANGES = "changes_requested"
STATUSES = (STATUS_SUBMITTED, STATUS_APPROVED, STATUS_CHANGES)


class LessonPlan(Base):
    __tablename__ = "lesson_plans"

    id = Column(Integer, primary_key=True)
    school_id = Column(Integer, ForeignKey("schools.id"), nullable=False, index=True)
    # Whose plan it is. Cleared (not deleted) if the teacher is removed from
    # the school; the name below is kept so the plan still reads properly.
    teacher_id = Column(Integer, ForeignKey("teachers.id", ondelete="SET NULL"), nullable=True, index=True)
    teacher_name = Column(String(200), nullable=False)
    # The account that wrote it - the only one that can edit it.
    author_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    title = Column(String(160), nullable=False)
    # The days it covers: one day (same date twice) or a week or more.
    date_from = Column(Date, nullable=False, index=True)
    date_to = Column(Date, nullable=False)
    content = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, default=STATUS_SUBMITTED, index=True)
    reviewer_comment = Column(Text, nullable=True)
    reviewed_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_by_name = Column(String(200), nullable=True)
    reviewed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=_now)
    updated_at = Column(DateTime, nullable=False, default=_now, onupdate=_now)

    files = relationship(
        "LessonPlanFile", back_populates="plan", cascade="all, delete-orphan",
        passive_deletes=True, order_by="LessonPlanFile.id",
    )


class LessonPlanFile(Base):
    __tablename__ = "lesson_plan_files"

    id = Column(Integer, primary_key=True)
    plan_id = Column(Integer, ForeignKey("lesson_plans.id", ondelete="CASCADE"), nullable=False, index=True)
    filename = Column(String(200), nullable=False)
    content_type = Column(String(100), nullable=False)
    size_bytes = Column(Integer, nullable=False)
    # Where the bytes live in cloud storage; never sent to a client.
    storage_key = Column(String(300), nullable=False)
    created_at = Column(DateTime, nullable=False, default=_now)

    plan = relationship("LessonPlan", back_populates="files")
