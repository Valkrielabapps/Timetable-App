"""
What the admin is told when a rule can't simply be read - and whether they
are asked anything at all.

The rule parser (services/llm_ir_parser.py) gives back a rule, or a reason it
couldn't settle on one, with the model's own explanation and question. Left
to itself that question is often one nobody needs to answer: "which classes
does this apply to?" when no class was named and the rule plainly means all of
them, or "would you like to restate it as a weekly rule?" about a rule that
nothing could make work. This module is the deterministic layer between the
model and the page:

  ask       only when the answer changes the rule the timetable applies - two
            readings that schedule differently, a name nobody can match, a
            detail with no standard reading. Readings and name suggestions
            become choices the admin can click; the answer is read together
            with the sentence, so the rule is never retyped.
  don't     for a rule the timetable can't apply (not_supported), something
            that isn't a scheduling rule, or a contradiction: no answer could
            make those work, so they get a plain explanation and no question.
  answer    a question with a standard answer ("no class named" means every
            class) is answered here and the sentence read again, instead of
            being put to the admin.

Everything said is in short, plain sentences: many admins read English as a
second language, and none of them should meet "scope" or "block_size".
"""
from __future__ import annotations

import difflib
import logging
import re

logger = logging.getLogger(__name__)

# The reasons the page knows how to show. Anything else the model sends is
# treated as the closest honest one.
REASONS = ("several", "ambiguous", "too_vague", "unknown_reference", "not_a_rule",
           "contradictory", "not_supported", "parser_failed")
# No answer can make these rules work, so nothing is asked.
_NO_QUESTION = {"not_supported", "not_a_rule", "contradictory", "parser_failed", "several"}

# ---------------------------------------------------------------------------
# Plain words
# ---------------------------------------------------------------------------

# Field names and code fragments the model sometimes lets through:
# "(block_size=2)", "max_consecutive", "scope=['teacher']".
_CODE = re.compile(r"\s*\(?\b[a-z]+(?:_[a-z]+)+\s*=\s*[\w\[\]'\",. -]{1,40}?\)?(?=[\s.,;:)]|$)")
_FIELD_WORDS = {
    "max_consecutive": "periods in a row", "block_size": "double periods", "period_orders": "periods",
    "period_positions": "first or last period", "class_groups": "classes", "class_group": "class",
    "exists_over": "", "not_subjects": "other subjects", "must_follow": "straight after",
    "must_precede": "before", "min_gap": "gap", "max_spread": "difference", "max_span": "stretch",
    "max_idle": "free periods",
}
_JARGON = [
    (re.compile(r"\b(?:a|the)\s+(?:balance|bucket|adjacency|count|run|span|conditional)\s+(?:rule|form)\b", re.I),
     "a rule"),
    (re.compile(r"\b(?:balance|bucket|adjacency|span|conditional)\s+(?:rules?|forms?)\b", re.I), "these rules"),
    (re.compile(r"\b(?:scheduling\s+)?constraints?\b", re.I), "rule"),
    (re.compile(r"\bselectors?\b", re.I), "lessons"),
    (re.compile(r"\bquantifiers?\b", re.I), "amount"),
    (re.compile(r"\b(?:rule\s+)?forms?\b(?=\s+(?:can|cannot|can't|that|which))", re.I), "rules"),
    (re.compile(r"\bthe IR\b|\bIR\b", re.I), "Rivelle"),
    (re.compile(r"\bscope\b", re.I), "who it covers"),
]


def plain(text: str | None) -> str:
    """Text with code fragments and parser words taken out."""
    if not text:
        return ""
    out = _CODE.sub("", str(text))
    for word, said in _FIELD_WORDS.items():
        out = re.sub(rf"\b{word}\b", said, out)
    for pattern, said in _JARGON:
        out = pattern.sub(said, out)
    out = re.sub(r"\s{2,}", " ", out).replace(" ,", ",").replace(" .", ".").strip()
    if out and str(text).strip()[:1].isupper():
        out = out[0].upper() + out[1:]
    if out != str(text).strip():
        logger.info("plain-worded a parser message: %r -> %r", text, out)
    return out


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------

# Titles and honorifics, wherever they sit: "Mrs. Rao", "rao mam", "Iyer sir".
_TITLE_WORDS = {"mrs", "mr", "ms", "miss", "dr", "smt", "shri", "sri", "sir", "madam", "maam", "mam", "ji",
                "teacher", "miss"}


