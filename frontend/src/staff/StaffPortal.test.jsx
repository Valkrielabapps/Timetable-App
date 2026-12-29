import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import StaffPortal from './StaffPortal'

const api = vi.hoisted(() => ({
  listSchools: vi.fn(),
  listPeriods: vi.fn(),
  listTeachers: vi.fn(),
  listClassGroups: vi.fn(),
  listTimetables: vi.fn(),
  getTimetable: vi.fn(),
  listSubstitutionLogs: vi.fn(),
  getGradeCategories: vi.fn(),
  listLessonPlans: vi.fn(),
}))
vi.mock('../api', () => ({ api }))

const PERIODS = [
  { id: 1, day_of_week: 0, order: 0, number: 1, label: '9:00-9:45', kind: 'lesson' },
  { id: 2, day_of_week: 0, order: 1, number: 2, label: '9:45-10:30', kind: 'lesson' },
]
const TEACHERS = [
  { id: 10, name: 'Mrs. Rao', email: 'rao@school.edu', qualified_subject_ids: [1] },
  { id: 11, name: 'Mr. Khan', email: null, qualified_subject_ids: [2] },
]
const SECTIONS = [{ id: 5, name: 'A', grade: 'Grade 3' }]
const ENTRIES = [
  { id: 1, period_id: 1, class_group_id: 5, class_group_name: 'Grade 3 A', subject_id: 1, subject_name: 'Maths', teacher_id: 10, teacher_name: 'Mrs. Rao' },
  { id: 2, period_id: 2, class_group_id: 5, class_group_name: 'Grade 3 A', subject_id: 2, subject_name: 'Science', teacher_id: 11, teacher_name: 'Mr. Khan' },
]
const today = new Date()
const ISO = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-${String(today.getDate()).padStart(2, '0')}`
const LOGS = [{ id: 1, date: ISO, changes: [{ period_id: 2, absent_teacher_id: 11, substituting_teacher_id: 10, class_group_id: 5, subject_id: 2 }] }]

function setup({ role = 'viewer', email = 'rao@school.edu', schools } = {}) {
  api.listSchools.mockResolvedValue(schools ?? [{ id: 1, name: 'Sunrise School', role }])
  api.listPeriods.mockResolvedValue(PERIODS)
  api.listTeachers.mockResolvedValue(TEACHERS)
  api.listClassGroups.mockResolvedValue(SECTIONS)
  api.listTimetables.mockResolvedValue([{ id: 9, status: 'draft', is_current: true }])
  api.getTimetable.mockResolvedValue({ id: 9, entries: ENTRIES })
  api.listSubstitutionLogs.mockResolvedValue(LOGS)
  api.getGradeCategories.mockResolvedValue([])
  api.listLessonPlans.mockResolvedValue([])
  const onSignOut = vi.fn()
  const onOpenAdmin = vi.fn()
  render(<StaffPortal user={{ id: 1, email, name: 'Priya Rao' }} onSignOut={onSignOut} onOpenAdmin={onOpenAdmin} />)
  return { onSignOut, onOpenAdmin }
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
})

describe('the staff portal', () => {
  it('opens on the menu with a greeting, without the admin-only page for a viewer', async () => {
    setup()
    expect(await screen.findByRole('heading', { name: 'Hello, Priya' })).toBeInTheDocument()
    expect(screen.getByText('Your week, as Mrs. Rao')).toBeInTheDocument()
    expect(screen.queryByText('Make substitutions')).not.toBeInTheDocument()
    expect(screen.getByText("Teachers' timetables")).toBeInTheDocument()
    expect(screen.getByText('Class timetables')).toBeInTheDocument()
  })

  it("offers Make substitutions to an admin", async () => {
    setup({ role: 'admin' })
    expect(await screen.findByText('Make substitutions')).toBeInTheDocument()
  })

  it("shows my own timetable, matched by my email", async () => {
    setup()
    await userEvent.click(await screen.findByText('My timetable'))
    expect(await screen.findByRole('heading', { name: 'Mrs. Rao' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Week' }))
    const grid = await screen.findByRole('table', { name: "Mrs. Rao's week" })
    expect(within(grid).getByText('Maths')).toBeInTheDocument()
    expect(within(grid).queryByText('Science')).not.toBeInTheDocument()
  })

  it('lists every teacher and section week', async () => {
    setup()
    await userEvent.click(await screen.findByText("Teachers' timetables"))
    expect(await screen.findByRole('table', { name: "Mr. Khan's week" })).toBeInTheDocument()
    expect(screen.getByRole('table', { name: "Mrs. Rao's week" })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: '← Menu' }))
    await userEvent.click(await screen.findByText('Class timetables'))
    expect(await screen.findByRole('table', { name: "Grade 3 A's week" })).toBeInTheDocument()
  })

  it("shows the cover I've been given, with an add-to-calendar link", async () => {
    setup()
    await userEvent.click(await screen.findByRole('button', { name: 'Substitution' }))
    const today = await screen.findByRole('region', { name: 'Today' })
    expect(within(today).getByText('P2')).toBeInTheDocument()
    expect(within(today).getByText('Grade 3 A')).toBeInTheDocument()
    expect(within(today).getByText('for Mr. Khan')).toBeInTheDocument()
    const link = within(today).getByRole('link', { name: /Add Grade 3 A Science cover to calendar/ })
    expect(link.href).toContain('calendar.google.com')
  })

  it("asks who I am when my email isn't on a teacher, and remembers the answer", async () => {
    setup({ email: 'someone@else.com' })
    await userEvent.click(await screen.findByText('My timetable'))
    expect(await screen.findByText('Which teacher are you?')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Open Settings' }))
    await userEvent.selectOptions(await screen.findByLabelText('Which teacher are you?'), 'Mr. Khan')
    expect(localStorage.getItem('rivelle:staff-me:1')).toBe('11')
    await userEvent.click(screen.getByRole('button', { name: 'Menu' }))
    expect(await screen.findByText('Your week, as Mr. Khan')).toBeInTheDocument()
  })

  it('signs out, and switches to the admin workspace from Settings', async () => {
    const { onSignOut, onOpenAdmin } = setup({ role: 'admin' })
    await userEvent.click(await screen.findByRole('button', { name: 'Settings' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Open the admin workspace' }))
    expect(onOpenAdmin).toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Sign out' }))
    expect(onSignOut).toHaveBeenCalled()
  })

  it('asks which school when there are several', async () => {
    setup({ schools: [{ id: 1, name: 'North', role: 'viewer' }, { id: 2, name: 'South', role: 'viewer' }] })
    await userEvent.click(await screen.findByRole('button', { name: /South/ }))
    await waitFor(() => expect(api.listPeriods).toHaveBeenCalledWith(2))
    expect(await screen.findByRole('heading', { name: 'Hello, Priya' })).toBeInTheDocument()
  })

  it('says so when the account has no school', async () => {
    setup({ schools: [] })
    expect(await screen.findByText('No school yet')).toBeInTheDocument()
  })
  it('lets a teacher open their lesson plans, but not the review page', async () => {
    setup()
    expect(await screen.findByRole('heading', { name: 'Hello, Priya' })).toBeInTheDocument()
    expect(screen.queryByText('Review lesson plans')).not.toBeInTheDocument()
    await userEvent.click(screen.getByText('Lesson plans'))
    expect(await screen.findByRole('button', { name: 'New lesson plan' })).toBeInTheDocument()
    expect(api.listLessonPlans).toHaveBeenCalledWith(1, { mine: true })
  })

  it('gives an admin the review page for lesson plans', async () => {
    setup({ role: 'admin' })
    await userEvent.click(await screen.findByText('Review lesson plans'))
    expect(await screen.findByText('No lesson plans have been handed in yet.')).toBeInTheDocument()
    expect(api.listLessonPlans).toHaveBeenCalledWith(1, { mine: false })
  })
})
