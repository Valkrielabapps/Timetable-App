"""
Sam's third batch: emailing the day's cover and inviting a colleague (both
asked twice on the card), and offering the right upload for a file dropped
into the chat.
"""
import json
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.school import School, SchoolInvite
from app.models.user import User
from app.services import sam_actions as sa
from tests.test_sam_actions_more import P, confirm, q, s, undo  # noqa: F401  (fixture and helpers)


def test_send_cover_needs_saved_cover_then_asks_twice_and_sends(client, s, monkeypatch):
    with pytest.raises(sa.ActionError, match="no cover saved"):
        P("propose_send_cover", s, {"date": "Monday"})
    db = SessionLocal()
    try:
        from app.models.school import Teacher
        db.get(Teacher, s.ids.chitra).email = "chitra@school.in"
        db.commit()
    finally:
        db.close()
    confirm(client, s, P("propose_cover", s, {"date": "Monday", "absent": [{"teacher": "Anil"}]}))
    p = P("propose_send_cover", s, {"date": "Monday"})
    assert p["double_check"] is True and p["undoable"] is False
    assert p["changes"][0].startswith("Email Chitra their cover for Monday")
    assert "Emails can't be taken back once sent." in p["warnings"]
    from app.services import substitution_notify
    monkeypatch.setattr(substitution_notify, "notify", lambda db, sid, day, cat, everyone: {"sent": ["Chitra"], "no_email": [], "failed": []})
    res = confirm(client, s, p)
    assert res["message"] == "Sent to 1 teacher."


def test_invite_checks_first_asks_twice_and_can_be_cancelled(client, s, monkeypatch):
    from app.routers import schools as s_r
    monkeypatch.setattr(s_r, "send_invite_email", lambda **kw: True)
    with pytest.raises(sa.ActionError, match="doesn't look like an email"):
        P("propose_invite", s, {"email": "not an email"})
    with pytest.raises(sa.ActionError, match="already has access"):
        P("propose_invite", s, {"email": "A@a.com"})
    p = P("propose_invite", s, {"email": "Meena@School.in", "role": "admin"})
    assert p["double_check"] is True
    assert p["changes"] == ["Email meena@school.in an invite to join Test School as admin (can change everything)"]
    res = confirm(client, s, p)
    assert res["message"] == "Invite sent to meena@school.in."
    assert q(lambda db: db.query(SchoolInvite).filter_by(school_id=s.sid).one().status) == "pending"
    with pytest.raises(sa.ActionError, match="already been invited"):
        P("propose_invite", s, {"email": "meena@school.in"})
    undo(client, s, res)
    assert q(lambda db: db.query(SchoolInvite).filter_by(school_id=s.sid).one().status) == "revoked"


def _fake_ai(monkeypatch, replies, calls):
    class Client:
        def __init__(self, **_):
            self.messages = SimpleNamespace(create=lambda **kw: (calls.append(kw), replies.pop(0))[1])
    import anthropic
    monkeypatch.setattr(anthropic, "Anthropic", Client)
    monkeypatch.setattr(settings, "anthropic_api_key", "k")


def _resp(*blocks):
    stop = "tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn"
    return SimpleNamespace(content=list(blocks), stop_reason=stop, usage=SimpleNamespace(input_tokens=1, output_tokens=1))


def test_an_attached_file_gets_the_matching_upload(client, s, monkeypatch):
    calls, replies = [], [
        _resp(SimpleNamespace(type="tool_use", id="c1", name="open_file_import", input={"kind": "teachers"})),
        _resp(SimpleNamespace(type="text", text="That looks like your staff list. Press Open to read it.")),
    ]
    _fake_ai(monkeypatch, replies, calls)
    r = client.post(f"/api/schools/{s.sid}/sam", headers=s.h, json={
        "messages": [{"role": "user", "content": "here is our staff list"}],
        "attachment": {"name": "staff 2026.xlsx", "type": "application/vnd.ms-excel", "size": 2000}})
    body = r.json()
    assert body["open_import"] == "teachers"
    assert "staff 2026.xlsx" in calls[0]["system"][-1]["text"]
    assert any(t["name"] == "open_file_import" for t in calls[0]["tools"])


def test_no_file_no_upload_tool(client, s, monkeypatch):
    calls, replies = [], [_resp(SimpleNamespace(type="text", text="Hi"))]
    _fake_ai(monkeypatch, replies, calls)
    body = client.post(f"/api/schools/{s.sid}/sam", headers=s.h, json={"messages": [{"role": "user", "content": "hi"}]}).json()
    assert body["open_import"] is None
    assert not any(t["name"] == "open_file_import" for t in calls[0]["tools"])
