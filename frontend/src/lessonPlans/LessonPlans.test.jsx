import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import MyLessonPlans from './MyLessonPlans'
import ReviewLessonPlans from './ReviewLessonPlans'

const api = vi.hoisted(() => ({
  listLessonPlans: vi.fn(),
  createLessonPlan: vi.fn(),
  updateLessonPlan: vi.fn(),
  deleteLessonPlan: vi.fn(),
  uploadLessonPlanFile: vi.fn(),
  deleteLessonPlanFile: vi.fn(),
  downloadLessonPlanFile: vi.fn(),
  reviewLessonPlan: vi.fn(),
}))
vi.mock('../api', () => ({ api }))

const TEACHERS = [{ id: 10, name: 'Mrs. Rao' }, { id: 11, name: 'Mr. Khan' }]
const plan = (over = {}) => ({
  id: 1, school_id: 1, teacher_id: 10, teacher_name: 'Mrs. Rao', title: 'Fractions, week 3',
  date_from: '2026-12-14', date_to: '2026-12-18', content: 'Mon: intro to halves', status: 'submitted',
  reviewer_comment: null, reviewed_by_name: null, reviewed_at: null, files: [], is_mine: true, ...over,
})
const FILE = { id: 7, filename: 'plan.pdf', content_type: 'application/pdf', size_bytes: 2048 }

beforeEach(() => {
  vi.clearAllMocks()
  api.listLessonPlans.mockResolvedValue([])
})

