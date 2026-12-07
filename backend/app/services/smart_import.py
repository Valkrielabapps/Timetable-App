"""
Import a school's own subjects or teachers sheet, whatever its layout.

Schools don't fill in templates; they upload the staff list they already
have. This reads it into the rows app/services/bulk_import.py imports, with
the AI doing the understanding and code doing the copying:

  1. Every sheet is read, and the row that looks most like the headings is
     found (it needn't be the first).
  2. The AI looks at the headings and five sample rows - never the whole
     sheet - and says what each column is, even when the heading looks
     familiar: a "Class" column can be the class a teacher is in charge of,
     not the classes they teach. It also says how the sheet is laid out: one
     teacher per row; a grid with a column per subject (or grade) and a mark
     where a teacher teaches it; or teachers across the top instead of down
     the side, which is turned round first.
  3. Every row is then read by code, exactly as typed.
  4. The different subject and grade values in the sheet - usually a few
     dozen short words - go to the AI once more, with the school's own
     subjects and grades, to say what each one means: "Maths", "Math" and
     "Mathematics" are one subject, "Eng" is English, "IX" and "Std 9" are
     Grade 9, "Maths and Physics" is two subjects.

Without an API key (or if a call fails) the same steps run on rules - known
headings, common short forms - so an upload never depends on the AI being
there; it is just read less cleverly. Subjects a teacher sheet mentions that
the school doesn't have yet are added, so one upload is enough.
"""
from __future__ import annotations

import csv
import io
import json
import logging
import re

import openpyxl
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.school import Subject
from app.services.uploads import capped, check_xlsx, safe_xml

logger = logging.getLogger(__name__)

# The fields each kind of sheet can fill, and what each is called in plain
# words (shown to the AI, and back to the school as "read as").
FIELDS = {
    "subjects": {
        "name": "subject name",
        "required_room_type": "type of room it needs (lab, computer room...)",
    },
    "teachers": {
        "name": "teacher's full name",
        "first_name": "teacher's first name",
        "last_name": "teacher's last name / surname",
        "email": "email address",
        "max_periods_per_week": "most periods a week they may teach",
        "qualified_subjects": "subjects they teach",
        "qualified_grades": "grades or classes they teach",
        "subject_mark": "a column for one subject (named in the heading): a tick, Y, X or a number means "
                        "the teacher teaches it",
        "grade_mark": "a column for one grade or class (named in the heading): a mark means the teacher "
                      "teaches it",
        "designation": "their post, such as TGT (Maths), PGT - Physics, PRT, Principal or Clerk",
    },
}

# Headings matched without asking the AI. Compared after lowercasing and
# dropping everything but letters and digits, so "Teacher's Name:" and
# "TEACHER NAME" are the same.
SYNONYMS = {
    "subjects": {
        "name": ["name", "subject", "subjects", "subjectname", "subjecttitle", "title", "course", "paper",
                 "nameofsubject", "nameofthesubject", "subjectsoffered", "listofsubjects", "sub", "subs",
                 *("compulsorysubjects", "compulsory", "coresubjects", "electivesubjects", "elective", "electives",
                   "electiveanyone", "optional", "optionalsubject", "optionalsubjects", "additionalsubject",
                   "additionalsubjects")],
        "required_room_type": ["requiredroomtype", "roomtype", "room", "roomneeded", "lab", "venue", "venuetype"],
    },
    "teachers": {
        "name": ["name", "teacher", "teachername", "teachersname", "staff", "staffname", "faculty", "facultyname",
                 "fullname", "nameofteacher", "nameofthestaff", "nameofstaff", "employeename", "employee",
                 "nameoftheteacher", "nameoftheteachers", "nameoftheemployee", "nameofthefaculty", "teachers",
                 "nameofteachers", "staffmember", "nameofthestaffmember"],
        "first_name": ["firstname", "givenname", "fname"],
        "last_name": ["lastname", "surname", "familyname", "lname"],
        "email": ["email", "emailid", "emailaddress", "mail", "mailid"],
        "max_periods_per_week": ["maxperiodsperweek", "maxperiods", "periodsperweek", "workload", "load",
                                 "periodsweek", "maximumperiods", "weeklyload", "weeklyperiods"],
        "qualified_subjects": ["qualifiedsubjects", "subjects", "subject", "subjectstaught", "subjecttaught",
                               "teaches", "subjecthandled", "subjectshandled", "specialisation", "specialization"],
        "qualified_grades": ["qualifiedgrades", "grades", "grade", "eligiblegrades", "classes", "class",
                             "classestaught", "classtaught", "standards", "standard", "std", "gradestaught",
                             "classeshandled", "classhandled", "classestaken"],
        "designation": ["designation", "post", "position", "role", "cadre", "desig", "postheld", "category"],
    },
}

# Columns that may appear more than once and are merged into one list.
LIST_FIELDS = {"qualified_subjects", "qualified_grades"}
# A subject list's further columns of subjects: "Compulsory | Elective (any one)".
_MORE_SUBJECTS = {"compulsorysubjects", "compulsory", "coresubjects", "electivesubjects", "elective", "electives",
                  "electiveanyone", "optional", "optionalsubject", "optionalsubjects", "additionalsubject",
                  "additionalsubjects"}

_SAMPLE_ROWS = 5


def _key(heading: str) -> str:
    return re.sub(r"[^a-z0-9]", "", heading.lower())


def _strip_number(key: str) -> str:
    """"subject1", "subject2" -> "subject": numbered copies of a column."""
    return re.sub(r"\d+$", "", key)


class MergedCell(str):
    """A cell covered by a merged cell: empty, like Excel shows it, but it
    knows the text of the cell it's merged with - `dr` rows up and `dc`
    columns left. Every reader sees an empty cell; the timetable reader
    (timetable_reader.py) uses the text inside a grid, so a double period
    merged over periods 5 and 6 counts as two periods, not one. Only made
    for timetables (read_sheets kind="timetable")."""

    def __new__(cls, text: str, dr: int, dc: int):
        obj = super().__new__(cls, "")
        obj.text, obj.dr, obj.dc = str(text or "").strip(), dr, dc
        return obj

    def strip(self, *args):  # noqa: D401 - stays a MergedCell
        return self


def _xlsx_merges(content: bytes) -> dict[str, list[tuple[int, int, int, int]]]:
    """{sheet name: [(first row, first col, last row, last col), ...]}, 0-based,
    read straight from the file - openpyxl's read-only mode doesn't keep them.
    Text matching only: no XML is expanded."""
    import html
    import zipfile

    from openpyxl.utils.cell import range_boundaries

    out: dict[str, list] = {}
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            wb = z.read("xl/workbook.xml").decode("utf-8", "replace")
            rels = z.read("xl/_rels/workbook.xml.rels").decode("utf-8", "replace")
            target = {}
            for m in re.finditer(r"<(?:\w+:)?Relationship\b([^>]*)/?>", rels):
                a = dict(re.findall(r'(\w+)="([^"]*)"', m.group(1)))
                if a.get("Id") and a.get("Target"):
                    t = a["Target"].lstrip("/")
                    target[a["Id"]] = t if t.startswith("xl/") else "xl/" + t
            for m in re.finditer(r"<(?:\w+:)?sheet\b([^>]*)/?>", wb):
                a = dict(re.findall(r'([\w:]+)="([^"]*)"', m.group(1)))
                rid = next((v for k, v in a.items() if k.endswith(":id")), None)
                path = target.get(rid or "")
                if not path or "name" not in a:
                    continue
                try:
                    xml = z.read(path)
                except KeyError:
                    continue
                ranges = []
                for ref in re.findall(rb'<(?:\w+:)?mergeCell\s+ref="([A-Z]+\d+:[A-Z]+\d+)"', xml)[:5000]:
                    c0, r0, c1, r1 = range_boundaries(ref.decode())
                    ranges.append((r0 - 1, c0 - 1, r1 - 1, c1 - 1))
                if ranges:
                    out[html.unescape(a["name"])] = ranges
    except Exception:  # noqa: BLE001 - merges are a nicety; the cells still read
        logger.exception("reading merged cells failed")
    return out


def _mark_merges(rows: list[list], ranges) -> list[list]:
    for r0, c0, r1, c1 in ranges:
        if r0 >= len(rows) or (r1 - r0 + 1) * (c1 - c0 + 1) > 400:
            continue
        anchor = rows[r0][c0] if c0 < len(rows[r0]) else ""
        if not str(anchor or "").strip():
            continue
        for r in range(r0, min(r1, len(rows) - 1) + 1):
            row = rows[r]
            if len(row) <= c1:
                row.extend([""] * (c1 + 1 - len(row)))
            for c in range(c0, c1 + 1):
                if (r, c) != (r0, c0) and not str(row[c] or "").strip():
                    row[c] = MergedCell(str(anchor), r - r0, c - c0)
    return rows


def _xls_sheets(content: bytes, kind: str) -> list[tuple[str, list[list[str]]]]:
    """An old Excel file (.xls), read with xlrd where the server has it;
    otherwise the school is told how to save it as .xlsx."""
    try:
        import xlrd
    except ImportError:
        raise ValueError("That's an old Excel file (.xls). In Excel: File > Save As > Excel Workbook (.xlsx), "
                         "then upload that.") from None
    try:
        book = xlrd.open_workbook(file_contents=content, formatting_info=kind == "timetable", on_demand=True)
    except Exception:  # noqa: BLE001 - a broken or misnamed file
        raise ValueError("That file isn't a valid Excel file. Save it again as an Excel Workbook (.xlsx) and "
                         "upload that.") from None
    sheets = []
    for sh in book.sheets():
        def text(v, kind_):
            if v in (None, ""):
                return ""
            if kind_ == xlrd.XL_CELL_NUMBER and float(v).is_integer():
                return str(int(v))
            return str(v)
        rows = capped([[text(sh.cell_value(r, c), sh.cell_type(r, c)) for c in range(sh.ncols)]
                       for r in range(sh.nrows)])
        if kind == "timetable":
            # xlrd gives merges as (first row, last row + 1, first col, last col + 1).
            rows = _mark_merges(rows, [(r0, c0, r1 - 1, c1 - 1) for r0, r1, c0, c1 in sh.merged_cells[:5000]])
        sheets.append((sh.name, rows))
    return sheets


def read_sheets(filename: str, content: bytes, kind: str = "teachers") -> list[tuple[str, list[list[str]]]]:
    """Every sheet (one for a CSV; each table of a Word document) as rows
    of cell text. Blank rows kept, so a row's position is the one the school
    sees in Excel. For a timetable, the cells a merged cell covers are
    MergedCells."""
    lower = filename.lower()
    if lower.endswith(".csv"):
        text = content.decode("utf-8-sig", errors="replace")
        sheets = [("CSV", capped(csv.reader(io.StringIO(text))))]
    elif lower.endswith(".xlsx"):
        check_xlsx(content)
        with safe_xml():
            wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
            sheets = [(ws.title, [["" if c is None else str(c) for c in row]
                                  for row in capped(ws.iter_rows(values_only=True))]) for ws in wb.worksheets]
        if kind == "timetable":
            merges = _xlsx_merges(content)
            sheets = [(t, _mark_merges(rows, merges.get(t, []))) for t, rows in sheets]
    elif lower.endswith(".xls"):
        sheets = _xls_sheets(content, kind)
    elif lower.endswith(".docx"):
        sheets = docx_sheets(content, kind)
    elif lower.endswith(".doc"):
        raise ValueError("That's an old Word file (.doc). In Word: File > Save As > Word Document (.docx), "
                         "then upload that.")
    elif lower.endswith(".txt"):
        # Typed text: a line a row, split at tabs if it has them.
        text = content.decode("utf-8-sig", errors="replace")
        lines = capped(text.splitlines())
        sheets = [("the text", [re.split(r"\t+", ln) if "\t" in ln else [ln] for ln in lines])]
    elif needs_ai_reading(filename):
        sheets = transcribe(filename, content)
    else:
        raise ValueError("Upload the list as an Excel sheet (.xlsx or .xls), a CSV, a Word document (.docx), a PDF "
                         "or a photo.")
    out = []
    for title, rows in sheets:
        rows = [[c if isinstance(c, MergedCell) else str(c).strip() for c in r] for r in rows]
        if any(any(c for c in r) for r in rows):
            out.append((title, rows))
    if not out:
        raise ValueError("The file has no data in it.")
    return out


# ------------------------------------------------------- PDFs and photos

_MEDIA = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
          ".webp": "image/webp", ".gif": "image/gif"}
_TRANSCRIBED: dict[str, list] = {}


_AI_PAGES = 8


def pdf_page_count(content: bytes) -> int:
    """Pages in a PDF, counted from its page objects (no library needed)."""
    return len(re.findall(rb"/Type\s*/Page(?![s\w])", content)) or 1


def pdf_tables(content: bytes) -> list[tuple[str, list[list[str]]]] | None:
    """Every table on every page of a PDF that has its text in it, with the
    lines just above each table (the class, its class teacher). None if the
    PDF reader isn't installed or the PDF is pictures only (a scan)."""
    try:
        import pdfplumber
    except ImportError:
        return None
    sheets: list[tuple[str, list[list[str]]]] = []
    any_text = False
    # Lines left at the foot of the last page, below its last table: a
    # title whose table starts on the next page ("Time Table - 8-A" at the
    # bottom, its grid over the page).
    pending: list[list[str]] = []
    try:
        with pdfplumber.open(io.BytesIO(content)) as pdf:
            for n, page in enumerate(pdf.pages[:200], start=1):
                text = page.extract_text() or ""
                if text.strip():
                    any_text = True
                top = 0
                found = page.find_tables()
                for t in found:
                    x0, y0, x1, y1 = t.bbox
                    above = ""
                    if y0 > top + 1:
                        above = page.within_bbox((0, top, page.width, y0)).extract_text() or ""
                    rows = [[(c or "").strip() for c in r] for r in t.extract()]
                    lines = [[ln.strip()] for ln in above.splitlines() if ln.strip()]
                    if top == 0 and not lines and pending:
                        lines = pending
                    pending = []
                    # A table carried over from the last page: no title above
                    # it, the same columns - the rest of that table.
                    if (sheets and not lines and top == 0 and rows
                            and len(rows[0]) == max((len(r) for r in sheets[-1][1]), default=0)):
                        sheets[-1][1].extend(rows)
                    elif any(any(c for c in r) for r in rows):
                        sheets.append((f"page {n}", lines + rows))
                    top = y1
                if found and page.height > top + 1:
                    below = page.within_bbox((0, top, page.width, page.height)).extract_text() or ""
                    # Only a short title, not a page footer ("Page 1 of 3").
                    pending = [[ln.strip()] for ln in below.splitlines()
                               if ln.strip() and not re.fullmatch(r"(?i)(page\s*)?\d+(\s*(of|/)\s*\d+)?", ln.strip())][:3]
                if not found and text.strip():
                    # No ruled table: the text a line a row, columns at wide gaps.
                    rows = [re.split(r"\s{2,}", ln.strip()) for ln in (page.extract_text(layout=True) or text).splitlines()
                            if ln.strip()]
                    sheets.append((f"page {n}", rows))
    except Exception:  # noqa: BLE001 - an unreadable PDF falls through to the AI
        logger.exception("reading a PDF's text failed")
        return None
    return sheets if any_text and sheets else None


def _pdf_pages(content: bytes) -> list[bytes]:
    """Each page of a PDF as a PDF of its own, or [] if it can't be split
    (no PDF library, or not a PDF it can open)."""
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return []
    try:
        doc = pdfium.PdfDocument(content)
        out = []
        for i in range(len(doc)):
            one = pdfium.PdfDocument.new()
            one.import_pages(doc, [i])
            buf = io.BytesIO()
            one.save(buf)
            out.append(buf.getvalue())
        return out
    except Exception:  # noqa: BLE001 - read whole, as before
        return []


def transcription_summary(content: bytes) -> list[dict] | None:
    """What a PDF or photo was read as (from this process's last reading of
    it), in short - each table's size and first rows - or None if it wasn't
    read by the AI here."""
    import hashlib

    sheets = _TRANSCRIBED.get(hashlib.sha256(content).hexdigest())
    if not sheets:
        return None
    return [{"table": t, "rows": len(rows), "columns": max((len(r) for r in rows), default=0),
             "first_rows": [[str(c)[:24] for c in r[:14]] for r in rows[:8]]} for t, rows in sheets[:6]]


def needs_ai_reading(filename: str) -> bool:
    """A PDF or a photo: only the AI can read it."""
    return any((filename or "").lower().endswith(ext) for ext in _MEDIA)


def transcribe(filename: str, content: bytes, ai=None) -> list[tuple[str, list[list[str]]]]:
    """A PDF or a photo of the school's sheet, written out by the AI cell by
    cell - every table with the lines above it - and then read like any
    spreadsheet, so nothing is guessed that the same file in Excel wouldn't
    be. The same file is only sent once (the class plan reads a file more
    than one way)."""
    import hashlib

    key = hashlib.sha256(content).hexdigest()
    if key in _TRANSCRIBED:
        return _TRANSCRIBED[key]
    ext = next(e for e in _MEDIA if filename.lower().endswith(e))
    # A PDF made by software (exported from Excel, aSc, Rivelle) has its
    # text in it: read straight off the page - exact, and seconds even for
    # fifty pages. Only a scan or a photo needs the AI to read it.
    if ext == ".pdf":
        digital = pdf_tables(content)
        if digital:
            _TRANSCRIBED[key] = digital
            return digital
        pages = pdf_page_count(content)
        if pages > _AI_PAGES:
            raise ValueError(f"That PDF is {pages} pages of scanned images, too long to read from pictures. "
                             f"Upload up to {_AI_PAGES} pages at a time, or the Excel or Word file if you have it.")
    engine = ai or LiveAI()
    # A scan of several pages: each page read on its own, side by side. A
    # master sheet's page (forty classes by twenty-four periods, Vatsalya
    # Bharati) is a few thousand cells - two of them in one go is more than
    # one reading can write out, and it came back cut short.
    parts = _pdf_pages(content) if ext == ".pdf" else []
    if len(parts) > 1:
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=min(4, len(parts))) as pool:
            results = list(pool.map(lambda b: engine.transcribe(b, _MEDIA[ext]), parts))
        if any(x == "too_long" for x in results):
            out = "too_long"
        elif any(not isinstance(x, list) for x in results):
            out = None
        else:
            out = [{**t, "title": t.get("title") or f"page {n}"} for n, x in enumerate(results, start=1) for t in x]
    else:
        out = engine.transcribe(content, _MEDIA[ext])
    if out == "too_long":
        raise ValueError("That file has more in it than can be read from a picture in one go. Upload it a few "
                         "pages at a time, or the Excel or Word file if you have it.")
    if out is None:
        raise ValueError("PDFs and photos are read by the AI, which isn't available right now. Upload the "
                         "Excel or Word file if you have it, or try again in a little while.")
    sheets = []
    for n, t in enumerate(out, start=1):
        rows = [[str(c or "").strip() for c in r] for r in t.get("rows") or [] if isinstance(r, list)]
        above = [[str(x).strip()] for x in t.get("lines_above") or [] if str(x).strip()]
        if rows:
            sheets.append((str(t.get("title") or f"table {n}")[:60], above + rows))
    # What the reading gave, in short, so a file that still isn't understood
    # can be looked into from the log: each table's size and first rows.
    logger.warning("smart import transcription of %s: %s", filename,
                [(t, len(rows), max((len(r) for r in rows), default=0), [r[:6] for r in rows[:4]]) for t, rows in sheets])
    if not sheets:
        raise ValueError("Couldn't find a table in that file. If it's a photo, take it straight on, in good "
                         "light, with the whole sheet in the picture.")
    if len(_TRANSCRIBED) > 32:
        _TRANSCRIBED.clear()
    _TRANSCRIBED[key] = sheets
    return sheets


# ------------------------------------------------------- Word documents

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
# "Priya Sharma - Maths, Physics", "Priya Sharma: Maths", "Priya Sharma (Maths)"
_LINE = re.compile(r"^(?:\d+[.)]\s*)?(.+?)\s*(?:\s[-\u2013\u2014]\s|:|\t|\()\s*(.+?)\)?$")


def _text(el) -> str:
    """A paragraph's or cell's text: tabs kept, line breaks as new lines,
    paragraphs on their own lines."""
    paras = []
    for p in el.iter(f"{_W}p"):
        parts = []
        for node in p.iter():
            if node.tag == f"{_W}t" and node.text:
                parts.append(node.text)
            elif node.tag == f"{_W}tab":
                parts.append("\t")
            elif node.tag in (f"{_W}br", f"{_W}cr"):
                parts.append("\n")
        paras.append("".join(parts))
    return "\n".join(paras)


