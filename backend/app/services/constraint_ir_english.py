"""
Render an IR rule back into a sentence a school admin can check.

This is the echo-back. Once rules go through the IR, the parser almost always
produces *something* well-formed - the "doesn't fit any type" escape hatch that
used to make a misreading visible is gone. A model that misreads "Arjun only
comes on Monday" as an availability rule *for* Monday emits a perfectly valid
rule, and the solver enforces it faithfully, and the timetable is wrong with no
error anywhere. The only party who can catch that is the person who wrote the
sentence, and they can only catch it if they are shown what was understood.

So this module is not a debugging aid. It is the safety mechanism, and the
sentences it produces are read by people who will not be reading the JSON.

Principles, in the order they win:

  1. Unambiguous. Two different rules must never render the same way. If a
     phrasing reads well but blurs a distinction, the distinction wins.
  2. Complete. Every field that changes the meaning appears in the sentence. A
     scope or a filter left out of the English is a misreading the admin cannot
     see.
  3. Natural. Only after the first two - and the fallback for an odd
     combination is stilted English, never a silently dropped clause.

Wording here is meant to be reviewed and revised by someone who knows how their
schools actually talk; the structure is the part that should stay.
"""
from __future__ import annotations

from .constraint_ir import (
    DAY_NAMES,
    Adjacency,
    Balance,
    Bucket,
    Conditional,
    Count,
    Form,
    Rule,
    Run,
    Selector,
    Span,
)

# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _join(items, conjunction: str = "and") -> str:
    """Oxford-comma-free list: "a", "a and b", "a, b and c"."""
    items = [str(i) for i in items]
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    return f"{', '.join(items[:-1])} {conjunction} {items[-1]}"


def _days(days) -> str:
    return _join([DAY_NAMES[d] if 0 <= d < len(DAY_NAMES) else f"day {d}" for d in days], "or")


def _periods(orders) -> str:
    if len(orders) == 1:
        return f"period {orders[0]}"
    return f"periods {_join(orders, 'or')}"


def _plural(n: int, singular: str, plural: str | None = None) -> str:
    return singular if n == 1 else (plural or f"{singular}s")


# ---------------------------------------------------------------------------
# Selectors
# ---------------------------------------------------------------------------


def _lesson_noun(sel: Selector) -> str:
    """What is being counted - "Maths periods", "periods", "PE or Art periods".

    Deliberately says "periods" rather than "lessons" throughout: a timetable
    is discussed in periods, and mixing the two words would make two renderings
    of the same rule look like different rules.
    """
    if sel.subjects:
        return f"{_join(sel.subjects, 'or')} periods"
    if sel.not_subjects:
        return f"periods other than {_join(sel.not_subjects, 'or')}"
    return "periods"


def _whose(sel: Selector, skip: frozenset[str] = frozenset()) -> str:
    """The possessive part - "Mrs. Rao's", "Grade 8's", or both."""
    parts = []
    if sel.teachers and "teachers" not in skip:
        parts.append(_join([f"{t}'s" for t in sel.teachers], "or"))
    if sel.class_groups and "class_groups" not in skip:
        # Attributive, not possessive: "at least 1 Grade 12 period" rather than
        # "at least 1 Grade 12's period", which a count makes unreadable.
        parts.append(_join(sel.class_groups, "or"))
    return " ".join(parts)


def _when(sel: Selector) -> str:
    """The time filter - "in period 1 on Tuesday"."""
    parts = []
    if sel.period_orders:
        parts.append(f"in {_periods(sel.period_orders)}")
    if sel.period_positions:
        # "of the day" rather than "of the week": these resolve per day, so on
        # a short Saturday it is that day's last period, not the week's.
        which = _join([f"the {p} period of the day" for p in sel.period_positions], "or")
        parts.append(f"in {which}")
    if sel.days:
        parts.append(f"on {_days(sel.days)}")
    return " ".join(parts)


def _describe_lessons(sel: Selector, skip: frozenset[str] = frozenset()) -> str:
    """A full noun phrase for the lessons a selector picks out.

    `skip` names selector fields the sentence has already used elsewhere - the
    scope subject consumes "teachers" or "class_groups" when it groups by them,
    and repeating those gives "For Grade 11, Grade 11's Biology periods".
    Anything not skipped must appear, because a filter missing from the English
    is a misreading the admin cannot see.
    """
    whose = _whose(sel, skip)
    noun = _lesson_noun(sel)
    when = _when(sel)
    phrase = f"{whose} {noun}".strip() if whose else noun
    return f"{phrase} {when}".strip() if when else phrase


