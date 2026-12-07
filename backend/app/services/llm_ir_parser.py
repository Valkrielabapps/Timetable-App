"""
Parse a school's free-text rule into the IR (app/services/constraint_ir.py).

The legacy parser in llm_constraint_parser.py asks the model to pick one of
nine named types, so a sentence outside those nine has nowhere to go and lands
in `scheduling_rule` - recorded, shown, never applied. That was one rule in
seven of docs/research/constraint-catalogue.tsv.

Here the model is asked for a *shape* instead: which lessons the rule is about
(selector), what it is counted or compared over (scope), and which of five
arithmetic forms applies. Those compose, so rules nobody wrote a type for are
expressible without anyone adding one.

Two tools, and the model chooses
--------------------------------
`record_rule` is the normal path. `report_unclear` is the other half, and it is
not a failure path: with the IR the model can almost always produce something
well-formed, so the old "doesn't fit any type" signal that made a misreading
visible is gone. Left with only `record_rule`, a model handed "make the
timetable balanced and nice for everyone" will invent a rule rather than say it
cannot. Giving it somewhere honest to go is what keeps a confident guess from
becoming a constraint.

The same tool carries genuine ambiguity: "only 12th can use the physics lab in
the afternoon" has two readings that block opposite groups, and asking is the
only correct answer. See docs/research/constraint-traps.tsv.

Never raises; returns None if the LLM path can't be used at all, so the caller
can fall back exactly as it does today.
"""
from __future__ import annotations

import html
import json
import logging
import re
from dataclasses import dataclass, field

from app.core.config import settings
from app.services.constraint_ir import IRError, Rule, rule_from_dict
from app.services.constraint_ir_english import render
from app.services.llm_constraint_parser import _READING_RULES, _period_summary
from app.services.ir_example_retrieval import Library, parse_library
from app.services.rule_text_hints import sentence_hints

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Tool schemas
# ---------------------------------------------------------------------------

_SELECTOR_SCHEMA = {
    "type": ["object", "null"],
    "description": (
        "Which lessons this side of the rule is about. Fields are ANDed and "
        "values inside a field are ORed, so {subjects:['PE'], days:[4]} means "
        "PE lessons on Friday. Leave a field out to place no restriction on "
        "it; an empty selector means every lesson in the school, which is what "
        "rules about a teacher's total load need."
    ),
    "properties": {
        "subjects": {
            "type": ["array", "null"], "items": {"type": "string"},
            "description": "Subject names, exactly as given in the known list.",
        },
        "not_subjects": {
            "type": ["array", "null"], "items": {"type": "string"},
            "description": (
                "Subjects to EXCLUDE - use for phrases defined by what they are "
                "not, like 'theory periods' meaning everything except PE, Art, "
                "Music and Library."
            ),
        },
        "teachers": {
            "type": ["array", "null"], "items": {"type": "string"},
            "description": "Teacher names, exactly as given in the known list.",
        },
        "class_groups": {
            "type": ["array", "null"], "items": {"type": "string"},
            "description": (
                "Class group labels, exactly as given. A grade label like "
                "'Grade 8' covers every section in it; 'Grade 8 - A' is one "
                "section."
            ),
        },
        "days": {
            "type": ["array", "null"], "items": {"type": "integer"},
            "description": "0=Monday .. 6=Sunday.",
        },
        "period_orders": {
            "type": ["array", "null"], "items": {"type": "integer"},
            "description": (
                "Period NUMBERS, using the numbering in the timetable structure "
                "above. Use for 'period 3', 'the first two periods', or a time "
                "of day worked out from where the breaks fall. Never negative - "
                "for 'the last period' use period_positions instead."
            ),
        },
        "period_positions": {
            "type": ["array", "null"],
            "items": {"type": "string", "enum": ["first", "last"]},
            "description": (
                "Use for 'the first period' or 'the last period' when the "
                "sentence says exactly that. This resolves per day, which "
                "matters when days differ in length: on a half-day Saturday the "
                "last period is the 4th, not the 8th. Prefer this over a number "
                "whenever the words are 'first' or 'last'."
            ),
        },
    },
}

_SCOPE_SCHEMA = {
    "type": ["array", "null"],
    "items": {"type": "string", "enum": ["teacher", "class_group", "subject", "day", "period"]},
    "description": (
        "The grouping the rule is applied over, separately for each group. This "
        "is the field that decides what a rule MEANS, so read it carefully:\n"
        "- ['teacher','day'] with count <= 6 is 'no teacher more than 6 periods "
        "in a DAY' (one check per teacher per day)\n"
        "- ['teacher'] with count <= 28 is 'no teacher more than 28 a WEEK'\n"
        "- ['class_group'] applies once per section\n"
        "- ['class_group','day'] applies per section per day\n"
        "- [] is a single check across the whole school\n"
        "Include 'day' whenever the sentence says 'in a day', 'daily' or 'that "
        "day'. Leave it out for weekly totals."
    ),
}

_RULE_TOOL = {
    "name": "record_rule",
    "description": "Record one school-timetabling rule in the general rule representation.",
    "input_schema": {
        "type": "object",
        "properties": {
            "form": {
                "type": "string",
                "enum": ["count", "run", "adjacency", "bucket", "balance", "span",
                         "conditional"],
                "description": (
                    "count: how many matching periods there may be (also how you "
                    "say 'never' - relation '==' with value 0 - and 'at least "
                    "once' - relation '>=' with value 1). Most rules are counts.\n"
                    "run: how many matching periods may sit back to back, that "
                    "they must come as a block, or how many blocks a week ('once a "
                    "week a double, single periods otherwise').\n"
                    "adjacency: how close two DIFFERENT sets of lessons may be, or "
                    "which order they come in.\n"
                    "bucket: whether two sets share a day, or must happen at the "
                    "same time as each other.\n"
                    "balance: keep counts EVEN across days or classes - for "
                    "'spread evenly', 'roughly the same', 'don't bunch'. Use this "
                    "rather than a count when the sentence compares groups to each "
                    "other instead of capping any one of them.\n"
                    "span: how stretched a day is - how far apart the first and "
                    "last period are, or how many free periods sit between them. "
                    "For 'don't leave gaps in the middle', 'all within 4 "
                    "continuous periods'.\n"
                    "conditional: apply a rule only where another count holds."
                ),
            },
            "scope": _SCOPE_SCHEMA,
            "selector": _SELECTOR_SCHEMA,
            "relation": {
                "type": ["string", "null"],
                # Words, not <= >= ==. Those are exactly the characters that get
                # HTML-escaped or quote-mangled in transit, and in the third
                # evaluation run they cost 8 of 13 invalid rules: '&lt;=',
                # '<="', '{"<=":"value"}'. The model had understood each rule
                # and could not spell the operator.
                "enum": ["at_most", "at_least", "exactly", None],
                "description": (
                    "For count. 'at_most' for caps ('no more than 6'), "
                    "'at_least' for minimums ('at least one'), 'exactly' for an "
                    "exact number - and 'never' is 'exactly' with value 0. "
                    "Note 'less than 6' means at_most 5."
                ),
            },
            "value": {"type": ["integer", "null"], "description": "For count: the number."},
            "distinct": {
                "type": ["string", "null"],
                "enum": ["subject", "teacher", "class_group", "day", None],
                "description": (
                    "For count, when the sentence counts KINDS rather than "
                    "periods: 'at most 6 different subjects a day' is "
                    "distinct='subject', and 'all their classes in 3 days' is "
                    "distinct='day'. Leave null to count periods."
                ),
            },
            "exists_over": {
                "type": ["array", "null"],
                "items": {"type": "string",
                          "enum": ["teacher", "class_group", "subject", "day", "period"]},
                "description": (
                    "For count. Names the scope dimensions that only ONE group has "
                    "to satisfy, instead of all of them. 'Every teacher needs at "
                    "least one light day of 4 periods or less' is "
                    "scope=['teacher','day'], exists_over=['day'], '<=' 4 - for "
                    "each teacher, SOME day is light. Without it the rule would "
                    "say every day must be light, which is far harsher. Only use "
                    "for 'at least one', 'some day', 'one of the'; leave null "
                    "otherwise. It cannot cover the whole scope."
                ),
            },
            "across": {
                "type": ["array", "null"],
                "items": {"type": "string",
                          "enum": ["teacher", "class_group", "subject", "day", "period"]},
                "description": (
                    "For balance: the dimension to even out, usually ['day']. "
                    "Must not also appear in scope."
                ),
            },
            "max_spread": {
                "type": ["integer", "null"],
                "description": (
                    "For balance: how many periods the fullest bucket may exceed "
                    "the emptiest. 0 means exactly equal. Use 1 or 2 for vague "
                    "wording like 'evenly' or 'roughly the same' - and set "
                    "strength to a preference, because an exact balance is rarely "
                    "achievable alongside everything else."
                ),
            },
            "max_span": {
                "type": ["integer", "null"],
                "description": (
                    "For span: how many periods may separate the first and last, "
                    "inclusive. 'All his periods within 4 continuous periods, "
                    "which 4 doesn't matter' is 4."
                ),
            },
            "max_idle": {
                "type": ["integer", "null"],
                "description": (
                    "For span: how many free periods may sit BETWEEN the first and "
                    "last. Free periods before the first or after the last don't "
                    "count - those are arriving late or leaving early, not gaps in "
                    "the middle. 'Don't leave teachers with 3 free periods in the "
                    "middle of the day' is 2."
                ),
            },
            "must_precede": {
                "type": ["boolean", "null"],
                "description": (
                    "For adjacency: true when `second` must come LATER IN THE DAY "
                    "than `first`, at any distance. 'English must come before "
                    "Maths' is this, not must_follow - must_follow would force "
                    "them into neighbouring periods, which was not asked for."
                ),
            },
            "max_consecutive": {
                "type": ["integer", "null"],
                "description": (
                    "For run: the most matching periods allowed back to back. 'No "
                    "double English' is 1. Use this, not adjacency, when both "
                    "sides are the same subject."
                ),
            },
            "block_size": {
                "type": ["integer", "null"],
                "description": (
                    "For run: how many consecutive periods make a block - 2 for a "
                    "double. On its own it means EVERY such lesson comes as a "
                    "block; with `blocks` it is the length of the counted ones."
                ),
            },
            "blocks": {
                "type": ["integer", "null"],
                "description": (
                    "For run, with block_size: how many blocks per week, per "
                    "scope group. 'Once a week Physics gets a double, other days "
                    "single periods' is block_size=2, blocks=1. Every other day "
                    "then has at most one such lesson - do not also send "
                    "max_consecutive. Scope must not include day."
                ),
            },
            "blocks_relation": {
                "type": ["string", "null"],
                "enum": ["at_most", "at_least", "exactly", None],
                "description": "For run with blocks: 'exactly' (the default), 'at_least' or 'at_most' that many blocks.",
            },
            "first": {**_SELECTOR_SCHEMA, "description":
                      "For adjacency and bucket: the first-named set of lessons."},
            "second": {**_SELECTOR_SCHEMA, "description":
                       "For adjacency and bucket: the second-named set."},
            "min_gap": {
                "type": ["integer", "null"],
                "description": (
                    "For adjacency: how many periods must separate the two. 1 "
                    "means they may not be back to back (periods 1 and 3 are "
                    "fine, 1 and 2 are not)."
                ),
            },
            "unit": {
                "type": ["string", "null"],
                "enum": ["period", "day", None],
                "description": (
                    "For adjacency: 'period' (default) compares periods within a "
                    "day; 'day' compares school days - 'PE shouldn't be on two days "
                    "in a row' is first=second=PE, unit='day'. With 'day' both "
                    "sides may name the same subject."
                ),
            },
            "directional": {
                "type": ["boolean", "null"],
                "description": (
                    "For adjacency. true when only ONE order is forbidden - "
                    "'Maths can't come right after PE' (first=PE, second=Maths) "
                    "says nothing about PE after Maths. false when the sentence "
                    "is symmetric, like 'X and Y shouldn't be next to each "
                    "other'. Getting this wrong makes the rule stricter or looser "
                    "than what was asked."
                ),
            },
            "must_follow": {
                "type": ["boolean", "null"],
                "description": (
                    "For adjacency: true when `second` MUST come in the period "
                    "straight after `first`, e.g. 'the practical should be right "
                    "after the theory class'."
                ),
            },
            "dimension": {
                "type": ["string", "null"], "enum": ["day", "period", None],
                "description": (
                    "For bucket: 'day' for rules about sharing a day, 'period' "
                    "for rules about happening at the same time."
                ),
            },
            "bucket_relation": {
                "type": ["string", "null"], "enum": ["same", "different", None],
                "description": "For bucket: whether the two sets must share the dimension or not.",
            },
            "when": {
                "type": ["object", "null"],
                "description": (
                    "For conditional: a count that says when the rule applies, as "
                    "{scope, selector, relation, value}. 'On days Priya teaches "
                    "Grade 12' is scope ['teacher','day'], selector "
                    "{teachers:['Priya'], class_groups:['Grade 12']}, '>=' 1."
                ),
            },
            "then": {
                "type": ["object", "null"],
                "description": (
                    "For conditional: the rule to apply where `when` holds, as a "
                    "full rule object including its own `form`."
                ),
            },
            "strength": {
                "type": ["string", "null"],
                "enum": ["required", "strong_preference", "preference", None],
                "description": (
                    "'required' for must/cannot/never - the timetable is invalid "
                    "if broken. 'preference' for prefer/ideally/try to/if "
                    "possible/where possible. 'strong_preference' for emphatic "
                    "hedging like 'really should'. Default to 'required' when the "
                    "sentence is flat with no hedging."
                ),
            },
            "description": {
                "type": "string",
                "description": "One short sentence restating the rule, for the UI.",
            },
        },
        "required": ["form", "description"],
    },
}

