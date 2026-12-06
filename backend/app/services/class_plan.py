"""
Every section's weekly plan from the school's own sheet.

The allotment sheet most schools keep - a small table per class: a label
("CLASS 6-AB"), then Subjects | Periods | Teacher - is the whole weekly plan:
which sections exist, how many periods of each subject each one has, and who
teaches it. smart_import.py reads its subjects and teachers; this reads the
rest, so the school doesn't type the plan in again section by section.

Nothing is guessed. Where the sheet can be read more than one way the school
is asked, and each answer is applied exactly:

  sections       "Class 3" names no sections: just 3A, or 3A and 3B?
  teachers       "Kavita k" isn't a teacher here: which one is it?
  shared         "Zareena/Shallu" for 6-AB: Zareena 6A and Shallu 6B, or
                 either for either?
  combined       "Maths/Bio" with "Aman/Deepak": a choice students make (an
                 elective block) or two subjects? "English Lit + Lib", 4
                 periods, one teacher: one subject, or split how?
  existing       sections that already have a plan: replace it or add to it?

And what would make generating fail later is found now: a section planned
for more periods than the week has, and a teacher planned for more than
they can teach.

Preview reads the file and returns the plan and the questions; commit takes
that plan back with the answers and saves it all in one transaction, also
making sure every teacher it names is qualified for what they are given (so
the plan never fails for that).
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict

from sqlalchemy.orm import Session

from app.models.school import (
    ClassGroup, ElectiveBlock, ElectiveOption, Period, Subject, SubjectRequirement, Teacher,
)
from app.services.smart_import import (
    _NOT_A_TEACHER, _concept, count_of, name_list, plan_tables, _key, _norm, _rule_subjects, _split_people,
    _split_subjects, look_alike_people, read_sheets,
)

_ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9, "x": 10, "xi": 11,
          "xii": 12}
_EARLY = {"kg": "KG", "lkg": "LKG", "ukg": "UKG", "nursery": "Nursery", "pg": "PG", "prekg": "Pre-KG",
          "playgroup": "Play Group", "prep": "Prep", "pp1": "PP1", "pp2": "PP2"}
_STREAMS = {"sci": "Science", "science": "Science", "com": "Commerce", "comm": "Commerce", "commerce": "Commerce",
            "hum": "Humanities", "humanities": "Humanities", "arts": "Arts", "art": "Arts", "bio": "Biology",
            "cs": "Computer Science", "maths": "Maths", "math": "Maths", "pcm": "PCM", "pcb": "PCB",
            "neet": "NEET", "jee": "JEE", "nj": "NEET/JEE", "neetjee": "NEET/JEE", "cuet": "CUET",
            "iit": "IIT", "foundation": "Foundation"}
_CLASS_TEACHER = {"classteacher", "ct"}


# ------------------------------------------------------------ reading labels

def _grade_and_rest(label: str) -> tuple[str | None, str]:
    """"CLASS 6-AB" -> ("6", "-AB"); "Class 9 (Sci)" -> ("9", "(Sci)");
    "Std IX A" -> ("9", "A"); "Class KG" -> ("KG", "")."""
    text = label.strip()
    m = re.match(r"^\s*(?:class|grade|std\.?|standard)?\s*[-:]?\s*", text, re.I)
    rest = text[m.end():] if m else text
    m = re.match(r"(\d{1,2})(?![\d])", rest)
    if m:
        return m.group(1), rest[m.end():]
    m = re.match(r"([ivx]{1,4})\b", rest, re.I)
    if m and m.group(1).lower() in _ROMAN:
        return str(_ROMAN[m.group(1).lower()]), rest[m.end():]
    # The years before Class 1: "LKG", "Pre-KG", "PP1", "Play Group".
    for m in re.finditer(r"(?=$|[\s\-(:,])", rest[:14]):
        head = rest[:m.start()]
        if head and _key(head) in _EARLY:
            return _EARLY[_key(head)], rest[m.start():]
    return None, rest


def _sections_from(rest: str) -> list[str]:
    """"-AB" -> [A, B]; "A & B" -> [A, B]; "(Sci)" -> [Science]; "" -> []."""
    r = rest.strip(" -:()[]")
    if not r:
        return []
    k = _key(r)
    if k in _STREAMS:
        return [_STREAMS[k]]
    parts = [p for p in re.split(r"[\s,&/+\-]+|\band\b", r) if p]
    if parts and all(re.fullmatch(r"[A-Za-z]", p) for p in parts):
        return [p.upper() for p in parts]
    if re.fullmatch(r"[A-Z]{2,6}", r):  # "AB", "ABC"
        return list(r)
    words = [p for p in re.split(r"[\s()\-]+", r) if p]
    if words:
        named = [_STREAMS.get(_key(w), w if not w.islower() else w.title()) for w in words]
        return [" ".join(dict.fromkeys(named))]
    return []


def _grade_name(token: str, school_grades: list[str]) -> str:
    """The school's own way of naming a grade: "Grade 6", "Class 6", "6"."""
    if not token.isdigit():
        return token
    for g in school_grades:
        m = re.fullmatch(r"(.*?)(\d{1,2})", g.strip())
        if m and m.group(2) == token:
            return g
    for g in school_grades:
        m = re.fullmatch(r"(.*?)(\d{1,2})", g.strip())
        if m:
            return f"{m.group(1)}{token}"
    return f"Grade {token}"


def _periods(cell: str) -> int:
    # "3+3": two parts of one subject, six periods.
    if count_of(cell or ""):
        return count_of(cell)
    try:
        return max(0, int(round(float(cell))))
    except (TypeError, ValueError):
        m = re.search(r"\d+", cell or "")
        return int(m.group()) if m else 0


# -------------------------------------------------------------- the preview

def _school(db: Session, school_id: int) -> dict:
    groups = db.query(ClassGroup).filter(ClassGroup.school_id == school_id).all()
    return {
        "groups": groups,
        "grades": sorted({g.grade for g in groups if g.grade}),
        "subjects": db.query(Subject).filter(Subject.school_id == school_id).all(),
        "teachers": db.query(Teacher).filter(Teacher.school_id == school_id).all(),
        "lessons": sum(1 for p in db.query(Period).filter(Period.school_id == school_id) if not p.is_break),
    }


def _subject_name(raw: str, school_subjects: list[str], aliases: dict[str, str] | None = None,
                  verbatim: bool = False) -> str:
    """verbatim: the file is a timetable a program printed from a school's
    own setup (Rivelle's export): its subject names are the school's own,
    kept exactly ("EVS" stays EVS)."""
    by_norm = {_norm(s): s for s in school_subjects}
    if _norm(raw) in by_norm:
        return by_norm[_norm(raw)]
    if verbatim:
        return re.sub(r"\s+", " ", raw.strip())
    if not _concept(raw):
        return raw.strip()
    meant = _rule_subjects([raw], school_subjects, aliases)[raw][0]
    # A subject written out in full ("Social Science") keeps the file's name
    # unless the school already has it under another ("Social Studies");
    # only a short form ("SST", "Maths") takes the usual full name.
    words = [w for w in re.split(r"[\s&]+", raw.strip()) if w]
    full = not raw.strip().isupper() and (len(_key(raw)) >= 6 or len(words) >= 2) and all(
        len(re.sub(r"[^A-Za-z]", "", w)) >= 3 or w.lower() in ("&", "and", "of") for w in words)
    if full and _norm(meant) not in by_norm:
        return re.sub(r"\s+", " ", raw.strip())
    return meant


def _one_name(subjects: list[str]) -> str:
    """"History", "Civics" -> "History & Civics"."""
    return " & ".join(subjects) if len(subjects) <= 2 else ", ".join(subjects[:-1]) + " & " + subjects[-1]


def _splits(n: int, a: str, b: str) -> list[dict]:
    return [{"key": f"split:{x}", "label": f"{a} {x}, {b} {n - x}"} for x in range(n - 1, 0, -1)]


def _staff_from(filename: str, content: bytes) -> list[dict]:
    """The school's staff list, any layout: [{"name", "subjects"}]."""
    from app.services.smart_import import smart_rows

    sheets = read_sheets(filename, content, "teachers")
    people = name_list(sheets)
    if people:
        return people
    rows, _ = smart_rows("teachers", filename, content)
    return [{"name": r["name"], "subjects": [x for x in (r.get("qualified_subjects") or "").split(";") if x]}
            for r in rows if r.get("name")]


