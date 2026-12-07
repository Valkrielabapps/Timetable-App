"""
Compile IR rules into CP-SAT constraints.

The solver's decision variables are booleans meaning "this class's lesson in
this subject is taught by this teacher in this period". Every form in the IR is
arithmetic over subsets of those booleans, so this module needs exactly two
things from the solver: a flat list of those variables tagged with what they
mean (`Atom`), and the model to add constraints to.

That is the whole reason the IR is worth having. The nine legacy types each got
their own query, their own loop and their own block inside a 1,400-line
function - so a tenth rule shape meant a tenth block. Here a rule shape is a
selector and a scope, and both are data.

Nothing in here knows about the database. The solver resolves names to ids once
(`SchoolIndex`) and hands over atoms; a rule naming a teacher who no longer
exists is reported by name rather than quietly matching nothing.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ortools.sat.python import cp_model

from .constraint_ir import (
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

# How firmly a rule is meant, as the penalty weight a violation costs. Only
# compared against each other, so the gap matters more than the numbers.
_SOFT_WEIGHT = {"strong_preference": 5, "preference": 1}


@dataclass(frozen=True)
class Atom:
    """One decision variable, tagged with everything a selector can filter on.

    `occupies_class` and `occupies_teacher` exist because lab-batch
    requirements split one class session across several simultaneous teachers:
    the session occupies the class's slot once, but two or three teachers are
    busy. Counting a class's periods must not multiply by the batch count, and
    counting a teacher's load must not miss the batch they taught - so the two
    questions read different subsets. For ordinary requirements both are true
    and the distinction never comes up.
    """

    var: cp_model.IntVar
    requirement_id: int
    class_group_id: int
    subject_id: int
    teacher_id: int | None
    period_id: int
    day_of_week: int
    order: int
    occupies_class: bool = True
    occupies_teacher: bool = True
    # A lesson already decided - a frozen section's - that the solver can't
    # move. It still counts wherever it shares a group with lessons that can
    # move (a teacher's day, say), but a group made only of these is left
    # alone: a rule can't change it, and holding it to the rule would only
    # make the timetable impossible.
    fixed: bool = False


@dataclass
class SchoolIndex:
    """Name-to-id lookups for one school, plus what a class-group label means.

    A label can name a whole grade ("Grade 8", every section) or one section
    ("Grade 8 - A"), which is the same two-level naming the constraint router
    already exposes to the parser - so a rule can say either and mean it.
    """

    subject_ids: dict[str, int]
    teacher_ids: dict[str, int]
    class_group_ids: dict[str, list[int]]
    # The lesson slots of each day, by day_of_week, sorted. This is what turns
    # a number into a slot: "period 5" is the fifth entry here, whatever its
    # stored `order` happens to be.
    #
    # It has to be a lookup rather than arithmetic because `order` counts
    # every row of the day - breaks, the class teacher period - and older
    # schools typed it in by hand, from 0 or 1, with holes. Only lessons are
    # numbered (the grid shows "Period 5" on the fifth lesson, and the prompt
    # counts lessons), so a rule saying "period 5" means the fifth lesson.
    orders_by_day: dict[int, list[int]] = field(default_factory=dict)
    # The first and last lesson of each day - "the last period" is never lunch.
    first_order_by_day: dict[int, int] = field(default_factory=dict)
    last_order_by_day: dict[int, int] = field(default_factory=dict)

    def slots_at(self, positions) -> set[tuple[int, int]]:
        """(day, order) pairs for 1-based positions, per day.

        A position past the end of a day simply isn't there - a half-day
        Saturday has no fifth period, and the rule should quietly not apply
        rather than landing on whatever happens to be last.
        """
        slots = set()
        for day, orders in self.orders_by_day.items():
            for position in positions:
                if 1 <= position <= len(orders):
                    slots.add((day, orders[position - 1]))
        return slots

    def unknown(self, kind: str, name: str) -> bool:
        table = {"subject": self.subject_ids, "teacher": self.teacher_ids,
                 "class_group": self.class_group_ids}[kind]
        return name not in table


class UnknownName(Exception):
    """A rule names something this school doesn't have.

    Carried as an exception rather than a skipped rule so the caller reports it
    - a rule that silently matches nothing looks identical to one that is being
    honoured, which is the failure mode the whole IR effort exists to remove.
    """

    def __init__(self, kind: str, name: str):
        self.kind = kind
        self.name = name
        super().__init__(f"no {kind.replace('_', ' ')} called {name!r} in this school")


# ---------------------------------------------------------------------------
# Selection
# ---------------------------------------------------------------------------


def _resolve(sel: Selector, index: SchoolIndex) -> dict:
    """Turn a selector's names into id sets, failing loudly on any it can't."""
    out: dict = {}
    if sel.subjects is not None:
        ids = set()
        for name in sel.subjects:
            if index.unknown("subject", name):
                raise UnknownName("subject", name)
            ids.add(index.subject_ids[name])
        out["subjects"] = ids
    if sel.not_subjects is not None:
        ids = set()
        for name in sel.not_subjects:
            if index.unknown("subject", name):
                raise UnknownName("subject", name)
            ids.add(index.subject_ids[name])
        out["not_subjects"] = ids
    if sel.teachers is not None:
        ids = set()
        for name in sel.teachers:
            if index.unknown("teacher", name):
                raise UnknownName("teacher", name)
            ids.add(index.teacher_ids[name])
        out["teachers"] = ids
    if sel.class_groups is not None:
        ids = set()
        for name in sel.class_groups:
            if index.unknown("class_group", name):
                raise UnknownName("class_group", name)
            ids.update(index.class_group_ids[name])
        out["class_groups"] = ids
    if sel.days is not None:
        out["days"] = set(sel.days)
    if sel.period_orders is not None:
        # Positions, not stored values - see SchoolIndex.orders_by_day. Folded
        # into the same slot set as period_positions so a selector naming both
        # ("period 1 or the last period") means either.
        out.setdefault("position_slots", set()).update(index.slots_at(sel.period_orders))
    if sel.period_positions is not None:
        # Resolved to concrete (day, order) pairs here rather than compared
        # position-by-position later, so a day's own length decides what its
        # last period is.
        for position in sel.period_positions:
            table = index.first_order_by_day if position == "first" else index.last_order_by_day
            out.setdefault("position_slots", set()).update(table.items())
    return out


def _matches(atom: Atom, resolved: dict, ignore_time: bool = False) -> bool:
    """Whether one atom passes a resolved selector. Fields AND, values OR.

    `ignore_time` drops the day/period filters, which is how group membership
    is decided - see _count for why that distinction decides whether an
    unsatisfiable rule is reported or silently skipped.
    """
    if "subjects" in resolved and atom.subject_id not in resolved["subjects"]:
        return False
    if "not_subjects" in resolved and atom.subject_id in resolved["not_subjects"]:
        return False
    if "teachers" in resolved and atom.teacher_id not in resolved["teachers"]:
        return False
    if "class_groups" in resolved and atom.class_group_id not in resolved["class_groups"]:
        return False
    if not ignore_time:
        if "days" in resolved and atom.day_of_week not in resolved["days"]:
            return False
        if "position_slots" in resolved:
            if (atom.day_of_week, atom.order) not in resolved["position_slots"]:
                return False
    return True


def _side(scope: tuple[str, ...], sel: Selector) -> str:
    """Whether this rule counts class slots or teacher assignments.

    A rule that groups by teacher, or names teachers, is about somebody's load;
    anything else is about a class's day. Only lab-batch requirements make the
    two differ, and getting it wrong there would either multiply a class's
    period count by the batch size or lose a teacher's batch periods entirely.
    """
    return "teacher" if ("teacher" in scope or sel.teachers is not None) else "class"


def _pool(atoms: list[Atom], side: str) -> list[Atom]:
    if side == "teacher":
        return [a for a in atoms if a.occupies_teacher]
    return [a for a in atoms if a.occupies_class]


_SCOPE_KEY = {
    "teacher": lambda a: a.teacher_id,
    "class_group": lambda a: a.class_group_id,
    "subject": lambda a: a.subject_id,
    "day": lambda a: a.day_of_week,
    # One slot in the week.
    "period": lambda a: a.period_id,
    # A position in the day, the same number on every day.
    "period_order": lambda a: a.order,
}


def _group(atoms: list[Atom], scope: tuple[str, ...], movable_only: bool = False) -> dict[tuple, list[Atom]]:
    """Partition atoms by the scope's grouping key. Empty scope = one group.

    `movable_only` leaves out groups made entirely of fixed lessons (frozen
    sections). Used where each group is its own constraint; a rule added
    after a section was frozen would otherwise make every generation fail
    on lessons nobody can change."""
    groups: dict[tuple, list[Atom]] = {}
    for atom in atoms:
        key = tuple(_SCOPE_KEY[dim](atom) for dim in scope)
        groups.setdefault(key, []).append(atom)
    if movable_only:
        groups = {k: g for k, g in groups.items() if not all(a.fixed for a in g)}
    return groups


# ---------------------------------------------------------------------------
# Relations
# ---------------------------------------------------------------------------


def _relate(model, penalties, expr, relation: str, value: int, weight: int | None, name: str) -> None:
    """Apply a relation, hard or relaxed by a penalised slack variable.

    A soft rule is relaxed rather than dropped so a preference the solver can't
    fully honour still pulls the answer as close as it can - the difference
    between "PE ran four in a row instead of three" and "the preference was
    ignored".
    """
    if weight is None:
        if relation == "<=":
            model.Add(expr <= value)
        elif relation == ">=":
            model.Add(expr >= value)
        else:
            model.Add(expr == value)
        return

    if relation in ("<=", "=="):
        over = model.NewIntVar(0, 10_000, f"{name}_over")
        model.Add(expr <= value + over)
        penalties.append(weight * over)
    if relation in (">=", "=="):
        under = model.NewIntVar(0, 10_000, f"{name}_under")
        model.Add(expr >= value - under)
        penalties.append(weight * under)


# ---------------------------------------------------------------------------
# Forms
# ---------------------------------------------------------------------------


def _distinct_vars(vars_) -> list:
    """Each variable once, in first-seen order.

    An elective block gives every option its own class-side atom so that a
    rule about Physics can find Physics in a block - but all of them share the
    block's single "does the block meet here" variable. Summed as-is, a
    three-option block would count as three periods of the section's day, and
    "at most 6 periods a day" would be tripped by half that. The variable is
    the period, so it is counted once.

    Identity, not equality: CP-SAT variables overload == to build constraints.
    """
    seen: set[int] = set()
    out = []
    for var in vars_:
        if id(var) not in seen:
            seen.add(id(var))
            out.append(var)
    return out


def _simultaneous(a, b) -> bool:
    """Two atoms that are strands of one slot rather than separate lessons.

    A block's options, or a lab's batches, share a section and a period. They
    happen at the same moment by construction, so a rule about two lessons
    being too close together - or on the same day - is not about them, and
    applying it would only stop the block from meeting at all.
    """
    return a.class_group_id == b.class_group_id and a.period_id == b.period_id


def _count_expr(model, group, resolved, form: Count, name: str):
    """The quantity one group's constraint applies to, and whether it exists.

    Returns (expression, has_anything). `distinct` counts kinds rather than
    lessons, which needs an indicator per kind - used ⇔ at least one of that
    kind is scheduled.
    """
    selected = [a for a in group if _matches(a, resolved)]
    if not form.distinct:
        vars_ = _distinct_vars(a.var for a in selected)
        return (sum(vars_) if vars_ else 0), bool(vars_)

    keyer = _SCOPE_KEY[form.distinct]
    by_kind: dict = {}
    for atom in selected:
        by_kind.setdefault(keyer(atom), []).append(atom.var)
    indicators = []
    for kind, vars_ in by_kind.items():
        used = model.NewBoolVar(f"{name}_has{kind}")
        model.AddMaxEquality(used, vars_)
        indicators.append(used)
    return (sum(indicators) if indicators else 0), bool(indicators)


def _in_scope_window(atom, scope, resolved) -> bool:
    """Whether an atom's group is one the rule's own time filter covers.

    Group membership ignores the selector's time filters (see _count), but
    when the rule is grouped BY day and also names days, only those days are
    groups: "9A has Physics on Wednesday, per day" is one Wednesday group, not
    a Monday group that can never hold a Wednesday lesson. Without this the
    rule demanded a Wednesday lesson on every day of the week and no timetable
    existed - while reading, in English, exactly as intended.
    """
    if "day" in scope and "days" in resolved and atom.day_of_week not in resolved["days"]:
        return False
    if ("period_order" in scope or "period" in scope) and "position_slots" in resolved \
            and (atom.day_of_week, atom.order) not in resolved["position_slots"]:
        return False
    return True


def _count(model, penalties, atoms, form: Count, index, weight, tag: str) -> None:
    if form.exists_over:
        return _count_exists(model, penalties, atoms, form, index, weight, tag)
    resolved = _resolve(form.selector, index)
    pool = _pool(atoms, _side(form.scope, form.selector))

    # Group membership ignores the selector's time filters, and the sum does
    # not. The difference decides what happens to a rule like "Grade 10 must
    # have Maths in period 1" for a class that has no Maths at all: its group
    # holds no matching atoms even ignoring time, so the rule does not apply to
    # it. A class that *does* have Maths but cannot place it in period 1 keeps
    # its group, the sum is empty, and the rule is correctly infeasible rather
    # than quietly skipped. Skipping there would be the old failure - a rule
    # that reports itself as enforced and does nothing.
    members = [a for a in pool if _matches(a, resolved, ignore_time=True)
               and _in_scope_window(a, form.scope, resolved)]
    if not members:
        return

    for key, group in _group(members, form.scope, movable_only=True).items():
        name = f"ir_{tag}_{'_'.join(str(k) for k in key)}"

        expr, present = _count_expr(model, group, resolved, form, name)
        if not present and form.relation == "<=":
            continue  # nothing to cap
        _relate(model, penalties, expr, form.relation, form.value, weight, name)


def _count_exists(model, penalties, atoms, form: Count, index, weight, tag: str) -> None:
    """A count that one group has to satisfy rather than all of them.

    "Every teacher needs at least one light day" is universal over teachers and
    existential over days. So the scope splits: the dimensions not named in
    exists_over form the outer groups, each of which must contain at least one
    inner group where the relation holds.

    Each inner group gets a reified indicator - true only when that group
    really does satisfy the relation - and the outer group requires at least
    one of them. Reification in both directions matters: an indicator that
    could be true without the relation holding would let every outer group pass
    for free.
    """
    resolved = _resolve(form.selector, index)
    pool = _pool(atoms, _side(form.scope, form.selector))
    members = [a for a in pool if _matches(a, resolved, ignore_time=True)
               and _in_scope_window(a, form.scope, resolved)]
    if not members:
        return

    outer_dims = tuple(d for d in form.scope if d not in form.exists_over)
    inner_dims = tuple(d for d in form.scope if d in form.exists_over)

    for outer_key, outer_group in _group(members, outer_dims).items():
        name = f"ir_{tag}_{'_'.join(str(k) for k in outer_key)}"
        indicators = []
        for inner_key, inner_group in _group(outer_group, inner_dims).items():
            slug = f"{name}_{'_'.join(str(k) for k in inner_key)}"
            expr, _ = _count_expr(model, inner_group, resolved, form, slug)
            holds = model.NewBoolVar(f"{slug}_holds")
            if form.relation == "<=":
                model.Add(expr <= form.value).OnlyEnforceIf(holds)
                model.Add(expr >= form.value + 1).OnlyEnforceIf(holds.Not())
            elif form.relation == ">=":
                model.Add(expr >= form.value).OnlyEnforceIf(holds)
                model.Add(expr <= form.value - 1).OnlyEnforceIf(holds.Not())
            else:
                model.Add(expr == form.value).OnlyEnforceIf(holds)
                model.Add(expr != form.value).OnlyEnforceIf(holds.Not())
            indicators.append(holds)

        if not indicators:
            continue
        _relate(model, penalties, sum(indicators), ">=", 1, weight, f"{name}_exists")


def _balance(model, penalties, atoms, form: Balance, index, weight, tag: str) -> None:
    """Keep the counts across `across` close to each other, per scope group.

    Every other form asks about one group at a time; this asks about the
    relationship between them, which is why it needs the max and the min as
    variables rather than a bound per group.

    Buckets with no atoms at all are still included with a count of zero: a
    teacher who could be given lessons on Friday and is given none is exactly
    the imbalance "spread evenly through the week" is about, and skipping empty
    buckets would make that case invisible.
    """
    resolved = _resolve(form.selector, index)
    pool = _pool(atoms, _side(form.scope, form.selector))
    members = [a for a in pool if _matches(a, resolved)]
    if not members:
        return

    # The buckets to even out are taken across the whole rule, not per group,
    # so a group missing a day entirely still has that day counted as zero.
    all_buckets = {tuple(_SCOPE_KEY[d](a) for d in form.across) for a in members}
    if len(all_buckets) < 2:
        return  # nothing to be uneven between

    for key, group in _group(members, form.scope, movable_only=True).items():
        name = f"ir_{tag}_{'_'.join(str(k) for k in key)}"
        by_bucket: dict[tuple, list] = {b: [] for b in all_buckets}
        for atom in group:
            by_bucket[tuple(_SCOPE_KEY[d](atom) for d in form.across)].append(atom.var)

        counts = []
        for i, (_bucket, raw) in enumerate(sorted(by_bucket.items(), key=lambda kv: str(kv[0]))):
            vars_ = _distinct_vars(raw)
            c = model.NewIntVar(0, max(1, len(vars_)), f"{name}_b{i}")
            model.Add(c == (sum(vars_) if vars_ else 0))
            counts.append(c)

        ceiling = max(1, len(group))
        highest = model.NewIntVar(0, ceiling, f"{name}_max")
        lowest = model.NewIntVar(0, ceiling, f"{name}_min")
        model.AddMaxEquality(highest, counts)
        model.AddMinEquality(lowest, counts)
        _relate(model, penalties, highest - lowest, "<=", form.max_spread, weight, f"{name}_spread")


def _span(model, penalties, atoms, form: Span, index, weight, tag: str) -> None:
    """How far a group's day stretches, and how much of it is idle.

    Counts say how much someone teaches; this says how long they are held
    there, which no count can distinguish. Needs the position of the first and
    last lesson as variables.

    Only bites on days the group teaches at all. A teacher who is not in has no
    span, and constraining one would quietly forbid days off.
    """
    resolved = _resolve(form.selector, index)
    pool = _pool(atoms, _side(form.scope, form.selector))
    members = [a for a in pool if _matches(a, resolved)]
    if not members:
        return

    for key, group in _group(members, form.scope, movable_only=True).items():
        name = f"ir_{tag}_{'_'.join(str(k) for k in key)}"
        by_order: dict[int, list] = {}
        for atom in group:
            by_order.setdefault(atom.order, []).append(atom.var)
        orders = sorted(by_order)
        if len(orders) < 2:
            continue

        low, high = orders[0], orders[-1]
        occupied = {}
        for order in orders:
            flag = model.NewBoolVar(f"{name}_o{order}")
            model.AddMaxEquality(flag, by_order[order])
            occupied[order] = flag

        # first/last as positions. An unoccupied slot is pushed out of range in
        # the direction that cannot win the min or the max, so the extremes
        # land on real lessons.
        #
        # A day with nothing scheduled needs no special case: first lands on
        # the last slot, last on the first, and the span comes out zero or
        # negative, satisfying any bound. That is the right answer - a teacher
        # who is not in has no span, and a rule that bit here would forbid days
        # off.
        first = model.NewIntVar(low, high, f"{name}_first")
        last = model.NewIntVar(low, high, f"{name}_last")
        first_terms, last_terms = [], []
        for order in orders:
            fi = model.NewIntVar(low, high, f"{name}_fi{order}")
            model.Add(fi == order).OnlyEnforceIf(occupied[order])
            model.Add(fi == high).OnlyEnforceIf(occupied[order].Not())
            first_terms.append(fi)

            la = model.NewIntVar(low, high, f"{name}_la{order}")
            model.Add(la == order).OnlyEnforceIf(occupied[order])
            model.Add(la == low).OnlyEnforceIf(occupied[order].Not())
            last_terms.append(la)
        model.AddMinEquality(first, first_terms)
        model.AddMaxEquality(last, last_terms)

        if form.max_span is not None:
            # Inclusive: periods 2 to 5 is a span of 4.
            _relate(model, penalties, last - first + 1, "<=", form.max_span, weight,
                    f"{name}_span")

        if form.max_idle is not None:
            taught = sum(occupied.values())
            _relate(model, penalties, last - first + 1 - taught, "<=", form.max_idle,
                    weight, f"{name}_idle")


def _runs_within(group: list[Atom]) -> list[list[Atom]]:
    """Split one group's atoms into consecutive stretches within a day.

    Adjacency is by position in the day, and a break ends a stretch - a lesson
    before lunch and one after are not back to back. Breaks never produce
    atoms, so a gap in `order` is exactly where a run ends, whether that gap is
    lunch or a free period.
    """
    by_day: dict[int, dict[int, list[Atom]]] = {}
    for atom in group:
        by_day.setdefault(atom.day_of_week, {}).setdefault(atom.order, []).append(atom)
    runs = []
    for _, by_order in sorted(by_day.items()):
        current: list[list[Atom]] = []
        previous = None
        for order in sorted(by_order):
            if previous is not None and order != previous + 1:
                if current:
                    runs.append(current)
                current = []
            current.append(by_order[order])
            previous = order
        if current:
            runs.append(current)
    # Each run is a list of slots, and each slot the atoms at that position -
    # several when more than one teacher could take the lesson.
    return runs


def _counted_blocks(model, penalties, matching: list[Atom], form: Run, weight, name: str) -> None:
    """"Once a week a double, single periods the other days", for one group.

    Each day is either a block day - exactly `block_size` of these lessons, all
    back to back - or holds at most one. The number of block days across the
    week is then held to `blocks`.

    Per day: total = block_size * block + single, with block and single not
    both on, so a day has 0, 1 or exactly block_size lessons and never two
    loose ones. A block day picks one window of block_size consecutive slots
    (within a stretch, so never across lunch) and every slot in it must be
    used; with the total fixed at block_size that is exactly the window.

    A preference relaxes the whole rule for the group at once - one indicator
    that, when off, lifts every part of it and costs `weight` - rather than
    softening each day separately, which would let it be "mostly" honoured in
    ways nobody asked for.
    """
    k = form.block_size
    ok = None
    if weight is not None:
        ok = model.NewBoolVar(f"{name}_ok")
        penalties.append(weight * (1 - ok))

    def add(constraint) -> None:
        if ok is not None:
            constraint.OnlyEnforceIf(ok)

    by_day: dict[int, list[Atom]] = {}
    for atom in matching:
        by_day.setdefault(atom.day_of_week, []).append(atom)

    block_days = []
    for day, day_atoms in sorted(by_day.items()):
        runs = _runs_within(day_atoms)
        # A slot's lessons are alternatives (one per possible teacher), and a
        # section has at most one lesson a period, so their sum is 0 or 1.
        occupied = [[sum(_distinct_vars(a.var for a in slot)) for slot in run] for run in runs]
        total = sum(e for run in occupied for e in run)
        windows = [(r, i) for r, run in enumerate(occupied) for i in range(len(run) - k + 1)]
        if not windows:
            # No stretch long enough for a block today: a single at most.
            add(model.Add(total <= 1))
            continue
        block = model.NewBoolVar(f"{name}_d{day}_block")
        single = model.NewBoolVar(f"{name}_d{day}_single")
        add(model.Add(total == k * block + single))
        add(model.Add(block + single <= 1))
        chosen = []
        for w, (r, i) in enumerate(windows):
            window = model.NewBoolVar(f"{name}_d{day}_w{w}")
            chosen.append(window)
            for j in range(k):
                add(model.Add(occupied[r][i + j] >= window))
        add(model.Add(sum(chosen) == block))
        block_days.append(block)

    count = sum(block_days) if block_days else 0
    if ok is None:
        _relate(model, penalties, count, form.blocks_relation, form.blocks, None, f"{name}_blocks")
    elif form.blocks_relation == "<=":
        add(model.Add(count <= form.blocks))
    elif form.blocks_relation == ">=":
        add(model.Add(count >= form.blocks))
    else:
        add(model.Add(count == form.blocks))


def _run(model, penalties, atoms, form: Run, index, weight, tag: str) -> None:
    resolved = _resolve(form.selector, index)
    pool = _pool(atoms, _side(form.scope, form.selector))
    members = [a for a in pool if _matches(a, resolved, ignore_time=True)]
    if not members:
        return

    for key, group in _group(members, form.scope, movable_only=True).items():
        name = f"ir_{tag}_{'_'.join(str(k) for k in key)}"
        if form.blocks is not None:
            # Counting blocks replaces "every lesson in a block" - see
            # _counted_blocks. block_size alone below would force them all.
            _counted_blocks(model, penalties, [a for a in group if _matches(a, resolved)],
                            form, weight, name)
            continue
        runs = _runs_within([a for a in group if _matches(a, resolved)])

        if form.max_consecutive is not None:
            n = form.max_consecutive
            for run_index, run in enumerate(runs):
                # Every window of n+1 consecutive periods may hold at most n of
                # these lessons, which is what "no more than n in a row" means
                # and needs no extra variables.
                for start in range(0, max(0, len(run) - n)):
                    window = run[start:start + n + 1]
                    vars_ = _distinct_vars(a.var for slot in window for a in slot)
                    _relate(model, penalties, sum(vars_), "<=", n, weight,
                            f"{name}_r{run_index}_w{start}")

        if form.block_size is not None:
            # A block rule says a lesson may not sit alone: wherever one is
            # scheduled, its neighbour within the run must be too. Expressed as
            # "an isolated lesson is forbidden" rather than by building block
            # variables, which keeps it linear and leaves the solver free to
            # choose where the block goes.
            for run_index, run in enumerate(runs):
                for i, slot in enumerate(run):
                    neighbours = []
                    if i > 0:
                        neighbours += [a.var for a in run[i - 1]]
                    if i + 1 < len(run):
                        neighbours += [a.var for a in run[i + 1]]
                    neighbours = _distinct_vars(neighbours)
                    here = _distinct_vars(a.var for a in slot)
                    if not neighbours:
                        # A run of one: nowhere to pair with, so nothing of
                        # this subject may go here at all.
                        _relate(model, penalties, sum(here), "<=", 0, weight,
                                f"{name}_r{run_index}_alone{i}")
                        continue
                    for j, var in enumerate(here):
                        if weight is None:
                            model.Add(sum(neighbours) >= 1).OnlyEnforceIf(var)
                        else:
                            lonely = model.NewBoolVar(f"{name}_r{run_index}_lone{i}_{j}")
                            # Either a neighbour is scheduled, or this one is
                            # isolated and pays for it.
                            model.Add(sum(neighbours) + lonely >= var)
                            penalties.append(weight * lonely)


def _day_neighbours(index, gap: int) -> list[tuple[int, int]]:
    """(earlier, later) school-day pairs at most `gap` school days apart.
    Neighbours by the school's own week: Friday and Saturday are next to each
    other in a six-day week, Saturday and Monday are not."""
    days = sorted(index.orders_by_day)
    return [(days[i], days[j]) for i in range(len(days)) for j in range(i + 1, min(len(days), i + 1 + gap))]


def _adjacency_days(model, penalties, pool, form: Adjacency, first, second, index, weight, tag) -> None:
    """Neighbouring days: one indicator per side per day, then the banned
    pairs. Same selector on both sides is the common case - "PE shouldn't be on
    two days in a row" - and comes out as used[Mon] + used[Tue] <= 1."""
    pairs = _day_neighbours(index, form.min_gap)
    for key, group in _group(pool, form.scope, movable_only=True).items():
        name = f"ir_{tag}_{'_'.join(str(k) for k in key)}"

        def used(sel, side):
            out = {}
            for day in index.orders_by_day:
                day_vars = list(dict.fromkeys(a.var for a in group if a.day_of_week == day and _matches(a, sel)))
                if not day_vars:
                    continue
                flag = model.NewBoolVar(f"{name}_{side}{day}")
                model.AddMaxEquality(flag, day_vars)
                out[day] = flag
            return out

        f_used = used(first, "f")
        s_used = f_used if form.first == form.second else used(second, "s")
        for early, late in pairs:
            orders = [(f_used.get(early), s_used.get(late))]
            if not form.directional and s_used is not f_used:
                orders.append((s_used.get(early), f_used.get(late)))
            for i, (a, b) in enumerate(orders):
                if a is not None and b is not None:
                    _relate(model, penalties, a + b, "<=", 1, weight, f"{name}_d{early}_{late}_{i}")


