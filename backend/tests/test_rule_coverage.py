"""
Coverage of the rule types Rivelle supports, end to end on the solver side.

docs/RULE_COVERAGE.md lists every rule type the rule model can hold and the
timetable can enforce. This file holds each of them to the same three tests,
so "supported" is something checked rather than claimed:

  enforced   pinned to a timetable that breaks the rule, the solver finds no
             timetable; pinned to one that keeps it, it does. A rule that
             compiled to nothing would pass the second and fail the first.
  checked    the rule checker (what flags broken rules on a generated
             timetable) agrees with the solver on both timetables.
  readable   the confirmation summary names the subjects, teachers and
             classes in the rule, and uses none of the parser's words.

Coverage here is of rule TYPES. Whether a given sentence is read into the
right type is the language model's part, measured separately by
scripts/eval_ir_parser.py against docs/research/constraint-catalogue.tsv.
"""
import re

import pytest
from ortools.sat.python import cp_model

from app.services.constraint_ir import rule_from_dict
from app.services.constraint_ir_checker import Placement, check_rules
from app.services.constraint_ir_english import render
from tests.test_constraint_ir_compiler import INDEX, Board

# Board: classes 100 (Grade 8 - A) and 101 (Grade 8 - B); subjects 1 Maths,
# 2 PE, 3 Art; teachers 10 Rao, 11 Khan; days 0-1; periods 1-4.
# A placement is (class, subject, teacher, day, period).
A, B = 100, 101
MATHS, PE, ART = 1, 2, 3
RAO, KHAN = 10, 11
_NAME = {MATHS: "Maths", PE: "PE", ART: "Art", RAO: "Rao", KHAN: "Khan"}

WHEN_8A_HAS_ART = {"form": "count", "scope": ["class_group", "day"],
                   "selector": {"subjects": ["Art"], "class_groups": ["Grade 8 - A"]}, "relation": ">=", "value": 1}

