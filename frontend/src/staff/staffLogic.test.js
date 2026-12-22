import { describe, expect, it } from 'vitest'
import {
  addDays, calendarUrl, groupCover, myCover, periodTimes, sectionCells, sectionLabel, teacherCells, teacherDay,
  teachersWithLessons, whoAmI,
} from './staffLogic'

const PERIODS = [
  { id: 1, day_of_week: 0, order: 0, number: 1, label: '9:00-9:45', kind: 'lesson' },
  { id: 2, day_of_week: 0, order: 1, number: 2, label: '9:45-10:30', kind: 'lesson' },
  { id: 3, day_of_week: 1, order: 0, number: 1, label: '9:00-9:45', kind: 'lesson' },
]
const TEACHERS = [
  { id: 10, name: 'Mrs. Rao', email: 'rao@school.edu' },
  { id: 11, name: 'Mr. Khan', email: null },
  { id: 12, name: 'Dr. Sen', email: 'sen@school.edu' },
]
const ENTRIES = [
  { id: 1, period_id: 1, class_group_id: 5, class_group_name: 'Grade 3 A', subject_id: 1, subject_name: 'Maths', teacher_id: 10, teacher_name: 'Mrs. Rao' },
  { id: 2, period_id: 1, class_group_id: 6, class_group_name: 'Grade 3 B', subject_id: 1, subject_name: 'Maths', teacher_id: 10, teacher_name: 'Mrs. Rao' },
  { id: 3, period_id: 2, class_group_id: 5, class_group_name: 'Grade 3 A', subject_id: 2, subject_name: 'Science', teacher_id: 11, teacher_name: 'Mr. Khan' },
]

describe('who am I', () => {
  it('uses the teacher chosen in Settings first', () => {
    expect(whoAmI(TEACHERS, 'rao@school.edu', 11).id).toBe(11)
  })
  it('else matches the account email, ignoring case and spaces', () => {
    expect(whoAmI(TEACHERS, ' SEN@school.edu ', null).id).toBe(12)
  })
  it('is nobody when nothing matches', () => {
    expect(whoAmI(TEACHERS, 'x@y.com', null)).toBeNull()
    expect(whoAmI(TEACHERS, null, 999)).toBeNull()
  })
})

describe('section names', () => {
  it('puts the grade in front, once', () => {
    expect(sectionLabel({ grade: 'Grade 6', name: 'A' })).toBe('Grade 6 A')
    expect(sectionLabel({ grade: 'Grade 6', name: 'Grade 6 A' })).toBe('Grade 6 A')
    expect(sectionLabel({ grade: null, name: 'A' })).toBe('A')
  })
})

describe('weeks', () => {
  const name = (id) => ({ 5: 'Grade 3 A', 6: 'Grade 3 B' })[id]
  it("shows a teacher's sections together in one cell", () => {
    const cells = teacherCells(ENTRIES, 10, name)
    expect(cells.get(1)).toEqual({ top: 'Maths', lines: ['3 A, 3 B'] })
    expect(cells.has(2)).toBe(false)
  })
  it("shows a section's lesson with its teacher", () => {
    const cells = sectionCells(ENTRIES, 5)
    expect(cells.get(1)).toEqual({ top: 'Maths', lines: ['Mrs. Rao'] })
    expect(cells.get(2)).toEqual({ top: 'Science', lines: ['Mr. Khan'] })
  })
  it('lists only teachers who teach', () => {
    expect(teachersWithLessons(TEACHERS, ENTRIES).map((t) => t.name)).toEqual(['Mr. Khan', 'Mrs. Rao'])
  })
  it("builds a teacher's day, free periods included", () => {
    const day = teacherDay(PERIODS, ENTRIES, 10, 0)
    expect(day.map((d) => d.entries.length)).toEqual([2, 0])
  })
})

describe('period times', () => {
  it('reads 24-hour and am/pm labels', () => {
    expect(periodTimes('9:00-9:45')).toEqual({ start: [9, 0], end: [9, 45] })
    expect(periodTimes('1.30 pm to 2.15 pm')).toEqual({ start: [13, 30], end: [14, 15] })
    expect(periodTimes('Period 3')).toBeNull()
    expect(periodTimes('10:30-9:45')).toBeNull()
  })
})

describe('my cover', () => {
  const logs = [
    { id: 1, date: '2026-12-22', changes: [
      { period_id: 2, absent_teacher_id: 11, substituting_teacher_id: 10, class_group_id: 5, subject_id: 2 },
      { period_id: 2, absent_teacher_id: 11, substituting_teacher_id: null, class_group_id: 6, subject_id: 2 },
    ] },
    { id: 2, date: '2026-12-10', changes: [{ period_id: 1, absent_teacher_id: 12, substituting_teacher_id: 10, class_group_id: 6, subject_id: 1 }] },
    { id: 3, date: '2026-11-01', changes: [{ period_id: 1, absent_teacher_id: 12, substituting_teacher_id: 10, class_group_id: 6, subject_id: 1 }] },
    { id: 4, date: null, changes: [{ period_id: 1, absent_teacher_id: 12, substituting_teacher_id: 10, class_group_id: 6 }] },
  ]
  const subjects = new Map([[1, 'Maths'], [2, 'Science']])
  const items = myCover({ meId: 10, logs, periods: PERIODS, entries: ENTRIES, teachers: TEACHERS, subjects })

  it("lists only lessons given to me, soonest first, skipping undated and uncovered ones", () => {
    expect(items.map((i) => i.date)).toEqual(['2026-11-01', '2026-12-10', '2026-12-22'])
    expect(items[2]).toMatchObject({ periodLabel: 'P2', classGroup: 'Grade 3 A', subject: 'Science', forTeacher: 'Mr. Khan' })
  })
  it('groups today, coming up and the last two weeks; older cover is dropped', () => {
    const groups = groupCover(items, '2026-12-22')
    expect(groups.map(([title, list]) => [title, list.length])).toEqual([['Today', 1], ['Earlier', 1]])
    expect(groupCover(items, '2026-12-01').map(([t]) => t)).toEqual(['Coming up'])
  })
})

describe('calendar link', () => {
  const item = { date: '2026-12-22', periodLabel: 'P2', classGroup: 'Grade 3 A', subject: 'Science', forTeacher: 'Mr. Khan' }
  it("is at the period's time when the label has one", () => {
    const url = new URL(calendarUrl(item, '9:45-10:30', 'Sunrise School'))
    expect(url.searchParams.get('dates')).toBe('20261222T094500/20261222T103000')
    expect(url.searchParams.get('text')).toBe('Cover: Grade 3 A Science')
  })
  it('is an all-day entry otherwise, ending the next day', () => {
    const url = new URL(calendarUrl(item, 'Period 2', 'Sunrise School'))
    expect(url.searchParams.get('dates')).toBe('20261222/20261223')
  })
  it('steps over month ends', () => {
    expect(addDays('2026-12-31', 1)).toBe('2027-01-01')
    expect(addDays('2026-03-01', -1)).toBe('2026-02-28')
  })
})