_UNCLEAR_TOOL = {
    "name": "report_unclear",
    "description": (
        "Use ONLY when you genuinely cannot tell which of two different rules "
        "was meant, when there is nothing measurable to enforce at all, or when "
        "a name has no match in the school's data.\n\n"
        "Do NOT use it because a rule is long, unusual, or has a detail you "
        "cannot capture exactly. A rule whose main effect you can state belongs "
        "in record_rule with that effect and a description saying what you left "
        "out - the admin sees your sentence and corrects it. Asking about a rule "
        "you could have expressed costs them more than an imperfect first "
        "attempt they can edit."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "reason": {
                "type": "string",
                "enum": ["ambiguous", "too_vague", "unknown_reference", "not_a_rule",
                         "contradictory", "not_supported"],
            },
            "explanation": {
                "type": "string",
                "description": (
                    "One or two short sentences to the admin, in simple everyday "
                    "English (many admins read English as a second language). Name "
                    "the actual teachers, subjects, classes, days and periods. Say "
                    "why it matters for the timetable. Never use words like form, "
                    "scope, selector, relation, constraint, field, IR, or any "
                    "field name such as block_size."
                ),
            },
            "question": {
                "type": ["string", "null"],
                "description": (
                    "Only for ambiguous, too_vague or unknown_reference: the ONE "
                    "short question whose answer changes what the timetable does, "
                    "naming the school's real teachers/subjects/classes. Ask only "
                    "for the missing piece - never ask the admin to repeat the "
                    "rule. Null for not_supported, not_a_rule and contradictory: "
                    "no answer could make those rules work, so don't ask. Never "
                    "ask which classes or teachers a rule applies to when none is "
                    "named (it means all of them), and never ask whether it is a "
                    "firm rule or a preference (it is firm unless the sentence "
                    "softens it)."
                ),
            },
            "readings": {
                "type": ["array", "null"], "items": {"type": "string"},
                "description": (
                    "For ambiguous: two to four different rules the sentence could "
                    "mean, each a complete short rule in plain words using the "
                    "school's names (e.g. 'Grade 12 is the only class that uses "
                    "the Physics lab in the afternoon'), so the admin can pick one "
                    "with a click. Each must lead to a different timetable."
                ),
            },
            "unknown_names": {
                "type": ["array", "null"], "items": {"type": "string"},
                "description": (
                    "For unknown_reference: each name exactly as the admin typed "
                    "it that matches no teacher, subject or class in the school's "
                    "lists."
                ),
            },
        },
        "required": ["reason", "explanation"],
    },
}


# ---------------------------------------------------------------------------
# Prompt
# ---------------------------------------------------------------------------