# (rule type, rule, a timetable breaking it, a timetable keeping it)
CASES = [
    # --- counts: bans, requirements, caps -------------------------------
    ("ban: a subject on a day", {"form": "count", "scope": ["class_group"], "selector": {"subjects": ["PE"], "days": [1]},
                                 "relation": "==", "value": 0},
     [(A, PE, RAO, 1, 1)], [(A, PE, RAO, 0, 1)]),
    ("ban: a teacher's day off", {"form": "count", "scope": [], "selector": {"teachers": ["Rao"], "days": [0]},
                                  "relation": "==", "value": 0},
     [(A, MATHS, RAO, 0, 1)], [(A, MATHS, RAO, 1, 1)]),
    ("ban: the last period", {"form": "count", "scope": [], "selector": {"subjects": ["Maths"], "period_positions": ["last"]},
                              "relation": "==", "value": 0},
     [(A, MATHS, RAO, 0, 4)], [(A, MATHS, RAO, 0, 3)]),
    ("ban: a teacher with a class", {"form": "count", "scope": [], "selector": {"teachers": ["Rao"], "class_groups": ["Grade 8 - B"]},
                                     "relation": "==", "value": 0},
     [(B, MATHS, RAO, 0, 1)], [(A, MATHS, RAO, 0, 1)]),
    ("requirement: a subject in a period", {"form": "count", "scope": ["class_group"],
                                            "selector": {"subjects": ["Maths"], "class_groups": ["Grade 8 - A"], "period_orders": [1]},
                                            "relation": ">=", "value": 1},
     [(A, MATHS, RAO, 0, 2)], [(A, MATHS, RAO, 0, 1)]),
    ("cap: every teacher per day", {"form": "count", "scope": ["teacher", "day"], "selector": {}, "relation": "<=", "value": 2},
     [(A, MATHS, RAO, 0, 1), (A, PE, RAO, 0, 2), (A, ART, RAO, 0, 3)], [(A, MATHS, RAO, 0, 1), (A, PE, RAO, 0, 2)]),
    ("cap: one teacher per week", {"form": "count", "scope": ["teacher"], "selector": {"teachers": ["Rao"]}, "relation": "<=", "value": 3},
     [(A, MATHS, RAO, 0, 1), (A, MATHS, RAO, 0, 2), (A, MATHS, RAO, 1, 1), (A, MATHS, RAO, 1, 2)],
     [(A, MATHS, RAO, 0, 1), (A, MATHS, RAO, 0, 2), (A, MATHS, RAO, 1, 1)]),
    ("exact count per week", {"form": "count", "scope": ["class_group"], "selector": {"subjects": ["PE"], "class_groups": ["Grade 8 - A"]},
                              "relation": "==", "value": 2},
     [(A, PE, RAO, 0, 1)], [(A, PE, RAO, 0, 1), (A, PE, RAO, 1, 1)]),
    ("cap over other subjects", {"form": "count", "scope": ["class_group", "day"], "selector": {"not_subjects": ["PE"]},
                                 "relation": "<=", "value": 1},
     [(A, MATHS, RAO, 0, 1), (A, ART, RAO, 0, 2)], [(A, MATHS, RAO, 0, 1), (A, PE, RAO, 0, 2)]),
    ("cap of each subject per day", {"form": "count", "scope": ["class_group", "subject", "day"], "selector": {},
                                     "relation": "<=", "value": 1},
     [(A, PE, RAO, 0, 1), (A, PE, RAO, 0, 3)], [(A, PE, RAO, 0, 1), (A, PE, RAO, 1, 3)]),
    # --- counts of different things ----------------------------------------
    ("different subjects per day", {"form": "count", "scope": ["class_group", "day"], "selector": {}, "relation": "<=",
                                    "value": 2, "distinct": "subject"},
     [(A, MATHS, RAO, 0, 1), (A, PE, RAO, 0, 2), (A, ART, RAO, 0, 3)],
     [(A, MATHS, RAO, 0, 1), (A, PE, RAO, 0, 2), (A, MATHS, RAO, 0, 3)]),
    ("one teacher for a subject", {"form": "count", "scope": [], "selector": {"subjects": ["Maths"], "class_groups": ["Grade 8 - A"]},
                                   "relation": "<=", "value": 1, "distinct": "teacher"},
     [(A, MATHS, RAO, 0, 1), (A, MATHS, KHAN, 1, 1)], [(A, MATHS, RAO, 0, 1), (A, MATHS, RAO, 1, 1)]),
    ("different days used", {"form": "count", "scope": ["teacher"], "selector": {"teachers": ["Rao"]}, "relation": "<=",
                             "value": 1, "distinct": "day"},
     [(A, MATHS, RAO, 0, 1), (A, MATHS, RAO, 1, 1)], [(A, MATHS, RAO, 0, 1), (A, MATHS, RAO, 0, 2)]),
    ("different period positions", {"form": "count", "scope": ["class_group"],
                                    "selector": {"subjects": ["Maths"], "class_groups": ["Grade 8 - A"]},
                                    "relation": ">=", "value": 2, "distinct": "period_order"},
     [(A, MATHS, RAO, 0, 1), (A, MATHS, RAO, 1, 1)], [(A, MATHS, RAO, 0, 1), (A, MATHS, RAO, 1, 2)]),
    ("different classes per day", {"form": "count", "scope": ["teacher", "day"], "selector": {"teachers": ["Rao"]},
                                   "relation": "<=", "value": 1, "distinct": "class_group"},
     [(A, MATHS, RAO, 0, 1), (B, MATHS, RAO, 0, 2)], [(A, MATHS, RAO, 0, 1), (A, PE, RAO, 0, 2)]),
    ("some day of the week", {"form": "count", "scope": ["teacher", "day"], "exists_over": ["day"], "selector": {},
                              "relation": "<=", "value": 0},
     [(A, MATHS, RAO, 0, 1), (A, MATHS, RAO, 1, 1)], [(A, MATHS, RAO, 0, 1), (A, MATHS, RAO, 0, 2)]),
    # --- runs ---------------------------------------------------------------
    ("periods in a row", {"form": "run", "scope": ["class_group"], "selector": {"subjects": ["Maths"]}, "max_consecutive": 1},
     [(A, MATHS, RAO, 0, 1), (A, MATHS, RAO, 0, 2)], [(A, MATHS, RAO, 0, 1), (A, MATHS, RAO, 0, 3)]),
    ("the same subject in a row", {"form": "run", "scope": ["class_group", "subject"], "selector": {}, "max_consecutive": 1},
     [(A, PE, RAO, 0, 1), (A, PE, RAO, 0, 2)], [(A, PE, RAO, 0, 1), (A, MATHS, RAO, 0, 2)]),
    ("always in blocks", {"form": "run", "scope": ["class_group"], "selector": {"subjects": ["Art"]}, "block_size": 2},
     [(A, ART, RAO, 0, 1)], [(A, ART, RAO, 0, 1), (A, ART, RAO, 0, 2)]),
    ("a set number of doubles", {"form": "run", "scope": ["class_group"],
                                 "selector": {"subjects": ["Maths"], "class_groups": ["Grade 8 - A"]},
                                 "block_size": 2, "blocks": 1, "blocks_relation": "=="},
     [(A, MATHS, RAO, 0, 1), (A, MATHS, RAO, 1, 1)],
     [(A, MATHS, RAO, 0, 1), (A, MATHS, RAO, 0, 2), (A, MATHS, RAO, 1, 3)]),
    # --- what sits next to what ---------------------------------------------
    ("not straight after", {"form": "adjacency", "scope": ["class_group"], "first": {"subjects": ["PE"]},
                            "second": {"subjects": ["Maths"]}, "directional": True, "min_gap": 1},
     [(A, PE, RAO, 0, 1), (A, MATHS, RAO, 0, 2)], [(A, MATHS, RAO, 0, 1), (A, PE, RAO, 0, 2)]),
    ("never next to each other", {"form": "adjacency", "scope": ["class_group"], "first": {"subjects": ["Maths"]},
                                  "second": {"subjects": ["Art"]}, "min_gap": 1},
     [(A, ART, RAO, 0, 1), (A, MATHS, RAO, 0, 2)], [(A, MATHS, RAO, 0, 1), (A, ART, RAO, 0, 3)]),
    ("a gap of periods", {"form": "adjacency", "scope": ["class_group"], "first": {"subjects": ["Maths"]},
                          "second": {"subjects": ["Art"]}, "min_gap": 2},
     [(A, MATHS, RAO, 0, 1), (A, ART, RAO, 0, 3)], [(A, MATHS, RAO, 0, 1), (A, ART, RAO, 0, 4)]),
    ("straight after", {"form": "adjacency", "scope": ["class_group"], "first": {"subjects": ["Maths"]},
                        "second": {"subjects": ["Art"]}, "must_follow": True},
     [(A, MATHS, RAO, 0, 1)], [(A, MATHS, RAO, 0, 1), (A, ART, RAO, 0, 2)]),
    ("earlier in the day", {"form": "adjacency", "scope": ["class_group"], "first": {"subjects": ["PE"]},
                            "second": {"subjects": ["Maths"]}, "must_precede": True},
     [(A, MATHS, RAO, 0, 1), (A, PE, RAO, 0, 2)], [(A, PE, RAO, 0, 1), (A, MATHS, RAO, 0, 2)]),
    ("not on days in a row", {"form": "adjacency", "scope": ["class_group"], "first": {"subjects": ["PE"]},
                              "second": {"subjects": ["PE"]}, "unit": "day", "min_gap": 1},
     [(A, PE, RAO, 0, 1), (A, PE, RAO, 1, 1)], [(A, PE, RAO, 0, 1)]),
    # --- what shares a day or a time ----------------------------------------
    ("different days", {"form": "bucket", "scope": ["class_group"], "first": {"subjects": ["Maths"]},
                        "second": {"subjects": ["Art"]}, "dimension": "day", "relation": "different"},
     [(A, MATHS, RAO, 0, 1), (A, ART, RAO, 0, 3)], [(A, MATHS, RAO, 0, 1), (A, ART, RAO, 1, 3)]),
    ("at the same time", {"form": "bucket", "scope": [], "first": {"subjects": ["PE"], "class_groups": ["Grade 8 - A"]},
                          "second": {"subjects": ["PE"], "class_groups": ["Grade 8 - B"]}, "dimension": "period", "relation": "same"},
     [(A, PE, RAO, 0, 1), (B, PE, KHAN, 0, 2)], [(A, PE, RAO, 0, 1), (B, PE, KHAN, 0, 1)]),
    # --- spreading and stretch ----------------------------------------------
    ("spread across the week", {"form": "balance", "scope": ["teacher"], "across": ["day"], "selector": {"teachers": ["Rao"]},
                                "max_spread": 1},
     [(A, MATHS, RAO, 0, 1), (A, MATHS, RAO, 0, 2), (A, MATHS, RAO, 0, 3)],
     [(A, MATHS, RAO, 0, 1), (A, MATHS, RAO, 0, 2), (A, MATHS, RAO, 1, 1)]),
    ("within a stretch of the day", {"form": "span", "scope": ["teacher", "day"], "selector": {"teachers": ["Rao"]}, "max_span": 2},
     [(A, MATHS, RAO, 0, 1), (A, MATHS, RAO, 0, 4)], [(A, MATHS, RAO, 0, 1), (A, MATHS, RAO, 0, 2)]),
    ("no free periods in between", {"form": "span", "scope": ["teacher", "day"], "selector": {"teachers": ["Rao"]}, "max_idle": 0},
     [(A, MATHS, RAO, 0, 1), (A, MATHS, RAO, 0, 3)], [(A, MATHS, RAO, 0, 1), (A, MATHS, RAO, 0, 2)]),
    # --- rules that apply only where another holds --------------------------
    ("if ... then a count", {"form": "conditional", "scope": ["class_group", "day"], "when": WHEN_8A_HAS_ART,
                             "then": {"form": "count", "scope": ["class_group", "day"], "selector": {"subjects": ["Maths"]},
                                      "relation": "<=", "value": 1}},
     [(A, ART, RAO, 0, 1), (A, MATHS, RAO, 0, 2), (A, MATHS, RAO, 0, 3)], [(A, ART, RAO, 0, 1), (A, MATHS, RAO, 0, 2)]),
    ("if ... then different subjects", {"form": "conditional", "scope": ["class_group", "day"], "when": WHEN_8A_HAS_ART,
                                        "then": {"form": "count", "scope": ["class_group", "day"], "selector": {},
                                                 "relation": "<=", "value": 2, "distinct": "subject"}},
     [(A, ART, RAO, 0, 1), (A, MATHS, RAO, 0, 2), (A, PE, RAO, 0, 3)], [(A, ART, RAO, 0, 1), (A, MATHS, RAO, 0, 2)]),
    ("if ... then periods in a row", {"form": "conditional", "scope": ["class_group", "day"], "when": WHEN_8A_HAS_ART,
                                      "then": {"form": "run", "scope": ["class_group"], "selector": {"subjects": ["Maths"]},
                                               "max_consecutive": 1}},
     [(A, ART, RAO, 0, 4), (A, MATHS, RAO, 0, 1), (A, MATHS, RAO, 0, 2)],
     [(A, ART, RAO, 0, 4), (A, MATHS, RAO, 0, 1), (A, MATHS, RAO, 0, 3)]),
    ("if ... then not straight after", {"form": "conditional", "scope": ["class_group", "day"], "when": WHEN_8A_HAS_ART,
                                        "then": {"form": "adjacency", "scope": ["class_group"], "first": {"subjects": ["PE"]},
                                                 "second": {"subjects": ["Maths"]}, "directional": True, "min_gap": 1}},
     [(A, ART, RAO, 0, 4), (A, PE, RAO, 0, 1), (A, MATHS, RAO, 0, 2)],
     [(A, ART, RAO, 0, 4), (A, MATHS, RAO, 0, 1), (A, PE, RAO, 0, 2)]),
    ("if ... then not at the same time", {"form": "conditional", "scope": ["day"],
                                          "when": {"form": "count", "scope": ["day"], "selector": {"subjects": ["Art"]},
                                                   "relation": ">=", "value": 1},
                                          "then": {"form": "bucket", "scope": [],
                                                   "first": {"subjects": ["Maths"], "class_groups": ["Grade 8 - A"]},
                                                   "second": {"subjects": ["Maths"], "class_groups": ["Grade 8 - B"]},
                                                   "dimension": "period", "relation": "different"}},
     [(A, ART, RAO, 0, 4), (A, MATHS, RAO, 0, 1), (B, MATHS, KHAN, 0, 1)],
     [(A, ART, RAO, 0, 4), (A, MATHS, RAO, 0, 1), (B, MATHS, KHAN, 0, 2)]),
    ("if ... then a stretch", {"form": "conditional", "scope": ["teacher", "day"],
                               "when": {"form": "count", "scope": ["teacher", "day"],
                                        "selector": {"teachers": ["Rao"], "subjects": ["Art"]}, "relation": ">=", "value": 1},
                               "then": {"form": "span", "scope": ["teacher", "day"], "selector": {"teachers": ["Rao"]},
                                        "max_span": 2}},
     [(A, ART, RAO, 0, 1), (A, MATHS, RAO, 0, 4)], [(A, ART, RAO, 0, 1), (A, MATHS, RAO, 0, 2)]),
    ("if ... then spread", {"form": "conditional", "scope": ["teacher"],
                            "when": {"form": "count", "scope": ["teacher"], "selector": {"teachers": ["Rao"], "subjects": ["Art"]},
                                     "relation": ">=", "value": 1},
                            "then": {"form": "balance", "scope": ["teacher"], "across": ["day"],
                                     "selector": {"teachers": ["Rao"]}, "max_spread": 0}},
     [(A, ART, RAO, 0, 1), (A, MATHS, RAO, 0, 2)], [(A, ART, RAO, 0, 1), (A, MATHS, RAO, 1, 1)]),
]