def _short_code_questions(new_subjects: list[str], out_tables: list[dict], subject_names: list[str]) -> list[dict]:
    """A short code the sheet uses that isn't a subject anyone knows ("ESK",
    "CUET", "H.W", "COM"): asked once - it may be a subject the school has
    under its full name, or another code for the same thing. The answer is
    kept as the school's short form."""
    from app.services.smart_import import _CONCEPT_NAMES, _SUBJECT_ALIASES

    def short(x):
        k = _key(x)
        return 1 <= len(k) <= 7 and k not in _SUBJECT_ALIASES and _concept(x) not in _CONCEPT_NAMES and \
            (x.replace(".", "").replace(" ", "").isupper() or len(k) <= 3)

    where: dict[str, list] = defaultdict(list)
    taught_by: dict[str, set] = defaultdict(set)   # subject -> its teachers in the file
    teaches: dict[str, Counter] = defaultdict(Counter)   # teacher -> subjects, how often
    for t in out_tables:
        for it in t["items"]:
            for x in it["subjects"]:
                where[x].append(t["grade"])
                for p in it.get("teachers") or []:
                    taught_by[x].add(p)
                    teaches[p][x] += 1
    known = list(dict.fromkeys(list(subject_names) + [x for x in new_subjects if not short(x)]))
    out = []
    for x in new_subjects:
        if not short(x):
            continue
        k = _key(x)
        cands = [n for n in known if _key(n).startswith(k[:3]) and len(k) >= 2]
        cands += [n for n in new_subjects if n != x and short(n) and len(k) >= 3 and (k in _key(n) or _key(n) in k)]
        cands += [v for c, v in _CONCEPT_NAMES.items() if len(k) <= 3 and v.lower().replace(" ", "").startswith(k)
                  and len(k) >= 2]
        if re.fullmatch(r"\d?ln|lang\d?", k):
            cands += ["2nd Language", "3rd Language"]
        # One letter off a short form everyone knows: "SUBW" is SUPW.
        if len(k) >= 3:
            cands += [_CONCEPT_NAMES[c] for a, c in _SUBJECT_ALIASES.items()
                      if len(a) == len(k) and sum(p != q for p, q in zip(a, k)) == 1 and c in _CONCEPT_NAMES]
        # The code's own letters: "M" Mathematics, "SS" Social Science (initials).
        def fits(name):
            words = [w for w in re.split(r"[^A-Za-z]+", name) if w]
            initials = "".join(w[0] for w in words).lower()
            return _key(name).startswith(k) or initials == k or (len(k) >= 2 and initials.startswith(k))
        lettered = [n for n in known if not short(n) and fits(n)]
        # What the same teachers teach elsewhere in the file: "M (MEENA)" and
        # Meena teaches Mathematics everywhere else, so M is Mathematics.
        theirs = Counter()
        for p in taught_by.get(x, ()):
            for subj, n in teaches[p].items():
                if subj != x and not short(subj):
                    theirs[subj] += n
        backed = [n for n, _ in theirs.most_common() if n in lettered]
        cands = backed + [n for n in lettered if n not in backed] + cands
        cands = list(dict.fromkeys(c for c in cands if _norm(c) != _norm(x)))[:4]
        grades = list(dict.fromkeys(where.get(x, [])))
        out.append({
            "id": f"code:{x}",
            "text": f"What is “{x}”? It's in {len(where.get(x, []))} class plans "
                    f"({', '.join(grades[:4])}{'…' if len(grades) > 4 else ''}). Pick the subject it means, "
                    "or keep it as a subject of its own.",
            "options": [{"key": f"is:{c}", "label": f"It's {c}"} for c in cands]
            + [{"key": "keep", "label": f"Keep “{x}” as its own subject"}],
            "suggested": f"is:{backed[0]}" if backed else "keep",
            "note": ("Suggested because the same teacher teaches it elsewhere in the file. " if backed else "")
            + "Whatever you choose is remembered, so this school isn't asked again.",
        })
    return out


def _days_text(days) -> str:
    names = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    return "every day" if not days else ", ".join(names[d] for d in days)


def _timetable_part(reading: dict, out_tables: list[dict], subject_names: list[str], school_grades: list[str],
                    aliases: dict, questions: list[dict]) -> dict:
    """What last year's timetable adds to the plan, in the school's names,
    and the questions about it: blocks, fixed periods, keeping it as it is."""
    from app.services.timetable_reader import grade_number, section_of

    def names_for(code: str) -> list[str]:
        return list(dict.fromkeys(_subject_name(x, subject_names, aliases, bool(reading.get("verbatim")))
                                  for x in _split_subjects(code))) or [code]

    by_label = {t["label"]: t for t in out_tables}
    blocks = []
    for n, b in enumerate(reading.get("blocks") or []):
        secs = [[by_label[lab]["grade"], (by_label[lab]["sections"] or ["A"])[0]] for lab in b["sections"]
                if lab in by_label]
        if not secs:
            continue
        options = [{"subject": names_for(o["subject"])[0], "teacher": o.get("teacher") or "",
                    **({"sections": o["sections"]} if o.get("sections") else {}),
                    **({"teachers": o["teachers"]} if o.get("teachers") else {})} for o in b["options"]]
        lang = _concept(b["code"]) in ("lang2", "lang3")
        subjects = list(dict.fromkeys(o["subject"] for o in options))
        name = f"{secs[0][0]} {subjects[0] if lang else ' / '.join(subjects)}"
        if b.get("named"):
            # The block's own name, written over its groups in the file;
            # with the grade in front where the name doesn't say it.
            name = b["name"] if re.search(r"\d|\b(?:grade|class|std)\b", b["name"], re.I) else f"{secs[0][0]} {b['name']}"
        # "ELECTIVES" with nobody named: the timetable says when, not what.
        generic = len(subjects) == 1 and _key(b["code"]) in _GENERIC_BLOCKS and not any(o["teacher"] for o in options)
        blocks.append({"id": f"b{n}", "name": name[:60], "periods": b["periods"], "sections": secs,
                       "labels": b["sections"], "slots": b["slots"], "options": options,
                       "together": bool(b.get("together")), "generic": generic})
    if blocks:
        ex = "; ".join(f"{b['name']} ({', '.join(f'{g} {x}' for g, x in b['sections'][:4])}, {b['periods']} "
                       f"period{'' if b['periods'] == 1 else 's'})" for b in blocks[:3]) + ("…" if len(blocks) > 3 else "")
        questions.append({
            "id": "blocks:all",
            "text": f"Last year's timetable has {len(blocks)} {'lesson' if len(blocks) == 1 else 'lessons'} taught at "
                    f"the same time to a group: {ex}. Set them up as blocks, so they stay together?",
            "options": [{"key": "yes", "label": "Yes, as blocks (the sections or groups meet at the same time)"},
                        {"key": "no", "label": "No, as ordinary subjects of each section"}],
            "suggested": "yes",
        })
    for b in blocks:
        if not b["generic"]:
            continue
        where = ", ".join(f"{g} {x}" for g, x in b["sections"][:4]) + ("…" if len(b["sections"]) > 4 else "")
        questions.append({
            "id": f"what:{b['id']}",
            "text": f"“{b['options'][0]['subject']}” in {where}, {b['periods']} period{'' if b['periods'] == 1 else 's'} "
                    "a week, doesn't say which subjects it is. What do students take then?",
            "options": [
                {"key": "text:", "label": "These subjects, at the same time (each student takes one):",
                 "input": "e.g. Computer Science, Art, Music"},
                {"key": "later", "label": "Leave it out for now; I'll set it up in Choice blocks"},
                {"key": "one", "label": f"Keep it as one subject called “{b['options'][0]['subject']}”"},
            ],
            "suggested": "later",
            "note": "Left out, those periods stay free in the plan until it's set up.",
        })
    same = reading.get("same_names") or []
    for x in same:
        questions.append({
            "id": f"same:{x['name']}",
            "text": f"“{x['name']}” is down for two classes at once"
                    + (f" {x['clashes']} times" if (x.get("clashes") or 0) > 1 else "")
                    + f" ({x['example']}"
                    + ("; the same subject each time" if x.get("same_subject") else "")
                    + f"). Is that {len(x['people'])} different teachers with the same name?",
            "options": [{"key": "split", "label": f"Yes: {', '.join(x['people'])} (rename them afterwards)"},
                        {"key": "one", "label": "No, one teacher (taking those classes together, or a slip in the file)"}],
            "suggested": x.get("likely") or "split",
        })
    # The grade as the sections are made ("Grade 4"), not as the timetable
    # writes it ("IV"): the solver matches fixed periods to sections by it.
    grade_as_made: dict[int, str] = {}
    for t in out_tables:
        sec = section_of(t["label"])
        n = grade_number(sec[0]) if sec else None
        if n is not None:
            grade_as_made.setdefault(n, t["grade"])

    def made_grade(g: str) -> str:
        n = grade_number(g)
        if n is None:
            return _grade_name(g, school_grades)
        return grade_as_made.get(n) or _grade_name(str(n), school_grades)

    fixed = []
    for f in reading.get("fixed") or []:
        grades = list(dict.fromkeys(made_grade(g) for g in f["grades"]))
        fixed.append({"subject": names_for(f["subject"])[0], "grades": grades, "period": f["period"],
                      "days": f.get("days")})
    if fixed:
        # Chosen one by one. Ticked to begin with: only what schools keep at
        # a set time on purpose (the class teacher's period, homework,
        # assembly). Maths in period 2 every day may be chance.
        routine = [i for i, f in enumerate(reading.get("fixed") or []) if _routine(f["subject"])]
        questions.append({
            "id": "fixed:all",
            "text": "These were always at the same time last year. Tick the ones to keep at that time in the new "
                    "timetable:",
            "multi": True,
            "choices": [{"key": str(i), "label": f"{f['subject']} in period {f['period']} {_days_text(f['days'])} "
                                                 f"({', '.join(f['grades'][:5])}{'…' if len(f['grades']) > 5 else ''})"}
                        for i, f in enumerate(fixed)],
            "options": [{"key": "yes", "label": "All of them"}, {"key": "no", "label": "None"}],
            "suggested": ("pick:" + ",".join(map(str, routine))) if routine else "no",
            "note": "Ticked to begin with: the class teacher's, homework and assembly periods. Others may have been "
                    "at the same time by chance.",
        })
    # Grades whose day was shorter (Grades 1 and 2 home after period 6):
    # grouped where they ended alike, asked about once.
    grade_days: list[dict] = []
    for x in reading.get("grade_days") or []:
        by_day = {str(d): int(n) for d, n in sorted((x.get("by_day") or {}).items(), key=lambda kv: int(kv[0]))}
        same = next((g for g in grade_days if g["periods_per_day"] == x["periods_per_day"] and g["by_day"] == by_day),
                    None)
        name = made_grade(x["grade"])
        if same:
            if name not in same["grades"]:
                same["grades"].append(name)
        else:
            grade_days.append({"grades": [name], "periods_per_day": int(x["periods_per_day"]), "by_day": by_day})
    if grade_days:
        def says(g):
            extra = [f"{_DAY_FULL[int(d)]}: {'no school' if n == 0 else f'period {n}'}" for d, n in g["by_day"].items()]
            return (f"{', '.join(g['grades'][:4])}{'…' if len(g['grades']) > 4 else ''} after period "
                    f"{g['periods_per_day']}" + (f" ({'; '.join(extra)})" if extra else ""))
        questions.append({
            "id": "shorter:all",
            "text": "Some grades finished earlier than the rest of the school last year: "
                    + "; ".join(says(g) for g in grade_days[:4]) + ". Keep their days shorter in the new timetable?",
            "options": [{"key": "yes", "label": "Yes, they finish early (their last periods stay empty)"},
                        {"key": "no", "label": "No, they stay as long as everyone else"}],
            "suggested": "yes",
            "note": "You can change this later in Setup, under shorter days.",
        })
    def each(code: str) -> list[str]:
        """A block cell's subjects in order, one per teacher (Tamil, Tamil, Hindi)."""
        return [names_for(x)[0] for x in code.split("/") if x.strip()]

    lessons = {sec["label"]: [{"day": l["day"], "period": l["period"], "subjects": names_for(l["subject"]),
                               "code": l["subject"], "teachers": l.get("teachers") or [],
                               **({"each": each(l["subject"])} if "/" in l["subject"] else {})}
                              for l in sec["lessons"]]
               for sec in reading.get("sections") or [] if sec["label"] in by_label}
    if lessons:
        questions.append({
            "id": "asis",
            "text": "Also keep last year's timetable exactly as it was, as a timetable version you can open, "
                    "check and edit (the plan above is made either way)?",
            "options": [{"key": "yes", "label": "Yes, keep it as a version"},
                        {"key": "no", "label": "No, only the plan"}],
            "suggested": "yes",
        })
    return {"blocks": blocks, "fixed": fixed, "lessons": lessons, "view": reading.get("view"), "same_names": same,
            "grade_days": grade_days}