describe("a teacher's lesson plans", () => {
  it('says when none have been handed in, and asks only for their own plans', async () => {
    render(<MyLessonPlans schoolId={1} teachers={TEACHERS} me={TEACHERS[0]} />)
    expect(await screen.findByText(/haven't handed in a lesson plan/)).toBeInTheDocument()
    expect(api.listLessonPlans).toHaveBeenCalledWith(1, { mine: true })
  })

  it('shows each plan with its status and the reviewer\'s comment when changes are asked for', async () => {
    api.listLessonPlans.mockResolvedValue([
      plan({ status: 'changes_requested', reviewer_comment: 'Add homework', reviewed_at: '2026-12-15T10:00:00', reviewed_by_name: 'Admin A' }),
    ])
    render(<MyLessonPlans schoolId={1} teachers={TEACHERS} me={TEACHERS[0]} />)
    expect(await screen.findByText('Fractions, week 3')).toBeInTheDocument()
    expect(screen.getByText('Changes asked for')).toBeInTheDocument()
    expect(screen.getByText('Add homework')).toBeInTheDocument()
  })

  it('opens a plan to read it and download a document', async () => {
    api.listLessonPlans.mockResolvedValue([plan({ files: [FILE] })])
    render(<MyLessonPlans schoolId={1} teachers={TEACHERS} me={TEACHERS[0]} />)
    await userEvent.click(await screen.findByRole('button', { name: /Fractions, week 3/ }))
    expect(screen.getByText('Mon: intro to halves')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /plan\.pdf/ }))
    expect(api.downloadLessonPlanFile).toHaveBeenCalledWith(1, 1, FILE)
  })

  it('hands in a written plan', async () => {
    api.createLessonPlan.mockResolvedValue(plan())
    render(<MyLessonPlans schoolId={1} teachers={TEACHERS} me={TEACHERS[0]} />)
    await userEvent.click(await screen.findByRole('button', { name: 'New lesson plan' }))
    await userEvent.type(screen.getByLabelText('Title'), 'Fractions')
    await userEvent.type(screen.getByLabelText('Write your plan'), 'Halves and quarters')
    await userEvent.click(screen.getByRole('button', { name: 'Hand in for review' }))
    await waitFor(() => expect(api.createLessonPlan).toHaveBeenCalled())
    const [school, body] = api.createLessonPlan.mock.calls[0]
    expect(school).toBe(1)
    expect(body).toMatchObject({ title: 'Fractions', content: 'Halves and quarters', teacher_id: 10 })
    expect(body.date_from).toBe(body.date_to)
    expect(api.uploadLessonPlanFile).not.toHaveBeenCalled()
    await waitFor(() => expect(api.listLessonPlans).toHaveBeenCalledTimes(2))
  })

  it('will not hand in an empty plan', async () => {
    render(<MyLessonPlans schoolId={1} teachers={TEACHERS} me={TEACHERS[0]} />)
    await userEvent.click(await screen.findByRole('button', { name: 'New lesson plan' }))
    await userEvent.type(screen.getByLabelText('Title'), 'Nothing')
    await userEvent.click(screen.getByRole('button', { name: 'Hand in for review' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Write the plan, or attach a document')
    expect(api.createLessonPlan).not.toHaveBeenCalled()
  })

  it('uploads attached documents after saving the plan', async () => {
    api.createLessonPlan.mockResolvedValue(plan({ id: 4 }))
    api.uploadLessonPlanFile.mockResolvedValue(FILE)
    render(<MyLessonPlans schoolId={1} teachers={TEACHERS} me={TEACHERS[0]} />)
    await userEvent.click(await screen.findByRole('button', { name: 'New lesson plan' }))
    await userEvent.type(screen.getByLabelText('Title'), 'Week plan')
    const doc = new File(['%PDF-1.4'], 'week.pdf', { type: 'application/pdf' })
    await userEvent.upload(screen.getByLabelText('Attach documents'), doc)
    expect(screen.getByText(/week\.pdf/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Hand in for review' }))
    await waitFor(() => expect(api.uploadLessonPlanFile).toHaveBeenCalledWith(1, 4, doc))
  })

  it('refuses a file type the school does not accept, before sending anything', async () => {
    render(<MyLessonPlans schoolId={1} teachers={TEACHERS} me={TEACHERS[0]} />)
    await userEvent.click(await screen.findByRole('button', { name: 'New lesson plan' }))
    const bad = new File(['x'], 'run.exe', { type: 'application/octet-stream' })
    await userEvent.upload(screen.getByLabelText('Attach documents'), bad, { applyAccept: false })
    expect(await screen.findByRole('alert')).toHaveTextContent('run.exe')
    expect(screen.queryByText(/to upload/)).not.toBeInTheDocument()
  })

  it('keeps the written plan and says which document failed to upload', async () => {
    api.createLessonPlan.mockResolvedValue(plan({ id: 4 }))
    api.uploadLessonPlanFile.mockRejectedValue(new Error('Uploading documents isn\'t switched on yet.'))
    render(<MyLessonPlans schoolId={1} teachers={TEACHERS} me={TEACHERS[0]} />)
    await userEvent.click(await screen.findByRole('button', { name: 'New lesson plan' }))
    await userEvent.type(screen.getByLabelText('Title'), 'Week plan')
    await userEvent.upload(screen.getByLabelText('Attach documents'), new File(['x'], 'week.pdf'))
    await userEvent.click(screen.getByRole('button', { name: 'Hand in for review' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Your lesson plan is saved, but week.pdf')
    // trying again changes the saved plan instead of making a second one
    api.updateLessonPlan.mockResolvedValue(plan({ id: 4 }))
    api.uploadLessonPlanFile.mockResolvedValue(FILE)
    await userEvent.click(screen.getByRole('button', { name: 'Save and hand in again' }))
    await waitFor(() => expect(api.updateLessonPlan).toHaveBeenCalled())
    expect(api.createLessonPlan).toHaveBeenCalledTimes(1)
  })

  it('edits a plan and takes a document off it', async () => {
    api.listLessonPlans.mockResolvedValue([plan({ status: 'approved', files: [FILE], reviewed_at: '2026-12-15T10:00:00' })])
    api.updateLessonPlan.mockResolvedValue(plan())
    render(<MyLessonPlans schoolId={1} teachers={TEACHERS} me={TEACHERS[0]} />)
    await userEvent.click(await screen.findByRole('button', { name: /Fractions, week 3/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Edit' }))
    await userEvent.click(screen.getByRole('button', { name: 'Remove plan.pdf' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save and hand in again' }))
    await waitFor(() => expect(api.deleteLessonPlanFile).toHaveBeenCalledWith(1, 1, 7))
    expect(api.updateLessonPlan).toHaveBeenCalledWith(1, 1, expect.objectContaining({ title: 'Fractions, week 3' }))
  })

  it('deletes only after a second click', async () => {
    api.listLessonPlans.mockResolvedValue([plan()])
    api.deleteLessonPlan.mockResolvedValue(null)
    render(<MyLessonPlans schoolId={1} teachers={TEACHERS} me={TEACHERS[0]} />)
    await userEvent.click(await screen.findByRole('button', { name: /Fractions, week 3/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Delete' }))
    expect(api.deleteLessonPlan).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Yes, delete it' }))
    await waitFor(() => expect(api.deleteLessonPlan).toHaveBeenCalledWith(1, 1))
  })

  it('asks who you are when your email is not on a teacher', async () => {
    render(<MyLessonPlans schoolId={1} teachers={TEACHERS} me={null} />)
    const button = await screen.findByRole('button', { name: 'New lesson plan' })
    expect(button).toBeDisabled()
    await userEvent.selectOptions(screen.getByLabelText('Which teacher are you?'), 'Mr. Khan')
    expect(button).toBeEnabled()
  })
})

describe('reviewing lesson plans', () => {
  const PLANS = [
    plan({ id: 1, title: 'Fractions', teacher_name: 'Mrs. Rao', status: 'submitted' }),
    plan({ id: 2, title: 'Algebra', teacher_id: 11, teacher_name: 'Mr. Khan', status: 'approved', reviewed_at: '2026-12-15T10:00:00' }),
    plan({ id: 3, title: 'Poems', teacher_id: 11, teacher_name: 'Mr. Khan', status: 'changes_requested', reviewer_comment: 'More detail', reviewed_at: '2026-12-15T10:00:00' }),
  ]

  it('opens on the plans waiting, with counts for each filter', async () => {
    api.listLessonPlans.mockResolvedValue(PLANS)
    render(<ReviewLessonPlans schoolId={1} />)
    expect(await screen.findByText('Fractions')).toBeInTheDocument()
    expect(screen.queryByText('Algebra')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Waiting (1)' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'All (3)' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'All (3)' }))
    expect(screen.getByText('Algebra')).toBeInTheDocument()
    expect(screen.getByText('Poems')).toBeInTheDocument()
  })

  it('filters by teacher', async () => {
    api.listLessonPlans.mockResolvedValue(PLANS)
    render(<ReviewLessonPlans schoolId={1} />)
    await userEvent.click(await screen.findByRole('button', { name: 'All (3)' }))
    await userEvent.selectOptions(screen.getByLabelText('Teacher'), 'Mr. Khan')
    expect(screen.queryByText('Fractions')).not.toBeInTheDocument()
    expect(screen.getByText('Algebra')).toBeInTheDocument()
  })

  it('approves a plan', async () => {
    api.listLessonPlans.mockResolvedValue(PLANS)
    api.reviewLessonPlan.mockResolvedValue(plan({ status: 'approved' }))
    render(<ReviewLessonPlans schoolId={1} />)
    await userEvent.click(await screen.findByRole('button', { name: /Fractions/ }))
    await userEvent.type(screen.getByLabelText('Comment for the teacher'), 'Lovely')
    await userEvent.click(screen.getByRole('button', { name: 'Approve' }))
    await waitFor(() => expect(api.reviewLessonPlan).toHaveBeenCalledWith(1, 1, 'approve', 'Lovely'))
    await waitFor(() => expect(api.listLessonPlans).toHaveBeenCalledTimes(2))
  })

  it('needs a comment to ask for changes', async () => {
    api.listLessonPlans.mockResolvedValue(PLANS)
    api.reviewLessonPlan.mockResolvedValue(plan({ status: 'changes_requested' }))
    render(<ReviewLessonPlans schoolId={1} />)
    await userEvent.click(await screen.findByRole('button', { name: /Fractions/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Ask for changes' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Say what needs to change')
    expect(api.reviewLessonPlan).not.toHaveBeenCalled()
    await userEvent.type(screen.getByLabelText('Comment for the teacher'), 'Add homework')
    await userEvent.click(screen.getByRole('button', { name: 'Ask for changes' }))
    await waitFor(() => expect(api.reviewLessonPlan).toHaveBeenCalledWith(1, 1, 'request_changes', 'Add homework'))
  })

  it('says so when nothing has been handed in', async () => {
    api.listLessonPlans.mockResolvedValue([])
    render(<ReviewLessonPlans schoolId={1} />)
    expect(await screen.findByText('No lesson plans have been handed in yet.')).toBeInTheDocument()
  })
})
