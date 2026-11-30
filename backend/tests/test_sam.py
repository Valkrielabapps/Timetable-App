"""
Sam, the in-app helper: answers from the guide, looks up the asker's own
school with read-only tools, offers a support ticket when stuck, and is
unavailable (not broken) without an AI key.
"""
import json
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.school import ClassGroup, Period, Subject, SubjectRequirement, Teacher, Timetable, TimetableEntry
from app.services import sam
from tests.conftest import create_school, signup


def _text(t):
    return SimpleNamespace(type="text", text=t)


def _tool(tool_name, **data):
    return SimpleNamespace(type="tool_use", name=tool_name, id=f"call_{tool_name}", input=data)


def _resp(*blocks):
    stop = "tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn"
    return SimpleNamespace(content=list(blocks), stop_reason=stop,
                           usage=SimpleNamespace(input_tokens=100, output_tokens=20))


@pytest.fixture
def fake_ai(monkeypatch):
    calls, replies = [], []

    class Messages:
        def create(self, **kwargs):
            calls.append(json.loads(json.dumps(kwargs, default=lambda o: o.__dict__)))
            r = replies.pop(0)
            if isinstance(r, Exception):
                raise r
            return r

    class Client:
        def __init__(self, **_):
            self.messages = Messages()

    import anthropic
    monkeypatch.setattr(anthropic, "Anthropic", Client)
    monkeypatch.setattr(settings, "anthropic_api_key", "test-key")
    return calls, replies


def _school(client, email="a@a.com"):
    _, h = signup(client, email=email)
    sid = create_school(client, h)["id"]
    db = SessionLocal()
    try:
        maths = Subject(school_id=sid, name="Maths")
        db.add(maths)
        db.flush()
        priya = Teacher(school_id=sid, name="Priya Raman", qualified_subject_ids=[maths.id])
        cg = ClassGroup(school_id=sid, grade="Grade 8", name="A")
        db.add_all([priya, cg])
        db.flush()
        p1 = Period(school_id=sid, day_of_week=0, order=0, label="P1")
        p2 = Period(school_id=sid, day_of_week=0, order=1, label="P2")
        db.add_all([p1, p2])
        db.flush()
        db.add(SubjectRequirement(class_group_id=cg.id, subject_id=maths.id, periods_per_week=6, preferred_teacher_id=priya.id))
        tt = Timetable(school_id=sid, status="draft", solver_status="optimal", version_number=1)
        db.add(tt)
        db.flush()
        db.add(TimetableEntry(timetable_id=tt.id, class_group_id=cg.id, subject_id=maths.id, teacher_id=priya.id, period_id=p1.id))
        db.commit()
    finally:
        db.close()
    return h, sid


def _ask(client, h, sid, text="How do I add a teacher?", **extra):
    return client.post(f"/api/schools/{sid}/sam", json={"messages": [{"role": "user", "content": text}], **extra}, headers=h)


def test_answers_from_the_guide_with_the_screen_in_context(client, fake_ai):
    calls, replies = fake_ai
    h, sid = _school(client)
    replies.append(_resp(_text("Go to Teachers and click Add teacher.")))
    r = _ask(client, h, sid, screen="teachers")
    assert r.status_code == 200, r.text
    assert r.json() == {"reply": "Go to Teachers and click Add teacher.", "ticket": None, "actions": [], "open_import": None, "choices": None,
                        "notes_changed": [], "refs": [], "sources": {"saved": [], "checked": [], "notes": False, "conversation": False},
                        "buttons": [], "blocked": []}
    system = " ".join(b["text"] for b in calls[0]["system"])
    assert "Rivelle help guide" in system and "They're on Teachers right now" in system
    assert calls[0]["model"] == settings.sam_model
    # The guide is cached between questions.
    assert calls[0]["system"][0]["cache_control"] == {"type": "ephemeral"}


def test_looks_up_a_teacher_in_the_users_own_school(client, fake_ai):
    calls, replies = fake_ai
    h, sid = _school(client)
    replies += [_resp(_tool("find_teacher", name="priya")), _resp(_text("Priya teaches Maths to Grade 8 A."))]
    r = _ask(client, h, sid, "What does Priya teach?")
    assert r.json()["reply"] == "Priya teaches Maths to Grade 8 A."
    result = json.loads(calls[1]["messages"][-1]["content"][0]["content"])
    t = result["teachers"][0]
    assert t["name"] == "Priya Raman"
    assert t["can_teach"] == ["Maths"]
    assert t["assigned_in_class_plans"] == ["Grade 8 A: Maths x6"]
    assert t["lessons_in_current_timetable"] == 1
    assert t["week_in_current_timetable"] == {"Monday": ["P1 Maths Grade 8 A"]}


