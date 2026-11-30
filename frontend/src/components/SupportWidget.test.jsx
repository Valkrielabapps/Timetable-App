import React from 'react'
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../api', () => ({ api: { createSupportTicket: vi.fn(), askSam: vi.fn(), samConfirm: vi.fn(), samUndo: vi.fn(), samNext: vi.fn(() => Promise.resolve(null)), bulkImportPreview: vi.fn(), samNotes: vi.fn(), samForgetNote: vi.fn(), bulkImportTemplateUrl: vi.fn(() => '#') } }))
import { api } from '../api'
import SupportWidget from './SupportWidget'
import { act } from 'react'
import { askSam, reportImport, _resetSamBus } from '../lib/samBus'

describe('SupportWidget', () => {
  beforeEach(() => window.localStorage.clear())

  it('opens the menu with the three help options before a school exists', () => {
    render(<SupportWidget schoolId={null} />)
    fireEvent.click(screen.getByRole('button', { name: 'Open help menu' }))
    expect(screen.getByText('Raise a support ticket')).toBeInTheDocument()
    expect(screen.getByText('Help & FAQ')).toBeInTheDocument()
    expect(screen.getByText('Schedule a call')).toBeInTheDocument()
  })

  it("won't send an empty ticket", () => {
    api.createSupportTicket.mockClear()
    render(<SupportWidget schoolId={3} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.click(screen.getByText('Raise a support ticket'))
    fireEvent.click(screen.getByRole('button', { name: 'Send ticket' }))
    expect(screen.getByText('Add a subject and some details first.')).toBeInTheDocument()
    expect(api.createSupportTicket).not.toHaveBeenCalled()
  })

  it('sends the ticket with the current school and shows the confirmation', async () => {
    api.createSupportTicket.mockResolvedValue({ sent: true })
    render(<SupportWidget schoolId={3} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.click(screen.getByText('Raise a support ticket'))
    fireEvent.change(screen.getByLabelText('Subject'), { target: { value: 'Stuck' } })
    fireEvent.change(screen.getByLabelText('Details'), { target: { value: 'Generate fails' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send ticket' }))
    await waitFor(() => expect(screen.getByText('Ticket sent')).toBeInTheDocument())
    expect(api.createSupportTicket).toHaveBeenCalledWith({
      category: 'question',
      subject: 'Stuck',
      message: 'Generate fails',
      school_id: 3,
    })
  })

  it('shows the error from the server instead of claiming success', async () => {
    api.createSupportTicket.mockImplementation(() => {
      // Pre-attach a handler: vitest keeps the mock's returned promise in
      // mock.results and reports it as unhandled otherwise, even though
      // the component does catch it.
      const failed = Promise.reject(new Error('Please email support@rivelletimetables.com directly.'))
      failed.catch(() => {})
      return failed
    })
    render(<SupportWidget schoolId={3} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.click(screen.getByText('Raise a support ticket'))
    fireEvent.change(screen.getByLabelText('Subject'), { target: { value: 'Stuck' } })
    fireEvent.change(screen.getByLabelText('Details'), { target: { value: 'x' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send ticket' }))
    await waitFor(() => expect(screen.getByText('Please email support@rivelletimetables.com directly.')).toBeInTheDocument())
    expect(screen.queryByText('Ticket sent')).not.toBeInTheDocument()
  })

  it('asks Sam with the conversation and the screen, and shows the answer', async () => {
    api.askSam.mockResolvedValue({ reply: 'Go to Teachers and click **Add teacher**.', ticket: null })
    render(<SupportWidget schoolId={3} screen="teachers" />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    // Starter questions for the screen.
    fireEvent.click(screen.getByRole('button', { name: 'How do I import my staff list?' }))
    expect(await screen.findByText('Go to Teachers and click Add teacher.')).toBeInTheDocument()
    expect(api.askSam).toHaveBeenCalledWith(3, {
      messages: [{ role: 'user', content: 'How do I import my staff list?' }],
      screen: 'teachers',
      language: 'en',
    })
    // A follow-up carries the whole conversation.
    api.askSam.mockResolvedValue({ reply: 'Yes, Excel works.', ticket: null })
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'Excel too?' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(await screen.findByText('Yes, Excel works.')).toBeInTheDocument()
    expect(api.askSam.mock.calls[1][1].messages).toEqual([
      { role: 'user', content: 'How do I import my staff list?' },
      { role: 'assistant', content: 'Go to Teachers and click **Add teacher**.' },
      { role: 'user', content: 'Excel too?' },
    ])
  })

  it('turns Sam’s offer into a ticket pre-filled with the conversation', async () => {
    api.askSam.mockResolvedValue({ reply: 'I can pass this on.', ticket: { subject: 'Blank PDF export', summary: 'PDF is blank.' } })
    api.createSupportTicket.mockResolvedValue({ sent: true })
    render(<SupportWidget schoolId={3} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'My PDF is blank' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Send this to the support team' }))
    expect(screen.getByLabelText('Subject')).toHaveValue('Blank PDF export')
    expect(screen.getByLabelText('Details').value).toContain('PDF is blank.')
    expect(screen.getByLabelText('Details').value).toContain('Me: My PDF is blank')
    fireEvent.click(screen.getByRole('button', { name: 'Send ticket' }))
    await waitFor(() => expect(screen.getByText('Ticket sent')).toBeInTheDocument())
  })

  it('says so when Sam is unavailable and still offers the ticket', async () => {
    api.askSam.mockImplementation(() => {
      const failed = Promise.reject(new Error("Sam isn't available right now. You can still raise a ticket."))
      failed.catch(() => {})
      return failed
    })
    render(<SupportWidget schoolId={3} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'Help' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(await screen.findByText(/Sam isn't available right now/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Send this to the support team' })).toBeInTheDocument()
  })

  it('shows the next step and takes the user there', async () => {
    api.samNext.mockResolvedValueOnce({ stage: 'setting_up', done: 3, total: 6, next: { title: 'Add your teachers', why: 'Type them in or upload your staff list.', tab: 'entry', subView: 'teachers' } })
    const onNavigate = vi.fn()
    render(<SupportWidget schoolId={3} onNavigate={onNavigate} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    const card = await screen.findByTestId('sam-next-step')
    expect(card).toHaveTextContent('3 of 6 done')
    expect(card).toHaveTextContent('Add your teachers')
    fireEvent.click(screen.getByRole('button', { name: 'Take me there' }))
    expect(onNavigate).toHaveBeenCalledWith('entry', 'teachers')
  })

  it('sends the latest upload with the question, and offers to explain it', async () => {
    _resetSamBus()
    api.askSam.mockResolvedValue({ reply: 'Save it as .docx and upload again.', ticket: null })
    render(<SupportWidget schoolId={3} />)
    act(() => reportImport({ what: 'Teachers list', file: 'staff.doc', stage: 'reading', ok: false, error: "That's an old Word file (.doc)." }))
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.click(screen.getByRole('button', { name: "Why didn't my file upload work?" }))
    expect(await screen.findByText('Save it as .docx and upload again.')).toBeInTheDocument()
    const sent = api.askSam.mock.calls.at(-1)[1].recent_import
    expect(sent).toMatchObject({ what: 'Teachers list', file: 'staff.doc', stage: 'reading', ok: false, error: "That's an old Word file (.doc)." })
  })

  it('opens and asks when "Ask Sam about this" is pressed elsewhere', async () => {
    api.askSam.mockResolvedValue({ reply: 'Here is why.', ticket: null })
    render(<SupportWidget schoolId={3} />)
    act(() => askSam('What went wrong with my file?'))
    expect(await screen.findByText('Here is why.')).toBeInTheDocument()
    expect(screen.getByText('What went wrong with my file?')).toBeInTheDocument()
  })

  it('shows a change as a card, makes it on Confirm, and can undo it', async () => {
    api.askSam.mockResolvedValue({
      reply: 'Check these and press Confirm.', ticket: null,
      actions: [{ token: 'tok', title: 'Add 2 sections', changes: ['Add Grade 6 A', 'Add Grade 6 B'], warnings: ['Already there, so left out: Grade 6 C'], undoable: true }],
    })
    api.samConfirm.mockResolvedValue({ message: 'Added 2 sections.', details: [], undo_token: 'undo-tok', navigate: null })
    api.samUndo.mockResolvedValue({ message: 'Undone: removed 2 sections.', details: [] })
    const onDataChanged = vi.fn()
    render(<SupportWidget schoolId={3} onDataChanged={onDataChanged} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'add grade 6 A and B' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    const card = await screen.findByTestId('sam-action')
    expect(card).toHaveTextContent('Add Grade 6 A')
    expect(card).toHaveTextContent('Already there, so left out: Grade 6 C')
    expect(api.samConfirm).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))
    expect(await screen.findByText('Added 2 sections.')).toBeInTheDocument()
    expect(api.samConfirm).toHaveBeenCalledWith(3, 'tok')
    expect(onDataChanged).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }))
    expect(await screen.findByText('Undone: removed 2 sections.')).toBeInTheDocument()
    expect(api.samUndo).toHaveBeenCalledWith(3, 'undo-tok')
    expect(onDataChanged).toHaveBeenCalledTimes(2)
    // Sam is told what happened to the card next time.
    api.askSam.mockResolvedValue({ reply: 'OK.', ticket: null, actions: [] })
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'thanks' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    await screen.findByText('OK.')
    const sent = api.askSam.mock.calls.at(-1)[1].messages
    expect(sent[1].content).toContain('[Card "Add 2 sections": confirmed, then undone]')
  })

  it('cancelling a card changes nothing', async () => {
    api.samConfirm.mockClear()
    api.askSam.mockResolvedValue({ reply: 'Press Confirm.', ticket: null, actions: [{ token: 't', title: 'Add 1 subject', changes: ['Add Maths'], warnings: [] }] })
    render(<SupportWidget schoolId={3} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'add maths' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    await screen.findByTestId('sam-action')
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.getByText('Cancelled. Nothing was changed.')).toBeInTheDocument()
    expect(api.samConfirm).not.toHaveBeenCalled()
  })

  it('says why a confirmed change failed and lets the user try again', async () => {
    api.askSam.mockResolvedValue({ reply: 'Press Confirm.', ticket: null, actions: [{ token: 't', title: 'Add 1 subject', changes: ['Add Maths'], warnings: [] }] })
    api.samConfirm.mockImplementation(() => {
      const failed = Promise.reject(new Error('410 That was a while ago. Ask Sam again and confirm the new one.'))
      failed.catch(() => {})
      return failed
    })
    render(<SupportWidget schoolId={3} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'add maths' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    await screen.findByTestId('sam-action')
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))
    expect(await screen.findByText('That was a while ago. Ask Sam again and confirm the new one.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Confirm' })).toBeEnabled()
  })

  it('marks a delete in red and names the button Delete', async () => {
    api.askSam.mockResolvedValue({ reply: 'Check it.', ticket: null, actions: [{ token: 't', title: 'Delete 1 teacher', changes: ['Delete Ravi'], warnings: ["This can't be undone."], danger: true, undoable: false }] })
    render(<SupportWidget schoolId={3} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'delete ravi' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    await screen.findByTestId('sam-action')
    expect(screen.getByRole('button', { name: 'Delete' })).toHaveClass('bg-red-600')
    expect(screen.queryByRole('button', { name: 'Confirm' })).not.toBeInTheDocument()
    expect(screen.getByText("This can't be undone.")).toBeInTheDocument()
  })

  it('asks once more before sending emails', async () => {
    api.samConfirm.mockClear()
    api.askSam.mockResolvedValue({ reply: 'Check it.', ticket: null, actions: [{ token: 't', title: 'Send cover for Monday', changes: ['Email Chitra'], warnings: [], double_check: true, undoable: false }] })
    api.samConfirm.mockResolvedValue({ message: 'Sent to 1 teacher.', details: [], undo_token: null })
    render(<SupportWidget schoolId={3} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'send the cover' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    await screen.findByTestId('sam-action')
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))
    expect(api.samConfirm).not.toHaveBeenCalled()
    expect(screen.getByText(/This sends emails that can’t be taken back/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Not now' }))
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))
    fireEvent.click(screen.getByRole('button', { name: 'Yes, send' }))
    expect(await screen.findByText('Sent to 1 teacher.')).toBeInTheDocument()
    expect(api.samConfirm).toHaveBeenCalledTimes(1)
  })

  it('sends an attached file’s name with the question and opens the matching upload with it', async () => {
    api.askSam.mockResolvedValue({ reply: 'That looks like your staff list.', ticket: null, actions: [], open_import: 'teachers' })
    api.bulkImportPreview.mockResolvedValue({ rows: [], mapping: {}, columns: [], checks: [], doubtful: [], read_as: [], matched: [], new_subjects: [], questions: [] })
    render(<SupportWidget schoolId={3} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    const file = new File(['x'], 'staff 2026.xlsx', { type: 'application/vnd.ms-excel' })
    fireEvent.change(screen.getByTestId('sam-file'), { target: { files: [file] } })
    expect(screen.getByText('Attached: staff 2026.xlsx')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    const offer = await screen.findByTestId('sam-import')
    expect(offer).toHaveTextContent('Read staff 2026.xlsx as your staff list')
    const sent = api.askSam.mock.calls.at(-1)[1]
    expect(sent.attachment).toEqual({ name: 'staff 2026.xlsx', type: 'application/vnd.ms-excel', size: 1 })
    expect(sent.messages.at(-1).content).toContain('[Attached: staff 2026.xlsx]')
    fireEvent.click(screen.getByRole('button', { name: 'Open' }))
    expect(screen.getByRole('dialog', { name: 'Upload your staff list' })).toBeInTheDocument()
    await waitFor(() => expect(api.bulkImportPreview).toHaveBeenCalledWith('teachers', 3, file))
  })

  it('asks a focused question with options to tap', async () => {
    api.askSam.mockResolvedValueOnce({ reply: 'Which day is Anil away?', ticket: null, actions: [], choices: { question: 'Which day?', options: ['Today', 'Tomorrow'] } })
    render(<SupportWidget schoolId={3} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'anil sir leave' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    const chips = await screen.findByTestId('sam-choices')
    api.askSam.mockResolvedValueOnce({ reply: 'Got it, tomorrow.', ticket: null, actions: [] })
    fireEvent.click(within(chips).getByRole('button', { name: 'Tomorrow' }))
    expect(await screen.findByText('Got it, tomorrow.')).toBeInTheDocument()
    expect(api.askSam.mock.calls.at(-1)[1].messages.at(-1)).toEqual({ role: 'user', content: 'Tomorrow' })
    expect(api.askSam.mock.calls.at(-1)[1].language).toBe('en')
    expect(screen.queryByTestId('sam-choices')).not.toBeInTheDocument()
  })

  it('shows what Sam understood at the top of a change card', async () => {
    api.askSam.mockResolvedValueOnce({ reply: 'Check it.', ticket: null, actions: [{ token: 't', title: 'Add 1 subject', understood: 'You want a new subject called Hindi.', changes: ['Add Hindi'], warnings: [] }] })
    render(<SupportWidget schoolId={3} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'hindi subject add karo' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    const card = await screen.findByTestId('sam-action')
    expect(card).toHaveTextContent('What I understood: You want a new subject called Hindi.')
  })

  it('keeps the conversation after a reload, with old unconfirmed cards marked expired', async () => {
    api.askSam.mockResolvedValueOnce({ reply: 'Check it.', ticket: null, actions: [{ token: 't', title: 'Add 1 subject', changes: ['Add Maths'], warnings: [] }] })
    const first = render(<SupportWidget schoolId={3} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'add maths' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    await screen.findByTestId('sam-action')
    first.unmount()
    // A fresh page, 20 minutes later.
    const realNow = Date.now
    Date.now = () => realNow() + 20 * 60 * 1000
    try {
      render(<SupportWidget schoolId={3} />)
      fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
      expect(screen.getByText('add maths')).toBeInTheDocument()
      expect(screen.getByText(/wasn’t confirmed in time/)).toBeInTheDocument()
      expect(screen.queryByRole('button', { name: 'Confirm' })).not.toBeInTheDocument()
    } finally {
      Date.now = realNow
    }
  })

  it('links what a reply names, says where it came from, and opens the thing', async () => {
    api.askSam.mockResolvedValueOnce({
      reply: 'In your saved setup, Anil teaches Maths to Grade 8 A.', ticket: null, actions: [],
      refs: [{ type: 'teacher', id: 4, label: 'Anil' }, { type: 'section', id: 7, label: 'Grade 8 A' }],
      sources: { saved: ['Teachers'], notes: true, conversation: true },
    })
    const onOpenRef = vi.fn()
    render(<SupportWidget schoolId={3} onOpenRef={onOpenRef} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'what does anil teach' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(await screen.findByTestId('sam-source')).toHaveTextContent('From your saved data: Teachers · Sam’s notes')
    fireEvent.click(within(screen.getByTestId('sam-refs')).getByRole('button', { name: 'Open Grade 8 A' }))
    expect(onOpenRef).toHaveBeenCalledWith({ type: 'section', id: 7, label: 'Grade 8 A' })
  })

  it('says when an answer is from the conversation, not saved data', async () => {
    api.askSam.mockResolvedValueOnce({ reply: 'You said Thursday.', ticket: null, actions: [], sources: { saved: [], notes: false, conversation: true } })
    render(<SupportWidget schoolId={3} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'which day again?' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(await screen.findByTestId('sam-source')).toHaveTextContent('From our conversation and the help guide')
  })

  it('shows a note Sam saved, lets the user forget it, and lists what Sam remembers', async () => {
    api.askSam.mockResolvedValueOnce({ reply: 'I’ll remember that.', ticket: null, actions: [], notes_changed: [{ id: 5, text: 'Saturday is a half day.', action: 'remembered' }] })
    api.samForgetNote.mockResolvedValue(null)
    api.samNotes.mockResolvedValue([{ id: 6, text: 'Grade 11 has two streams.' }])
    render(<SupportWidget schoolId={3} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'saturday is half day' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(await screen.findByText('Saturday is a half day.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Forget' }))
    await waitFor(() => expect(api.samForgetNote).toHaveBeenCalledWith(3, 5))
    expect(await screen.findByText(/Forgotten:/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'What Sam remembers' }))
    expect(await screen.findByText('Grade 11 has two streams.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Back to chat' }))
    expect(screen.getByLabelText('Your question')).toBeInTheDocument()
  })

  it('shows every setup step with what is done in the next-step card', async () => {
    api.samNext.mockResolvedValueOnce({ stage: 'setting_up', done: 1, total: 6, next: { title: 'Set your school week', why: 'Pick the days.', tab: 'entry', subView: 'setup' },
      steps: [{ title: 'Add your classes and sections', done: true }, { title: 'Set your school week', done: false }] })
    render(<SupportWidget schoolId={3} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    const list = await screen.findByRole('list', { name: 'Setup steps' })
    expect(within(list).getByText('Add your classes and sections').closest('li')).toHaveClass('line-through')
  })
})
