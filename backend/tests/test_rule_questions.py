"""
What an admin is asked, and told, when a rule can't simply be read
(services/rule_questions.py and POST /api/constraints/interpret).

The standard each test holds the page to:
  - a clear rule is read without a question;
  - a question only when the answer changes the rule, in plain words, with the
    school's own names, and choices to click where there are any;
  - a rule the timetable can't apply is said so plainly, with no question no
    answer could resolve;
  - a fault on our side is never shown as the admin's mistake.

The language model is stubbed: these test what happens around it.
"""
import pytest

from app.services import rule_questions as rq
from app.services.constraint_ir import rule_from_dict
from app.services.constraint_ir_english import render
from app.services.llm_ir_parser import IRParse, Unclear, _with_answer
from tests.conftest import create_school, signup

TEACHERS = ["Priya Sharma", "Mrs. Kavitha Rao", "Mr. Arjun Iyer"]
SUBJECTS = ["Maths", "Physics", "Physics Lab", "PE", "English"]
CLASSES = ["Grade 8", "Grade 8 - A", "Grade 8 - B", "Grade 12"]


def _finalise(**unclear):
    return rq.finalise(Unclear(**unclear), "typed", TEACHERS, SUBJECTS, CLASSES)


# ---------------------------------------------------------------------------
# No question that no answer could resolve
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("reason", ["not_supported", "not_a_rule", "contradictory"])
def test_nothing_is_asked_when_no_answer_could_make_the_rule_work(reason):
    shown = _finalise(reason=reason, explanation="This is about the computer lab, which the timetable can't plan yet.",
                      question="Would you like to restate it as a weekly rule instead?",
                      readings=["a", "b"])
    assert shown["question"] is None and shown["readings"] == [] and shown["can_answer"] is False
    assert shown["explanation"].startswith("This is about the computer lab")


# ---------------------------------------------------------------------------
# Unknown names: say which, and suggest only what the data supports
# ---------------------------------------------------------------------------


def test_a_first_name_suggests_the_teacher_it_belongs_to():
    assert rq.suggest("Priya", TEACHERS, SUBJECTS, CLASSES) == ["Priya Sharma"]
    assert rq.suggest("rao mam", TEACHERS, SUBJECTS, CLASSES) == ["Mrs. Kavitha Rao"]


def test_a_close_spelling_is_suggested():
    assert rq.suggest("Shrama", TEACHERS, SUBJECTS, CLASSES) == ["Priya Sharma"]
    assert rq.suggest("Phisics", TEACHERS, SUBJECTS, CLASSES)[0] == "Physics"


def test_nothing_is_suggested_when_nothing_is_close():
    assert rq.suggest("Mr. Verma", TEACHERS, SUBJECTS, CLASSES) == []


def test_an_unknown_name_is_named_and_a_match_offered():
    shown = _finalise(reason="unknown_reference", explanation="I don't know who Shrama is.",
                      unknown_names=["Shrama"])
    assert shown["explanation"] == "“Shrama” isn't a teacher, subject or class in your school's data."
    assert shown["question"] == "Did you mean Priya Sharma?"
    assert shown["suggestions"] == {"Shrama": ["Priya Sharma"]}
    assert shown["can_answer"] is True


def test_an_unknown_name_with_no_match_says_how_to_add_it():
    shown = _finalise(reason="unknown_reference", explanation="?", question="Can you clarify?",
                      unknown_names=["Mr. Verma"])
    assert shown["suggestions"] == {"Mr. Verma": []}
    assert "Data tab" in shown["question"] and "Mr. Verma" in shown["question"]


def test_an_unknown_name_only_in_the_models_words_is_still_found():
    shown = _finalise(reason="unknown_reference", explanation="The school has no subject called “Chem Lab”.")
    assert shown["unknown_names"] == ["Chem Lab"]


# ---------------------------------------------------------------------------
# Ambiguity: choices to click, and no vague question
# ---------------------------------------------------------------------------


def test_two_readings_become_choices_under_a_plain_question():
    shown = _finalise(reason="ambiguous", explanation="This could mean two things.", question="Can you clarify?",
                      readings=["Grade 12 is the only class that uses the Physics lab in the afternoon",
                                "Grade 12 never uses the Physics lab in the afternoon"])
    assert shown["question"] == "Which of these did you mean?"
    assert len(shown["readings"]) == 2 and shown["can_answer"] is True


def test_a_vague_question_with_nothing_to_choose_is_not_asked():
    shown = _finalise(reason="ambiguous", explanation="Not sure what this means.", question="Could you please clarify?")
    assert shown["question"] is None and shown["can_answer"] is False


def test_a_specific_question_is_kept():
    shown = _finalise(reason="too_vague", explanation="“Core subjects” could mean different things.",
                      question="Which subjects count as core subjects?")
    assert shown["question"] == "Which subjects count as core subjects?" and shown["can_answer"] is True


