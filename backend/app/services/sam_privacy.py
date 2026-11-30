"""
What school data may go to the AI provider (Anthropic) when someone asks
Sam a question, and the last check before it goes.

Sent, and only what the question needs (see docs/SAM.md, "Privacy"):
- the question and the conversation so far (the last 30 messages);
- the school's name and setup in a few words (type, week, grades, board);
- names of sections, subjects and teachers, rules as written, the week and
  timetable lessons - when a lookup for the question returns them;
- the asking user's first name and role;
- for an attached file, only its name and type;
- the school's notes to Sam.

Never sent by Sam: email addresses, phone numbers, passwords, payment or
invoice details, student records (Rivelle doesn't keep any), files'
contents, other schools' data.

`scrub` removes email addresses, phone numbers and ID-like numbers from
everything Sam's lookups and context send. People's own messages keep
email addresses (they're needed to invite a colleague) but lose phone and
ID numbers. Notes refuse personal details outright.
"""
from __future__ import annotations

import re

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Indian mobiles (with or without +91 / 0), landlines with STD codes, and
# 12-digit ID numbers written in groups of four.
_PHONE = re.compile(r"(?<!\d)(?:\+?91[\s-]?|0)?[6-9]\d{4}[\s-]?\d{5}(?!\d)|(?<!\d)0\d{2,4}[\s-]\d{6,8}(?!\d)")
_ID12 = re.compile(r"(?<!\d)\d{4}[\s-]\d{4}[\s-]\d{4}(?!\d)")

SENT = [
    "Your question and the conversation so far",
    "Your school's name and setup in a few words (school type, week, grades, board)",
    "Names of sections, subjects and teachers, your rules and timetable lessons, when the question needs them",
    "Your first name and whether you're an admin or viewer",
    "For an attached file: only its name and type",
    "Notes your school asked Sam to remember",
]
NOT_SENT = [
    "Email addresses and phone numbers (removed before anything is sent)",
    "Passwords, payment and invoice details",
    "Student records (Rivelle doesn't keep any)",
    "The contents of files you attach (the upload reads them, not Sam)",
    "Any other school's data",
]


def scrub(text: str) -> str:
    """For what lookups and context send: no emails, phones or ID numbers."""
    if not text:
        return text
    text = _EMAIL.sub("[email]", text)
    text = _ID12.sub("[number]", text)
    return _PHONE.sub("[phone]", text)


def scrub_message(text: str) -> str:
    """For what people type: phone and ID numbers go; emails stay, since
    'invite meena@school.in' needs the address."""
    if not text:
        return text
    return _PHONE.sub("[phone]", _ID12.sub("[number]", text))


def looks_personal(text: str) -> bool:
    return bool(_EMAIL.search(text or "") or _PHONE.search(text or "") or _ID12.search(text or ""))


def first_name(name: str | None) -> str | None:
    parts = (name or "").split()
    return parts[0] if parts else None