# ---------------------------------------------------------------------------
# Scope
# ---------------------------------------------------------------------------


def _scope_subject(scope: tuple[str, ...], sel: Selector) -> tuple[str, frozenset[str]]:
    """The grammatical subject of the sentence, and which selector fields it used.

    When the scope groups by teacher or class group, that is what the sentence
    is about. When it doesn't, the selector names who - and if neither does,
    the rule is about the school as a whole.

    The second return value is what the caller must NOT repeat: naming Grade 11
    as the subject and again as a possessive reads as two different things.
    Anything not in that set still has to appear somewhere in the sentence.
    """
    parts: list[str] = []
    used: set[str] = set()
    if "teacher" in scope:
        parts.append(_join(sel.teachers, "or") if sel.teachers else "every teacher")
        used.add("teachers")
    if "class_group" in scope:
        parts.append(_join(sel.class_groups, "or") if sel.class_groups else "every class")
        used.add("class_groups")
    if "subject" in scope:
        parts.append("each subject")
    if parts:
        return _join(parts), frozenset(used)
    # No grouping by who: the selector's own names carry it.
    if sel.teachers:
        return _join(sel.teachers, "or"), frozenset({"teachers"})
    if sel.class_groups:
        return _join(sel.class_groups, "or"), frozenset({"class_groups"})
    return "the school", frozenset()


def _scope_time(scope: tuple[str, ...], sel: Selector) -> str:
    """The time framing a scope implies.

    Suppressed when the selector already names days, so "Mrs. Rao has no
    periods on Saturday" doesn't become "...in the week on Saturday".
    """
    # Named days say when; named periods don't say whether the count is per
    # day or per week, so "on any day" stays: "at most 4 periods in periods 1
    # to 5" with the day left out reads as a weekly total.
    if sel.days:
        return ""
    if "period" in scope:
        return "in every period"
    if "day" in scope:
        return "on any day"
    if sel.period_orders or sel.period_positions:
        return ""
    if "period" in scope:
        return "in every period"
    if "day" in scope:
        return "on any day"
    return "in the week"


# ---------------------------------------------------------------------------
# Forms
# ---------------------------------------------------------------------------


def _amount(relation: str, value: int, noun: str) -> str:
    """"no periods", "at most 6 periods", "at least 1 Maths period"."""
    if relation in ("==", "<=") and value == 0:
        return f"no {noun}"
    singular = noun.endswith("s") and value == 1
    shown = noun[:-1] if singular else noun
    if relation == "<=":
        return f"at most {value} {shown}"
    if relation == ">=":
        return f"at least {value} {shown}"
    return f"exactly {value} {shown}"


# What one group of an existentially-quantified dimension is called.
_EXISTS_NOUN = {"day": "day", "period": "period", "class_group": "class",
                "teacher": "teacher", "subject": "subject"}


