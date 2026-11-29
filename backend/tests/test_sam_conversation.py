"""
Sam's conversation: mixed Indian-English understood, where the school is on
every turn, focused follow-up questions with tap-to-answer options, what Sam
understood shown on every change card, and the thread of a long chat kept.
"""
import json
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.services import sam_actions as sa
from app.services import sam_language as lang
from tests.test_sam_actions_more import P, s  # noqa: F401


def _resp(*blocks):
    stop = "tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn"
    return SimpleNamespace(content=list(blocks), stop_reason=stop, usage=SimpleNamespace(input_tokens=1, output_tokens=1))


def _text(t):
    return SimpleNamespace(type="text", text=t)


def _tool(name, **inp):
    return SimpleNamespace(type="tool_use", id=f"c_{name}", name=name, input=inp)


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


def _ask(client, s, messages, **extra):
    r = client.post(f"/api/schools/{s.sid}/sam", headers=s.h, json={"messages": messages, **extra})
    assert r.status_code == 200, r.text
    return r.json()


def test_mixed_language_words_are_understood_by_the_actions(client, s):
    assert lang.strip_honorifics("Anil sir") == "Anil"
    assert lang.strip_honorifics("Mrs. Bina") == "Bina"
    assert sa._day("Shukravar") == 4 and sa._day("velli") == 4 and sa._day("திங்கள்") == 0
    # "Anil sir" is Anil; "kal" (tomorrow) and "Somvar" (Monday) are days.
    p = P("propose_teacher_unavailable", s, {"teacher": "Anil sir", "times": [{"day": "Somvar"}]})
    assert p["changes"] == ["Anil not available: Monday: the whole day"]
    from app.services.sam_actions_more import _cover_date
    from datetime import timedelta
    assert _cover_date("kal") - _cover_date("aaj") == timedelta(days=1)
    assert _cover_date("naalai") == _cover_date("tomorrow")


def test_reply_language_is_english_unless_switched_on(client):
    assert lang.reply_language(None) == "English"
    assert lang.reply_language("hi") == "English"  # listed, not switched on yet
    assert lang.reply_language("xx") == "English"


def test_every_turn_knows_where_the_school_is_and_how_to_read_mixed_language(client, s, ai):
    calls, replies = ai
    replies.append(_resp(_text("Hi")))
    _ask(client, s, [{"role": "user", "content": "kal Anil sir nahi aayenge"}], language="en")
    context = calls[0]["system"][1]["text"]
    assert "School right now: 2 sections, 2 subjects, 3 teachers, 6 lesson periods a week, 1 rules" in context
    assert "timetable in use: Version 1 (draft)" in context
    assert "reply in English" in context and "Hinglish" in context and "proxy" in context
    assert "never ask them to write in proper English" in context


def test_a_focused_question_comes_back_with_options(client, s, ai):
    calls, replies = ai
    replies += [_resp(_tool("ask_choice", question="Which day is Anil away?", options=["Today", "Tomorrow", "Monday"])),
                _resp(_text("Which day is Anil away?"))]
    body = _ask(client, s, [{"role": "user", "content": "anil is on leave"}])
    assert body["choices"] == {"question": "Which day is Anil away?", "options": ["Today", "Tomorrow", "Monday"]}
    assert body["actions"] == []
    rules = calls[0]["system"][0]["text"]
    assert "Never guess at a change" in rules and "ask_choice" in rules
    assert any(t["name"] == "ask_choice" for t in calls[0]["tools"])


def test_cards_say_what_sam_understood(client, s, ai):
    calls, replies = ai
    replies += [_resp(_tool("propose_add_subjects", understood="You want a new subject called Hindi.",
                            subjects=[{"name": "Hindi"}])),
                _resp(_text("The card shows what I understood. Check it and press Confirm."))]
    body = _ask(client, s, [{"role": "user", "content": "hindi subject add karo"}])
    (card,) = body["actions"]
    assert card["understood"] == "You want a new subject called Hindi."
    assert card["changes"] == ["Add Hindi"]
    spec = next(t for t in calls[0]["tools"] if t["name"] == "propose_add_subjects")
    assert "understood" in spec["input_schema"]["required"]


def test_a_long_chat_keeps_its_thread(client, s, ai):
    calls, replies = ai
    replies.append(_resp(_text("OK")))
    history = []
    for i in range(40):
        history.append({"role": "user", "content": f"question {i} about Grade 8"})
        history.append({"role": "assistant", "content": f"answer {i}" + ("\n[Card \"Add 1 subject\": confirmed: Added 1 subject.]" if i == 2 else "")})
    history.append({"role": "user", "content": "and the last thing?"})
    _ask(client, s, history)
    sent = calls[0]["messages"]
    assert len(sent) <= 30 and sent[0]["role"] == "user"
    assert sent[-1]["content"][0]["text"] == "and the last thing?"
    assert sent[-1]["content"][0]["cache_control"] == {"type": "ephemeral"}
    context = calls[0]["system"][1]["text"]
    assert "<earlier_in_this_chat>" in context
    assert "They asked: question 0 about Grade 8" in context
    assert '[Card "Add 1 subject": confirmed: Added 1 subject.]' in context