_SHORT_DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
_DAY_FULL = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _who_when(split: dict) -> str:
    """"Subha 3 (Mon, Tue, Fri), Deepa 2 (Wed, Thu)"."""
    return ", ".join(f"{t['name']} {t['periods']} ({', '.join(_SHORT_DAYS[d] for d in t['days'])})"
                     for t in split["teachers"])


def _teacher_splits(reading: dict, out_tables: list[dict], use_blocks: bool, questions: list[dict]) -> list[dict]:
    """A subject two or more teachers took turns at in one section last year
    (C.T in IV A: Subha on Mon, Tue and Fri, Deepa on Wed and Thu). The plan
    alone would say "shared" and lose who had which days, so it is shown and
    asked about: keep each teacher's days (or, where they shared days, how
    many periods each had), keep only the numbers, or share freely.
    Lessons two teachers took together (team teaching) aren't a split."""
    from itertools import combinations

    taken = {(lab, d, p) for b in (reading.get("blocks") or []) for lab in b["sections"]
             for d, p in b["slots"]} if use_blocks else set()
    item_by = {(t["label"], it["raw"]): it for t in out_tables for it in t["items"]}
    out = []
    for sec in reading.get("sections") or []:
        per: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(list))
        together = set()
        for l in sec["lessons"]:
            if (sec["label"], l["day"], l["period"]) in taken:
                continue
            ts = l.get("teachers") or []
            if len(ts) > 1:
                together.add(l["subject"])
            elif ts:
                per[l["subject"]][ts[0]].append((l["day"], l["period"]))
        for code, by_t in per.items():
            it = item_by.get((sec["label"], code))
            if code in together or len(by_t) < 2 or not it or len(it["subjects"]) != 1 or it.get("q"):
                continue
            if any(_key(t) in _CLASS_TEACHER for t in by_t):
                continue
            days = {t: sorted({d for d, _ in slots}) for t, slots in by_t.items()}
            by_days = all(not set(days[a]) & set(days[b]) for a, b in combinations(days, 2))
            split = {"label": sec["label"], "raw": code, "subject": it["subjects"][0], "by_days": by_days,
                     "teachers": [{"name": t, "periods": len(slots), "days": days[t]}
                                  for t, slots in sorted(by_t.items(), key=lambda x: (-len(x[1]), x[0]))]}
            it["split"] = split["teachers"]
            out.append(split)
    if out:
        ex = out[0]
        questions.append({
            "id": "splits:all",
            "text": f"Last year {len(out)} {'subject was' if len(out) == 1 else 'subjects were'} shared between teachers "
                    f"in a class, like {ex['raw']} in {ex['label']}: {_who_when(ex)}. "
                    "How should the new timetable keep that?",
            "options": [
                {"key": "keep", "label": "Keep it: each teacher on the same days (where they shared days, the same "
                                         "number of periods each)"},
                {"key": "counts", "label": "Keep only how many periods each teacher has, on any day"},
                {"key": "share", "label": "Either teacher can take any of the periods"},
            ],
            "suggested": "keep",
            "details": [f"{x['raw']} in {x['label']}: {_who_when(x)}" for x in out[:30]]
            + ([f"…and {len(out) - 30} more"] if len(out) > 30 else []),
            "note": "Kept as rules you can see and change on the Constraints page.",
        })
    return out


def _week_mismatch(db: Session, school_id: int, reading: dict) -> list[str]:
    """The school's week is set up already and last year's was a different
    shape: said before saving, with how many of last year's lessons won't
    fit (they're left out of the kept version)."""
    from app.services.timetable_structure import lesson_numbers

    periods = db.query(Period).filter(Period.school_id == school_id).all()
    numbers = lesson_numbers(periods)
    ours: dict[int, int] = defaultdict(int)
    for p in periods:
        if p.id in numbers:
            ours[p.day_of_week] += 1
    week = reading.get("week") or {}
    full = int(week.get("periods") or 0)
    short = {int(k): v for k, v in (week.get("day_periods") or {}).items()}
    theirs = {int(d): short.get(int(d), full) for d in week.get("days") or []}
    if not theirs or theirs == dict(ours):
        return []
    slots = {(d, n) for d, count in ours.items() for n in range(1, count + 1)}
    missed = sum(1 for sec in reading.get("sections") or [] for l in sec["lessons"]
                 if (int(l["day"]), int(l["period"])) not in slots)

    def shape(w: dict[int, int]) -> str:
        if not w:
            return "no days"
        common = Counter(w.values()).most_common(1)[0][0]
        days = sorted(w)
        text = f"{_SHORT_DAYS[days[0]]}–{_SHORT_DAYS[days[-1]]}, {common} periods a day"
        odd = [f"{_DAY_FULL[d]} {n}" for d, n in sorted(w.items()) if n != common]
        return text + (f" ({', '.join(odd)})" if odd else "")
    line = (f"Your week in Setup ({shape(dict(ours))}) isn't the same as last year's ({shape(theirs)}). "
            "The plans are filled in either way")
    if missed:
        line += (f", but {missed} of last year's lessons fall outside your week, so they won't be in the copy of "
                 "last year's timetable")
    return [line + ". To use last year's week instead, change it in Setup first, then read the file again."]


_GENERIC_BLOCKS = {"elective", "electives", "electivesubject", "electivesubjects", "optional", "optionals",
                   "options", "choice", "choices", "activity", "activities", "club", "clubs", "hobby", "hobbies"}
_ROUTINE = {"ctp", "hw", "homework", "assembly", "prayer", "zeroperiod", "attendance", "classteacher", "ct",
            "studyhour", "selfstudy", "diary"}


def _routine(code: str) -> bool:
    """A period schools keep at the same time on purpose."""
    k = _key(code)
    return _concept(code) in _ROUTINE or k in _ROUTINE or any(
        w in str(code).lower() for w in ("class teacher", "homework", "assembly", "prayer", "zero period"))


def _typed_subjects(answer: str) -> list[str]:
    """"text:Computer Science, Art, Music" -> the subjects typed."""
    parts = [re.sub(r"\s+", " ", x).strip(" .") for x in re.split(r"[,;/\n]", answer[5:])]
    out = list(dict.fromkeys(x[:60] for x in parts if x))[:12]
    if not out:
        raise PlanError("Type the subjects for the choice block, separated by commas, or pick another answer.")
    return out