# ---------------------------------------------------------------------------
# Plain words
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("said, banned", [
    ("PE for Arjun could come as doubles (block_size=2) instead.", "block_size"),
    ("The scope of this rule is unclear.", "scope"),
    ("Balance rules even out groups against each other.", "Balance rules"),
    ("This constraint can't be expressed with the selector.", "selector"),
    ("Use max_consecutive here.", "max_consecutive"),
])
def test_parser_words_never_reach_the_admin(said, banned):
    assert banned not in rq.plain(said)


def test_plain_words_are_left_alone():
    said = "Mrs. Rao teaches Grade 8 - A on Monday."
    assert rq.plain(said) == said


# ---------------------------------------------------------------------------
# Questions with a standard answer are answered, not asked
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("question, text, answer", [
    ("Which class group, teacher, or grade should this rule apply to?",
     "Both PE periods can't be on the same day", "It applies to every class."),
    ("Which classes should this apply to?", "No PE in the last period", "It applies to every class."),
    ("Which teacher or teachers should this rule apply to?",
     "No teacher should have more than 3 periods in a row", "It applies to every teacher."),
    ("Is this a strict rule or a preference?", "Maths should be in the morning", "It is a firm rule."),
    ("Must this always hold, or should we just try?", "Try to keep Maths in the morning",
     "It is a preference: follow it where possible."),
])
def test_a_standard_answer_is_given(question, text, answer):
    assert rq.standard_answer("ambiguous", question, text, TEACHERS) == answer


@pytest.mark.parametrize("question, text", [
    ("Which classes should this apply to?", "No PE for 8A in the last period"),   # a class is named
    ("Which teacher do you mean?", "Rao should not teach 3 in a row"),             # a person, not "teachers"
    ("Which periods end by 12:30?", "Priya leaves at 12:30"),                      # a real missing detail
])
def test_a_real_question_is_not_answered_for_them(question, text):
    assert rq.standard_answer("ambiguous", question, text, TEACHERS) is None


def test_nothing_is_answered_for_a_rule_that_cant_be_applied():
    assert rq.standard_answer("not_supported", "Which classes?", "No PE in the lab", TEACHERS) is None


def test_the_answer_reaches_the_model_with_the_sentence():
    said = _with_answer("PE only in periods 1 and 2", ("Only in, or never in?", "Only in periods 1 and 2"))
    assert said.startswith("PE only in periods 1 and 2")
    assert "They answered: \"Only in periods 1 and 2\"" in said and "Do not ask the same question again" in said
    assert _with_answer("No PE on Friday", None) == "No PE on Friday"


# ---------------------------------------------------------------------------
# The endpoint
# ---------------------------------------------------------------------------


@pytest.fixture
def school(client):
    _, headers = signup(client)
    school = create_school(client, headers)
    for name in ("Priya Sharma", "Mrs. Kavitha Rao"):
        client.post("/api/teachers", json={"school_id": school["id"], "name": name, "qualified_subject_ids": []},
                    headers=headers)
    for name in ("PE", "Maths"):
        client.post("/api/subjects", json={"school_id": school["id"], "name": name}, headers=headers)
    return school["id"], headers


def _rule(d):
    rule = rule_from_dict(d)
    return IRParse(rule=rule, sentence=render(rule))


PE_ONCE_A_DAY = {"form": "count", "scope": ["class_group", "day"], "selector": {"subjects": ["PE"]},
                 "relation": "<=", "value": 1}