def _render_ban(form: Count, layout: tuple | None) -> str | None:
    """A rule that some lessons never happen, said the way a school says it.

    "Grade 12 has at most 0 Bhagya's Biology periods in periods 1, 2, 3, 4, 5,
    8 or 9" is complete and correct, and nobody can check it at a glance. A ban
    reads as what it allows when it rules out most of the day or week - "only
    in periods 6 and 7" - and as a plain "no ..." otherwise.

    A ban is the same whatever it is grouped by (none in every class is none
    at all), so the scope adds nothing here and is left out. `layout` is
    (lesson numbers, school days); without it there is no "only" reading.
    Returns None for anything that isn't a plain ban.
    """
    sel = form.selector
    if form.distinct or form.exists_over or form.value != 0 or form.relation not in ("==", "<="):
        return None
    numbers, school_days = layout or (None, None)

    only = None
    if sel.period_orders and numbers and not sel.period_positions and set(sel.period_orders) <= set(numbers):
        allowed = [n for n in numbers if n not in sel.period_orders]
        if allowed and len(allowed) < len(sel.period_orders):
            where = f"period {allowed[0]}" if len(allowed) == 1 else f"periods {_join(allowed, 'and')}"
            only = f"only in {where}" + (f" on {_days(sel.days)}" if sel.days else "")
    elif sel.days and school_days and not sel.period_orders and not sel.period_positions \
            and set(sel.days) <= set(school_days):
        allowed_days = [d for d in school_days if d not in sel.days]
        if allowed_days and len(allowed_days) < len(sel.days):
            only = "only on " + _join([DAY_NAMES[d] for d in allowed_days], "and")

    what = None
    if sel.subjects:
        what = _join(sel.subjects, "or")
    elif sel.not_subjects:
        what = f"lessons other than {_join(sel.not_subjects, 'or')}"
    classes = _join(sel.class_groups, "or") if sel.class_groups else None
    teachers = _join(sel.teachers, "or") if sel.teachers else None
    when = _when(sel)

    if what:
        thing = what + (f" for {classes}" if classes else "") + (f" with {teachers}" if teachers else "")
        if only:
            return f"{thing} {only}"
        return f"no {thing} {when}".strip() if when else f"no {thing} at all"
    if teachers:
        if only:
            return f"{teachers} teaches " + (f"{classes} " if classes else "") + only
        tail = (f" with {classes}" if classes else "") + (f" {when}" if when else " at all")
        return f"{teachers} has no lessons{tail}"
    if classes:
        if only:
            return f"{classes} has lessons {only}"
        return f"{classes} has no lessons " + (when or "at all")
    if only:
        return f"lessons {only}"
    return f"no lessons {when}".strip() if when else None


def _render_count(form: Count, suppress_time: bool = False, layout: tuple | None = None,
                  as_ban: bool = True) -> str:
    if as_ban and not suppress_time:
        ban = _render_ban(form, layout)
        if ban:
            return ban
    sel = form.selector
    special = _render_count_plainly(form, suppress_time)
    if special:
        return special
    subject, used = _scope_subject(form.scope, sel)
    time = "" if suppress_time else _scope_time(form.scope, sel)
    if form.exists_over:
        # An existential dimension replaces its own time phrase rather than
        # being added to it: "on at least one day ... on any day" says two
        # opposite things in one sentence.
        which = _join([_EXISTS_NOUN.get(d, d) for d in form.exists_over], "and")
        if ("day" in form.exists_over and time == "on any day") or \
           ("period" in form.exists_over and time == "in every period"):
            time = f"on at least one {which}"
        else:
            time = f"{time} on at least one {which}".strip()

    if form.distinct:
        unit = {"subject": "different subjects", "teacher": "different teachers",
                "class_group": "different classes", "day": "different days",
                "period_order": "different period numbers"}[form.distinct]
        amount = _amount(form.relation, form.value, unit)
        # "different subjects" already reads as a count, so the lesson noun is
        # dropped - but any filter narrowing *which* lessons are counted still
        # has to be said.
        # The lessons being counted over have to appear. Without them, "at most
        # 1 different teacher for Grade 9 Science" renders as "Grade 9 has at
        # most 1 different teacher" - a far wider rule, and one a reader would
        # rightly reject. Same class of bug as a scope swallowing a class group.
        narrowed = _whose(sel, used) or sel.subjects or sel.not_subjects or _when(sel)
        narrowing = " ".join(p for p in (_whose(sel, used), _lesson_noun(sel), _when(sel)) if p)
        # "has at most 3 different days" reads as an inventory of days rather
        # than a working pattern, which is the opposite of what it constrains.
        verb = {"day": "has lessons on", "period_order": "uses"}.get(form.distinct, "has")
        sentence = (f"{subject} {verb} {amount} across its {narrowing}" if narrowed
                    else f"{subject} {verb} {amount}")
    else:
        whose = _whose(sel, used)
        noun = _lesson_noun(sel)
        noun = f"{whose} {noun}" if whose else noun
        amount = _amount(form.relation, form.value, noun)
        when = _when(sel)
        tail = f" {when}" if when else ""
        sentence = f"{subject} has {amount}{tail}"

    if time:
        sentence = f"{sentence} {time}"

    # "Every class has no PE periods" is grammatical and horrible. The negative
    # belongs on the subject when the subject is a universal.
    for universal in ("every class", "every teacher"):
        if sentence.startswith(f"{universal} has no ") and not form.exists_over:
            rest = sentence[len(f"{universal} has no "):]
            sentence = f"no {universal[len('every ')::]} has {rest}"
            break
    return sentence