def _table_rows(tbl, merged: bool = False) -> list[list[str]]:
    """merged: the cells a cell spans across are MergedCells (timetables),
    not blanks."""
    rows, above = [], []
    for tr in tbl.findall(f"{_W}tr"):
        row = []
        for tc in tr.findall(f"{_W}tc"):
            pr = tc.find(f"{_W}tcPr")
            span = pr.find(f"{_W}gridSpan") if pr is not None else None
            merge = pr.find(f"{_W}vMerge") if pr is not None else None
            text = _text(tc).strip()
            col = len(row)
            # A cell merged down from the one above ("Priya Sharma" over two
            # subject rows) belongs to every row it covers.
            if merge is not None and merge.get(f"{_W}val") in (None, "continue") and col < len(above):
                text = above[col]
            row.append(text)
            width = int(span.get(f"{_W}val", "1")) if span is not None else 1
            row += [MergedCell(text, 0, k) if merged and text else "" for k in range(1, width)]
        rows.append(row)
        above = row
    return rows


def _list_rows(lines: list[str], kind: str) -> list[list[str]] | None:
    """A list typed as text, one per line: split by tabs, "Name - subjects",
    "Name: subjects", or just names."""
    lines = [ln.strip() for ln in lines if ln.strip()]
    if not lines:
        return None
    tabbed = [ln for ln in lines if "\t" in ln]
    if len(tabbed) >= 0.6 * len(lines):
        return [re.split(r"\t+", ln) for ln in lines]
    pairs = [_LINE.match(ln) for ln in lines]
    second = "Subjects" if kind == "teachers" else "Details"
    if sum(1 for m in pairs if m) >= 0.6 * len(lines):
        # A heading line or title above the list has no separator: dropped.
        return [["Name", second]] + [[m.group(1).strip(), m.group(2).strip()] for m in pairs if m]
    # Just names. A first line like "Subjects" or "List of teachers" is the
    # list's title, not one of them.
    titles = set(SYNONYMS[kind]["name"]) | {"teachers", "subjects", "stafflist", "teacherslist", "subjectlist",
                                             "subjectslist", "listofteachers", "listofsubjects", "ourteachers",
                                             "oursubjects", "teachingstaff"}
    if _key(lines[0]) in titles or _strip_number(_key(lines[0])) in titles:
        lines = lines[1:]
    return [["Name"]] + [[re.sub(r"^\d+[.)]\s*", "", ln)] for ln in lines]


def docx_sheets(content: bytes, kind: str = "teachers") -> list[tuple[str, list[list[str]]]]:
    """A Word document read like a workbook: each table is a sheet (tables
    with the same headings, one per department say, joined into one), and a
    document without tables is read as a list, one per line."""
    import zipfile

    from defusedxml import DefusedXmlException
    from defusedxml.ElementTree import ParseError, fromstring

    check_xlsx(content, what="Word document")
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            xml = archive.read("word/document.xml")
    except KeyError:
        raise ValueError("That file isn't a valid Word document (.docx).") from None
    # A real document never declares a DTD or entities; one that does could
    # expand into gigabytes when read. defusedxml refuses them whatever the
    # file's encoding - looking for the bytes "<!DOCTYPE" missed UTF-16.
    try:
        root = fromstring(xml, forbid_dtd=True)
    except (DefusedXmlException, ParseError):
        raise ValueError("That file isn't a valid Word document (.docx).") from None
    body = root.find(f"{_W}body")
    if body is None:
        raise ValueError("The file has no data in it.")

    tables: list[tuple[str, list[list[str]]]] = []
    lines: list[str] = []
    above: list[str] = []
    for el in body:
        if el.tag == f"{_W}tbl":
            rows = capped(_table_rows(el, merged=kind == "timetable"))
            if not any(any(c for c in r) for r in rows):
                continue
            if kind == "timetable":
                # A timetable's tables all have the same headings (Day, 1, 2,
                # 3...): each stays its own, with the lines above it - the
                # section's name and its class teacher.
                tables.append((f"table {len(tables) + 1} of the document", [[x] for x in above] + rows))
                above = []
                continue
            head = next((r for r in rows if any(r)), [])
            same = next((t for t in tables if next((r for r in t[1] if any(r)), None) == head), None)
            if same is not None and len(head) > 1:
                start = rows.index(head) + 1
                same[1].extend(rows[start:])
            else:
                tables.append((f"table {len(tables) + 1} of the document", rows))
        elif el.tag == f"{_W}p":
            lines += _text(el).split("\n")
            above += [x for x in _text(el).split("\n") if x.strip()]
    if kind == "timetable" and tables and above:
        # Lines after the last table (the subject codes spelt out, the
        # signatures): read with it, below its rows.
        tables[-1][1].extend([[""]] + [[x] for x in above])
    if tables:
        return tables
    rows = _list_rows(capped(lines), kind)
    return [("the document's text", rows)] if rows else []


def _rule_map(headings: list[str], kind: str) -> dict[int, str]:
    lookup = {}
    for field, words in SYNONYMS[kind].items():
        for w in words:
            lookup.setdefault(w, field)
    mapping: dict[int, str] = {}
    for i, h in enumerate(headings):
        k = _key(h)
        if not k:
            continue
        field = lookup.get(k)
        if field is None:
            # "Subject 2" is a numbered copy of a list column; "Teacher 7"
            # is a name in a data row, not a heading.
            stripped = lookup.get(_strip_number(k))
            field = stripped if stripped in LIST_FIELDS else None
        if field is None:
            continue
        if field in mapping.values() and field not in LIST_FIELDS and not (
                kind == "subjects" and field == "name" and _strip_number(k) in _MORE_SUBJECTS):
            continue  # a second "name" column: keep the first
        mapping[i] = field
    return mapping


def _header_row(rows: list[list[str]], kind: str) -> tuple[int, dict[int, str]]:
    """The row among the first ten that matches the most known headings -
    a title like "Staff list 2026-27" above the headings is skipped."""
    best = (0, {}, -1)
    for idx, row in enumerate(rows[:12]):
        if not any(row):
            continue
        m = _rule_map(row, kind)
        score = len(m) + (2 if "name" in m.values() or "first_name" in m.values() else 0)
        if score > best[2]:
            best = (idx, m, score)
    if best[2] <= 0:
        # Nothing recognised: the first row with several filled cells.
        for idx, row in enumerate(rows[:10]):
            if sum(1 for c in row if c) >= 2:
                return idx, {}
        return 0, {}
    return best[0], best[1]


# ---------------------------------------------------------------- the AI

# Marks that mean "yes" under a subject or grade column in a grid layout,
# and the ones that plainly mean "no". Anything else filled in - a tick, a
# number of periods, a section letter - counts as yes.
_NO_MARKS = {"n", "no", "-", "--", "0", "false", "nil", "na", "n/a", "none"}


def _marked(value: str) -> bool:
    v = value.strip().lower()
    return bool(v) and v not in _NO_MARKS


class LiveAI:
    """The two questions the importer asks the AI. Each sees only a small
    piece of the sheet; each returns None when there's no API key or the
    call fails, and the importer carries on with its rules."""

    def _ask(self, tool: dict, prompt: str, max_tokens: int = 1200):
        if not settings.anthropic_api_key:
            return None
        try:
            import anthropic
        except ImportError:
            return None
        try:
            client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
            response = client.messages.create(
                model=settings.llm_model, max_tokens=max_tokens, tools=[tool],
                tool_choice={"type": "tool", "name": tool["name"]},
                messages=[{"role": "user", "content": prompt}],
            )
            for block in response.content:
                if block.type == "tool_use":
                    return block.input
        except Exception:  # noqa: BLE001 - the rules still stand
            logger.exception("smart import AI call failed (%s)", tool["name"])
        return None

    def transcribe(self, content: bytes, media_type: str) -> list[dict] | None:
        """Every table in a PDF or photo, cell by cell, as written:
        [{"title", "lines_above": [...], "rows": [[...]]}]."""
        if not settings.anthropic_api_key:
            return None
        try:
            import base64

            import anthropic
        except ImportError:
            return None
        tool = {
            "name": "write_out_tables",
            "description": "Write out every table in the document exactly as it is printed.",
            "input_schema": {
                "type": "object",
                "properties": {"tables": {"type": "array", "items": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "lines_above": {"type": "array", "items": {"type": "string"}},
                        "rows": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}},
                    },
                    "required": ["lines_above", "rows"],
                }}},
                "required": ["tables"],
            },
        }
        kind = "document" if media_type == "application/pdf" else "image"
        block = {"type": kind, "source": {"type": "base64", "media_type": media_type,
                                          "data": base64.b64encode(content).decode()}}
        prompt = (
            "This is a school's timetable, staff list, subject list or similar. Write out every table in it, "
            "cell by cell, exactly as printed: the same words, abbreviations and spellings, nothing corrected, "
            "expanded or explained. One row per printed row, every cell in its column - an empty cell is \"\". "
            "A cell merged across several columns or rows: its text in the first, \"\" in the rest. A cell "
            "with two lines (a subject over a teacher): both, separated by a newline. Under lines_above, put "
            "the lines of text printed just above that table (its title, the class, the class teacher, a key "
            "such as \"(VI L1- TAM/HIN)\"), in order. Several tables on a page are separate tables. If the "
            "photo is tilted or a word is hard to read, write what is most likely printed. Write out every "
            "row and every cell, however many there are: never shorten, summarise, skip rows or write \"...\"."
        )
        try:
            client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
            # Streamed: a dense page (a master sheet) writes out more than a
            # plain request may wait for.
            with client.messages.stream(
                model=settings.llm_model, max_tokens=32000, tools=[tool],
                tool_choice={"type": "tool", "name": tool["name"]},
                messages=[{"role": "user", "content": [block, {"type": "text", "text": prompt}]}],
            ) as stream:
                response = stream.get_final_message()
            if getattr(response, "stop_reason", None) == "max_tokens":
                logger.warning("smart import transcription ran out of room (%s)", media_type)
                return "too_long"
            for b in response.content:
                if b.type == "tool_use":
                    tables = b.input.get("tables")
                    return tables if isinstance(tables, list) else None
        except Exception:  # noqa: BLE001 - said to the school as "not available right now"
            logger.exception("smart import AI transcription failed")
        return None

    def columns(self, headings: list[str], samples: list[list[str]], kind: str,
                school_subjects: list[str]) -> dict | None:
        """{"layout": "rows" | "teachers_across", "columns": {index: field}}"""
        fields = FIELDS[kind]
        listing = "\n".join(
            f"{i}: heading {h!r}, e.g. " + ", ".join(repr(r[i]) for r in samples if i < len(r) and r[i])[:240]
            for i, h in enumerate(headings)
        )
        tool = {
            "name": "read_sheet",
            "description": "Say how the sheet is laid out and what each column holds.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "layout": {"type": "string", "enum": ["rows", "teachers_across"]},
                    "columns": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "index": {"type": "integer"},
                                "field": {"type": "string", "enum": [*fields, "ignore"]},
                            },
                            "required": ["index", "field"],
                        },
                    },
                },
                "required": ["layout", "columns"],
            },
        }
        layouts = (
            "\nLayout: 'rows' if each row is one teacher (the usual case, including grids where each subject "
            "or class has its own column); 'teachers_across' if the teachers' names run along the top as column "
            "headings and subjects or classes run down the side."
            if kind == "teachers" else "\nLayout: always 'rows'."
        )
        prompt = (
            f"A school uploaded its {kind} list. Say what each column holds, using one of these fields, or "
            "'ignore' for anything else (serial numbers, phone numbers, remarks, the class a teacher is in "
            "charge of as class teacher, a teacher's own qualifications...). Judge by the sample values as "
            "well as the heading.\n"
            + "\n".join(f"- {f}: {d}" for f, d in fields.items())
            + layouts
            + (f"\nThe school's subjects so far: {', '.join(school_subjects)}." if school_subjects else "")
            + "\n\nColumns:\n" + listing
        )
        out = self._ask(tool, prompt)
        if not out:
            return None
        cols = {}
        for c in out.get("columns", []):
            i, f = c.get("index"), c.get("field")
            if isinstance(i, int) and 0 <= i < len(headings) and (f in fields or f == "ignore"):
                cols[i] = f
        layout = out.get("layout") if out.get("layout") in ("rows", "teachers_across") else "rows"
        return {"layout": layout, "columns": cols}

    def values(self, subject_items: list[str], grade_items: list[str],
               school_subjects: list[str], school_grades: list[str]) -> dict | None:
        """{"subjects": {item: [names]}, "grades": {item: [school grades]}}"""
        if not subject_items and not grade_items:
            return {"subjects": {}, "grades": {}}
        pair = {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"item": {"type": "string"}, "means": {"type": "array", "items": {"type": "string"}}},
                "required": ["item", "means"],
            },
        }
        tool = {
            "name": "match_values",
            "description": "Say what each value from the sheet means.",
            "input_schema": {
                "type": "object",
                "properties": {"subjects": pair, "grades": pair},
                "required": ["subjects", "grades"],
            },
        }
        prompt = (
            "These values come from a school's spreadsheet of teachers.\n\n"
            "SUBJECTS. For each value, list the subject(s) it means. Use the school's own name when it is the "
            "same subject (\"Maths\", \"Math\" -> \"Mathematics\" if that is the school's name); otherwise a "
            "clean, properly capitalised name, and the same name every time the same subject appears. A value "
            "can name several (\"Maths and Physics\") or none (\"-\", \"NA\"): then give []. Keep subjects "
            "the school keeps apart apart (English Language and English Literature are two). Every value is a "
            "period on the timetable: never fold one into another subject. A lab, a practical or a skill is its "
            "own subject - \"Physics Lab\" stays Physics Lab, \"Mental Maths\" stays Mental Maths, \"Science "
            "Prac\" is Science Practical, \"Reading\", \"Cursive\", \"Assembly\" and \"Library\" stay "
            "as they are. Only spellings and short forms of the same name are the same subject.\n"
            f"School's subjects: {', '.join(school_subjects) or '(none yet)'}\n"
            f"Values: {json.dumps(subject_items, ensure_ascii=False)}\n\n"
            "GRADES. For each value, list which of the school's grades it means (\"IX\" or \"Std 9\" -> "
            "\"Grade 9\", \"6 to 8\" -> three grades, \"Primary\" -> the school's primary grades). Only "
            "the school's exact grade names; [] if it doesn't name any.\n"
            f"School's grades: {', '.join(school_grades) or '(none yet)'}\n"
            f"Values: {json.dumps(grade_items, ensure_ascii=False)}"
        )
        out = self._ask(tool, prompt, max_tokens=2500)
        if not out:
            return None
        grades_ok = set(school_grades)
        subjects = {}
        for p in out.get("subjects", []):
            item, means = p.get("item"), p.get("means")
            if isinstance(item, str) and isinstance(means, list):
                subjects[item] = [m.strip() for m in means if isinstance(m, str) and m.strip() and len(m) <= 60]
        grades = {}
        for p in out.get("grades", []):
            item, means = p.get("item"), p.get("means")
            if isinstance(item, str) and isinstance(means, list):
                grades[item] = [m for m in means if m in grades_ok]
        return {"subjects": subjects, "grades": grades}


# ------------------------------------------------------- reading the sheet

# Short forms read without the AI, as a fallback. Keyed by a subject's
# letters only; a value matches a school subject when both reduce to the
# same key.
_SUBJECT_ALIASES = {
    "math": "math", "maths": "math", "mathematics": "math",
    "bio": "biology", "biology": "biology",
    "phy": "physics", "physics": "physics",
    "chem": "chemistry", "chemistry": "chemistry",
    "cs": "computer", "comp": "computer", "computer": "computer", "computers": "computer",
    "computerscience": "computer", "computerapplications": "computer",
    "sst": "social", "socialstudies": "social", "socialscience": "social", "sscience": "social",
    "evs": "evs", "environmentalstudies": "evs", "environmentalscience": "evs",
    "pe": "pe", "pt": "pe", "physicaleducation": "pe", "games": "pe", "sports": "pe", "ped": "pe",
    "phyedu": "pe", "pted": "pe", "ptgames": "pe", "physicaltraining": "pe",
    "gk": "gk", "generalknowledge": "gk",
    "englit": "englit", "englishlit": "englit", "englishliterature": "englit", "lit": "englit",
    "englang": "englang", "englishlang": "englang", "englishlanguage": "englang",
    "enggram": "enggram", "englishgrammar": "enggram", "grammar": "enggram",
    "lib": "library", "library": "library",
    "hist": "history", "his": "history", "history": "history",
    "geo": "geography", "geog": "geography", "geography": "geography",
    "civ": "civics", "civics": "civics",
    "histciv": "histciv", "historycivics": "histciv", "historyandcivics": "histciv",
    "eco": "economics", "econ": "economics", "economics": "economics",
    "acc": "accounts", "accts": "accounts", "accounts": "accounts", "accountancy": "accounts",
    "bst": "business", "bstudies": "business", "businessstudies": "business",
    # "Com" alone is Computer in a primary table and Commerce in Class 11: not guessed.
    "comm": "commerce", "comstudies": "commerce", "commercestudies": "commerce", "commerce": "commerce",
    "sci": "science", "science": "science",
    "sciprac": "sciprac", "scienceprac": "sciprac", "sciencepractical": "sciprac", "sciencepracticals": "sciprac",
    "lifeskill": "lifeskills", "lifeskills": "lifeskills",
    "writingskill": "writing", "writingskills": "writing",
    "art": "art", "arts": "art", "artandcraft": "art", "artcraft": "art",
    "eng": "english", "engl": "english", "english": "english", "bioscience": "biology", "biosci": "biology",
    "social": "social", "supw": "supw",
    "hin": "hindi", "hindi": "hindi", "tam": "tamil", "tamil": "tamil", "kan": "kannada", "kannada": "kannada",
    "tel": "telugu", "telugu": "telugu", "mal": "malayalam", "malayalam": "malayalam", "skt": "sanskrit",
    "sans": "sanskrit", "sanskrit": "sanskrit", "fre": "french", "french": "french",
    "mat": "math", "mths": "math", "soc": "social", "socsci": "social", "game": "pe",
    "robo": "robotics", "robotics": "robotics", "robotic": "robotics", "ai": "ai", "artificialintelligence": "ai",
    "acco": "accounts", "bs": "business", "ip": "ip", "informaticspractices": "ip",
    "2ln": "lang2", "secondlanguage": "lang2", "2ndlanguage": "lang2", "3ln": "lang3", "thirdlanguage": "lang3",
    "3rdlanguage": "lang3", "read": "reading", "reading": "reading", "lis": "listening", "listening": "listening", "speak": "speaking", "speaking": "speaking",
    # Short forms Indian schools use, CBSE, ICSE and state boards alike.
    "ssc": "social", "ssci": "social", "socsc": "social", "socstudies": "social",
    "gensci": "science", "gensc": "science", "genscience": "science", "generalscience": "science",
    "libraryperiod": "library", "libperiod": "library",
    "envstudies": "evs", "envsc": "evs",
    "compsc": "computer", "compsci": "computer",
    "ct": "ctp", "ctp": "ctp", "classteacher": "ctp", "classteacherperiod": "ctp", "ctperiod": "ctp",
    "ve": "valueed", "valueed": "valueed", "valueeducation": "valueed", "moralscience": "valueed",
    "moraled": "valueed", "moraleducation": "valueed",
    "we": "supw", "workeducation": "supw", "workexperience": "supw", "workexp": "supw", "worked": "supw",
    "mus": "music", "music": "music", "dance": "dance", "yoga": "yoga",
    "drawing": "art", "finearts": "art", "fineart": "art", "draw": "art",
    "pet": "pe", "phe": "pe", "hpe": "pe", "healthandphysicaleducation": "pe", "physicalandhealtheducation": "pe",
    "acct": "accounts", "accy": "accounts", "che": "chemistry",
    "psy": "psychology", "psych": "psychology", "psychology": "psychology",
    "polsc": "polsci", "polsci": "polsci", "politicalscience": "polsci",
    "urdu": "urdu", "marathi": "marathi", "mar": "marathi", "bengali": "bengali", "beng": "bengali",
    "punjabi": "punjabi", "pun": "punjabi", "gujarati": "gujarati", "guj": "gujarati", "odia": "odia",
    "german": "german", "ger": "german", "spanish": "spanish", "spa": "spanish",
    "abacus": "abacus", "happiness": "happiness", "happinessclass": "happiness",
    "secondlang": "lang2", "2ndlang": "lang2", "iilang": "lang2", "thirdlang": "lang3", "3rdlang": "lang3",
    "iiilang": "lang3",
}