# Worked examples. These carry more of the model's accuracy than the field
# descriptions do: selector-and-scope is a way of thinking about a rule rather
# than a form to fill in, and it is learned from seeing rules decomposed. Drawn
# from docs/research/constraint-catalogue.tsv and chosen to span the forms and,
# more importantly, to contrast rules that sound alike and differ in scope.
_EXAMPLES = """Worked examples:

"No teacher should teach more than 6 periods in a day"
  form=count scope=["teacher","day"] selector={} relation="<=" value=6
  (scope has "day" because the cap is per day; selector is empty because it
  counts every lesson, whatever the subject)

"Priya should not have more than 28 periods a week"
  form=count scope=["teacher"] selector={teachers:["Priya"]} relation="<=" value=28
  (same form as above, no "day" in scope - that is the entire difference
  between a daily and a weekly cap)

"No PE on Fridays"
  form=count scope=["class_group"] selector={subjects:["PE"],days:[4]} relation="==" value=0

"Mrs. Rao doesn't come on Saturdays"
  form=count scope=[] selector={teachers:["Mrs. Rao"],days:[5]} relation="==" value=0

"Mr. Khan can't take the first period on Tuesdays"
  form=count scope=[] selector={teachers:["Mr. Khan"],days:[1],period_orders:[1]} relation="==" value=0

"Maths should always be the first period for Grade 10"
  form=count scope=["class_group"] selector={subjects:["Maths"],class_groups:["Grade 10"],period_orders:[1]} relation=">=" value=1

"Grade 6 can have at most 6 different subjects in a day"
  form=count scope=["class_group","day"] selector={class_groups:["Grade 6"]} relation="<=" value=6 distinct="subject"

"As far as possible, no class should have the same subject twice in one day"
  form=count scope=["class_group","subject","day"] selector={} relation="<=" value=1 strength="strong_preference"
  - "the same subject twice" counts periods of EACH subject (scope gains subject) - NOT
    distinct="subject", which would allow only one subject in the whole day.

"Not more than 2 Maths periods in a row"
  form=run scope=["class_group"] selector={subjects:["Maths"]} max_consecutive=2

"No section has the same subject more than 2 periods in a row"
  form=run scope=["class_group","subject"] selector={} max_consecutive=2
  - "the same subject" for every subject is grouping by subject; no list needed.

"Chemistry practicals need two periods together"
  form=run scope=["class_group"] selector={subjects:["Chemistry"]} block_size=2

"Maths can't come right after PE"
  form=adjacency scope=["class_group"] first={subjects:["PE"]} second={subjects:["Maths"]} directional=true min_gap=1

"Maths and Science should never be back to back"
  form=adjacency scope=["class_group"] first={subjects:["Maths"]} second={subjects:["Science"]} directional=false min_gap=1

"Keep Physics and Chemistry on different days"
  form=bucket scope=["class_group"] first={subjects:["Physics"]} second={subjects:["Chemistry"]} dimension="day" bucket_relation="different"

"Biology and Computer Science for Grade 11 at the same time"
  form=bucket scope=[] first={subjects:["Biology"],class_groups:["Grade 11"]} second={subjects:["Computer Science"],class_groups:["Grade 11"]} dimension="period" bucket_relation="same"

"If Priya has a Grade 12 class that day, give her at most 5 periods"
  form=conditional scope=["teacher","day"]
    when={scope:["teacher","day"],selector:{teachers:["Priya"],class_groups:["Grade 12"]},relation:">=",value:1}
    then={form:"count",scope:["teacher","day"],selector:{teachers:["Priya"]},relation:"<=",value:5}

Informal rules reduce the same way. These all sound harder than they are:

"atleast 1 maths class every week shd be 1st period for all 10th sections"
  form=count scope=["class_group"] selector={subjects:["Maths"],class_groups:["Grade 10"],period_orders:[1]} relation=">=" value=1

"6th std max 6 diff subjects a day. bag weight complaint pannitanga parents again"
  form=count scope=["class_group","day"] selector={class_groups:["Grade 6"]} relation="<=" value=6 distinct="subject"
  (the reason for a rule is not part of the rule - read past it)

"priya takes english AND library for 7B. dont give her 7B more than twice a day"
  form=count scope=["teacher","day"] selector={teachers:["Priya"],class_groups:["Grade 7 - B"]} relation="<=" value=2
  (no subject filter: "counting all subjects together" is what an absent
  subjects field already means)

"rao mam - on days she has 12th dont give her 10th also, too much prep switching"
  form=conditional scope=["teacher","day"]
    when={scope:["teacher","day"],selector:{teachers:["Mrs. Rao"],class_groups:["Grade 12"]},relation:">=",value:1}
    then={form:"count",scope:["teacher","day"],selector:{teachers:["Mrs. Rao"],class_groups:["Grade 10"]},relation:"==",value:0}

Rules that sound vague and are not. Say these, don't refuse them:

"rao mam son is in 9B, she shouldnt teach 9B"
  form=count scope=[] selector={teachers:["Mrs. Rao"],class_groups:["Grade 9 - B"]} relation="==" value=0

"English every day for 1st std"
  form=count scope=["class_group","day"] selector={subjects:["English"],class_groups:["Grade 1"]} relation=">=" value=1
  ("every day" is scope, not a filter. A group word the school's list doesn't
  have - "primary", "juniors", "middle school" - is NOT a grade you pick: use
  report_unclear reason="unknown_reference" and ask which grades it means)

"Students should never have a free period"
  form=count scope=["class_group","period"] selector={} relation=">=" value=1
  (every class, in every slot, has at least one lesson)

"No more than 3 of Maths, Science and English in a day"
  form=count scope=["class_group","day"] selector={subjects:["Maths","Science","English"]} relation="<=" value=3
  (several subjects in one selector are ORed, so this counts them together -
  count periods unless the sentence says "different subjects")

"each science teacher atleast one board class (10th or 12th)"
  form=count scope=["teacher"] selector={teachers:["Mr. Khan"],class_groups:["Grade 10","Grade 12"]} relation=">=" value=1

"every teacher needs atleast one light day mon to fri, 4 periods or less"
  form=count scope=["teacher","day"] exists_over=["day"] selector={days:[0,1,2,3,4]} relation="<=" value=4 strength="preference"
  (exists_over is what makes this "some day" rather than "every day")

"Every teacher gets at least one full day off"
  form=count scope=["teacher","day"] exists_over=["day"] selector={} relation="at_most" value=0
  (a day off has NO periods - at most 0, never "at least 1")

"PE shouldn't be on two days in a row"
  form=adjacency scope=["class_group"] first={subjects:["PE"]} second={subjects:["PE"]} unit="day" min_gap=1

"Both PE periods can't be on the same day"
  form=count scope=["class_group","day"] selector={subjects:["PE"]} relation="at_most" value=1
  (no class named: it means every class - do not ask which)

"Physics practical should be right after Physics theory"
  If the school has a separate lab subject (e.g. "Physics Lab"), use it:
  form=adjacency scope=["class_group"] first={subjects:["Physics"]} second={subjects:["Physics Lab"]} must_follow=true
  If not, report_unclear reason="not_supported": theory and practical of one
  subject can't be told apart - add the practical as its own subject, like "Physics Lab".

"Mr. Khan only works Monday, Wednesday and Friday"
  form=count scope=[] selector={teachers:["Mr. Khan"],days:[1,3,5]} relation="exactly" value=0
  (ban exactly the days NOT named - here Tue, Thu, Sat - never the named ones)

"No PE right after lunch"
  form=count scope=[] selector={subjects:["PE"],period_orders:[5]} relation="exactly" value=0
  (lunch after P4: the first period after it, as a number. Not adjacency, which
  never crosses a break)

"On Tuesdays Hindi has to be before lunch"
  form=count scope=[] selector={subjects:["Hindi"],days:[1],period_orders:[5,6]} relation="exactly" value=0
  (lunch after P4. It bans the later periods; it does not require Hindi on Tuesday)

"No PE on Saturday or in the last period"
  report_unclear, reason="not_supported" - two bans; fields are ANDed, so one
  rule can't say this. Ask for two rules; never drop half.

"Spread Mr. Khan's classes evenly through the week"
  form=balance scope=["teacher"] across=["day"] selector={teachers:["Mr. Khan"]} max_spread=1 strength="preference"

"Don't leave teachers with 3 free periods in the middle of the day"
  form=span scope=["teacher","day"] max_idle=2 strength="preference"

"iyer sir is part time, on the days he comes all his periods shd be within 4 continuous periods"
  form=span scope=["teacher","day"] selector={teachers:["Mr. Iyer"]} max_span=4

"Try to give part-time teachers all their classes in 3 days"
  form=count scope=["teacher"] selector={teachers:["Mr. Iyer"]} distinct="day" relation="<=" value=3 strength="preference"

"if eng and math are both there that day, english must come before maths"
  form=adjacency scope=["class_group"] first={subjects:["English"]} second={subjects:["Maths"]} must_precede=true

Readings that are easy to get backwards - apply them to every sentence:
- "ONLY" names what is ALLOWED. "X only on Mon, Wed, Fri" / "only in periods 1 to 3"
  / "only in the mornings" bans every OTHER day or period - never the ones named,
  and never "at least one in" them. This is not ambiguous: don't ask.
- "after lunch" / "in the afternoon" is EVERY period after lunch; only "right /
  just / immediately after lunch" is the single first one.
- Strictness: a rule is required unless the sentence softens it ("try", "if
  possible", "where possible", "ideally", "prefer", "would like", "would be
  nice"). "should", "must", "needs", "has to", "can't", "never" are all required.
- "classes", "lessons" and "periods" as a count mean periods. Count different
  sections only when the sentence says so ("different classes", "sections").
- A teacher who leaves, comes in late or "goes after P4" is an availability rule
  (no lessons after / before that point). Record it; don't ask whether it's a rule.
- A sentence may restate the weekly plan ("PE twice a week but..."). Periods per
  week are set in the plan, not by a rule: encode the rest of the sentence.

A two-sided form needs its sides to be DIFFERENT lessons. If you find yourself
filling `first` and `second` identically, the rule is not an adjacency or a
bucket:

"8A and 8B have PE together"
  form=bucket scope=[] first={subjects:["PE"],class_groups:["Grade 8 - A"]} second={subjects:["PE"],class_groups:["Grade 8 - B"]} dimension="period" bucket_relation="same"
  (the two sides differ by SECTION - naming 8A on both sides says nothing)

"The same teacher should take Science for all of Grade 9"
  form=count scope=[] selector={subjects:["Science"],class_groups:["Grade 9"]} distinct="teacher" relation="at_most" value=1
  (one distinct teacher across those lessons. NOT "every teacher has exactly 1
  Grade 9 Science period", which spreads it across the whole staff instead)

"Grade 1 should have English in the same period every day"
  form=count scope=["class_group"] selector={subjects:["English"],class_groups:["Grade 1"]} distinct="period_order" relation="at_most" value=1 strength="preference"
  (one position used - the mirror image of "vary the period")

"Mrs. Rao would like her classes in the morning if possible"
  form=count scope=[] selector={teachers:["Mrs. Rao"],period_orders:[6,7,8]} relation="exactly" value=0 strength="preference"
  (the timetable structure says where lunch falls, so "morning" is the periods
  before it - said as "none in the afternoon ones")

block_size alone means EVERY one of those lessons must come as a block. To say
how MANY blocks there are, add `blocks` - the rest are then single periods, one
a day at most:

"Once in a week, physics must be given 2 lectures consecutively whereas on the other days it'll be single periods only"
  form=run scope=["class_group"] selector={subjects:["Physics"]} block_size=2 blocks=1 blocks_relation="exactly"
  (never block_size together with max_consecutive=1 for this - that says
  "always doubles" and "never doubles" at once)

"Only one double Maths period per week"
  form=run scope=["class_group"] selector={subjects:["Maths"]} block_size=2 blocks=1 blocks_relation="at_most"

"Grade 11 chemistry lab is a double twice a week"
  form=run scope=["class_group"] selector={subjects:["Chemistry"],class_groups:["Grade 11"]} block_size=2 blocks=2 blocks_relation="exactly"

"maths not in last period - ok if 2 or 3 sections break it, not more"
  report_unclear, reason="not_supported" - a budget for how many sections may
  break a rule. The rule itself is sayable; the allowance is not, and recording
  only the rule would make it stricter than was asked.

"Libary for 8th - each section diff day. 8A 8B 8C 8D cant be same day"
  form=count scope=[] selector={subjects:["Library"],class_groups:["Grade 8"]} distinct="day" relation="at_least" value=4
  ("all four on different days" is four different days used - a count of
  distinct days, not a bucket. A bucket compares two named sets, so it cannot
  say "all of these differ from each other".)

"dont put hindi P4 every single day, vary the period"
  form=count scope=["class_group"] selector={subjects:["Hindi"]} distinct="period_order" relation="at_least" value=2 strength="preference"
  (period_order is the position in the day - P4 - as opposed to `period`, which
  is one slot in the week. "Vary the period" means more than one position gets
  used.)

"every teacher atleast one free before lunch"
  form=count scope=["teacher","day"] selector={period_orders:[1,2,3,4,5]} relation="at_most" value=4
  (with five periods before lunch, teaching at most four of them leaves one
  free. This is "on every day", so no exists_over - a free period before lunch
  on ONE day of the week was not what was asked for.)

"Don't give the same teacher the last period every day"
  form=count scope=["teacher"] selector={period_positions:["last"]} relation="at_most" value=2 strength="preference"
  (period_positions, not a number - the last period is the 8th on a full day
  and the 4th on a half-day Saturday)

"Don't keep tests or Maths just before lunch"
  form=count scope=["class_group"] selector={subjects:["Maths"],period_orders:[5]} relation="exactly" value=0
  (the timetable structure above says where lunch is, so "just before lunch" is
  a period number. A break is not a subject and cannot go in a selector.)

"same grade sections should have roughly same number of free gaps"
  form=balance scope=[] across=["class_group"] selector={class_groups:["Grade 9"]} max_spread=2 strength="preference"
  (a dimension being evened out goes in `across` and NOT in `scope` - putting
  it in both asks to even out the days within each day)

"Make the timetable balanced and nice for everyone"
  report_unclear, reason="too_vague" - "balanced" has no measurable meaning
  here. Note the contrast with "spread evenly through the week", which names
  what to even out and is a balance rule.

"chem lab - need 1 perod gap between 2 practicals, suresh has to clean n set up"
  report_unclear, reason="not_supported" - this is about a room, which cannot
  be represented yet. Note that the reason is the room, not the phrasing.

"arjun sir PE periods back to back as much as poss, dont make him walk to ground 4 times"
  report_unclear, reason="not_supported" - "as few separate stretches as
  possible" is a thing to minimise rather than a limit to set, and there is no
  form for that. Do not send a run rule with neither max_consecutive nor
  block_size; if a specific block would do ("PE comes in doubles"), say that
  instead and note the difference in `description`.

"fri should be lighter than mon-thurs where possible"
  report_unclear, reason="not_supported" - balance evens groups out against
  each other; it cannot make one named group lighter than the rest. Only reach
  for balance when the sentence says "evenly", "spread" or "roughly the same",
  and never put the same dimension in both `scope` and `across`."""