def _render_count_plainly(form: Count, suppress_time: bool) -> str | None:
    """Counts that read badly said the general way, said the way a school
    says them. Each keeps every part of the rule; None for anything else."""
    sel = form.selector
    noun = _lesson_noun(sel)

    # "Every teacher has at least one day with no periods" - not "no teacher
    # has periods on at least one day", which says the opposite.
    if form.exists_over and not form.distinct and len(form.exists_over) == 1:
        which = _EXISTS_NOUN.get(form.exists_over[0], form.exists_over[0])
        rest = tuple(d for d in form.scope if d not in form.exists_over)
        subject, used = _scope_subject(rest, sel)
        whose = _whose(sel, used)
        amount = _amount(form.relation, form.value, f"{whose} {noun}".strip() if whose else noun)
        among = f" ({_days(sel.days)})" if sel.days and which == "day" else ""
        when = _when(Selector(period_orders=sel.period_orders, period_positions=sel.period_positions))
        return f"{subject} has at least one {which}{among} with {amount}" + (f" {when}" if when else "")

    if form.distinct or form.exists_over:
        # "Grade 9's Science periods are all taught by one teacher".
        if form.distinct == "teacher" and form.relation in ("<=", "==") and form.value == 1 \
                and "teacher" not in form.scope:
            if form.scope:
                subject, used = _scope_subject(form.scope, sel)
                return f"for {subject}, all {_describe_lessons(sel, used)} are taught by one teacher"
            return f"all {_describe_lessons(sel)} are taught by one teacher"
        return None

    # "Every class has a lesson in every period" - no free periods.
    if "period" in form.scope and sel.is_empty() and form.relation == ">=" and form.value == 1:
        subject, _ = _scope_subject(tuple(d for d in form.scope if d != "period"), sel)
        return f"{subject} has a lesson in every period (no free periods)"

    # "Every class has at most 1 period of each subject on any day".
    if "subject" in form.scope and not sel.subjects:
        rest = tuple(d for d in form.scope if d != "subject")
        subject, used = _scope_subject(rest, sel)
        whose = _whose(sel, used)
        amount = _amount(form.relation, form.value, f"{whose} periods".strip() if whose else "periods")
        if sel.not_subjects:
            amount += f" of each subject other than {_join(sel.not_subjects, 'or')}"
        else:
            amount += " of each subject"
        when = _when(sel)
        time = "" if suppress_time else _scope_time(rest, sel)
        return " ".join(p for p in (f"{subject} has {amount}", when, time) if p)
    return None


def _common(first: Selector, second: Selector) -> Selector:
    """Only what both sides agree on, for the sentence's subject.

    A two-sided rule is about whatever its sides share; the fields they differ
    on are the rule. Taking the subject from `first` alone claims one side's
    value for both - "For Grade 8 - A, Grade 8 - A PE periods and Grade 8 - B PE
    periods", which names 8A twice and reads as a rule about 8A.
    """
    shared = {}
    for field in ("subjects", "not_subjects", "teachers", "class_groups",
                  "days", "period_orders", "period_positions"):
        a, b = getattr(first, field), getattr(second, field)
        shared[field] = a if a == b else None
    return Selector(**shared)


def _sides(first: Selector, second: Selector, used: frozenset[str]) -> tuple[str, str]:
    """Describe two sides, skipping only what they genuinely share.

    `used` names what the sentence's subject already said. Applying it to both
    sides blindly is wrong whenever the sides differ on that field: "8A and 8B
    have PE together" then renders as "For Grade 8 - A, PE periods and PE
    periods", which is both unreadable and indistinguishable from the broken
    rule where the model named 8A twice.
    """
    shared = frozenset(
        field for field in used
        if getattr(first, field, None) == getattr(second, field, None)
    )
    return _describe_lessons(first, shared), _describe_lessons(second, shared)


