/**
 * What the staff portal works out from a school's data: who the signed-in
 * person is, each teacher's and section's week, the cover they've been given.
 * Plain functions, no React, so they can be tested alone. Mirrors the phone
 * app (android .../data/MyCover.kt, Week.kt) so both show the same thing.
 */
import { buildRows } from '../components/timetable/lessonLogic'
import { compareNames, sortSections } from '../sorting'

export const DAY_SHORT = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
export const DAY_LONG = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']

const pad = (n) => String(n).padStart(2, '0')

/** "2026-12-21" plus n days, in local time. */
export function addDays(iso, n) {
  const [y, m, d] = iso.split('-').map(Number)
  const date = new Date(y, m - 1, d + n)
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
}

/** "Mon 21 Dec" */
export function shortDate(iso) {
  const [y, m, d] = iso.split('-').map(Number)
  const date = new Date(y, m - 1, d)
  return date.toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short' })
}

/** "Grade 6 A": how a section is named everywhere. A name that already starts with its grade stays as it is. */
export function sectionLabel(section) {
  if (!section) return ''
  const grade = (section.grade ?? '').trim()
  const name = (section.name ?? '').trim()
  if (!grade || name.toLowerCase().startsWith(grade.toLowerCase())) return name
  return `${grade} ${name}`
}

/** "Grade 6 A" -> "6 A": room for it in a small cell. */
export function shortSection(label) {
  return (label ?? '').trim().replace(/^(Grade|Class|Std\.?)\s+/i, '')
}

/** The teacher this account is: the one chosen in Settings, else the one with the same email. */
export function whoAmI(teachers, email, chosenId) {
  const chosen = teachers.find((t) => t.id === chosenId)
  if (chosen) return chosen
  const mail = (email ?? '').trim().toLowerCase()
  if (!mail) return null
  return teachers.find((t) => (t.email ?? '').trim().toLowerCase() === mail) ?? null
}

/** Days across, the school's slots down - the same layout the admin timetable uses. */
export function weekLayout(periods) {
  return buildRows(periods)
}

const lessonKey = (e) => `${e.period_id}`

/** period id -> { top, lines } for one teacher's week. */
export function teacherCells(entries, teacherId, sectionName) {
  const out = new Map()
  const mine = entries.filter((e) => e.teacher_id === teacherId || e.assistant_teacher_id === teacherId)
  const byPeriod = new Map()
  for (const e of mine) {
    const list = byPeriod.get(lessonKey(e)) ?? []
    list.push(e)
    byPeriod.set(lessonKey(e), list)
  }
  for (const [period, here] of byPeriod) {
    const sections = [...new Set(here.map((e) => shortSection(sectionName(e.class_group_id) || e.class_group_name)))]
    out.set(Number(period), { top: here[0].subject_name, lines: [sections.join(', ')].filter(Boolean) })
  }
  return out
}

/** period id -> { top, lines } for one section's week. */
export function sectionCells(entries, sectionId) {
  const out = new Map()
  const byPeriod = new Map()
  for (const e of entries.filter((x) => x.class_group_id === sectionId)) {
    const list = byPeriod.get(lessonKey(e)) ?? []
    list.push(e)
    byPeriod.set(lessonKey(e), list)
  }
  for (const [period, here] of byPeriod) {
    const first = here[0]
    const teachers = [...new Set(here.map((e) => e.teacher_name ?? 'No teacher yet'))]
    const top = first.elective_block_name && here.length > 1 ? first.elective_block_name : first.subject_name
    out.set(Number(period), { top, lines: teachers })
  }
  return out
}

/** Teachers with at least one lesson, by name (titles ignored). */
export function teachersWithLessons(teachers, entries) {
  const teaching = new Set()
  for (const e of entries) {
    if (e.teacher_id != null) teaching.add(e.teacher_id)
    if (e.assistant_teacher_id != null) teaching.add(e.assistant_teacher_id)
  }
  return teachers.filter((t) => teaching.has(t.id)).sort((a, b) => compareNames(a.name, b.name))
}

/** Sections with lessons, in the school's usual order. */
export function sectionsWithLessons(sections, entries) {
  const used = new Set(entries.map((e) => e.class_group_id))
  return sortSections(sections.filter((s) => used.has(s.id)))
}