def _bare(name: str) -> str:
    words = re.sub(r"[^a-z0-9 ]", " ", name.lower().replace("'", "")).split()
    return " ".join(w for w in words if w not in _TITLE_WORDS)


def suggest(name: str, teacher_names, subject_names, class_labels, limit: int = 3) -> list[str]:
    """Names in the school's data that "name" plausibly means, best first -
    only ones the data supports: a first name or surname that matches, or a
    close spelling. Empty when nothing is close."""
    want = _bare(name)
    if not want:
        return []
    found: list[str] = []
    everyone = list(teacher_names) + list(subject_names) + list(class_labels)
    # A word of the name, whole: "Priya" for Priya Sharma, "Rao" for Mrs. Rao.
    for full in everyone:
        words = _bare(full).split()
        if want in words or (len(want.split()) > 1 and all(w in words for w in want.split())):
            found.append(full)
    # A close spelling of the whole name or one of its words: "Shrama" -> Sharma.
    if not found:
        scored = []
        for full in everyone:
            bare = _bare(full)
            options = [bare] + bare.split()
            best = max((difflib.SequenceMatcher(None, want, o).ratio() for o in options if len(o) >= 3), default=0)
            if best >= 0.8:
                scored.append((best, full))
        found = [full for _, full in sorted(scored, key=lambda x: -x[0])]
    return list(dict.fromkeys(found))[:limit]


def suggestions_for(names, teacher_names, subject_names, class_labels) -> dict[str, list[str]]:
    return {n: suggest(n, teacher_names, subject_names, class_labels) for n in names}


def _quoted_names(text: str) -> list[str]:
    """Names in quotes in a message: “Physics lab”, "Mr. Verma"."""
    return [m.strip() for m in re.findall(r"[\"“']([^\"”']{2,40})[\"”']", text or "")]


# ---------------------------------------------------------------------------
# Questions
# ---------------------------------------------------------------------------

_GENERIC = re.compile(
    r"^\s*(?:can|could|would) you (?:please )?(?:clarify|rephrase|explain|be more specific|provide more)"
    r"|^\s*(?:please )?clarify\b|^\s*what do you mean\??\s*$|^\s*(?:is there|do you have) (?:a|any) "
    r"(?:scheduling )?rule you'?d like", re.I)


def _is_generic(question: str | None) -> bool:
    return not question or bool(_GENERIC.search(question))


_ASKS_WHICH_CLASSES = re.compile(
    r"\bwhich (?:class(?:es)?|class groups?|grades?|sections?|standards?|stds?)\b"
    r"|\b(?:apply|applies) to (?:all|every|which|a specific) (?:class|grade|section)", re.I)
_ASKS_WHICH_TEACHERS = re.compile(r"\bwhich teachers?\b|\bwhich teacher or teachers\b|\bapply to all teachers\b", re.I)
_ASKS_STRICTNESS = re.compile(
    r"\b(?:strict|firm|hard|absolute)\s+(?:rule|requirement)\b|\bpreference\b|\bmust\b.{0,40}\bor\b.{0,40}\b(?:try|prefer)",
    re.I)
_NAMES_A_CLASS = re.compile(
    r"\b(?:grade|class|std|standard|section)\s*\w+|\b\d{1,2}\s*(?:st|nd|rd|th)?\s*(?:[a-h]\b|std|grade|class)"
    r"|\b(?:i|ii|iii|iv|v|vi|vii|viii|ix|x|xi|xii)\s*[-–]?\s*[a-h]\b|\b\d{1,2}\s*[-–]?\s*[a-h]\b", re.I)
_EVERY_TEACHER = re.compile(r"\b(?:no|every|each|all|any)\s+teachers?\b|\bteachers\b|\bstaff\b", re.I)
_SOFTENED = re.compile(
    r"\btry\b|if (?:at all )?poss|where(?:ver)? poss|as far as poss|as much as poss|\bideally\b|\bprefer"
    r"|would (?:be )?(?:like|nice|good|better)|\bif you can\b", re.I)