def _render_run(form: Run) -> str:
    if "subject" in form.scope and not form.selector.subjects and form.max_consecutive is not None \
            and form.block_size is None and form.blocks is None:
        # "For every class, no subject runs more than 2 periods back to back".
        rest = tuple(d for d in form.scope if d != "subject")
        subject, used = _scope_subject(rest, form.selector)
        whose = _whose(form.selector, used)
        when = _when(form.selector)
        which = "no subject" + (f" other than {_join(form.selector.not_subjects, 'or')}"
                                if form.selector.not_subjects else "")
        of = f" of {whose}" if whose else ""
        n = form.max_consecutive
        body = (f"{which} has two{of} periods back to back" if n == 1
                else f"{which} runs more than {n}{of} periods back to back")
        return f"for {subject}, {body}" + (f" {when}" if when else "") + " on any day"
    subject, used = _scope_subject(form.scope, form.selector)
    lessons = _describe_lessons(form.selector, used)
    if form.blocks is not None:
        # Counted blocks: a number of doubles across the week, single periods
        # otherwise. Said in full, because "blocks of 2" alone reads as every
        # lesson being a double - the exact misreading this form exists to avoid.
        k, n = form.block_size, form.blocks
        how = {"<=": "at most", ">=": "at least"}.get(form.blocks_relation, "exactly")
        count = {1: "one", 2: "two", 3: "three", 4: "four"}.get(n, str(n))
        if k in (2, 3):
            block = {2: "double", 3: "triple"}[k] + ("" if n == 1 else "s")
        else:
            block = f"block of {k}" if n == 1 else f"blocks of {k}"
        return (
            f"for {subject}, {lessons} come as {how} {count} {block} a week "
            f"({k} back to back), with no more than one on any other day"
        )
    clauses = []
    if form.block_size is not None:
        clauses.append(
            f"{lessons} always come in blocks of {form.block_size} back to back, never one on its own"
        )
    if form.max_consecutive is not None:
        n = form.max_consecutive
        if n == 1:
            clauses.append(f"no two {lessons} are back to back")
        else:
            clauses.append(
                f"no more than {n} {lessons} run back to back"
            )
    body = _join(clauses)
    # A run is always within a day - saying so removes the reading where the
    # count carries across days. A block rule already says it ("back to
    # back"), and a trailing "on any day" there reads as part of "on its own".
    if form.max_consecutive is None:
        return f"for {subject}, {body}"
    return f"for {subject}, {body} on any day"


def _render_adjacency(form: Adjacency) -> str:
    subject, used = _scope_subject(form.scope, _common(form.first, form.second))
    first, second = _sides(form.first, form.second, used)

    if form.unit == "day":
        days = "two days in a row" if form.min_gap == 1 else f"within {form.min_gap} school days of each other"
        if form.first == form.second:
            return f"for {subject}, {first} are never on {days}"
        if form.directional:
            return f"for {subject}, {second} never fall on the day after {first}" if form.min_gap == 1 \
                else f"for {subject}, {second} never fall within {form.min_gap} school days after {first}"
        return f"for {subject}, {first} and {second} are never on {days}, in either order"

    if form.must_follow:
        return f"for {subject}, {second} come in the period straight after {first}"

    if form.must_precede:
        # Said as "somewhere later" rather than just "after", because "after"
        # is what people say when they mean the very next period, and that is a
        # much stricter rule.
        return (
            f"for {subject}, on any day both appear, {first} come somewhere "
            f"earlier in the day than {second}"
        )

    if form.min_gap == 1:
        if form.directional:
            return f"for {subject}, {second} never come in the period straight after {first}"
        return f"for {subject}, {first} and {second} are never back to back, in either order"

    gap = form.min_gap
    periods = _plural(gap, "period")
    if form.directional:
        return (
            f"for {subject}, {second} come at least {gap} {periods} after {first}, "
            f"never sooner"
        )
    return f"for {subject}, {first} and {second} are at least {gap} {periods} apart on the same day"


def _render_bucket(form: Bucket) -> str:
    subject, used = _scope_subject(form.scope, _common(form.first, form.second))
    first, second = _sides(form.first, form.second, used)
    unit = "day" if form.dimension == "day" else "period"
    if form.relation == "same":
        if form.dimension == "period":
            return f"for {subject}, {first} and {second} are scheduled at the same time"
        return f"for {subject}, {first} and {second} fall on the same {unit}"
    if form.dimension == "period":
        return f"for {subject}, {first} and {second} are never scheduled at the same time"
    return f"for {subject}, {first} and {second} never fall on the same {unit}"


