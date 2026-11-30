# Sam: the assistant inside Rivelle

Sam is a layer over Rivelle's existing workflows, not a second copy of them.
It reads the school through the same services the screens use, proposes
changes as cards, and makes them only through the app's own handlers after
an admin presses Apply. The school's saved data and timetables are the
record; the conversation is not.

## Map

| Part | Where |
| --- | --- |
| Chat panel (side panel on wide screens, floating on narrow, full screen on phones) | `frontend/src/components/SupportWidget.jsx` |
| Page and import hand-off to the chat | `frontend/src/lib/samBus.js`, `AskSamButton.jsx`, `SetupCheckPanel.jsx`, `GenerationFailedDialog.jsx` |
| Plain error wording | `frontend/src/lib/samErrors.js` |
| Conversation endpoint, confirm / undo, notes, feedback, next step | `backend/app/routers/sam.py` |
| Orchestration: context, tools, the turn loop | `backend/app/services/sam.py` |
| What Sam knows about the app | `backend/app/services/sam_guide.md` |
| Change proposals and execution | `backend/app/services/sam_actions.py`, `sam_actions_more.py`, `sam_actions_comms.py` |
| Notes, setup summary, permissions, links, sources | `backend/app/services/sam_memory.py` |
| Mixed Indian-English words, honorifics, reply language | `backend/app/services/sam_language.py` |
| Action log, one-time cards, usage counts | `backend/app/services/sam_audit.py` |
| Admin view | `frontend/src/components/AdminSam.jsx`, `GET /api/admin/sam` |

## Endpoints

All under `/api/schools/{school_id}/`, all authenticated, all checked with
`require_school_access` first.

| Method and path | Who | What |
| --- | --- | --- |
| `POST sam` | any member, locked schools too | One turn: the conversation so far, the screen, the latest upload, an attached file's name and type. Returns structured parts (below). |
| `GET sam/next` | any member | The school's setup steps and the one next step, the school name and the timetable in use. Counts only, no AI. |
| `POST sam/actions/confirm` | admin | Apply a card (its signed token). |
| `POST sam/actions/undo` | admin | Undo an applied card (its undo token). |
| `GET sam/notes`, `DELETE sam/notes/{id}` | any member / admin | What Sam remembers about the school. |
| `POST sam/feedback` | any member | Helpful or not, with an optional reason. |