# What the representation genuinely cannot say yet, named so the model stops
# guessing at the boundary. Without this it has no way to tell "I have no field
# for rooms" from "this sentence is vague", so it reports both as vague - and,
# worse, generalises the caution to rules it could have expressed perfectly.
#
# Rooms and dates are deferred on purpose rather than missing by oversight:
# rooms are assigned in a pass after the schedule is fixed, and the timetable is
# a weekly pattern with no calendar behind it. Both need structural work in the
# solver, not a field here. See docs/research/README.md.
_OUT_OF_SCOPE = """Some rules cannot be represented at all yet. For these, use
report_unclear with reason='not_supported' and say plainly which part cannot be
handled - do not approximate them, and do not let them make you cautious about
anything else:
- rooms, labs, halls and equipment: which room a lesson uses, room capacity,
  two classes sharing a space, moving between buildings
- calendar dates: "from 20 January", "during exam week", "on 18 December",
  alternate Saturdays, anything tied to a date rather than a weekday
- groups of students inside a section: a few children exempted from a subject,
  wheelchair access, one batch going elsewhere
- ranking rules against each other, or limiting how much a rule may be broken

Everything else is in scope. In particular, a rule about how many periods a
teacher or a class has, when a subject may be placed, what may sit next to
what, what shares a day, or what happens only on certain days, can be
expressed - even when the sentence is long or informal."""


# Always sent: one or two of every form, and the contrasts that are easiest to
# get wrong. Everything else in _EXAMPLES is retrieved per sentence (see
# app/services/ir_example_retrieval.py).
_CORE_EXAMPLES = {
    "No teacher should teach more than 6 periods in a day",
    "Priya should not have more than 28 periods a week",
    "No PE on Fridays",
    "Mrs. Rao doesn't come on Saturdays",
    "Mr. Khan only works Monday, Wednesday and Friday",
    "Maths should always be the first period for Grade 10",
    "Not more than 2 Maths periods in a row",
    "Maths can't come right after PE",
    "Maths and Science should never be back to back",
    "Keep Physics and Chemistry on different days",
    "Biology and Computer Science for Grade 11 at the same time",
    "If Priya has a Grade 12 class that day, give her at most 5 periods",
    "Spread Mr. Khan's classes evenly through the week",
    "Don't leave teachers with 3 free periods in the middle of the day",
    "Make the timetable balanced and nice for everyone",
}
_LIBRARY_EXAMPLES, _GUIDANCE = parse_library(_EXAMPLES)
_LIBRARY = Library(_LIBRARY_EXAMPLES, _CORE_EXAMPLES)
# How many retrieved examples join the core ones for each sentence.
_RETRIEVED = 12


def _core_examples_text() -> str:
    return (
        "Worked examples (more, chosen for this sentence, follow the school's data):\n\n"
        + "\n\n".join(e.body for e in _LIBRARY.core)
        + "\n\n"
        + "\n\n".join(_GUIDANCE)
    )


def _sentence_context(text, teacher_names, subject_names, class_group_labels, short_forms=None, periods=None) -> str:
    """The part of the prompt that changes with every sentence: reading aids
    for the names in it, and the worked examples closest to it. Sent after the
    cache breakpoint so the cached prefix stays identical between calls."""
    parts = []
    hints = sentence_hints(text, teacher_names, subject_names, class_group_labels, short_forms, periods)
    if hints:
        parts.append(
            "Reading aids for this sentence, worked out from the school's data. They are "
            "usually right; ignore one only if the sentence clearly means something else:\n"
            + "\n".join(f"- {h}" for h in hints)
        )
    closest = _LIBRARY.closest(text, _RETRIEVED)
    if closest:
        parts.append("More worked examples, the ones closest to this sentence:\n\n"
                     + "\n\n".join(e.body for e in closest))
    return "\n\n".join(parts)


# The older parser's reading rules, said in this parser's terms: it has no
# "scheduling_rule" to fall back on, and splitting is done before a sentence
# reaches it (services/rule_splitter.py).
_IR_READING_RULES = (
    _READING_RULES
    .replace("- A reason with no slot (\"Mr. Khan has lab duty, so he's busy\") is not yet a\n"
             "  rule - there is nothing to block. Use scheduling_rule and say what's missing.",
             "- A reason with no slot (\"Mr. Khan has lab duty, so he's busy\") is not yet a\n"
             "  rule - there is nothing to block. Use report_unclear (too_vague) and ask\n"
             "  which days or periods he is busy.")
    .replace("- One sentence can hold two rules with different scopes (\"No PE Friday and\n"
             "  Maths first for Grade 10\"). In batch mode, split them.",
             "- One sentence can hold two rules (\"No PE Friday and Maths first for Grade 10\")\n"
             "  that one rule can't say. Use report_unclear (not_supported) and say each\n"
             "  part should be added as its own rule; never record only one part.")
)


def _system_prompt(teacher_names, subject_names, class_group_labels, periods) -> str:
    return (
        "You turn one sentence from a school admin into a structured scheduling "
        "rule. A rule is three things: WHICH lessons it is about (selector), "
        "WHAT IT IS COUNTED OVER (scope), and which arithmetic form applies. "
        "Think about scope before anything else - it is what separates 'six "
        "periods a day' from 'six periods a week'.\n\n"
        "IMPORTANT - your answer is not applied straight away. It is rendered "
        "back into plain English and shown to the admin, who confirms, edits or "
        "rejects it before anything is saved. So an imperfect first attempt is "
        "cheap: they will see it and fix it. Refusing to answer is what costs "
        "them, because there is nothing to correct.\n\n"
        "Prefer record_rule. Reach for report_unclear only when two genuinely "
        "different rules are equally plausible AND would make the timetable "
        "different, when there is nothing measurable to enforce, when a name "
        "matches nothing in the school's data, or when the rule (or a part of it "
        "that changes its meaning) cannot be applied. Never drop a part of the "
        "rule that changes what it means: a rule that is only partly applied is "
        "shown to the admin as if it were the whole rule. A missing detail that "
        "has a standard reading is not a reason to ask: no class named means "
        "every class, no teacher named means every teacher, and a rule is firm "
        "unless the sentence softens it.\n\n"
        "When you do use report_unclear, write for a busy school admin who may "
        "read English as a second language: short sentences, common words, the "
        "school's own names, and no technical words.\n\n"
        + _OUT_OF_SCOPE
        + "\n\n"
        f"Known teachers: {teacher_names}\n"
        f"Known subjects: {subject_names}\n"
        f"Known class groups (grades and sections): {class_group_labels}\n"
        + (f"{_period_summary(periods)}\n" if periods else "")
        + "\nOnly use names that appear verbatim in those lists. If a name in "
        "the text doesn't clearly match one, use report_unclear with "
        "reason='unknown_reference' rather than guessing which person was "
        "meant.\n\n"
        + _IR_READING_RULES
        + "\n\n"
        + _core_examples_text()
    )


