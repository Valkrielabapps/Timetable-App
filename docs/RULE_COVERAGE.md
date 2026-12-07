# Rule entry: what Rivelle can apply, what it asks, and how that is measured

This is the reference for the "type a rule" box on the Constraints tab. It
covers three things:

- which kinds of rule Rivelle can actually apply;
- when the admin is asked a question, and when they are not;
- what is measured, and what is not.

"Supported" here means a rule type the rule model can hold **and** the solver
enforces. It does not mean every sentence a person could write. No parser can
promise that, and this one doesn't.

## 1. How one rule travels

1. **The page.** `ConstraintsTab.jsx` → `api.interpretConstraint` → `POST /api/constraints/interpret`.
2. **Splitting.** `routers/constraints.py::_interpret` first runs
   `rule_splitter.split_rules`. If the message holds two or more rules, the
   reply is `reason="several"`, and **Add all** sends the message to
   `POST /batch`.
3. **The model.** `llm_ir_parser.parse_rule_llm` sends the sentence, along
   with any answer the admin has already given (`clarification`), to the
   model. The model has two tools:
   - `record_rule` produces a rule.
   - `report_unclear` produces a reason, an explanation, an optional
     question, readings and unknown names.
4. **Validation.** `_read_block` validates the rule against
   `constraint_ir.rule_from_dict`. If validation fails, the model gets one
   retry with the validator's reason. If the second attempt also fails, the
   result is `invalid`.
5. **Deterministic checks.** `_sanity` corrects known misreadings: strictness,
   "only", "after lunch", and a ban on every period. When a correction
   changes the rule, `adjusted=True` is set. When the meaning can't be
   settled, the check asks its own question with concrete choices.
6. **Router outcomes.** Back in the router, one of five things happens:
   - `invalid` → `parser_failed`. This is our fault, logged as such.
   - `unclear` → `rule_questions.standard_answer`. If the question has a
     standard answer, the sentence is read again with that answer, once.
     Otherwise `rule_questions.finalise` shapes what the admin sees.
   - A rule → unknown names are checked. If any are found, the reply includes
     `suggestions`, and saving is blocked.
   - A rule with every name plainly in the sentence, no correction, and no
     answer applied → `confident=True`. The page saves it straight away,
     shows the summary, and offers Undo.
   - Any other rule → the summary is shown for confirmation.
7. **The panel.** `ConstraintInterpretation.jsx` shows:
   - the summary;
   - the question, with clickable choices, name suggestions, or an answer
     box;
   - or a plain explanation when nothing can be asked.

   An answer goes back through step 3 with `clarification`. The admin never
   retypes the rule.

### Where a question can come from

| Source | Example | What it really is | What happens now |
|---|---|---|---|
| Model, `ambiguous`, with readings | "only 12th can use the physics lab in the afternoon" | Real ambiguity: two timetables | The readings become buttons |
| Model, `ambiguous`/`too_vague`, "which class?" when none is named | R044 "Both PE periods can't be on the same day" | Parser defect: the standard reading is "every class" | Answered automatically and read again; the summary is shown for confirmation |
| Model, "firm rule or preference?" | | Parser defect: a rule is firm unless softened | Answered automatically |
| Model, "which teachers?" for a rule about "teachers" | | Parser defect | Answered automatically ("every teacher") |
| Model, `unknown_reference` | "Shrama is off Monday" | Real: a name with no match | Names the unmatched word; offers matches only when the school's data has one |
| Model, `not_supported` with a question | R158 "cbse practicals jan 20 - feb 10…" asked "would you like a weekly rule instead?" | System limitation: no answer can make it enforceable | Question removed; plain explanation; "Nothing was saved" |
| Model, `not_a_rule` with a vague question | R026 "Is there a scheduling rule you'd like to set?" | Vague question | Question removed. If the sentence has a clock time (R004 "leaves at 12:30"), it asks which period that is instead |
| Model, generic question ("Can you clarify?") | | Vague question | Removed. Kept only if there are readings to choose from |
| `_sanity`, periods named but not kept | "PE periods 1 and 2" read as "no PE at all" | Real ambiguity | "Should PE be only in periods 1 and 2, or never in periods 1 and 2?" with both as buttons |
| `_sanity`, a ban on every period | | Real: the rule as read can't be timetabled | "Which periods should Mrs. Rao be allowed in?" with an answer box |
| Validator, twice | | Parser defect | `parser_failed`: "We couldn't turn this into a rule this time. Nothing was saved…" (it used to say "may not be supported yet", a claim nobody had checked) |
| Exception anywhere while interpreting | | Our failure | `parser_failed`, logged with the sentence. It used to be a 500 |
| AI unavailable | | Our failure | 503: "We can't read rules right now. Nothing was saved. Please try again in a minute." |
| Splitter | two rules in one message | Product behaviour | "Your message has N separate rules. Add them all and each one is read on its own. Any rule we can't be sure about comes back to you to check." |
| Frontend copy | | | Headings rewritten in plain words (section 4) |

