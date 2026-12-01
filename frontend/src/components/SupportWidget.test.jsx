import React from 'react'
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../api', () => ({ api: { createSupportTicket: vi.fn(), askSam: vi.fn(), samConfirm: vi.fn(), samUndo: vi.fn(), samNext: vi.fn(() => Promise.resolve(null)), bulkImportPreview: vi.fn(), samNotes: vi.fn(), samForgetNote: vi.fn(), samFeedback: vi.fn(() => Promise.resolve(null)), samHistory: vi.fn(), samCapabilities: vi.fn(), bulkImportTemplateUrl: vi.fn(() => '#') } }))
import { api } from '../api'
import SupportWidget from './SupportWidget'
import { friendlyError } from '../lib/samErrors'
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
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }))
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
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }))
    expect(await screen.findByText('That was a while ago. Ask Sam again and confirm the new one.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Apply' })).toBeEnabled()
  })

  it('marks a delete in red and names the button Delete', async () => {
    api.askSam.mockResolvedValue({ reply: 'Check it.', ticket: null, actions: [{ token: 't', title: 'Delete 1 teacher', changes: ['Delete Ravi'], warnings: ["This can't be undone."], danger: true, undoable: false }] })
    render(<SupportWidget schoolId={3} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'delete ravi' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    await screen.findByTestId('sam-action')
    expect(screen.getByRole('button', { name: 'Delete' })).toHaveClass('bg-red-600')
    expect(screen.queryByRole('button', { name: 'Apply' })).not.toBeInTheDocument()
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
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }))
    expect(api.samConfirm).not.toHaveBeenCalled()
    expect(screen.getByText(/This sends emails that can’t be taken back/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Not now' }))
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }))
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
      expect(screen.queryByRole('button', { name: 'Apply' })).not.toBeInTheDocument()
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
    expect(await screen.findByTestId('sam-source')).toHaveTextContent('Based on your saved data (Teachers) · Sam’s notes · what you told me')
    fireEvent.click(within(screen.getByTestId('sam-refs')).getByRole('button', { name: 'Open Grade 8 A' }))
    expect(onOpenRef).toHaveBeenCalledWith({ type: 'section', id: 7, label: 'Grade 8 A' })
  })

  it('says when an answer is from the conversation, not saved data', async () => {
    api.askSam.mockResolvedValueOnce({ reply: 'You said Thursday.', ticket: null, actions: [], sources: { saved: [], notes: false, conversation: true } })
    render(<SupportWidget schoolId={3} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'which day again?' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(await screen.findByTestId('sam-source')).toHaveTextContent('Based on what you told me')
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
    fireEvent.click(screen.getByRole('button', { name: 'More' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'What Sam remembers' }))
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

  it('turns failures into words people can act on', () => {
    expect(friendlyError(new TypeError('Failed to fetch'))).toMatch(/Check your internet connection/)
    expect(friendlyError(Object.assign(new Error('timeout'), { timeout: true }))).toMatch(/internet is slow/)
    expect(friendlyError(Object.assign(new Error('429 Too many attempts'), { status: 429 }))).toMatch(/wait a few minutes/)
    expect(friendlyError(new Error('500'))).toMatch(/do it yourself in the app/)
    expect(friendlyError(new Error('503 Sam isn’t available right now.'))).toBe('Sam isn’t available right now.')
  })

  it('after a failure offers to try again, to do it yourself, and support after two in a row', async () => {
    api.samNext.mockResolvedValue({ stage: 'setting_up', done: 1, total: 6, next: { title: 'Add your teachers', why: '', tab: 'entry', subView: 'teachers' }, steps: [] })
    const fail = () => {
      const p = Promise.reject(new TypeError('Failed to fetch'))
      p.catch(() => {})
      return p
    }
    api.askSam.mockImplementationOnce(fail).mockImplementationOnce(fail).mockResolvedValueOnce({ reply: 'Back now.', ticket: null, actions: [] })
    const onNavigate = vi.fn()
    render(<SupportWidget schoolId={3} onNavigate={onNavigate} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'how do I add teachers' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    const route = await screen.findByTestId('sam-manual')
    expect(screen.getByText(/Check your internet connection/)).toBeInTheDocument()
    expect(within(route).getByRole('button', { name: 'Do it myself: Add your teachers' })).toBeInTheDocument()
    fireEvent.click(within(route).getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('Sam is having trouble right now.')).toBeInTheDocument()
    fireEvent.click(within(await screen.findByTestId('sam-manual')).getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('Back now.')).toBeInTheDocument()
    expect(screen.queryByText('Sam is having trouble right now.')).not.toBeInTheDocument()
    expect(api.askSam.mock.calls.at(-1)[1].messages.filter((m) => m.role === 'user')).toEqual([{ role: 'user', content: 'how do I add teachers' }])
  })

  it('takes feedback on an answer without getting in the way', async () => {
    api.askSam.mockResolvedValueOnce({ reply: 'Go to Teachers.', ticket: null, actions: [] })
    render(<SupportWidget schoolId={3} screen="teachers" />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'where are teachers' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    await screen.findByText('Go to Teachers.')
    fireEvent.click(screen.getByRole('button', { name: 'No' }))
    const reasons = screen.getByTestId('sam-feedback-reasons')
    fireEvent.click(within(reasons).getByRole('button', { name: 'Unclear' }))
    expect(within(reasons).getByRole('button', { name: '✓ Unclear' })).toHaveAttribute('aria-pressed', 'true')
    fireEvent.change(screen.getByPlaceholderText('Anything to add (optional)'), { target: { value: 'too short' } })
    fireEvent.click(within(reasons).getByRole('button', { name: 'Send' }))
    expect(screen.getByText('Thanks, this helps us make Sam better.')).toBeInTheDocument()
    expect(api.samFeedback).toHaveBeenCalledWith(3, { helpful: false, reason: 'unclear', comment: 'too short', question: 'where are teachers', reply: 'Go to Teachers.', screen: 'teachers' })
    // The chat carries on as normal.
    expect(screen.getByLabelText('Your question')).toBeEnabled()
  })

  it('can explain more simply, make the text bigger, and goes back to the button on Escape', async () => {
    api.askSam.mockResolvedValueOnce({ reply: 'Use the elective block.', ticket: null, actions: [] })
    render(<SupportWidget schoolId={3} />)
    const launcher = screen.getByRole('button', { name: 'Ask Sam' })
    fireEvent.click(launcher)
    fireEvent.click(screen.getByRole('button', { name: 'Larger text' }))
    expect(screen.getByRole('dialog', { name: 'Ask Sam' })).toHaveClass('sam-big')
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'languages?' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    await screen.findByText('Use the elective block.')
    api.askSam.mockResolvedValueOnce({ reply: 'Simpler now.', ticket: null, actions: [] })
    fireEvent.click(screen.getByRole('button', { name: 'Explain more simply' }))
    expect(await screen.findByText('Simpler now.')).toBeInTheDocument()
    fireEvent.keyDown(document, { key: 'Escape' })
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Ask Sam' })))
  })

  it('offers the manual way when a confirmed change fails', async () => {
    api.askSam.mockResolvedValueOnce({ reply: 'Check it.', ticket: null, actions: [{ token: 't', kind: 'add_teachers', title: 'Add 1 teacher', changes: ['Add Ravi'], warnings: [] }] })
    api.samConfirm.mockImplementationOnce(() => {
      const p = Promise.reject(new Error('400 That teacher already exists.'))
      p.catch(() => {})
      return p
    })
    const onNavigate = vi.fn()
    render(<SupportWidget schoolId={3} onNavigate={onNavigate} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'add ravi' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    await screen.findByTestId('sam-action')
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Do it in the app instead: Open Teachers' }))
    expect(onNavigate).toHaveBeenCalledWith('entry', 'teachers')
  })

  it('on a wide screen opens beside the page, stays open when going somewhere, and closes with its own button', async () => {
    const real = window.matchMedia
    window.matchMedia = (q) => ({ matches: q.includes('1024px'), addEventListener() {}, removeEventListener() {} })
    try {
      api.samNext.mockResolvedValueOnce({ stage: 'setting_up', done: 3, total: 6, next: { title: 'Add your teachers', why: '', tab: 'entry', subView: 'teachers' }, steps: [] })
      const onDockChange = vi.fn()
      const onNavigate = vi.fn()
      render(<SupportWidget schoolId={3} screen="teachers" onDockChange={onDockChange} onNavigate={onNavigate} />)
      fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
      const panel = screen.getByRole('complementary', { name: 'Ask Sam' })
      expect(panel).toHaveAttribute('data-docked', 'true')
      expect(onDockChange).toHaveBeenLastCalledWith(true)
      // Page prompts for this screen.
      expect(screen.getByRole('button', { name: 'What can I do on this page?' })).toBeInTheDocument()
      // Clicking on the page doesn't close it; going somewhere doesn't either.
      fireEvent.mouseDown(document.body)
      fireEvent.click(await screen.findByRole('button', { name: 'Take me there' }))
      expect(onNavigate).toHaveBeenCalledWith('entry', 'teachers')
      expect(screen.getByRole('complementary', { name: 'Ask Sam' })).toBeInTheDocument()
      fireEvent.click(screen.getByRole('button', { name: 'Close Sam' }))
      await waitFor(() => expect(screen.queryByRole('complementary', { name: 'Ask Sam' })).not.toBeInTheDocument())
      expect(onDockChange).toHaveBeenLastCalledWith(false)
    } finally {
      window.matchMedia = real
    }
  })

  it('keeps an unsent message when closed and opened again', async () => {
    render(<SupportWidget schoolId={3} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'half typed' } })
    fireEvent.click(screen.getByRole('button', { name: 'Close Sam' }))
    await waitFor(() => expect(screen.queryByLabelText('Your question')).not.toBeInTheDocument())
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    expect(screen.getByLabelText('Your question')).toHaveValue('half typed')
  })

  it('shows the short answer first with details behind a button, and can copy it', async () => {
    const writeText = vi.fn(() => Promise.resolve())
    Object.assign(navigator, { clipboard: { writeText } })
    api.askSam.mockResolvedValueOnce({ reply: 'Open Class plans and set the periods.\nDetails:\nEach section has its own plan.', ticket: null, actions: [] })
    render(<SupportWidget schoolId={3} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'periods?' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(await screen.findByText(/Open Class plans and set the periods/)).toBeInTheDocument()
    expect(screen.queryByText('Each section has its own plan.')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Show details' }))
    expect(screen.getByText('Each section has its own plan.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Copy' }))
    await waitFor(() => expect(writeText).toHaveBeenCalled())
    expect(await screen.findByRole('button', { name: 'Copied' })).toBeInTheDocument()
  })

  it('shows next-step buttons, blocked changes, the school and timetable, and keeps a waiting change in view', async () => {
    api.samNext.mockResolvedValueOnce({ stage: 'has_timetable', done: 6, total: 6, next: { title: 'Check it', why: '', tab: 'timetable' }, steps: [], school: 'Keren School', timetable: { label: 'Version 3', status: 'draft' } })
    api.askSam.mockResolvedValueOnce({
      reply: 'Here is what I can do.', ticket: null,
      buttons: [{ label: 'Open class plans', tab: 'entry', subView: 'plan' }],
      blocked: [{ title: "Can't move that lesson", reason: 'Ravi teaches 8B then.' }],
      actions: [{ token: 't', kind: 'lock_lessons', title: 'Lock lessons in Grade 8 A', context: 'Timetable in use: Version 3', changes: ['a', 'b', 'c', 'd', 'e', 'f'], warnings: [], undoable: true }],
    })
    const onNavigate = vi.fn()
    render(<SupportWidget schoolId={3} onNavigate={onNavigate} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    expect(await screen.findByText('Version 3 in use')).toBeInTheDocument()
    expect(screen.getByText('Keren School')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'lock and move' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    const card = await screen.findByTestId('sam-action')
    expect(card).toHaveTextContent('Proposed change · needs your OK')
    expect(card).toHaveTextContent('Timetable in use: Version 3')
    expect(card).toHaveTextContent('6 changes · can be undone for an hour')
    expect(within(card).queryByText('f')).not.toBeInTheDocument()
    fireEvent.click(within(card).getByRole('button', { name: 'Review all 6 changes' }))
    expect(within(card).getByText('f')).toBeInTheDocument()
    expect(screen.getByTestId('sam-blocked')).toHaveTextContent("Can't move that lesson")
    expect(screen.getByTestId('sam-waiting')).toHaveTextContent('Waiting for you: Lock lessons in Grade 8 A')
    fireEvent.click(screen.getByRole('button', { name: 'Open class plans →' }))
    expect(onNavigate).toHaveBeenCalledWith('entry', 'plan')
  })

  it('follows a timetable being made and says when it is ready', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      api.getTimetable = vi.fn().mockResolvedValueOnce({ status: 'generating' }).mockResolvedValueOnce({ status: 'draft' })
      api.askSam.mockResolvedValueOnce({ reply: 'Ready to make it.', ticket: null, actions: [{ token: 't', kind: 'generate', title: 'Generate a timetable', changes: ['Make a new version'], warnings: [], undoable: false }] })
      api.samConfirm.mockResolvedValueOnce({ message: 'Making Version 4 now.', details: [], undo_token: null, watch: { timetable_id: 9, label: 'Version 4' } })
      const onDataChanged = vi.fn()
      render(<SupportWidget schoolId={3} onDataChanged={onDataChanged} />)
      fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
      fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'generate' } })
      fireEvent.click(screen.getByRole('button', { name: 'Send' }))
      await screen.findByTestId('sam-action')
      fireEvent.click(screen.getByRole('button', { name: 'Apply' }))
      expect(await screen.findByText(/Making Version 4… this usually takes under a minute/)).toBeInTheDocument()
      await vi.advanceTimersByTimeAsync(5000)
      expect(await screen.findByText('Version 4 is ready.')).toBeInTheDocument()
      expect(api.getTimetable).toHaveBeenCalledWith(9)
    } finally {
      vi.useRealTimers()
    }
  })

  it('says it is picking up where it left off when there was a conversation before', async () => {
    window.localStorage.setItem('rivelle:sam:3', JSON.stringify([{ role: 'user', content: 'earlier question' }, { role: 'assistant', content: 'earlier answer' }]))
    render(<SupportWidget schoolId={3} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    expect(screen.getByTestId('sam-resumed')).toHaveTextContent('Picking up where you left off')
    expect(screen.getByText('earlier answer')).toBeInTheDocument()
  })

  it('reports an upload started from the chat back into the chat', async () => {
    api.askSam.mockResolvedValueOnce({ reply: 'That looks like your staff list.', ticket: null, actions: [], open_import: 'teachers' })
    api.bulkImportPreview.mockImplementationOnce(() => new Promise(() => {})) // still reading
    render(<SupportWidget schoolId={3} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.change(screen.getByTestId('sam-file'), { target: { files: [new File(['x'], 'staff.xlsx')] } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    fireEvent.click(within(await screen.findByTestId('sam-import')).getByRole('button', { name: 'Open' }))
    act(() => reportImport({ what: 'Teachers list', file: 'staff.xlsx', stage: 'preview', ok: true, notes: ['Two Priyas'] }))
    expect(await screen.findByText('Read staff.xlsx. Check what was found in the upload window, 1 thing to look at.')).toBeInTheDocument()
  })

  it('says when the internet is off and waits for it to come back', async () => {
    render(<SupportWidget schoolId={3} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'hello' } })
    act(() => window.dispatchEvent(new Event('offline')))
    expect(screen.getByTestId('sam-offline')).toHaveTextContent('You’re offline')
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
    act(() => window.dispatchEvent(new Event('online')))
    expect(screen.queryByTestId('sam-offline')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Send' })).toBeEnabled()
  })

  it('first visit says what Sam can do and that everything can be done by hand too', () => {
    render(<SupportWidget schoolId={3} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    const list = screen.getByRole('list', { name: 'What Sam can do' })
    expect(list).toHaveTextContent('Check your setup')
    expect(list).toHaveTextContent('Make changes for you, after you check and Apply')
    expect(list).toHaveTextContent('do it yourself on the screens')
  })

  it('a timetable made with compromises says so and offers to explain', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      api.getTimetable = vi.fn().mockResolvedValueOnce({ status: 'draft', compromise: { rules: [1, 2], accepted: false } })
      api.askSam.mockResolvedValueOnce({ reply: 'Ready.', ticket: null, actions: [{ token: 't', kind: 'generate', title: 'Generate a timetable', changes: ['x'], warnings: [], undoable: false }] })
      api.samConfirm.mockResolvedValueOnce({ message: 'Making Version 2 now.', details: [], undo_token: null, watch: { timetable_id: 4, label: 'Version 2' } })
      render(<SupportWidget schoolId={3} />)
      fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
      fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'generate' } })
      fireEvent.click(screen.getByRole('button', { name: 'Send' }))
      await screen.findByTestId('sam-action')
      fireEvent.click(screen.getByRole('button', { name: 'Apply' }))
      await vi.advanceTimersByTimeAsync(3000)
      expect(await screen.findByText(/Version 2 is ready, with compromises: 2 rules couldn’t all be kept/)).toBeInTheDocument()
      api.askSam.mockResolvedValueOnce({ reply: 'Two rules were loosened.', ticket: null, actions: [] })
      fireEvent.click(screen.getByRole('button', { name: 'What was loosened?' }))
      expect(await screen.findByText('Two rules were loosened.')).toBeInTheDocument()
    } finally {
      vi.useRealTimers()
    }
  })

  it('after a change, says where setup stands now', async () => {
    api.samNext
      .mockResolvedValueOnce({ stage: 'setting_up', done: 1, total: 6, next: { title: 'Set your school week', why: '', tab: 'entry', subView: 'setup' }, steps: [] })
      .mockResolvedValueOnce({ stage: 'setting_up', done: 2, total: 6, next: { title: 'Add your subjects', why: '', tab: 'entry', subView: 'subjects' }, steps: [] })
    api.askSam.mockResolvedValueOnce({ reply: 'Check it.', ticket: null, actions: [{ token: 't', kind: 'set_week', title: 'Set your school week', changes: ['Mon-Fri'], warnings: [], undoable: false }] })
    api.samConfirm.mockResolvedValueOnce({ message: 'Your week is saved.', details: [], undo_token: null })
    render(<SupportWidget schoolId={3} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    await screen.findByTestId('sam-next-step')
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'mon to fri 8 periods' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    await screen.findByTestId('sam-action')
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }))
    expect(await screen.findByText('Setup: 2 of 6 steps done. Next: Add your subjects.')).toBeInTheDocument()
  })

  it('says what Sam can and can’t do, fitted to the user', async () => {
    api.samCapabilities.mockResolvedValueOnce({
      answers: ['How to do something in Rivelle'], prepares: ['Add sections'], applies_after_ok: 'Only after you press Apply.',
      needs_details: ['Which one'], not_sam: [{ what: 'Payments', where: 'Settings > Plan & billing' }],
    })
    render(<SupportWidget schoolId={3} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.click(screen.getByRole('button', { name: 'More' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'What Sam can do' }))
    const about = await screen.findByTestId('sam-about')
    await waitFor(() => expect(about).toHaveTextContent('Sam can prepare for you'))
    expect(about).toHaveTextContent('Only after you press Apply.')
    expect(about).toHaveTextContent('Payments: Settings > Plan & billing')
  })

  it('lists changes made through Sam and can undo one from there', async () => {
    api.samHistory
      .mockResolvedValueOnce([{ id: 1, op: 'apply', status: 'applied', title: 'Add 2 sections', message: 'Added 2 sections.', by: 'Allen', created_at: '2026-11-30T10:00:00Z', undone: false, undo_token: 'u1' }])
      .mockResolvedValueOnce([{ id: 2, op: 'undo', status: 'applied', title: 'Add 2 sections', message: 'Undone.', by: 'Allen', created_at: '2026-11-30T10:05:00Z', undone: false, undo_token: null },
        { id: 1, op: 'apply', status: 'applied', title: 'Add 2 sections', message: 'Added 2 sections.', by: 'Allen', created_at: '2026-11-30T10:00:00Z', undone: true, undo_token: null }])
    api.samUndo.mockResolvedValueOnce({ message: 'Undone: removed 2 sections.' })
    const onDataChanged = vi.fn()
    render(<SupportWidget schoolId={3} onDataChanged={onDataChanged} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.click(screen.getByRole('button', { name: 'More' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Changes made' }))
    const list = await screen.findByTestId('sam-history')
    await waitFor(() => expect(list).toHaveTextContent('Add 2 sections'))
    fireEvent.click(within(list).getByRole('button', { name: 'Undo' }))
    await waitFor(() => expect(api.samUndo).toHaveBeenCalledWith(3, 'u1'))
    await waitFor(() => expect(screen.getByTestId('sam-history')).toHaveTextContent('undone later'))
    expect(onDataChanged).toHaveBeenCalled()
  })

  it('a card says who or what it affects', async () => {
    api.askSam.mockResolvedValueOnce({ reply: 'Check it.', ticket: null, actions: [{ token: 't', kind: 'plan_rows', title: 'Chitra for Maths', affects: ['Chitra (teacher)', 'Grade 8 A (section)'], changes: ['Grade 8 A: Maths, taught by Chitra'], warnings: [] }] })
    render(<SupportWidget schoolId={3} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'chitra for 8a maths' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(await screen.findByTestId('sam-action')).toHaveTextContent('Affects: Chitra (teacher), Grade 8 A (section)')
  })

  it('says what goes to the AI provider and what never does, and how long the chat is kept', async () => {
    api.samCapabilities.mockResolvedValueOnce({
      answers: ['a'], prepares: [], applies_after_ok: 'Nothing', needs_details: [], not_sam: [],
      privacy: { provider: 'Anthropic', training: 'Not used for training.', sent: ['Your question'], not_sent: ['Phone numbers'],
        chat_kept: 'Kept in this browser for 30 days.', server_kept: 'A log of changes.' },
    })
    render(<SupportWidget schoolId={3} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    expect(screen.getByTestId('sam-privacy-note')).toHaveTextContent('don’t share phone numbers')
    fireEvent.click(screen.getByRole('button', { name: 'Your data' }))
    const p = await screen.findByTestId('sam-about-privacy')
    expect(p).toHaveTextContent('Never sent')
    expect(p).toHaveTextContent('Phone numbers')
    expect(p).toHaveTextContent('Kept in this browser for 30 days.')
  })

  it('keeps each person’s conversation apart, and drops it after 30 days', () => {
    const old = Date.now() - 31 * 86400000
    window.localStorage.setItem('rivelle:sam:7:3', JSON.stringify([
      { role: 'user', content: 'old question', at: old }, { role: 'user', content: 'mine', at: Date.now() }]))
    window.localStorage.setItem('rivelle:sam:8:3', JSON.stringify([{ role: 'user', content: 'someone else', at: Date.now() }]))
    render(<SupportWidget schoolId={3} userId={7} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    expect(screen.getByText('mine')).toBeInTheDocument()
    expect(screen.queryByText('old question')).not.toBeInTheDocument()
    expect(screen.queryByText('someone else')).not.toBeInTheDocument()
  })

  it('a response can be reported as sharing something it shouldn’t', async () => {
    api.samFeedback.mockClear()
    api.askSam.mockResolvedValueOnce({ reply: 'Here it is.', ticket: null, actions: [] })
    render(<SupportWidget schoolId={3} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam' }))
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'q' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    await screen.findByText('Here it is.')
    fireEvent.click(screen.getByRole('button', { name: 'No' }))
    fireEvent.click(screen.getByRole('button', { name: 'Shared something it shouldn’t' }))
    fireEvent.click(within(screen.getByTestId('sam-feedback-reasons')).getByRole('button', { name: 'Send' }))
    expect(api.samFeedback.mock.calls[0][1].reason).toBe('sensitive')
  })
})