def test_tools_only_see_the_school_that_was_checked(client, fake_ai):
    _, replies = fake_ai
    h, sid = _school(client)
    _school(client, email="b@b.com")  # another school with its own Priya
    db = SessionLocal()
    try:
        school = db.get(sam.School, sid)
        found = sam.find_teacher(db, school, {"name": "Priya"})
        assert len(found["teachers"]) == 1
        assert sam.school_overview(db, school, {})["teachers"] == 1
    finally:
        db.close()


def test_free_teachers_and_sections(client, fake_ai):
    h, sid = _school(client)
    db = SessionLocal()
    try:
        school = db.get(sam.School, sid)
        db.add(Teacher(school_id=sid, name="Joseph"))
        db.commit()
        assert sam.free_teachers(db, school, {"day": "monday", "period": 1})["free"] == ["Joseph"]
        assert sam.free_teachers(db, school, {"day": "Mon", "period": 2})["free"] == ["Joseph", "Priya Raman"]
        sec = sam.find_section(db, school, {"name": "grade 8 a"})["sections"][0]
        assert sec["periods_planned"] == 6 and sec["lesson_periods_in_week"] == 2
        check = sam.run_setup_check(db, school, {})
        assert check["ready_to_generate"] is False  # 6 periods planned, 2 in the week
        assert any("Grade 8 A" in m for m in check["errors_that_stop_a_timetable"])
    finally:
        db.close()


def test_offers_a_prefilled_ticket_when_stuck(client, fake_ai):
    _, replies = fake_ai
    h, sid = _school(client)
    replies += [
        _resp(_text("I'm not sure."), _tool("offer_support_ticket", subject="Export shows blank page", summary="PDF export is blank for Grade 8 A.")),
        _resp(_text("I can send this to the team.")),
    ]
    body = _ask(client, h, sid, "My PDF export is blank").json()
    assert body["ticket"] == {"subject": "Export shows blank page", "summary": "PDF export is blank for Grade 8 A."}
    assert body["reply"] == "I can send this to the team."


def test_viewers_and_locked_schools_can_ask_but_strangers_cannot(client, fake_ai):
    _, replies = fake_ai
    h, sid = _school(client)
    _, other = signup(client, email="x@x.com")
    replies.append(_resp(_text("hi")))
    assert _ask(client, other, sid).status_code == 404
    db = SessionLocal()
    try:
        s = db.get(sam.School, sid)
        from datetime import datetime, timedelta
        s.free_trial_ends_at = datetime.utcnow() - timedelta(days=1)
        db.commit()
    finally:
        db.close()
    assert _ask(client, h, sid, "How do I pay?").status_code == 200


def test_unavailable_without_a_key_or_when_the_ai_fails(client, fake_ai, monkeypatch):
    _, replies = fake_ai
    h, sid = _school(client)
    replies.append(RuntimeError("overloaded"))
    r = _ask(client, h, sid)
    assert r.status_code == 503 and "raise a ticket" in r.json()["detail"]
    monkeypatch.setattr(settings, "anthropic_api_key", None)
    assert _ask(client, h, sid).status_code == 503