# ---------------------------------------------------------------------------
# Result
# ---------------------------------------------------------------------------


@dataclass
class Unclear:
    """The model declining to guess, with something the admin can act on."""

    reason: str
    explanation: str
    question: str | None = None
    readings: list[str] = field(default_factory=list)
    # Names as typed that match nothing in the school (unknown_reference).
    unknown_names: list[str] = field(default_factory=list)


@dataclass
class IRParse:
    """What one piece of text resolved to.

    Exactly one of `rule`, `unclear` and `invalid` is set. `sentence` is the
    rendered English for a rule - the thing the admin actually confirms - and is
    generated here so every caller shows the same words.

    `invalid` is kept apart from `unclear` even though an admin sees much the
    same message for both, because they are opposite facts about the system: a
    decline is the model working correctly, while an invalid rule is the model
    trying to answer and the schema or the prompt failing to carry the shape.
    Folding the second into the first hid 16 real defects behind a decline
    count in the second evaluation run - including rules that were verbatim
    examples in the prompt.
    """

    rule: Rule | None = None
    unclear: Unclear | None = None
    # True when a deterministic check (_sanity) changed the model's reading:
    # it was wrong once, so the admin should see what it became before saving.
    adjusted: bool = False
    # The validator's complaint, verbatim. For a person this needs rewording;
    # for working out why a rule failed it is the only thing that helps.
    invalid: str | None = None
    sentence: str = ""
    # (input, output, cache_read, cache_write) tokens for this call, or None if
    # it never reached the API. Carried so a caller can report what a run cost:
    # a prepaid balance disappearing with nothing on screen to explain it is a
    # worse failure than a slow script.
    #
    # The cache figures are not decoration. Caching fails silently - the
    # request succeeds, the bill is just higher - so the only way to know it is
    # working is to look at cache_read, and the only way to notice it stopped
    # is to keep looking.
    usage: tuple[int, int, int, int] | None = None


# ---------------------------------------------------------------------------
# Normalising what a model actually sends
# ---------------------------------------------------------------------------
#
# A JSON schema says what is allowed; it does not stop a model sending
# something near it. The second evaluation run lost 16 rules to the validator,
# several of them verbatim examples from this file's own prompt, which is the
# clearest possible sign that rejecting a near-miss is the wrong response to
# one.
#
# So the IR stays strict and this layer absorbs the variation. Every
# substitution is logged, because the useful output of this is not the rescued
# rule - it is finding out which wordings a model reaches for, so the schema
# can be renamed to match rather than translated forever.

_SCOPE_ALIASES = {
    "teachers": "teacher", "staff": "teacher",
    "class": "class_group", "classes": "class_group", "class_groups": "class_group",
    "section": "class_group", "sections": "class_group",
    "grade": "class_group", "grades": "class_group",
    "subjects": "subject",
    "days": "day", "weekday": "day", "day_of_week": "day",
    "periods": "period", "slot": "period", "slots": "period", "period_order": "period",
}

# "week" is the absence of "day", not a dimension. A model reaching for it has
# understood the rule correctly and guessed at the vocabulary, so dropping it
# gives exactly the weekly total that was meant.
_SCOPE_DROP = {"week", "weekly", "term", "year", "school", "overall", "total"}

_SELECTOR_ALIASES = {
    "subject": "subjects", "subject_names": "subjects",
    "not_subject": "not_subjects", "exclude_subjects": "not_subjects",
    "except_subjects": "not_subjects", "other_than": "not_subjects",
    "teacher": "teachers", "teacher_names": "teachers",
    "class_group": "class_groups", "class_group_names": "class_groups",
    "classes": "class_groups", "sections": "class_groups", "grades": "class_groups",
    "day": "days", "days_of_week": "days", "weekdays": "days",
    "period": "period_orders", "periods": "period_orders",
    "period_order": "period_orders", "period_numbers": "period_orders",
}

_RELATION_ALIASES = {
    "at_most": "<=", "max": "<=", "maximum": "<=", "no_more_than": "<=",
    "less_than_or_equal": "<=", "lte": "<=", "<=": "<=", "=<": "<=", "<": "<=",
    "at_least": ">=", "min": ">=", "minimum": ">=", "no_fewer_than": ">=",
    "greater_than_or_equal": ">=", "gte": ">=", ">=": ">=", "=>": ">=", ">": ">=",
    "equal": "==", "equals": "==", "exactly": "==", "eq": "==", "==": "==", "=": "==",
}

_BUCKET_RELATION_ALIASES = {
    "same_day": "same", "same_period": "same", "same_time": "same", "together": "same",
    "different_day": "different", "different_period": "different",
    "differ": "different", "apart": "different", "not_same": "different",
}


def _note(seen: list[str], message: str) -> None:
    seen.append(message)


def _normalise_scope(value, seen: list[str]):
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return value
    out = []
    for item in value:
        name = str(item).strip().lower().replace(" ", "_")
        if name in _SCOPE_DROP:
            _note(seen, f"scope {item!r} dropped (absence of 'day' already means the week)")
            continue
        if name in _SCOPE_ALIASES:
            _note(seen, f"scope {item!r} -> {_SCOPE_ALIASES[name]!r}")
            name = _SCOPE_ALIASES[name]
        if name not in out:
            out.append(name)
    return out


def _normalise_selector(value, seen: list[str]):
    """Rename near-miss selector keys, and drop the nulls a model pads with."""
    if not isinstance(value, dict):
        return {}
    out = {}
    for key, v in value.items():
        if v in (None, [], ""):
            continue
        name = str(key).strip().lower()
        if name in _SELECTOR_ALIASES:
            _note(seen, f"selector {key!r} -> {_SELECTOR_ALIASES[name]!r}")
            name = _SELECTOR_ALIASES[name]
        # A single name sent unwrapped is unambiguous, so wrap it rather than
        # refusing a rule over a pair of brackets.
        if name in ("subjects", "not_subjects", "teachers", "class_groups") and isinstance(v, str):
            v = [v]
        if name in ("days", "period_orders") and isinstance(v, (int, str)):
            v = [v]
        if name == "period_positions" and isinstance(v, str):
            v = [v]
        if name == "period_orders" and isinstance(v, (list, tuple)):
            # Negative indexing: a model sending -1 has read "the last period"
            # and guessed at the notation, which is a near miss rather than a
            # mistake. -1 is the last, -2 the one before it - but only -1 has an
            # unambiguous name here, so anything further is dropped rather than
            # guessed at.
            positive = [x for x in v if not (isinstance(x, int) and x < 0)]
            if any(x == -1 for x in v if isinstance(x, int)):
                _note(seen, "period_orders -1 -> period_positions ['last']")
                out.setdefault("period_positions", []).append("last")
            if len(positive) != len(v):
                dropped = [x for x in v if isinstance(x, int) and x < -1]
                if dropped:
                    _note(seen, f"period_orders {dropped} dropped (no name for them)")
            if not positive:
                continue
            v = positive
        out[name] = v
    return out


def _unmangle(raw: str) -> str:
    """Strip the damage an operator picks up in transit.

    The third evaluation run produced '&lt;=', '<="', '=="' and
    '{"<=":"value"}' as relation values - the model had read each rule
    correctly and could not get the characters through intact. The schema now
    asks for words instead, which removes the cause; this stays for anything
    that still arrives mangled, since a rule lost to an escaped angle bracket
    is the worst possible reason to lose one.
    """
    text = html.unescape(raw).strip()
    # A whole JSON object where a string was expected: take the first key.
    if text.startswith("{"):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict) and parsed:
                text = str(next(iter(parsed)))
        except ValueError:
            pass
    return text.strip().strip('"\'' + "`").strip()


def _normalise_relation(value, seen: list[str], aliases, field_name: str):
    if not isinstance(value, str):
        return value
    raw = value.strip()
    cleaned = _unmangle(raw)
    if cleaned != raw:
        _note(seen, f"{field_name} {raw!r} unmangled to {cleaned!r}")
    name = cleaned.lower().replace(" ", "_").replace("-", "_")
    if name in aliases:
        if aliases[name] != cleaned:
            _note(seen, f"{field_name} {cleaned!r} -> {aliases[name]!r}")
        return aliases[name]
    return cleaned