# A clean name for a known subject the school doesn't have yet, so "PT",
# "Games" and "P.Ed" all arrive as one "Physical Education".
_CONCEPT_NAMES = {
    "math": "Maths", "biology": "Biology", "physics": "Physics", "chemistry": "Chemistry",
    "computer": "Computer Science", "social": "Social Studies", "evs": "Environmental Studies",
    "pe": "Physical Education", "gk": "General Knowledge", "englit": "English Literature",
    "englang": "English Language", "enggram": "English Grammar", "library": "Library", "history": "History",
    "geography": "Geography", "civics": "Civics", "histciv": "History & Civics", "economics": "Economics",
    "accounts": "Accountancy", "business": "Business Studies", "commerce": "Commerce", "science": "Science",
    "sciprac": "Science Practical", "lifeskills": "Life Skills", "writing": "Writing Skills", "art": "Art",
    "english": "English", "hindi": "Hindi", "tamil": "Tamil", "kannada": "Kannada", "telugu": "Telugu",
    "malayalam": "Malayalam", "sanskrit": "Sanskrit", "french": "French", "robotics": "Robotics",
    "ai": "Artificial Intelligence", "ip": "Informatics Practices", "reading": "Reading", "listening": "Listening",
    "speaking": "Speaking", "lang2": "2nd Language", "lang3": "3rd Language",
    "ctp": "Class Teacher Period", "valueed": "Value Education", "supw": "SUPW", "music": "Music",
    "dance": "Dance", "yoga": "Yoga", "psychology": "Psychology", "polsci": "Political Science", "urdu": "Urdu",
    "marathi": "Marathi", "bengali": "Bengali", "punjabi": "Punjabi", "gujarati": "Gujarati", "odia": "Odia",
    "german": "German", "spanish": "Spanish", "abacus": "Abacus", "happiness": "Happiness Class",
}


_FULL_KEY = {}
for _k, _c in _SUBJECT_ALIASES.items():
    if len(_k) > len(_FULL_KEY.get(_c, "")):
        _FULL_KEY[_c] = _k


def _concept(name: str) -> str:
    k = _key(name)
    return _SUBJECT_ALIASES.get(k, k)


# Spelt out in full, these stay apart from the plain subject in one file:
# "Computer" (Classes 1-8) and "Computer Science" (CBSE 083, Classes 11-12)
# are two subjects with two teachers. A short code ("CS", "COMP") still
# joins whichever the file spells out.
_OWN_IN_A_FILE = {"computerscience": "computerscience", "compsci": "computerscience", "compsc": "computerscience"}


def _file_concept(name: str) -> str:
    return _OWN_IN_A_FILE.get(_key(name)) or _concept(name)


def _best_spelling(spellings: list[str]) -> str:
    """"Maths" over "Math", "Art" over "ART", "Computer" over "computer"."""
    return max(spellings, key=lambda x: (not x.isupper() or len(x) <= 3, not x.islower(), len(x), x))


def _school_meaning(meaning: str, school_subjects: list[str]) -> str:
    """A confirmed short form's subject as the school spells it now."""
    for s in school_subjects:
        if _key(s) == _key(meaning):
            return s
    c = _concept(meaning)
    return next((s for s in school_subjects if _concept(s) == c), meaning)


def _rule_subjects(items: list[str], school_subjects: list[str],
                   aliases: dict[str, str] | None = None, ambiguous_as_typed: bool = False) -> dict[str, list[str]]:
    """What each subject value means, without the AI. `aliases`: the short
    forms this school confirmed before ({key: name}), read first.
    ambiguous_as_typed (a subject list): "Lit", "Sci", "Com" are kept as
    typed - they name more than one subject."""
    aliases = aliases or {}

    def concept(x):
        # A subject list's own readings first; "" means its own subject, as typed.
        if ambiguous_as_typed and _key(x) in _LIST_READINGS:
            return _LIST_READINGS[_key(x)] or _key(x)
        return _concept(x)

    by_concept = {_concept(s): s for s in school_subjects}
    out, new_by_concept = {}, {}
    for item in items:
        if ambiguous_as_typed and _key(item) in _AMBIGUOUS and _key(item) not in aliases:
            out[item] = [item.strip()]
    for item in items:
        if item in out:
            continue
        if _key(item) in aliases:
            out[item] = [_school_meaning(aliases[_key(item)], school_subjects)]
    for item in items:
        c = concept(item)
        if c and c not in by_concept and item not in out:
            new_by_concept.setdefault(c, []).append(item.strip())
    for item in items:
        if item in out:
            continue
        c = concept(item)
        if not c:
            out[item] = []
        elif c in by_concept:
            out[item] = [by_concept[c]]
        else:
            # Two spellings of one new subject become one.
            # The sheet's own full name ("Mathematics") if it has one, else a
            # clean one for the short forms ("PT", "Games" -> Physical Education).
            full = [x for x in new_by_concept[c] if _key(x) == _FULL_KEY.get(c)]
            best = _best_spelling(full) if full else (_CONCEPT_NAMES.get(c) or _best_spelling(new_by_concept[c]))
            # "PHYSICS" typed in capitals arrives as "Physics".
            if best.isupper() and len(best) > 3 and _CONCEPT_NAMES.get(c):
                best = _CONCEPT_NAMES[c]
            out[item] = [best]
    return out


# A subject list's own readings, over the shared table: Computer
# Applications is its own CBSE subject beside Computer Science (asked about,
# see _same_root), and "Health & PE" is Physical Education.
_LIST_READINGS = {"computerapplications": "", "healthpe": "pe", "healthandpe": "pe", "healthphysicaledu": "pe",
                  "healthandphysicaledu": "pe", "healthphysicaleducation": "pe"}

# Short forms that name more than one subject - "Com" is Computer or
# Commerce, "Lit" which literature, "Sci" in Class 11 a stream: on a subject
# list never read by rule, only asked about.
_AMBIGUOUS = {"com", "lit", "sci", "sc", "lang", "prac", "act", "lab", "gen"}
# Usually the same subject, not always ("Games" beside "PE", "Drawing"
# beside "Art", "Moral Science" beside "Value Education"): on a subject list
# the rules' reading is a suggestion the school says yes to.
_SOFT = {"games", "game", "drawing", "draw", "drg", "moralscience", "moraled", "moraleducation", "artandcraft",
         "artcraft"}
# A language slot, not one subject: which languages fill it is the school's.
_SLOTS = {"lang2", "lang3"}
# What makes a subject its own beside one with the same first word:
# "English Literature" and "Science Practical" aren't English and Science.
_OWN_WORDS = ("lab", "prac", "mental", "applied", "remedial", "activ", "club", "project", "gram", "lit")


def _same_root(sheet: str, here: str) -> bool:
    """"Hindi Course-B", "Mathematics (Standard)", "Music (Vocal)", "English
    Core", "Computer Applications" beside the school's Hindi, Mathematics,
    Music, English, Computer Science: perhaps the same subject, perhaps not -
    the school's to say. Not "English Literature" or "Hindi II"."""
    a, b = _norm(sheet), _norm(here)
    wa, wb = re.findall(r"[a-z0-9]+", a), re.findall(r"[a-z0-9]+", b)
    if a == b or not wa or not wb or wa[0] != wb[0] or _variants(a, b):
        return False
    rest = [w for w in wa if w not in wb]
    if not rest or any(w in ("ii", "iii", "2", "3") or w.startswith(_OWN_WORDS) for w in rest):
        return False
    return True


def _subject_parts(cell: str) -> list[str]:
    """A subject list's cell as its subjects: split at "/" and ",", and at
    "&", "+" or "and" only when every part is a subject on its own - "Maths
    & Physics" is two, "Art & Craft", "Health & PE" and "English Language &
    Literature" are one."""
    out = []
    for part in _split_subjects(cell, seps="/,"):
        pieces = [x.strip(" .-") for x in re.split(r"\s*[&+]\s*|\s+and\s+", part) if x.strip(" .-")]
        if len(pieces) > 1 and all(_known(x) and _key(x) not in _AMBIGUOUS for x in pieces):
            out += pieces
        else:
            out.append(part)
    return out


# Words that make a period its own subject: "Physics Lab" is not Physics.
_OWN_PERIOD = ("lab", "prac", "practical", "mental", "reading", "cursive", "writing", "handwriting", "spelling",
               "dictation", "phonics", "activity", "club", "remedial", "project", "assembly", "library", "skill",
               "grammar", "gram", "oral", "speaking", "lit", "lang")
_NOTHING = {"", "-", "--", "na", "nil", "none", "nan", "x"}


def _concepts(text: str) -> set[str]:
    return {_concept(w) for w in re.split(r"[^A-Za-z0-9]+", text) if _concept(w)}


def _known(text: str) -> set[str]:
    """The subjects the rules recognise in a name, as a whole or word by
    word: "History & Civics" -> history, civics and History & Civics."""
    found = {_SUBJECT_ALIASES[k] for k in [_key(text), *(_key(w) for w in re.split(r"[^A-Za-z0-9]+", text))]
             if k in _SUBJECT_ALIASES}
    return found


def _checked(item: str, means: list[str], by_rule: list[str], keep_known: bool = False) -> list[str]:
    """The AI's reading of a subject value, unless it folded the value into
    another subject ("Physics Lab" -> Physics, "Mental Maths" -> Maths) or
    dropped a real one. Then the rules' reading stands.

    keep_known (a subject list): a subject the rules know by name is never
    read as a different one - "Physics" as Science, "Geography" as Social
    Science, "Chemistry Practical" as Science Practical. Related isn't the
    same: a school may keep both, and on a subject list it usually does."""
    if not means:
        return [] if _key(item) in _NOTHING else by_rule
    if keep_known and _known(item) - set().union(*(_known(m) for m in means)):
        return by_rule
    mine = _concepts(item)
    theirs = set().union(*(_concepts(m) for m in means))
    # Part of the name dropped: the AI's answer is a smaller piece of it.
    if theirs and theirs < mine:
        return by_rule
    words = [w for w in re.split(r"[^a-z]+", item.lower()) if w]
    kept = " ".join(means).lower()
    for w in words:
        if w in _OWN_PERIOD or any(w.startswith(o) and len(o) >= 4 for o in _OWN_PERIOD):
            # "Prac" -> "Practical", "Gram" -> "Grammar" are fine; losing it is not.
            if w not in kept and not any(o in kept for o in _OWN_PERIOD if o.startswith(w) or w.startswith(o)):
                return by_rule
    return means


def _split_items(cell: str) -> list[str]:
    return [p.strip() for p in re.split(r"[;,/\n]", cell) if p.strip()]


def _rule_marks(headings, body, mapping, school_subjects, school_grades) -> dict[int, str]:
    """Without the AI: a grid with a column per subject or grade, found by
    headings that are the school's subjects or grades over columns of short
    marks."""
    from app.services.bulk_import import _resolve_grades

    concepts = {_concept(x) for x in school_subjects} | set(_SUBJECT_ALIASES.values())
    out = dict(mapping)
    for i, h in enumerate(headings):
        if i in out or not h:
            continue
        values = [r[i].strip() for r in body if i < len(r) and r[i].strip()]
        if not values or sum(1 for v in values if len(v) <= 3) < 0.8 * len(values):
            continue
        if _concept(h) in concepts:
            out[i] = "subject_mark"
        elif school_grades and _resolve_grades(h, school_grades)[0]:
            out[i] = "grade_mark"
    return out


def _transpose(rows: list[list[str]], start: int) -> list[list[str]]:
    """Teachers across the top: turn the sheet so each teacher is a row."""
    block = [r for r in rows[start:] if any(r)]
    width = max(len(r) for r in block)
    block = [r + [""] * (width - len(r)) for r in block]
    return [list(col) for col in zip(*block)]


# ------------------------------------------------- one small table per class

# The commonest staff sheet in Indian schools: for each class a little table
# - a label ("CLASS 6-AB"), then Subjects | Periods | Teacher, then a Total -
# several side by side and several stacked. Read as one big table it gives
# "Total" and "CLASS 6-AB" as subjects and misses every table but the first.

_SUBJECT_HEADS = {"subjects", "subject", "subjectname", "nameofsubject", "nameofthesubject", "subjectsoffered"}
_TEACHER_HEADS = {"teacher", "teachers", "teachername", "faculty", "staff", "subjectteacher", "nameofteacher"}
_PERIOD_HEADS = {"periods", "period", "periodsperweek", "noofperiods", "periodsweek", "pds", "load"}
_CLASS_LABEL = re.compile(r"^\s*(?:class|grade|std\.?|standard)\b(?!\s*teacher)", re.I)
# What a sheet says about itself, above or below the list.
_SHEET_DETAILS = {
    "schoolyear", "academicyear", "year", "session", "academicsession", "term", "schoolterm", "semester",
    "school", "schoolname", "nameofschool", "branch", "campus", "date", "preparedby", "checkedby", "approvedby",
    "principal", "headmistress", "headmaster", "coordinator", "signature", "remarks", "remark", "note", "notes",
    "timetable", "timetableincharge", "effectivefrom", "wef", "updatedon", "version", "page",
}
_WEEKDAYS = {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
             "mon", "tue", "tues", "wed", "thu", "thur", "thurs", "fri", "sat", "sun", "day"}
_NOT_A_TEACHER = {"classteacher", "ct", "tbd", "tba", "vacant", "new", "newteacher", "none", "na", "nil", "all",
                  "allteachers"}


# A name ending in a short form's full stop: "G.K.", "P.E.", "S.St.", "Value Edu.".
_ABBREV_END = re.compile(r"(?:^|[\s&/(-])(?:(?:[A-Za-z]{1,3}\.){1,4}|[A-Za-z]{2,5}\.)$")


def is_label(text: str, short_ok: bool = False) -> bool:
    """A heading, total, class label or note, never a subject or teacher.
    short_ok (subject names): "G.K." and "Value Edu." end in a short form's
    full stop, not a sentence's."""
    t = text.strip()
    k = _key(t)
    if not k or k.isdigit():
        return True
    if k in _SUBJECT_HEADS | _TEACHER_HEADS | _PERIOD_HEADS | {"name", "names", "sno", "srno", "slno"}:
        return True
    if k.startswith("total") or k in ("grandtotal", "sum"):
        return True
    if _CLASS_LABEL.match(t):
        return True
    # Form fields at the top of a sheet: "School Year:", "Term: 1".
    if t.endswith(":") or re.match(r"^[^:]{2,30}:\s*\S", t) and _key(t.split(":")[0]) in _SHEET_DETAILS:
        return True
    if k in _SHEET_DETAILS:
        return True
    # A sentence: "Science Practical periods should be together".
    return len(t.split()) >= 5 or (t.endswith(".") and not (short_ok and _ABBREV_END.search(t)))


def _grade_of(label: str) -> str | None:
    """"CLASS 6-AB" -> "6", "Class 9 (Sci)" -> "9", "Std IX" -> "IX"."""
    m = re.search(r"(?:class|grade|std\.?|standard)\s*[-:]?\s*(\d{1,2}|[ivx]{1,4})\b", label, re.I)
    if m:
        return m.group(1).upper() if not m.group(1).isdigit() else m.group(1)
    m = re.search(r"\b(\d{1,2})\b", label)
    return m.group(1) if m else None


def _class_tables(rows: list[list[str]], short_ok: bool = False) -> list[dict]:
    """Every Subjects | (Periods) | Teacher table in a sheet, with the label
    above it and the rows under it."""
    def cell(r, c):
        return rows[r][c].strip() if r < len(rows) and c < len(rows[r]) else ""

    anchors = []
    for r, row in enumerate(rows):
        # A finished timetable - Monday | Tuesday … with Teacher | Subject
        # under each day - repeats the heading across the row. Not a list.
        # Side-by-side lists each have their own Periods column; a timetable
        # has one Period column for the whole row.
        heads = sum(1 for v in row if _key(v) in _SUBJECT_HEADS)
        if heads >= 3 and sum(1 for v in row if _key(v) in _PERIOD_HEADS) < heads / 2:
            continue
        for c, v in enumerate(row):
            if _key(v) not in _SUBJECT_HEADS:
                continue
            near = {_key(cell(r, c + d)): c + d for d in (1, 2, 3)}
            tea = next((i for k, i in near.items() if k in _TEACHER_HEADS), None)
            per = next((i for k, i in near.items() if k in _PERIOD_HEADS), None)
            if tea is not None or per is not None:
                anchors.append((r, c, per, tea))
    tables = []
    for n, (r, c, per, tea) in enumerate(anchors):
        label = ""
        for up in (1, 2, 3):
            if r - up < 0:
                break
            found = next((cell(r - up, cc) for cc in range(c, (tea or per or c) + 1) if cell(r - up, cc)), "")
            if found:
                label = found
                break
        items, blanks = [], 0
        for rr in range(r + 1, len(rows)):
            subj = cell(rr, c)
            teacher = cell(rr, tea) if tea is not None else ""
            k = _key(subj)
            if k in _SUBJECT_HEADS or _CLASS_LABEL.match(subj) or k.startswith("total"):
                break
            if not subj and not teacher:
                blanks += 1
                if blanks >= 2:
                    break
                continue
            blanks = 0
            if subj and not is_label(subj, short_ok):
                items.append((subj, cell(rr, per) if per is not None else "", teacher))
        if _key(label) in _WEEKDAYS:
            continue
        tables.append({"label": label or f"table {n + 1}", "items": items})
    return [t for t in tables if t["items"]]


def _class_score(tables: list[dict]) -> int:
    """How much a sheet looks like a list per class: rows under tables whose
    label names a class count; a sheet of unlabelled tables counts less."""
    return sum(len(t["items"]) * (2 if _CLASS_LABEL.match(t["label"]) or _grade_of(t["label"]) else 1)
               for t in tables)


# ------------------------------------------- allotment grids and side blocks
#
# Two more ways schools write the same plan, with numbers instead of a
# Periods column:
#
#   a grid      CLASS | ENG | TAMIL | MAT | ... | TOTAL     (classes down,
#               VI    | 3+3 | 4     | 6   | ... | 40         subjects across)
#               - or the other way round, subjects down and classes across;
#   side blocks GRADE XI AND XII                            (a column of
#               NEET     |   | JEE       |   | CUET  |       subjects and a
#               ENGLISH  | 4 | ENGLISH   | 4 | ENG   | 7     column of numbers,
#               PHYSICS  | 9 | PHYSICS   | 9 | ECO   | 8     one pair per class)
#
# Both come out as the same class tables as above (label, then subject,
# periods, teacher - no teacher here), so everything downstream reads them.

_COUNT = re.compile(r"^\s*\d{1,2}(?:\s*\+\s*\d{1,2})*\s*$")
_EMPTY = re.compile(r"^\s*(?:-+|–|—|nil|na|n/a|x)?\s*$", re.I)
_ROMAN_N = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9, "x": 10,
            "xi": 11, "xii": 12}
_EARLY_N = {"kg", "lkg", "ukg", "nursery", "prekg", "pp1", "pp2", "playgroup", "prep"}


def count_of(cell: str) -> int:
    """"6" -> 6, "3+3" -> 6, "-" -> 0."""
    if not _COUNT.match(cell or ""):
        return 0
    return sum(int(x) for x in re.findall(r"\d+", cell))


def _countish(cell: str) -> bool:
    return bool(_COUNT.match(cell)) or bool(_EMPTY.match(cell))


def _class_token(text: str) -> tuple[str, str] | None:
    """The class a label names, and what else it says: "N/J VIII" -> ("VIII",
    "N/J"); "Class 6" -> ("6", ""); "CUET X" -> ("X", "CUET"); "Maths" -> None."""
    words = re.split(r"\s+", re.sub(r"(?i)\b(class|grade|std\.?|standard)\b", " ", text).strip())
    for i, w in enumerate(words):
        k = w.strip(".-:()").lower()
        if k in _ROMAN_N or (k.isdigit() and 1 <= int(k) <= 12) or k in _EARLY_N:
            rest = " ".join(words[:i] + words[i + 1:]).strip(" -:()")
            return w.strip(".-:()").upper() if not k.isdigit() else k, rest
    return None


def _class_label(text: str) -> str:
    """A grid's row label as a class table label the class plan reads:
    "N/J VIII" -> "Class VIII (N/J)"."""
    tok = _class_token(text)
    if not tok:
        return text.strip()
    grade, rest = tok
    return f"Class {grade} ({rest})" if rest else f"Class {grade}"