_ACROSS_NOUN = {"day": "the days of the week", "period": "the periods of the day",
                "class_group": "the classes", "teacher": "the teachers",
                "subject": "the subjects"}


def _render_balance(form: Balance) -> str:
    subject, used = _scope_subject(form.scope, form.selector)
    lessons = _describe_lessons(form.selector, used)
    across = _join([_ACROSS_NOUN.get(d, d) for d in form.across])
    unit = _join([{"day": "day", "period": "period", "class_group": "class", "teacher": "teacher",
                   "subject": "subject"}.get(d, d) for d in form.across])
    if form.max_spread == 0:
        return f"{subject} has the same number of {lessons} across {across}"
    return (
        f"{subject} has {lessons} spread across {across}, so the busiest and the quietest "
        f"{unit} differ by at most {form.max_spread} {_plural(form.max_spread, 'period')}"
    )


def _render_span(form: Span) -> str:
    subject, used = _scope_subject(form.scope, form.selector)
    lessons = _describe_lessons(form.selector, used)
    clauses = []
    if form.max_span is not None:
        clauses.append(
            f"all {lessons if lessons != 'periods' else 'their periods'} fall within "
            f"{form.max_span} periods in a row (any {form.max_span})"
        )
    if form.max_idle is not None:
        if form.max_idle == 0:
            clauses.append("there are no free periods between the first and the last")
        else:
            clauses.append(
                f"there are at most {form.max_idle} free "
                f"{_plural(form.max_idle, 'period')} between the first and the last"
            )
    return f"on any day {subject} teaches, {_join(clauses)}"


def _render_conditional(form: Conditional) -> str:
    if "day" in form.scope and "day" in form.when.scope and not form.when.selector.days:
        # "On any day when Priya has a Grade 12 period, Priya has at most 5
        # periods that day" - the day said once, where it belongs.
        condition = _render_count(form.when, suppress_time=True, as_ban=False)
        if isinstance(form.then, Count) and "day" in form.then.scope and not form.then.selector.days:
            consequence = _render_count(form.then, suppress_time=True) + " that day"
        else:
            consequence = render_form(form.then)
        return f"on any day when {condition}, {consequence}"
    condition = _render_count(form.when, as_ban=False)
    if isinstance(form.then, Count) and form.then.scope == form.when.scope:
        # "...on any day, ... on any day" - the condition already framed it.
        consequence = _render_count(form.then, suppress_time=True)
    else:
        consequence = render_form(form.then)
    return f"wherever {condition}, {consequence}"


def _drop_empty_scope(sentence: str) -> str:
    """"For the school," names no grouping - every rule is about the school."""
    return sentence[len("for the school, "):] if sentence.startswith("for the school, ") else sentence


def render_form(form: Form, layout: tuple | None = None) -> str:
    if isinstance(form, Count):
        return _render_count(form, layout=layout)
    if isinstance(form, Run):
        return _render_run(form)
    if isinstance(form, Adjacency):
        return _drop_empty_scope(_render_adjacency(form))
    if isinstance(form, Bucket):
        return _drop_empty_scope(_render_bucket(form))
    if isinstance(form, Balance):
        return _render_balance(form)
    if isinstance(form, Span):
        return _render_span(form)
    if isinstance(form, Conditional):
        return _render_conditional(form)
    raise TypeError(f"cannot render {type(form).__name__}")


_STRENGTH_PREFIX = {
    "required": "",
    # Said out loud rather than shown as a badge: an admin confirming a rule
    # needs to see that it can be broken, and a preference silently treated as
    # a requirement (or the reverse) is exactly the kind of misreading this
    # sentence exists to catch.
    "strong_preference": "As far as possible, ",
    "preference": "Where it can be arranged, ",
}


def render(rule: Rule, layout: tuple | None = None) -> str:
    """The sentence shown to the admin for confirmation.

    `layout` - (lesson numbers, school days) - lets a ban on most of the day
    or week be said as what it allows: "only in periods 6 and 7"."""
    body = render_form(rule.form, layout)
    prefix = _STRENGTH_PREFIX.get(rule.strength, "")
    sentence = f"{prefix}{body}" if prefix else body
    sentence = sentence.strip()
    if not sentence:
        return ""
    return sentence[0].upper() + sentence[1:] + "."