def _rule_payload(data: dict, seen: list[str] | None = None) -> dict:
    """Map the flat tool input onto the IR's nested shape.

    The tool is flat because a model fills a flat object more reliably than a
    discriminated union, and `bucket_relation` is spelled out rather than
    reusing `relation` so the two can't be confused when a bucket rule and a
    count rule appear in the same conversation.
    """
    seen = seen if seen is not None else []
    form = str(data.get("form") or "").strip().lower()
    payload = {
        "form": form or None,
        "scope": _normalise_scope(data.get("scope"), seen),
        "strength": data.get("strength") or "required",
        "description": data.get("description") or "",
    }
    if form == "count":
        payload.update({
            "selector": _normalise_selector(data.get("selector"), seen),
            "relation": _normalise_relation(data.get("relation"), seen, _RELATION_ALIASES, "relation"),
            "value": data.get("value"),
            "distinct": data.get("distinct"),
            # Normalised through the same aliases as scope, so "days" here and
            # "day" there can't end up naming different things and silently
            # turning an existential rule back into a universal one.
            "exists_over": _normalise_scope(data.get("exists_over"), seen),
        })
        # Naming a dimension as existential while leaving it out of scope says
        # the rule is grouped by it - that is what "at least one day" means. The
        # IR refuses the combination, so repair it rather than lose a rule the
        # model read correctly.
        missing = [d for d in payload["exists_over"] if d not in payload["scope"]]
        if missing:
            _note(seen, f"scope gained {missing} because exists_over named them")
            payload["scope"] = list(payload["scope"]) + missing
    elif form == "run":
        max_consecutive = data.get("max_consecutive")
        block_size = data.get("block_size")
        # block_size=1 is not a block, it is the opposite of one. A model that
        # sends it has read "no double periods" and reached for the wrong
        # field; the IR would refuse it, so say what was meant instead.
        if block_size == 1:
            _note(seen, "block_size 1 -> max_consecutive 1 (a block of one is not a block)")
            block_size, max_consecutive = None, max_consecutive or 1
        blocks = data.get("blocks")
        if blocks is not None and max_consecutive is not None and block_size is not None:
            # Counted blocks already mean "single periods otherwise"; a model
            # that adds max_consecutive=1 is restating that, and the IR would
            # refuse the pair as a contradiction.
            _note(seen, "max_consecutive dropped (counted blocks already allow only singles otherwise)")
            max_consecutive = None
        payload.update({
            "selector": _normalise_selector(data.get("selector"), seen),
            "max_consecutive": max_consecutive,
            "block_size": block_size,
        })
        if blocks is not None:
            payload["blocks"] = blocks
            payload["blocks_relation"] = _normalise_relation(
                data.get("blocks_relation") or "exactly", seen, _RELATION_ALIASES, "blocks_relation")
    elif form == "adjacency":
        min_gap = data.get("min_gap")
        must_precede = bool(data.get("must_precede"))
        if min_gap == 0 and not must_precede:
            # A gap of zero forbids nothing, so nobody means it literally. It
            # comes from reading "A must come before B", which is ordering
            # rather than distance - which the IR now says directly.
            _note(seen, "min_gap 0 -> must_precede (a gap of zero forbids nothing)")
            must_precede, min_gap = True, None
        payload.update({
            "first": _normalise_selector(data.get("first"), seen),
            "second": _normalise_selector(data.get("second"), seen),
            "min_gap": min_gap if min_gap is not None else 1,
            "directional": bool(data.get("directional")),
            "must_follow": bool(data.get("must_follow")),
            "must_precede": must_precede,
            **({"unit": "day"} if str(data.get("unit") or "").lower() == "day" else {}),
        })
    elif form == "bucket":
        payload.update({
            "first": _normalise_selector(data.get("first"), seen),
            "second": _normalise_selector(data.get("second"), seen),
            "dimension": data.get("dimension"),
            "relation": _normalise_relation(
                data.get("bucket_relation"), seen, _BUCKET_RELATION_ALIASES, "bucket_relation"),
        })
    elif form == "balance":
        payload.update({
            "selector": _normalise_selector(data.get("selector"), seen),
            "across": _normalise_scope(data.get("across"), seen),
            "max_spread": data.get("max_spread"),
        })
    elif form == "span":
        payload.update({
            "selector": _normalise_selector(data.get("selector"), seen),
            "max_span": data.get("max_span"),
            "max_idle": data.get("max_idle"),
            "min_idle_gap": data.get("min_idle_gap"),
        })
    elif form == "conditional":
        when = dict(data.get("when") or {})
        when.setdefault("form", "count")
        then = dict(data.get("then") or {})
        payload.update({
            "when": _rule_payload(when, seen),
            "then": _rule_payload(then, seen) if then.get("form") else then,
        })

    return {k: v for k, v in payload.items() if v is not None}


def _clean(payload: dict) -> dict:
    """Kept as the single entry point callers use, now that _rule_payload
    normalises as it goes. Selectors arrive already stripped of the nulls a
    model pads with, so this only has to recurse into a conditional."""
    for key in ("when", "then"):
        if isinstance(payload.get(key), dict):
            payload[key] = _clean(payload[key])
    return payload


def parse_rule_llm(
    text: str,
    teacher_names: list[str],
    subject_names: list[str],
    class_group_labels: list[str],
    periods: list[tuple[int, int, str | None, bool]] | None = None,
    short_forms: dict | None = None,
    clarification: tuple[str, str] | None = None,
) -> IRParse | None:
    """Parse one rule into the IR. Returns None if the LLM path is unavailable.
    `short_forms`: the school's confirmed short forms (services/aliases.py),
    given to the model as reading aids.
    `clarification`: (question, answer) when the admin answered a question
    about this sentence - read together with it, so they never retype the
    rule to give one missing detail.

    An IRError from a well-formed-looking tool call is turned into an Unclear
    rather than being raised: from the admin's side a rule the model built
    wrongly and a rule they stated ambiguously look the same, and both want the
    same response - say what went wrong and ask.
    """
    if not settings.anthropic_api_key:
        return None

    try:
        import anthropic
    except ImportError:
        logger.warning("anthropic package not installed; IR parsing unavailable")
        return None

    try:
        # The SDK retries with exponential backoff and honours Retry-After. One
        # above the default of 2, not three above: a retry re-sends the whole
        # ~3,000-token prompt, so a high budget turns one rate-limited call into
        # six calls' worth of tokens and pushes the next batch over the same
        # limit - the retries feeding the thing they are retrying against. Five
        # was set to be safe and burned through a prepaid balance instead.
        client = anthropic.Anthropic(api_key=settings.anthropic_api_key, max_retries=3)
        system = _system_prompt(teacher_names, subject_names, class_group_labels, periods)
        system_blocks = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
        context = _sentence_context(text, teacher_names, subject_names, class_group_labels, short_forms, periods)
        if context:
            # After the breakpoint: varies per sentence, so it must not be part
            # of the cached prefix.
            system_blocks.append({"type": "text", "text": context})
        messages = [{"role": "user", "content": _with_answer(text, clarification)}]
        response = client.messages.create(
            model=settings.llm_model,
            max_tokens=1500,
            # The same sentence should give the same rule every time. At the
            # default temperature two eval runs of unchanged code read
            # "No PE right after lunch" correctly once and wrongly once.
            temperature=0,
            # Cached, because every call in a sitting sends the same ~8,900
            # tokens of tool schemas and worked examples and only the one
            # sentence at the end differs. Reads cost a tenth of the write.
            #
            # The breakpoint goes on the last system block and covers the tools
            # too: the prompt renders tools -> system -> messages, so a marker
            # here caches everything before it. That ordering is the whole
            # reason this is worth doing - the two tool schemas are about as
            # large as the system prompt, and measuring the system prompt alone
            # put the prefix under Haiku 4.5's 4,096-token minimum and led to
            # the wrong conclusion that caching could not apply.
            system=system_blocks,
            tools=[_RULE_TOOL, _UNCLEAR_TOOL],
            # "any" rather than a named tool: the model must be able to choose
            # report_unclear, which is the whole point of offering it.
            tool_choice={"type": "any"},
            messages=messages,
        )
        block = next(b for b in response.content if b.type == "tool_use")
        usage = _usage(response)
    except Exception:
        logger.exception("IR constraint parsing failed")
        return None

    # The deterministic checks read the answer as part of the sentence: "only
    # Mondays" given as an answer is as much an "only" as one typed.
    read_text = f"{text} {clarification[1]}" if clarification else text
    result = _read_block(block, read_text, usage)
    if result.invalid is None:
        return _in_school_terms(_sanity(result, read_text, periods), periods)

    # The rule was refused. Most often the model read the sentence right and
    # built it wrong - "a double once a week" sent as "always doubles" plus
    # "never doubles" - so it gets one chance to see why and either fix it or
    # say plainly what it can't express. One retry, not a loop: the second
    # call reuses the cached prompt, and a model that fails twice is not
    # going to converge on a third.
    try:
        retry = client.messages.create(
            model=settings.llm_model,
            max_tokens=1500,
            # The same sentence should give the same rule every time. At the
            # default temperature two eval runs of unchanged code read
            # "No PE right after lunch" correctly once and wrongly once.
            temperature=0,
            system=system_blocks,
            tools=[_RULE_TOOL, _UNCLEAR_TOOL],
            tool_choice={"type": "any"},
            messages=[
                *messages,
                {"role": "assistant", "content": response.content},
                {"role": "user", "content": [{
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "is_error": True,
                    "content": (
                        f"That rule was refused: {result.invalid}. Send a corrected "
                        "rule that says what the sentence means, or call "
                        "report_unclear with reason not_supported and explain, in "
                        "words the school would use, which part can't be expressed."
                    ),
                }]},
            ],
        )
        retry_block = next(b for b in retry.content if b.type == "tool_use")
    except Exception:
        logger.exception("IR constraint parsing retry failed")
        return result
    retry_usage = _usage(retry)
    combined = tuple(a + b for a, b in zip(usage, retry_usage))
    second = _read_block(retry_block, read_text, combined)
    if second.invalid is not None:
        logger.warning("model produced an invalid IR rule twice for %r: %s", text, second.invalid)
    return _in_school_terms(_sanity(second, read_text, periods), periods)


def _with_answer(text: str, clarification: tuple[str, str] | None) -> str:
    """The sentence, and the admin's answer to the question asked about it."""
    if not clarification:
        return text
    question, answer = clarification
    return (
        f"{text}\n\n"
        f"(The admin was asked: \"{question.strip()}\" They answered: \"{answer.strip()}\". "
        "Read the rule with that answer. Do not ask the same question again.)"
    )


