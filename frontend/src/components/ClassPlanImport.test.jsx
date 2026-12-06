import React from 'react'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

// Next until the last box, where the plans are saved.
function toTheEnd() {
  for (let i = 0; i < 20 && screen.queryByRole('button', { name: 'Next' }); i++) {
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
  }
}

const api = vi.hoisted(() => ({ classPlanPreview: vi.fn(), classPlanCommit: vi.fn(), classPlanStatus: vi.fn(), classPlanUndo: vi.fn() }))
vi.mock('../api', () => ({ api }))
import ClassPlanImport from './ClassPlanImport'
import { recentImport, onAskSam } from '../lib/samBus'

const PREVIEW = {
  summary: { classes: 2, sections: 2, subjects: 3 },
  lessons_per_week: 40,
  skipped: ['Assembly (Class 3)'],
  new_subjects: ['Civics'],
  checks: ['Anil is planned for 60 periods a week, more than the 40 lessons in your week.'],
  plan: {
    tables: [
      { id: 't0', label: 'Class 3', grade: 'Grade 3', sections: [], sections_q: 'sections:all', items: [{ id: 't0.0', raw: 'Maths', periods: 6, teachers: ['Anil'] }] },
      { id: 't1', label: 'CLASS 6-AB', grade: 'Grade 6', sections: ['A', 'B'], items: [{ id: 't1.0', raw: 'Maths', periods: 6, teachers: ['Muthu', 'Vivek'] }] },
    ],
    people: {},
  },
  questions: [
    { id: 'sections:all', text: 'These classes don’t say which sections they are for: Class 3.', options: [{ key: 'n:1', label: 'One each (A)' }, { key: 'n:2', label: 'Two each (A and B)' }], suggested: 'n:1' },
    { id: 'shared:all', text: 'Does each teacher take one section, in order?', options: [{ key: 'order', label: 'Yes' }, { key: 'either', label: 'No' }], suggested: 'order' },
  ],
}