def _grid(rows: list[list[str]], short_ok: bool = False) -> list[dict]:
    """A heading row of subjects (or classes) over rows of counts."""
    best: list[dict] = []
    for h, head in enumerate(rows):
        # "Subject | 3 | 4 | 5 ..." - classes across the top written as bare numbers.
        nums = [c for c in range(1, len(head)) if re.fullmatch(r"\d{1,2}", head[c].strip())
                and 1 <= int(head[c]) <= 12]
        if len(nums) >= 3 and (_key(head[0]) in _SUBJECT_HEADS or _key(head[0]) in ("nameofsubject", "class")):
            head = [f"Class {v.strip()}" if c in nums else v for c, v in enumerate(head)]
        cols = [c for c in range(1, len(head)) if head[c].strip() and not _COUNT.match(head[c])]
        if len(cols) < 3:
            continue
        body = []
        for r in range(h + 1, len(rows)):
            row = rows[r]
            first = row[0].strip() if row else ""
            cells = [row[c].strip() if c < len(row) else "" for c in cols]
            filled = [v for v in cells if v]
            if not first and not filled:
                continue
            numbers = [v for v in cells if _COUNT.match(v)]
            # A subject only one class has ("Robotics | | | 1") has one number.
            if first and numbers and (len(numbers) >= 2 or len(body) >= 2) and all(_countish(v) for v in cells):
                body.append((first, cells))
            else:
                break
        if len(body) < 2:
            continue
        heads = [head[c].strip() for c in cols]
        # Classes across the top and subjects down the side: the other way round.
        across = sum(1 for x in heads if _class_token(x)) > len(heads) / 2 and \
            sum(1 for f, _ in body if _class_token(f)) < len(body) / 2
        tables = []
        if across:
            for j, cls in enumerate(heads):
                if is_label(cls) and not _class_token(cls):
                    continue
                items = [(subj, cells[j], "") for subj, cells in body
                         if count_of(cells[j]) and not is_label(subj, short_ok)]
                if items:
                    tables.append({"label": _class_label(cls), "items": items})
        else:
            for cls, cells in body:
                if _key(cls).startswith("total"):
                    continue
                items = [(heads[j], v, "") for j, v in enumerate(cells)
                         if count_of(v) and not is_label(heads[j], short_ok)]
                if items:
                    tables.append({"label": _class_label(cls), "items": items})
        if sum(len(t["items"]) for t in tables) > sum(len(t["items"]) for t in best):
            best = tables
    return best


def _side_blocks(rows: list[list[str]], short_ok: bool = False) -> list[dict]:
    """Pairs of columns - a subject, then its number - one pair per class or
    stream, with the stream's name above it and the classes in a title."""
    width = max((len(r) for r in rows), default=0)

    def cell(r, c):
        return rows[r][c].strip() if r < len(rows) and c < len(rows[r]) else ""

    pairs = []
    for c in range(width - 1):
        # A class label with a number beside it ("VI | 6") is a grid's row, not a subject.
        hits = [r for r in range(len(rows)) if cell(r, c) and not _COUNT.match(cell(r, c))
                and _COUNT.match(cell(r, c + 1)) and not is_label(cell(r, c), short_ok)
                and not (_class_token(cell(r, c)) and len(cell(r, c).split()) <= 2)]
        if len(hits) >= 3:
            pairs.append((c, hits))
    if not pairs:
        return []
    # Classes the blocks are for, from a title above them: "GRADE XI AND XII".
    top = min(h[0] for _, h in pairs)
    title_classes: list[str] = []
    for r in range(top):
        for w in re.split(r"[\s,&/–—-]+", " ".join(rows[r])):
            k = w.strip(".:()").lower()
            if (k in _ROMAN_N or (k.isdigit() and 1 <= int(k) <= 12)) and w.upper() not in title_classes:
                title_classes.append(w.strip(".:()").upper())
    tables = []
    first_col = pairs[0][0]
    for c, hits in pairs:
        stream = ""
        for r in range(hits[0] - 1, -1, -1):
            if cell(r, c) and not cell(r, c + 1):
                stream = cell(r, c)
                break
        items = []
        for r in range(hits[0], max(hits) + 2):
            name, n = cell(r, c), cell(r, c + 1)
            if not count_of(n):
                continue
            # A row only the first block names ("AI | 2 |  | 2"): the same subject.
            if not name and c != first_col:
                name = cell(r, first_col)
            if name and not is_label(name, short_ok):
                items.append((name, n, ""))
        if not items:
            continue
        tok = _class_token(stream) if stream else None
        if tok:
            tables.append({"label": _class_label(stream), "items": items})
        elif title_classes:
            for g in title_classes:
                tables.append({"label": f"Class {g} ({stream})" if stream else f"Class {g}", "items": items})
        else:
            tables.append({"label": stream or f"table {len(tables) + 1}", "items": items})
    return tables


# ----------------------------------------------- a list under each teacher
#
# The other common staff sheet: a department heading, each teacher's name
# across the row, and under each name what they take, one line each:
#
#   HIGHSCHOOL PHY,CHEM
#   MRS.HARINIKA-PHY | MRS.VAHINI-CHEM | MR.MUKESH
#   VI B- 3          | X B- 4          | VIII A-3 PHY
#   VII C- 5 C.T     | XI A,B - 9      | IX-2 3LN
#
# "VIII A-3 PHY" is Class 8 section A, 3 periods of Physics; with no subject
# it's the teacher's own (the "-PHY" after the name) or the heading's.

_TITLE = re.compile(r"^\s*(?:mrs|mr|ms|miss|dr|sr|fr|sis|bro|smt|shri|sri|sh|kum|km|prof|rev)\b\.?\s*", re.I)
# A person written into a subject list - "Mrs. K. Fernandes" - with the
# title's full stop, so "MS Office" is still a subject.
_PERSON = re.compile(r"^(?:mrs|mr|ms|miss|dr|smt|shri|sri|prof)\.\s*[A-Za-z]", re.I)
_LEVEL_WORDS = re.compile(r"\b(?:high\s*school|highschool|higher\s*secondary|secondary|primary|middle\s*school|"
                          r"middle|senior|junior|pre\s*primary|dept\.?|department|teachers?|staff)\b", re.I)
_ENTRY = re.compile(
    r"^(XII|XI|X|IX|VIII|VII|VI|V|IV|III|II|I|1[0-2]|[1-9])(?![0-9])"   # the class
    r"\s*[-–:]?\s*((?:[A-H]\s*[,&/]\s*)*[A-H](?![A-Z])|[A-H]{2,6}(?![A-Z]))?"  # sections
    r"\s*[-–:]?\s*(?:(\d{1,2}(?![0-9])|I(?![A-Z])))?"                     # periods ("I" for 1)
    r"\s*[-–:]?\s*(.*)$")
_LANG = re.compile(r"\b([23])\s*(?:LN|LANG|LANGUAGE|L)\b")


_POST_MARK = re.compile(r"\s*[(\[]\s*(?:PRT|TGT|PGT|PET|PTI|PRT\s*-\s*\w+|HM|VP|LIBRARIAN|LIB)\s*[)\]]\s*$", re.I)


def _teacher_cell(text: str) -> list[tuple[str, str]] | None:
    """"MRS.HARINIKA-PHY" -> [("Harinika", "PHY")]; "MR.A/MR.B" -> both;
    "IMRAN GEORGE (TGT)" -> [("Imran George", "")]; not a name (no Mr / Mrs
    / Ms, no post after it) -> None."""
    if _POST_MARK.search(text) and not _TITLE.match(text):
        name = _POST_MARK.sub("", text).strip(" .-:")
        if name and not re.search(r"\d", name) and len(name.split()) <= 5:
            return [(_staff_name(name), "")]
    parts = [p.strip() for p in re.split(r"\s*/\s*(?=(?:mrs|mr|ms|miss|dr)\b)", text.strip(), flags=re.I) if p.strip()]
    if not parts or not all(_TITLE.match(p) for p in parts):
        return None
    out = []
    for p in parts:
        name = _TITLE.sub("", _POST_MARK.sub("", p)).strip(" .")
        subj = ""
        m = re.match(r"^(.*?)\s*[-–]\s*([A-Za-z.&, ]{2,30})$", name)
        if m:
            name, subj = m.group(1), m.group(2).strip()
        name = re.sub(r"\s+", " ", name).strip(" .-")
        if name:
            out.append((name.title() if name.isupper() else name, subj))
    return out or None


def _entry(text: str) -> tuple[str, list[str], int, str] | None:
    """"VIII A-3 PHY" -> ("VIII", ["A"], 3, "PHY"); "I A,B,C - 3" -> ("I",
    ["A","B","C"], 3, ""); "IX-2 3LN" -> ("IX", [], 2, "3rd language")."""
    t = re.sub(r"\s+", " ", text.strip().upper())
    if not t or len(t) > 32:
        return None
    lang = ""
    m = _LANG.search(t)
    if m:
        lang = "2nd language" if m.group(1) == "2" else "3rd language"
        t = (t[:m.start()] + " " + t[m.end():]).strip()
    m = _ENTRY.match(t)
    if not m:
        return None
    # The class is a word of its own, or straight before a section letter
    # ("VB-3"): "VIDYA DAS" is a name, not Class VI.
    after = t[len(m.group(1)):]
    if after[:1].isalpha() and not re.match(r"[A-H]{1,6}(?![A-Z])", after):
        return None
    grade, secs, per, subj = m.group(1), m.group(2) or "", m.group(3), m.group(4).strip(" -–.:")
    # "VI A - ART - 1": the periods after the subject.
    if per is None and subj:
        tail = re.match(r"^(.*?)\s*[-–:]\s*(\d{1,2})$", subj)
        if tail:
            subj, per = tail.group(1).strip(" -–.:"), tail.group(2)
    if per is None and not subj and not secs and not lang:
        return None
    if subj and (len(subj.split()) > 3 or re.search(r"\d{3,}", subj)):
        return None
    sections = re.findall(r"[A-H]", secs)
    periods = 1 if per == "I" else int(per) if per else 0
    return grade, sections, periods, (lang + (" " + subj if subj else "")).strip() if lang else subj


def _heading_subjects(text: str) -> list[str]:
    """"HIGHSCHOOL PHY,CHEM" -> ["PHY", "CHEM"]; "PRIMARY ,HIGHSCHOOL  HINDI" -> ["HINDI"]."""
    t = _LEVEL_WORDS.sub(" ", text)
    return [p.strip(" -–.:") for p in re.split(r"[,/&]|\band\b", t) if p.strip(" -–.:")]


def _teacher_lists(rows: list[list[str]]) -> list[dict]:
    heading: list[str] = []
    owner: dict[int, list[tuple[str, str]]] = {}
    found: dict[tuple[str, str], dict] = {}
    entries = teachers = 0
    for row in rows:
        cells = [(c, v.strip()) for c, v in enumerate(row) if v and v.strip()]
        if not cells:
            continue
        kinds = []
        for c, v in cells:
            ppl = _teacher_cell(v)
            kinds.append(("teacher", c, ppl) if ppl else ("entry", c, _entry(v)) if _entry(v) else ("text", c, v))
        # A heading: a row of text with no name and no class in it.
        if all(k == "text" for k, _, _ in kinds):
            if len(cells) <= 2 and not is_label(cells[0][1]) or _LEVEL_WORDS.search(cells[0][1]):
                heading, owner = _heading_subjects(cells[0][1]), {}
            continue
        for kind, c, val in kinds:
            if kind == "teacher":
                owner[c] = val
                teachers += len(val)
            elif kind == "entry" and c in owner:
                grade, sections, periods, subj = val
                own = [s for _, s in owner[c] if s]
                if subj in ("2nd language", "3rd language") or not subj:
                    base = own[0] if own else "/".join(heading)
                    base = base.title() if base.isupper() and len(base) > 3 and subj else base
                    subj = f"{base} ({subj})" if subj else base
                if not subj:
                    continue
                who = "/".join(n for n, _ in owner[c])
                entries += 1
                # "1" and "I" are one class: written the way most of the sheet writes it.
                if grade.isdigit():
                    grade = next(r for r, n in _ROMAN_N.items() if n == int(grade)).upper()
                for sec in sections or [""]:
                    label = f"Class {grade} {sec}".strip()
                    rec = found.setdefault((label, _key(subj)), {"label": label, "subj": subj, "per": 0, "who": {}})
                    # Two teachers each with "XI A- 5" Maths share it: 10 in all.
                    # The same teacher's line twice is one.
                    rec["who"][who] = max(rec["who"].get(who, 0), periods)
                    rec["per"] = sum(rec["who"].values())
    if entries < 5 or teachers < 2:
        return []
    tables: dict[str, list] = {}
    for rec in found.values():
        tables.setdefault(rec["label"], []).append((rec["subj"], str(rec["per"]) if rec["per"] else "",
                                                    "/".join(rec["who"])))
    return [{"label": label, "items": items, "by_teacher": True} for label, items in tables.items()]


# ------------------------------------------------- last year's timetable
#
# Each section's week, the way schools print it:
#
#   Tr's Name :  MRS.ROSEE-   XI A               (the class teacher, the class)
#            1             2        3 ...         (period numbers)
#   Mon   BIO-ROS,BHAG   BHAGYA   PHY-KARTHIGAI  (subject-teacher in each cell)
#   Tue   ...
#
# Counting the cells gives each section's periods of each subject, and who
# taught it - the whole plan, ready to be used again. Teachers are written
# short and differently from cell to cell ("KRITHI", "KRITHIKA"; "KAL,JO";
# "V'G" for Vijaya Geetha), so every spelling is matched to one person.

_DAY_PREFIX = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
_SECTION_OF = re.compile(r"\b(XII|XI|X|IX|VIII|VII|VI|V|IV|III|II|I|1[0-2]|[1-9])\s*[-–]?\s*([A-H])\b")
_TITLED = re.compile(r"\b(?:mrs|mr|mra|ms|miss|dr|sr)\b\.?\s*([A-Za-z][A-Za-z .']{1,40})", re.I)


def _day_of(cell: str) -> int | None:
    k = re.sub(r"[^a-z]", "", cell.lower())[:3]
    return _DAY_PREFIX.get(k) if len(re.sub(r"[^a-z]", "", cell.lower())) <= 9 else None


def _timetable_blocks(rows: list[list[str]]) -> list[dict]:
    """Each section's grid: {"section": ("XI", "A"), "class_teacher", "cells": {(day, n): text}}."""
    blocks, cur, numbers = [], None, {}
    for row in rows:
        cells = [v.strip() if isinstance(v, str) else str(v or "").strip() for v in row]
        # A lesson merged across periods (a double) is in each of them.
        cells = [v or (v.text if isinstance(v, MergedCell) and v.dr == 0 and 0 < c - v.dc else "")
                 for c, v in enumerate(cells)]
        if not any(cells):
            continue
        day = _day_of(cells[0]) if cells[0] else None
        nums = {c: int(float(v)) for c, v in enumerate(cells) if c and re.fullmatch(r"\d{1,2}(\.0)?", v)}
        if day is not None and cur is not None:
            for c, v in enumerate(cells[1:], start=1):
                n = numbers.get(c, c)
                if v:
                    cur["cells"][(day, n)] = v
                cur["days"].add(day)
            continue
        if len(nums) >= 4 and len(nums) >= len([v for v in cells if v]) - 1:
            numbers = nums
            continue
        joined = " ".join(v for v in cells if v)
        found = list(_SECTION_OF.finditer(joined))
        if found and re.search(r"name|class|tr'?s", joined, re.I) or (found and len(joined) < 40):
            m = found[-1]
            teacher = ""
            titled = [t for t in (_TITLED.search(v) for v in cells if v) if t]
            if titled:
                teacher = titled[0].group(1)
            else:
                after = re.split(r"name\s*[-:]*", joined, flags=re.I)
                if len(after) > 1:
                    teacher = _SECTION_OF.sub(" ", after[1])
            teacher = re.sub(r"[-–:]+$", "", _SECTION_OF.sub(" ", teacher)).strip(" .-:")
            teacher = re.sub(r"\s+", " ", teacher)
            cur = {"section": (m.group(1), m.group(2)), "class_teacher": teacher, "cells": {}, "days": set()}
            blocks.append(cur)
            numbers = {}
    return [b for b in blocks if len(b["cells"]) >= 10]


def _subjectish(text: str) -> bool:
    """Reads as a subject, not a person: "MATHS", "Gen. Science", "Robotics Lab"."""
    k = _key(text)
    if not k:
        return False
    if k in _SUBJECT_ALIASES or _concept(text) in _CONCEPT_NAMES:
        return True
    words = [w for w in re.split(r"[^A-Za-z0-9]+", text) if w]
    return bool(words) and (_key(words[0]) in _SUBJECT_ALIASES or any(
        w.lower() in _OWN_PERIOD for w in words)) and not _TITLE.match(text)


def _people(text: str) -> list[str]:
    """"Mrs. Kavitha Rao, K. Rao" -> ["Kavitha Rao", "K. Rao"]: titles off."""
    out = []
    for w in re.split(r"\s*(?:[,/&]|\band\b)\s*", text):
        w = _TITLE.sub("", w.strip()).strip(" .")
        if w:
            out.append(w)
    return out


_NOT_NAMES = {"period", "periods", "literature", "language", "lang", "grammar", "lab", "practical", "prac",
              "theory", "skills", "skill", "studies", "science", "class", "teacher", "activity", "club", "group",
              "education", "time", "break", "lunch", "free", "games", "sports", "library", "elective", "electives",
              "assembly", "and", "of", "the"}


def _name_like(text: str) -> bool:
    """"Persis", "Siva Priya", "K. Rao", "MRS. RAO": a person, not a subject's second line."""
    t = _TITLE.sub("", text.strip())
    if re.search(r"[/,&]", t):   # "Kalkath/Joseph": two people sharing it
        parts = [x for x in re.split(r"\s*[/,&]\s*", t) if x.strip()]
        return len(parts) >= 2 and all(_name_like(x) for x in parts)
    words = t.split()
    if not words or len(words) > 4 or _subjectish(t) or _key(t) in _SUBJECT_ALIASES:
        return False
    if any(w.lower().strip(".") in _NOT_NAMES for w in words):
        return False
    return all(re.fullmatch(r"[A-Za-z][A-Za-z'.]*", w) for w in words) and any(len(w.strip(".")) > 1 for w in words)


def _subject_then_name(t: str) -> tuple[str, list[str]] | None:
    """"Math Deepa", "Social Science Rajesh", "English Lang Sarah": a subject
    and its teacher with only a space between - a PDF cell whose two lines
    were joined into one."""
    words = t.split()
    if len(words) < 2 or _key(t) in _SUBJECT_ALIASES or _concept(t) in _CONCEPT_NAMES:
        return None
    generic = {"period", "periods", "literature", "language", "lang", "grammar", "lab", "practical", "prac",
               "theory", "skills", "skill", "studies", "science", "class", "teacher", "activity", "club", "group"}
    if any(w.lower().strip(".") in generic for w in words[1:]) and not _subjectish(" ".join(words[:-1])):
        return None
    # A subject everyone knows by that name first ("English" in "English POOJA
    # JOSEPH"), longest first; else the longest that reads as a subject.
    ks = range(min(len(words) - 1, 4), 0, -1)
    exact_k = next((k for k in ks if _key(" ".join(words[:k])) in _SUBJECT_ALIASES
                    or _concept(" ".join(words[:k])) in _CONCEPT_NAMES), None)
    for k in ([exact_k] if exact_k else []) + [k for k in ks if k != exact_k]:
        subj, rest = " ".join(words[:k]), words[k:]
        exact = k == exact_k
        if not (exact or (_subjectish(subj) and all(re.fullmatch(r"[A-Za-z]{2,}", w) for w in words[:k]))) \
                or len(rest) > 3:
            continue
        name = " ".join(rest)
        if _subjectish(name) or any(w.lower() in _OWN_PERIOD for w in rest):
            continue
        if any(w.lower().strip(".") in generic for w in rest) or any(
                re.fullmatch(r"(?:[IVX]+|[A-Z])", w) for w in rest):
            continue   # "Hindi I", "English Literature", "Maths Lab"
        if all(re.fullmatch(r"[A-Z][A-Za-z'.]*\.?", w) for w in rest):
            return subj, _people(name)
    return None


def _split_cell(text: str) -> tuple[str, list[str]]:
    """_read_cell, then a subject's last word given back to it where a narrow
    column wrapped it onto the teacher's line: "Class Teacher" over "Period
    Joseph Krishnan" is the Class Teacher Period, by Joseph Krishnan."""
    subj, who = _read_cell(text)
    if subj and subj != "?" and who:
        words = who[0].split()
        if len(words) >= 2:
            longer = f"{subj} {words[0]}"
            # "Period", "Science", "Lab", "Studies": a subject's word, never a name.
            if words[0].lower().strip(".") in _NOT_NAMES - {"and", "of", "the", "class", "teacher", "free"}:
                return longer, [" ".join(words[1:])] + who[1:]
    return subj, who


def block_heading(text: str) -> str:
    """The block's own name over its groups in one cell ("SECOND LANGUAGE"
    over Tamil / Beaula / Hindi / Sabina), or ""."""
    lines = [x.strip() for x in str(text or "").replace("\xa0", " ").split("\n") if x.strip()]
    if len(lines) < 4 or "-" in text:
        return ""
    for skip in (1, 2, 3):
        rest = lines[skip:]
        if len(rest) < 4 or len(rest) % 2 or any(_name_like(x) for x in lines[:skip]):
            continue
        pairs = [(rest[i], rest[i + 1]) for i in range(0, len(rest) - 1, 2)]
        if all(_name_like(t) and not _name_like(sj) for sj, t in pairs):
            return " ".join(lines[:skip])
    return ""