def _adjacency(model, penalties, atoms, form: Adjacency, index, weight, tag: str) -> None:
    first = _resolve(form.first, index)
    second = _resolve(form.second, index)
    pool = _pool(atoms, _side(form.scope, form.first))
    if form.unit == "day":
        _adjacency_days(model, penalties, pool, form, first, second, index, weight, tag)
        return

    for key, group in _group(pool, form.scope, movable_only=True).items():
        name = f"ir_{tag}_{'_'.join(str(k) for k in key)}"
        firsts = [a for a in group if _matches(a, first)]
        seconds = [a for a in group if _matches(a, second)]
        if not firsts or not seconds:
            continue

        if form.must_follow:
            # Wherever a `first` happens, a `second` must be in the next period.
            by_slot: dict[tuple[int, int], list[Atom]] = {}
            for atom in seconds:
                by_slot.setdefault((atom.day_of_week, atom.order), []).append(atom)
            for atom in firsts:
                following = by_slot.get((atom.day_of_week, atom.order + 1), [])
                if not following:
                    _relate(model, penalties, atom.var, "<=", 0, weight,
                            f"{name}_nofollow_{atom.period_id}")
                    continue
                if weight is None:
                    model.Add(sum(a.var for a in following) >= 1).OnlyEnforceIf(atom.var)
                else:
                    miss = model.NewBoolVar(f"{name}_miss_{atom.period_id}")
                    model.Add(sum(a.var for a in following) + miss >= atom.var)
                    penalties.append(weight * miss)
            continue

        if form.must_precede:
            # Ordering without adjacency: wherever both are on a day, `first`
            # comes earlier. Expressed as forbidding every pair in the wrong
            # order, which needs no extra variables and leaves the solver free
            # to choose the distance - unlike must_follow, which would force
            # them into neighbouring periods.
            for a in firsts:
                for b in seconds:
                    if a.day_of_week != b.day_of_week or a.var is b.var:
                        continue
                    if b.order < a.order:
                        _relate(model, penalties, a.var + b.var, "<=", 1, weight,
                                f"{name}_order_{a.period_id}_{b.period_id}"
                                f"_{a.requirement_id}_{b.requirement_id}")
            continue

        for a in firsts:
            for b in seconds:
                if a.day_of_week != b.day_of_week:
                    continue
                if a.var is b.var or _simultaneous(a, b):
                    continue
                distance = b.order - a.order
                if form.directional:
                    # Only second-after-first is forbidden. "Maths can't come
                    # right after PE" says nothing about PE after Maths, and
                    # forbidding both is a different, stricter rule.
                    if not 0 < distance <= form.min_gap:
                        continue
                elif abs(distance) > form.min_gap:
                    continue
                _relate(model, penalties, a.var + b.var, "<=", 1, weight,
                        f"{name}_{a.period_id}_{b.period_id}_{a.requirement_id}_{b.requirement_id}")