def _in_school_terms(result: "IRParse", periods) -> "IRParse":
    """Say the rule against this school's own week, so a ban on most of the
    day reads as what it allows - "only in periods 6 and 7"."""
    if result.rule is None or not periods:
        return result
    from dataclasses import replace as _replace
    numbers, _ = _lesson_layout(periods)
    days = sorted({p[0] for p in periods})
    return _replace(result, sentence=render(result.rule, (numbers, days)))


def _usage(response) -> tuple[int, int, int, int]:
    return (
        response.usage.input_tokens,
        response.usage.output_tokens,
        getattr(response.usage, "cache_read_input_tokens", 0) or 0,
        getattr(response.usage, "cache_creation_input_tokens", 0) or 0,
    )


_PREFERENCE_MARKERS = re.compile(
    r"\btry\b|\btrying\b|if (?:at all )?possible|where possible|when(?:ever)? possible|\bideally\b|\bprefer"
    r"|would (?:be )?(?:like|nice|good|better)|\bpreferabl|as much as poss|\bif poss|\bavoid\b|\bwhere it can\b"
    r"|\bbetter if\b|\bnice if\b|\brather\b|\bpreferably\b|\bif you can\b"
    r"|as far as poss|wherever poss|unless (?:it(?:'s| is) )?(?:absolutely |really )?(?:necessary|needed|unavoidable)",
    re.IGNORECASE,
)
_DAY_WORDS = [
    (0, r"mon(?:day)?s?"), (1, r"tue(?:s|sday)?s?"), (2, r"wed(?:nesday)?s?"), (3, r"thu(?:r|rs|rsday)?s?"),
    (4, r"fri(?:day)?s?"), (5, r"sat(?:urday)?s?"), (6, r"sun(?:day)?s?"),
]


def _days_named(text: str) -> set[int]:
    """Weekdays a sentence names, ranges included ("Monday to Thursday")."""
    low = text.lower()
    found = {d for d, pat in _DAY_WORDS if re.search(rf"\b{pat}\b", low)}
    day_alt = "|".join(f"(?:{pat})" for _, pat in _DAY_WORDS)
    for m in re.finditer(rf"\b({day_alt})\b\s*(?:to|-|–|till|until|through|thru)\s*\b({day_alt})\b", low):
        ends = [next(d for d, pat in _DAY_WORDS if re.fullmatch(pat, g)) for g in m.groups()]
        found |= set(range(min(ends), max(ends) + 1))
    return found


def _lesson_layout(periods) -> tuple[list[int], list[int]]:
    """(every lesson number, lesson numbers after lunch) for the school's week.
    Lessons are numbered within each day, breaks between numbers - the same
    numbering the prompt and the solver use. "After lunch" is the lessons after
    a break labelled lunch; empty if the school has none."""
    from app.services.llm_constraint_parser import _kind
    by_day: dict = {}
    for day, order, label, kind in periods or []:
        by_day.setdefault(day, []).append((order, label or "", _kind(kind)))
    numbers, after_lunch = set(), set()
    for slots in by_day.values():
        n, seen_lunch = 0, False
        for _order, label, kind in sorted(slots):
            if kind == "lesson":
                n += 1
                numbers.add(n)
                if seen_lunch:
                    after_lunch.add(n)
            elif "lunch" in label.lower():
                seen_lunch = True
    return sorted(numbers), sorted(after_lunch)


_ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8}


def _periods_named(text: str) -> set[int]:
    """Lesson numbers a sentence names: "the first 3 periods", "periods 3 to 6",
    "P1-P4", "1st and 2nd period"."""
    low = text.lower()
    out: set[int] = set()
    m = re.search(r"first\s+(\d+|two|three|four|five|six)\s+periods?", low)
    if m:
        n = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6}.get(m.group(1)) or int(m.group(1))
        out |= set(range(1, n + 1))
    for a, b in re.findall(r"(?:periods?|p)\s*(\d+)\s*(?:to|-|–|till|through)\s*(?:p(?:eriod)?\s*)?(\d+)", low):
        out |= set(range(int(a), int(b) + 1))
    # "periods 6 and 7", "periods 2, 3 and 5", "period 6 or 7"
    for listed in re.findall(r"\bperiods?\s+((?:\d{1,2}\s*(?:,|and|&|or)\s*)+\d{1,2})\b", low):
        out |= {int(n) for n in re.findall(r"\d{1,2}", listed)}
    if not out:
        for n in re.findall(r"\b(\d)(?:st|nd|rd|th)\b(?=[^.]*\bperiod)", low):
            out.add(int(n))
        for n in re.findall(r"\b(?:period|p)\s*(\d{1,2})\b", low):
            out.add(int(n))
    return out


# Words that make a list of days or periods the ALLOWED ones.
_ONLY_WORDS = re.compile(r"\bonly\b|\bsirf\b|\bbas\b|\bexclusively\b|\brestricted to\b|\bjust on\b|\blimited to\b",
                         re.IGNORECASE)
# ...unless the sentence is about being away or free on them, where the named
# days are the banned ones ("free on Mon and Tue only", "off only on Fridays").
_AWAY_WORDS = re.compile(r"\bfree\b|\boff\b|\bleave\b|\babsent\b|\bunavailable\b|\bnot (?:available|there|come)"
                         r"|\bcan'?t\b|\bcannot\b|\bno classes\b|\bholiday\b|\bnahi\b", re.IGNORECASE)
# A sentence that says who teaches something on given days, with no negative
# in it ("In IV A, Subha teaches C.T on Monday, Tuesday and Friday"): the named
# days are the ALLOWED ones, exactly as with "only".
_GIVES_WORDS = re.compile(r"\bteach(?:es|ing)?\b|\btakes?\b|\bhandles?\b|\bcomes?\b|\bgets?\b", re.IGNORECASE)
_NEGATIVE_WORDS = re.compile(r"\bno\b|\bnot\b|n'?t\b|\bnever\b|\bavoid|\bwithout\b|\bexcept\b|\bother than\b"
                             r"|\bapart from\b|\bbesides\b|\bnahi\b|\bmat\b|\bbut\b", re.IGNORECASE)
_DISTINCT_CLASS_WORDS = re.compile(r"different|diff\b|distinct|separate|\bsections?\b|\bvarious\b", re.IGNORECASE)


