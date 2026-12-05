"""
The hand-testing pack: a dozen files to upload on the website, one by one,
with what each should give.

    python scripts/import_corpus/make_test_pack.py      # -> school-imports/test-pack/

Setup ("Start from last year's timetable") and the Subjects import. Most
files come from the test corpus (made-up schools, every fact known); two are
made here for what the corpus doesn't cover: a Rivelle export with language
groups that take some sections only, and a timetable with a Saturday half
day, a pre-primary class that goes home early, a merged double, ELECTIVES
and a subject two teachers share by days. A messy subject list too.

ANSWER-KEY.md says what each file should give, from the facts the file was
made from - not from what Rivelle reads today - and, under "Rivelle today",
what the import currently makes of it, so a difference is plain.
"""
from __future__ import annotations

import io
import json
import shutil
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parents[2]))

import roundtrip as rt  # noqa: E402  (sets up a scratch database first)

ROOT = HERE.parents[3] / "school-imports"
CASES = ROOT / "generated" / "cases"
SCHOOLS = ROOT / "generated" / "schools"
OUT = ROOT / "test-pack"
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]

SETUP_CASES = [
    ("01-setup-keren-style.xlsx", "school_02_04_timetable_keren_xlsx_one",
     "One sheet, a grid per class, cells like ENG-SARA, class teacher on the line above."),
    ("02-setup-class-grids.docx", "school_04_02_timetable_class_grids_docx",
     "A Word document, one table per class."),
    ("03-setup-master-sheet.csv", "school_03_08_timetable_master_csv",
     "Every class on one sheet, a row each, the day across the top."),
    ("04-setup-teacher-grids.xlsx", "school_04_10_timetable_teacher_grids_xlsx_tabs",
     "A grid per TEACHER (a tab each); the classes come from the cells."),
    ("05-setup-days-across.pdf", "school_01_06_timetable_transposed_pdf",
     "A PDF with periods down the side and days across."),
    ("06-setup-photo.png", "school_04_11_timetable_class_grids_png",
     "A photo of a printed timetable (read by the AI, so it takes longer)."),
]
SUBJECT_CASES = [
    ("09-subjects-list.csv", "school_04_13_subjects_list_csv", "A plain list of subjects."),
    ("10-subjects-allotment.xlsx", "school_01_14_subjects_allotment_xlsx_one",
     "An allotment sheet: subjects down, grades across, periods in the cells, short codes (SST, MAT)."),
    ("11-subjects-by-grade.docx", "school_03_15_subjects_by_grade_docx",
     "A Word document: 'Class VI: English, Maths, ...' line by line."),
]


def _sections_grade(sec: str) -> str:
    return sec[:-1]


def setup_expect(case: str) -> dict:
    exp = json.loads((CASES / case / "expected.json").read_text())
    truth = json.loads((SCHOOLS / Path(exp["school"]).name).read_text())
    shown = exp["shows"]["sections"]
    totals = defaultdict(int)
    for p in truth["plan"]:
        if p["section"] in shown and not p.get("block"):
            totals[p["section"]] += p["periods"]
    for b in truth["blocks"]:
        for s in b["sections"]:
            if s in shown:
                totals[s] += b["periods"]
    teachers = {l["teacher"] for l in truth["lessons"] if l["section"] in shown and l.get("teacher")}
    blocks = [b for b in truth["blocks"] if set(b["sections"]) & set(shown)]
    return {
        "sections": shown, "totals": dict(totals), "teachers": len(teachers),
        "week": f"{truth['days'][0][:3]}–{truth['days'][-1][:3]}, {truth['periods_per_day']} periods a day",
        "breaks": ", ".join(f"{b['name']} after period {b['after_period']}" for b in truth.get("breaks") or []) or "none",
        "blocks": [f"{b['name']} ({', '.join(s for s in b['sections'] if s in shown)}, {b['periods']} periods, "
                   f"{len(b['groups'])} groups)" for b in blocks],
        "options": exp.get("options", {}),
    }


def subjects_expect(case: str) -> dict:
    exp = json.loads((CASES / case / "expected.json").read_text())
    written = exp["written"]["subjects"]
    return {"subjects": sorted(written), "written": written}


# --------------------------------------------------------- the made-up files