describe('filling in every class from the allotment sheet', () => {
  it('sends the staff list with last year’s timetable when one is added', async () => {
    api.classPlanPreview.mockResolvedValue({ ...PREVIEW, questions: [], staff_listed: 62 })
    const { container } = render(<ClassPlanImport schoolId={1} withStaffList inputId="ly" />)
    const [timetable, staff] = container.querySelectorAll('input[type="file"]')
    const tt = new File(['x'], 'last year.xlsx')
    const sl = new File(['y'], 'staff list.docx')
    fireEvent.change(timetable, { target: { files: [tt] } })
    fireEvent.change(staff, { target: { files: [sl] } })
    expect(screen.getByText('Staff list: staff list.docx')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Read file' }))
    await waitFor(() => expect(api.classPlanPreview).toHaveBeenCalledWith(1, tt, sl))
    fireEvent.click(await screen.findByRole('button', { name: 'Next' }))
    expect(await screen.findByText(/matched to your staff list \(62 people\)/)).toBeInTheDocument()
  })

  it('from last year’s timetable: says so, shows the week and the new teachers, and saves with no questions', async () => {
    const preview = { ...PREVIEW, questions: [], checks: [], skipped: [], from_timetable: true,
      week: { days: [0, 1, 2, 3, 4], periods: 9 }, new_teachers: ['Deva', 'Rosee'] }
    api.classPlanPreview.mockResolvedValue(preview)
    api.classPlanCommit.mockResolvedValue({ sections: ['Grade 11 A'], subjects: [], teachers: ['Deva', 'Rosee'], requirements: 7, blocks: 0, periods: 45 })
    render(<ClassPlanImport schoolId={1} file={new File(['x'], 'last year.xlsx')} title="Start from last year’s timetable" />)
    expect(await screen.findByText(/Read as last year’s timetable/)).toBeInTheDocument()
    expect(screen.getByText(/Mon, Tue, Wed, Thu, Fri, 9 periods a day/)).toBeInTheDocument()
    // One box at a time: the teachers come next.
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(screen.getByText(/New teachers that will be added \(2\)/)).toBeInTheDocument()
    expect(screen.getByText('Rosee')).toBeInTheDocument()
    // Taken off the list, then put back, then taken off again.
    fireEvent.click(screen.getByRole('button', { name: "Don't add Rosee" }))
    expect(screen.getByText(/New teachers that will be added \(1\)/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Add Rosee back' }))
    expect(screen.getByText(/New teachers that will be added \(2\)/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: "Don't add Rosee" }))
    toTheEnd()
    fireEvent.click(screen.getByRole('button', { name: 'Fill in the plans' }))
    await waitFor(() => expect(api.classPlanCommit).toHaveBeenCalledWith(1, { ...preview.plan, skip_teachers: ['Rosee'] }, {}, 'last year.xlsx'))
    expect(await screen.findByRole('status')).toHaveTextContent('your week (45 periods)')
  })

  it('shows the breaks, bell times and blocks read from the timetable, and the version it kept', async () => {
    const preview = { ...PREVIEW, questions: [], checks: [], skipped: [], from_timetable: true,
      week: { days: [0, 1, 2, 3, 4, 5], periods: 8, day_periods: { 5: 4 }, breaks: [{ after: 2, name: 'Short Break' }, { after: 4, name: 'Lunch' }] },
      found: ['Bell times: 8:40-9:20 to 14:10-14:50, 8 periods', '3 blocks (taught to a group at once)'], new_teachers: [] }
    api.classPlanPreview.mockResolvedValue(preview)
    api.classPlanCommit.mockResolvedValue({ sections: [], subjects: [], teachers: [], requirements: 7, blocks: 3, periods: 40,
      fixed: 1, shorter: 2, kept_as_version: { version: 1, lessons: 280, not_placed: 0 } })
    render(<ClassPlanImport schoolId={1} file={new File(['x'], 'last year.pdf')} />)
    expect(await screen.findByText(/short break after period 2 and lunch after period 4/)).toBeInTheDocument()
    expect(screen.getByText(/8 periods a day \(Sat 4\)/)).toBeInTheDocument()
    expect(screen.getByText('3 blocks (taught to a group at once)')).toBeInTheDocument()
    toTheEnd()
    fireEvent.click(screen.getByRole('button', { name: 'Fill in the plans' }))
    const done = await screen.findByRole('status')
    expect(done).toHaveTextContent('1 fixed periods')
    expect(done).toHaveTextContent('shorter days for 2 grades')
    expect(done).toHaveTextContent('kept as Version 1 (280 lessons)')
  })

  it('reads the file from step 3, asks, and saves only once everything is answered', async () => {
    api.classPlanPreview.mockResolvedValue(PREVIEW)
    api.classPlanCommit.mockResolvedValue({ sections: ['Grade 3 A', 'Grade 6 A', 'Grade 6 B'], subjects: ['Civics'], teachers: [], requirements: 3, blocks: 0 })
    const onDone = vi.fn()
    const file = new File(['x'], 'allotment.xlsx')
    render(<ClassPlanImport schoolId={1} file={file} onDone={onDone} />)
    expect(await screen.findByText(/We found plans for/)).toHaveTextContent('2 classes')
    expect(api.classPlanPreview).toHaveBeenCalledWith(1, file)
    expect(screen.getByText(/Left out because they have 0 periods: Assembly/)).toBeInTheDocument()
    // Nothing to answer here, so no "Use the suggested answers".
    expect(screen.queryByRole('button', { name: 'Use the suggested answers' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))   // subjects
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))   // worth checking
    expect(screen.getByText(/Worth checking before the timetable is made/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))   // question 1
    expect(screen.getByText(/Question 1 of 2/)).toBeInTheDocument()
    // A question's Next waits for an answer.
    expect(screen.getByRole('button', { name: 'Pick an answer to go on' })).toBeDisabled()
    fireEvent.click(screen.getByLabelText(/Two each/))
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(screen.getByText(/Question 2 of 2/)).toBeInTheDocument()
    // The rest suggested: straight to the last box, keeping the answer given.
    fireEvent.click(screen.getByRole('button', { name: 'Use the suggested answers' }))
    fireEvent.click(screen.getByRole('button', { name: 'Fill in the plans' }))
    await waitFor(() => expect(api.classPlanCommit).toHaveBeenCalledWith(1, PREVIEW.plan, { 'sections:all': 'n:2', 'shared:all': 'order' }, 'allotment.xlsx'))
    expect(await screen.findByRole('status')).toHaveTextContent('3 new sections, 3 subject plans, 1 new subjects')
    expect(onDone).toHaveBeenCalled()
  })

  it('shows who had which days of a shared subject, asks how to keep it, and says how many rules it made', async () => {
    const preview = { ...PREVIEW, checks: [], skipped: [], new_subjects: [], from_timetable: true,
      plan: { people: {}, tables: [{ id: 't0', label: 'Class IV A', grade: 'Grade 4', sections: ['A'], items: [
        { id: 't0.0', raw: 'C.T', periods: 5, teachers: ['Subha', 'Deepa'],
          split: [{ name: 'Subha', periods: 3, days: [0, 1, 4] }, { name: 'Deepa', periods: 2, days: [2, 3] }] }] }] },
      questions: [{ id: 'splits:all', text: 'Last year 1 subject was shared between teachers in a class.',
        details: ['C.T in Class IV A: Subha 3 (Mon, Tue, Fri), Deepa 2 (Wed, Thu)'],
        options: [{ key: 'keep', label: 'Keep it' }, { key: 'counts', label: 'Keep only how many' }, { key: 'share', label: 'Either' }],
        suggested: 'keep', note: 'Kept as rules you can see and change on the Constraints page.' }] }
    api.classPlanPreview.mockResolvedValue(preview)
    api.classPlanCommit.mockResolvedValue({ sections: [], subjects: [], teachers: [], requirements: 1, blocks: 0, periods: 0, rules: 2 })
    render(<ClassPlanImport schoolId={1} file={new File(['x'], 'last year.xlsx')} />)
    await screen.findByText(/We found plans for/)
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(screen.getByText('C.T in Class IV A: Subha 3 (Mon, Tue, Fri), Deepa 2 (Wed, Thu)')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Use the suggested answers' }))
    expect(screen.getByText(/C.T · 5 · Subha 3 \(Mon, Tue, Fri\), Deepa 2 \(Wed, Thu\)/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Fill in the plans' }))
    await waitFor(() => expect(api.classPlanCommit).toHaveBeenCalledWith(1, preview.plan, { 'splits:all': 'keep' }, 'last year.xlsx'))
    expect(await screen.findByRole('status')).toHaveTextContent('2 rules keeping who teaches when')
  })

  it('fixed periods are ticked one by one, an ELECTIVES entry can be spelt out, and each week can be checked', async () => {
    const preview = { ...PREVIEW, checks: [], skipped: [], new_subjects: [], from_timetable: true,
      plan: { people: {}, tables: [{ id: 't0', label: 'Class IV A', grade: 'Grade 4', sections: ['A'], items: [
        { id: 't0.0', raw: 'MAT', periods: 1, teachers: ['Anita'] }] }],
        timetable: { lessons: { 'Class IV A': [
          { day: 0, period: 1, code: 'MAT', subjects: ['Maths'], teachers: ['Anita'] },
          { day: 1, period: 2, code: 'C.T', subjects: ['Class Teacher Period'], teachers: ['Subha'] }] } } },
      questions: [
        { id: 'fixed:all', text: 'These were always at the same time last year.', multi: true,
          choices: [{ key: '0', label: 'Maths in period 2 every day (Grade 4)' }, { key: '1', label: 'C.T in period 8 every day (Grade 4)' }],
          options: [{ key: 'yes', label: 'All' }, { key: 'no', label: 'None' }], suggested: 'pick:1' },
        { id: 'what:b0', text: '“ELECTIVES” in Grade 4 A doesn’t say which subjects it is.',
          options: [{ key: 'text:', label: 'These subjects, at the same time (each student takes one):', input: 'e.g. Art' },
            { key: 'later', label: 'Leave it out for now' }, { key: 'one', label: 'Keep it as one subject' }],
          suggested: 'later' }] }
    api.classPlanPreview.mockResolvedValue(preview)
    api.classPlanCommit.mockResolvedValue({ sections: [], subjects: [], teachers: [], requirements: 1, blocks: 1, periods: 0 })
    render(<ClassPlanImport schoolId={1} file={new File(['x'], 'last year.xlsx')} />)
    await screen.findByText(/We found plans for/)
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    // Only the class teacher's period is ticked to begin with, and Next isn't held up.
    expect(screen.getByLabelText('C.T in period 8 every day (Grade 4)')).toBeChecked()
    expect(screen.getByLabelText('Maths in period 2 every day (Grade 4)')).not.toBeChecked()
    fireEvent.click(screen.getByLabelText('Maths in period 2 every day (Grade 4)'))
    fireEvent.click(screen.getByLabelText('C.T in period 8 every day (Grade 4)'))
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    // A typed answer needs something typed.
    fireEvent.click(screen.getByRole('radio', { name: /These subjects/ }))
    expect(screen.getByRole('button', { name: 'Pick an answer to go on' })).toBeDisabled()
    fireEvent.change(screen.getByRole('textbox', { name: /These subjects/ }), { target: { value: 'Art, Music' } })
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    fireEvent.click(screen.getByText('What we read for each class'))
    fireEvent.click(screen.getByRole('button', { name: 'Show the week as read' }))
    const grid = screen.getByRole('table', { name: 'The week read for Class IV A' })
    expect(grid).toHaveTextContent('Subha')
    expect(grid).toHaveTextContent('C.T')
    fireEvent.click(screen.getByRole('button', { name: 'Fill in the plans' }))
    await waitFor(() => expect(api.classPlanCommit).toHaveBeenCalledWith(1, preview.plan,
      { 'fixed:all': 'pick:0', 'what:b0': 'text:Art, Music' }, 'last year.xlsx'))
  })

  it('says up front what an import changes in a school already set up, and offers to undo the last import', async () => {
    api.classPlanStatus.mockResolvedValue({
      week: { days: [0, 1, 2, 3, 4], periods: { 0: 9, 1: 9, 2: 9, 3: 9, 4: 9 } }, sections: 24, sections_with_plan: 18,
      teachers: 40, subjects: 15,
      last_import: { id: 7, file_name: 'Timetable 2025.xlsx', created_at: '2026-12-03T09:00:00Z',
        undo_until: '2026-12-04T09:00:00Z', summary: { sections: 3, teachers: 2, version: 29 } },
    })
    api.classPlanUndo.mockResolvedValue({ removed: {}, restored: 4, kept: 1 })
    const onDone = vi.fn()
    render(<ClassPlanImport schoolId={1} onDone={onDone} />)
    const says = await screen.findByRole('list', { name: 'What the import changes' })
    expect(says).toHaveTextContent('Your week is set up (Mon–Fri, 9 periods a day), so the file won’t change it')
    expect(says).toHaveTextContent('You have 24 sections (18 with a plan) and 40 teachers')
    expect(says).toHaveTextContent('undo an import for a day')
    expect(screen.getByText(/Imported “Timetable 2025.xlsx”/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Undo this import' }))
    expect(screen.getByRole('alertdialog')).toHaveTextContent('3 sections, 2 teachers, Version 29')
    api.classPlanStatus.mockResolvedValue({ week: null, sections: 0, sections_with_plan: 0, teachers: 0, subjects: 0, last_import: null })
    fireEvent.click(screen.getByRole('button', { name: 'Undo the import' }))
    await waitFor(() => expect(api.classPlanUndo).toHaveBeenCalledWith(1, 7))
    expect(await screen.findByRole('status')).toHaveTextContent('Import undone')
    expect(screen.getByRole('status')).toHaveTextContent('except 1 thing you changed again since')
    expect(onDone).toHaveBeenCalled()
    await waitFor(() => expect(screen.getByRole('list', { name: 'What the import changes' }))
      .toHaveTextContent('Your week isn’t set up yet'))
  })

  it('takes a file dropped on the box, and can ask Sam about what it read', async () => {
    api.classPlanStatus.mockResolvedValue(null)
    api.classPlanPreview.mockResolvedValue({ ...PREVIEW, questions: [] })
    render(<ClassPlanImport schoolId={1} />)
    const box = screen.getByRole('region', { name: 'Fill in every class from your file' })
    const file = new File(['x'], 'dropped.xlsx')
    fireEvent.dragOver(box, { dataTransfer: { files: [file] } })
    fireEvent.drop(box, { dataTransfer: { files: [file] } })
    expect(screen.getByText('dropped.xlsx')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Read file' }))
    await waitFor(() => expect(api.classPlanPreview).toHaveBeenCalledWith(1, file))
    const asked = vi.fn()
    const off = onAskSam(asked)
    fireEvent.click(await screen.findByRole('button', { name: 'Ask Sam about this file' }))
    expect(asked).toHaveBeenCalledWith(expect.stringMatching(/what you read in the file/))
    expect(recentImport().notes[0]).toMatch(/^Read: 2 classes, 3 subject plans/)
    off()
  })

  it('when saving is cut off on the way back, checks whether it finished and shows it as done if it did', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    api.classPlanStatus.mockResolvedValueOnce(null)
    api.classPlanPreview.mockResolvedValue({ ...PREVIEW, questions: [], checks: [], skipped: [], new_subjects: [] })
    const cut = Object.assign(new Error('The server took too long to reply.'), { status: 502, timedOut: true })
    api.classPlanCommit.mockRejectedValue(cut)
    api.classPlanStatus.mockResolvedValue({ week: null, sections: 2, sections_with_plan: 2, teachers: 3, subjects: 3,
      last_import: { id: 9, file_name: 'tt.pdf', created_at: new Date().toISOString(), undo_until: '2099-12-06T09:00:00Z', summary: {} } })
    render(<ClassPlanImport schoolId={1} file={new File(['x'], 'tt.pdf')} />)
    await screen.findByText(/We found plans for/)
    toTheEnd()
    fireEvent.click(screen.getByRole('button', { name: 'Fill in the plans' }))
    expect(await screen.findByText(/Checking whether the import finished/)).toBeInTheDocument()
    await vi.advanceTimersByTimeAsync(3100)
    expect(await screen.findByText(/^Done:/)).toBeInTheDocument()
    expect(screen.getByText(/Not what you expected\?/)).toBeInTheDocument()
    // Shown as done: the error and the Fill in the plans button are gone.
    expect(screen.queryByText(/Checking whether the import finished/)).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Fill in the plans' })).not.toBeInTheDocument()
    vi.useRealTimers()
  })

  it('says why a file can’t be used', async () => {
    api.classPlanPreview.mockRejectedValue(new Error('Couldn’t find a table for each class in this file.'))
    render(<ClassPlanImport schoolId={1} file={new File(['x'], 'staff.csv')} />)
    expect(await screen.findByText(/Couldn’t find a table for each class/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Read file' })).toBeInTheDocument()
    // Sam can explain it, from the same message.
    expect(screen.getByRole('button', { name: 'Ask Sam about this' })).toBeInTheDocument()
    expect(recentImport()).toMatchObject({ ok: false, stage: 'reading', file: 'staff.csv', error: 'Couldn’t find a table for each class in this file.' })
  })
})
