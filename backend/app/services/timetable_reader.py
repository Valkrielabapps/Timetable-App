"""
Last year's timetable, read whatever way it was drawn.

Schools print the same week in many shapes:

  a grid per section, days down the side and periods across, with a bell-time
  row, break columns (sometimes spelt one letter per row: L / U / N / C / H)
  and the class teacher on a line above (Aditya Birla, BBPS, Keren);
  the same turned round, periods or clock times down and days across, breaks
  as whole rows (the KVS model timetable);
  every section on one sheet, a row each, the day merged over its periods
  (a coordinator's master sheet);
  a grid per teacher with the class in each cell, "VII B", "VI A/SCI", or
  "XI A+B+C" for a group taught together (KV Tezpur);
  and in the cells: "ENG", "ENG-SARA", "Maths (Mrs. Rao)", "Maths" over
  "K. Rao", or a legend code "VI L1" spelt out under the grid.

find_grids() finds every such grid on every sheet and turns it into one
shape - a week of cells per section (a teacher's grid is turned round into
its sections' weeks). read_timetable() then reads that into what the school
needs: each section's plan with its teachers (smart_import._timetables_from
does the name matching), every lesson where it was (to keep the timetable
as it is), the week with its bell times and breaks, the blocks (a language
or elective taught to a whole grade at once), the fixed periods (the class
teacher's period last thing every day), and anything that doesn't add up -
a teacher in two rooms at once, or a teacher's own sheet saying something
the class sheet doesn't.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict

_DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9, "x": 10,
          "xi": 11, "xii": 12}
_GRADE = r"(XII|XI|X|IX|VIII|VII|VI|V|IV|III|II|I|1[0-2]|[1-9])"
_TIME = re.compile(r"(\d{1,2})\s*[:.]\s*(\d{2})\s*(?:a\.?m\.?|p\.?m\.?)?\s*(?:-|–|—|to)\s*"
                   r"(\d{1,2})\s*[:.]\s*(\d{2})", re.I)
_BREAK = re.compile(r"\b(short\s*break|long\s*break|break|lunch|recess|interval|snacks?|tiffin)\b", re.I)
_BREAK_WORDS = ("break", "lunch", "recess", "interval", "snack", "snacks", "tiffin", "shortbreak", "longbreak")
# A teacher's grid: "VII B", "VI A/SCI", "XI A+B+C", "IX-C (MATHS)".
_TG_CELL = re.compile(rf"^\s*(?:class\s*|std\.?\s*|grade\s*)?{_GRADE}\s*[-–]?\s*([A-H](?:\s*[+,&]\s*[A-H])*)"
                      r"\s*(?:[/(:-]\s*([^()]+?)\s*\)?)?\s*$", re.I)
# "(VI L1- TAM/HIN/SKT)": a code in the cells, spelt out under the grid.
_LEGEND = re.compile(rf"\(?\s*((?:{_GRADE}\s*)?[A-Z]{{1,3}}\s*\d{{1,2}})\s*[-–:=]\s*"
                     r"([A-Za-z][A-Za-z .&]*(?:\s*/\s*[A-Za-z][A-Za-z .&]*)+)\s*\)?")
_POST = re.compile(r"\b(?:PRT|TGT|PGT|PET|PTI|LIB(?:RARIAN)?|HM|VP)\b\s*[:(\-]?\s*([A-Za-z][A-Za-z .&]*?)\s*\d*\s*\)?\s*$",
                   re.I)
_LAB_NOTE = re.compile(r"(?:lab|labs|practical|prac|pract|theory|th|pr)\.?", re.I)
_SCHEDULE = re.compile(r"\bteaching\s+schedule\b", re.I)
_CLASS_TEACHER = re.compile(r"(?:class\s*teacher|teacher'?s?\s*name|tr'?s\s*name|c\.?\s*t\.?)\s*[-–:]*\s*(.+)$", re.I)


# ------------------------------------------------------------ small readers

# "Day 1" ... "Day 6": a cycle of numbered days, read as Monday onwards.
_CYCLE = re.compile(r"^\s*day\s*[-.]?\s*\d\s*$", re.I)


def day_of(text) -> int | None:
    """"Monday", "MON", "Tues", "Th", "Frid", "Day 2" -> 0..6."""
    t = str(text or "").strip().lower()
    m = re.fullmatch(r"day\s*[-.]?\s*(\d)", t)
    if m and 1 <= int(m.group(1)) <= 7:
        return int(m.group(1)) - 1
    letters = re.sub(r"[^a-z]", "", t)
    if not 2 <= len(letters) <= 9:
        return None
    hits = [i for i, d in enumerate(_DAYS) if d.startswith(letters)]
    return hits[0] if len(hits) == 1 else None


def period_no(text) -> int | None:
    """"3", "3.0", "III", "P3", "PERIOD III", "3rd", "Period 3" -> 3."""
    t = str(text or "").strip().lower()
    if re.fullmatch(r"\d{1,2}\.0", t):
        t = t[:-2]
    t = re.sub(r"^(?:period|prd|pd)\s*[-:.]?\s*", "", t)
    t = re.sub(r"\s*(?:period|prd|pd)\.?$", "", t)
    t = re.sub(r"^p\s*[-.]?\s*(?=\d)", "", t)
    m = re.fullmatch(r"(\d{1,2})\s*(?:st|nd|rd|th)?", t)
    if m:
        n = int(m.group(1))
        return n if 1 <= n <= 12 else None
    return _ROMAN.get(t.strip(" ."))


def time_of(text) -> str | None:
    """"8:40-9:20", "8.40 to 9.20", "08:40 AM - 09:20 AM" -> "8:40-9:20"."""
    m = _TIME.search(str(text or ""))
    if not m:
        return None
    return f"{int(m.group(1))}:{m.group(2)}-{int(m.group(3))}:{m.group(4)}"


def break_name(text) -> str | None:
    m = _BREAK.search(str(text or ""))
    return re.sub(r"\s+", " ", m.group(1)).title() if m else None


# Sections past H ("X K"), leaving out I, V and X, which are Roman numerals.
_WIDE_SECTION = re.compile(rf"(?<![\w.'’]){_GRADE}\s*[-–]?\s*([A-HJ-UWYZ])\b")
# The years before Class 1, however they're written: LKG, L.K.G, UKG, KG,
# Pre-KG, Nursery, PP1, PP2, Prep, Play Group.
_EARLY = re.compile(r"\b(L\.?\s?K\.?\s?G|U\.?\s?K\.?\s?G|PRE[\s-]?K\.?G|K\.?G|NURSERY|PP\s?-?\s?[12]|PREP|"
                    r"PLAY\s?GROUP)\.?(?![A-Za-z])", re.I)
_EARLY_NAMES = {"lkg": "LKG", "ukg": "UKG", "prekg": "Pre-KG", "kg": "KG", "nursery": "Nursery", "pp1": "PP1",
                "pp2": "PP2", "prep": "Prep", "playgroup": "Play Group"}
# A section named by a word: "VI Rose", "Class 6 Lotus", "XI Science", "XI-Commerce".
# The numeral stands alone ("MR.IMRAN" and "IYER" are names, not Class I) and
# a space or dash parts it from the word.
_WORD_SECTION = re.compile(rf"(\b(?:class|grade|std\.?|standard)\s*[-–:]?\s*)?(?<![\w.'’]){_GRADE}"
                           r"(?:\s+|\s*[-–]\s*|\s*\(\s*)([A-Z][A-Za-z]{2,14})\b\)?")
_EARLY_SECTION = re.compile(r"\s*[-–]?\s*(?:([A-Z])\b|\(?([A-Z][A-Za-z]{2,14})\b\)?)")
_STREAM_WORDS = {"science", "sci", "commerce", "comm", "com", "humanities", "hum", "arts", "art", "bio", "biology",
                 "maths", "math", "pcm", "pcb", "cs", "neet", "jee", "cuet", "iit", "foundation", "vocational"}
_NOT_SECTION = {"period", "periods", "class", "classes", "teacher", "teachers", "name", "names", "day", "days",
                "time", "table", "timetable", "std", "standard", "section", "sections", "sec", "and", "the",
                "floor", "block", "room", "wing", "term", "week", "weekly", "total", "subject", "subjects",
                "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "mon", "tue",
                "tues", "wed", "thu", "thur", "thurs", "fri", "sat", "sun", "to", "upto", "only", "all", "with",
                "boys", "girls", "free", "break", "lunch", "recess", "interval", "assembly", "timings", "time"}


def _word_ok(word: str, keyword: bool, text: str) -> bool:
    from app.services.smart_import import _subjectish

    w = word.lower()
    if w in _STREAM_WORDS:
        return True
    if w in _NOT_SECTION or w in _DAYS or _subjectish(word):
        return False
    # A name like Rose or Lotus: only where the line is a class's heading,
    # not any sentence that happens to have a numeral and a word in it.
    return keyword or len((text or "").strip()) <= 30


def _section_match(text: str) -> tuple[str, str, int, int] | None:
    """(grade, section, start, end) of the last section a line names."""
    from app.services.smart_import import _SECTION_OF

    t = text or ""
    found = list(_SECTION_OF.finditer(t)) or list(_WIDE_SECTION.finditer(t))
    if found:
        m = found[-1]
        return m.group(1).upper(), m.group(2).upper(), m.start(), m.end()
    for m in reversed(list(_EARLY.finditer(t))):
        grade = _EARLY_NAMES.get(re.sub(r"[^a-z0-9]", "", m.group(1).lower()))
        if not grade:
            continue
        after = _EARLY_SECTION.match(t, m.end())
        if after and after.group(1):
            return grade, after.group(1).upper(), m.start(), after.end()
        if after and after.group(2) and _word_ok(after.group(2), True, t):
            return grade, after.group(2).title(), m.start(), after.end()
        return grade, "A", m.start(), m.end()
    heading = bool(_CLASS_TEACHER.search(t))
    for m in reversed(list(_WORD_SECTION.finditer(t))):
        if _word_ok(m.group(3), bool(m.group(1)) or heading, t):
            return m.group(2).upper(), m.group(3) if not m.group(3).isupper() else m.group(3).title(), \
                m.start(2), m.end()
    m = re.search(rf"\b(?:class|grade|std\.?|standard)\s*[-–:]?\s*{_GRADE}\b(?!\s*[-–]?\s*\d)", t, re.I)
    if m:
        return m.group(1).upper(), "A", m.start(), m.end()
    return None


def section_of(text: str) -> tuple[str, str] | None:
    """The last section named in a line: "VII A", "7-A", "Class 7 A", "Grade
    7 - A", "Std VII A", "CLASS – VII - A", "X K"; the years before Class 1
    ("LKG A", "UKG", "Nursery"); a section named by a word ("VI Rose", "XI
    Science"). A class with no letter ("Class 7", "UKG") is section A."""
    m = _section_match(text)
    return (m[0], m[1]) if m else None


def strip_section(text: str) -> str:
    """The line without the section it names ("MRS.SUBHA  VI Rose" -> "MRS.SUBHA")."""
    for _ in range(3):
        m = _section_match(text)
        if not m:
            break
        text = text[:m[2]] + " " + text[m[3]:]
    return text


def grade_number(token: str) -> int | None:
    t = (token or "").strip().lower()
    if t.isdigit():
        return int(t)
    return _ROMAN.get(t)


def _cell(row: list[str], c: int) -> str:
    return row[c].strip() if c < len(row) and row[c] else ""


def _merged(rows: list[list[str]], j: int, c: int, grid_rows, grid_cols) -> str:
    """The text of the merged cell covering an empty cell of a grid - a
    double period merged over periods 5 and 6 - when that merged cell starts
    inside the same grid (rows `grid_rows`, columns `grid_cols`); else ""."""
    v = rows[j][c] if j < len(rows) and c < len(rows[j]) else ""
    text = getattr(v, "text", "")
    if not text:
        return ""
    return text if (j - v.dr) in grid_rows and (c - v.dc) in grid_cols else ""


def _legend(rows: list[list[str]]) -> dict[str, str]:
    """{code key: "TAM/HIN/SKT"} from legend lines anywhere on the sheet."""
    from app.services.smart_import import _ck

    out = {}
    for r in rows:
        for v in r:
            if not v or "/" not in v:
                continue
            for m in _LEGEND.finditer(v):
                out[_ck(m.group(1))] = re.sub(r"\s*/\s*", "/", m.group(m.lastindex).strip())
    return out


# ------------------------------------------------------------ finding grids

def _period_header(row: list[str]) -> dict[int, int] | None:
    """{column: period} for a header row of period numbers (or of times
    alone), increasing left to right; None if it isn't one."""
    nums = {c: period_no(v) for c, v in enumerate(row) if c and v}
    nums = {c: n for c, n in nums.items() if n}
    if len(nums) >= 3:
        vals = [nums[c] for c in sorted(nums)]
        if all(b > a for a, b in zip(vals, vals[1:])):
            return nums
    times = [c for c, v in enumerate(row) if c and time_of(v)]
    if len(times) >= 3:
        return {c: i for i, c in enumerate(times, start=1)}
    return None


def _day_header(row: list[str]) -> dict[int, int] | None:
    days = {c: day_of(v) for c, v in enumerate(row) if c and v}
    days = {c: d for c, d in days.items() if d is not None}
    return days if len(set(days.values())) >= 3 else None


def _blank(row: list[str]) -> bool:
    return not any(v.strip() for v in row if v)


def _title_rows(rows, start, end) -> list[list[str]]:
    """The rows above a grid, each as its own non-empty cells (a heading
    cell and the school's name in the far corner stay apart)."""
    return [[v.strip() for v in r if v and v.strip()] for r in rows[start:end] if not _blank(r)]


def _title_lines(rows, start, end) -> list[str]:
    return [" ".join(v.strip() for v in r if v and v.strip()) for r in rows[start:end] if not _blank(r)]


def _days_down(rows, h, cols) -> dict | None:
    """A grid with period numbers across row h and days down its first column."""
    label = min(cols) - 1
    first, last = min(cols), max(cols)
    bells: dict[int, str] = {}
    header_times = {c: time_of(_cell(rows[h], c)) for c in cols}
    if all(header_times.values()):
        bells = {cols[c]: t for c, t in header_times.items()}
    j = h + 1
    for k in (h - 1, h + 1):
        if 0 <= k < len(rows):
            ts = {c: time_of(_cell(rows[k], c)) for c in cols}
            if sum(1 for t in ts.values() if t) >= 3:
                bells = bells or {cols[c]: t for c, t in ts.items() if t}
                if k == h + 1:
                    j = h + 2
    cells: dict[tuple[int, int], str] = {}
    days: set[int] = set()
    day_rows = []
    day_js: set[int] = set()
    while j < len(rows):
        row = rows[j]
        if _blank(row):
            if day_rows:
                break
            j += 1
            continue
        d = day_of(_cell(row, label))
        if d is None:
            break
        days.add(d)
        day_rows.append(row)
        day_js.add(j)
        for c, n in cols.items():
            v = _cell(row, c) or _merged(rows, j, c, day_js, cols)
            if v:
                cells[(d, n)] = v
        j += 1
    if len(day_rows) < 2 or len(cells) < 4:
        return None
    # Break columns: any column inside the grid that isn't a period.
    width = max(len(r) for r in day_rows + [rows[h]])
    breaks = []
    for c in range(first, max(last + 2, width)):
        if c in cols:
            continue
        vals = [_cell(r, c) for r in day_rows]
        head = _cell(rows[h], c)
        name = break_name(head) or next((break_name(v) for v in vals if v), None)
        if not name and vals and all(len(v) <= 1 for v in vals) and any(vals):
            joined = "".join(vals).lower()
            name = next((w.title() for w in _BREAK_WORDS if joined.startswith(w) or w.startswith(joined)), None)
        if name:
            before = [n for cc, n in cols.items() if cc < c]
            if before:
                breaks.append({"after": max(before), "name": name})
    return {"cells": cells, "days": days, "bells": bells, "breaks": breaks, "end": j,
            "corner": _cell(rows[h], label), "cycle": all(_CYCLE.match(_cell(r, label)) for r in day_rows)}


def _days_across(rows, h, days_at) -> dict | None:
    """Periods (or times) down the side, days across row h, breaks as rows."""
    label = min(days_at) - 1
    cells: dict[tuple[int, int], str] = {}
    bells: dict[int, str] = {}
    breaks = []
    n = 0
    j = h + 1
    period_js: set[int] = set()
    while j < len(rows):
        row = rows[j]
        if _blank(row):
            if n:
                break
            j += 1
            continue
        head = _cell(row, label)
        vals = [_cell(row, c) for c in days_at]
        filled = [v for v in vals if v]
        bname = break_name(head) if head and not filled else None
        if not bname and not head and filled and len(set(v.lower() for v in filled)) == 1:
            bname = break_name(filled[0])
        if bname:
            if n:
                breaks.append({"after": n, "name": bname})
            j += 1
            continue
        p = period_no(head)
        t = time_of(head)
        if p is None and t is None:
            if day_of(head) is not None or n:
                break
            j += 1
            continue
        n = p if p else n + 1
        if t:
            bells[n] = t
        period_js.add(j)
        for c, d in days_at.items():
            v = _cell(row, c) or _merged(rows, j, c, period_js, days_at)
            if v:
                cells[(d, n)] = v
        j += 1
    if n < 3 or len(cells) < 4:
        return None
    return {"cells": cells, "days": set(days_at.values()), "bells": bells, "breaks": breaks, "end": j,
            "corner": _cell(rows[h], label), "cycle": all(_CYCLE.match(_cell(rows[h], c)) for c in days_at)}


def _runs(nums: dict[int, int]) -> list[list[int]]:
    """The period columns in runs, a new run each time the numbers start
    again: 1-8 | 1-8 | 1-8 for three days side by side."""
    runs: list[list[int]] = []
    for c in sorted(nums):
        if not runs or nums[c] <= nums[runs[-1][-1]]:
            runs.append([])
        runs[-1].append(c)
    return runs


def _master(rows, h, days_at) -> list[dict] | None:
    """Every section a row: the day across row h (merged over its periods),
    period numbers under it, the section first in each row."""
    nums = {c: period_no(v) for c, v in enumerate(rows[h + 1]) if v}
    nums = {c: p for c, p in nums.items() if p}
    if len(nums) < 3 or len(nums) <= len(days_at):
        return None
    label = min(min(days_at), min(nums)) - 1
    col_at: dict[int, tuple[int, int]] = {}
    # Each run of periods is the next day across - wherever over it the day
    # is written (a scan read out may put a merged "MONDAY" over its middle).
    runs = _runs(nums)
    days = [days_at[c] for c in sorted(days_at)]
    if len(runs) == len(days) > 1:
        col_at = {c: (d, nums[c]) for run, d in zip(runs, days) for c in run}
    else:
        day = None
        for c in range(min(nums), max(nums) + 1):
            d = day_of(_cell(rows[h], c))
            if d is not None:
                day = d
            if c in nums and day is not None:
                col_at[c] = (day, nums[c])
    return _master_rows(rows, h + 2, col_at, label)


def _days_in_title(lines: list[str]) -> list[int]:
    """The days a page's title names, in order: "GENERAL TIME TABLE ·
    Monday / Tuesday / Wednesday · Page 1 of 2" -> [0, 1, 2]."""
    for ln in reversed(lines):
        days = [day_of(w) for w in re.findall(r"[A-Za-z]+", ln)]
        days = [d for d in days if d is not None]
        if len(days) >= 2 and len(set(days)) == len(days):
            return days
    return []


def _master_no_day_row(rows, h, title_lines) -> list[dict] | None:
    """A master sheet whose day row is missing (left out when a scan was read
    out, or never printed): period numbers 1-8 | 1-8 | 1-8 across row h, the
    days named in the title above."""
    nums = {c: period_no(v) for c, v in enumerate(rows[h]) if c and v}
    nums = {c: p for c, p in nums.items() if p}
    runs = _runs(nums)
    days = _days_in_title(title_lines)
    if len(runs) < 2 or len(runs) != len(days) or any(len(r) < 3 for r in runs):
        return None
    col_at = {c: (d, nums[c]) for run, d in zip(runs, days) for c in run}
    return _master_rows(rows, h + 1, col_at, min(nums) - 1)


def _master_rows(rows, j, col_at, label) -> list[dict] | None:
    """The rows of a master sheet from row j: a section (or a teacher) a row."""
    if not col_at:
        return None
    out = []
    while j < len(rows):
        row = rows[j]
        if _blank(row):
            if out:
                break
            j += 1
            continue
        sec = _cell(row, label)
        cells = {col_at[c]: (_cell(row, c) or _merged(rows, j, c, {j}, col_at)) for c in col_at}
        cells = {k: v for k, v in cells.items() if v}
        # A teacher a row (a staff timetable): the name and subject left of
        # the periods, the class in each cell ("VII-B", "XI-B (Lab)"). Read
        # as that teacher's grid; one with no periods this year is passed.
        who = _row_teacher(row, min(col_at))
        if who and (cells or any(g.get("staff_row") for g in out)):
            hits = sum(1 for v in cells.values() if _TG_CELL.match(v))
            if hits >= 0.6 * len(cells):
                if cells:
                    out.append({"cells": cells, "days": {d for d, _ in cells}, "bells": {}, "breaks": [],
                                "end": j + 1, "corner": "", "title": [who[0]], "subject": who[1],
                                "staff_row": True})
                j += 1
                continue
        if not section_of(sec) or len(cells) < 4:
            if out:
                break
            j += 1
            continue
        out.append({"cells": cells, "days": {d for d, _ in cells}, "bells": {}, "breaks": [], "end": j + 1,
                    "corner": "", "title": [sec]})
        j += 1
    return out or None


def _row_teacher(row: list[str], first: int) -> tuple[str, str] | None:
    """(name, subject) from the cells left of a staff timetable's periods:
    "1 | Mrs. Pooja Fernandes | Accountancy". None if no name is there."""
    left = [_cell(row, c) for c in range(first)]
    left = [v for v in left if v and re.search(r"[A-Za-z]{2}", v) and not re.fullmatch(r"[\d.\s]+", v)]
    if not left or section_of(left[0]) or day_of(left[0]) is not None:
        return None
    return left[0], (left[1] if len(left) > 1 else "")


def find_grids(sheets: list[tuple[str, list[list[str]]]]) -> list[dict]:
    """Every week drawn on every sheet, as
    {"title": [lines above it], "sheet", "cells": {(day, period): text},
     "days", "bells": {period: "8:40-9:20"}, "breaks": [{"after", "name"}],
     "legend": {code key: options}}."""
    grids = []
    # A day a table (Rudravani's day-wise timetable): each class's periods
    # gathered from every day's table into one week, in order of appearance.
    by_day: dict[str, dict] = {}
    for title, rows in sheets:
        rows = [[(v if hasattr(v, "dr") else "" if v is None else str(v)) for v in r] for r in rows]
        legend = _legend(rows)
        last_end = 0
        i = 0
        while i < len(rows):
            row = rows[i]
            found = None
            days_at = _day_header(row)
            if days_at and i + 1 < len(rows):
                masters = _master(rows, i, days_at)
                if masters:
                    above = _title_lines(rows, last_end, i)
                    above_rows = _title_rows(rows, last_end, i)
                    for g in masters:
                        g.update(title=above + g["title"], title_rows=above_rows + [g["title"]], sheet=title, legend=legend)
                        grids.append(g)
                    last_end = i = masters[-1]["end"]
                    continue
                found = _days_across(rows, i, days_at)
            if found is None and not days_at:
                masters = _master_no_day_row(rows, i, _title_lines(rows, last_end, i))
                if masters:
                    above = _title_lines(rows, last_end, i)
                    above_rows = _title_rows(rows, last_end, i)
                    for g in masters:
                        g.update(title=above + g["title"], title_rows=above_rows + [g["title"]], sheet=title, legend=legend)
                        grids.append(g)
                    last_end = i = masters[-1]["end"]
                    continue
                cols = _period_header(row)
                if cols:
                    found = _days_down(rows, i, cols)
                    if found is None:
                        day = next((day_of(ln) for ln in reversed(_title_lines(rows, last_end, i))
                                    if day_of(ln) is not None), day_of(title))
                        classes = _classes_down(rows, i, cols, day) if day is not None else None
                        if classes:
                            end, weeks = classes
                            for label, cells in weeks:
                                g = by_day.setdefault(label, {
                                    "cells": {}, "days": set(), "bells": {}, "breaks": [], "end": end, "corner": "",
                                    "title": [label], "title_rows": [[label]], "sheet": title, "legend": legend})
                                g["cells"].update(cells)
                                g["days"].add(day)
                            last_end = i = end
                            continue
            if found:
                found.update(title=_title_lines(rows, last_end, i) + ([found["corner"]] if found["corner"] else []),
                             title_rows=_title_rows(rows, last_end, i),
                             sheet=title, legend=legend)
                grids.append(found)
                last_end = i = found["end"]
                continue
            i += 1
    return grids + list(by_day.values())


def _classes_down(rows, h, cols, day) -> tuple[int, list[tuple[str, dict]]] | None:
    """One day's table: period numbers across row h, a class a row down the
    first column ("VI-A | GK-ST | HIN-GT ..."). (end, [(class, {(day, period):
    text})]), or None if fewer than two rows are classes."""
    label = min(cols) - 1
    out = []
    j = h + 1
    while j < len(rows):
        row = rows[j]
        if _blank(row):
            if out:
                break
            j += 1
            continue
        sec = _cell(row, label)
        if not section_of(sec):
            break
        cells = {(day, n): (_cell(row, c) or _merged(rows, j, c, {j}, cols)) for c, n in cols.items()}
        out.append((sec, {k: v for k, v in cells.items() if v}))
        j += 1
    return (j, out) if len(out) >= 2 and sum(len(c) for _, c in out) >= 4 else None


# ------------------------------------------------------- what each grid is

def _is_teacher_grid(g: dict) -> bool:
    vals = [v for v in g["cells"].values() if v]
    hits = sum(1 for v in vals if _TG_CELL.match(v))
    return bool(vals) and hits >= 0.6 * len(vals)


def _class_teacher(lines: list[str], rows: list[list[str]] | None = None) -> str:
    """From the lines above a grid. Where one cell holds the whole "Class
    teacher: X" and the line runs on into the next cell (the school's name in
    the far corner), the cell's name is the one."""
    name = _class_teacher_in(lines)
    for r in rows or []:
        for c in r:
            if _CLASS_TEACHER.search(c):
                own = _class_teacher_in([c])
                if own and (not name or (name != own and name.startswith(own))):
                    return own
    return name


def _class_teacher_gender(lines: list[str]) -> str | None:
    """"f" for "Class Teacher : Mrs. Bindu Shetty", "m" for Mr., else None."""
    from app.services.smart_import import _title_gender

    for ln in lines:
        m = _CLASS_TEACHER.search(ln)
        if m:
            return _title_gender(m.group(1))
    return None


def _class_teacher_in(lines: list[str]) -> str:
    from app.services.smart_import import _TITLED

    for ln in lines:
        m = _CLASS_TEACHER.search(ln)
        if not m:
            continue
        rest = m.group(1)
        t = _TITLED.search(rest)
        name = t.group(1) if t else rest
        name = strip_section(name)
        name = re.sub(r"\s+", " ", re.sub(r"[-–:]+", " ", name)).strip(" .-:")
        if name and len(name) <= 40:
            return name
    return ""


def _grid_section(g: dict) -> tuple[str, str] | None:
    for ln in reversed(g["title"]):
        if _LEGEND.search(ln) and "/" in ln:
            continue
        s = section_of(ln)
        if s:
            return s
    return section_of(g.get("sheet") or "")


def _teacher_of(lines: list[str], sheet: str) -> tuple[str, str]:
    """(name as written, subject as written) from a teacher grid's title:
    "Mrs. Kavitha Rao", "KAVITHA RAO (TGT English)", "TGT: MATHS 2"."""
    from app.services.smart_import import _TITLE

    corner = re.compile(r"^[\W_]*(?:(?:days?|periods?|time|class)[\W_]*)+$", re.I)
    text = next((ln for ln in reversed(lines) if ln.strip() and not corner.match(ln)), "") or sheet
    subject = ""
    m = _POST.search(text)
    if m:
        subject = m.group(1).strip()
    name = re.sub(r"\(.*?\)", "", text).strip()
    if not name or re.match(r"^(?:PRT|TGT|PGT|PET|PTI|LIB|HM|VP)\b", name, re.I):
        name = text.strip()  # titled only by post: that is all the file says
    else:
        name = _TITLE.sub("", name).strip(" .:-")
    return name, subject


def _sections_from_teacher_grids(grids: list[dict], staff: list[dict] | None) -> dict:
    """Each section's week, put together from the teachers' grids:
    {(grade, letter): {(day, period): [(subject, teacher), ...]}}."""
    from app.services.smart_import import _lk

    staff_subjects = {}
    for p in staff or []:
        k = _lk(p.get("name") or "")
        if k and p.get("subjects"):
            staff_subjects[k] = p["subjects"][0]
    out: dict = defaultdict(lambda: defaultdict(list))
    for g in grids:
        name, title_subject = _teacher_of(g["title"], g.get("sheet") or "")
        guess = g.get("subject") or title_subject
        if not guess:
            k = _lk(name)
            guess = next((s for n, s in staff_subjects.items() if n == k or (len(k) >= 4 and n.startswith(k))), "")
        for (d, n), v in g["cells"].items():
            m = _TG_CELL.match(v)
            if not m:
                continue
            grade = m.group(1).upper()
            subject = (m.group(3) or "").strip()
            # "XI-B (Lab)": the teacher's own subject, in the lab.
            if _LAB_NOTE.fullmatch(subject):
                subject = ""
            subject = subject or guess or "?"
            for letter in re.split(r"\s*[+,&]\s*", m.group(2).upper()):
                out[(grade, letter)][(d, n)].append((subject, name))
    return out


def _cell_from_entries(entries: list[tuple[str, str]]) -> tuple[str, list[str]]:
    subjects = list(dict.fromkeys(s for s, _ in entries))
    teachers = list(dict.fromkeys(t for _, t in entries if t))
    return "/".join(subjects), teachers


# --------------------------------------------------------------- the reading

_TITLE_WORD = re.compile(r"^\s*(?:mrs?|ms|miss|dr|fr|sr|br)\.?\s+", re.I)


def code_sheets(sheets: list[tuple[str, list[list[str]]]]) -> tuple[dict, dict]:
    """The key to a timetable written in codes ("HIN/MS"), on sheets of
    their own: teachers ("Code | Name | Subject": MS = Mrs. Meera Sharma, who
    teaches Hindi; or "Code | Teacher (Subject)" two or three times across)
    and subjects ("Code | Subject": HIN = Hindi; or a line of text,
    "Subject codes: ENG = English, HIN = Hindi, ...").
    ({CODE: {"name", "subject"}}, {CODE: subject})"""
    teachers: dict[str, dict] = {}
    subjects: dict[str, str] = {}
    code_words = ("code", "codes", "short form", "abbreviation", "initials", "initial", "short name", "abbr")
    carry = None   # the key's columns, carried onto the next page (a PDF's staff list over two pages)
    for _, rows in sheets:
        for r in rows:
            for v in r:
                pairs = _CODE_PAIR.findall(str(v or "")) if "=" in str(v or "") else []
                if len(pairs) >= 3:
                    for code, name in pairs:
                        subjects.setdefault(code.upper(), name.strip(" .")) 
        head_at = next((i for i, r in enumerate(rows[:5])
                        if r and str(r[0]).strip().lower() in code_words), None)
        if head_at is None:
            # The rest of the key on the next page, without its heading:
            # rows that read as code, name, subject the same way.
            if carry and _key_rows(rows, carry) >= max(3, 0.6 * len([r for r in rows if any(str(c).strip() for c in r)])):
                head_at, head = -1, carry
            else:
                carry = None
                continue
        else:
            head = [str(c).strip().lower() for c in rows[head_at]]
        carry = head
        code_cols = [i for i, h in enumerate(head) if h in code_words]
        for n_c, cc in enumerate(code_cols):
            span = range(cc + 1, code_cols[n_c + 1] if n_c + 1 < len(code_cols) else len(head))
            name_col = next((i for i in span if head[i] in ("name", "teacher", "teacher name", "name of the teacher")
                             or head[i].startswith("teacher")), None)
            subj_col = next((i for i in span if head[i].startswith("subject")), None)
            for r in rows[head_at + 1:]:
                r = _one_cell_key_row(r, teachers) if cc == 0 and name_col == 1 else r
                code = str(r[cc]).strip().upper() if cc < len(r) else ""
                if not code or not re.fullmatch(r"[A-Z0-9.&]{1,8}", code):
                    continue
                if name_col is not None and name_col < len(r) and str(r[name_col]).strip():
                    nm = str(r[name_col]).strip()
                    subject = str(r[subj_col]).strip() if subj_col is not None and subj_col < len(r) else ""
                    # "Mrs. Ayesha Banerjee (English)": the subject in brackets.
                    m = re.fullmatch(r"(.+?)\s*\(([^()]+)\)\s*", nm)
                    if m and not subject:
                        nm, subject = m.group(1), m.group(2).strip()
                    nm = _TITLE_WORD.sub("", nm)
                    teachers[code] = {"name": re.sub(r"\s+", " ", nm), "subject": subject}
                elif subj_col is not None and subj_col < len(r) and str(r[subj_col]).strip():
                    subjects[code] = str(r[subj_col]).strip()
    return teachers, subjects


def _key_rows(rows, head) -> int:
    """How many rows read as a key row under `head` (a code first, then a name)."""
    n = 0
    for r in rows:
        r = _one_cell_key_row(r, {})
        if len(r) >= 2 and re.fullmatch(r"[A-Z0-9.&]{1,8}", str(r[0]).strip()) and re.search(r"[a-z]", str(r[1])):
            n += 1
    return n


def _one_cell_key_row(r, teachers: dict) -> list:
    """A key row a PDF read as one cell: "PK Mrs. Priya Kapoor Activity" ->
    ["PK", "Mrs. Priya Kapoor", "Activity"] - the subject the longest ending
    the key already names for someone, else the last word."""
    cells = [str(c).strip() for c in r if str(c).strip()]
    if len(cells) != 1:
        return r
    m = re.fullmatch(r"([A-Z][A-Z0-9.&]{0,7})\s+((?:mrs|mr|ms|miss|dr)\.?\s+.+)", cells[0], re.I)
    if not m:
        return r
    from app.services.smart_import import _SUBJECT_ALIASES, _key

    words = m.group(2).split()
    known = {t["subject"].lower() for t in teachers.values() if t.get("subject")}
    for k in range(len(words) - 2, 0, -1):
        tail = " ".join(words[-k:])
        if tail.lower() in known or _key(tail) in _SUBJECT_ALIASES:
            return [m.group(1), " ".join(words[:-k]), " ".join(words[-k:])]
    return [m.group(1), " ".join(words[:-1]), words[-1]] if len(words) >= 4 else r


_CODE_PAIR = re.compile(r"\b([A-Z][A-Z0-9.&]{0,7})\s*=\s*([A-Za-z][A-Za-z .&()'-]*?)\s*(?=,|;|\n|$)")


def _decode(v, teacher_codes: dict, subject_codes: dict):
    """"HIN/MS" with a key to the codes: "Hindi" over "Meera Sharma".
    "SCI (Lab)" over "FM": Science, by FM's name (the lab is the double
    period). "Elective" over "RP/AD2/NN": a block, each teacher with the
    subject the key gives them."""
    if not isinstance(v, str) or not teacher_codes:
        return v
    m = re.fullmatch(r"\s*([A-Za-z0-9.&]+)\s*[/\-]\s*([A-Za-z0-9.]+)\s*", v)
    if m and m.group(2).upper() in teacher_codes:
        s = m.group(1).upper()
        # Written out the way a cell names its teacher on the next line.
        return f"{subject_codes.get(s, m.group(1))}\n{teacher_codes[m.group(2).upper()]['name']}"
    lines = [x.strip() for x in v.split("\n") if x.strip()]
    if len(lines) >= 2:
        # The code on the last line; the subject above it, perhaps wrapped
        # ("Value" / "Education" / "DM").
        codes = [c.strip().upper() for c in re.split(r"\s*[/,+&]\s*", lines[-1]) if c.strip()]
        lines = [" ".join(lines[:-1]), lines[-1]]
        if codes and all(c in teacher_codes for c in codes):
            if len(codes) == 1:
                head = re.sub(r"\s*\((?:lab|practical|prac|theory)\)\s*$", "", lines[0], flags=re.I)
                return f"{subject_codes.get(head.upper(), head)}\n{teacher_codes[codes[0]]['name']}"
            if all(teacher_codes[c].get("subject") for c in codes):
                return "\n".join([lines[0]] + [x for c in codes
                                                for x in (teacher_codes[c]["subject"], teacher_codes[c]["name"])])
    return v


def read_timetable(sheets: list[tuple[str, list[list[str]]]], staff: list[dict] | None = None) -> dict | None:
    """Everything last year's timetable says (see the module docstring), or
    None if the file isn't a timetable:

    {"tables": plan tables as smart_import.plan_tables gives them,
     "sections": [{"label", "class_teacher", "lessons": [{"day", "period", "subject", "teachers"}]}],
     "week": {"days", "periods", "bell_times": {period: "8:40-9:20"}, "breaks": [{"after", "name"}]},
     "blocks": [{"name", "grade", "sections", "periods", "options": [{"subject", "teacher"}], "slots"}],
     "fixed": [{"subject", "grades", "period", "days"}],
     "checks": [what doesn't add up], "view": "class" | "teacher"}
    """
    from app.services.smart_import import _ck, _timetables_from, _timetable_blocks

    grids = find_grids(sheets)
    # A teacher's own page in a timetable a program printed (Rivelle's
    # "Teaching schedule"): its title is the teacher's full name - the
    # surest staff list there is, so "Vidya" stays Vidya when Vidya Bose
    # teaches too. Its cells repeat the class pages, so it isn't read twice.
    schedules = [g for g in grids if any(_SCHEDULE.search(ln) for ln in g["title"])]
    staff = list(staff or [])
    listed = {re.sub(r"\s+", " ", (p.get("name") or "")).strip().lower() for p in staff}
    for g in schedules:
        rows = [r for r in (g.get("title_rows") or [[ln] for ln in g["title"]]) if r]
        at = next((i for i, r in enumerate(rows) if any(_SCHEDULE.search(c) for c in r)), None)
        if at is None:
            continue
        cell = next(c for c in rows[at] if _SCHEDULE.search(c))
        # "Vidya Bose - Teaching Schedule" on one line, or the name on the
        # line above (the first cell of it: the far corner holds the brand).
        name = re.sub(r"\s*[-–:]\s*$", "", cell[:_SCHEDULE.search(cell).start()]).strip()
        if not name and at:
            name = rows[at - 1][0]
        name = re.sub(r"\s+", " ", name).strip()
        if name and name.lower() not in listed and len(name) <= 60:
            subs = list(dict.fromkeys(v.split("\n")[0].strip() for v in g["cells"].values()
                                      if v and v.strip().lower() != "free"))
            staff.append({"name": name, "subjects": subs[:4]})
            listed.add(name.lower())
    grids = [g for g in grids if g not in schedules]
    teacher_codes, subject_codes = code_sheets(sheets)
    for code, p in teacher_codes.items():
        if p["name"].lower() not in listed:
            staff.append({"name": p["name"], "subjects": [p["subject"]] if p["subject"] else []})
            listed.add(p["name"].lower())
    if teacher_codes:
        for g in grids:
            g["cells"] = {k: _decode(v, teacher_codes, subject_codes) for k, v in g["cells"].items()}
    class_grids = [g for g in grids if not _is_teacher_grid(g)]
    teacher_grids = [g for g in grids if _is_teacher_grid(g)]

    blocks: list[dict] = []
    seen: set = set()
    by_section: dict = {}
    for g in class_grids:
        sec = _grid_section(g)
        legend = g.get("legend") or {}
        cells = {k: legend.get(_ck(v), v) for k, v in g["cells"].items()}
        # The rest of a week carried over to the next page (a tall grid,
        # periods 5 to 9 on page 2): no section of its own, or the same one
        # again, and its periods carry on from where the last grid stopped.
        prev = by_section.get(sec) if sec else (blocks[-1] if blocks else None)
        # Or the rest of the week on the next page, the same periods for other
        # days (a master sheet printed Monday-Wednesday, then Thursday-Saturday):
        # the same section, days it didn't have yet.
        more_days = bool(sec) and prev is not None and cells and not (set(g["days"]) & prev["days"])
        if prev is not None and cells and (more_days or (
                min(n for _, n in cells) > max((n for _, n in prev["cells"]), default=0)
                and set(g["days"]) <= prev["days"] | set(g["days"]))):
            prev["cells"].update(cells)
            prev["days"] |= set(g["days"])
            prev["bells"] = {**g["bells"], **prev["bells"]}
            prev["breaks"] = prev["breaks"] + [b for b in g["breaks"] if b not in prev["breaks"]]
            continue
        if not sec or sec in seen:
            continue
        seen.add(sec)
        block = {"section": sec, "class_teacher": _class_teacher(g["title"], g.get("title_rows")),
                 "class_teacher_gender": _class_teacher_gender(g["title"]), "cells": cells,
                 "days": set(g["days"]), "bells": g["bells"], "breaks": g["breaks"], "sure": True}
        blocks.append(block)
        by_section[sec] = block
    view = "class"
    from_teachers = _sections_from_teacher_grids(teacher_grids, staff) if teacher_grids else {}
    if not blocks and from_teachers:
        view = "teacher"
        for sec, slots in sorted(from_teachers.items()):
            blocks.append({"section": sec, "class_teacher": "", "sure": True, "bells": {}, "breaks": [],
                           "cells": {k: _cell_from_entries(v) for k, v in slots.items()},
                           "days": {d for d, _ in slots}})
    # The older reader (Keren's own layout) when it finds more sections.
    old = [b for _, rows in sheets for b in _timetable_blocks(rows)]
    if len({b["section"] for b in old}) > len(blocks):
        blocks, view = old, "class"
    if not blocks:
        return None
    tables = _timetables_from(blocks, staff)
    if not tables or not any(t.get("lessons") for t in tables):
        return None

    if grids and all(g.get("cycle") for g in grids):
        for t in tables:
            t["week"] = {**(t.get("week") or {}), "cycle": True}
    sections = [{"label": t["label"], "class_teacher": t.get("class_teacher") or "",
                 "lessons": t.get("lessons") or []} for t in tables]
    day_periods = short_days(sections, tables[0].get("week") or {})
    if day_periods:
        for t in tables:
            t["week"] = {**(t.get("week") or {}), "day_periods": day_periods}
    week = dict(tables[0].get("week") or {})
    blocks = find_blocks(sections)
    out = {"tables": tables, "sections": sections, "week": week, "view": view, "verbatim": bool(schedules),
           "blocks": blocks, "fixed": find_fixed(sections, week),
           "same_names": same_names(sections, blocks, staff)}
    asked = {n["name"] for n in out["same_names"]}
    out["grade_days"] = grade_days(sections, week)
    out["checks"] = unreadable(tables) + bells_differ(tables) + clashes(sections, out["blocks"], asked) + (
        cross_check(sections, from_teachers, staff) if from_teachers and view == "class" else [])
    for t in tables:
        t["block_items"] = _plain_items(t, out["blocks"])
    return out


_TOGETHER_KINDS = {"pe", "yoga", "dance", "music", "library", "lang2", "lang3", "tamil", "hindi", "sanskrit",
                   "french", "telugu", "kannada", "malayalam", "urdu", "german", "arabic", "assembly", "supw"}


def same_names(sections: list[dict], blocks: list[dict], staff: list[dict] | None = None) -> list[dict]:
    """One name that may be two people ("Mythili" for Mythili Nair and
    Mythili Rajan): the name is down for two classes at once. Their lessons
    are shared out between as few people as keep everyone in one place at a
    time, each subject kept with one person where it can be, and each named
    by what they teach: "Mythili (Computer Science)", "Mythili (Music)".
    Nothing is changed here - it may also be one teacher taking two classes
    together, so the school is asked. [{"name", "people": [label, ...],
    "who": {"subject concept|section label": label}, "example"}]"""
    from app.services.smart_import import _CONCEPT_NAMES, _concept

    in_block = {(lab, d, p) for b in blocks for lab in b["sections"] for d, p in b["slots"]}
    at: dict[tuple, set] = defaultdict(set)
    for s in sections:
        for l in s["lessons"]:
            if (s["label"], l["day"], l["period"]) in in_block:
                continue
            for t in l.get("teachers") or []:
                at[(t, l["day"], l["period"])].add(s["label"])
    clashing = sorted({t for (t, _, _), labs in at.items() if len(labs) > 1})
    # A name that is exactly one person on the staff list is one person: the
    # clash is two classes taken together, or a slip in last year's timetable,
    # and is reported as that, not offered as two teachers.
    on_list = defaultdict(int)
    for p in staff or []:
        on_list[re.sub(r"\s+", " ", (p.get("name") or "")).strip().lower()] += 1
    clashing = [t for t in clashing if on_list.get(t.lower(), 0) != 1]
    notes = []
    for name in clashing:
        units: dict[tuple, set] = defaultdict(set)   # (subject, section) -> slots
        nice: dict[str, str] = {}
        for s in sections:
            for l in s["lessons"]:
                if name in (l.get("teachers") or []) and (s["label"], l["day"], l["period"]) not in in_block:
                    c = _concept(l["subject"])
                    nice.setdefault(c, _CONCEPT_NAMES.get(c) or l["subject"].title())
                    units[(c, s["label"])].add((l["day"], l["period"]))
        colour: dict[tuple, int] = {}
        by_subject: dict[str, list[int]] = defaultdict(list)
        for u in sorted(units, key=lambda u: (-len(units[u]), u)):
            taken = {colour[v] for v in colour if units[v] & units[u]}
            prefer = [c for c in by_subject[u[0]] if c not in taken]
            c = prefer[0] if prefer else next(i for i in range(len(units) + 1) if i not in taken)
            colour[u] = c
            if c not in by_subject[u[0]]:
                by_subject[u[0]].append(c)
        people = sorted(set(colour.values()))
        if len(people) < 2:
            continue
        labels = {}
        for c in people:
            subs = sorted({nice[u[0]] for u, cc in colour.items() if cc == c})
            label = f"{name} ({', '.join(subs[:2])}{'…' if len(subs) > 2 else ''})"
            k = 2
            base = label
            while label in labels.values():
                # "Maivizhi 2 (Physical Education)": the second person teaching it.
                label = base.replace(f"{name} (", f"{name} {k} (", 1)
                k += 1
            labels[c] = label
        # A class teacher's full name ("Mahesh Rao", class teacher of II D)
        # given to "M. Rao" in the cells belongs to one of them at most: the
        # one who teaches the class teacher's own class most keeps it, the
        # others go by the initial ("M. Rao (Library)") until the school says.
        own = {s["label"] for s in sections if s.get("class_teacher") == name}
        words = name.split()
        if own and len(words) >= 2:
            load = Counter()
            for u, c in colour.items():
                if u[1] in own:
                    load[c] += len(units[u])
            if load:
                keeper = max(people, key=lambda c: (load[c], -c))
                short = f"{words[0][0]}. {' '.join(words[1:])}"
                for c in people:
                    labels[c] = name if c == keeper else labels[c].replace(name, short, 1)
        example = next(((t, d, p, sorted(labs)) for (t, d, p), labs in sorted(at.items(), key=lambda x: (x[0][1], x[0][2]))
                        if t == name and len(labs) > 1), None)
        # How likely two people: every clash the same subject (Games for two
        # classes on the field together) or only one or two clashes in a
        # full week (a slip in the file) is one teacher; many clashes across
        # different subjects (Maths in II B, Chemistry in X A) is two.
        clash_slots = [(d, p) for (t, d, p), labs in at.items() if t == name and len(labs) > 1]
        subjects_at = defaultdict(set)
        for s in sections:
            for l in s["lessons"]:
                if name in (l.get("teachers") or []) and (l["day"], l["period"]) in clash_slots:
                    subjects_at[(l["day"], l["period"])].add(_concept(l["subject"]))
        same_subject = all(len(v) == 1 for v in subjects_at.values())
        # Subjects one teacher often takes for two classes at once: Games on
        # the field, a language group, the library, music.
        together_kind = same_subject and all(
            next(iter(v)) in _TOGETHER_KINDS for v in subjects_at.values())
        notes.append({"name": name, "people": [labels[c] for c in people],
                      "clashes": len(clash_slots), "same_subject": same_subject,
                      "likely": "one" if len(clash_slots) <= 2 or together_kind else "split",
                      "who": {f"{u[0]}|{u[1]}": labels[c] for u, c in colour.items()},
                      "example": f"{' and '.join(example[3][:3])} on {_DAY_NAMES[example[1]]}, period {example[2]}"
                      if example else ""})
    return notes


def _plain_items(table: dict, blocks: list[dict]) -> list[tuple[str, str, str]]:
    """A section's plan lines without the periods its blocks take."""
    taken = {(lab, d, p) for b in blocks for lab in b["sections"] for d, p in b["slots"]}
    count: Counter = Counter()
    who: dict[str, Counter] = defaultdict(Counter)
    for l in table.get("lessons") or []:
        if (table["label"], l["day"], l["period"]) in taken:
            continue
        count[l["subject"]] += 1
        who[l["subject"]].update(l.get("teachers") or [])
    return [(code, str(n), "".join(f"{t}\n" for t, _ in who[code].most_common())) for code, n in count.items()]


# ------------------------------------------------------ blocks, fixed, checks

def _grade_of_label(label: str) -> str:
    s = section_of(label)
    return s[0] if s else label


def _blockish(code: str) -> bool:
    from app.services.smart_import import _concept

    if "/" in code:
        return True
    return _concept(code) in ("lang2", "lang3") or bool(re.search(r"\belect", code, re.I))


def _block_name(code: str, grade: str) -> str:
    from app.services.smart_import import _CONCEPT_NAMES, _concept

    n = grade_number(grade)
    g = f"Grade {n}" if n else grade
    c = _concept(code)
    if c in ("lang2", "lang3"):
        return f"{g} {_CONCEPT_NAMES[c]}"
    return f"{g} {code}"


def _same_block_codes(codes: set[str]) -> dict[str, str]:
    """code -> the code standing for its block: the fullest spelling among
    codes whose subjects are one within the other ("Bio/M" in "BIOLOGY/
    MATHEMATICS"; "TAMIL/HINDI" and "HINDI/SANS" stay two)."""
    from app.services.smart_import import _SUBJECT_ALIASES, _concept, _key

    def subjects(code):
        parts = [x for x in re.split(r"\s*/\s*", code) if x.strip()]
        # Counted, not just named: a 2nd language of three Tamil groups and a
        # Hindi one is not the 3rd language of three Hindi groups and a Tamil.
        return Counter(_concept(x) for x in parts if len(_key(x)) > 1 or _key(x) in _SUBJECT_ALIASES)

    def within(a, b):
        return all(b[k] >= n for k, n in a.items())

    sig = {c: subjects(c) for c in codes}
    parent = {c: c for c in codes}

    def find(c):
        while parent[c] != c:
            parent[c] = parent[parent[c]]
            c = parent[c]
        return c

    ordered = sorted(codes)
    for i, a in enumerate(ordered):
        for b in ordered[i + 1:]:
            if sig[a] and sig[b] and (within(sig[a], sig[b]) or within(sig[b], sig[a])):
                parent[find(a)] = find(b)
    groups: dict[str, list] = defaultdict(list)
    for c in codes:
        groups[find(c)].append(c)
    out = {}
    for members in groups.values():
        best = max(members, key=lambda c: (sum(sig[c].values()), len(c)))
        for c in members:
            out[c] = best
    return out


def find_blocks(sections: list[dict]) -> list[dict]:
    """A language or elective taught at once to a whole grade: the same block
    code ("2LN", "TAM/HIN", a legend's options, "ELECTIVES") at the same
    periods in each of the grade's sections that have it.

    Where a cell names each group's teacher ("Tamil / Beaula / Hindi /
    Sabina"), the groups are the subject-and-teacher pairs, and each group's
    students come from the sections whose cells name it: 7 A shows Beaula's
    Tamil group and Sabina's Hindi, 7 D all four groups, so Beaula's group is
    7 A and 7 D."""
    by_grade: dict[str, list] = defaultdict(list)
    for s in sections:
        by_grade[_grade_of_label(s["label"])].append(s)
    by: dict[tuple, dict] = {}
    for grade, secs in by_grade.items():
        # One block spelt several ways in one grade ("Bio/M", "BIOLOGY/
        # MATHEMATICS"; Tamil/Hindi in 7 A, Tamil/Tamil/Tamil/Hindi in 7 D):
        # codes whose subjects are one within the other are one block. Only
        # within a grade: Grade 6's two groups are not Grade 10's three.
        codes = {l["subject"] for s in secs for l in s["lessons"] if _blockish(l["subject"])}
        same = _same_block_codes(codes)
        for s in secs:
            per: dict[str, list] = defaultdict(list)
            for l in s["lessons"]:
                if _blockish(l["subject"]):
                    per[same[l["subject"]]].append(l)
            for key, ls in per.items():
                slots = tuple(sorted({(l["day"], l["period"]) for l in ls}))
                rec = by.setdefault((grade, key, slots), {"code": key, "grade": grade, "sections": [],
                                                          "slots": slots, "teachers": [], "pairs": {},
                                                          "pair_slots": defaultdict(set), "headings": Counter()})
                rec["sections"].append(s["label"])
                for l in ls:
                    subs = [x.strip() for x in l["subject"].split("/") if x.strip()]
                    ts = l.get("teachers") or []
                    if l.get("heading"):
                        rec["headings"][l["heading"]] += 1
                    if len(subs) > 1 and len(ts) == len(subs):
                        for sub, t in zip(subs, ts):
                            rec["pairs"].setdefault((sub, t), set()).add(s["label"])
                            rec["pair_slots"][(sub, t)].add((l["day"], l["period"]))
                    else:
                        rec["teachers"] += [t for t in ts if t not in rec["teachers"]]
    # A section whose students all take one group shows that group alone
    # at the block's periods ("Biology / Lavanya" in 12 B while 12 A and 12 C
    # show Biology and Maths): it is in the block, not an ordinary lesson.
    for (grade, key, slots), rec in by.items():
        if not rec["pairs"] or rec["teachers"]:
            continue
        for s in by_grade[grade]:
            if s["label"] in rec["sections"]:
                continue
            at = {(l["day"], l["period"]): l for l in s["lessons"]}
            found = {(at[sl]["subject"], (at[sl].get("teachers") or [""])[0]) if sl in at else None for sl in slots}
            if len(found) == 1 and None not in found and next(iter(found)) in rec["pairs"]:
                rec["sections"].append(s["label"])
                rec["pairs"][next(iter(found))].add(s["label"])
    out = []
    for (grade, key, slots), rec in by.items():
        subjects = [x.strip() for x in rec["code"].split("/") if x.strip()] if "/" in rec["code"] else [rec["code"]]
        if rec["pairs"] and not rec["teachers"]:
            everyone = set(rec["sections"])
            # Two teachers of one subject never in the block at the same time
            # (Computer Science: Priyanka on some days, Vignesh on the others)
            # are one group sharing its periods, not two groups.
            merged: dict = {}
            for (sub, t), labs in rec["pairs"].items():
                mine = rec["pair_slots"][(sub, t)]
                home = next((k for k, v in merged.items() if k[0] == sub and v["sections"] == labs
                             and not any(mine & rec["pair_slots"][(sub, x)] for x in v["teachers"])), None)
                if home is None:
                    merged[(sub, t)] = {"teachers": [t], "sections": labs}
                else:
                    merged[home]["teachers"].append(t)
            options = []
            for (sub, _), v in merged.items():
                opt = {"subject": sub, "teacher": v["teachers"][0] if len(v["teachers"]) == 1 else ""}
                if len(v["teachers"]) > 1:
                    opt["teachers"] = v["teachers"]
                if v["sections"] != everyone:
                    opt["sections"] = [lab for lab in rec["sections"] if lab in v["sections"]]
                options.append(opt)
        elif len(subjects) > 1 and len(rec["teachers"]) == len(subjects):
            options = [{"subject": s, "teacher": t} for s, t in zip(subjects, rec["teachers"])]
        elif len(subjects) > 1:
            options = [{"subject": s, "teacher": ""} for s in subjects]
        else:
            options = [{"subject": subjects[0], "teacher": t} for t in rec["teachers"]] or [
                {"subject": subjects[0], "teacher": ""}]
        heading = rec["headings"].most_common(1)[0][0] if rec["headings"] else ""
        # "GRADE 7 SECOND LANGUAGE" reads better as Grade 7 Second Language;
        # a code like "BIO/CS" stays as it is.
        wordy = heading.isupper() and any(len(w) > 3 and w.isalpha() for w in heading.split())
        name = (heading.title() if wordy else heading) if heading else _block_name(rec["code"], grade)
        out.append({"name": name, "code": rec["code"], "grade": grade, "named": bool(heading),
                    "sections": rec["sections"], "periods": len(slots), "slots": [list(x) for x in slots],
                    "options": options})
    return out + _taught_together(sections)


def _taught_together(sections: list[dict]) -> list[dict]:
    """The same teacher with the same subject in two or more sections of a
    grade at the same time: one lesson for them all - an elective group
    ("BIO-NIRMA" in XI A and XI B), or two sections combined."""
    from app.services.smart_import import _ck

    at: dict[tuple, list] = defaultdict(list)
    for s in sections:
        grade = _grade_of_label(s["label"])
        for l in s["lessons"]:
            if _blockish(l["subject"]):
                continue
            for t in l.get("teachers") or []:
                at[(grade, _ck(l["subject"]), t, l["day"], l["period"])].append((s["label"], l["subject"]))
    # Each subject and teacher's own slots first; options held at exactly
    # the same times are one block.
    each: dict[tuple, dict] = {}
    for (grade, key, t, d, p), places in at.items():
        labels = tuple(sorted(dict.fromkeys(lab for lab, _ in places)))
        if len(labels) < 2:
            continue
        e = each.setdefault((grade, labels, key, t), {"slots": set(), "subject": places[0][1], "teacher": t})
        e["slots"].add((d, p))
    groups: dict[tuple, dict] = {}
    for (grade, labels, key, t), e in each.items():
        g = groups.setdefault((grade, labels, tuple(sorted(e["slots"]))),
                              {"grade": grade, "sections": list(labels), "slots": e["slots"], "options": {}})
        g["options"][(key, t)] = {"subject": e["subject"], "teacher": t}
    out = []
    for g in groups.values():
        subjects = list(dict.fromkeys(o["subject"] for o in g["options"].values()))
        out.append({"name": _block_name("/".join(subjects), g["grade"]), "code": "/".join(subjects),
                    "grade": g["grade"], "sections": g["sections"], "periods": len(g["slots"]),
                    "slots": [list(x) for x in sorted(g["slots"])], "options": list(g["options"].values()),
                    "together": True})
    return out


def find_fixed(sections: list[dict], week: dict) -> list[dict]:
    """A subject held at one period and nowhere else, the same in every
    section of a grade: every day (the class teacher's period last thing), or
    on the same two or more days in two or more sections."""
    from app.services.smart_import import _ck

    days_n = len(week.get("days") or []) or 5
    by_grade: dict[str, list] = defaultdict(list)
    for s in sections:
        by_grade[_grade_of_label(s["label"])].append(s)
    found: dict[tuple, dict] = {}
    for grade, secs in by_grade.items():
        per_sec = []
        for s in secs:
            m: dict[str, list] = defaultdict(list)
            for l in s["lessons"]:
                if not _blockish(l["subject"]):
                    m[_ck(l["subject"])].append((l["day"], l["period"], l["subject"]))
            per_sec.append(m)
        common = set(per_sec[0]).intersection(*per_sec[1:]) if per_sec else set()
        for key in common:
            shapes = []
            for m in per_sec:
                periods = {p for _, p, _ in m[key]}
                days = sorted({d for d, _, _ in m[key]})
                shapes.append((tuple(periods), tuple(days), len(m[key])))
            if len(set(shapes)) != 1:
                continue
            periods, days, count = shapes[0]
            if len(periods) != 1 or count != len(days):
                continue
            # Every day, or the same three days or more in two sections or
            # more: twice a week at one period is as likely to be chance.
            every_day = len(days) >= days_n
            if not every_day and not (len(secs) >= 2 and len(days) >= 3):
                continue
            name = per_sec[0][key][0][2]
            rec = found.setdefault((key, periods[0], None if every_day else days),
                                   {"subject": name, "grades": [], "period": periods[0],
                                    "days": None if every_day else list(days)})
            rec["grades"].append(grade)
    return list(found.values())


_DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _day_ends(sections: list[dict]) -> dict[str, dict[int, int]]:
    """{section label: {day: its last period with a lesson}}."""
    out: dict[str, dict[int, int]] = {}
    for s in sections:
        ends: dict[int, int] = {}
        for l in s["lessons"]:
            ends[l["day"]] = max(ends.get(l["day"], 0), int(l["period"]))
        out[s["label"]] = ends
    return out


def short_days(sections: list[dict], week: dict) -> dict[int, int]:
    """Days the whole school finished early - a Saturday of 4 periods in a
    week of 9: {day: periods}, only for the days shorter than the rest. A
    last period that's free in one section isn't a short day, so a file with
    one section needs the day two or more periods shorter."""
    full = int(week.get("periods") or 0)
    if not full:
        return {}
    ends = _day_ends(sections)
    out = {}
    for d in week.get("days") or []:
        n = max((e.get(d, 0) for e in ends.values()), default=0)
        if 0 < n < full and (len(ends) >= 2 or full - n >= 2):
            out[int(d)] = n
    return out


def grade_days(sections: list[dict], week: dict) -> list[dict]:
    """Grades whose day ended before the school's - every section of the grade
    finishing at the same period, earlier than the school does that day:
    [{"grade": "I", "periods_per_day": 6, "by_day": {5: 3}, "sections": [...]}].
    A grade with a single section needs it two periods shorter, so a free
    last period isn't taken for a shorter day."""
    full = int(week.get("periods") or 0)
    if not full:
        return []
    school = {int(d): (week.get("day_periods") or {}).get(d, (week.get("day_periods") or {}).get(str(d), full))
              for d in week.get("days") or []}
    ends = _day_ends(sections)
    by_grade: dict[str, list[str]] = defaultdict(list)
    for s in sections:
        by_grade[_grade_of_label(s["label"])].append(s["label"])
    out = []
    for grade, labels in by_grade.items():
        per_day = {}
        for d, school_n in school.items():
            got = {ends[lab].get(d, 0) for lab in labels}
            if len(got) != 1:
                break   # sections of the grade end at different times: free periods, not a shorter day
            n = got.pop()
            per_day[d] = n
        else:
            if not per_day or not any(0 < n < school[d] for d, n in per_day.items()):
                continue
            if len(labels) == 1 and not any(school[d] - n >= 2 for d, n in per_day.items() if n):
                continue
            usual = Counter(n for n in per_day.values() if n).most_common(1)
            if not usual:
                continue
            p = usual[0][0]
            by_day = {d: n for d, n in per_day.items() if n != p}
            if p >= full and not by_day:
                continue
            out.append({"grade": grade, "periods_per_day": p, "by_day": by_day, "sections": labels})
    return out


def bells_differ(tables: list[dict]) -> list[str]:
    """Parts of the school ringing different bells: the week takes the times
    most sections have, and the school is told which differ."""
    seen: dict[str, list[str]] = defaultdict(list)
    times: dict[str, dict] = {}
    for t in tables:
        b = t.get("own_bells") or {}
        if b:
            k = repr(sorted(b.items()))
            seen[k].append(t["label"])
            times[k] = b
    if len(seen) < 2:
        return []
    main = max(seen, key=lambda k: len(seen[k]))
    others = [k for k in seen if k != main]

    def first(k):
        b = times[k]
        return f"period 1 at {b[min(b)].split('-')[0]}" if b else ""
    named = "; ".join(f"{', '.join(seen[k][:3])}{'…' if len(seen[k]) > 3 else ''} ({first(k)})" for k in others[:3])
    return [f"Bell times differ between parts of the school. The week uses the ones most classes have "
            f"({first(main)}); these ring differently: {named}. Rivelle keeps one set of bell times, so check "
            "the period times in Setup."]


def unreadable(tables: list[dict]) -> list[str]:
    """Cells that couldn't be read (two lessons run together in one), so they
    were left out of the plan: one line, naming the first few, so the school
    adds those periods by hand rather than finding them missing later."""
    cases = [(t["label"], u) for t in tables for u in t.get("unread") or []]
    if not cases:
        return []
    named = "; ".join(f"{lab}, {_DAY_NAMES[u['day']]} period {u['period']} (“{str(u['text'])[:40]}”)"
                      for lab, u in cases[:4])
    more = f", and {len(cases) - 4} more" if len(cases) > 4 else ""
    return [f"Couldn't read {len(cases)} {'cell' if len(cases) == 1 else 'cells'}, so "
            f"{'it is' if len(cases) == 1 else 'they are'} left out of the plan: {named}{more}. "
            "Add those periods by hand after filling in."]


def clashes(sections: list[dict], blocks: list[dict], skip=()) -> list[str]:
    """A teacher down for two sections at once, unless it's one block taught
    to both together: one line per teacher, with how often and when first.
    `skip`: names asked about already (one name, maybe two people)."""
    from app.services.smart_import import _ck

    # A block's period: one teacher with several sections' students is the
    # block working as it should (Beaula's Tamil group, 7 A and 7 C).
    in_block = {(lab, d, p) for b in blocks for lab in b["sections"] for d, p in b["slots"]}
    where: dict[tuple, list] = defaultdict(list)
    for s in sections:
        for l in s["lessons"]:
            if (s["label"], l["day"], l["period"]) in in_block:
                continue
            for t in l.get("teachers") or []:
                where[(t, l["day"], l["period"])].append((s["label"], _ck(l["subject"])))
    per: dict[str, list] = defaultdict(list)
    for (t, d, p), places in sorted(where.items(), key=lambda x: (x[0][1], x[0][2], x[0][0])):
        labels = list(dict.fromkeys(lab for lab, _ in places))
        codes = {c for _, c in places}
        if t in skip:
            continue
        if len(labels) > 1 and not (len(codes) == 1 and _blockish(places[0][1]) or len(codes) == 1 and
                                    any(set(labels) <= set(b["sections"]) for b in blocks)):
            per[t].append(f"{' and '.join(labels)} ({_DAY_NAMES[d]}, period {p})")
    out = []
    for t, cases in sorted(per.items(), key=lambda x: -len(x[1])):
        more = f", and {len(cases) - 1} more time{'s' if len(cases) > 2 else ''}" if len(cases) > 1 else ""
        out.append(f"{t} is down for two classes at once: {cases[0]}{more}. Taught together, or a slip "
                   "in last year's timetable?")
    if len(out) > 8:
        out = out[:8] + [f"…and {len(out) - 8} more teachers down for two classes at once."]
    return out


def cross_check(sections: list[dict], from_teachers: dict, staff: list[dict] | None) -> list[str]:
    """The class sheets against the teachers' own: each teacher's lesson
    should be in that section's week at that time, with that teacher."""
    from app.services.smart_import import _lk

    by_label = {}
    for s in sections:
        sec = section_of(s["label"])
        if sec:
            g = grade_number(sec[0])
            by_label[(g, sec[1])] = s
    out = []
    for (grade, letter), slots in from_teachers.items():
        s = by_label.get((grade_number(grade), letter))
        if not s:
            continue
        lessons = {(l["day"], l["period"]): l for l in s["lessons"]}
        for (d, p), entries in sorted(slots.items()):
            l = lessons.get((d, p))
            for _, teacher in entries:
                k = _lk(teacher)
                names = [_lk(t) for t in (l.get("teachers") or [])] if l else []
                if not l or (names and not any(n.startswith(k[:4]) or k.startswith(n[:4]) for n in names if n)):
                    out.append(f"{teacher}'s own timetable has {s['label']} on {_DAY_NAMES[d]}, period {p}, "
                               f"but the class timetable has {('“' + l['subject'] + '”') if l else 'nothing'} then.")
    if len(out) > 6:
        out = out[:6] + [f"…and {len(out) - 6} more differences between the class and teacher timetables."]
    return out
