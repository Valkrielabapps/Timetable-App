"""
Privacy: what Sam sends to the AI provider has email addresses, phone
numbers and ID numbers taken out (people's own messages keep emails, for
invites), the user is named by first name only, notes refuse personal
details, feedback is logged without them, a sensitive answer is flagged,
and users can see what's sent.
"""
import json
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.problems import ProblemEvent
from app.models.school import Teacher
from app.services import sam_memory, sam_privacy as sp
from tests.test_sam_actions_more import q, s  # noqa: F401


def test_scrubbing():
    assert sp.scrub("Call 98765 43210 or +91-9876543210, mail a@b.in, id 1234 5678 9012") == \
        "Call [phone] or [phone], mail [email], id [number]"
    assert sp.scrub_message("invite meena@school.in, her phone 9876543210") == "invite meena@school.in, her phone [phone]"
    assert sp.scrub("Grade 8 A has 46 periods; Version 12; 9:00-9:45") == "Grade 8 A has 46 periods; Version 12; 9:00-9:45"
    assert sp.first_name("Allen Davis") == "Allen"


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


def _resp(*blocks):
    stop = "tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn"
    return SimpleNamespace(content=list(blocks), stop_reason=stop, usage=SimpleNamespace(input_tokens=1, output_tokens=1))


def test_what_goes_to_the_provider_has_no_contact_details(client, s, ai):
    calls, replies = ai
    db = SessionLocal()
    try:
        t = db.get(Teacher, s.ids.anil)
        t.name = "Anil 9876543210"  # someone typed a phone number into a name
        db.commit()
    finally:
        db.close()
    replies += [_resp(SimpleNamespace(type="tool_use", id="c1", name="find_teacher", input={"name": "Anil"})),
                _resp(SimpleNamespace(type="text", text="ok"))]
    client.post(f"/api/schools/{s.sid}/sam", headers=s.h, json={"messages": [
        {"role": "user", "content": "my number is 9123456789, what does anil teach?"}]})
    sent = json.dumps(calls)
    assert "9876543210" not in sent and "9123456789" not in sent
    assert "[phone]" in sent
    assert "helping A," in calls[0]["system"][1]["text"]  # first name only ("A" in the test signup)
    assert "never ask for or repeat phone numbers" in calls[0]["system"][0]["text"]


def test_notes_refuse_personal_details(client, s):
    db = SessionLocal()
    try:
        assert "personal details" in sam_memory.remember(db, s.sid, None, "Principal's mobile is 9876543210")["cannot"]
    finally:
        db.close()


def test_feedback_is_logged_without_contact_details_and_sensitive_is_flagged(client, s):
    client.post(f"/api/schools/{s.sid}/sam/feedback", headers=s.h, json={
        "helpful": False, "reason": "sensitive", "question": "who is a@b.in", "reply": "Their phone is 9876543210"})
    ev = q(lambda db: db.query(ProblemEvent).filter_by(kind="sam_feedback").one())
    assert ev.summary.startswith("Needs a look - Shared something it shouldn't")
    assert "a@b.in" not in json.dumps(ev.detail) and "9876543210" not in json.dumps(ev.detail)


def test_users_can_see_what_is_sent(client, s):
    caps = client.get(f"/api/schools/{s.sid}/sam/capabilities", headers=s.h).json()
    p = caps["privacy"]
    assert p["provider"].startswith("Anthropic")
    assert any("Email addresses and phone numbers" in x for x in p["not_sent"])
    assert "only in this browser" in p["chat_kept"]
