import React from 'react'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

vi.mock('../api', () => ({ api: { createSupportTicket: vi.fn(), askSam: vi.fn() } }))
import { api } from '../api'
import SupportWidget from './SupportWidget'

describe('SupportWidget', () => {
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
})
