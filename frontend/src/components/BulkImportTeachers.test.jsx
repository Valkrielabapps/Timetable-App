import React from 'react'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import BulkImportPanel from './BulkImportPanel'

const api = vi.hoisted(() => ({
  bulkImport: vi.fn(),
  bulkImportPreview: vi.fn(),
  bulkImportCommit: vi.fn(),
  bulkImportTemplateUrl: () => '#',
}))
vi.mock('../api', () => ({ api }))

const PREVIEW = {
  kind: 'teachers', total: 4, subject_count: 4, will_update: 1, sheet: 'Staff',
  read_as: ['“Name” as teacher’s full name'], matched: [], doubtful: [], new_subjects: [],
  checks: ['Left out, not teachers: S. Menon (Principal). Add any who do teach on the Teachers page.'],
  rows: [
    { name: 'Kavitha Rao', qualified_subjects: 'English;Hindi', qualified_grades: 'Grade 9' },
    { name: 'Asha Menon', qualified_subjects: 'English', qualified_grades: 'Grade 1;Grade 2' },
    { name: 'Ritu Verma', qualified_subjects: 'ESK' },
    { name: 'Hari Om', qualified_subjects: 'Art', qualified_grades: '' },
  ],
  row_notes: [[], ['“Primary” → Grade 1, Grade 2?'], ['“ESK” → English?'],
    ['“Pre-primary” isn’t one of the school’s grades: a new teacher would be eligible for every grade']],
  questions: [{
    id: 'meaning:ESK', text: 'Is “ESK” “English”?',
    options: [
      { label: 'Yes', edits: [{ row: 2, field: 'qualified_subjects', remove: ['ESK'], add: ['English'] }] },
      { label: 'No, keep “ESK” as its own subject', edits: [] },
    ],
  }],
  existing_teachers: { 'Kavitha Rao': { subjects: ['English'], grades: ['Grade 6', 'Grade 7', 'Grade 8'], email: '', max_periods_per_week: 30 } },
  used_ai: true,
}

async function open() {
  api.bulkImportPreview.mockResolvedValue(PREVIEW)
  const { container } = render(<BulkImportPanel schoolId={1} resource="teachers" />)
  fireEvent.change(container.querySelector('input[type="file"]'), { target: { files: [new File(['x'], 's.xlsx')] } })
  fireEvent.click(screen.getByRole('button', { name: 'Read file' }))
  return screen.findByRole('region', { name: 'Check before importing' })
}

const rowOf = (n) => screen.getByLabelText(`Name of row ${n}`).closest('tr')

describe('importing a staff list', () => {
  beforeEach(() => vi.clearAllMocks())

  it('takes every file the reader can read', () => {
    const { container } = render(<BulkImportPanel schoolId={1} resource="teachers" />)
    const accept = container.querySelector('input[type="file"]').getAttribute('accept')
    for (const ext of ['.xlsx', '.xls', '.csv', '.docx', '.txt', '.pdf', '.jpg']) expect(accept).toContain(ext)
  })

  it('says who is new, who is already here and what the import adds for them', async () => {
    const box = await open()
    expect(within(rowOf(1)).getByText('Already here')).toBeInTheDocument()
    expect(within(rowOf(1)).getByText('adds Hindi; adds Grade 9')).toBeInTheDocument()
    expect(within(rowOf(2)).getByText('New')).toBeInTheDocument()
    expect(within(rowOf(3)).getByText('Suggested')).toBeInTheDocument()
    expect(within(box).getByText(/Left out, not teachers: S. Menon/)).toBeInTheDocument()
    expect(screen.getByLabelText('Grades of row 4')).toHaveAttribute('placeholder', 'Every grade')
  })

  it('saves exactly the rows left ticked, with the grades and subjects as corrected', async () => {
    const box = await open()
    fireEvent.click(within(box).getByLabelText('Yes'))
    expect(screen.getByLabelText('Subjects of row 3')).toHaveValue('English')
    // A band read by the AI, corrected; an unknown grade, given one.
    fireEvent.change(screen.getByLabelText('Grades of row 2'), { target: { value: 'Grade 1; Grade 2; Grade 3' } })
    fireEvent.click(within(box).getByLabelText('Import Hari Om'))
    expect(within(rowOf(4)).getByText('Left out')).toBeInTheDocument()
    api.bulkImportCommit.mockResolvedValue({ created: 2, updated: 1, errors: [], new_subjects: [] })
    fireEvent.click(within(box).getByRole('button', { name: 'Import 3 teachers' }))
    await waitFor(() => expect(screen.getByText(/2 created, 1 updated, 1 left out by you/)).toBeInTheDocument())
    expect(api.bulkImportCommit.mock.calls[0][2]).toEqual([
      PREVIEW.rows[0],
      { name: 'Asha Menon', qualified_subjects: 'English', qualified_grades: 'Grade 1; Grade 2; Grade 3' },
      { name: 'Ritu Verma', qualified_subjects: 'English' },
    ])
  })
})