/** One teacher's day as a list of periods with what they teach (or null when free). */
export function teacherDay(periods, entries, teacherId, day) {
  const dayPeriods = periods.filter((p) => p.day_of_week === day).sort((a, b) => a.order - b.order)
  return dayPeriods.map((period) => ({
    period,
    entries: entries.filter((e) => e.period_id === period.id && (e.teacher_id === teacherId || e.assistant_teacher_id === teacherId)),
  }))
}

/** "9:00-9:45" or "1.30 pm to 2.15 pm" in a period label -> { start: [h, m], end: [h, m] }, else null. */
const TIME = /(\d{1,2})[:.](\d{2})\s*(am|pm)?\s*(?:-|–|—|to)\s*(\d{1,2})[:.](\d{2})\s*(am|pm)?/i

export function periodTimes(label) {
  const m = TIME.exec(label ?? '')
  if (!m) return null
  const hm = (h, mi, ap, other) => {
    let hour = Number(h)
    const a = (ap || other || '').toLowerCase()
    if (a === 'pm' && hour < 12) hour += 12
    if (a === 'am' && hour === 12) hour = 0
    if (!a && hour >= 1 && hour <= 6) hour += 12
    return [hour, Number(mi)]
  }
  const start = hm(m[1], m[2], m[3], m[6])
  const end = hm(m[4], m[5], m[6], m[3])
  if (start[0] > 23 || end[0] > 23 || start[0] * 60 + start[1] >= end[0] * 60 + end[1]) return null
  return { start, end }
}

/** Every lesson [meId] covers, from the school's saved cover, soonest first. */
export function myCover({ meId, logs, periods, entries, teachers, subjects }) {
  const period = new Map(periods.map((p) => [p.id, p]))
  const section = new Map()
  for (const e of entries) section.set(e.class_group_id, e.class_group_name)
  const teacher = new Map(teachers.map((t) => [t.id, t.name]))
  const items = []
  for (const log of logs) {
    const date = log.date
    if (!date) continue
    for (const c of log.changes ?? []) {
      if (c.substituting_teacher_id !== meId) continue
      const p = period.get(c.period_id)
      items.push({
        key: `${date}:${c.period_id}:${c.class_group_id}`,
        date,
        periodId: c.period_id,
        periodLabel: p?.number != null ? `P${p.number}` : p?.label ?? '',
        order: p?.order ?? 0,
        classGroup: section.get(c.class_group_id) ?? 'A section',
        subject: (c.subject_id != null ? subjects.get(c.subject_id) : '') ?? '',
        forTeacher: teacher.get(c.absent_teacher_id) ?? '',
      })
    }
  }
  const seen = new Set()
  return items
    .filter((i) => (seen.has(i.key) ? false : seen.add(i.key)))
    .sort((a, b) => (a.date === b.date ? a.order - b.order : a.date < b.date ? -1 : 1))
}

/** Today, coming up, and the last two weeks, each only if it has something. */
export function groupCover(items, today) {
  const earliest = addDays(today, -14)
  return [
    ['Today', items.filter((i) => i.date === today)],
    ['Coming up', items.filter((i) => i.date > today)],
    ['Earlier', items.filter((i) => i.date < today && i.date >= earliest).reverse()],
  ].filter(([, list]) => list.length > 0)
}

/**
 * A Google Calendar "add event" link for a cover lesson: at the period's time
 * when the school's period label has one ("9:00-9:45"), else an all-day entry.
 */
export function calendarUrl(item, periodLabel, schoolName) {
  const times = periodTimes(periodLabel)
  const compact = item.date.replaceAll('-', '')
  let dates
  if (times) {
    const at = ([h, m]) => `${compact}T${pad(h)}${pad(m)}00`
    dates = `${at(times.start)}/${at(times.end)}`
  } else {
    dates = `${compact}/${addDays(item.date, 1).replaceAll('-', '')}`
  }
  const params = new URLSearchParams({
    action: 'TEMPLATE',
    text: `Cover: ${item.classGroup} ${item.subject}`.trim(),
    dates,
    details: `${item.periodLabel} at ${schoolName}, covering for ${item.forTeacher}. From Rivelle.`,
    location: schoolName,
  })
  return `https://calendar.google.com/calendar/render?${params.toString()}`
}