## 2. Supported rule types

Every row is checked by `backend/tests/test_rule_coverage.py`, and each type
must pass all three of these on a pinned board:

- **Enforced:** a timetable that breaks the rule is impossible, and one that
  keeps it is possible.
- **Checked:** the "rules broken" checker agrees with the solver on both
  timetables.
- **Readable:** the summary names every subject, teacher and class in the
  rule, with no parser words.

A further test fails if a form, or a kind of consequence, is added to the rule
model without a row here.

**Result: 38 of 38 types enforced, checked and readable.** This covers all 7
forms, all 6 consequence kinds for "if … then", and all 5 "different …"
counts.

| Family | Types |
|---|---|
| Bans | A subject on a day · a teacher's day off · the first/last period · a teacher with a class |
| Requirements and caps | A subject in a period · per teacher per day · one teacher per week · an exact weekly count · other subjects · each subject per day |
| "Different …" counts | Subjects per day · one teacher for a subject · classes per day · days used · period positions used · "some day of the week" (light day, day off) |
| In a row | Periods in a row · the same subject in a row · always in blocks · a set number of doubles |
| Next to each other | Not straight after · never next to each other · a gap of N periods · straight after · earlier in the day · not on days in a row |
| Same day / same time | Different days · at the same time (combined sections, electives) |
| Spread and stretch | Spread across the week · within N periods in a row · no free periods in between |
| If … then | Then a count · a "different" count · periods in a row · not straight after · not at the same time · a stretch · a spread |

### Gaps found and fixed (parsed, shown as applied, not enforced)

- **"If … then" with any consequence other than a plain count:** the rule was
  accepted and marked applied, but the solver did nothing.
  `constraint_ir_compiler._conditional` now compiles every consequence form,
  gated on the condition.
- **"If … then" with a "different subjects" consequence:** counted periods
  instead of subjects. Fixed by the same change.
- **A condition that holds with none of its lessons**, such as "at most 0 Art
  that day": skipped by the solver. It now applies, in the solver and the
  checker alike.
- **An "exactly N" condition:** under-enforced, because it was only reified
  one way. It is now reified both ways.
- **A condition using "some day":** silently ignored. It is now refused at
  validation, so the model either rephrases or reports it as unsupported.
- **The "spread across the week" checker** ignored empty days, so three on
  Monday and none on Tuesday showed as kept while the solver enforced it. The
  checker now counts every school day.

### Summaries that hid or reversed the meaning (fixed)

- "No teacher has periods on at least one day" → **"Every teacher has at least one day with no periods."**
- "Every teacher has at most 4 periods in periods 1, 2, 3, 4 or 5" lost "on any day", so it read as a weekly total → now **"… on any day."**
- Clearer wording, with the same meaning in full:
  - "every class has at most 1 period of each subject";
  - "no subject runs more than 2 periods back to back";
  - "always come in blocks of 2 back to back, never one on its own";
  - "On any day when Priya has at least 1 Grade 12 period, Priya has at most 5 periods that day";
  - "has a lesson in every period (no free periods)";
  - "the busiest and the quietest day differ by at most 1 period";
  - "All Grade 9 Science periods are taught by one teacher".

### Safeguards kept, and one tightened

- **Single rules (unchanged):** a reading saves straight away only when every
  name it uses is in the sentence and no check corrected it. Anything read
  with an answer, including an automatic standard answer, is shown first.
- **Pasted lists (`/batch`, tightened):** a reading that rests on a guessed
  name, or that a check corrected, is no longer saved unseen. It is handed
  back as "Please check this one on its own. We read it as: …". When the
  parser asked a question, the older nine-type parser no longer saves its own
  guess either. That fallback now runs only when the AI gave no reading at
  all.