def test_the_conversation_must_end_with_the_users_question(client, fake_ai):
    h, sid = _school(client)
    r = client.post(f"/api/schools/{sid}/sam", json={"messages": [
        {"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]}, headers=h)
    assert r.status_code == 422


def test_gives_up_politely_after_too_many_lookups(client, fake_ai):
    _, replies = fake_ai
    h, sid = _school(client)
    replies += [_resp(_tool("list_rules")) for _ in range(sam.MAX_TOOL_ROUNDS + 1)]
    body = _ask(client, h, sid, "Why?").json()
    assert "couldn't finish" in body["reply"]
    assert body["ticket"]["summary"] == "Why?"


def test_other_reply_blocks_are_sent_back_unchanged(client, fake_ai):
    """A model that thinks before calling a tool: the thinking block (with
    its signature) goes back as it came, next to the tool call."""
    import anthropic.types as t
    calls, replies = fake_ai
    h, sid = _school(client)
    thinking = t.ThinkingBlock(type="thinking", thinking="Look at the school first.", signature="sig")
    tool = t.ToolUseBlock(type="tool_use", id="call_1", name="school_overview", input={})
    replies += [_resp(thinking, tool), _resp(_text("Start in Setup."))]
    body = _ask(client, h, sid, "How do I set up my school?").json()
    assert body["reply"] == "Start in Setup."
    sent_back = calls[1]["messages"][1]["content"]
    assert sent_back[0] == {"type": "thinking", "thinking": "Look at the school first.", "signature": "sig"}
    assert sent_back[1]["type"] == "tool_use" and sent_back[1]["id"] == "call_1"


def test_next_step_follows_the_setup_order(client):
    _, h = signup(client)
    sid = create_school(client, h)["id"]
    r = client.get(f"/api/schools/{sid}/sam/next", headers=h)
    assert r.status_code == 200
    body = r.json()
    assert body["stage"] == "new" and body["done"] == 0
    assert body["next"]["title"] == "Add your classes and sections"
    client.post("/api/class-groups", json={"school_id": sid, "grade": "Grade 9", "name": "A"}, headers=h)
    body = client.get(f"/api/schools/{sid}/sam/next", headers=h).json()
    assert body["stage"] == "setting_up"
    assert body["next"] == {"title": "Set your school week", "why": body["next"]["why"], "tab": "entry", "subView": "setup"}


def test_next_step_points_at_the_problem_before_generating(client):
    h, sid = _school(client)  # Grade 8 A planned for 6 periods, the week has 2
    db = SessionLocal()
    try:
        db.query(TimetableEntry).delete()
        db.query(Timetable).delete()
        db.commit()
    finally:
        db.close()
    body = client.get(f"/api/schools/{sid}/sam/next", headers=h).json()
    assert body["stage"] == "ready_to_generate"
    assert body["next"]["title"] == "Fix a problem before generating"
    assert "Grade 8 A" in body["next"]["why"]
    assert body["next"]["tab"] == "timetable"


def test_next_step_once_there_is_a_timetable(client):
    h, sid = _school(client)
    body = client.get(f"/api/schools/{sid}/sam/next", headers=h).json()
    assert body["stage"] == "has_timetable"
    _, other = signup(client, email="o@o.com")
    assert client.get(f"/api/schools/{sid}/sam/next", headers=other).status_code == 404


def test_sam_is_told_the_next_step_who_is_asking_and_the_latest_upload(client, fake_ai):
    calls, replies = fake_ai
    h, sid = _school(client)
    replies.append(_resp(_text("Save it as .xlsx and upload again.")))
    imp = {"what": "Teachers list", "file": "staff.doc", "stage": "reading", "ok": False,
           "error": "That's an old Word file (.doc). In Word: File > Save As > Word Document (.docx), then upload that."}
    r = _ask(client, h, sid, "Why didn't my file work?", recent_import=imp)
    assert r.status_code == 200, r.text
    context = calls[0]["system"][1]["text"]
    assert "<recent_import>" in context and "old Word file (.doc)" in context and "Never guess a reason" in context
    assert "Next step: Check the timetable, then share it" in context
    assert "Be brief and direct" in context  # setup done: an experienced user
    rules = calls[0]["system"][0]["text"]
    assert "At most 3 short sentences" in rules and "say rule (not constraint)" in rules.lower()


def test_a_viewer_gets_the_short_picture(client, fake_ai):
    calls, replies = fake_ai
    h, sid = _school(client)
    _, vh = signup(client, email="v@v.com")
    db = SessionLocal()
    try:
        from app.models.school import SchoolMembership
        from app.models.user import User
        uid = db.query(User).filter(User.email == "v@v.com").one().id
        db.add(SchoolMembership(school_id=sid, user_id=uid, role="viewer"))
        db.commit()
    finally:
        db.close()
    replies.append(_resp(_text("The timetable is ready.")))
    assert _ask(client, vh, sid, "Is our timetable done?").status_code == 200
    assert "often a principal or supervisor" in calls[0]["system"][1]["text"]