def _found_summary(part: dict | None, week: dict | None) -> list[str]:
    """One line per thing read from last year's timetable, for the preview."""
    out = []
    if week and week.get("cycle"):
        n = len(week.get("days") or [])
        out.append(f"Numbered days (Day 1 to Day {n}), read as Monday to {_DAY_FULL[n - 1] if n else 'Friday'}: "
                   "the new timetable uses weekdays, so Day 1 is Monday")
    if week and week.get("bell_times"):
        times = [v for _, v in sorted(((int(k), v) for k, v in week["bell_times"].items()))]
        out.append(f"Bell times: {times[0]} to {times[-1]}, {len(times)} periods")
    if week and week.get("breaks"):
        out.append("Breaks: " + ", ".join(f"{b['name']} after period {b['after']}" for b in week["breaks"]))
    if part and part.get("blocks"):
        out.append(f"{len(part['blocks'])} blocks (taught to a group at once)")
    if part and part.get("fixed"):
        out.append(f"{len(part['fixed'])} fixed periods")
    if part and part.get("lessons"):
        out.append(f"Every lesson where it was, for {len(part['lessons'])} sections")
    return out


def build_preview(db: Session, school_id: int, filename: str, content: bytes,
                  staff_file: tuple[str, bytes] | None = None) -> dict:
    from app.services import aliases as short_forms

    sheets = read_sheets(filename, content, "teachers")
    s = _school(db, school_id)
    # Short forms the school confirmed before: never asked about again.
    known_forms = short_forms.for_school(db, school_id)
    # Names to match short spellings to: the teachers already here, and the
    # staff list if one came with the file.
    by_id = {x.id: x.name for x in s["subjects"]}
    staff_listed = _staff_from(*staff_file) if staff_file else []
    staff = [{"name": t.name, "subjects": [by_id[i] for i in (t.qualified_subject_ids or []) if i in by_id]}
             for t in s["teachers"]] + staff_listed
    # A table per class, a grid of counts (classes down, subjects across, or
    # the other way), a list under each teacher, or last year's timetable.
    tt_sheets = read_sheets(filename, content, "timetable")
    title, tables = plan_tables(sheets, staff, timetable_sheets=tt_sheets)
    # Last year's timetable: also its blocks, fixed periods, bell times and
    # every lesson where it was - see app/services/timetable_reader.py.
    reading = None
    if any(t.get("timetable") for t in tables):
        from app.services.timetable_reader import read_timetable
        reading = read_timetable(tt_sheets, staff)
    use_blocks = bool(reading and reading.get("blocks"))
    verbatim = bool(reading and reading.get("verbatim"))
    if not tables:
        raise ValueError("Couldn't find the periods for each class in this file. It can read a table per class "
                         "(Subjects, Periods, Teacher), a grid with classes down one side and subjects across "
                         "the top (or the other way round) with the periods in the cells, or a column of subjects "
                         "with a column of periods for each class. Fill in the plans by hand instead, or upload "
                         "the allotment sheet.")
    subject_names = [x.name for x in s["subjects"]]
    teacher_names = [t.name for t in s["teachers"]]
    by_teacher = {_norm(t): t for t in teacher_names}
    questions: list[dict] = []
    checks: list[str] = []
    skipped: list[str] = []
    new_subjects: list[str] = []

    # Teachers named in the sheet, matched to the school's.
    raw_people: dict[str, None] = {}
    for b in (reading or {}).get("blocks") or []:
        for o in b["options"]:
            if o.get("teacher"):
                raw_people.setdefault(o["teacher"], None)
    for t in tables:
        if t.get("class_teacher"):
            raw_people.setdefault(t["class_teacher"], None)
        for _, _, cell in (t.get("block_items", t["items"]) if use_blocks else t["items"]):
            for p in _split_people(cell) + [x for x in re.split(r"\s*[/\n]\s*", cell) if _key(x) in _CLASS_TEACHER]:
                raw_people.setdefault(p, None)
    people: dict[str, dict] = {}
    for raw in raw_people:
        if _key(raw) in _CLASS_TEACHER:
            people[raw] = {"match": None, "class_teacher": True}
        elif _norm(raw) in by_teacher:
            people[raw] = {"match": by_teacher[_norm(raw)]}
        elif short_forms.meaning_of(known_forms["teacher"], raw):
            meant = short_forms.meaning_of(known_forms["teacher"], raw)
            people[raw] = {"match": by_teacher.get(_norm(meant), meant), "remembered": True}
        else:
            cands = [b if a == raw else a for a, b in look_alike_people([raw] + teacher_names) if raw in (a, b)]
            if not cands:
                # Nobody here it could be: a new teacher, without asking.
                people[raw] = {"match": None, "new": True}
                continue
            qid = f"teacher:{raw}"
            people[raw] = {"match": None, "q": qid}
            questions.append({
                "id": qid,
                "text": f"Who is “{raw}” in the sheet? There's no teacher by that name.",
                "options": [{"key": f"is:{c}", "label": c} for c in cands]
                + [{"key": "new", "label": f"Add “{raw}” as a new teacher"},
                   {"key": "none", "label": "Leave those periods without a teacher for now"}],
                "suggested": f"is:{cands[0]}" if len(cands) == 1 else "new",
            })

    out_tables = []
    no_sections: list[str] = []
    combined: dict = {}
    shared_example: dict = {}
    existing_with_plan: set[int] = set()
    plan_ids = {r.class_group_id for r in db.query(SubjectRequirement.class_group_id).join(
        ClassGroup, ClassGroup.id == SubjectRequirement.class_group_id).filter(ClassGroup.school_id == school_id)}
    for n, t in enumerate(tables):
        tid = f"t{n}"
        token, rest = _grade_and_rest(t["label"])
        grade = _grade_name(token, s["grades"]) if token else None
        letters = _sections_from(rest)
        have = [g for g in s["groups"] if grade and _norm(g.grade or "") == _norm(grade)]
        table = {"id": tid, "label": t["label"], "grade": grade or t["label"], "sections": letters, "items": [],
                 "class_teacher": t.get("class_teacher") or ""}
        if not letters and have:
            table["sections"] = [g.name for g in have]
        elif not letters:
            table["sections_q"] = "sections:all"
            no_sections.append(t["label"])
        for g in have:
            if g.name.lower() in {x.lower() for x in table["sections"]} and g.id in plan_ids:
                existing_with_plan.add(g.id)

        shared_items = 0
        items_src = t.get("block_items", t["items"]) if use_blocks else t["items"]
        for j, (subj_cell, per_cell, teacher_cell) in enumerate(items_src):
            periods = _periods(per_cell)
            # "PT/Games" is one subject spelt two ways, not two subjects.
            subjects = list(dict.fromkeys(_subject_name(x, subject_names, known_forms["subject"], verbatim)
                                          for x in _split_subjects(subj_cell)))
            if not subjects:
                continue
            if periods == 0:
                skipped.append(f"{subj_cell} ({t['label']})")
                continue
            for x in subjects:
                if _norm(x) not in {_norm(y) for y in subject_names} and x not in new_subjects:
                    new_subjects.append(x)
            ppl = list(dict.fromkeys(
                _split_people(teacher_cell) + [x for x in re.split(r"\s*[/\n]\s*", teacher_cell) if _key(x) in _CLASS_TEACHER]
            ))
            item = {"id": f"{tid}.{j}", "raw": subj_cell, "subjects": subjects, "periods": periods, "teachers": ppl}
            if len(subjects) > 1:
                # The same combined entry in several classes is asked once.
                sig = (_norm(re.sub(r"\s+", "", subj_cell)), tuple(_norm(p) for p in ppl), periods)
                group = combined.setdefault(sig, {"qid": f"combined:{len(combined)}", "raw": subj_cell.strip(),
                                                  "teachers": teacher_cell.strip().replace("\n", " / "), "ppl": ppl, "periods": periods,
                                                  "subjects": subjects, "labels": []})
                group["labels"].append(t["label"])
                item["q"] = group["qid"]
            elif len(ppl) > 1 and len(ppl) == len(table["sections"]) and not table.get("sections_q"):
                shared_items += 1
            table["items"].append(item)
        if shared_items:
            table["shared_q"] = "shared:all"
            if not shared_example:
                ex = next(x for x in table["items"] if len(x["teachers"]) == len(table["sections"]) and len(x["subjects"]) == 1)
                shared_example.update(label=t["label"], raw=ex["raw"], ppl=ex["teachers"], grade=grade,
                                      secs=table["sections"])
        out_tables.append(table)

    if no_sections:
        questions.append({
            "id": "sections:all",
            "text": f"These classes don't say which sections they are for: {', '.join(no_sections)}. "
                    "How many sections does each have?",
            "options": [{"key": "n:1", "label": "One each (A)"}, {"key": "n:2", "label": "Two each (A and B)"},
                        {"key": "n:3", "label": "Three each (A, B and C)"}, {"key": "n:4", "label": "Four each (A to D)"}],
            "suggested": "n:1",
            "note": "If they differ, pick the most common; you can add or remove sections afterwards in the sidebar.",
        })
    if shared_example:
        e = shared_example
        questions.append({
            "id": "shared:all",
            "text": f"Where a class with several sections names one teacher per section for a subject (like "
                    f"{e['label']}, “{e['raw']}”: {' / '.join(e['ppl'])}), does each teacher take one section, in order?",
            "options": [
                {"key": "order", "label": f"Yes: {e['ppl'][0]} teaches {e['grade']} {e['secs'][0]}, "
                                          f"{e['ppl'][1]} teaches {e['grade']} {e['secs'][1]}, and so on"},
                {"key": "either", "label": "No: any of the teachers named can teach any of the sections"},
            ],
            "suggested": "order",
        })
    for g in combined.values():
        subjects, ppl, periods = g["subjects"], g["ppl"], g["periods"]
        where = ", ".join(g["labels"][:4]) + ("…" if len(g["labels"]) > 4 else "")
        opts = []
        if len(ppl) != 1:
            pairing = ", ".join(f"{a} with {b}" for a, b in zip(subjects, ppl)) if len(ppl) == len(subjects) else ""
            opts.append({"key": "choice", "label": "A choice: each student takes one, at the same time"
                         + (f" ({pairing})" if pairing else "")})
        opts.append({"key": "one", "label": f"One subject, “{_one_name(subjects)}”, {periods} periods"})
        if len(subjects) == 2 and periods >= 2:
            opts += _splits(periods, subjects[0], subjects[1])
        opts.append({"key": "separate", "label": f"Separate subjects, {periods} periods each"})
        opts.append({"key": "skip", "label": "Leave it out; I'll add it myself"})
        questions.append({
            "id": g["qid"],
            "text": f"“{g['raw']}”{' (' + g['teachers'] + ')' if g['teachers'] else ''}, {periods} periods a week, in {where}. "
                    "How should it go in the timetable?",
            "options": opts,
            "suggested": "choice" if len(ppl) > 1 and len(ppl) == len(subjects) else "one",
        })
    if existing_with_plan:
        names = {g.id: f"{g.grade or ''} {g.name}".strip() for g in s["groups"]}
        # What "add" would keep that the file doesn't have - a subject under
        # another name ("LIS" here, "Listening" in the file) counts twice.
        sub_name = {x.id: x.name for x in s["subjects"]}
        extras = []
        for table in out_tables:
            in_file = {_norm(x) for it in table["items"] for x in it["subjects"]}
            for g in s["groups"]:
                if g.id not in existing_with_plan or _norm(g.grade or "") != _norm(table["grade"] or "") \
                        or g.name.lower() not in {x.lower() for x in table["sections"]}:
                    continue
                kept = [(sub_name.get(r.subject_id, "?"), r.periods_per_week or 0) for r in
                        db.query(SubjectRequirement).filter(SubjectRequirement.class_group_id == g.id)
                        if _norm(sub_name.get(r.subject_id, "")) not in in_file]
                if kept:
                    extras.append(f"{names[g.id]}: {', '.join(f'{n} ({p})' for n, p in kept[:4])}"
                                  + ("…" if len(kept) > 4 else ""))
        questions.append({
            "id": "existing",
            "text": f"{len(existing_with_plan)} of these sections already have a plan "
                    f"({', '.join(sorted(names[i] for i in existing_with_plan)[:5])}{'…' if len(existing_with_plan) > 5 else ''}). What should happen to it?",
            "options": [{"key": "replace", "label": "Replace it with the plan from the file"},
                        {"key": "add", "label": "Keep it, and add or update the subjects in the file"}],
            "suggested": "replace",
            **({"details": extras[:30] + ([f"…and {len(extras) - 30} more sections"] if len(extras) > 30 else []),
                "note": "Keeping the plan also keeps these subjects the file doesn't have, on top of the file's "
                        "periods, so those sections would have more periods than the file gives them."}
               if extras else {}),
        })

    splits = _teacher_splits(reading, out_tables, use_blocks, questions) if reading else []
    if not verbatim:
        questions += _short_code_questions(new_subjects, out_tables, subject_names)
    timetable_part = _timetable_part(reading, out_tables, subject_names, s["grades"], known_forms["subject"],
                                     questions) if reading else None
    if reading:
        checks += reading.get("checks") or []

    # What would make generating fail, found now (choices counted once).
    # A school with no week yet is checked against last year's, if that's
    # what the file is.
    lessons = s["lessons"]
    file_week = next((t["week"] for t in tables if t.get("week")), None)
    if not lessons and file_week:
        lessons = len(file_week.get("days") or []) * int(file_week.get("periods") or 0)
    if s["lessons"] and reading:
        checks += _week_mismatch(db, school_id, reading)
    load: dict[str, int] = defaultdict(int)
    for table in out_tables:
        nsec = max(1, len(table["sections"]))
        total = sum(it["periods"] for it in table["items"])
        if lessons and total > lessons:
            checks.append(f"{table['label']} has {total} periods planned but your week has {lessons} lessons. "
                          "Generating will fail until it's cut down or the week has more periods.")
        for it in table["items"]:
            ppl = [p for p in it["teachers"] if _key(p) not in _CLASS_TEACHER]
            if len(ppl) == 1 and len(it["subjects"]) == 1:
                load[people.get(ppl[0], {}).get("match") or ppl[0]] += it["periods"] * nsec
    maxes = {t.name: t.max_periods_per_week for t in s["teachers"]}
    for name, total in sorted(load.items(), key=lambda x: -x[1]):
        cap = maxes.get(name) or lessons
        if cap and total > cap:
            checks.append(f"{name} is planned for {total} periods a week, more than "
                          f"{'their limit of ' + str(cap) if maxes.get(name) else 'the ' + str(lessons) + ' lessons in your week'}. "
                          "Share some of them with another teacher, or generating will fail.")

    sections_total = sum(len(t["sections"]) for t in out_tables if not t.get("sections_q"))
    # From last year's timetable: the shape of the week, used if the school
    # hasn't set one up yet.
    week = file_week if file_week and not s["lessons"] else None
    plan = sign_plan(school_id, {"tables": out_tables, "people": people, "ask_existing": bool(existing_with_plan),
                                 "week": week, "staff": staff_listed, "timetable": timetable_part,
                                 "splits": splits})
    return {
        "sheet": title,
        "plan": plan,
        "found": _found_summary(timetable_part, file_week),
        "week": week,
        "staff_listed": len(staff_listed),
        "new_teachers": sorted({p for p, v in people.items() if v.get("new")}
                               | {x["name"] for x in staff_listed if _norm(x["name"]) not in by_teacher}),
        "from_timetable": any(t.get("timetable") for t in tables),
        "questions": questions,
        "checks": checks,
        "skipped": skipped,
        "new_subjects": new_subjects,
        "lessons_per_week": lessons,
        "summary": {"classes": len(out_tables), "sections": sections_total,
                    "subjects": sum(len(t["items"]) for t in out_tables)},
    }


