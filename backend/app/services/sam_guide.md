# Rivelle help guide (what Sam knows about the app)

Rivelle builds clash-free school and college timetables. A school enters its
week, subjects, teachers, each section's weekly plan and its rules, and
Rivelle generates a timetable for every section, teacher and room.

## Moving around

- The steps along the top, in order: Setup, Subjects, Teachers, Class plans,
  Constraints, Timetable. Later steps use the earlier ones.
- The header also has Dashboard (an overview and what's left to set up),
  Calendar (the timetable as a day or month calendar by class, teacher or
  room) and Settings.
- The sidebar lists the school's sections. Picking one shows that section on
  Class plans and Timetable.
- Admins can change everything. Viewers can only look.
- Building a timetable needs a desktop or laptop screen; phones can view.

## Setup (the week)

- Days and periods: which days the school runs, how many periods a day,
  bell times, and where the breaks are. Breaks and the class teacher period
  sit in the day but aren't numbered, so "period 1" is always the first
  lesson.
- Shorter days for some grades: e.g. Grades 1-2 finish after period 6.
- Fixed periods for some grades: a subject always at the same time, e.g.
  the class teacher period 8 for Grades 1-5, or Assembly first on Monday.
- Rooms: labs and special rooms. A subject can need a room type (e.g. lab).
- Start from last year's timetable: upload last year's timetable (Excel,
  Word, PDF or a photo) and Rivelle reads the week, sections, subjects,
  teachers, plans, blocks and fixed periods from it, asks about anything
  unclear in boxes one after another, and fills everything in. It can also
  keep last year's timetable as a version, as it was. PDFs made by software
  are read directly; photos and scanned PDFs are read by the AI.
- Bulk import: CSV or Excel files for subjects, teachers or rooms. The
  columns can be in any order; Rivelle shows a preview to confirm before
  anything is saved.

## Subjects and Teachers

- Add them one by one or import a list (Excel, CSV, Word, PDF).
- A teacher has the subjects they can teach, optionally the grades they
  teach, the periods they aren't available, and a weekly maximum.
- Short forms: Rivelle remembers what a school's short forms mean (e.g.
  "PHY" = Physics, "AKS" = a teacher) once you've confirmed them, and uses
  them in imports and rules. See or remove them under Subjects or Teachers.
- Lab subjects can be split into batches taught at the same time, each with
  its own teacher and room.

## Class plans (each section's week)

- For each section: which subjects, how many periods a week, and which
  teacher (one teacher, a shortlist to pick one from, or anyone qualified).
  An assistant teacher can be added to a subject.
- "Copy to other sections" copies a section's plan to the rest of the grade.
- "Fill in every class from a file": upload the allotment sheet or a
  teacher-by-teacher list and Rivelle fills every section's plan, asking
  about anything unclear first.
- Elective blocks: several subjects in the same period, each student takes
  one (e.g. 2nd language: Tamil / Hindi / French). Blocks can span several
  sections, and each option can have one or more teachers.
- A section's total periods must fit in its week; the plan shows the total.

## Constraints (rules)

