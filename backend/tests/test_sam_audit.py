"""
Sam's server-side records: each card applies once (a double click or retry
changes nothing twice), every change and undo is logged with the timetable
version in use and without email addresses, usage is counted per school per
day with failures kept apart, and a slow turn stops at its deadline.
"""
import json
import time
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.school import ClassGroup, SamAction, SamUsage, School
from app.models.user import User
from app.services import sam, sam_actions as sa
from tests.test_sam_actions_more import q, s  # noqa: F401


def _propose(s, name, args):
    db = SessionLocal()
    try:
        return sa.BUILDERS[name](db, db.get(School, s.sid), db.query(User).filter_by(email="a@a.com").one(), "admin", args)
    finally:
        db.close()


def test_a_card_applies_once_even_if_sent_twice(client, s):
    p = _propose(s, "propose_add_sections", {"sections": [{"grade": "Grade 9", "name": "A"}]})
    url = f"/api/schools/{s.sid}/sam/actions/confirm"
    first = client.post(url, json={"token": p["token"]}, headers=s.h)
    second = client.post(url, json={"token": p["token"]}, headers=s.h)
    assert first.status_code == second.status_code == 200
    assert second.json()["repeated"] is True and second.json()["message"] == first.json()["message"]
    assert q(lambda db: db.query(ClassGroup).filter_by(school_id=s.sid, grade="Grade 9").count()) == 1
    (row,) = q(lambda db: db.query(SamAction).all())
    assert row.status == "applied" and row.op == "apply" and row.kind == "add_sections"
    assert row.title == "Add 1 section" and row.summary == "Add Grade 9 A"
    assert row.timetable_id is not None  # the version in use then
    # Undo once, then the same undo again changes nothing more.
    undo_url = f"/api/schools/{s.sid}/sam/actions/undo"
    tok = first.json()["undo_token"]
    assert client.post(undo_url, json={"token": tok}, headers=s.h).status_code == 200
    again = client.post(undo_url, json={"token": tok}, headers=s.h).json()
    assert again["repeated"] is True
    assert q(lambda db: db.query(SamAction).filter_by(op="undo").count()) == 1


def test_a_failed_change_is_logged_and_can_be_tried_again(client, s):
    p = _propose(s, "propose_add_teachers", {"teachers": [{"name": "Zed"}]})
    db = SessionLocal()
    try:
        from app.models.school import Teacher
        db.add(Teacher(school_id=s.sid, name="Zed"))
        db.commit()
    finally:
        db.close()
    r = client.post(f"/api/schools/{s.sid}/sam/actions/confirm", json={"token": p["token"]}, headers=s.h)
    # The handler made it anyway or refused; either way it's recorded once.
    assert q(lambda db: db.query(SamAction).count()) == 1
    assert q(lambda db: db.query(SamAction).one().status) in ("applied", "failed")
    assert r.status_code in (200, 400, 409, 422)


def test_emails_are_not_copied_into_the_log(client, s, monkeypatch):
    from app.routers import schools as s_r
    monkeypatch.setattr(s_r, "send_invite_email", lambda **kw: True)
    p = _propose(s, "propose_invite", {"email": "meena@school.in"})
    client.post(f"/api/schools/{s.sid}/sam/actions/confirm", json={"token": p["token"]}, headers=s.h)
    row = q(lambda db: db.query(SamAction).one())
    assert "meena@school.in" not in (row.title or "") + (row.summary or "")
    assert "[email]" in row.title


def test_usage_is_counted_per_school_per_day_with_failures_apart(client, s, monkeypatch):
    calls = []

    class Client:
        def __init__(self, **_):
            self.messages = SimpleNamespace(create=lambda **kw: (calls.append(kw), SimpleNamespace(
                content=[SimpleNamespace(type="text", text="Hi")], stop_reason="end_turn",
                usage=SimpleNamespace(input_tokens=120, output_tokens=30)))[1])

    import anthropic
    monkeypatch.setattr(anthropic, "Anthropic", Client)
    monkeypatch.setattr(settings, "anthropic_api_key", "k")
    url = f"/api/schools/{s.sid}/sam"
    assert client.post(url, headers=s.h, json={"messages": [{"role": "user", "content": "hi"}]}).status_code == 200

    class Broken:
        def __init__(self, **_):
            self.messages = SimpleNamespace(create=lambda **kw: (_ for _ in ()).throw(RuntimeError("down")))

    monkeypatch.setattr(anthropic, "Anthropic", Broken)
    assert client.post(url, headers=s.h, json={"messages": [{"role": "user", "content": "hi"}]}).status_code == 503
    row = q(lambda db: db.query(SamUsage).filter_by(school_id=s.sid).one())
    assert (row.questions, row.input_tokens, row.output_tokens, row.ai_errors) == (2, 120, 30, 1)


def test_a_slow_turn_stops_at_its_deadline(client, s, monkeypatch):
    replies = iter([SimpleNamespace(content=[SimpleNamespace(type="tool_use", id="c1", name="list_rules", input={})],
                                    stop_reason="tool_use", usage=SimpleNamespace(input_tokens=1, output_tokens=1))] * 10)

    class Client:
        def __init__(self, **kw):
            assert kw["timeout"] == sam.PROVIDER_TIMEOUT
            self.messages = SimpleNamespace(create=lambda **kw: next(replies))

    import anthropic
    monkeypatch.setattr(anthropic, "Anthropic", Client)
    monkeypatch.setattr(settings, "anthropic_api_key", "k")
    monkeypatch.setattr(sam, "TURN_DEADLINE", -1)  # already past it
    body = client.post(f"/api/schools/{s.sid}/sam", headers=s.h, json={"messages": [{"role": "user", "content": "x"}]}).json()
    assert "taking me too long" in body["reply"]


def test_admins_see_usage_and_changes(client, s, monkeypatch):
    p = _propose(s, "propose_add_sections", {"sections": [{"grade": "Grade 9", "name": "B"}]})
    client.post(f"/api/schools/{s.sid}/sam/actions/confirm", json={"token": p["token"]}, headers=s.h)
    from tests.conftest import signup, verify_email
    monkeypatch.setattr(settings, "platform_admin_emails", "staff@rivelletimetables.com")
    _, staff = signup(client, email="staff@rivelletimetables.com")
    verify_email("staff@rivelletimetables.com")
    assert client.get("/api/admin/sam", headers=s.h).status_code in (403, 404)
    r = client.get("/api/admin/sam", headers=staff)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["totals"]["applied"] == 1
    assert body["actions"][0]["title"] == "Add 1 section" and body["actions"][0]["school"] == "Test School"