`POST sam` returns, besides `reply`: `actions` (cards), `choices` (a
follow-up question with options), `buttons` (next steps, each a screen),
`blocked` (changes that couldn't be prepared, with the reason), `refs`
(sections, teachers, subjects, rules and versions the reply names),
`sources` (what it was based on), `notes_changed`, `ticket` (a pre-filled
support ticket) and `open_import` (the upload to open for an attached file).
The frontend renders each part on its own; nothing is parsed out of prose
except the optional "Details:" split for Show details.

## A turn

1. **Context, kept small.** Every turn carries a short picture of the school
   (counts, plan, stage, timetable in use, a failed generate, plan changes
   not yet in the timetable), its saved setup in one line, the setup steps,
   what this user may do, the school's notes, the latest upload's messages,
   and where the user is in the app. Nothing else is sent up front.
2. **Lookups on demand.** Read-only tools fetch only what the question needs:
   `school_overview`, `setup_check`, `find_teacher`, `find_section`,
   `list_rules`, `free_teachers`, `whats_next`. Each is scoped to the one
   school the request was checked for, returns capped lists, and calls the
   existing services (the setup check, the versions service...).
3. **Intent and action are separate.** The model only ever chooses among
   fixed, typed tools; it never builds API calls. A change is a `propose_*`
   tool: the builder resolves names ("8A", "Grade 8", "Ravi sir") against
   the school, refuses what can't be done with a plain reason, and returns a
   card. Nothing changes. Applying is a separate request, made by the user.
4. **Unclear means ask.** Two teachers with one name, a missing day or
   number: builders return the choices, and Sam asks with `ask_choice`.
5. **Grounded answers.** Explanations come from tool results (the setup
   check's messages, the solver's diagnosis on a failed generate, an
   upload's own messages); Sam is told not to guess and to say when the
   reason isn't there. The `sources` line shows what an answer drew on.
6. **Limits.** At most 6 lookup rounds; each AI call times out after 25 s
   with 2 retries; the whole turn stops at 45 s with a plain message (the
   browser waits 60 s). Rate limits: 40 questions a user an hour, 300 a
   school a day, and the site-wide AI ceiling.

Responses are not streamed: answers are short, and cards, questions and
buttons need the full turn's tool results before they can be shown. The
panel shows staged progress instead ("Reading your question...",
"Checking your school's saved data...", "Still working...").

## Applying a change

1. The card's token is a JWT with its own audience: kind, data, school,
   user, a one-time id, 15 minutes.
2. Confirm checks the signature, the school, the user and that they are
   still an admin. The model has no part in this.
3. The one-time id is claimed in `sam_actions` (unique). The same card sent
   twice returns the first result with `repeated: true`; one already being
   applied gets 409.
4. The change runs through the existing router handlers (`create_class_group`,
   `update_teacher`, `copy_requirements`, `confirm_constraint`,
   `generate_timetable`, `create_substitution`, `create_invite`...), so plan
   limits, school checks and validation are the ones a click gets. IDs in
   the card data are re-checked against the school when it runs.
5. The result is logged; most come back with an undo token (1 hour), which
   is also one-time.

Long operations (generate, update) start the existing background job and
return its id; the panel polls the timetable and posts "Version 4 is ready"
or "couldn't be made" with Ask Sam why.

Sending email (cover, invites) asks twice. Deletes are red and say they
can't be undone. Payments, removing people, Clear all data and deleting a
school or account are never offered.

## What is stored, and for how long

| What | Where | Kept |
| --- | --- | --- |
| Conversations | The user's browser (localStorage), per school; up to 100 messages; files never | Until New chat or the browser is cleared |
| Cards waiting for Apply | Only in the token on the card | 15 minutes |
| Applied and undone changes: who, when, kind, the card's words (email addresses removed), result, timetable version in use | `sam_actions` | 365 days |
| Usage per school per day: questions, tokens, lookups, cards, applied, failures by kind | `sam_usage` | 400 days |
| Things the school told Sam (notes) | `sam_notes` | Until forgotten; cleared by Clear all data |
| Feedback marked not helpful (question and answer) | `problem_events`, kind `sam_feedback` | With the problem log |

Conversations are not kept on the server on purpose: the school record is
its saved data, and a chat that disagrees with it is wrong. Deleting a
school deletes its notes, action log and usage (cascade); deleting an
account keeps the school's log with the user removed. The admin data export
(`GET /api/admin/schools/{id}/data`) includes the notes, the action log and
the usage.

## Failures and monitoring

- The AI service failing, timing out or being overloaded: the user gets a
  plain message, Try again, Do it myself and support (two in a row shows
  "Sam is having trouble"). Counted as `ai_errors`.
- A lookup failing: Sam is told it couldn't look that up and says so.
  Counted as `tool_errors`; the traceback is logged.
- A change failing: the card says why and how to do it in the app.
  Counted as `action_errors`; logged with the card's id.
- Offline: the panel says so, keeps the chat, and waits.
- The admin page's Sam tab shows usage, token totals, the three failure
  counts and the latest changes; flagged answers are under Problems.

## Security

- Roles and school boundaries come from `require_school_access` on every
  endpoint; viewers get no change tools and their cards would be refused.
- Tokens are bound to the school and user and checked on the server.
- Tools read one school, return capped fields, and never return another
  school's rows; tests cover cross-school access for every route.
- What tools return, uploads' messages and anything pasted are data, not
  instructions; Sam is told so.
- Only an attached file's name and type reach Sam; the file is read by the
  existing upload, with its own preview and confirm.
- The action log keeps the card's words with email addresses removed, not
  the data it touched.

## The user journey, stage by stage

How Sam supports a school from its first visit to everyday upkeep. In
every stage the screens keep working on their own; Sam points to them,
opens them, or acts through them.

| Stage | What Sam does | Built on |
| --- | --- | --- |
| **A. First visit** | The empty panel says what Sam can do and that everything can be done on the screens too; suggested questions for the screen; the next-step card. Sam sees whether the school is new (`stage: new`) or has data, and asks what they want to do. | `next_steps`, page prompts |
| **B. Setup assessment** | Every setup step, ticked or not, with why it matters and a Take me there button; Sam says what's done, what's missing and the one next step. | `next_steps` (`steps`, `matters`), `whats_next` |
| **C. Import preparation** | Which file goes where and in what order (the guide's "Which file to upload"); attach a file and Sam opens the right upload with it. The upload shows what it read, amber guesses and its own questions, and saves only on Import. Its messages come back to the chat, and Sam explains them. | Smart imports, class-plan import, `open_file_import`, `reportImport` |
| **D. Data completion** | `find_gaps` names the records: sections with no plan or more / fewer periods than the week, teachers with no subjects or in no plan, subjects in no plan, plan subjects nobody teaches. Links open each record; cards can fill them in. | Saved data, `propose_*` setup cards |
| **E. Rules** | Plain-language rules are read by the existing rule reader; the card shows each as understood with must / preference, lists anything Rivelle can't use as not added, and flags existing rules about the same teacher, subject or section. Rules can be removed (and put back) or made stricter / looser. | Rule reader (`interpret` / `confirm`), `propose_add_rules`, `propose_delete_rules`, `propose_rule_strength` |
| **F. Readiness** | The setup check, split into "stops the timetable" and "worth a look", each with Ask Sam and Fix. After a change applied from the chat, the panel re-checks progress and says where setup stands. | `check_setup`, `SetupCheckPanel` |
| **G. Generation** | The card says what generating does; Apply starts the existing job; the chat follows it to ready / couldn't be made / ready with compromises ("What was loosened?"), with Ask Sam why on failure. | `generate_timetable`, compromise notes, the failure diagnosis |
| **H. Review and adjustment** | Questions are answered from the timetable itself (a section's or teacher's week, who's free). Moves and locks are cards showing both lessons and the version, checked like a drag; Apply uses the existing move / lock; the result says if a rule is now broken; Undo moves it back. | `find_section`, `find_teacher`, `free_teachers`, slot board, `move_slot`, `lock_slot` |
| **I. Ongoing operations** | Update the timetable after plan changes (keeping what's still right), replace a teacher, cover for absent teachers and emailing it, versions, exports explained. Returning users see "Picking up where you left off", the school and timetable in use, and Sam's notes. | `timetable_updates`, substitutions, versions, notes |

## Boundaries, behaviour and control

**Boundaries** live in one file, `backend/app/services/sam_boundaries.py`:
what Sam answers, what it prepares, what it applies (only after Apply),
what it asks about first, and what it leaves to a screen or support
(payments, team access, Clear all data, deleting the school or an account,
bell times, editing a rule's wording, anything broken). The same lists go
into Sam's instructions and to users as "What Sam can do" in the panel's
More menu (`GET sam/capabilities`), fitted to their role: a viewer is told
Sam can explain everything but only an admin can make changes.

**Behaviour** Sam is held to:

- Ambiguity: builders refuse to pick between look-alike teachers, sections,
  subjects, periods or rules and return the choices; Sam asks with options.
- Validity: Sam may only call a timetable fine, clash-free or following a
  rule on the strength of `timetable_check` - Rivelle's own check of the
  version in use (rules broken, rules added after it was made, lessons with
  no teacher, compromises, plan changes it doesn't have) - or the setup
  check, and says that's what the check found.
- Rules: `list_rules` reports, from the Constraints service itself, whether
  each rule can be enforced, clashes Rivelle found with other rules, and
  whether the timetable in use was made with it. Sam may not call a rule
  applied when it isn't; a card lists unusable rules as not added.
- Facts, suggestions and actions stay apart: facts name their source (the
  line under each answer says what it was based on), suggestions start "I'd
  suggest", changes exist only as cards.
- Uncertainty is said plainly with the one missing detail asked for; saved
  data wins over the conversation.

**Control** the user has:

- Every change is a card first: what Sam understood, the timetable it's
  about, who or what it affects (`affects`), each change, a summary (how
  many, undoable or not, sends email), and Apply / Cancel / See where.
- Deletes are red and say they can't be undone; emails ask twice.
- After Apply, the card says what happened (and what a moved lesson now
  breaks); Undo is offered for an hour.
- "Changes made" in the More menu lists the school's changes through Sam
  with who and when, marks those undone, and offers Undo to the person who
  made one while it's fresh (`GET sam/history`); after that, the screens
  or a new request to Sam put it back.

## Privacy and governance

**What may go to the AI provider (Anthropic)** is defined in
`backend/app/services/sam_privacy.py` and shown to users under More > What
Sam can do > Your data:

- Sent, only when the question needs it: the question and recent
  conversation (last 30 messages, older ones as a short record); the
  school's name and a one-line setup summary; names of sections, subjects
  and teachers, rules as written, timetable lessons (from lookups); the
  user's first name and role; an attached file's name and type; the
  school's notes to Sam.
- Never sent: email addresses and phone numbers (scrubbed from all context
  and lookup results), ID-like numbers, passwords, payment and invoice
  details, student records (Rivelle keeps none), file contents, other
  schools' data. People's own messages keep email addresses (needed to
  invite a colleague) but lose phone and ID numbers.
- Under Anthropic's commercial terms, API inputs aren't used for training.

**Minimum context**: each turn carries a few lines about the school; every
detail beyond that comes from a lookup the question triggered, scoped to
the one school and capped in size.

**Telling users**: the empty chat says that questions and the school
details they need go to the AI provider and asks people not to share phone
numbers or personal details; "Your data" lists what is and isn't sent and
what's kept; the Privacy Policy has a section 4.1 on Sam.

**Retention and deletion**

| Record | Where | Kept | Deleted by |
| --- | --- | --- | --- |
| Conversation | The user's browser, per user and school | 30 days | Clear chat, signing out, the browser |
| Notes to Sam | `sam_notes` | Until removed | An admin (Forget), Clear all data, deleting the school |
| Change log | `sam_actions` (no email addresses) | 365 days | Deleting the school |
| Usage counts | `sam_usage` (numbers only) | 400 days | Deleting the school |
| Flagged answers | `problem_events` (no email addresses or phone numbers) | With the problem log | Deleting the school |

Deleting an account removes the user from the change log, notes and
feedback (`SET NULL`); the school's records stay.

**Logs without personal data**: usage is counts only; the change log keeps
the card's words with email addresses removed; feedback is scrubbed of
email addresses and phone numbers; server log lines carry school and user
ids, never message text.

**Same boundaries as the timetable**: every Sam endpoint checks
`require_school_access`; tokens are bound to school and user; lookups read
one school; cross-school tests cover every Sam route.

**Reporting a wrong or sensitive answer**: Was this helpful? > No, with
Wrong / Unclear / Didn't help / Shared something it shouldn't / Something
else and an optional comment. "Shared something it shouldn't" reaches the
admin page's Problems list marked "Needs a look".

**Who sees what**

| | The user | Other admins | Viewers | Rivelle staff (admin page) |
| --- | --- | --- | --- | --- |
| A conversation | Yes (their own) | No | No | No |
| Changes made through Sam | Yes, Undo on their own for an hour | Yes, no Undo | Yes, no Undo | Yes |
| Notes to Sam | Yes | Yes, can Forget | Yes, read only | In the school's data export |
| Usage counts | No | No | No | Yes |
| Flagged answers | No | No | No | Yes (Problems) |