IDS = [c[0] for c in CASES]


def _placements(keys):
    return [Placement(entry_id=i, class_group_id=cg, subject_id=s, teacher_id=t, period_id=d * 10 + o,
                      day_of_week=d, order=o) for i, (cg, s, t, d, o) in enumerate(keys, start=1)]


def _board(rule_dict):
    b = Board(class_ids=(A, B), subject_ids=(MATHS, PE, ART), teacher_ids=(RAO, KHAN))
    b.add(rule_dict)
    return b


@pytest.mark.parametrize("name, rule, broken, kept", CASES, ids=IDS)
def test_the_solver_enforces_it(name, rule, broken, kept):
    assert _board(rule)._solve_exactly(broken) == cp_model.INFEASIBLE, f"{name}: a timetable breaking it was allowed"
    assert _board(rule)._solve_exactly(kept) in (cp_model.OPTIMAL, cp_model.FEASIBLE), \
        f"{name}: a timetable keeping it was refused"


@pytest.mark.parametrize("name, rule, broken, kept", CASES, ids=IDS)
def test_the_checker_agrees_with_the_solver(name, rule, broken, kept):
    parsed = rule_from_dict(rule)
    assert check_rules(_placements(broken), [(None, parsed)], INDEX), f"{name}: the broken timetable was not flagged"
    assert check_rules(_placements(kept), [(None, parsed)], INDEX) == [], f"{name}: the kept timetable was flagged"