def _interpret(client, sid, headers, text, clarification=None):
    body = {"school_id": sid, "text": text}
    if clarification:
        body["clarification"] = clarification
    r = client.post("/api/constraints/interpret", json=body, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_a_clear_rule_is_read_without_a_question(client, school, monkeypatch):
    sid, headers = school
    monkeypatch.setattr("app.routers.constraints.parse_rule_llm", lambda *a, **k: _rule(PE_ONCE_A_DAY))
    body = _interpret(client, sid, headers, "Not more than one PE period a day")
    assert body["understood"] is True and body["question"] is None
    assert body["sentence"] == "Every class has at most 1 PE period on any day."


def test_which_classes_is_answered_for_them_and_the_reading_shown(client, school, monkeypatch):
    """R044 in the sixth evaluation run: "Both PE periods can't be on the same
    day" came back asking which class. No class named means every class."""
    sid, headers = school
    calls = []

    def fake(*a, clarification=None, **k):
        calls.append(clarification)
        if clarification is None:
            return IRParse(unclear=Unclear(reason="ambiguous", explanation="Which class is meant?",
                                           question="Which class group should this rule apply to?"))
        return _rule(PE_ONCE_A_DAY)

    monkeypatch.setattr("app.routers.constraints.parse_rule_llm", fake)
    body = _interpret(client, sid, headers, "Both PE periods can't be on the same day")
    assert calls == [None, ("Which class group should this rule apply to?", "It applies to every class.")]
    assert body["understood"] is True and body["question"] is None
    # Shown to check, not saved unseen: a standard answer was applied.
    assert body["confident"] is False


def test_an_answer_is_sent_with_the_sentence_and_not_split_again(client, school, monkeypatch):
    sid, headers = school
    seen = {}

    def fake(text, *a, clarification=None, **k):
        seen["text"], seen["clarification"] = text, clarification
        return _rule(PE_ONCE_A_DAY)

    monkeypatch.setattr("app.routers.constraints.parse_rule_llm", fake)
    # Reads as two rules to the splitter; with an answer it stays one sentence.
    body = _interpret(client, sid, headers, "No PE twice a day and Maths in the morning",
                      {"question": "Which of these did you mean?", "answer": "At most one PE a day"})
    assert seen == {"text": "No PE twice a day and Maths in the morning",
                    "clarification": ("Which of these did you mean?", "At most one PE a day")}
    assert body["understood"] is True and body["confident"] is False


def test_an_unknown_teacher_in_a_reading_comes_with_the_likely_match(client, school, monkeypatch):
    sid, headers = school
    rule = {"form": "count", "scope": [], "selector": {"teachers": ["Priya"], "days": [0]}, "relation": "==", "value": 0}
    monkeypatch.setattr("app.routers.constraints.parse_rule_llm", lambda *a, **k: _rule(rule))
    body = _interpret(client, sid, headers, "Priya is off on Monday")
    assert body["understood"] is True and body["unknown_names"] == ["Priya"]
    assert body["suggestions"] == {"Priya": ["Priya Sharma"]}


def test_a_rule_that_cant_be_applied_asks_nothing(client, school, monkeypatch):
    sid, headers = school
    monkeypatch.setattr("app.routers.constraints.parse_rule_llm", lambda *a, **k: IRParse(unclear=Unclear(
        reason="not_supported", explanation="Rivelle can't plan rooms yet, so it can't keep the smart room for one class.",
        question="Would you like to schedule the lessons instead?")))
    body = _interpret(client, sid, headers, "Smart room only for one section at a time")
    assert body["understood"] is False and body["reason"] == "not_supported"
    assert body["question"] is None and body["readings"] == [] and body["can_answer"] is False


def test_a_crash_while_reading_is_said_as_ours(client, school, monkeypatch):
    sid, headers = school

    def boom(*a, **k):
        raise RuntimeError("renderer fell over")

    monkeypatch.setattr("app.routers.constraints.parse_rule_llm", boom)
    body = _interpret(client, sid, headers, "No PE on Friday")
    assert body["understood"] is False and body["reason"] == "parser_failed"
    assert "on our side" in body["explanation"] and "Nothing was saved" in body["explanation"]


def test_several_rules_say_what_happens_next(client, school, monkeypatch):
    sid, headers = school
    monkeypatch.setattr("app.routers.constraints.parse_rule_llm", lambda *a, **k: pytest.fail("not one rule"))
    body = _interpret(client, sid, headers, "Priya Sharma is off on Monday. No PE in the last period")
    assert body["reason"] == "several" and len(body["readings"]) == 2
    assert "comes back to you" in body["explanation"]


# ---------------------------------------------------------------------------
# The deterministic checks' own questions name the school's periods and offer
# the two choices, rather than "which periods?"
# ---------------------------------------------------------------------------

from app.services import llm_ir_parser as P  # noqa: E402

WEEK = [(d, o, None, False) for d in range(6) for o in range(1, 7)]


def test_periods_named_but_not_kept_gives_two_concrete_choices():
    """"Coach Biju periods 1 and 2" read as a ban on every PE lesson."""
    read = _rule({"form": "count", "scope": [], "selector": {"subjects": ["PE"]}, "relation": "==", "value": 0})
    out = P._sanity(read, "PE periods 1 and 2 please", WEEK)
    assert out.unclear is not None and out.unclear.reason == "ambiguous"
    assert out.unclear.question == "Should PE be only in periods 1 and 2, or never in periods 1 and 2?"
    assert out.unclear.readings == ["PE only in periods 1 and 2", "PE never in periods 1 and 2"]


def test_a_ban_on_every_period_names_who_could_never_be_timetabled():
    read = _rule({"form": "count", "scope": [], "selector": {"teachers": ["Mrs. Kavitha Rao"],
                                                            "period_orders": [1, 2, 3, 4, 5, 6]},
                  "relation": "==", "value": 0})
    out = P._sanity(read, "Not period 5, not period 6, just period 4 for Rao", WEEK)
    assert out.unclear.question == "Which periods should Mrs. Kavitha Rao be allowed in?"
    assert "could never be timetabled" in out.unclear.explanation


def test_a_leaving_time_refused_as_no_rule_asks_which_period_it_is():
    """R004 in the sixth run: "Priya ma'am leaves at 12:30 every day" came back
    as not a rule. It is one; only the period is missing."""
    shown = rq.finalise(Unclear(reason="not_a_rule", explanation="This states a fact about Priya.",
                                question="Is there a rule you'd like to set?"),
                        "Priya ma'am leaves at 12:30 every day", TEACHERS, SUBJECTS, CLASSES)
    assert shown["reason"] == "too_vague" and shown["can_answer"] is True
    assert shown["question"] == "Which period is the last one before 12:30?"