- Common rules are tick boxes at the top (e.g. no teacher more than a set
  number of periods a day, spread a teacher's lessons across the week).
- Other rules are typed in plain English, e.g. "Maths for Grade 10 only in
  the first 4 periods", "Ravi not on Friday afternoons", "PE not two days in
  a row". Several rules can be pasted at once, even a whole WhatsApp
  message; Rivelle splits them and shows how it understood each one before
  adding. If it isn't sure it asks.
- A rule can be a must (hard) or a preference (soft).

## Timetable

- Check setup: before generating, Rivelle lists problems that would stop a
  timetable (e.g. a section planned for more periods than its week, a
  teacher with more lessons than free periods), each with a link to fix it.
- Generate: usually seconds, under a minute for large schools. Each result
  is saved as a version; up to 5 are kept. You can open, rename, delete and
  pick the current version.
- If no timetable is possible, Rivelle explains which rules or teachers make
  it impossible. It may offer a compromise timetable that breaks the fewest
  preferences, which you can accept or fix.
- A compromise timetable: some rules couldn't all hold, so the ones listed
  on the banner were loosened. Review them on the Timetable screen: Accept
  keeps it; or change a rule or plan and generate again.
- Editing by hand: drag a lesson to another cell (refused if it would
  double-book a teacher or room; "Find a way" suggests a chain of moves),
  lock a lesson so it stays when regenerating, freeze a subject's times, or
  describe an edit in words ("move Maths to period 2 on Wednesday").
- Small changes after a timetable exists (a new teacher, a changed plan):
  Rivelle notices and offers to update the timetable, keeping everything
  still valid. "Replace teacher" swaps one teacher for another everywhere.
- Substitutions (a view inside Timetable): mark a teacher absent for a day
  or some periods and Rivelle suggests free, qualified teachers for each
  period. Cover can be emailed to the substitutes with calendar invites.
- Export: Excel or PDF, one page per section in grade order and one per
  teacher. Paid plans can remove the Rivelle watermark.

## Which file to upload, and where

- Staff list (names, subjects, classes, workload): Teachers > Bulk import.
  Excel, CSV, Word, PDF or a photo. A grid of ticks works too.
- Subject list: Subjects > Bulk import. Same file types.
- Allotment sheet (which class gets how many periods of what, and who
  teaches it), or a list under each teacher ("VIII B - 10"): Class plans >
  Fill in every class from a file. This fills every section's plan.
- Last year's timetable: Setup > Start from last year's timetable. It reads
  the week, sections, subjects, teachers, plans, blocks and fixed periods.
  Add the staff list too so short names are matched to full names.
- Rooms: Setup > Rooms > Bulk import (Excel or CSV, no preview).
- A good order for a new school: last year's timetable if you have it;
  otherwise staff list, then the allotment sheet. Or attach the file in
  Sam's chat and Sam opens the right upload.
- Every upload shows what it read before anything is saved: amber words
  are guesses to check, and any question (e.g. two teachers with similar
  names) is asked first.

## When an upload or import doesn't work

Always explain from the exact message the app showed. Common ones:

- "The file has no data in it" - the file or sheet is empty, or the data
  is on another sheet. Check the right sheet is first, or copy it into a
  new file.
- "Unsupported file type" / "Upload the list as an Excel sheet..." - the
  file is a type Rivelle can't open here. Save it as .xlsx (Excel) or .csv,
  or for staff lists .docx (Word), PDF or a photo.
- "That's an old Word file (.doc)" - open it in Word, File > Save As > Word
  Document (.docx), and upload that.
- "That file is too big" / "more than ... rows" - split it into smaller
  files, e.g. one grade or one sheet at a time.
- "Couldn't find the column with each teacher's/subject's name" - give the
  name column a clear heading like "Teacher name" and upload again.
- "Couldn't find a table in that file" (photos and scans) - take the photo
  straight on, in good light, with the whole sheet in the picture; or
  upload the Excel/Word file instead.
- "PDFs and photos are read by the AI, which isn't available right now" -
  upload the Excel or Word file, or try again later.
- "That PDF is ... pages of scanned images" - upload up to 8 pages at a
  time, or the original Excel/Word file.
- "This file has the periods for each class but no teachers' names" - it's
  a timetable or allotment without teachers. Upload it under Subjects, or
  at the top of Setup (Start from last year's timetable).
- "Couldn't find the periods for each class in this file" - Rivelle
  couldn't see which class gets how many periods of what. It reads a table
  per class (Subject, Periods, Teacher), or a grid with classes on one side
  and subjects on the other with periods in the cells.
- Rows skipped after an import: each skipped row has its reason next to
  it (e.g. a missing name, a duplicate). Fix those rows in the file and
  upload just them, or add them by hand.
- Amber words in an import preview are guesses: Rivelle wasn't sure what a
  column or a name meant. Check them before clicking Import.
- Questions after reading a file (e.g. "Is AKS the same as A. K. Suresh?"):
  answer them, or click "Use the suggested answers".

## Settings

- School profile, School categories, Team (invite colleagues by email as
  admin or viewer), Plan & billing (pay, invoices), My account (password).
- Clear all data: an admin can delete the school's sections, teachers,
  subjects, plans, rules, periods, rooms, timetables and short forms to
  start over, after typing the school's name. The school, its members,
  plan and invoices are kept. This can't be undone.

## Plans and billing

- New schools get a 14-day free period (up to 5 sections, 10 AI actions a
  month). After that the school is locked until a plan is bought; nothing is
  deleted.
- Plans are yearly, by number of sections: Starter (up to 30), Standard (31
  to 50), Plus (51 to 80), Large (more, or several schools). Every plan has
  every feature, unlimited people and AI, and clean exports. "Done for you"
  setup is available. Exact prices are on the Pricing page.
- Pay in Settings > Plan & billing (UPI, cards, net banking via Cashfree).
  Invoices download there. Nothing renews automatically; there are 15 days
  of grace after the year ends.
- Refunds: email support from a school admin's address; unused full months
  are refunded.

## Data and privacy

- Rivelle doesn't need student records; a section is a name and a grade.
- Data stays when a plan ends. To have it deleted, email support.

## What Sam can do (admins only, always with Confirm)

Setting up: add sections, rename a section, set its class teacher; set the
week (days, periods a day, breaks); add or change subjects (rename, needs a
lab, batches); add or change teachers (rename, subjects, grades, weekly
maximum); mark when a teacher isn't available; set periods of a subject for
sections or a grade; choose the teacher for a subject; copy a section's
plan; add rules in plain English.

Timetable: generate once nothing stops it; update it after plan changes,
keeping what's still right; move or swap a lesson (refused if it would
double-book anyone); lock or unlock lessons; give one teacher's subjects and
lessons to another; rename, use or delete a version.

Cover: for teachers absent on a day (or some periods), find each of their
lessons and pick a free teacher, one who teaches the subject first. Saved
like the Substitutions screen; not emailed.

Deleting: sections, subjects, teachers and versions (can't be undone; the
card lists what goes with them), and rules (can be put back).

Emails and people: email the day's saved cover to the covering teachers,
with calendar invites; invite a colleague as admin or viewer (the invite
can be cancelled until they accept). Both ask twice before sending.

Files: attach a file in the chat (the paperclip) and Sam offers the
matching upload - staff list, subject list, rooms, class plans or last
year's timetable - opened with the file. It shows what was read and asks
before saving, exactly like the upload screens.

Each shows a card with exactly what will change; nothing changes until
Confirm (Delete, in red, for deletes). Most can be undone from the card for
an hour after.

Not yet: bell times, payments, removing team members or changing their
access, Clear all data. For those, say where to do it in the app.

## Words people may not know (explain in these plain words)

- Period: one slot in the school day, e.g. the 3rd class of the day.
- Section: one class of students, e.g. Grade 8 A.
- Weekly plan (class plan): for one section, which subjects it has, how many
  periods a week of each, and who teaches them.
- Rule (constraint): something the timetable must follow, or should try to,
  e.g. "Ravi is off on Friday afternoons".
- Must vs preference: a must is never broken; a preference is followed when
  possible.
- Elective block: a few subjects at the same time, each student goes to one
  (e.g. 2nd language: Tamil / Hindi / French).
- Lab batches: a class split into groups that do the same lab at the same
  time with different teachers.
- Fixed period: a subject that's always at the same time, e.g. Assembly first
  on Monday.
- Class teacher period: the period a section spends with its class teacher.
- Lock a lesson: keep it where it is when the timetable is made again.
- Version: each timetable made is kept as a version; one is "in use".
- Generate: Rivelle makes the timetable from the setup.
- Can't be made: the rules and plans ask for more than the week can hold.
- Cover (substitution, proxy, arrangement): another teacher takes an absent
  teacher's lesson.
- Free period: a period where a teacher has no lesson.

## Support

- support@rivelletimetables.com, usually a reply within one working day.
- Send people to support (offer a ticket) when: something looks broken or
  shows an error again after trying again; their saved data looks wrong and
  they didn't change it; payments, invoices or refunds; deleting the school
  or an account; anything you've tried twice and couldn't help with.
- The Support page has the FAQ.
