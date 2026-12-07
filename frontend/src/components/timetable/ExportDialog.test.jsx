import React from 'react'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ExportDialog from './ExportDialog'

const api = vi.hoisted(() => ({ getGradeCategories: vi.fn() }))
vi.mock('../../api', () => ({ api }))

const SECTIONS = [
  { id: 1, grade: 'Grade 2', name: 'A' }, { id: 2, grade: 'Grade 2', name: 'B', class_teacher_id: 12 },
  { id: 3, grade: 'Grade 7', name: 'A' }, { id: 4, grade: 'Grade 7', name: 'B' }, { id: 5, grade: 'Grade 9', name: 'A' },
]
const TEACHERS = [{ id: 11, name: 'Das' }, { id: 12, name: 'Iyer' }, { id: 13, name: 'Khan' }, { id: 14, name: 'Nair' }, { id: 15, name: 'Rao' }]
// Grade 9 A has no lessons; Nair teaches nothing.
const ENTRIES = [
  { class_group_id: 1, teacher_id: 15 }, { class_group_id: 2, teacher_id: 12 },
  { class_group_id: 3, teacher_id: 11 }, { class_group_id: 4, teacher_id: 13 },
]

function open(props = {}) {
  const onExport = vi.fn()
  render(<ExportDialog schoolId={1} sections={SECTIONS} teachers={TEACHERS} entries={ENTRIES} onExport={onExport}
    onClose={vi.fn()} {...props} />)
  return { onExport, box: screen.getByRole('dialog', { name: 'Export the timetable' }) }
}

describe('the export dialog', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    api.getGradeCategories.mockResolvedValue([
      { grade: 'Grade 2', category: 'primary' }, { grade: 'Grade 7', category: 'middle' }, { grade: 'Grade 9', category: 'high' },
    ])
  })

  it('exports the whole school by default, saying how many timetables', async () => {
    const { onExport, box } = open()
    expect(within(box).getByText('4 class timetables and 4 teacher timetables')).toBeInTheDocument()
    fireEvent.click(within(box).getByRole('radio', { name: 'Excel' }))
    fireEvent.click(within(box).getByRole('button', { name: 'Download Excel' }))
    expect(onExport).toHaveBeenCalledWith('xlsx', { parts: undefined })
  })

  it('can leave out teacher timetables', () => {
    const { onExport, box } = open()
    fireEvent.click(within(box).getByLabelText('Teacher timetables'))
    expect(within(box).getByText('4 class timetables')).toBeInTheDocument()
    fireEvent.click(within(box).getByRole('button', { name: 'Download PDF' }))
    expect(onExport).toHaveBeenCalledWith('pdf', { parts: 'classes' })
  })

  it('exports a part of the school: its classes and the teachers who teach them', async () => {
    const { onExport, box } = open()
    fireEvent.click(within(box).getByRole('radio', { name: /Part of the school/ }))
    fireEvent.click(await within(box).findByLabelText(/Primary/))
    // Grade 2 A and B; Rao and Iyer (who is also 2 B's class teacher).
    expect(within(box).getByText('2 class timetables and 2 teacher timetables')).toBeInTheDocument()
    fireEvent.click(within(box).getByLabelText(/Middle/))
    fireEvent.click(within(box).getByRole('button', { name: 'Download PDF' }))
    expect(onExport).toHaveBeenCalledWith('pdf', { categories: ['primary', 'middle'], parts: undefined })
  })

  it('picks classes and teachers one by one or as a range', async () => {
    const { onExport, box } = open()
    fireEvent.click(within(box).getByRole('radio', { name: /Choose/ }))
    expect(within(box).getByRole('button', { name: 'Download PDF' })).toBeDisabled()
    fireEvent.change(within(box).getByLabelText('Classes: range from'), { target: { value: '2' } })
    fireEvent.change(within(box).getByLabelText('Classes: range to'), { target: { value: '4' } })
    fireEvent.click(within(box).getAllByRole('button', { name: 'Add range' })[0])
    fireEvent.change(within(box).getByLabelText('Search teachers'), { target: { value: 'kh' } })
    fireEvent.click(within(box).getByLabelText('Khan'))
    expect(within(box).getByText('3 class timetables and 1 teacher timetable')).toBeInTheDocument()
    fireEvent.click(within(box).getByRole('button', { name: 'Download PDF' }))
    expect(onExport).toHaveBeenCalledWith('pdf', { sections: [2, 3, 4], teachers: [13] })
  })

  it('marks classes and teachers without lessons', () => {
    const { box } = open()
    fireEvent.click(within(box).getByRole('radio', { name: /Choose/ }))
    const item = (text) => within(box).getAllByText(text).find((el) => el.tagName === 'SPAN').closest('label')
    expect(within(item('Grade 9 A')).getByText('no lessons')).toBeInTheDocument()
    expect(within(item('Nair')).getByText('no lessons')).toBeInTheDocument()
  })

  it('closes with Escape', async () => {
    const onClose = vi.fn()
    open({ onClose })
    fireEvent.keyDown(document, { key: 'Escape' })
    await waitFor(() => expect(onClose).toHaveBeenCalled())
  })
})
