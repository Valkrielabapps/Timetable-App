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

## Support

- support@rivelletimetables.com, usually a reply within one working day.
- The Support page has the FAQ.