def _read_cell(text: str) -> tuple[str, list[str]]:
    """"BIO-ROS,BHAG" -> ("BIO", ["ROS", "BHAG"]); "BHAGYA" -> ("", ["BHAGYA"]);
    "Maths (Mrs. Rao)", "Maths" over "K. Rao", "Maths/K. Rao" -> the subject
    and the teacher. Options of a block ("Tamil/Hindi") stay one value."""
    raw = text.replace("\xa0", " ").strip()
    lines = [x.strip() for x in raw.split("\n") if x.strip()]
    # A block written out: its name, then each group's subject and teacher -
    # "SECOND LANGUAGE" / "Tamil" / "Beaula" / "Hindi" / "Sabina".
    # The name may be wrapped over two or three lines in a narrow column
    # ("GRADE 10 SECOND" / "LANGUAGE"), so try it one, two or three long.
    if len(lines) >= 4 and "-" not in raw:
        for skip in (0, 1, 2, 3):
            rest = lines[skip:]
            if len(rest) < 4 or len(rest) % 2 or any(_name_like(x) for x in lines[:skip]):
                continue
            pairs = [(rest[i], rest[i + 1]) for i in range(0, len(rest) - 1, 2)]
            if all(_name_like(t) and not _name_like(sj) for sj, t in pairs):
                return "/".join(sj for sj, _ in pairs), [_TITLE.sub("", t).strip(" .") for _, t in pairs]
    # A line break only separates subject and teacher when nothing else does:
    # "MATHEMATICS-Mrs." over "Sangeetha Nair" is one cell wrapped in a PDF.
    if len(lines) >= 2 and not re.search(r"[-–(]", raw) and _name_like(lines[-1]):
        # A known subject, then a name wrapped over the lines: "English POOJA"
        # / "JOSEPH" is English by Pooja Joseph.
        whole = _subject_then_name(" ".join(lines))
        # Never a word of the last line taken into the subject: "Activity"
        # over "Divya Banerjee" is Activity, by Divya Banerjee.
        if whole and len(whole[0]) <= len(" ".join(lines[:-1])):
            return whole
    if len(lines) >= 2 and not re.search(r"[-–(]", raw) and _subjectish(lines[0]) and not _subjectish(lines[1]):
        return lines[0].strip(" ."), _people(" ".join(lines[1:]))
    # "No teacher yet" / "TBA" under a subject: the subject, nobody teaching it.
    if len(lines) >= 2 and re.fullmatch(r"(?i)\(?\s*(?:no teacher(?: yet)?|tba|tbd|vacant|not assigned|-+)\s*\)?",
                                        lines[-1]):
        return " ".join(lines[:-1]).strip(" ."), []

    # The subject on its line(s) and the teacher on the last: "H.W" over
    # "Persis", "Environmental" / "Science" / "Krithika" (Rivelle's own
    # export, and most printed grids) - even when the subject is a code
    # nobody knows yet.
    if len(lines) >= 2 and not re.search(r"[-–]", raw) and not lines[-1].startswith("(") \
            and _name_like(lines[-1]):
        # A known subject first, then a name wrapped over two lines:
        # "English POOJA" / "JOSEPH" is English by Pooja Joseph.
        whole = _subject_then_name(" ".join(lines))
        if whole and len(whole[0]) < len(" ".join(lines[:-1])):
            return whole
        return " ".join(lines[:-1]).strip(" ."), _people(lines[-1])
    t = re.sub(r"\s+", " ", raw).strip()
    m = re.fullmatch(r"(.+?)\s*\(([^()]+)\)", t)
    if m and _subjectish(m.group(1)) and not _subjectish(m.group(2)) and not any(
            w in _OWN_PERIOD or w in ("theory", "i", "ii", "iii") for w in re.split(r"[^a-z]+", m.group(2).lower()) if w):
        return m.group(1).strip(" ."), _people(m.group(2))
    # "M (MEENA)", "SC (ARUN)": a short code that isn't a subject's name,
    # and a person in the brackets.
    if m and re.fullmatch(r"[A-Za-z][A-Za-z.&]{0,4}", m.group(1).strip()) and _name_like(m.group(2)) \
            and not _subjectish(m.group(2)):
        return m.group(1).strip(" ."), _people(m.group(2))
    if "/" in t and not re.search(r"[-–]", t):
        parts = [x.strip() for x in t.split("/") if x.strip()]
        if len(parts) == 2 and _subjectish(parts[0]) and not _subjectish(parts[1]) \
                and len(re.sub(r"[^A-Za-z]", "", parts[1])) >= 3:
            return parts[0], _people(parts[1])
    # "ENG-2-SOFIA": English 2, taught by Sofia.
    m = re.match(r"^([^-–]+?)\s*[-–]\s*(\d)\s*[-–]\s*(.+)$", t) or re.match(r"^([^-–]+?)\s*[-–]\s*(.+)$", t)
    if not m:
        return _subject_then_name(t) or ("", [t] if t else [])
    subj, rest = (f"{m.group(1).strip()} {m.group(2)}", m.group(3)) if m.lastindex == 3 else (m.group(1), m.group(2))
    if re.search(r"[-–]", rest):
        return "?", []  # several subjects run together in one cell: not readable
    who = [_TITLE.sub("", w.strip()).strip(" .") for w in re.split(r"[,/&]", rest) if w.strip(" .")]
    return subj.strip(" ."), [w for w in who if w]


def _lk(name: str) -> str:
    return re.sub(r"[^a-z]", "", name.lower())


def _close(a: str, b: str) -> bool:
    import difflib
    return a[:1] == b[:1] and min(len(a), len(b)) >= 4 and difflib.SequenceMatcher(None, a, b).ratio() >= 0.8


def _ck(code: str) -> str:
    return re.sub(r"[^a-z0-9]", "", code.lower())


def _timetables(rows: list[list[str]]) -> list[dict]:
    return _timetables_from(_timetable_blocks(rows))


def _staff_name(name: str) -> str:
    n = re.sub(r"\s+", " ", _TITLE.sub("", name.strip())).strip(" .,-")
    return " ".join(w[:1].upper() + w[1:].lower() if w.isupper() or w.islower() else w for w in n.split())


_TITLE_GENDER = re.compile(r"\b(mrs|mr|ms|miss|smt|shri|sri|kum)\b\.?\s*([A-Za-z][A-Za-z .'’]{0,40})", re.I)
_WOMEN = {"mrs", "ms", "miss", "smt", "kum"}


def _title_genders(text) -> dict[str, str]:
    """{name key: "m" | "f"} for each name written with a title in a cell:
    "Value Education" over "Mrs. S. Mishra" -> {"smishra": "f"}."""
    out = {}
    for m in _TITLE_GENDER.finditer(text if isinstance(text, str) else ""):
        k = _lk(m.group(2).strip(" .'’"))
        if k:
            out[k] = "f" if m.group(1).lower() in _WOMEN else "m"
    return out


def _title_gender(text: str) -> str | None:
    """"m" or "f" from the first title in a line ("Mrs. Bindu Shetty"), or None."""
    m = _TITLE_GENDER.search(text or "")
    return ("f" if m.group(1).lower() in _WOMEN else "m") if m else None


def _timetables_from(blocks: list[dict], staff: list[dict] | None = None) -> list[dict]:
    """staff: the school's own list [{"name", "subjects"}], when there is
    one - every short spelling is then matched to a real name on it, using
    the subject to tell two alike apart (SUPW-SUBHA is Subhashini who takes
    SUPW, ACCO-SUBHA is Subha Sri who takes Accountancy)."""
    if len(blocks) < 2 and not any(b.get("sure") for b in blocks):
        return []
    from collections import Counter

    # A staff name with a slash or comma in it ("Kalkath/Joseph", one entry
    # on the school's list) is one teacher, not two.
    joined_names = {re.sub(r"\s*([/,&])\s*", r"\1", (p.get("name") or "").strip().lower()): p["name"].strip()
                    for p in staff or [] if re.search(r"[/,&]", p.get("name") or "")}

    def parts(v):
        if isinstance(v, tuple):
            return v
        subj, who = _split_cell(v)
        if len(who) >= 2 and joined_names:
            for sep in ("/", ",", "&"):
                one = joined_names.get(sep.join(w.strip().lower() for w in who))
                if one:
                    return subj, [one]
        return subj, who
    # Who appears as a teacher anywhere ("BIO-BHAGYA"), so a name alone in a
    # cell ("BHAGYA") can be told from a subject alone ("ELECTIVES").
    known = set()
    for b in blocks:
        for text in b["cells"].values():
            subj, who = parts(text)
            if subj:
                known.update(_lk(w) for w in who)

    def is_person(word: str) -> bool:
        k = _lk(word)
        return bool(k) and any(n == k or n.startswith(k) or k.startswith(n) for n in known if len(n) >= 3)

    # Every cell as (section, subject code, teacher spellings).
    raw = []
    slot_of = []  # (day, period) of each raw cell, in step with raw
    text_of = []  # each raw cell's text as written, in step with raw
    heading_of = []  # a block's own name written over its groups, in step with raw
    unread: dict[int, list] = {}  # cells that couldn't be read, per block
    for b in blocks:
        last = {}
        for (day, n), text in sorted(b["cells"].items()):
            subj, who = parts(text)
            if isinstance(text, str) and re.fullmatch(r"(?i)\s*no\s+class(es)?\s*", text):
                continue   # the class has gone home (Rivelle's own export of a shorter day)
            if subj == "?":
                # Two lessons run together ("MAT-LEKAREAD-JENITA"): said, not guessed.
                unread.setdefault(id(b), []).append({"day": day, "period": n,
                                                     "text": text if isinstance(text, str) else str(text[0])})
                continue
            if not subj:
                if who and is_person(who[0]) and last.get(day):
                    subj = last[day]  # a name alone continues the period before: a double lab
                else:
                    subj, who = (who[0] if who else ""), []
            last[day] = subj
            if subj:
                raw.append((b, subj, who))
                text_of.append(text)
                slot_of.append((day, n))
                heading_of.append(block_heading(text) if isinstance(text, str) else "")
    # Mr. and Mrs. with one initial and surname ("Mr. S. Mishra" for Hindi,
    # "Mrs. S. Mishra" for Value Education) are two people: where the file
    # writes one name both ways, the title stays on it. Nobody is matched to
    # a class teacher's full name of the other title (see `whole` below).
    cell_genders = [_title_genders(t) for t in text_of]
    gender_seen: dict[str, set] = {}
    for (_, _, ws), gs in zip(raw, cell_genders):
        for w in ws:
            if gs.get(_lk(w)):
                gender_seen.setdefault(_lk(w), set()).add(gs[_lk(w)])
    gender_of = {k: next(iter(v)) for k, v in gender_seen.items() if len(v) == 1}
    both = {k for k, v in gender_seen.items() if len(v) > 1}
    if both:
        for i, ((b, s, ws), gs) in enumerate(zip(raw, cell_genders)):
            kept = []
            for w in ws:
                g = gs.get(_lk(w)) if _lk(w) in both else None
                if g:
                    w = f"{'Mrs' if g == 'f' else 'Mr'}. {w}"
                    gender_of[_lk(w)] = g
                kept.append(w)
            raw[i] = (b, s, kept)
    # Subject codes: rare typos join a common spelling ("BIP" -> "BIO",
    # "EN 2" -> "ENG 2").
    codes = Counter(_ck(s) for _, s, _ in raw)
    spelt = {}
    for _, s, _ in raw:
        spelt.setdefault(_ck(s), s if not s.islower() else s.upper())   # as the file writes it: "Hindi (3rd language)", "MAT"

    def letters(c):
        return re.sub(r"\d", "", c)

    def digits(c):
        return re.sub(r"\D", "", c)

    code_of = {}
    for c in codes:
        # A block's groups written out ("Tamil/Hindi", "Tamil/Tamil/Hindi")
        # are never a typo of each other: each lists its own teachers.
        if "/" in spelt.get(c, c):
            code_of[c] = c
            continue
        better = [d for d in codes if d != c and "/" not in spelt.get(d, d) and digits(c) == digits(d) and (
            (codes[d] >= 3 * codes[c] and (_close(c, d) or (
                len(c) >= 3 and len(d) >= 3 and abs(len(c) - len(d)) == 1 and (c in d or d in c) and c[:1] == d[:1])))
            or (digits(c) and len(letters(d)) > len(letters(c)) and letters(d).startswith(letters(c))
                and codes[d] >= codes[c])
            # One letter slipped: "GANE" for "GAME", "BIP" for "BIO".
            or (codes[d] >= 3 * codes[c] and len(c) == len(d) >= 3 and c[0] == d[0]
                and sum(x != y for x, y in zip(c, d)) == 1))]
        code_of[c] = max(better, key=lambda d: codes[d]) if better else c
    # One subject spelt several ways in one file ("PHY", "Physics"; "Bio/M",
    # "Biology/Maths") is one line of the plan, under its commonest spelling.
    def signature(c):
        parts = [x for x in re.split(r"\s*/\s*", spelt.get(c, c)) if x.strip()]
        return tuple(sorted(_file_concept(x) for x in parts))   # counted: Tamil x3 + Hindi is not Hindi x3 + Tamil
    by_sig: dict[tuple, list] = {}
    for c in codes:
        by_sig.setdefault(signature(code_of[c]), []).append(c)
    for group in by_sig.values():
        if len(group) > 1:
            total = Counter()
            for c in group:
                total[code_of[c]] += codes[c]
            best = max(total, key=lambda d: (total[d], len(d)))
            for c in group:
                code_of[c] = best
    # Teachers: the class teachers' full names, and every spelling in the cells.
    full = {}
    full_gender = {}
    for b in blocks:
        if b["class_teacher"]:
            full[_lk(b["class_teacher"])] = b["class_teacher"]
            if b.get("class_teacher_gender"):
                full_gender[_lk(b["class_teacher"])] = b["class_teacher_gender"]
    count = Counter(_lk(w) for _, _, ws in raw for w in ws if _lk(w))
    by_subject: dict[str, set] = {}
    by_place: dict[tuple, set] = {}
    for b, s, ws in raw:
        for w in ws:
            by_subject.setdefault(code_of[_ck(s)], set()).add(_lk(w))
            by_place.setdefault((b["section"], code_of[_ck(s)]), set()).add(_lk(w))
    names = set(count) | set(full)
    subject_codes = set(codes)

    def initials(k_full: str) -> str:
        return "".join(p[0] for p in full[k_full].lower().split() if p)

    def resolve_once(k: str, sec, code, apostrophe: str = "") -> str:
        if apostrophe:
            # "V'G" is Vijaya Geetha; "R'SUDHA" is R. Sudha (Ragasudha).
            a, b2 = apostrophe
            by_initials = [f for f in full if len(full[f].split()) > 1 and initials(f) == a + b2]
            if len(by_initials) == 1:
                return by_initials[0]
            cand = [n for n in names if n.startswith(a) and n != k and len(b2) >= 2 and b2 in n[len(a):]]
            if len(set(cand)) == 1:
                return cand[0]
        # "SD2" is a second SD, numbered - never a longer spelling of "SD".
        longer = [n for n in names if n != k and n.startswith(k) and not n[len(k):].isdigit()]
        if not longer or len(k) < 2:
            return k
        for pool in (by_place.get((sec, code), set()), by_subject.get(code, set())):
            cand = [n for n in longer if n in pool]
            if cand:
                return max(cand, key=lambda n: (n in full, count.get(n, 0), len(n)))
        in_full = [n for n in longer if n in full]
        if len(in_full) == 1:
            return in_full[0]
        return longer[0] if len(longer) == 1 else k

    def resolve(w: str, sec, code) -> str:
        k = _lk(w)
        if not k:
            return ""
        parts = re.split(r"['’`]", w.lower())
        apostrophe = (_lk(parts[0]), _lk("".join(parts[1:]))) if len(parts) > 1 and _lk(parts[0]) else ""
        for _ in range(3):
            nk = resolve_once(k, sec, code, apostrophe)
            apostrophe = ""
            if nk == k:
                break
            k = nk
        return k

    def in_code_order(s: str, code: str, ws: list) -> list:
        """A block's groups written in another order ("Hindi/Tamil" with
        Sabina, Abirami) under the commonest spelling ("Tamil/Hindi"): the
        teachers put in that order too (Abirami, Sabina), each with their own
        subject."""
        mine = [_concept(x) for x in re.split(r"\s*/\s*", s) if x.strip()]
        want = [_concept(x) for x in re.split(r"\s*/\s*", spelt.get(code, code)) if x.strip()]
        if len(mine) < 2 or len(ws) != len(mine) or mine == want or sorted(mine) != sorted(want):
            return ws
        used, order = set(), []
        for c in want:
            i = next(i for i, m in enumerate(mine) if m == c and i not in used)
            used.add(i)
            order.append(ws[i])
        return order

    resolved = []
    for b, s, ws in raw:
        code = code_of[_ck(s)]
        ws = in_code_order(s, code, ws)
        pairs = [(w, resolve(w, b["section"], code)) for w in ws]
        pairs = [(w, x) for w, x in pairs if x and x not in subject_codes]
        resolved.append((b, code, [x for _, x in pairs], [w for w, _ in pairs]))
    tally = Counter(x for _, _, ws, _ in resolved for x in ws)
    # One readable spelling for each person: the class teacher's own, else the longest seen.
    shown: dict[str, str] = {}
    for _, _, ws in raw:
        for w in ws:
            k = _lk(w)
            if k and (k not in shown or len(w) > len(shown[k])):
                shown[k] = w
    # A name and an initial ("F. Joseph", "Joseph F.", "Farzana J"): the
    # word, the letter, and whether the letter is written with a full stop.
    # Initials written with a full stop in the cells as typed ("Joseph F.",
    # "F. Joseph") - the stop is gone once a cell is split into names.
    dotted_pairs = set()
    for b in blocks:
        for text in b["cells"].values():
            t = text if isinstance(text, str) else " ".join(map(str, text[1] if len(text) > 1 else text))
            for w, l in re.findall(r"(?<![A-Za-z])([A-Za-z]{2,})\s+([A-Za-z])\.", t):
                dotted_pairs.add((w.lower(), l.lower()))
            for l, w in re.findall(r"(?<![A-Za-z])([A-Za-z])\.\s*([A-Za-z]{2,})", t):
                dotted_pairs.add((w.lower(), l.lower()))
    forms: dict[str, tuple] = {}
    for k in tally:
        if k in full:
            continue
        w = shown.get(k, k)
        toks = re.findall(r"[a-z]+", w.lower())
        if toks and toks[0] in ("mr", "mrs") and gender_of.get(k):
            toks = toks[1:]   # "Mrs. S. Mishra": the title isn't a word of the name
        longs, letters1 = [t for t in toks if len(t) > 1], [t for t in toks if len(t) == 1]
        if len(longs) == 1 and len(letters1) == 1:
            letter_first = toks.index(letters1[0]) < toks.index(longs[0])
            dotted = bool(re.search(r"(?<![A-Za-z])[A-Za-z]\.", w)) or (
                not letter_first and (longs[0], letters1[0]) in dotted_pairs)
            # "Farzana J": a first name and the surname's letter. Anything
            # else ("F. Joseph", "Joseph F.") is a surname and a first initial.
            forms[k] = (longs[0], letters1[0], dotted, not letter_first and not dotted)
    # Spelling slips between whole names: "ISSAC" and "ISAAC", "SWATHI" and "SWATHY".
    # Two names with an initial are never a slip of each other: "Joseph F"
    # and "Joseph K" are two people (matched by their letters below).
    def slip(a: str, c: str) -> bool:
        # Two whole names are a slip only word for word: "Kavitha Rao" and
        # "Kavita Rao" are; "Ramesh Deshpande" and "Ramesh Pandey" are two
        # people, however alike the letters run.
        if not _close(a, c):
            return False
        wa = [w for w in re.findall(r"[a-z]+", shown.get(a, a).lower()) if len(w) > 1]
        wc = [w for w in re.findall(r"[a-z]+", shown.get(c, c).lower()) if len(w) > 1]
        if len(wa) >= 2 and len(wc) >= 2:
            return len(wa) == len(wc) and all(x == y or _close(x, y) for x, y in zip(wa, wc))
        return True

    same = {}
    for a in tally:
        for c in tally:
            if a != c and not (a in forms and c in forms) and slip(a, c) \
                    and (c in full or tally[c] > tally[a] or (tally[c] == tally[a] and c > a)) and a not in full:
                same[a] = c
                break
    # One person written with an initial three ways: "F. Joseph" and "Joseph F."
    # (the same name and letter, either order), and "Farzana J" (her first
    # name, and the J of Joseph, against the F of Farzana) - joined when
    # nobody else fits those letters.
    by_form: dict[tuple, list] = {}
    for k, (word, letter, _, first_name) in forms.items():
        by_form.setdefault((word, letter, first_name, gender_of.get(k)), []).append(k)
    # A first-name form ("Farzana J") with a surname form ("F. Joseph") whose
    # letters cross - never two surname forms ("K. Agarwal", "A. Kulkarni":
    # two people).
    partner = {f: [g for g in by_form if g != f and f[2] != g[2] and (f[3] == g[3] or not f[3] or not g[3])
                   and g[0].startswith(f[1]) and f[0].startswith(g[1])]
               for f in by_form}
    done = set()
    for f in by_form:
        if f in done:
            continue
        group = [f]
        if len(partner[f]) == 1 and partner[partner[f][0]] == [f] and partner[f][0] not in done:
            group.append(partner[f][0])
        done.update(group)
        keys = [k for g in group for k in by_form[g]]
        # The whole name written somewhere (a class teacher's line: "Mrs. Rina
        # Pillai" for the "R. Pillai" in the cells), when only one fits.
        sur = next((g for g in group if not g[2]), None)
        given = next((g for g in group if g[2]), None)
        whole = [f for f in full if sur and len(full[f].split()) >= 2
                 and _lk(full[f].split()[-1]) == sur[0] and _lk(full[f].split()[0]).startswith(sur[1])
                 and (not given or _lk(full[f].split()[0]) == given[0])
                 # Mr. R. Mathew is never Mrs. Rekha Mathew.
                 and not (sur[3] and full_gender.get(f) and sur[3] != full_gender[f])]
        if len(whole) == 1:
            for k in keys:
                same[k] = whole[0]
            continue
        if len(keys) < 2:
            continue
        main = max(keys, key=lambda k: (tally[k], k))
        for k in keys:
            if k != main:
                same[k] = main
        if given and sur:
            # The whole name from the two forms: "Farzana J" + "F. Joseph".
            shown[main] = f"{given[0].title()} {sur[0].title()}"
    for k in list(same):
        seen_k = {k}
        while same[k] in same and same[k] not in seen_k:
            seen_k.add(same[k])
            same[k] = same[same[k]]
    shown.update(full)

    def display(k: str) -> str:
        k = same.get(k, k)
        n = shown.get(k, k)
        n = re.sub(r"\s+", " ", n).strip(" .")
        return n.title() if n.isupper() or n.islower() else n

    # The school's staff list: every spelling to a name on it.
    people = []
    for p in staff or []:
        nm = _staff_name(p.get("name") or "")
        if nm:
            people.append((nm, _lk(nm), [_lk(w) for w in nm.split()],
                           {_concept(x) for x in p.get("subjects") or [] if x}))

    def initials_score(w: str, words: list[str]) -> float:
        """"K. Rao", "Rao K.", "Kavitha R" against Kavitha Rao."""
        toks = re.findall(r"[a-z]+", (w or "").lower())
        longs, shorts = [t for t in toks if len(t) > 1], [t for t in toks if len(t) == 1]
        if not longs or not shorts or len(words) < 2:
            return 0
        if not all(t in words for t in longs):
            return 0
        rest = [x for x in words if x not in longs]
        return 3 if all(any(x.startswith(sh) for x in rest) for sh in shorts) else 0

    def name_score(k: str, key: str, words: list[str]) -> float:
        if not k:
            return 0
        if k == key:
            return 4
        if len(k) >= 3 and (key.startswith(k) or any(w.startswith(k) for w in words)):
            return 3
        if len(key) >= 4 and k.startswith(key):
            return 2.5
        if _close(k, key) or any(_close(k, w) for w in words if len(w) >= 4):
            return 2
        return 0

    votes: dict[str, Counter] = {}

    matched: dict[tuple, str | None] = {}

    def staff_match(k: str, code: str | None, use_votes: bool = False, raw: str = "") -> str | None:
        # The same spelling in the same subject comes up hundreds of times
        # (every lesson of a week): worked out once. The votes are all in
        # before the first call that uses them.
        key = (k, code, use_votes, raw)
        if key not in matched:
            matched[key] = staff_match_once(k, code, use_votes, raw)
        return matched[key]

    def staff_match_once(k: str, code: str | None, use_votes: bool = False, raw: str = "") -> str | None:
        if not people:
            return None
        want = _concept(code) if code else ""
        scored = []
        for nm, key, words, subs in people:
            sc = name_score(k, key, words) or (initials_score(raw, words) if raw else 0)
            if not sc:
                continue
            if want and want in subs:
                sc += 1.5
            if use_votes and code and votes.get(code):
                top = votes[code].most_common(1)[0][0]
                if top in subs:
                    sc += 0.5
            scored.append((sc, nm))
        if not scored:
            return None
        scored.sort(reverse=True)
        if len(scored) > 1 and scored[0][0] == scored[1][0] and scored[0][1] != scored[1][1]:
            return None
        return scored[0][1]

    def final_names(code, raws, keys, use_votes=False):
        out = []
        for w, k in zip(raws, keys):
            m = staff_match(_lk(w), code, use_votes, raw=w) or staff_match(same.get(k, k), code, use_votes)
            out.append(m or display(k))
        return out

    if people:
        # What each subject's teachers mostly teach, to break a tie ("2LN-ABI":
        # the other 2LN teachers are Tamil teachers, so Abirami not Abinaya).
        for _, code, keys, raws in resolved:
            for nm in final_names(code, raws, keys):
                subs = next((p[3] for p in people if p[0] == nm), set())
                for c in subs:
                    votes.setdefault(code, Counter())[c] += 1

    tables = []
    days = sorted({d for b in blocks for d in b["days"]})
    periods = max((n for b in blocks for (_, n) in b["cells"]), default=0)
    # The bell times and breaks most sections have (the primary and senior
    # school can ring differently - timetable_reader says so).
    def commonest(key):
        seen = Counter(json.dumps(b[key], sort_keys=True) for b in blocks if b.get(key))
        return json.loads(seen.most_common(1)[0][0]) if seen else None
    bells = {int(k): v for k, v in (commonest("bells") or {}).items()}
    breaks = commonest("breaks") or []
    for b in blocks:
        per: dict[str, Counter] = {}
        n_cells = Counter()
        lessons = []
        for i, (bb, code, who, raws) in enumerate(resolved):
            if bb is not b:
                continue
            n_cells[code] += 1
            names = final_names(code, raws, who, use_votes=True)
            per.setdefault(code, Counter()).update(names)
            lessons.append({"day": slot_of[i][0], "period": slot_of[i][1], "subject": spelt.get(code, code.upper()),
                            "teachers": names if len(names) == len(code.split("/")) else list(dict.fromkeys(names)),
                            **({"heading": heading_of[i]} if heading_of[i] else {})})
        grade, sec = b["section"]
        if grade.isdigit():
            grade = next(r for r, n in _ROMAN_N.items() if n == int(grade)).upper()
        items = []
        for code, n in n_cells.items():
            teachers = [t for t, _ in per[code].most_common()]
            # One teacher a line: a name may have a slash in it ("Kalkath/Joseph").
            items.append((spelt.get(code, code.upper()), str(n), "".join(f"{t}\n" for t in teachers)))
        tables.append({"label": f"Class {grade} {sec}", "items": items, "by_teacher": False,
                       "timetable": True,
                       "class_teacher": (staff_match(_lk(b["class_teacher"]), None) or display(_lk(b["class_teacher"])))
                       if b["class_teacher"] else "",
                       "week": {"days": days, "periods": periods, "bell_times": bells, "breaks": breaks},
                       "lessons": lessons, "unread": unread.get(id(b), []),
                       "own_bells": {int(k): v for k, v in (b.get("bells") or {}).items()}})
    return tables


