"""
What Sam can and can't do, in one place.

Shown to users ("What Sam can do" in the panel, fitted to their role), given
to Sam in its instructions, and described in docs/SAM.md - so the three
never drift apart. The lists are about Sam; the app's screens can do more.
"""
from __future__ import annotations

ANSWERS = [
    "How to do something in Rivelle, and what any screen, message or timetable word means",
    "Your school's setup: what's done, what's missing and why it matters",
    "Why an upload didn't work, from the messages the upload showed",
    "Why a timetable couldn't be made, from Rivelle's own diagnosis",
    "What's in your timetable: a section's or teacher's week, who's free when",
    "Whether your timetable breaks any rules, from Rivelle's timetable check",
]

PREPARES = [
    "Add or rename sections, set class teachers",
    "Set the school week: days, periods a day, breaks",
    "Add or change subjects and teachers, and when a teacher isn't available",
    "Periods and teachers in the weekly plans; copy a section's plan",
    "Add rules from plain English, make a rule stricter or looser, remove rules",
    "Generate, or update the timetable after plan changes",
    "Move, swap, lock or unlock lessons; rename, use or delete versions",
    "Replace one teacher with another; arrange cover for absent teachers",
    "Email the day's cover; invite a colleague",
    "Delete sections, subjects or teachers",
]

NEEDS_DETAILS = [
    "Which one, when a name fits more than one teacher, section or subject",
    "Which day and periods, for absences, unavailability and moving lessons",
    "How many periods, for weekly plans",
    "Anything else a change needs that you didn't say",
]

NOT_SAM = [
    ("Payments, plans and invoices", "Settings > Plan & billing"),
    ("Removing people or changing their access", "Settings > Team"),
    ("Clear all data, deleting the school or your account", "Settings, or the support team"),
    ("Bell times", "Setup"),
    ("Editing a rule's wording", "Constraints (or remove it and add the new one through Sam)"),
    ("Anything that looks broken, or saved data that looks wrong", "The support team"),
]


def for_role(role: str) -> dict:
    admin = role in ("owner", "admin")
    return {
        "answers": ANSWERS,
        "prepares": PREPARES if admin else [],
        "applies_after_ok": ("Everything Sam prepares, only after you check the card and press Apply (Delete for "
                             "deletes; emails ask twice). Most can be undone for an hour.") if admin else
                            "Nothing: you can look at everything, and Sam can explain it, but only a school admin "
                            "can make changes.",
        "needs_details": NEEDS_DETAILS if admin else [],
        "not_sam": [{"what": w, "where": where} for w, where in NOT_SAM],
        "privacy": _privacy(),
    }


def _privacy() -> dict:
    from app.services.sam_privacy import NOT_SENT, SENT
    return {
        "provider": "Anthropic (the company that makes Claude)",
        "sent": SENT,
        "not_sent": NOT_SENT,
        "training": "Under Anthropic's commercial terms, what Rivelle sends isn't used to train its models.",
        "chat_kept": "Your conversation is kept only in this browser, for you and this school, for 30 days or "
                     "until you clear it or sign out. Rivelle's servers don't keep it.",
        "server_kept": "Rivelle keeps a log of changes made through Sam (365 days), daily usage counts (400 days), "
                       "your school's notes to Sam, and answers you mark as not helpful.",
    }


def prompt_block() -> str:
    return (
        "Boundaries (also shown to users as 'What Sam can do'):\n"
        "- You answer: " + "; ".join(ANSWERS) + ".\n"
        "- You prepare (cards, applied only after Apply): " + "; ".join(PREPARES) + ".\n"
        "- You ask first for: " + "; ".join(NEEDS_DETAILS) + ".\n"
        "- Not you - send them to the screen or support: "
        + "; ".join(f"{w} ({where})" for w, where in NOT_SAM) + "."
    )