def rivelle_export(path: Path) -> dict:
    """A Rivelle PDF: Grade 7 A to C, a second-language block where each
    Tamil group takes one section's students plus 7 C's."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("rtt", HERE.parents[2] / "tests" / "test_import_round_trip.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    truth = mod.truth()
    from app.services import export
    db = rt.SessionLocal()
    try:
        sid, tt = rt.build(db, truth, partial_groups=True)
        path.write_bytes(export.build_pdf(db, tt))
    finally:
        db.close()
    return truth


def tricky_timetable(path: Path) -> None:
    """Keren-style sheet: Mon to Sat, 8 periods, Saturday 4. UKG A goes home
    after period 5 (Saturday after 3). VII A and VII B: ELECTIVES merged over
    periods 7 and 8 on Friday, at the same time in both; C.T in VII A taken
    by Subha Mon to Wed and Deepa Thu to Sat."""
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Timetable"

    def grid(title, rows_by_day, merge_fri=None):
        ws.append([title])
        ws.append(["Days", 1, 2, 3, 4, 5, 6, 7, 8])
        start = ws.max_row + 1
        for d, cells in zip(["Mon", "Tues", "Wed", "Thurs", "Frid", "Sat"], rows_by_day):
            ws.append([d] + cells)
        if merge_fri:
            r = start + 4
            ws.merge_cells(start_row=r, start_column=8, end_row=r, end_column=9)
        ws.append([])

    ukg = [["ENG-ROSE", "MAT-JOY", "EVS-LILY", "TAM-RANI", "RHYMES-ROSE"]] * 5 + [["ENG-ROSE", "MAT-JOY", "ART-LILY"]]
    week7 = lambda ct_mon_wed, ct_thu_sat, eng, mat: [  # noqa: E731
        [f"ENG-{eng}", f"MAT-{mat}", "SCI-SIVA", "SOC-MARY", "HIN-MALAR", "TAM-KAVERI", f"C.T-{ct_mon_wed}", f"ENG-{eng}"],
        [f"MAT-{mat}", f"ENG-{eng}", "SOC-MARY", "SCI-SIVA", "TAM-KAVERI", "HIN-MALAR", f"C.T-{ct_mon_wed}", f"MAT-{mat}"],
        [f"ENG-{eng}", "SCI-SIVA", f"MAT-{mat}", "SOC-MARY", "HIN-MALAR", "TAM-KAVERI", f"C.T-{ct_mon_wed}", "GAME-RAVI"],
        [f"MAT-{mat}", f"ENG-{eng}", "SCI-SIVA", "TAM-KAVERI", "SOC-MARY", "HIN-MALAR", f"C.T-{ct_thu_sat}", "GAME-RAVI"],
        [f"ENG-{eng}", f"MAT-{mat}", "SOC-MARY", "SCI-SIVA", "TAM-KAVERI", "HIN-MALAR", "ELECTIVES", None],
        [f"MAT-{mat}", f"ENG-{eng}", "SCI-SIVA", f"C.T-{ct_thu_sat}"],
    ]
    grid("CLASS TEACHER: MRS.ROSE   UKG A", ukg)
    grid("CLASS TEACHER: MRS.SUBHA   VII A", week7("SUBHA", "DEEPA", "ALICE", "ANITA"), merge_fri=True)
    # VII B has its own teachers (no one is in two rooms at once), except for
    # ELECTIVES, which both sections have together.
    vii_b = [[c.replace("SIVA", "JOHN").replace("MARY", "VINO").replace("MALAR", "SABINA")
              .replace("KAVERI", "BEAULA").replace("RAVI", "MEENA") if c else c for c in row]
             for row in week7("PRIYA", "PRIYA", "TONY", "DEVA")]
    grid("CLASS TEACHER: MRS.PRIYA   VII B", vii_b, merge_fri=True)
    buf = io.BytesIO()
    wb.save(buf)
    path.write_bytes(buf.getvalue())


def messy_subjects(path: Path) -> None:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Subjects"
    for row in [["SUBJECT LIST 2026-27"], [], ["S.No", "Subject"], [1, "English"], [2, "Maths"],
                [3, "Mathematics"], [4, "SST"], [5, "Science"], [6, "H.W"], [7, "COM"], [8, "Hindi"],
                [9, "Tamil"], [10, "P.E"], [], ["Total", 10]]:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    path.write_bytes(buf.getvalue())


# --------------------------------------------------- what Rivelle reads today

def read_now(kind: str, path: Path) -> dict:
    from app.models.school import School
    from app.services import class_plan, smart_import

    db = rt.SessionLocal()
    try:
        s = School(name="Pack check")
        db.add(s)
        db.commit()
        content = path.read_bytes()
        if kind == "setup":
            try:
                pv = class_plan.build_preview(db, s.id, path.name, content)
            except Exception as exc:  # noqa: BLE001
                return {"error": str(exc)[:200]}
            blocks = (pv["plan"].get("timetable") or {}).get("blocks") or []
            # A class's own subjects plus the blocks it's in, as Class plans counts them.
            totals = {t["label"]: sum(it["periods"] for it in t["items"])
                      + sum(b["periods"] for b in blocks if t["label"] in b["labels"])
                      for t in pv["plan"]["tables"]}
            return {"classes": pv["summary"]["classes"], "totals": totals, "week": pv.get("week"),
                    "teachers": len(pv["new_teachers"]), "questions": [q["text"][:140] for q in pv["questions"]],
                    "blocks": [f"{b['name']} ({len(b['labels'])} sections, {b['periods']} periods)" for b in blocks],
                    "checks": [c[:160] for c in pv["checks"]]}
        try:
            pv = smart_import.build_preview(db, s.id, "subjects", path.name, content)
        except Exception as exc:  # noqa: BLE001
            return {"error": str(exc)[:200]}
        return {"subjects": [r.get("name") for r in pv.get("rows", [])],
                "questions": [q.get("text", "")[:140] for q in pv.get("questions", [])],
                "checks": [c[:160] for c in pv.get("checks", [])]}
    finally:
        db.close()


def main() -> int:
    rt.Base.metadata.create_all(rt.engine)
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.iterdir():
        old.unlink()
    lines = ["# Hand-testing pack: Setup and Subjects", "",
             "Made-up schools only, no real names. Upload each file on the website and compare with what's "
             "written here. **Expected** comes from the facts the file was made from. **Rivelle today** is "
             "what the import made of it when this pack was built, so you can see straight away where they "
             "differ.", "",
             "Use a fresh test school for each Setup file (or clear its data in Settings), unless the step "
             "says otherwise.", ""]

    lines += ["## Setup: Start from last year's timetable", ""]
    for name, case, about in SETUP_CASES:
        src = next((CASES / case).glob("input.*"))
        dst = OUT / name
        shutil.copy(src, dst)
        e = setup_expect(case)
        now = read_now("setup", dst)
        lines += [f"### {name}", "", about, "", "**Expected**", "",
                  f"- {len(e['sections'])} classes: {', '.join(e['sections'])}",
                  f"- Periods a week: " + ", ".join(f"{k} {v}" for k, v in sorted(e["totals"].items())),
                  f"- Week: {e['week']}; breaks: {e['breaks']}",
                  f"- About {e['teachers']} teachers",
                  ] + ([f"- Blocks: {'; '.join(e['blocks'])}"] if e["blocks"] else []) + [""]
        lines += ["**Rivelle today**", ""] + _now_lines(now) + [""]

    special = OUT / "07-setup-rivelle-export.pdf"
    rivelle_export(special)
    lines += ["### 07-setup-rivelle-export.pdf", "",
              "A timetable Rivelle itself exported. Grade 7 A, 7 B and 7 C have a Second Language block where "
              "Beaula's Tamil group is 7 A and 7 C, Abirami's is 7 B and 7 C, and Sabina's Hindi is all three.",
              "", "**Expected**", "",
              "- 3 classes: Grade 7 A, 7 B, 7 C; 30 periods a week each (5 days × 6)",
              "- Week Mon–Fri, 6 periods; Lunch after period 3",
              "- Class teachers: 7 A Persis, 7 B Anita, 7 C Sarah",
              "- Teachers kept exactly: \"Vidya\" and \"Vidya Bose\" are two people; \"Kalkath/Joseph\" is one",
              "- Block \"Grade 7 Second Language\", 5 periods: Tamil Beaula (7 A, 7 C), Tamil Abirami (7 B, 7 C), "
              "Hindi Sabina (all). After saving, check it on Class plans > Elective blocks.",
              "- No questions about short codes (names are kept as written)", ""]
    lines += ["**Rivelle today**", ""] + _now_lines(read_now("setup", special)) + [""]

    tricky = OUT / "08-setup-tricky.xlsx"
    tricky_timetable(tricky)
    lines += ["### 08-setup-tricky.xlsx", "",
              "Mon to Sat, 8 periods, Saturday a half day. UKG A goes home early. ELECTIVES merged over two "
              "periods. C.T in VII A shared by Subha (Mon–Wed) and Deepa (Thu and Sat).", "",
              "**Expected**", "",
              "- 3 classes: UKG A, Grade 7 A, Grade 7 B",
              "- Week Mon–Sat, 8 periods a day, Saturday 4 (shown as \"(Sat 4)\")",
              "- A question: UKG finished early (after period 5; Saturday after period 3). Keep it shorter?",
              "- ELECTIVES counted as **2** periods (the merged double), asked about as a block in 7 A and 7 B",
              "- A question about C.T in 7 A: Subha 3 (Mon, Tue, Wed), Deepa 2 (Thu, Sat)",
              "- Periods a week: UKG A 28, Grade 7 A 44, Grade 7 B 44 (ELECTIVES included)",
              "- Class teachers: UKG A Rose, Grade 7 A Subha, Grade 7 B Priya", ""]
    lines += ["**Rivelle today**", ""] + _now_lines(read_now("setup", tricky)) + [""]

    lines += ["## Subjects: Bulk import subjects", "",
              "These can all go into the same test school, one after another: the second and third show how "
              "subjects already there are matched rather than added twice.", ""]
    for name, case, about in SUBJECT_CASES:
        src = next((CASES / case).glob("input.*"))
        dst = OUT / name
        shutil.copy(src, dst)
        e = subjects_expect(case)
        lines += [f"### {name}", "", about, "", "**Expected**", "",
                  f"- {len(e['subjects'])} subjects: {', '.join(e['subjects'])}",
                  "- Written in the file as: " + "; ".join(f"{k} = {', '.join(v)}" for k, v in e["written"].items()
                                                          if v and v != [k]), ""]
        lines += ["**Rivelle today**", ""] + _now_lines(read_now("subjects", dst)) + [""]

    messy = OUT / "12-subjects-messy.xlsx"
    messy_subjects(messy)
    lines += ["### 12-subjects-messy.xlsx", "",
              "A title row, a blank row, Maths and Mathematics both listed, short codes, a Total row.", "",
              "**Expected**", "",
              "- 9 subjects: English, Mathematics (once), Social Science (from SST), Science, H.W, COM, Hindi, "
              "Tamil, Physical Education (from P.E)",
              "- A question or note that Maths and Mathematics look like the same subject",
              "- A question about what H.W and COM mean",
              "- No subject called \"Total\" or \"SUBJECT LIST 2026-27\"", ""]
    lines += ["**Rivelle today**", ""] + _now_lines(read_now("subjects", messy)) + [""]

    lines += ["## Things to try (tick as you go)", "",
              "Setup", "",
              "- [ ] Each Setup file into a fresh school: what the preview shows matches **Expected**",
              "- [ ] 01 again into the same school: it asks Replace or Keep for the existing plans",
              "- [ ] Set the week to 7 periods in Setup first, then read 01: the preview warns the weeks differ "
              "and says how many lessons won't fit",
              "- [ ] After saving, \"Imported … Undo this import\" shows; Undo puts the school back to empty",
              "- [ ] Drag a file onto the box instead of Choose file",
              "- [ ] \"Ask Sam about this file\" in the preview: Sam explains what was read",
              "- [ ] \"Show the week as read\" on a class in the last step matches the file",
              "- [ ] Your big real file (the 127-page Keren PDF): reading and saving both finish, no 502",
              "", "Subjects", "",
              "- [ ] Each Subjects file: the list matches **Expected**, nothing extra (no titles or totals)",
              "- [ ] Answer \"H.W means Homework\" once; upload 12 again: it doesn't ask a second time "
              "(Short forms shows H.W → Homework)",
              "- [ ] Add a short form by hand in the Short forms box, then upload a file using it",
              "", "Write down for anything that differs: the file, the step, what you expected, what you saw "
              "(a screenshot helps).", ""]
    (OUT / "ANSWER-KEY.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {len(list(OUT.iterdir()))} files to {OUT}")
    return 0


def _now_lines(now: dict) -> list[str]:
    if "error" in now:
        return [f"- Refused: {now['error']}"]
    out = []
    if "classes" in now:
        out.append(f"- {now['classes']} classes; periods a week: " +
                   ", ".join(f"{k} {v}" for k, v in sorted(now["totals"].items())))
        if now.get("week"):
            w = now["week"]
            extra = w.get("day_periods") or {}
            out.append(f"- Week: days {', '.join(DAYS[d] for d in w['days'])}, {w['periods']} periods"
                       + (f" ({', '.join(f'{DAYS[int(d)]} {n}' for d, n in extra.items())})" if extra else "")
                       + (", breaks " + ", ".join(f"{b['name']} after {b['after']}" for b in w.get('breaks') or [])
                          if w.get("breaks") else ""))
        out.append(f"- New teachers: {now['teachers']}")
        if now.get("blocks"):
            out.append(f"- Blocks: {'; '.join(now['blocks'])}")
    if "subjects" in now:
        out.append(f"- {len(now['subjects'])} subjects: {', '.join(str(x) for x in now['subjects'])}")
    for q in now.get("questions") or []:
        out.append(f"- Asks: {q}")
    for c in (now.get("checks") or [])[:5]:
        out.append(f"- Worth checking: {c}")
    return out


if __name__ == "__main__":
    raise SystemExit(main())