# --------------------------------------------------------------- the commit

class PlanError(ValueError):
    pass


# The plan goes to the browser with the preview and comes back to be saved.
# It is signed, so what is saved is exactly what was read and shown - the
# browser may only add `skip_teachers` (the new teachers crossed off).
_UNSIGNED = ("sig", "skip_teachers")
_CHANGED = ("This preview has changed since the file was read, or it's from an older version of the page. "
            "Read the file again, then fill in the plans.")


def _plan_digest(school_id: int, plan: dict) -> str:
    import hashlib
    import hmac
    import json

    from app.core.config import settings

    body = {k: v for k, v in plan.items() if k not in _UNSIGNED}
    text = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hmac.new(settings.jwt_secret.encode(), f"class-plan:{school_id}:{text}".encode(), hashlib.sha256).hexdigest()


def sign_plan(school_id: int, plan: dict) -> dict:
    """The plan as the browser will send it back (JSON's own shapes: lists,
    string keys), with its signature."""
    import json

    plan = json.loads(json.dumps(plan, default=str))
    plan["sig"] = _plan_digest(school_id, plan)
    return plan


def _check_plan(school_id: int, plan) -> None:
    import hmac

    if not isinstance(plan, dict) or not isinstance(plan.get("sig"), str):
        raise PlanError(_CHANGED)
    if not hmac.compare_digest(plan["sig"], _plan_digest(school_id, plan)):
        raise PlanError(_CHANGED)
    skip = plan.get("skip_teachers")
    if skip is not None and (not isinstance(skip, list) or len(skip) > 1000
                             or not all(isinstance(x, str) and len(x) <= 200 for x in skip)):
        raise PlanError("The list of teachers not to add isn't valid. Read the file again.")


def commit(db: Session, school_id: int, plan: dict, answers: dict[str, str], user_id: int | None = None,
           file_name: str | None = None) -> dict:
    """Save the previewed plan with the school's answers. All or nothing.
    Kept for a day so it can be undone (app/services/import_undo.py)."""
    import logging

    from app.services import import_undo

    _check_plan(school_id, plan)
    if not isinstance(answers, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in answers.items()):
        raise PlanError("The answers aren't valid. Read the file again.")
    try:
        before = import_undo.snapshot(db, school_id)
        result = _commit(db, school_id, plan, answers)
        after = import_undo.snapshot(db, school_id)
        summary = {k: (len(v) if isinstance(v, list) else v) for k, v in result.items()
                   if k in ("sections", "subjects", "teachers", "requirements", "blocks", "periods", "fixed", "rules",
                            "shorter")}
        if result.get("kept_as_version"):
            summary["version"] = result["kept_as_version"]["version"]
        row = import_undo.record(db, school_id, user_id, before, after, summary, file_name)
        db.commit()
        result["import"] = import_undo.describe(row)
        return result
    except PlanError:
        db.rollback()
        raise
    except (ValueError, TypeError, KeyError, AttributeError, IndexError):
        # A signed plan is one the preview made, so this is a bug: logged,
        # and said plainly rather than as a server error.
        db.rollback()
        logging.getLogger(__name__).exception("saving a class plan failed (school %s)", school_id)
        raise PlanError("Something in this file couldn't be saved. Nothing was changed. "
                        "Send it to support and we'll look at it.")
    except Exception:
        db.rollback()
        raise