def _bucket(model, penalties, atoms, form: Bucket, index, weight, tag: str) -> None:
    first = _resolve(form.first, index)
    second = _resolve(form.second, index)
    pool = _pool(atoms, _side(form.scope, form.first))

    for key, group in _group(pool, form.scope, movable_only=True).items():
        name = f"ir_{tag}_{'_'.join(str(k) for k in key)}"
        firsts = [a for a in group if _matches(a, first)]
        seconds = [a for a in group if _matches(a, second)]
        if not firsts or not seconds:
            continue
        keyer = (lambda a: a.day_of_week) if form.dimension == "day" else (lambda a: a.period_id)

        if form.relation == "different":
            # Pairwise: two lessons that would share the bucket can't both run.
            for a in firsts:
                for b in seconds:
                    if keyer(a) != keyer(b) or a.var is b.var or _simultaneous(a, b):
                        continue
                    _relate(model, penalties, a.var + b.var, "<=", 1, weight,
                            f"{name}_{a.period_id}_{b.period_id}_{a.requirement_id}_{b.requirement_id}")
            continue

        # "same": for each bucket, the two sides must agree on whether they are
        # in it. Indicator per side per bucket, then force them equal - which
        # is what makes parallel scheduling (electives, combined sections)
        # expressible rather than needing a form of its own.
        buckets = {keyer(a) for a in firsts} | {keyer(a) for a in seconds}
        for bucket in buckets:
            a_vars = [a.var for a in firsts if keyer(a) == bucket]
            b_vars = [a.var for a in seconds if keyer(a) == bucket]
            a_used = model.NewBoolVar(f"{name}_a{bucket}")
            b_used = model.NewBoolVar(f"{name}_b{bucket}")
            if a_vars:
                model.AddMaxEquality(a_used, a_vars)
            else:
                model.Add(a_used == 0)
            if b_vars:
                model.AddMaxEquality(b_used, b_vars)
            else:
                model.Add(b_used == 0)
            if weight is None:
                model.Add(a_used == b_used)
            else:
                differ = model.NewBoolVar(f"{name}_differ{bucket}")
                model.Add(a_used - b_used <= differ)
                model.Add(b_used - a_used <= differ)
                penalties.append(weight * differ)