_PARSER_WORDS = re.compile(r"\b(?:scope|selector|quantifier|exists_over|relation|constraint|IR)\b|[a-z]+_[a-z]+", re.I)


@pytest.mark.parametrize("name, rule, broken, kept", CASES, ids=IDS)
def test_the_summary_names_what_the_rule_is_about_in_plain_words(name, rule, broken, kept):
    sentence = render(rule_from_dict(rule), ([1, 2, 3, 4], [0, 1]))
    assert not _PARSER_WORDS.search(sentence), f"{name}: {sentence}"
    # Every subject, teacher and class the rule names appears in the summary.
    import json
    blob = json.dumps(rule)
    for named in ("Maths", "PE", "Art", "Rao", "Khan", "Grade 8 - A", "Grade 8 - B"):
        if f'"{named}"' in blob:
            assert named in sentence, f"{name}: {named!r} missing from {sentence!r}"


def test_every_kind_of_rule_the_model_holds_is_covered_here():
    """A form, or a kind of consequence, added to the rule model without a
    case here fails this test - so coverage can't quietly fall behind."""
    from app.services import constraint_ir as ir
    forms = {c[1]["form"] for c in CASES}
    consequences = {c[1]["then"]["form"] for c in CASES if c[1]["form"] == "conditional"}
    assert forms == set(ir._FORM_PARSERS)
    assert consequences == set(ir._FORM_PARSERS) - {"conditional"}
    distincts = {c[1].get("distinct") for c in CASES} - {None}
    assert distincts == {"subject", "teacher", "class_group", "day", "period_order"}