def _answer(answers: dict, qid: str | None, allowed_prefixes: tuple[str, ...]) -> str | None:
    if not qid:
        return None
    a = answers.get(qid)
    if not a or not a.startswith(allowed_prefixes):
        raise PlanError("Answer every question before filling in the plans.")
    return a


def _commit(db: Session, school_id: int, plan: dict, answers: dict) -> dict:
    from app.services import aliases as short_forms

    s = _school(db, school_id)
    known_forms = short_forms.for_school(db, school_id)
    subjects = {_norm(x.name): x for x in s["subjects"]}
    teachers = {_norm(t.name): t for t in s["teachers"]}
    created = {"sections": [], "subjects": [], "teachers": [], "requirements": 0, "blocks": 0, "periods": 0}

    # Short codes the school said the meaning of: "ESK" is English Speaking.
    meant: dict[str, str] = {}
    for qid, a in answers.items():
        if qid.startswith("code:") and isinstance(a, str) and a.startswith("is:"):
            meant[_norm(qid[5:])] = a[3:]
            short_forms.remember(db, school_id, "subject", qid[5:], a[3:], source="timetable")

    # While `batch` is on, new subjects and teachers are only added, and
    # written in one go after - each written on its own is a round trip to
    # the database, and it carries every plan line waiting with it.
    batch = {"on": False}

    def subject(name: str) -> Subject:
        name = meant.get(_norm(name), name)
        if _norm(name) not in subjects:
            sub = Subject(school_id=school_id, name=name.strip()[:100])
            db.add(sub)
            if not batch["on"]:
                db.flush()
            subjects[_norm(name)] = sub
            created["subjects"].append(sub.name)
        return subjects[_norm(name)]

    # Every plan line of the school's sections, looked up here rather than
    # asked of the database once a line: on a hosted database each question
    # is a round trip, and a big school's import asks hundreds.
    req_index: dict[tuple[int, int], SubjectRequirement] = {
        (r.class_group_id, r.subject_id): r for r in db.query(SubjectRequirement).join(
            ClassGroup, ClassGroup.id == SubjectRequirement.class_group_id).filter(ClassGroup.school_id == school_id)}

    def drop_req(group_id: int, subject_id: int) -> None:
        r = req_index.pop((group_id, subject_id), None)
        if r is not None:
            if r in db.new:
                db.expunge(r)
            else:
                db.delete(r)

    skipped_teachers = {_norm(str(x)) for x in plan.get("skip_teachers") or [] if str(x).strip()}
    existing_teachers = set(teachers)

    def teacher(raw: str) -> Teacher | None | str:
        info = (plan.get("people") or {}).get(raw) or {}
        if info.get("class_teacher") or _key(raw) in _CLASS_TEACHER:
            return "class_teacher"
        name = info.get("match")
        confirmed = False
        if info.get("q"):
            a = _answer(answers, info["q"], ("is:", "new", "none"))
            if a == "none":
                return None
            name = raw if a == "new" else a[3:]
            confirmed = a.startswith("is:")
        name = name or raw
        # Taken off the list of new teachers in the preview: not added, and
        # their periods are left without a teacher.
        if _norm(name) in skipped_teachers and _norm(name) not in existing_teachers:
            return None
        if _norm(name) not in teachers:
            if _key(name) in _NOT_A_TEACHER:
                return None
            t = Teacher(school_id=school_id, name=name.strip()[:100], qualified_subject_ids=[], qualified_grades=[])
            db.add(t)
            if not batch["on"]:
                db.flush()
            teachers[_norm(name)] = t
            created["teachers"].append(t.name)
        if confirmed:
            # "BEAUL" is Beula Rao: kept, so no import asks again.
            short_forms.remember(db, school_id, "teacher", raw, teachers[_norm(name)].name,
                                 target_id=teachers[_norm(name)].id, source="timetable")
        return teachers[_norm(name)]

    def subjects_names():
        return [x.name for x in subjects.values()]

    def qualify(t: Teacher, sub: Subject, grade: str | None):
        ids = list(t.qualified_subject_ids or [])
        if sub.id not in ids:
            t.qualified_subject_ids = ids + [sub.id]
        gs = list(t.qualified_grades or [])
        if gs and grade and grade not in gs:
            t.qualified_grades = gs + [grade]

    replace = bool(plan.get("ask_existing")) and _answer(answers, "existing", ("replace", "add")) == "replace"
    # One name for two people, where the school said so: each lesson goes to
    # the one who teaches that subject in that section.
    split_names: dict[str, dict] = {}
    for x in (plan.get("timetable") or {}).get("same_names") or []:
        if _answer(answers, f"same:{x['name']}", ("split", "one")) == "split":
            split_names[x["name"]] = x.get("who") or {}

    def who_for(name: str, code: str, label: str) -> str:
        m = split_names.get(name)
        return (m.get(f"{_concept(code)}|{label}") or name) if m else name
    # Every subject and teacher the plan names, made first and written in
    # one go (see `batch`).
    batch["on"] = True
    part0 = plan.get("timetable") or {}
    for person in plan.get("staff") or []:
        teacher(str(person.get("name") or "").strip())
    for table in plan.get("tables", []):
        if table.get("class_teacher"):
            teacher(table["class_teacher"])
        for it in table.get("items", []):
            subs0 = [str(x) for x in it.get("subjects", []) if str(x).strip()]
            if len(subs0) == 1:
                subject(subs0[0])
            for p0 in it.get("teachers", []):
                teacher(who_for(p0, it.get("raw") or "", table.get("label") or ""))
    # Only what the answers will use: blocks kept as blocks (and not an
    # "ELECTIVES" left for later), last year's lessons only if kept.
    as_blocks0 = bool(part0.get("blocks")) and answers.get("blocks:all") == "yes"
    for b0 in (part0.get("blocks") or []) if as_blocks0 else []:
        if b0.get("generic") and answers.get(f"what:{b0.get('id')}") != "one":
            continue
        for o0 in b0.get("options") or []:
            subject(o0["subject"])
            for t0 in [o0.get("teacher")] + list(o0.get("teachers") or []):
                if t0:
                    teacher(t0)
    for lab0, ls0 in (part0.get("lessons") or {}).items() if answers.get("asis") == "yes" else []:
        for l0 in ls0:
            if as_blocks0 and l0.get("each"):
                continue   # a block's lesson: its groups' subjects, made with the block
            nm0 = l0.get("subjects") or []
            if nm0:
                subject(nm0[0] if len(nm0) == 1 else _one_name(nm0))
            for x0 in l0.get("each") or []:
                subject(x0)
            for t0 in l0.get("teachers") or []:
                teacher(who_for(t0, l0.get("code") or "", lab0))
    db.flush()
    batch["on"] = False

    # Everyone on the staff list, with what their department teaches - also
    # those last year's timetable doesn't name.
    for person in plan.get("staff") or []:
        t = teacher(str(person.get("name") or "").strip())
        if isinstance(t, Teacher):
            for x in person.get("subjects") or []:
                if str(x).strip():
                    qualify(t, subject(_subject_name(str(x), list(subjects_names()), known_forms["subject"])), None)
    week = plan.get("week") or {}
    if week.get("periods") and not s["lessons"]:
        days = list(week.get("days") or range(5))
        # Last year's bell times label each period; its breaks go in too.
        bells = {int(k): str(v) for k, v in (week.get("bell_times") or {}).items()}
        breaks: dict[int, list[str]] = defaultdict(list)
        for b in week.get("breaks") or []:
            if isinstance(b, dict) and b.get("after"):
                breaks[int(b["after"])].append(str(b.get("name") or "Break")[:40])
        short = {int(k): int(v) for k, v in (week.get("day_periods") or {}).items()}
        created["periods"] = 0
        for d in days:
            order = 0
            day_n = max(1, min(int(week["periods"]), short.get(int(d), int(week["periods"]))))
            created["periods"] += day_n
            for n in range(1, day_n + 1):
                label = f"Period {n}" + (f" ({bells[n]})" if n in bells else "")
                db.add(Period(school_id=school_id, day_of_week=int(d), order=order, label=label, kind="lesson"))
                order += 1
                if n < day_n:
                    for name in breaks.get(n, []):
                        db.add(Period(school_id=school_id, day_of_week=int(d), order=order, label=name, kind="break"))
                        order += 1
        db.flush()
    elif week.get("bell_times"):
        # The week was already set up: last year's bell times go on its
        # periods that don't have a time yet ("Period 1" -> "Period 1 (07:50-08:30)").
        bells = {int(k): str(v) for k, v in (week.get("bell_times") or {}).items()}
        from app.services.timetable_structure import lesson_numbers as _numbers
        existing = db.query(Period).filter(Period.school_id == school_id).all()
        nums = _numbers(existing)
        for p in existing:
            n = nums.get(p.id)
            if n in bells and not re.search(r"\d[:.]\d{2}", p.label or ""):
                p.label = f"{p.label or f'Period {n}'} ({bells[n]})"[:80]
    groups_by_key ={(_norm(g.grade or ""), _norm(g.name)): g for g in s["groups"]}
    group_of_label: dict[str, ClassGroup] = {}

    def section_names(table) -> list[str]:
        if table.get("sections_q"):
            a = _answer(answers, table["sections_q"], ("n:",))
            return [chr(ord("A") + i) for i in range(max(1, min(int(a[2:]), 26)))]
        return list(table.get("sections") or [])

    # The new sections first, all written at once.
    fresh: set[tuple] = set()
    for table in plan.get("tables", []):
        grade = table.get("grade")
        for nm in section_names(table):
            key = (_norm(grade or ""), _norm(nm))
            if key not in groups_by_key:
                g = ClassGroup(school_id=school_id, grade=grade, name=nm[:40])
                db.add(g)
                groups_by_key[key] = g
                fresh.add(key)
                created["sections"].append(f"{grade} {nm}".strip())
    db.flush()

    for table in plan.get("tables", []):
        grade = table.get("grade")
        names = section_names(table)
        sections: list[ClassGroup] = []
        for nm in names:
            key = (_norm(grade or ""), _norm(nm))
            g = groups_by_key[key]
            if key in fresh:
                pass
            elif replace:
                db.query(SubjectRequirement).filter(SubjectRequirement.class_group_id == g.id).delete()
                for k in [k for k in req_index if k[0] == g.id]:
                    req_index.pop(k)
                for b in db.query(ElectiveBlock).filter(ElectiveBlock.class_group_id == g.id).all():
                    db.delete(b)
                db.flush()
            sections.append(g)
        if len(sections) == 1:
            group_of_label[table.get("label") or ""] = sections[0]
        in_order = table.get("shared_q") and _answer(answers, table["shared_q"], ("order", "either")) == "order"
        if table.get("class_teacher"):
            ct = teacher(table["class_teacher"])
            if isinstance(ct, Teacher):
                for g in sections:
                    g.class_teacher_id = ct.id

        def put(g: ClassGroup, sub: Subject, periods: int, who: list):
            """One section's periods of one subject, with its teacher(s)."""
            ts = [x for x in who if isinstance(x, Teacher)]
            if "class_teacher" in who and g.class_teacher_id:
                ct = db.get(Teacher, g.class_teacher_id)
                if ct:
                    ts.append(ct)
            for t in ts:
                qualify(t, sub, grade)
            req = req_index.get((g.id, sub.id))
            if req is None:
                req = SubjectRequirement(class_group_id=g.id, subject_id=sub.id, periods_per_week=periods)
                db.add(req)
                req_index[(g.id, sub.id)] = req
            else:
                req.periods_per_week = periods
            req.preferred_teacher_id = ts[0].id if len(ts) == 1 else None
            req.allowed_teacher_ids = [t.id for t in ts] if len(ts) > 1 else None
            created["requirements"] += 1

        for it in table.get("items", []):
            periods = int(it.get("periods") or 0)
            if periods <= 0:
                continue
            who_all = [teacher(who_for(p, it.get("raw") or "", table.get("label") or "")) for p in it.get("teachers", [])]
            subs = [str(x) for x in it.get("subjects", []) if str(x).strip()]
            if len(subs) == 1 and len(sections) == 1:
                # Two teachers in the room every period (BIO-ROS,BHAG all
                # week): the first teaches, the second is the assistant, as
                # the plan's assistant teacher - not "either of them".
                pair = {tuple(l.get("teachers") or [])
                        for l in ((plan.get("timetable") or {}).get("lessons") or {}).get(table.get("label") or "", [])
                        if l.get("code") == it.get("raw") and not l.get("each")}
                if len(pair) == 1 and len(next(iter(pair))) == 2:
                    lead, helper = (teacher(who_for(p, it.get("raw") or "", table.get("label") or ""))
                                    for p in next(iter(pair)))
                    if isinstance(lead, Teacher) and isinstance(helper, Teacher) and lead.id != helper.id:
                        sub = subject(subs[0])
                        put(sections[0], sub, periods, [lead])
                        req_index[(sections[0].id, sub.id)].assistant_teacher_id = helper.id
                        if not helper.is_assistant_eligible:
                            helper.is_assistant_eligible = True
                        continue
            if len(subs) == 1:
                sub = subject(subs[0])
                for i, g in enumerate(sections):
                    real = [w for w in who_all if w is not None]
                    if in_order and len(real) == len(sections) and len(real) > 1:
                        put(g, sub, periods, [real[i]])
                    else:
                        put(g, sub, periods, real)
                continue
            how = _answer(answers, it.get("q"), ("choice", "separate", "split:", "one", "skip"))
            if how == "skip":
                continue
            if how == "one":
                sub = subject(_one_name(subs))
                for g in sections:
                    put(g, sub, periods, [w for w in who_all if w is not None])
            elif how and how.startswith("split:"):
                a = max(1, min(periods - 1, int(how.split(":")[1])))
                for g in sections:
                    put(g, subject(subs[0]), a, [w for w in who_all if w is not None])
                    put(g, subject(subs[1]), periods - a, [w for w in who_all if w is not None])
            elif how == "separate":
                paired = len(who_all) == len(subs)
                for g in sections:
                    for k, name in enumerate(subs):
                        if paired:
                            who = [who_all[k]] if who_all[k] is not None else []
                        else:
                            who = [w for w in who_all if w is not None]
                        put(g, subject(name), periods, who)
            elif how == "choice":
                paired = len(who_all) == len(subs)
                for g in sections:
                    options = []
                    for k, name in enumerate(subs):
                        sub = subject(name)
                        t = who_all[k] if paired and isinstance(who_all[k], Teacher) else None
                        if t:
                            qualify(t, sub, grade)
                        # A subject that is also a common subject of the
                        # section would be taught twice: the choice wins.
                        drop_req(g.id, sub.id)
                        options.append(ElectiveOption(subject_id=sub.id, preferred_teacher_id=t.id if t else None))
                    db.add(ElectiveBlock(school_id=school_id, class_group_id=g.id,
                                         name=" / ".join(subs)[:60], periods_per_week=periods, options=options))
                    created["blocks"] += 1
    db.flush()
    if plan.get("splits"):
        how = _answer(answers, "splits:all", ("keep", "counts", "share"))
        if how in ("keep", "counts"):
            _split_rules(db, school_id, plan["splits"], how, created, subject, teacher, group_of_label, who_for)
    part = plan.get("timetable") or {}
    if part:
        _commit_timetable_part(db, school_id, plan, part, answers, created, subject, teacher, qualify,
                               group_of_label, who_for, req_index)
    return created


