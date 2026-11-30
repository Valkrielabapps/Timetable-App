import React from 'react'
import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import SetupCheckPanel from './SetupCheckPanel'
import GenerationFailedDialog from './GenerationFailedDialog'
import { onAskSam } from '../lib/samBus'

// Ask Sam from the places people get stuck: each setup problem, and a
// timetable that couldn't be made.
describe('asking Sam from the page', () => {
  let off
  afterEach(() => off?.())

  it('each setup problem has its own Ask Sam', () => {
    const asked = vi.fn()
    off = onAskSam(asked)
    render(
      <SetupCheckPanel
        check={{ ok: false, errors: [{ severity: 'error', kind: 'too_many', message: 'Grade 8 A has 46 periods but the week has 40.', fix: { type: 'section', id: 1, label: 'Open Grade 8 A' } }], warnings: [] }}
        onFix={() => {}}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam about: Grade 8 A has 46 periods but the week has 40.' }))
    expect(asked).toHaveBeenCalledWith('Explain this setup issue and how to fix it: "Grade 8 A has 46 periods but the week has 40."')
    expect(screen.getByRole('button', { name: 'Fix' })).toBeInTheDocument()
  })

  it('a timetable that could not be made has Ask Sam why', () => {
    const asked = vi.fn()
    off = onAskSam(asked)
    const onClose = vi.fn()
    render(<GenerationFailedDialog open explanation="Maths needs 8 periods but only 5 are free." onClose={onClose} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask Sam why' }))
    expect(onClose).toHaveBeenCalled()
    expect(asked.mock.calls[0][0]).toMatch(/Why couldn’t my timetable be made/)
  })
})