def name_list(sheets: list[tuple[str, list[list[str]]]]) -> list[dict]:
    """A staff list: names with Mr / Mrs / Ms down a column, under the
    department they belong to ("HIGH SCHOOL ENGLISH", "PHY/CHEM").
    [{"name", "subjects"}], one per person however often they're listed."""
    best: list[dict] = []
    for _, rows in sheets:
        width = max((len(r) for r in rows), default=0)
        for c in range(width):
            col = [(r[c].strip() if c < len(r) else "") for r in rows]
            titled = [v for v in col if v and _TITLE.match(v) and len(v.split()) <= 6]
            if len(titled) < 5:
                continue
            people: dict[str, dict] = {}
            heading: list[str] = []
            for v in col:
                if not v or _COUNT.match(v):
                    continue
                if _TITLE.match(v) and len(v.split()) <= 6:
                    nm = _staff_name(v)
                    rec = people.setdefault(_lk(nm), {"name": nm, "subjects": []})
                    rec["subjects"] += [h for h in heading if h not in rec["subjects"]]
                elif not is_label(v) or _LEVEL_WORDS.search(v):
                    heading = [h.replace("-", " ").strip() for h in _heading_subjects(v)]
            if len(people) > len(best):
                best = list(people.values())
    return best


def plan_tables(sheets: list[tuple[str, list[list[str]]]], staff: list[dict] | None = None,
                timetable_sheets: list | None = None, short_ok: bool = False) -> tuple[str, list[dict]]:
    """Every class table in the file, whichever way it's written: the
    Subjects | Periods | Teacher tables, a grid of counts, side blocks.
    The best sheet's, plus any other sheet nearly as full (a Word document's
    tables are often one class range each)."""
    from app.services.timetable_reader import find_grids, read_timetable

    # Last year's timetable, every sheet together: one teacher is written
    # the same short way on the primary sheet and the senior one.
    tt_sheets = timetable_sheets or sheets
    reading = read_timetable(tt_sheets, staff)
    timetable = reading["tables"] if reading else []
    proper = max(((_class_score(tb), t, tb) for t, rows in sheets for tb in [_class_tables(rows, short_ok)]),
                 key=lambda x: x[0], default=(0, "", []))
    # A teacher's grid ("TGT: ART 1", cells "VII B") can pass for a class
    # table: the timetable reading wins when it reads more.
    if len(proper[2]) >= 2 and not (timetable and _class_score(timetable) > proper[0]):
        return proper[1], proper[2]
    scored = [(_class_score(tb), t, tb) for t, rows in sheets
              for tb in [max([_grid(rows, short_ok) or _side_blocks(rows, short_ok), _teacher_lists(rows)],
                             key=_class_score)]]
    if timetable and _class_score(timetable) >= sum(sc for sc, _, _ in scored):
        return ", ".join(dict.fromkeys(g["sheet"] for g in find_grids(tt_sheets))) or sheets[0][0], timetable
    top = max((s for s, _, _ in scored), default=0)
    if top == 0:
        return proper[1], proper[2]
    keep = [(t, tb) for s, t, tb in scored if s and s >= top * 0.2]
    # The same class on two sheets (primary and high school lists both
    # naming Class 5 A): one table.
    merged: dict[str, dict] = {}
    for _, tb in keep:
        for x in tb:
            k = _key(x["label"])
            if k in merged:
                merged[k]["items"] = merged[k]["items"] + [i for i in x["items"] if i not in merged[k]["items"]]
            else:
                merged[k] = {**x, "items": list(x["items"])}
    return ", ".join(t for t, _ in keep), list(merged.values())


def _headed_names(sheets) -> list[str]:
    """The values under each sheet's subject heading, where the rules find one."""
    out = []
    for _, rows in sheets:
        idx, mapping = _header_row(rows, "subjects")
        cols = [i for i, f in mapping.items() if f == "name"]
        # Class labels ("Class VI") under it are a list per class, not subjects.
        out += [r[i].strip() for r in rows[idx + 1:] for i in cols
                if i < len(r) and r[i].strip() and not is_label(r[i], True)]
    return out


def _split_names(cell: str) -> list[str]:
    """A subject list's cell naming several: "English Core, Physics, Chemistry",
    "Physical Education / Psychology". Split only when every part reads as a
    subject name; a note with commas in it stays whole (and is a label)."""
    parts = [x.strip(" .") for x in re.split(r"\s*[,;]\s*|\s+/\s+", cell) if x.strip(" .")]
    if len(parts) > 1 and all(len(x.split()) <= 4 and ":" not in x and not is_label(x, True) for x in parts):
        return parts
    return [cell.strip()]


def _split_people(cell: str) -> list[str]:
    """"Zareena/Shallu", "A, B & C"; one a line when the cell has line breaks
    (a timetable's teachers, where a name may hold a slash)."""
    out = []
    # (a timetable's teachers end each name with a line break, even one alone)
    pieces = cell.split("\n") if "\n" in cell else re.split(r"\s*(?:/|,|&|\band\b|\+)\s*", cell)
    for p in pieces:
        p = p.strip(" .-")
        if p and _key(p) not in _NOT_A_TEACHER and not is_label(p):
            out.append(p)
    return out


def _split_subjects(cell: str, seps: str = "/,+&") -> list[str]:
    """"Maths/Bio" is two, "English Lit + Lib" two; "Eng (Lang/Lit)" stays
    whole - what's in brackets belongs to the word before it."""
    parts, depth, cur = [], 0, ""
    for ch in cell:
        depth += ch == "("
        depth -= ch == ")" and depth > 0
        if depth == 0 and ch in seps:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    parts.append(cur)
    return [p.strip(" .-") for p in parts if p.strip(" .-")]


def _from_class_tables(tables: list[dict], kind: str, school_grades: list[str]) -> tuple[list[str], list[list[str]], dict]:
    """The class tables as one plain table the rest of the importer reads:
    subjects, or teachers with what and which classes they teach."""
    if kind == "subjects":
        per_table = [{s for subj, _, _ in t["items"] for s in _subject_parts(subj)} for t in tables]
        names = list(dict.fromkeys(s for t in tables for subj, _, _ in t["items"] for s in _subject_parts(subj)))
        # "E" in one class's list and "English" in the others, never both in
        # one class: the same subject, shortened.
        same = {}
        for x in names:
            k = _key(x)
            if len(k) > 2 or k in _SUBJECT_ALIASES:
                continue
            cands = [n for n in names if n != x and _key(n).startswith(k) and _concept(n) in _CONCEPT_NAMES
                     and not any(x in t and n in t for t in per_table)]
            if len(cands) == 1:
                same[x] = cands[0]
        names = [n for n in names if n not in same]
        return ["Subject"], [[n] for n in names], {0: "name"}
    teachers: dict[str, dict] = {}
    for t in tables:
        grade = _grade_of(t["label"])
        for subj, _, cell in t["items"]:
            people, subjects = _split_people(cell), _split_subjects(subj)
            # "Maths/Bio" taught by "Aman/Deepak": Aman Maths, Deepak Bio.
            paired = len(people) == len(subjects) > 1
            for i, person in enumerate(people):
                rec = teachers.setdefault(_key(person), {"name": person, "subjects": [], "grades": []})
                rec["subjects"] += [subjects[i]] if paired else subjects
                if grade:
                    rec["grades"].append(grade)
    headings = ["Teacher", "Subjects"] + (["Classes"] if school_grades else [])
    body = [[r["name"], ";".join(dict.fromkeys(r["subjects"]))]
            + ([";".join(dict.fromkeys(r["grades"]))] if school_grades else []) for r in teachers.values()]
    mapping = {0: "name", 1: "qualified_subjects"} | ({2: "qualified_grades"} if school_grades else {})
    return headings, body, mapping


_TEACHING_POST = re.compile(r"\b(?:PRT|TGT|PGT|PET|PTI|teacher|lecturer|instructor|coach|faculty|librarian|"
                            r"special\s*educator|educator|tutor|trainer)\b", re.I)
_NON_TEACHING = re.compile(
    r"\b(?:principal|vice\s*principal|head\s*master|headmaster|head\s*mistress|headmistress|director|manager|"
    r"correspondent|administrator|admin|office|clerk|accountant|cashier|peon|sub\s*staff|attender|attendant|"
    r"ayah|aaya|driver|conductor|watchman|security|guard|gardener|sweeper|cook|helper|lab\s*assistant|"
    r"technician|receptionist|nurse|counsell?or|warden|store\s*keeper|housekeeping|maid|electrician|"
    r"plumber|mts|multi\s*tasking)\b", re.I)


def _grade_lists(sheets) -> list[tuple[str, list[str]]]:
    """Lines of "Class VI: English, Maths, Science" (or the class in one
    cell and the list in the next): [(class, [subjects])]."""
    out = []
    for _, rows in sheets:
        for r in rows:
            cells = [c.strip() for c in r if c and c.strip()]
            if not cells:
                continue
            # "7." or "9)" numbering a list is a serial number, not Class 7.
            serial = re.fullmatch(r"\d{1,2}\s*[.)]", cells[0])
            if len(cells) >= 2 and not serial and (_CLASS_LABEL.match(cells[0]) or _grade_of(cells[0])) \
                    and len(cells[0]) <= 20:
                label, rest = cells[0], ", ".join(cells[1:])
            else:
                m = re.match(r"^((?:class|grade|std\.?|standard)\s*[-:]?\s*[0-9IVXivx]{1,4}\b[^:–-]{0,12})\s*[:–-]\s*(.+)$",
                             cells[0], re.I)
                if not m:
                    continue
                label, rest = m.group(1).strip(), m.group(2)
            items = [y for x in re.split(r"\s*[,;]\s*", rest) if x.strip(" .") for y in _subject_parts(x.strip(" ."))]
            if len(items) >= 2 and _grade_of(label):
                out.append((label, items))
    return out


def _department(text: str) -> list[str] | None:
    """"ENGLISH DEPARTMENT", "Dept. of Maths", "SCIENCE FACULTY", "PHY/CHEM" ->
    its subjects; None if the line isn't a department."""
    t = text.strip()
    if _TITLE.match(t) or re.search(r"\d", t) or len(t) > 60:
        return None
    marked = re.search(r"\b(?:department|dept\.?|faculty|section|wing)\b", t, re.I)
    core = re.sub(r"\b(?:department|dept\.?|faculty|section|wing|of|the|teachers?|staff)\b", " ", t, flags=re.I)
    core = _LEVEL_WORDS.sub(" ", core).strip(" -–:.")
    if not core:
        return None
    parts = [core] if _subjectish(core) else [p.strip() for p in re.split(r"[,/]|\band\b", core) if p.strip()]
    if not parts or not (marked or all(_subjectish(p) for p in parts)):
        return None
    return parts


def _post_subjects(post: str) -> list[str]:
    """"TGT (Maths)", "PGT - Physics", "TGT(English)", "PRT: EVS" -> the subject."""
    m = re.search(r"\(([^)]+)\)", post) or re.search(
        r"^\s*(?:PRT|TGT|PGT|PET|PTI|teacher|lecturer)\b\s*[-–:,/]?\s*(.+)$", post, re.I)
    if not m:
        return []
    inner = re.sub(r"^\s*(?:PRT|TGT|PGT|PET|PTI)\b\s*[-–:]?\s*", "", m.group(1), flags=re.I).strip(" -–:.")
    if not inner or _NON_TEACHING.search(inner) or re.fullmatch(r"(?:PRT|TGT|PGT|PET|PTI)", inner, re.I):
        return []
    return _split_items(inner)


def _clean_person(name: str) -> str:
    """"Shri. Anand Raj", "MS.SANGEETHA", "|Mary", "Vidya (Tgt)" -> a clean name."""
    n = re.sub(r"^[|\\/*#•·\-–_.,\s]+|[|\\/*#•·\-–_,\s]+$", "", name)
    n = _POST_MARK.sub("", n)
    n = re.sub(r"\s+", " ", _TITLE.sub("", n)).strip(" .,")
    if not n:
        return name.strip()
    return " ".join(w[:1].upper() + w[1:].lower() if (w.isupper() and len(w) > 2) or w.islower() else w
                    for w in n.split())


_EMAIL = re.compile(r"[^@\s,;]+@[^@\s,;]+\.[A-Za-z]{2,}")
# "28", "28 periods", "28 pds", "28/week", "28.0" from Excel: one number.
_WORKLOAD = re.compile(r"(\d{1,2})(?:\.0)?\s*(?:periods?|pds?\.?|p\s*/\s*w|per\s*week|/\s*week|a\s*week)?", re.I)
# A grades cell meaning every grade.
_ALL_GRADES = {"all", "allgrades", "allclasses", "allstandards", "everygrade", "everyclass", "allsections"}


def _check_fields(rec: dict) -> list[str]:
    """A staff row's email and workload read as values, or left empty with a
    note: what the preview shows is what's saved, and nothing is guessed."""
    notes = []
    email = rec.get("email", "")
    if email:
        if _EMAIL.fullmatch(email):
            pass
        else:
            del rec["email"]
            if _key(email) not in _NOTHING and _key(email) not in ("nill", "notavailable", "none"):
                notes.append(f"“{email}” isn't an email address, so none is saved")
    load = rec.get("max_periods_per_week", "")
    if load:
        m = _WORKLOAD.fullmatch(load.strip())
        if m:
            rec["max_periods_per_week"] = m.group(1)
        else:
            del rec["max_periods_per_week"]
            if _key(load) not in _NOTHING:
                notes.append(f"Workload “{load}” isn't one number, so no weekly maximum is set")
    return notes