def _split_rules(db, school_id, splits, how, created, subject, teacher, group_of_label, who_for) -> None:
    """Who took which days of a shared subject, kept as rules: "No C.T for
    Grade 4 - A with Deepa on Monday, Tuesday or Friday", or, where the
    teachers shared days or only the numbers are kept, "Subha teaches C.T in
    Grade 4 - A exactly 3 periods a week"."""
    from app.models.school import Constraint
    from app.services.constraint_ir import rule_from_dict, rule_to_dict
    from app.services.constraint_ir_english import render
    from app.services.solver import _class_group_label

    days_open = sorted({p.day_of_week for p in db.query(Period).filter(Period.school_id == school_id)
                        if not p.is_break})
    have = [c.parameters for c in db.query(Constraint).filter(Constraint.school_id == school_id,
                                                              Constraint.type == "ir")]
    created.setdefault("rules", 0)
    # Kept off the same days in the same section for several subjects (C.T
    # and H.W): one rule naming them all.
    day_bans: dict[tuple, dict] = {}
    rules: list[dict] = []
    for sp in splits:
        g = group_of_label.get(sp.get("label") or "")
        if g is None:
            continue
        sub = subject(str(sp.get("subject") or ""))
        people = []
        for t in sp.get("teachers") or []:
            who = teacher(who_for(str(t.get("name") or ""), sp.get("raw") or "", sp.get("label") or ""))
            if isinstance(who, Teacher):
                people.append((who, int(t.get("periods") or 0), [int(d) for d in t.get("days") or []]))
        if len({w.id for w, _, _ in people}) < 2:
            continue   # one of them taken off the list, or left without a teacher: nothing to keep apart
        for who, n, days in people:
            sel = {"teachers": [who.name], "subjects": [sub.name], "class_groups": [_class_group_label(g)]}
            if how == "keep" and sp.get("by_days"):
                other = [d for d in days_open if d not in days]
                if not other:
                    continue
                key = (g.id, who.id, tuple(other))
                if key in day_bans:
                    if sub.name not in day_bans[key]["selector"]["subjects"]:
                        day_bans[key]["selector"]["subjects"].append(sub.name)
                    continue
                data = {"form": "count", "scope": [], "selector": {**sel, "days": other}, "relation": "==",
                        "value": 0, "strength": "required"}
                day_bans[key] = data
            else:
                data = {"form": "count", "scope": [], "selector": sel, "relation": "==", "value": n,
                        "strength": "required"}
            rules.append(data)
    for data in rules:
        rule = rule_from_dict(data)
        params = rule_to_dict(rule)
        if params in have:
            continue
        have.append(params)
        db.add(Constraint(school_id=school_id, type="ir", parameters=params, is_hard=True, weight=1,
                          description=render(rule), source_text="From last year's timetable", parsed_by="import"))
        created["rules"] += 1
    db.flush()