def standard_answer(reason: str, question: str | None, text: str, teacher_names=()) -> str | None:
    """The answer a question has without asking anyone, or None.

    Only three, each a reading Rivelle applies to every rule anyway: no class
    named means every class, a rule about "teachers" with nobody named means
    every teacher, and a rule is firm unless the sentence softens it.
    """
    if reason not in ("ambiguous", "too_vague") or not question:
        return None
    low = text.lower()
    names_a_teacher = any(
        w and len(w) >= 3 and re.search(rf"\b{re.escape(w)}\b", low)
        for n in teacher_names for w in _bare(n).split())
    if _ASKS_WHICH_CLASSES.search(question) and not _NAMES_A_CLASS.search(text):
        return "It applies to every class."
    if _ASKS_WHICH_TEACHERS.search(question) and _EVERY_TEACHER.search(text) and not names_a_teacher:
        return "It applies to every teacher."
    if _ASKS_STRICTNESS.search(question):
        return ("It is a preference: follow it where possible." if _SOFTENED.search(text)
                else "It is a firm rule.")
    return None


_CLOCK = re.compile(r"\b\d{1,2}[:.]\d{2}\s*(?:am|pm)?\b|\b\d{1,2}\s*(?:am|pm)\b", re.I)


def finalise(unclear, text: str, teacher_names=(), subject_names=(), class_labels=()) -> dict:
    """The page's view of a rule that couldn't be read: reason, explanation,
    at most one question, clickable choices, and whether a typed answer helps.

    Keys: reason, explanation, question, readings (choices, each a complete
    answer), unknown_names, suggestions ({name: [matches]}), can_answer.
    """
    reason = unclear.reason if unclear.reason in REASONS else "ambiguous"
    explanation = plain(unclear.explanation)
    question = plain(unclear.question) or None
    readings = [plain(r) for r in (unclear.readings or []) if plain(r)]
    unknown = list(dict.fromkeys(getattr(unclear, "unknown_names", None) or []))
    suggestions: dict[str, list[str]] = {}

    # "Priya leaves at 12:30" refused as not a rule: it is one - an
    # availability rule - missing only which period that is, when the
    # school's periods carry no clock times. That is a question worth asking.
    clock = _CLOCK.search(text or "")
    if reason == "not_a_rule" and clock:
        return {"reason": "too_vague",
                "explanation": f"Your timetable doesn't say which period is at {clock.group(0).strip()}.",
                "question": f"Which period is the last one before {clock.group(0).strip()}?",
                "readings": [], "unknown_names": [], "suggestions": {}, "can_answer": True}

    if reason in _NO_QUESTION:
        # Nothing the admin could answer would make this rule work, so they
        # are not asked: the explanation says what can't be done.
        return {"reason": reason, "explanation": explanation, "question": None, "readings": [],
                "unknown_names": [], "suggestions": {}, "can_answer": False}

    if reason == "unknown_reference":
        if not unknown:
            # The model named it only in its own words: take a quoted name
            # that isn't already one of the school's.
            known = {x.lower() for x in (*teacher_names, *subject_names, *class_labels)}
            unknown = [n for n in _quoted_names(unclear.explanation or "") + _quoted_names(unclear.question or "")
                       if n.lower() not in known][:1]
        suggestions = {n: s for n, s in suggestions_for(unknown, teacher_names, subject_names, class_labels).items()}
        if len(unknown) == 1:
            name = unknown[0]
            matches = suggestions.get(name) or []
            explanation = f"“{name}” isn't a teacher, subject or class in your school's data."
            if matches:
                question = (f"Did you mean {matches[0]}?" if len(matches) == 1
                            else f"Which one did you mean by “{name}”?")
            elif not question or _is_generic(question):
                question = f"Who or what is “{name}”? If it's new, add it on the Data tab first."
        readings = []
        return {"reason": reason, "explanation": explanation, "question": question, "readings": readings,
                "unknown_names": unknown, "suggestions": suggestions, "can_answer": True}

    if reason == "ambiguous" and len(readings) >= 2 and _is_generic(question):
        question = "Which of these did you mean?"
    if _is_generic(question) and len(readings) < 2:
        question = None
    return {"reason": reason, "explanation": explanation, "question": question,
            "readings": readings if len(readings) >= 2 else [],
            "unknown_names": [], "suggestions": {}, "can_answer": bool(question)}


def answer_for_choice(name: str, match: str) -> str:
    """What picking a suggested name says, read together with the sentence."""
    return f"By “{name}” I mean {match}."