class _Gated:
    """The model, with every constraint added through it enforced only where
    `literal` holds. Variables and the max/min equalities that define
    indicators pass straight through: they only name things, and stay true
    whether or not the rule applies."""

    def __init__(self, model, literal):
        self._model = model
        self._literal = literal

    def Add(self, constraint):  # noqa: N802 - mirrors CpModel
        return self._model.Add(constraint).OnlyEnforceIf(self._literal)

    def __getattr__(self, name):
        return getattr(self._model, name)


def _holds_for(actual: int, relation: str, value: int) -> bool:
    if relation == "<=":
        return actual <= value
    if relation == ">=":
        return actual >= value
    return actual == value


def _conditional(model, penalties, atoms, form: Conditional, index, weight, tag: str) -> None:
    """Enforce `then` only in the groups where `when` holds.

    `when` becomes an indicator per group, and `then` - whatever its form - is
    compiled over that group's lessons with every constraint gated on the
    indicator. That is what lets "on days Priya teaches Grade 12 she teaches at
    most 5 periods" and "on days Grade 9 has a double Science, no more than 2
    Maths in a row" each be one rule rather than a rule language of their own.

    Every form is compiled the same way it is on its own (distinct counts,
    blocks, adjacency, spreads), so a consequence the checker
    (constraint_ir_checker._check_conditional) holds a timetable to is one the
    solver enforced. An earlier version applied only plain counts and silently
    did nothing for any other consequence while the rule showed as applied.
    """
    when = form.when
    when_resolved = _resolve(when.selector, index)
    when_pool = _pool(atoms, _side(when.scope, when.selector))
    compile_then = _COMPILERS[type(form.then)]

    # Every group the rule could apply in: those the condition's lessons fall
    # into. A condition that holds with none of its lessons scheduled ("at
    # most 2 Art periods that day") holds in a group with no Art at all.
    groups = _group(when_pool, form.scope)
    for key in _group(atoms, form.scope):
        groups.setdefault(key, [])

    for key, group in groups.items():
        name = f"ir_{tag}_{'_'.join(str(k) for k in key)}"
        expr, present = _count_expr(model, group, when_resolved, when, f"{name}_when")
        if not present:
            if not _holds_for(0, when.relation, when.value):
                continue  # the condition can never hold here
            gate = model  # it always holds here
        else:
            holds = model.NewBoolVar(f"{name}_when")
            if when.relation == ">=":
                model.Add(expr >= when.value).OnlyEnforceIf(holds)
                model.Add(expr <= when.value - 1).OnlyEnforceIf(holds.Not())
            elif when.relation == "<=":
                model.Add(expr <= when.value).OnlyEnforceIf(holds)
                model.Add(expr >= when.value + 1).OnlyEnforceIf(holds.Not())
            else:
                model.Add(expr == when.value).OnlyEnforceIf(holds)
                model.Add(expr != when.value).OnlyEnforceIf(holds.Not())
            gate = _Gated(model, holds)

        # The consequence applies to this group's lessons only.
        in_group = [a for a in atoms if tuple(_SCOPE_KEY[d](a) for d in form.scope) == key]
        if in_group:
            compile_then(gate, penalties, in_group, form.then, index, weight,
                         f"{tag}_c{'_'.join(str(k) for k in key)}")