def _commit_timetable_part(db, school_id, plan, part, answers, created, subject, teacher, qualify,
                           group_of_label, who_for=lambda n, c, lab: n, req_index=None) -> None:
    """Blocks, fixed periods and the timetable as it was, as answered."""
    from app.models.school import School, Timetable, TimetableEntry
    from app.services.timetable_structure import lesson_numbers
    from app.services.versions import next_version_number

    def group_list(labels):
        return [group_of_label[lab] for lab in labels if lab in group_of_label]

    as_blocks = bool(part.get("blocks")) and _answer(answers, "blocks:all", ("yes", "no")) == "yes"
    made: list[tuple[dict, ElectiveBlock]] = []
    for b in part.get("blocks") or []:
        groups = group_list(b.get("labels") or [])
        if not groups:
            continue
        here = as_blocks
        if b.get("generic"):
            what = _answer(answers, f"what:{b['id']}", ("text:", "later", "one"))
            if what == "later":
                continue
            if what.startswith("text:"):
                # The subjects the school typed: a choice block, whatever was
                # answered about the other blocks.
                subs = _typed_subjects(what)
                b = {**b, "options": [{"subject": x, "teacher": ""} for x in subs],
                     "name": f"{groups[0].grade or ''} {' / '.join(subs)}".strip()[:60]}
                here = True
        periods = max(1, int(b.get("periods") or 1))
        if not here:
            # Ordinary subjects of each section instead.
            subs = list(dict.fromkeys(o["subject"] for o in b["options"]))
            who = [teacher(o["teacher"]) for o in b["options"] if o.get("teacher")]
            sub = subject(_one_name(subs))
            for g in groups:
                ts = [w for w in who if isinstance(w, Teacher)]
                for t in ts:
                    qualify(t, sub, g.grade)
                req = req_index.get((g.id, sub.id)) if req_index is not None else (
                    db.query(SubjectRequirement)
                    .filter(SubjectRequirement.class_group_id == g.id, SubjectRequirement.subject_id == sub.id).first())
                if req is None:
                    req = SubjectRequirement(class_group_id=g.id, subject_id=sub.id, periods_per_week=periods,
                                             preferred_teacher_id=ts[0].id if len(ts) == 1 else None,
                                             allowed_teacher_ids=[t.id for t in ts] if len(ts) > 1 else None)
                    db.add(req)
                    if req_index is not None:
                        req_index[(g.id, sub.id)] = req
                    created["requirements"] += 1
            continue
        options = []
        same = defaultdict(int)
        for o in b["options"]:
            same[o["subject"]] += 1
        seen = defaultdict(int)
        for o in b["options"]:
            sub = subject(o["subject"])
            t = teacher(o["teacher"]) if o.get("teacher") else None
            t = t if isinstance(t, Teacher) else None
            if t:
                for g in groups:
                    qualify(t, sub, g.grade)
            # A group two teachers took turns at shares its periods between them.
            shared = [w for w in (teacher(x) for x in o.get("teachers") or []) if isinstance(w, Teacher)]
            for w in shared:
                for g in groups:
                    qualify(w, sub, g.grade)
            seen[o["subject"]] += 1
            label = (o.get("teacher") or f"Group {seen[o['subject']]}") if same[o["subject"]] > 1 else None
            # A section's own periods of the same subject (PE twice a week
            # for everyone, and PE as an elective too) were counted outside
            # the block's periods (timetable_reader._plain_items), so both stay.
            members = [group_of_label[lab].id for lab in o.get("sections") or [] if lab in group_of_label]
            options.append(ElectiveOption(subject_id=sub.id, preferred_teacher_id=t.id if t else None,
                                          allowed_teacher_ids=[w.id for w in shared] if len(shared) > 1 else None,
                                          label=label[:60] if label else None,
                                          # Only some sections' students in this group (Beaula's Tamil: 7 A, 7 D).
                                          class_group_ids=members if members and len(members) < len(groups) else None))
        block = ElectiveBlock(school_id=school_id, class_group_id=groups[0].id, name=b["name"][:60],
                              periods_per_week=periods, options=options)
        block.linked_sections = groups[1:]
        db.add(block)
        db.flush()
        made.append((b, block))
        created["blocks"] += 1

    keep_fixed = _answer(answers, "fixed:all", ("yes", "no", "pick:")) if part.get("fixed") else "no"
    if keep_fixed != "no":
        if keep_fixed == "yes":
            chosen = list(part["fixed"])
        else:
            try:
                picked = {int(x) for x in keep_fixed[5:].split(",") if x.strip()}
            except ValueError:
                raise PlanError("Tick the fixed periods to keep again.") from None
            chosen = [f for i, f in enumerate(part["fixed"]) if i in picked]
        school = db.get(School, school_id)
        rules = list(school.fixed_periods or [])
        taken = {(g, d, r["period"]) for r in rules for g in r.get("grades") or [] for d in (r.get("days") or range(7))}
        for f in chosen:
            grades = [g for g in f.get("grades") or [] if
                      not any((g, d, f["period"]) in taken for d in (f.get("days") or range(7)))]
            if not grades:
                continue
            rules.append({"subject_id": subject(f["subject"]).id, "grades": grades, "period": int(f["period"]),
                          "days": f.get("days")})
            for g in grades:
                for d in f.get("days") or range(7):
                    taken.add((g, d, f["period"]))
            created.setdefault("fixed", 0)
            created["fixed"] += 1
        school.fixed_periods = rules or None

    if part.get("grade_days") and _answer(answers, "shorter:all", ("yes", "no")) == "yes":
        school = db.get(School, school_id)
        limits = list(school.grade_day_limits or [])
        limited = {g for x in limits for g in x.get("grades") or []}
        for g in part["grade_days"]:
            grades = [x for x in g.get("grades") or [] if x not in limited]
            if not grades:
                continue
            limits.append({"grades": grades, "periods_per_day": int(g["periods_per_day"]),
                           **({"by_day": {str(k): int(v) for k, v in g["by_day"].items()}} if g.get("by_day") else {})})
            limited.update(grades)
            created["shorter"] = created.get("shorter", 0) + len(grades)
        school.grade_day_limits = limits or None

    if part.get("lessons") and _answer(answers, "asis", ("yes", "no")) == "yes":
        periods = db.query(Period).filter(Period.school_id == school_id).all()
        numbers = lesson_numbers(periods)
        slot = {(p.day_of_week, numbers[p.id]): p.id for p in periods if p.id in numbers}
        in_block = {}
        for b, block in made:
            for lab in b.get("labels") or []:
                for d, p in b.get("slots") or []:
                    in_block[(lab, d, p)] = block
        tt = Timetable(school_id=school_id, status="draft", solver_status="manual",  # not solved: as it was
                       version_number=next_version_number(db, school_id), name="Last year's, as it was")
        db.add(tt)
        db.flush()
        placed = missed = 0
        entry_rows: list[dict] = []
        for lab, lessons in part["lessons"].items():
            g = group_of_label.get(lab)
            if g is None:
                continue
            for l in lessons:
                pid = slot.get((int(l["day"]), int(l["period"])))
                if pid is None:
                    missed += 1
                    continue
                block = in_block.get((lab, int(l["day"]), int(l["period"])))
                if block is not None:
                    # Who took each group that period, as the file says (a
                    # shared group: whichever of its teachers it was).
                    took = {}
                    for nm, tn in zip(l.get("each") or l.get("subjects") or [], l.get("teachers") or []):
                        w = teacher(who_for(tn, l.get("code") or "", lab))
                        if isinstance(w, Teacher):
                            took.setdefault(subject(nm).id, []).append(w.id)
                    for opt in block.options:
                        if opt.class_group_ids and g.id not in opt.class_group_ids:
                            continue
                        mine = [x for x in took.get(opt.subject_id, [])
                                if x == opt.preferred_teacher_id or x in (opt.allowed_teacher_ids or [])]
                        if mine:
                            entry_rows.append(dict(timetable_id=tt.id, class_group_id=g.id, subject_id=opt.subject_id,
                                                   teacher_id=mine[0], period_id=pid, elective_block_id=block.id,
                                                   elective_option_id=opt.id, assistant_teacher_id=None))
                            continue
                        entry_rows.append(dict(timetable_id=tt.id, class_group_id=g.id, subject_id=opt.subject_id,
                                               teacher_id=opt.preferred_teacher_id, period_id=pid,
                                               elective_block_id=block.id, elective_option_id=opt.id,
                                               assistant_teacher_id=None))
                    placed += 1
                    continue
                names = l.get("subjects") or []
                if not names:
                    continue
                sub = subject(names[0] if len(names) == 1 else _one_name(names))
                who = [teacher(who_for(t, l.get("code") or "", lab)) for t in l.get("teachers") or []]
                if "class_teacher" in who and g.class_teacher_id:
                    who = [db.get(Teacher, g.class_teacher_id)]
                real = [w for w in who if isinstance(w, Teacher)]
                t = real[0] if real else None
                # Two teachers in the room (BIO-ROS,BHAG): the second as the assistant.
                helper = real[1] if len(names) == 1 and len(real) == 2 and real[1].id != real[0].id else None
                entry_rows.append(dict(timetable_id=tt.id, class_group_id=g.id, subject_id=sub.id,
                                       teacher_id=t.id if t else None, period_id=pid,
                                       assistant_teacher_id=helper.id if helper else None))
                placed += 1
        db.flush()
        if entry_rows:
            # Every lesson in one statement, not a round trip each.
            from sqlalchemy import insert as _insert
            db.execute(_insert(TimetableEntry), entry_rows)
        created["kept_as_version"] = {"version": tt.version_number, "lessons": placed, "not_placed": missed}
