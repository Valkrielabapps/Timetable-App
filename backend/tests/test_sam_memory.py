"""
Sam's personalisation and continuity: progress through setup, the school's
configuration and the user's permissions on every turn, notes kept across
chats, links to what a reply names, and where each answer came from.
"""
import json
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.school import SamNote, School
from app.services import sam, sam_memory
from tests.test_sam_actions_more import q, s  # noqa: F401


def _resp(*blocks):
    stop = "tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn"
    return SimpleNamespace(content=list(blocks), stop_reason=stop, usage=SimpleNamespace(input_tokens=1, output_tokens=1))


def _text(t):
    return SimpleNamespace(type="text", text=t)


def _tool(tool, **inp):
    return SimpleNamespace(type="tool_use", id=f"c_{tool}", name=tool, input=inp)


@pytest.fixture
def ai(monkeypatch):
    calls, replies = [], []

    class Client:
        def __init__(self, **_):
            self.messages = SimpleNamespace(create=lambda **kw: (calls.append(json.loads(json.dumps(kw, default=str))), replies.pop(0))[1])

    import anthropic
    monkeypatch.setattr(anthropic, "Anthropic", Client)
    monkeypatch.setattr(settings, "anthropic_api_key", "k")
    return calls, replies


def _ask(client, s, text, headers=None, history=None):
    msgs = (history or []) + [{"role": "user", "content": text}]
    r = client.post(f"/api/schools/{s.sid}/sam", headers=headers or s.h, json={"messages": msgs})
    assert r.status_code == 200, r.text
    return r.json()


def test_progress_lists_every_step_with_whether_its_done(client, s):
    db = SessionLocal()
    try:
        out = sam.next_steps(db, db.get(School, s.sid))
    finally:
        db.close()
    assert [st["title"] for st in out["steps"]] == [
        "Add your classes and sections", "Set your school week", "Add your subjects", "Add your teachers",
        "Fill in each section's weekly plan", "Generate your timetable"]
    assert all(st["done"] for st in out["steps"])
    assert client.get(f"/api/schools/{s.sid}/sam/next", headers=s.h).json()["steps"][0]["done"] is True


def test_context_has_the_setup_permissions_and_steps(client, s, ai):
    calls, replies = ai
    replies.append(_resp(_text("Hi")))
    _ask(client, s, "hello")
    ctx = calls[0]["system"][1]["text"]
    assert "School setup (saved): week Mon, Tue, up to 3 periods a day; grades: Grade 8" in ctx
    assert "They're an admin" in ctx
    assert "Setup steps: done: Add your classes and sections" in ctx
    rules = calls[0]["system"][0]["text"]
    assert "Never ask for something that's already saved" in rules
    assert "'You said earlier...'" in rules


def test_notes_are_remembered_shown_every_turn_and_forgotten(client, s, ai):
    calls, replies = ai
    replies += [_resp(_tool("remember_note", text="Saturday is a half day for Grades 1-5.")),
                _resp(_text("Got it, I'll remember that."))]
    body = _ask(client, s, "btw saturday half day for 1 to 5")
    assert body["notes_changed"] == [{"id": body["notes_changed"][0]["id"], "text": "Saturday is a half day for Grades 1-5.", "action": "remembered"}]
    nid = body["notes_changed"][0]["id"]
    # Next chat: the note is in the context, and the answer says notes were used.
    replies.append(_resp(_text("Yes, Saturday is a half day for Grades 1-5.")))
    body = _ask(client, s, "what do you know about saturdays?")
    assert f"[{nid}] Saturday is a half day for Grades 1-5." in calls[-1]["system"][1]["text"]
    assert body["sources"]["notes"] is True
    listed = client.get(f"/api/schools/{s.sid}/sam/notes", headers=s.h).json()
    assert [n["text"] for n in listed] == ["Saturday is a half day for Grades 1-5."]
    assert client.delete(f"/api/schools/{s.sid}/sam/notes/{nid}", headers=s.h).status_code == 204
    assert q(lambda db: db.query(SamNote).count()) == 0


def test_viewers_cant_change_notes(client, s, ai):
    from tests.conftest import signup
    from app.models.school import SchoolMembership
    from app.models.user import User
    _, vh = signup(client, email="v@v.com")
    db = SessionLocal()
    try:
        db.add(SchoolMembership(school_id=s.sid, user_id=db.query(User).filter_by(email="v@v.com").one().id, role="viewer"))
        db.add(SamNote(school_id=s.sid, text="A note"))
        db.commit()
        nid = db.query(SamNote).one().id
    finally:
        db.close()
    calls, replies = ai
    replies.append(_resp(_text("Hi")))
    _ask(client, s, "hello", headers=vh)
    assert not any(t["name"] == "remember_note" for t in calls[0]["tools"])
    assert "They're a viewer" in calls[0]["system"][1]["text"]
    assert client.get(f"/api/schools/{s.sid}/sam/notes", headers=vh).status_code == 200
    assert client.delete(f"/api/schools/{s.sid}/sam/notes/{nid}", headers=vh).status_code == 403


def test_a_reply_links_what_it_names_and_says_what_it_checked(client, s, ai):
    calls, replies = ai
    replies += [_resp(_tool("find_teacher", name="Anil")),
                _resp(_text("In your saved setup, Anil teaches Maths to Grade 8 A, in Version 1."))]
    body = _ask(client, s, "what does anil teach", history=[{"role": "user", "content": "hi"}, {"role": "assistant", "content": "Hello"}])
    assert [(r["type"], r["label"]) for r in body["refs"]] == [
        ("teacher", "Anil"), ("subject", "Maths"), ("section", "Grade 8 A"), ("version", "Version 1")]
    assert body["sources"] == {"saved": ["Teachers"], "checked": [], "notes": False, "conversation": True}


def test_refs_ignore_names_inside_other_words(client, s):
    db = SessionLocal()
    try:
        assert sam_memory.refs(db, s.sid, "The Mathsy club meets later.") == []
    finally:
        db.close()