def _teachers_across(sheets, school_subjects) -> list[list[str]] | None:
    """Teachers' names along the top, subjects down the side, a mark where a
    teacher teaches it - turned so each teacher is a row: [["Teacher",
    subject...], [name, mark...]...]. None unless the side really is
    subjects and the cells really are marks."""
    known_here = {_key(s) for s in school_subjects}
    for _, rows in sheets:
        rows = [r for r in rows if any(c.strip() for c in r)]
        if len(rows) < 3:
            continue
        head, body = rows[0], rows[1:]
        names = [h.strip() for h in head[1:]]
        side = [r[0].strip() for r in body if r and r[0].strip()]
        cells = [c.strip() for r in body for c in r[1:len(head)] if c.strip()]
        subjectish = sum(1 for s in side if _known(s) or _key(s) in known_here)
        if (sum(1 for x in names if x) >= 2 and subjectish >= max(2, 0.7 * len(side)) and cells
                and all(len(c) <= 3 for c in cells) and not any(_known(x) or _key(x) in known_here for x in names if x)):
            out = [["Teacher"] + side]
            for j, name in enumerate(names, start=1):
                if name:
                    out.append([name] + [(r[j].strip() if j < len(r) else "") for r in body if r and r[0].strip()])
            return out
    return None


def smart_rows(kind: str, filename: str, content: bytes, school_subjects=(), school_grades=(),
               ai=None, aliases: dict | None = None, review: bool = False) -> tuple[list[dict], dict]:
    """The file's rows keyed by bulk_import's field names, with subjects and
    grades already matched to the school's own, and an account of how it was
    read: {"sheet", "header_row", "layout", "read_as", "matched", "used_ai"}.
    `aliases`: the school's confirmed short forms, {"subject": {key: name},
    "teacher": {key: name}} (services/aliases.py) - read before anything
    else and never asked about again.

    review (the teachers import's preview, build_preview): a staff list read
    for a coordinator to check - nothing guessed is applied before they say
    yes, workloads and emails are read as values or flagged, people left out
    are named. Other callers (last year's timetable reader) read as before."""
    ai = LiveAI() if ai is None else ai
    # Read with care: a subject list always, a staff list when it's previewed.
    careful = kind == "subjects" or (kind == "teachers" and review)
    left_out: list[str] = []
    school_subjects, school_grades = list(school_subjects), list(school_grades)
    subject_aliases = (aliases or {}).get("subject") or {}
    teacher_aliases = (aliases or {}).get("teacher") or {}

    sheets = read_sheets(filename, content, kind)
    # One small table per class, anywhere on a sheet: read every one of them.
    # Or a grid of counts per class, or a column of subjects per stream.
    by_class = plan_tables(sheets, short_ok=kind == "subjects")
    class_tables = by_class[1] if len(by_class[1]) >= 2 else []
    if kind == "subjects" and class_tables:
        # A list with a subject heading ("Name of the Subject | Code | Room |
        # Periods") can pass for class tables made of one of its other columns
        # (rooms beside periods, "IX & X" in the title). Tables that share no
        # names with the heading's column aren't the subjects: the list is.
        headed = {_key(v) for v in _headed_names(sheets)}
        if headed and not headed & {_key(x) for t in class_tables for x, _, _ in t["items"]}:
            class_tables = []

    # "Class VI: English, Maths, Science" - a line of subjects per class. Not
    # on a list with a subject heading: its serial numbers ("1.", "2.") aren't
    # classes.
    # A staff list with a Name column ("Name | Subjects | Classes 6 to 8")
    # can pass for class tables with no teachers in them: it's a staff list.
    named = any("name" in _header_row(rows, kind)[1].values() for _, rows in sheets) if kind == "teachers" else False
    no_teachers = class_tables and not any(cell for t in class_tables for _, _, cell in t["items"])
    if no_teachers and kind == "teachers" and named:
        class_tables = []
    if class_tables and kind == "teachers" and not any(cell for t in class_tables for _, _, cell in t["items"]):
        raise ValueError(
            "This file has the periods for each class but no teachers' names in it. Upload it under "
            "Subjects to add its subjects, or at the top of Setup (Start from last year's timetable) to fill in "
            "every class's periods. Then upload a staff list here."
        )

    if kind == "subjects" and not class_tables and len(_headed_names(sheets)) < 2:
        by_grade = _grade_lists(sheets)
        if len(by_grade) >= 2:
            class_tables = [{"label": g, "items": [(x, "", "") for x in subs]} for g, subs in by_grade]

    used_ai = False
    layout = "rows"
    if class_tables:
        title, layout = by_class[0], "class_tables"
        headings, body, mapping = _from_class_tables(class_tables, kind, school_grades)
        rows, idx = [headings] + body, 0
    else:
        best = None
        for title, rows in sheets:
            idx, mapping = _header_row(rows, kind)
            score = len(mapping) + (2 if {"name", "first_name"} & set(mapping.values()) else 0)
            if best is None or score > best[0]:
                best = (score, title, rows, idx, mapping)
        _, title, rows, idx, mapping = best
        headings = rows[idx]
        body = [r for r in rows[idx + 1:] if any(r)]

    def confirm(headings, body, mapping):
        answer = ai.columns(headings, body[:_SAMPLE_ROWS], kind, school_subjects)
        if not answer:
            return None, mapping
        merged = dict(mapping)
        for i, f in answer["columns"].items():
            merged[i] = f  # the AI's reading wins, "ignore" included
        merged = {i: f for i, f in merged.items() if f != "ignore"}
        return answer["layout"], merged

    rule_names = "name" in mapping.values()
    found_layout, confirmed = (layout, mapping) if class_tables else confirm(headings, body, mapping)
    if class_tables:
        found_layout = None
    elif found_layout is None and kind == "teachers":
        if review:
            # "Class 6 | Class 7" over ticks is a column per grade, not a list of grades.
            for i in [i for i, f in mapping.items() if f == "qualified_grades"]:
                vals = [r[i].strip() for r in body if i < len(r) and r[i].strip()]
                if re.search(r"\d|\b[ivx]+\b", headings[i], re.I) and vals and all(len(v) <= 3 for v in vals):
                    del mapping[i]
        mapping = _rule_marks(headings, body, mapping, school_subjects, school_grades)
    if found_layout is not None:
        used_ai = True
        mapping = confirmed
        if found_layout == "teachers_across" and kind == "teachers":
            layout = "teachers_across"
            rows = _transpose(rows, idx)
            idx, mapping = _header_row(rows, kind)
            headings = rows[idx]
            body = [r for r in rows[idx + 1:] if any(r)]
            _, mapping = confirm(headings, body, mapping)

    # One name column only, the first - but a subject list can have several
    # columns of subjects ("Compulsory | Elective").
    seen_single = set()
    for i in sorted(mapping):
        f = mapping[i]
        if f not in LIST_FIELDS and f not in ("subject_mark", "grade_mark") and not (kind == "subjects" and f == "name"):
            if f in seen_single:
                del mapping[i]
            seen_single.add(f)

    # A subject list with no heading row: the rules found none and the AI
    # called its first line the heading - but that line is a subject
    # ("English | " over "Hindi"), so it's read like the rest.
    if kind == "subjects" and not class_tables and not rule_names and idx >= 0:
        name_cols = [i for i, f in mapping.items() if f == "name"]
        firsts = [headings[i] for i in name_cols if i < len(headings) and headings[i].strip()]
        known_here = {_key(x) for x in school_subjects}
        if firsts and all((_known(h) or _key(h) in known_here) and not is_label(h, True) for h in firsts):
            body = [headings] + body
            headings = [""] * len(headings)

    if not ({"name", "first_name"} & set(mapping.values())) and kind == "subjects" and not class_tables:
        # No heading anywhere - a bare list of subjects: the column with the
        # most names in it.
        all_rows = [r for r in rows if any(r)]
        width = max((len(r) for r in all_rows), default=0)
        counts = [sum(1 for r in all_rows if i < len(r) and r[i].strip() and not _COUNT.match(r[i])
                      and not is_label(r[i], True)) for i in range(width)]
        if counts and max(counts) >= 2:
            col = counts.index(max(counts))
            headings, body, mapping, idx = [""] * width, all_rows, {col: "name"}, -1
    if not ({"name", "first_name"} & set(mapping.values())) and kind == "teachers" and not class_tables:
        people = name_list(sheets)
        if people:
            layout = "name_list"
            headings = ["Teacher", "Department"]
            body = [[p["name"], ";".join(p["subjects"])] for p in people]
            mapping, idx = {0: "name", 1: "qualified_subjects"}, -1
    if not ({"name", "first_name"} & set(mapping.values())) and any(
            all(len([c for c in r if c.strip()]) <= 1 for r in rws) for t, rws in sheets if t == "the text"):
        # Typed text with no headings: "Priya Sharma - Maths", one a line.
        listed = _list_rows([r[0] for t, rws in sheets if t == "the text" for r in rws if r and r[0].strip()], kind)
        if listed:
            headings, body = listed[0], listed[1:]
            mapping = {0: "name"} | ({1: "qualified_subjects"} if kind == "teachers" and len(headings) > 1 else {})
            idx = -1
    if not ({"name", "first_name"} & set(mapping.values())) and kind == "teachers" and review and not class_tables:
        # Teachers across the top and subjects down the side, read without the AI.
        across = _teachers_across(sheets, school_subjects)
        if across:
            layout = "teachers_across"
            headings, body = across[0], across[1:]
            mapping, idx = {0: "name"} | {j: "subject_mark" for j in range(1, len(headings))}, -1
    if not ({"name", "first_name"} & set(mapping.values())):
        what = "subject" if kind == "subjects" else "teacher"
        raise ValueError(
            f"Couldn't find the column with each {what}'s name. Give that column a heading like "
            f"\"{what.capitalize()} name\" and upload again."
        )

    # Read every row, as typed. A row with only a department in it ("ENGLISH
    # DEPARTMENT") gives its subject to the teachers under it.
    raw_rows = []
    department: list[str] = []
    for row in body:
        filled = [v.strip() for v in row if v and v.strip()]
        if kind == "teachers" and len(filled) == 1 and _department(filled[0]) is not None:
            department = _department(filled[0])
            continue
        rec: dict = {}
        subjects: list[str] = []
        grades: list[str] = []
        names_here: list[str] = []
        first = last = post = ""
        for i, field in sorted(mapping.items()):
            value = row[i].strip() if i < len(row) else ""
            if not value:
                continue
            if field == "name" and kind == "subjects":
                names_here += _split_names(value)
            elif field == "qualified_subjects":
                subjects += _split_items(value)
            elif field == "qualified_grades":
                grades += [g for x in _split_items(value) for g in re.split(r"\s*(?:&|\band\b)\s*", x) if g]
            elif field == "subject_mark":
                if _marked(value):
                    subjects.append(headings[i].strip())
            elif field == "grade_mark":
                if _marked(value):
                    grades.append(headings[i].strip())
            elif field == "first_name":
                first = value
            elif field == "last_name":
                last = value
            elif field == "designation":
                post = value
                subjects += _post_subjects(value)
            else:
                rec.setdefault(field, value)
        if kind == "subjects":
            # Each subject the row names is a row of its own, with the row's room.
            for n in dict.fromkeys(names_here):
                # "- Mrs. K. Fernandes" under a class list: who wrote it, not a subject.
                if not is_label(n, True) and not _PERSON.match(n.lstrip("-–—•* ")):
                    raw_rows.append(({**rec, "name": n}, [], []))
            continue
        if not rec.get("name") and (first or last):
            rec["name"] = f"{first} {last}".strip()
        # Headings repeated down the sheet, totals, class labels, notes.
        subjects = [x for x in subjects if not is_label(x)]
        notes_here: list[str] = []
        if kind == "teachers" and department and not subjects:
            subjects = list(department)
            if review:
                notes_here.append(f"Subjects from the heading above: {', '.join(department)}")
        typed_name = rec.get("name", "")
        if kind == "teachers" and rec.get("name"):
            if review:
                # "Ramu (Driver)": the post written beside the name.
                bracket = re.search(r"\(([^)]*)\)\s*$", rec["name"])
                if bracket and not post and _NON_TEACHING.search(bracket.group(1)):
                    post = bracket.group(1)
            if post and _NON_TEACHING.search(post) and not _TEACHING_POST.search(post):
                if review:
                    who = _clean_person(re.sub(r"[(][^)]*[)]\s*$", "", rec["name"]))
                    left_out.append(f"{who} ({post.strip()})")
                continue  # the principal, the office, the drivers: not on the timetable
            rec["name"] = _clean_person(rec["name"])
            if review:
                notes_here += _check_fields(rec)
        if rec.get("name") and not is_label(rec["name"]) and _key(rec["name"]) not in (
                _NOT_A_TEACHER if kind == "teachers" else set()):
            if kind == "teachers" and _key(rec["name"]) in teacher_aliases:
                rec["name"] = teacher_aliases[_key(rec["name"])]
            if notes_here:
                rec["__notes"] = notes_here
            raw_rows.append((rec, subjects, grades))
        elif review and rec.get("name") and _key(rec["name"]) in _NOT_A_TEACHER:
            left_out.append(f"{typed_name.strip()} (not a person's name)")

    # What the subject and grade values mean.
    from app.services.bulk_import import _resolve_grades

    subject_items = sorted({s for _, subs, _ in raw_rows for s in subs}
                           | ({r["name"] for r, _, _ in raw_rows} if kind == "subjects" else set()))
    grade_items = sorted({g for _, _, gs in raw_rows for g in gs})
    by_rule_subjects = _rule_subjects(subject_items, school_subjects, subject_aliases,
                                      ambiguous_as_typed=careful)
    by_rule_grades = {g: _resolve_grades(g, school_grades)[0] for g in grade_items}
    unsure_grades = [g for g in grade_items if not by_rule_grades[g]]
    # What the school confirmed before isn't put to the AI or asked again.
    settled = {i for i in subject_items if _key(i) in subject_aliases}
    ask_items = [i for i in subject_items if i not in settled]
    answer = ai.values(ask_items, unsure_grades, school_subjects, school_grades) if (
        ask_items or unsure_grades) else None
    if answer:
        used_ai = True
    subject_meaning = {i: (_checked(i, answer["subjects"][i], by_rule_subjects[i], keep_known=careful)
                           if answer and i in answer["subjects"] and i not in settled else by_rule_subjects[i])
                       for i in subject_items}
    grade_meaning = {g: by_rule_grades[g] or ((answer or {}).get("grades", {}).get(g) or []) for g in grade_items}

    # A reading only the AI made (the rules didn't reach it) is worth a look
    # before saving: "Comp Sci" -> Computer Science?
    def low(xs):
        return [x.lower() for x in xs]

    doubtful_subjects = {i for i in ask_items if answer and i in answer["subjects"]
                         and subject_meaning[i] and low(subject_meaning[i]) != low(by_rule_subjects[i])
                         # On a subject list the AI keeping a name as typed is no rename
                         # to ask about ("Moral Science" stays Moral Science).
                         and not (careful and low(subject_meaning[i]) == [i.lower()])}
    if careful:
        # "Games" as Physical Education: usually right, the school's to confirm.
        # Another spelling of the same name ("Art & Craft" as Art and Craft) isn't.
        doubtful_subjects |= {i for i in subject_items if i not in settled and _key(i) in _SOFT
                              and subject_meaning[i] and low(subject_meaning[i]) != [i.lower()]
                              and not all(_key(m) in _SOFT for m in subject_meaning[i])}
    # Kept as typed and not asked about: "Lang" with no reading at all, a
    # language slot - named to the school instead of guessed.
    unclear = {} if not careful else {
        **{i: "could mean more than one subject, so it's kept as typed" for i in subject_items
           if _key(i) in _AMBIGUOUS and i not in doubtful_subjects and i not in settled},
        **{i: "is a language slot, not one subject: add the languages that fill it, or keep it as typed"
           for i in subject_items if _concept(i) in _SLOTS and i not in settled},
        # The school's own code ("ESK", "MSC"): never expanded by guesswork.
        **{i: "is a short form we don't recognise, so it's kept as typed" for i in subject_items
           if re.fullmatch(r"[A-Z]{2,4}", i.strip()) and _key(i) not in _SUBJECT_ALIASES and _key(i) not in _AMBIGUOUS
           and i not in settled and i not in doubtful_subjects and low(subject_meaning[i]) == [i.strip().lower()]}}
    doubtful_grades = {g for g in grade_items if not by_rule_grades[g] and grade_meaning[g]}

    matched, doubtful = [], []
    for item, means in subject_meaning.items():
        if means and [m.lower() for m in means] != [item.lower()]:
            matched.append(f"“{item}” as {', '.join(means)}")
            if item in doubtful_subjects:
                doubtful.append(f"“{item}” as {', '.join(means)}")
    for item, means in grade_meaning.items():
        if means and not (len(means) == 1 and means[0].lower() == item.lower()):
            matched.append(f"“{item}” as {', '.join(means)}")
            if item in doubtful_grades:
                doubtful.append(f"“{item}” as {', '.join(means)}")

    out, notes, seen_names, row_items = [], [], set(), []
    room_conflicts: dict[str, list[str]] = {}
    for rec, subjects, grades in raw_rows:
        row_notes = list(rec.pop("__notes", []))
        for item in dict.fromkeys(subjects + ([rec["name"]] if kind == "subjects" else [])):
            if item in doubtful_subjects:
                row_notes.append(f"“{item}” → {', '.join(subject_meaning[item])}?")
            elif item in unclear:
                row_notes.append(f"“{item}” {unclear[item]}")
        for item in dict.fromkeys(grades):
            if item in doubtful_grades:
                row_notes.append(f"“{item}” → {', '.join(grade_meaning[item])}?")
        notes.append(row_notes)
        raw_name = rec["name"]
        if kind == "subjects":
            # A reading only the AI made waits for the school's yes (make_questions):
            # until then the row keeps the name as typed, so two typed names are
            # never folded into one row on the AI's word alone, and "No" keeps it.
            names = ([rec["name"]] if rec["name"] in doubtful_subjects
                     else subject_meaning.get(rec["name"]) or [rec["name"]])
            rec = {**rec, "name": names[0]}
            # The same subject from several class tables, or spelt two ways: once.
            if rec["name"].lower() in seen_names:
                notes.pop()
                # Still remember which typed names became it.
                for j, (prev, items) in enumerate(zip(out, row_items)):
                    if prev["name"].lower() == rec["name"].lower():
                        items.append(raw_name)
                        # A room type on any copy is kept; two different ones are
                        # the school's to choose, not whichever row came first.
                        mine, theirs = rec.get("required_room_type", ""), prev.get("required_room_type", "")
                        if mine and not theirs:
                            prev["required_room_type"] = mine
                        elif mine and _norm(mine) != _norm(theirs):
                            room_conflicts.setdefault(prev["name"], [theirs]).append(mine)
                            note = f"Given two room types: {', '.join(dict.fromkeys(room_conflicts[prev['name']]))}"
                            notes[j] = [n for n in notes[j] if not n.startswith("Given two room types")] + [note]
                continue
            seen_names.add(rec["name"].lower())
        else:
            canon = []
            for s in subjects:
                # Previewed: a reading only the AI made waits for a yes (make_questions),
                # so the qualification stays as typed and "No" can't drop another one.
                means = [s.strip()] if careful and s in doubtful_subjects else subject_meaning.get(s, [])
                for m in means:
                    if m.lower() not in {c.lower() for c in canon}:
                        canon.append(m)
            if canon:
                rec["qualified_subjects"] = ";".join(canon)
            if {"qualified_grades", "grade_mark"} & set(mapping.values()):
                resolved, unknown = [], []
                for g in grades:
                    m = grade_meaning.get(g) or []
                    (resolved.extend(m) if m else unknown.append(g))
                if careful and any(_key(g) in _ALL_GRADES for g in unknown):
                    # "All": every grade, said plainly.
                    unknown = [g for g in unknown if _key(g) not in _ALL_GRADES]
                    resolved = []
                    rec["qualified_grades"] = ""
                    row_notes.append("Every grade")
                elif careful and unknown and not resolved:
                    # Nothing here to go on: shown as it will be saved, and said why.
                    rec["qualified_grades"] = ""
                    row_notes.append(f"{', '.join(f'“{g}”' for g in unknown)} isn't one of the school's grades: a new "
                                     f"teacher would be eligible for every grade, so fix it in the sheet or on the "
                                     f"teacher after importing")
                else:
                    # Unknown ones are left as typed, so the import names them.
                    rec["qualified_grades"] = ";".join(dict.fromkeys(resolved + unknown))
        out.append(rec)
        row_items.append([raw_name] if kind == "subjects" else list(dict.fromkeys(subjects)))

    if kind == "subjects" and not out:
        raise ValueError(
            "Couldn't read any subject names from this file. Check it has a column of subjects (a heading like "
            "\"Subject\" helps), or add the subjects one at a time on this page."
        )
    read_as = [f"“{headings[i]}” as {FIELDS[kind][f]}" for i, f in sorted(mapping.items())
               if headings[i] and f not in ("subject_mark", "grade_mark")]
    if class_tables:
        labels = [t["label"] for t in class_tables]
        read_as = [
            "a list under each teacher's name of the classes they take and how many periods",
            f"{len(labels)} sections in all",
        ] if any(t.get("by_teacher") for t in class_tables) else [f"a table for each class ({len(labels)}: {', '.join(labels[:8])}{'…' if len(labels) > 8 else ''})",
                   "the subjects in each" + (", and who teaches them" if kind == "teachers" else "")]
    if not read_as and not class_tables:
        read_as = ["the column of subject names (it has no heading)"]
    marks = [headings[i] for i, f in sorted(mapping.items()) if f in ("subject_mark", "grade_mark")]
    if marks:
        read_as.append("a mark under " + ", ".join(f"“{m}”" for m in marks) + " as teaching it")
    return out, {"sheet": title, "header_row": idx + 1, "layout": layout, "read_as": read_as,
                 "matched": matched, "doubtful": doubtful, "row_notes": notes, "used_ai": used_ai,
                 # For the questions before saving: what each row was typed as, and
                 # the readings only the AI made.
                 "row_items": row_items, "doubtful_items": {i: subject_meaning[i] for i in doubtful_subjects},
                 "unclear": unclear,
                 "held": careful and kind == "teachers", "left_out": left_out,
                 # A subject given different room types on its duplicate rows.
                 "room_conflicts": {k: list(dict.fromkeys(v)) for k, v in room_conflicts.items()}}