## 3. Not supported, said plainly

For these the admin is told "Rivelle can't apply this kind of rule yet",
"Nothing was saved, and your timetable will not change", and is not asked
anything:

- **Rooms, labs, halls and equipment:** which room a lesson uses, capacity,
  shared spaces, moving between blocks. Rooms are assigned after the
  timetable is fixed.
- **Calendar dates:** date ranges, exam weeks, alternate Saturdays,
  day-order cycles. The timetable is a weekly pattern.
- **Groups of students inside a section.**
- **Rule priorities and violation budgets**, such as "ok if 2 or 3 sections
  break it".
- **Things to minimise rather than limit**, such as "as few separate PE
  stretches as possible", and **one group lighter than the rest**, such as
  "Friday lighter than Mon–Thu".
- **Theory and practical of one subject**, when the school hasn't added the
  practical as its own subject.
- **A teacher's "own class"**, such as "class teachers take the first period
  in their class". There is no class-teacher relation in the rule model.
- **A condition on a block**, such as "if 10A's Maths double is on Monday …".
- **Two rules in one sentence that one rule can't say**, such as "No PE on
  Saturday or in the last period". The admin is told to add each part as its
  own rule, and half of it is never dropped.

## 4. What the admin sees, word for word

| Outcome | Heading | Then |
|---|---|---|
| Rule read | "This is the rule we will apply" | the summary · "Check it carefully. Nothing is saved until you say yes." |
| Name not known (in a rule) | | "“Priya” isn't in your school's data, so this rule can't be saved yet." + "Did you mean: [Priya Sharma]", or "Add it on the Data tab, or reword the rule with a name you already have." |
| several | "Your message has more than one rule" | the rules found · **Add all N** |
| ambiguous | "This rule can mean more than one thing" | explanation · question · a button per reading · answer box |
| too_vague | "We need one more detail" | explanation · question · answer box |
| unknown_reference | "We don't know one of the names" | "“X” isn't a teacher, subject or class in your school's data." · "Did you mean …?" with buttons, or "Who or what is “X”? If it's new, add it on the Data tab first." |
| not_supported | "Rivelle can't apply this kind of rule yet" | explanation · "Nothing was saved, and your timetable will not change. You can add the parts Rivelle can apply as separate rules." |
| not_a_rule | "This doesn't look like a timetable rule" | explanation · "Nothing was saved. Rules say when lessons can or can't happen, or how many a teacher or class gets." |
| contradictory | "This rule contradicts itself" | explanation · "Nothing was saved. Reword it so it asks for one thing." |
| parser_failed | "Something went wrong on our side" | "We couldn't turn this into a rule this time. Nothing was saved. Try saying it a little differently, or as two shorter rules. We've noted it so we can fix it." |

Explanations, questions and readings that come from the model pass through
`rule_questions.plain`. It strips field names and code fragments such as
"(block_size=2)", and words like "scope", "selector" and "constraint". Each
substitution is logged so the prompt can be fixed at the source.

## 5. What is measured, and what isn't

- **Solver side (measured, with every test run):** 38 of 38 supported rule
  types are enforced, checked and summarised readably
  (`tests/test_rule_coverage.py`).
- **Question policy and wording (measured, with every test run):**
  `tests/test_rule_questions.py` covers which outcomes ask, standard
  answers, name suggestions, plain words, choices, answers sent with the
  sentence, crashes reported as ours, and pasted lists. The language model is
  stubbed in these tests.
- **Reading sentences correctly (the language model's part) — not
  re-measured after these changes.** It needs the Anthropic key:

  ```
  cd backend
  python scripts/eval_ir_parser.py --check          # 170 catalogue rules, prints every summary
  python scripts/eval_rule_behaviour.py             # compares what the solver does
  ```

  The last recorded run, `docs/research/eval-run-6.tsv`, read 104 of 170
  catalogue rules into a rule and asked or declined on 66. Of those 66, 34
  were rules Rivelle genuinely can't apply, mostly rooms and dates. The
  question changes above target the rest: R044, R004, the not_supported and
  not_a_rule questions, and generic questions. Their effect on that number
  should be re-measured with the commands above before it is quoted.
