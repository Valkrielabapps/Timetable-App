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

// Twelve rows, more than the eight a staff list shows: a subject list shows all.
const ROWS = [
  { name: 'Mathematics' }, { name: 'Physics', required_room_type: 'Physics Lab' }, { name: 'Hindi Course-B' },
  { name: 'Sci' }, { name: 'Chemistry' }, { name: 'Biology' }, { name: 'Geography' }, { name: 'History' },
  { name: 'Economics' }, { name: 'Accountancy' }, { name: 'Psychology' }, { name: 'Music' },
]
const PREVIEW = {
  kind: 'subjects', total: 12, subject_count: 12, will_update: 2, sheet: 'CSV',
  read_as: ['“Subject” as subject name'], matched: [], doubtful: [], new_subjects: [],
  checks: ['“Sci” could mean more than one subject, so it’s kept as typed.'],
  rows: ROWS,
  row_notes: ROWS.map((r) => (r.name === 'Sci' ? ['“Sci” could mean more than one subject, so it’s kept as typed'] : [])),
  questions: [{
    id: 'subject:Hindi Course-B|Hindi',
    text: 'Is “Hindi Course-B” in the sheet the same subject as “Hindi”, which is already here?',
    options: [
      { label: 'Yes, the same (keep “Hindi”)', edits: [{ row: 2, field: 'name', remove: ['Hindi Course-B'], add: ['Hindi'] }],
        remember: [{ kind: 'subject', text: 'Hindi Course-B', meaning: 'Hindi' }] },
      { label: 'No, “Hindi Course-B” is a different subject', edits: [] },
    ],
  }],
  existing_subjects: ['Mathematics', 'Hindi', 'Music'],
  used_ai: true,
}

async function open(preview = PREVIEW) {
  api.bulkImportPreview.mockResolvedValue(preview)
  const { container } = render(<BulkImportPanel schoolId={1} resource="subjects" />)
  fireEvent.change(container.querySelector('input[type="file"]'), { target: { files: [new File(['x'], 's.csv')] } })
  fireEvent.click(screen.getByRole('button', { name: 'Read file' }))
  const box = await screen.findByRole('region', { name: 'Check before importing' })
  return { box, container }
}

const status = (box, row) => within(screen.getByLabelText(`Name of row ${row}`).closest('tr')).getByText(
  /Already here|New|Suggested|Left out/)

describe('importing a subject list', () => {
  beforeEach(() => vi.clearAllMocks())

  it('takes every file the reader can read', () => {
    const { container } = render(<BulkImportPanel schoolId={1} resource="subjects" />)
    const accept = container.querySelector('input[type="file"]').getAttribute('accept')
    for (const ext of ['.xlsx', '.xls', '.csv', '.docx', '.txt', '.pdf', '.jpg', '.png']) expect(accept).toContain(ext)
    expect(screen.getByText(/a PDF or a photo, in any layout/)).toBeInTheDocument()
  })

  it('shows every row, each as already here, new or a suggestion still to answer', async () => {
    const { box } = await open()
    expect(within(box).getAllByRole('textbox')).toHaveLength(12)
    expect(within(box).queryByText(/more row/)).not.toBeInTheDocument()
    expect(status(box, 1)).toHaveTextContent('Already here')
    expect(status(box, 2)).toHaveTextContent('New')
    expect(status(box, 3)).toHaveTextContent('Suggested')
    expect(within(box).getByText('Physics Lab')).toBeInTheDocument()
    expect(within(box).getByText('“Sci” could mean more than one subject, so it’s kept as typed')).toBeInTheDocument()
    // Answering Yes renames the row to the school's Hindi: now already here.
    fireEvent.click(within(box).getByLabelText('Yes, the same (keep “Hindi”)'))
    expect(screen.getByLabelText('Name of row 3')).toHaveValue('Hindi')
    expect(status(box, 3)).toHaveTextContent('Already here')
  })

  it('saves exactly the rows left ticked, as renamed', async () => {
    const { box } = await open()
    fireEvent.click(within(box).getByLabelText('No, “Hindi Course-B” is a different subject'))
    fireEvent.change(screen.getByLabelText('Name of row 4'), { target: { value: 'Science' } })
    fireEvent.click(within(box).getByLabelText('Import Psychology'))
    expect(status(box, 11)).toHaveTextContent('Left out')
    api.bulkImportCommit.mockResolvedValue({ created: 9, updated: 2, errors: [], new_subjects: [] })
    fireEvent.click(within(box).getByRole('button', { name: 'Import 11 subjects' }))
    await waitFor(() => expect(screen.getByText(/9 created, 2 updated, 1 left out by you/)).toBeInTheDocument())
    const sent = api.bulkImportCommit.mock.calls[0][2]
    expect(sent.map((r) => r.name)).toEqual(['Mathematics', 'Physics', 'Hindi Course-B', 'Science', 'Chemistry',
      'Biology', 'Geography', 'History', 'Economics', 'Accountancy', 'Music'])
    expect(sent[1]).toEqual({ name: 'Physics', required_room_type: 'Physics Lab' })
  })

  it('marks two rows renamed to one subject, and a cleared name is not imported', async () => {
    const { box } = await open({ ...PREVIEW, questions: [] })
    fireEvent.change(screen.getByLabelText('Name of row 5'), { target: { value: 'physics' } })
    expect(within(box).getAllByText('Also on another row: saved once')).toHaveLength(2)
    fireEvent.change(screen.getByLabelText('Name of row 6'), { target: { value: '  ' } })
    expect(within(box).getByRole('button', { name: 'Import 11 subjects' })).toBeEnabled()
  })

  it('says when the file was read without the AI', async () => {
    const { box } = await open({ ...PREVIEW, used_ai: false })
    expect(within(box).getByText(/Read with the built-in rules only/)).toBeInTheDocument()
  })
})