# ------------------------------------------------------- checks before saving

_SUFFIX = re.compile(r"^(?:\d+|i{1,3}|iv|v|vi{0,3}|ix|x|[a-c])$")


def _norm(name: str) -> str:
    return " ".join(name.lower().split())


def _variants(a: str, b: str) -> bool:
    """"Hindi I" and "Hindi II", "Science 1" and "Science 2": meant apart."""
    wa, wb = a.split(), b.split()
    return len(wa) == len(wb) > 1 and wa[:-1] == wb[:-1] and bool(_SUFFIX.match(wa[-1])) and bool(_SUFFIX.match(wb[-1]))


def look_alike_subjects(names: list[str], school_subjects: list[str]) -> list[tuple[str, str]]:
    """Pairs of subject names that look like one subject typed two ways
    ("Chemistry" / "Chemestry"), at least one of them new. The school's own
    subjects are never flagged against each other: it chose those."""
    from difflib import SequenceMatcher

    have = {_norm(s) for s in school_subjects}
    every = list(dict.fromkeys([*school_subjects, *names]))
    pairs = []
    for i, a in enumerate(every):
        for b in every[i + 1:]:
            na, nb = _norm(a), _norm(b)
            if na == nb or (na in have and nb in have) or min(len(na), len(nb)) < 4 or _variants(na, nb):
                continue
            if SequenceMatcher(None, na, nb).ratio() >= 0.85 or _key(a) == _key(b):
                pairs.append((a, b))
    return pairs


def look_alike_people(names: list[str]) -> list[tuple[str, str]]:
    """"Kavita K" and "Kavita Khana", "Shallu" and "Shalu": perhaps one person."""
    from difflib import SequenceMatcher

    names = list(dict.fromkeys(n for n in names if n))
    pairs = []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            na, nb = _norm(a), _norm(b)
            if na == nb:
                continue
            wa, wb = na.split(), nb.split()
            initial = (len(wa) == len(wb) == 2 and wa[0] == wb[0]
                       and (wa[1].rstrip(".") == wb[1][:len(wa[1].rstrip("."))] or wb[1].rstrip(".") == wa[1][:len(wb[1].rstrip("."))])
                       and min(len(wa[1].rstrip(".")), len(wb[1].rstrip("."))) <= 2)
            if initial or _same_by_initials(a, b) or (
                    min(len(na), len(nb)) >= 4 and SequenceMatcher(None, na, nb).ratio() >= 0.88):
                pairs.append((a, b))
    return pairs


def _same_by_initials(a: str, b: str) -> bool:
    """"K. Rao", "Rao K", "Priya", "Mrs. Anitha" against "Kavitha Rao",
    "Priya Sharma", "Anitha": every word of the shorter is a word of the
    longer or its initial, and at least one is a whole word."""
    def words(x):
        return [w for w in re.split(r"[^a-z]+", _TITLE.sub("", x).lower()) if w]
    wa, wb = words(a), words(b)
    if not wa or not wb or wa == wb:
        return False
    short, long_ = (wa, wb) if len(wa) <= len(wb) else (wb, wa)
    pool = list(long_)
    whole = 0
    for w in short:
        hit = next((x for x in pool if x == w), None) or (next((x for x in pool if x.startswith(w)), None)
                                                           if len(w) == 1 else None)
        if hit is None:
            return False
        whole += len(w) > 1
        pool.remove(hit)
    return whole >= 1 and len(short[0]) + sum(map(len, short)) > 2


def check_rows(kind: str, rows: list[dict], school_subjects=(), school_grades=(),
               look_alikes: bool = True) -> tuple[list[str], list[list[str]]]:
    """What a school should look at before saving: names that appear twice,
    a teacher with no subjects, a grade the school doesn't have, subjects
    that look like typos of each other. Returns the warnings and, for each
    row, its own notes."""
    from collections import Counter

    school_subjects, grades_ok = list(school_subjects), set(school_grades)
    notes: list[list[str]] = [[] for _ in rows]
    checks: list[str] = []
    what = "subject" if kind == "subjects" else "teacher"

    counts = Counter(_norm(r.get("name", "")) for r in rows)
    seen_dupe = []
    for n, r in enumerate(rows):
        name = r.get("name", "")
        if counts[_norm(name)] > 1:
            notes[n].append(f"“{name}” is in the sheet {counts[_norm(name)]} times")
            if _norm(name) not in [_norm(x) for x in seen_dupe]:
                seen_dupe.append(name)
    if seen_dupe:
        checks.append(f"{len(seen_dupe)} {what} name{'s appear' if len(seen_dupe) > 1 else ' appears'} more than once "
                      f"({', '.join(seen_dupe[:6])}{'…' if len(seen_dupe) > 6 else ''}). They'd be saved as one "
                      f"{what} each, with everything from every row.")

    if kind == "teachers":
        none = [r["name"] for r in rows if not r.get("qualified_subjects", "").strip()]
        for n, r in enumerate(rows):
            if not r.get("qualified_subjects", "").strip():
                notes[n].append("No subjects")
        if none:
            checks.append(f"{len(none)} teacher{'s have' if len(none) > 1 else ' has'} no subjects "
                          f"({', '.join(none[:6])}{'…' if len(none) > 6 else ''}). They can't be timetabled "
                          f"until they're given some.")

        unknown: dict[str, list[str]] = {}
        if grades_ok:
            for n, r in enumerate(rows):
                for g in (x.strip() for x in r.get("qualified_grades", "").split(";")):
                    if g and g not in grades_ok:
                        unknown.setdefault(g, []).append(r["name"])
                        notes[n].append(f"“{g}” isn't one of the school's grades")
        for g, who in unknown.items():
            checks.append(f"“{g}” isn't a grade at this school ({', '.join(who[:4])}{'…' if len(who) > 4 else ''}). "
                          f"Its grades are {', '.join(sorted(grades_ok))}.")
        names = [s.strip() for r in rows for s in r.get("qualified_subjects", "").split(";") if s.strip()]
    else:
        names = [r["name"] for r in rows if r.get("name")]

    if not look_alikes:  # asked as questions instead - see make_questions
        return checks, notes
    if kind == "teachers":
        for a, b in look_alike_people([r["name"] for r in rows]):
            checks.append(f"“{a}” and “{b}” may be the same teacher. If so, use one spelling.")
            for n, r in enumerate(rows):
                if r["name"] in (a, b):
                    notes[n].append(f"Same person as “{b if r['name'] == a else a}”?")

    for a, b in look_alike_subjects(list(dict.fromkeys(names)), school_subjects):
        checks.append(f"“{a}” and “{b}” look like the same subject typed two ways.")
        for n, r in enumerate(rows):
            mine = ({_norm(s) for s in r.get("qualified_subjects", "").split(";")} if kind == "teachers"
                    else {_norm(r.get("name", ""))})
            for x in (a, b):
                if _norm(x) in mine and _norm(x) not in {_norm(s) for s in school_subjects}:
                    notes[n].append(f"“{x}” or “{b if x == a else a}”?")
    return checks, notes

# ------------------------------------------------- questions before saving

def _subjects_of(kind: str, row: dict) -> list[str]:
    if kind == "subjects":
        return [row.get("name", "")]
    return [x.strip() for x in row.get("qualified_subjects", "").split(";") if x.strip()]


def _rename_subject(kind: str, rows: list[dict], old: str, new: str) -> list[dict]:
    field = "name" if kind == "subjects" else "qualified_subjects"
    return [{"row": n, "field": field, "remove": [old], "add": [new]}
            for n, r in enumerate(rows) if _norm(old) in {_norm(x) for x in _subjects_of(kind, r)}]


def _rename_teacher(rows: list[dict], old: str, new: str) -> list[dict]:
    return [{"row": n, "field": "name", "remove": [old], "add": [new]}
            for n, r in enumerate(rows) if _norm(r.get("name", "")) == _norm(old)]


def _mem(kind: str, text: str, meaning: str) -> dict:
    """A short form to keep for the school if this answer is chosen."""
    return {"kind": kind, "text": text, "meaning": meaning}


def make_questions(kind: str, rows: list[dict], info: dict, school_subjects=(), school_teachers=()) -> list[dict]:
    """What the school is asked before anything is saved, so nothing is
    guessed: two spellings that may be one teacher or one subject (in the
    sheet, or the sheet and what's already here), and readings only the AI
    made. Each answer is a list of edits to the previewed rows:
    {"row", "field", "remove": [...], "add": [...]}. An option's "remember"
    lists the short forms kept for the school when it's chosen, so the same
    question is never asked again."""
    questions: list[dict] = []
    school_subjects, school_teachers = list(school_subjects), list(school_teachers)

    if kind == "teachers":
        mine = list(dict.fromkeys(r["name"] for r in rows))
        have = {_norm(t) for t in school_teachers}
        mine_new = [m for m in mine if _norm(m) not in have]
        # Every teacher already here is compared with the sheet's new names - also
        # one the sheet names exactly ("Kavitha Rao"), so "K. Rao" is still asked about.
        pool = mine_new + list(dict.fromkeys(school_teachers))
        for a, b in look_alike_people(pool):
            a_here, b_here = _norm(a) in have, _norm(b) in have
            if a_here and b_here:
                continue
            if a_here or b_here:
                here, sheet = (a, b) if a_here else (b, a)
                questions.append({
                    "id": f"teacher:{sheet}|{here}",
                    "text": f"Is “{sheet}” in the sheet the same teacher as “{here}”, who is already here?",
                    "options": [
                        {"label": f"Yes, the same person (keep “{here}”)", "edits": _rename_teacher(rows, sheet, here),
                         "remember": [_mem("teacher", sheet, here)]},
                        {"label": f"No, “{sheet}” is someone new", "edits": []},
                    ],
                })
            else:
                questions.append({
                    "id": f"teacher:{a}|{b}",
                    "text": f"Are “{a}” and “{b}” the same teacher?",
                    "options": [
                        {"label": f"Yes, call them “{b}”", "edits": _rename_teacher(rows, a, b),
                         "remember": [_mem("teacher", a, b)]},
                        {"label": f"Yes, call them “{a}”", "edits": _rename_teacher(rows, b, a),
                         "remember": [_mem("teacher", b, a)]},
                        {"label": "No, two different teachers", "edits": []},
                    ],
                })

    named = list(dict.fromkeys(x for r in rows for x in _subjects_of(kind, r) if x))
    known = {_norm(x) for x in school_subjects}
    for a, b in look_alike_subjects(named, school_subjects):
        if _norm(a) in known or _norm(b) in known:
            here, sheet = (a, b) if _norm(a) in known else (b, a)
            questions.append({
                "id": f"subject:{sheet}|{here}",
                "text": f"Is “{sheet}” in the sheet the same subject as “{here}”, which is already here?",
                "options": [
                    {"label": f"Yes, the same (keep “{here}”)", "edits": _rename_subject(kind, rows, sheet, here),
                     "remember": [_mem("subject", sheet, here)]},
                    {"label": f"No, “{sheet}” is a different subject", "edits": []},
                ],
            })
        else:
            questions.append({
                "id": f"subject:{a}|{b}",
                "text": f"Are “{a}” and “{b}” the same subject?",
                "options": [
                    {"label": f"Yes, call it “{b}”", "edits": _rename_subject(kind, rows, a, b),
                     "remember": [_mem("subject", a, b)]},
                    {"label": f"Yes, call it “{a}”", "edits": _rename_subject(kind, rows, b, a),
                     "remember": [_mem("subject", b, a)]},
                    {"label": "No, two different subjects", "edits": []},
                ],
            })

    # "Hindi Course-B", "Mathematics (Standard)", "Music (Vocal)" beside the
    # school's Hindi, Mathematics, Music: the same subject, or its own?
    if kind == "subjects" or info.get("held"):
        asked = {q["id"] for q in questions}
        for sheet in named:
            if _norm(sheet) in known:
                continue
            for here in school_subjects:
                qid = f"subject:{sheet}|{here}"
                if _same_root(sheet, here) and qid not in asked:
                    asked.add(qid)
                    questions.append({
                        "id": qid,
                        "text": f"Is “{sheet}” in the sheet the same subject as “{here}”, which is already here?",
                        "options": [
                            {"label": f"Yes, the same (keep “{here}”)", "edits": _rename_subject(kind, rows, sheet, here),
                             "remember": [_mem("subject", sheet, here)]},
                            {"label": f"No, “{sheet}” is a different subject", "edits": []},
                        ],
                    })

    # Readings only the AI made: "Comp Sci" as Computer Science?
    field = "name" if kind == "subjects" else "qualified_subjects"
    for item, means in info.get("doubtful_items", {}).items():
        where = [n for n, items in enumerate(info.get("row_items", [])) if item in items]
        if not where:
            continue
        if kind == "subjects":
            # The row still has the name as typed (smart_rows): "Yes" renames it.
            yes = [{"row": n, "field": field, "remove": [item], "add": [means[0]]} for n in where]
            no = []
        elif info.get("held"):
            # A previewed staff list keeps the qualification as typed: "Yes" makes it
            # the AI's reading, "No" leaves it - and no other qualification is touched.
            yes = [{"row": n, "field": field, "remove": [item], "add": list(means)} for n in where]
            no = []
        else:
            yes = []
            no = [{"row": n, "field": field, "remove": list(means), "add": [item]} for n in where]
        questions.append({
            "id": f"meaning:{item}",
            "text": f"Is “{item}” {' and '.join(f'“{m}”' for m in means)}?",
            "options": [
                {"label": "Yes", "edits": yes,
                 "remember": [_mem("subject", item, means[0])] if len(means) == 1 else []},
                {"label": f"No, keep “{item}” as its own subject", "edits": no},
            ],
        })
    return questions


def apply_edits(rows: list[dict], edits: list[dict]) -> list[dict]:
    """The rows with the chosen answers' edits made (the frontend makes the
    same ones; this is what the tests and any server-side use rely on)."""
    out = [dict(r) for r in rows]
    for e in edits:
        r = out[e["row"]]
        if e["field"] == "name":
            if _norm(r.get("name", "")) in {_norm(x) for x in e["remove"]}:
                r["name"] = e["add"][0]
        else:
            items = [x.strip() for x in r.get(e["field"], "").split(";") if x.strip()]
            gone = {_norm(x) for x in e["remove"]}
            items = [x for x in items if _norm(x) not in gone]
            for a in e["add"]:
                if _norm(a) not in {_norm(x) for x in items}:
                    items.append(a)
            r[e["field"]] = ";".join(items)
    return out


def add_missing_subjects(db: Session, school_id: int, rows: list[dict]) -> list[str]:
    """Subjects a teacher sheet names that the school doesn't have yet,
    created so the teachers can be linked to them. Returns their names."""
    have = {s.name.lower() for s in db.query(Subject).filter(Subject.school_id == school_id).all()}
    added: list[str] = []
    for row in rows:
        for name in re.split(r"[;,]", row.get("qualified_subjects", "")):
            name = name.strip()
            if name and name.lower() not in have:
                db.add(Subject(school_id=school_id, name=name))
                have.add(name.lower())
                added.append(name)
    if added:
        db.commit()
    return added


# ------------------------------------------------------- preview, then save

def school_context(db: Session, school_id: int) -> tuple[list[str], list[str]]:
    from app.models.school import ClassGroup

    subjects = [x.name for x in db.query(Subject).filter(Subject.school_id == school_id)]
    grades = sorted({g for (g,) in db.query(ClassGroup.grade).filter(ClassGroup.school_id == school_id) if g})
    return subjects, grades


def _teachers_now(db: Session, school_id: int) -> dict[str, dict]:
    """Each teacher already here as they are now - what an import adds to."""
    from app.models.school import Teacher

    names = {s.id: s.name for s in db.query(Subject).filter(Subject.school_id == school_id)}
    return {t.name: {"subjects": [names[i] for i in (t.qualified_subject_ids or []) if i in names],
                     "grades": list(t.qualified_grades or []), "email": t.email or "",
                     "max_periods_per_week": t.max_periods_per_week}
            for t in db.query(Teacher).filter(Teacher.school_id == school_id)}


def build_preview(db: Session, school_id: int, kind: str, filename: str, content: bytes, ai=None) -> dict:
    """Everything the school sees before anything is saved: how the sheet
    was read, every row as it will be saved, what's doubtful and what to
    check. Nothing is written."""
    from app.models.school import Teacher

    from app.services import aliases as short_forms

    school_subjects, school_grades = school_context(db, school_id)
    known_forms = {k: short_forms.lookup(db, school_id, k) for k in short_forms.KINDS}
    rows, info = smart_rows(kind, filename, content, school_subjects=school_subjects,
                            school_grades=school_grades, ai=ai, aliases=known_forms, review=kind == "teachers")
    checks, check_notes = check_rows(kind, rows, school_subjects, school_grades, look_alikes=False)
    if info.get("left_out"):
        gone = info["left_out"]
        checks.append(f"Left out, not teachers: {', '.join(gone[:8])}{'…' if len(gone) > 8 else ''}. "
                      f"Add any who do teach on the Teachers page.")
    for item, why in info.get("unclear", {}).items():
        checks.append(f"“{item}” {why}.")
    if kind == "subjects":
        rooms_here = {_norm(x.name): (x.name, x.required_room_type)
                      for x in db.query(Subject).filter(Subject.school_id == school_id) if x.required_room_type}
        changes = []
        for n, r in enumerate(rows):
            name, room = rooms_here.get(_norm(r.get("name", "")), (None, None))
            new = r.get("required_room_type", "")
            if room and new and _norm(new) != _norm(room):
                changes.append(f"{name} ({room} → {new})")
                check_notes[n].append(f"Room type changes: {room} → {new}")
        if changes:
            checks.append(f"{len(changes)} subject{'s' if len(changes) > 1 else ''} already here would get a different "
                          f"room type: {', '.join(changes)}.")
    for name, rooms in info.get("room_conflicts", {}).items():
        checks.append(f"“{name}” is in the sheet more than once with different room types ({', '.join(rooms)}). "
                      f"The first, {rooms[0]}, is kept: change it on the subject after importing if that's wrong.")
    model = Subject if kind == "subjects" else Teacher
    existing = [x.name for x in db.query(model).filter(model.school_id == school_id)]
    have = {_norm(x) for x in existing}
    questions = make_questions(kind, rows, info, school_subjects, existing if kind == "teachers" else ())
    known = {_norm(x) for x in school_subjects}
    if kind == "teachers":
        named = list(dict.fromkeys(s.strip() for r in rows for s in r.get("qualified_subjects", "").split(";") if s.strip()))
        new_subjects = [x for x in named if _norm(x) not in known]
    else:
        named = list(dict.fromkeys(r["name"] for r in rows))
        new_subjects = []
    return {
        "kind": kind,
        "total": len(rows),
        "subject_count": len(named),
        "will_update": len({_norm(r["name"]) for r in rows} & have),
        "rows": rows,
        "row_notes": [a + b for a, b in zip(info["row_notes"], check_notes)],
        "sheet": info["sheet"],
        "read_as": info["read_as"],
        "matched": info["matched"],
        "doubtful": info["doubtful"],
        "checks": checks,
        "questions": questions,
        "new_subjects": new_subjects,
        **({"existing_subjects": existing, "used_ai": bool(info.get("used_ai"))} if kind == "subjects" else {}),
        **({"existing_teachers": _teachers_now(db, school_id), "used_ai": bool(info.get("used_ai"))}
           if kind == "teachers" else {}),
    }
