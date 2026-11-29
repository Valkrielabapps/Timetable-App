"""
How Sam understands the way people in Indian schools actually write.

English is the language Sam replies in. What people type is often mixed:
Hindi or Tamil words in English letters ("Ravi sir kal nahi aayenge",
"Priya miss inniku leave"), Indian-English school words ("proxy",
"arrangement", "std 8"), and the odd word in its own script. Sam is told to
read all of that and act on it in English.

Kept in one place so a new language is a matter of adding it here:
- LANGUAGES: which languages Sam may reply in (only English switched on
  for now; the rest are listed so turning one on is a one-line change).
- DAY_WORDS / DATE_WORDS: weekday and today/tomorrow words, read by the
  actions (app/services/sam_actions*.py) as well as described to Sam.
- HONORIFICS: "sir", "miss", "ji"... dropped when matching a teacher's name.
- notes(): the paragraph about mixed language that goes into Sam's
  instructions.
"""
from __future__ import annotations

import re

# code -> (name, Sam may reply in it yet)
LANGUAGES: dict[str, tuple[str, bool]] = {
    "en": ("English", True),
    "hi": ("Hindi", False),
    "ta": ("Tamil", False),
    "te": ("Telugu", False),
    "kn": ("Kannada", False),
    "ml": ("Malayalam", False),
    "mr": ("Marathi", False),
    "bn": ("Bengali", False),
    "gu": ("Gujarati", False),
}
DEFAULT_LANGUAGE = "en"


def reply_language(code: str | None) -> str:
    """The language to reply in: the one asked for if it's switched on,
    otherwise English."""
    code = (code or "").lower()[:5]
    name, on = LANGUAGES.get(code, ("", False))
    return name if on else LANGUAGES[DEFAULT_LANGUAGE][0]


# Weekday words -> 0 (Monday) .. 6 (Sunday). English is handled separately.
DAY_WORDS: dict[str, int] = {
    # Hindi
    "somvar": 0, "somwar": 0, "mangalvar": 1, "mangalwar": 1, "budhvar": 2, "budhwar": 2,
    "guruvar": 3, "guruwar": 3, "brihaspativar": 3, "shukravar": 4, "shukrawar": 4,
    "shanivar": 5, "shaniwar": 5, "ravivar": 6, "raviwar": 6, "itvaar": 6, "itwar": 6,
    "सोमवार": 0, "मंगलवार": 1, "बुधवार": 2, "गुरुवार": 3, "शुक्रवार": 4, "शनिवार": 5, "रविवार": 6,
    # Tamil
    "thingal": 0, "thingalkizhamai": 0, "sevvai": 1, "chevvai": 1, "budhan": 2, "puthan": 2, "bhudhan": 2,
    "viyazhan": 3, "vyazhan": 3, "velli": 4, "vellikizhamai": 4, "sani": 5, "sanikizhamai": 5,
    "gnayiru": 6, "nyayiru": 6, "nyayitrukizhamai": 6,
    "திங்கள்": 0, "செவ்வாய்": 1, "புதன்": 2, "வியாழன்": 3, "வெள்ளி": 4, "சனி": 5, "ஞாயிறு": 6,
}

# Words for days relative to today -> offset in days.
DATE_WORDS: dict[str, int] = {
    "today": 0, "now": 0, "tomorrow": 1, "tmrw": 1, "tmr": 1, "day after tomorrow": 2,
    # Hindi ("kal" is yesterday or tomorrow; for cover it's always ahead)
    "aaj": 0, "aj": 0, "kal": 1, "parso": 2, "parson": 2, "आज": 0, "कल": 1, "परसों": 2,
    # Tamil
    "inniku": 0, "innaikku": 0, "indru": 0, "naalai": 1, "naale": 1, "nalaiku": 1, "naalaikku": 1,
    "nalanniku": 2, "இன்று": 0, "நாளை": 1,
}

# Dropped when matching a teacher's name: "Ravi sir", "Priya miss", "Mrs Rao".
HONORIFICS = {
    "sir", "madam", "maam", "ma'am", "mam", "miss", "ms", "mrs", "mr", "dr", "teacher", "ji",
    "smt", "shri", "sri", "akka", "anna", "aunty", "uncle",
}


def strip_honorifics(name: str) -> str:
    words = re.findall(r"[^\s.,]+", name or "")
    kept = [w for w in words if w.lower().strip("'") not in HONORIFICS]
    return " ".join(kept) if kept else (name or "").strip()


def notes() -> str:
    return (
        "Language: reply in {reply}. People often write in a mix: Hindi, Tamil or other Indian languages in "
        "English letters, mixed with English (Hinglish, Tanglish), sometimes a word in its own script, with "
        "short forms and no punctuation. Read all of it and work out what they mean; never ask them to write in "
        "proper English. Common words: leave / chutti / nahi aayenge / varala = absent; proxy, arrangement, "
        "substitution = cover; free period / khali = no lesson; sir, miss, madam, ji after a name = that teacher; "
        "std / class / grade = grade; sec = section; aaj / inniku = today; kal / naalai = tomorrow; parso = day "
        "after tomorrow; Somvar..Ravivar (Hindi) and Thingal..Gnayiru (Tamil) = Monday..Sunday. When you pass "
        "names, days or dates to a tool, put them in plain English (Monday, tomorrow, the teacher's name without "
        "sir/miss). If a mixed sentence could mean two different things, ask which."
    )