_COMPILERS = {
    Count: _count,
    Run: _run,
    Adjacency: _adjacency,
    Bucket: _bucket,
    Balance: _balance,
    Span: _span,
    Conditional: _conditional,
}


def compile_rule(model, penalties: list, atoms: list[Atom], rule: Rule,
                 index: SchoolIndex, tag: str) -> None:
    """Add one IR rule to the model. Raises UnknownName if it names a stranger."""
    weight = None if rule.strength == "required" else _SOFT_WEIGHT.get(rule.strength, 1)
    compiler = _COMPILERS.get(type(rule.form))
    if compiler is None:
        raise TypeError(f"no compiler for {type(rule.form).__name__}")
    compiler(model, penalties, atoms, rule.form, index, weight, tag)


def compile_rules(model, penalties: list, atoms: list[Atom],
                  rules: list[tuple[str, Rule]], index: SchoolIndex) -> list[str]:
    """Add every rule it can, and return a message for each it could not.

    Carries on past a bad rule rather than failing the whole solve: one rule
    naming a teacher who left should not stop a school generating a timetable.
    The messages are surfaced, not swallowed - a rule that did nothing has to
    say so.
    """
    problems: list[str] = []
    for tag, rule in rules:
        try:
            compile_rule(model, penalties, atoms, rule, index, tag)
        except UnknownName as exc:
            problems.append(f"{rule.description or 'A rule'} was not applied: {exc}.")
        except (TypeError, KeyError) as exc:  # pragma: no cover - defensive
            problems.append(f"{rule.description or 'A rule'} could not be applied: {exc}.")
    return problems