def _sanity(result: "IRParse", text: str, periods) -> "IRParse":
    """Deterministic fixes for two misreadings the model keeps making, applied
    after parsing so they can't be argued away by an example that didn't make
    it into the prompt. Both were seen in behaviour eval runs.

    1. Strictness. "9A should have physics on wednesday" came back as a "try
       to" rule. A rule is required unless the sentence softens it; balance and
       span rules are evening-out habits and are left as the model set them.
    2. "Only". "Mary maam comes only on Mon Wed Fri" came back banning Wed and
       Fri - the days she DOES come. When a sentence says "only", names days,
       and the rule bans some of those same days, the ban is flipped to the days
       not named. The same goes for a sentence that just says who teaches
       something on given days: "Subha teaches C.T on Mon, Tue and Fri" came
       back banning Wed, Thu and Fri.
    """
    from dataclasses import replace as _replace
    from app.services.constraint_ir import Balance, Count, Span

    rule = result.rule
    if rule is None:
        return result
    changed = False

    if rule.strength != "required" and not _PREFERENCE_MARKERS.search(text) \
            and not isinstance(rule.form, (Balance, Span)):
        rule = _replace(rule, strength="required")
        changed = True
    # The other way: "as far as possible", "unless necessary", "if possible"
    # say the rule may give way, so it isn't a requirement. ("avoid" and
    # "rather" are left as the model read them - they can be either.)
    elif rule.strength == "required" and _SOFTENERS.search(text):
        rule = _replace(rule, strength="strong_preference")
        changed = True

    form = rule.form
    allowed_days_named = _ONLY_WORDS.search(text) or (
        _GIVES_WORDS.search(text) and not _NEGATIVE_WORDS.search(text)
        and isinstance(form, Count) and not form.selector.period_orders and not form.selector.period_positions)
    if isinstance(form, Count) and form.selector.days and form.relation in ("==", "<=") and form.value == 0 \
            and allowed_days_named and not _AWAY_WORDS.search(text):
        named = _days_named(text)
        banned = set(form.selector.days)
        if named and banned & named:
            school_days = sorted({p[0] for p in (periods or [])}) or [0, 1, 2, 3, 4, 5]
            flipped = [d for d in school_days if d not in named]
            if flipped and set(flipped) != banned:
                logger.info("flipped an 'only' ban for %r: %s -> %s", text, sorted(banned), flipped)
                rule = _replace(rule, form=_replace(form, selector=_replace(form.selector, days=tuple(flipped))))
                changed = True

    numbers, after_lunch = _lesson_layout(periods)
    form = rule.form
    if isinstance(form, Count):
        sel = form.selector

        # 3a. "only in periods 6 and 7" read as a ban with the periods left
        #    out altogether - a ban on every lesson of that teacher or subject.
        #    "Only" names the allowed periods, so the ban is on the others.
        is_ban = form.relation in ("==", "<=") and form.value == 0
        if is_ban and not sel.period_orders and not sel.period_positions and numbers:
            named = _periods_named(text)
            if named and named < set(numbers):
                if _ONLY_WORDS.search(text) and not _AWAY_WORDS.search(text):
                    others = tuple(n for n in numbers if n not in named)
                    form = _replace(form, selector=_replace(sel, period_orders=others))
                    rule = _replace(rule, form=form)
                    sel = form.selector
                    changed = True
                elif not sel.days:
                    # Periods named but none kept: as read it bans them everywhere.
                    who = _who(sel)
                    where = _period_words(sorted(named))
                    return IRParse(usage=result.usage, unclear=Unclear(
                        reason="ambiguous",
                        explanation=f"The rule names {where}, but it doesn't say if {who} should be "
                                    f"kept to {'that period' if len(named) == 1 else 'those periods'} "
                                    "or kept out of them.",
                        question=f"Should {who} be only in {where}, or never in {where}?",
                        readings=[f"{_cap(who)} only in {where}", f"{_cap(who)} never in {where}"],
                    ))

        # 3. "only in periods 1 to 3" read as "at least one in periods 1 to 3",
        #    or as a ban on 1 to 3: it bans every other period.
        if _ONLY_WORDS.search(text) and sel.period_orders and numbers:
            named = _periods_named(text)
            given = set(sel.period_orders)
            if named and given == named and named < set(numbers):
                others = tuple(n for n in numbers if n not in named)
                # Only the "at least one in them" reading is fixed. A ban on the
                # named periods can be exactly what was meant ("Coach Biju will
                # be free during period 1 and 2 only"), and flipping it was
                # wrong in the paraphrase run.
                if form.relation == ">=":
                    form = _replace(form, selector=_replace(sel, period_orders=others), relation="==", value=0,
                                    scope=tuple(d for d in form.scope if d != "day"), distinct=None)
                    changed = True

        # 4. "after lunch" means every period after it, not just the first,
        #    unless the sentence says right / just / immediately after.
        sel = form.selector
        if after_lunch and sel.period_orders and len(sel.period_orders) == 1 \
                and sel.period_orders[0] == after_lunch[0] and len(after_lunch) > 1 \
                and re.search(r"after\s+(?:the\s+)?lunch|afternoon|post[\s-]*lunch|lunch\s+ke\s+ba+d", text, re.IGNORECASE) \
                and not re.search(r"(?:right|just|immediately|straight|directly)\s+after", text, re.IGNORECASE):
            form = _replace(form, selector=_replace(sel, period_orders=tuple(after_lunch)))
            changed = True

        # 5. "classes" counted as different sections without the sentence
        #    saying so ("nobody should teach more than 4 classes in a day").
        if form.distinct == "class_group" and not _DISTINCT_CLASS_WORDS.search(text):
            form = _replace(form, distinct=None)
            changed = True

        if form is not rule.form:
            rule = _replace(rule, form=form)

        # 6. "free during period 1 and 2 only": the named periods are the ones
        #    the teacher must NOT teach. Read backwards in the rewrite run, as
        #    a ban on everything else.
        f = rule.form
        if isinstance(f, Count) and _AWAY_WORDS.search(text) and f.relation in ("==", "<=") and f.value == 0 \
                and f.selector.period_orders and numbers:
            named = _periods_named(text)
            if named and named < set(numbers) and set(f.selector.period_orders) == set(numbers) - named:
                rule = _replace(rule, form=_replace(f, selector=_replace(f.selector, period_orders=tuple(sorted(named)))))
                changed = True

        # 7. A ban on every period of the day is never meant - it makes the
        #    subject or teacher impossible to timetable. Seen when a long message
        #    listed the periods NOT allowed alongside the one that was ("Not
        #    period 5, not period 7, just period 6"). Ask instead.
        f = rule.form
        if isinstance(f, Count) and f.relation in ("==", "<=") and f.value == 0 and numbers \
                and f.selector.period_orders and set(f.selector.period_orders) >= set(numbers) \
                and not f.selector.days:
            who = _who(f.selector)
            return IRParse(usage=result.usage, unclear=Unclear(
                reason="ambiguous",
                explanation=f"As we read it, {who} would be kept out of every period of the day, so "
                            f"{who} could never be timetabled.",
                question=f"Which periods should {who} be allowed in?",
            ))

    # 8. "no more than one English period in a single day" read as "no two
    #    back to back". The sentence counts a day; a run rule doesn't.
    from app.services.constraint_ir import Adjacency, Run
    f = rule.form
    m = _PER_DAY_CAP.search(text)
    if isinstance(f, Run) and f.max_consecutive and not f.block_size and m \
            and not re.search(r"in a row|back[\s-]*to[\s-]*back|consecutive|continuous|straight|together", text, re.IGNORECASE):
        n = _NUMBER_WORDS.get(m.group(1).lower()) or (int(m.group(1)) if m.group(1).isdigit() else None)
        if n == f.max_consecutive:
            scope = tuple(dict.fromkeys([*(d for d in f.scope if d != "subject"), "day"]))
            rule = _replace(rule, form=Count(scope=scope, selector=f.selector, relation="<=", value=n))
            changed = True

    # 8b. "no class should have the same subject twice in one day" read as
    #     "at most 1 DIFFERENT subject a day" - a day of one subject. A cap of
    #     a couple of different subjects a day is never meant; the sentence
    #     counts periods of each subject.
    f = rule.form
    if isinstance(f, Count) and f.distinct == "subject" and "day" in f.scope and f.value <= 2 \
            and f.relation in ("<=", "==") and _SAME_SUBJECT.search(text):
        scope = tuple(dict.fromkeys([*f.scope, "subject"]))
        rule = _replace(rule, form=_replace(f, scope=scope, distinct=None, relation="<="))
        changed = True

    # 9. "English ko Hindi ke turant baad mat karna" / "English must not come
    #    right after Hindi" read as REQUIRING it to follow. A negation before
    #    the "after" makes it a ban.
    f = rule.form
    if isinstance(f, Adjacency) and f.must_follow:
        after = re.search(r"\bafter\b|\bbaad\b|\bfollow", text, re.IGNORECASE)
        neg = re.search(r"\bnot\b|\bnever\b|n't\b|\bmat\b|\bnahi\b|\bnahin\b|\bna\b|\bavoid", text, re.IGNORECASE)
        neg_after = re.search(r"\bmat\b|\bnahi\b|\bnahin\b", text[after.end():], re.IGNORECASE) if after else None
        if after and ((neg and neg.start() < after.start()) or neg_after):
            rule = _replace(rule, form=_replace(f, must_follow=False, directional=True, min_gap=1))
            changed = True

    if not changed:
        return result
    return IRParse(rule=rule, sentence=render(rule), usage=result.usage, adjusted=True)


def _who(sel) -> str:
    """What a rule is about, in the school's names: "Mrs. Rao", "PE for Grade 8"."""
    from app.services.constraint_ir_english import _join
    parts = []
    if sel.subjects:
        parts.append(_join(sel.subjects, "or"))
    if sel.teachers:
        parts.append(("with " if parts else "") + _join(sel.teachers, "or"))
    if sel.class_groups:
        parts.append(("for " if parts else "") + _join(sel.class_groups, "or"))
    return " ".join(parts) or "these lessons"


def _period_words(numbers: list[int]) -> str:
    from app.services.constraint_ir_english import _join
    return f"period {numbers[0]}" if len(numbers) == 1 else f"periods {_join(numbers, 'and')}"


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


_SOFTENERS = re.compile(
    r"as far as poss|as much as poss|wherever poss|where(?:ver)? possible|if (?:at all )?poss|when(?:ever)? possible"
    r"|unless (?:it(?:'s| is) )?(?:absolutely |really )?(?:necessary|needed|unavoidable)|\bideally\b|\bpreferabl"
    r"|\btry\b|\btrying\b|if you can",
    re.IGNORECASE)
_SAME_SUBJECT = re.compile(
    r"same subject|\btwice\b|more than once|\brepeat|\bdouble|two periods of|2 periods of|\bsubject\b.{0,30}\bagain\b",
    re.IGNORECASE)
_NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "once": 1, "twice": 2, "ek": 1, "do": 2}
_PER_DAY_CAP = re.compile(
    r"(?:more than|max(?:imum)?(?: of)?|at most|not more than|upto|up to)\s+(\w+)\s+[\w ]{0,30}?"
    r"(?:in a (?:single )?day|per day|a day|each day|in one day|on any (?:given )?day|daily)",
    re.IGNORECASE)


def _read_block(block, text: str, usage) -> "IRParse":
    """Turn one tool call into an IRParse - a rule, an unclear, or invalid."""
    if block.name == "report_unclear":
        data = block.input
        return IRParse(usage=usage, unclear=Unclear(
            reason=data.get("reason", "ambiguous"),
            explanation=data.get("explanation") or "This rule needs clarifying.",
            question=data.get("question"),
            readings=[str(r) for r in (data.get("readings") or []) if str(r).strip()],
            unknown_names=[str(n) for n in (data.get("unknown_names") or []) if str(n).strip()],
        ))

    seen: list[str] = []
    try:
        payload = _clean(_rule_payload(block.input, seen))
        # "the same subject twice in a row" sent as a run over everything: the
        # sentence says per subject, so group by subject rather than spend a
        # second call learning that from the validator.
        if payload.get("form") == "run" and not payload.get("selector") \
                and not {"subject", "teacher"} & set(payload.get("scope") or []) \
                and re.search(r"\b(?:same|any|each|every|a)\s+subject", text, re.IGNORECASE):
            payload["scope"] = list(payload.get("scope") or []) + ["subject"]
            seen.append("run over 'the same subject' -> scope gained subject")
        rule = rule_from_dict(payload)
        if seen:
            # The point of logging these is not the rescued rule - it is
            # finding out which wordings the model reaches for, so the schema
            # can be renamed to match rather than translated forever.
            logger.info("normalised model output for %r: %s", text, "; ".join(seen))
    except IRError as exc:
        # Logged at warning, not info: this is the model answering and the
        # schema failing to accept it, which is a defect on our side and should
        # be visible without turning logging up.
        logger.warning("model produced an invalid IR rule for %r: %s", text, exc)
        return IRParse(invalid=str(exc), usage=usage)

    return IRParse(rule=rule, sentence=render(rule), usage=usage)
