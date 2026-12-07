import React from 'react'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { describe, expect, it, vi, beforeEach } from 'vitest'
import ConstraintsTab from './ConstraintsTab'
import { api } from '../api'

vi.mock('../api', () => ({
  api: {
    interpretConstraint: vi.fn(),
    confirmConstraint: vi.fn(),
    parseConstraintsBatch: vi.fn(),
    deleteConstraint: vi.fn(),
    reparseConstraint: vi.fn(),
    updateConstraint: vi.fn(),
  },
}))

vi.mock('../hooks/useSchoolData', () => ({
  useTimetables: () => ({ data: [] }),
  useTimetable: () => ({ data: null }),
}))

/**
 * The two-step entry flow: read the rule back, then save what was read.
 *
 * The property under test is that nothing reaches the database without someone
 * agreeing to a sentence. Everything else here is in service of that - the
 * reading has to be shown before the save, the save has to send the rule that
 * was shown, and declining has to leave nothing behind.
 */

const READING = {
  understood: true,
  sentence: 'No class has PE periods on Friday.',
  rule: { form: 'count', scope: ['class_group'], relation: '==', value: 0 },
  unknown_names: [],
}

function setup() {
  const onReload = vi.fn().mockResolvedValue(undefined)
  render(
    <ConstraintsTab schoolId={1} classGroups={[]} constraints={[]} onReload={onReload} />,
  )
  return { onReload }
}

function type(text) {
  fireEvent.change(screen.getByPlaceholderText(/Math can't immediately follow PE/), {
    target: { value: text },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Add' }))
}

describe('ConstraintsTab rule entry', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    api.interpretConstraint.mockResolvedValue(READING)
    api.confirmConstraint.mockResolvedValue({ id: 1 })
  })

  it('reads the rule back before saving anything', async () => {
    setup()
    type('no PE on fridays')

    expect(await screen.findByText(READING.sentence)).toBeInTheDocument()
    // The whole point: interpreting is not saving.
    expect(api.confirmConstraint).not.toHaveBeenCalled()
  })

  it('saves the rule that was shown, not the text that produced it', async () => {
    const { onReload } = setup()
    type('no PE on fridays')
    fireEvent.click(await screen.findByRole('button', { name: /that's right/i }))

    await waitFor(() => expect(api.confirmConstraint).toHaveBeenCalledWith(
      1, READING.rule, 'no PE on fridays',
    ))
    // Re-parsing the text here could return something different from what they
    // read, and then the sentence they agreed to would not be what was stored.
    await waitFor(() => expect(onReload).toHaveBeenCalled())
  })

  it('puts the original text back in the box when the reading is rejected', async () => {
    setup()
    type('no PE on fridays')
    fireEvent.click(await screen.findByRole('button', { name: /reword/i }))

    const input = screen.getByPlaceholderText(/Math can't immediately follow PE/)
    // Not cleared: they are usually changing a word, and retyping the whole
    // rule is enough friction to make accepting a wrong reading the easier
    // option.
    expect(input).toHaveValue('no PE on fridays')
    expect(api.confirmConstraint).not.toHaveBeenCalled()
  })

  it('leaves nothing behind when the reading is cancelled', async () => {
    setup()
    type('no PE on fridays')
    fireEvent.click(await screen.findByRole('button', { name: /cancel/i }))

    expect(screen.getByPlaceholderText(/Math can't immediately follow PE/)).toHaveValue('')
    expect(screen.queryByText(READING.sentence)).not.toBeInTheDocument()
    expect(api.confirmConstraint).not.toHaveBeenCalled()
  })

  it('replaces the input with the reading rather than showing both', async () => {
    setup()
    type('no PE on fridays')
    await screen.findByText(READING.sentence)
    // Two inputs on screen invites typing the next rule before answering for
    // this one, which is how an unanswered reading gets abandoned.
    expect(screen.queryByPlaceholderText(/Math can't immediately follow PE/)).not.toBeInTheDocument()
  })

  it('shows a declined reading with no way to save it', async () => {
    api.interpretConstraint.mockResolvedValue({
      understood: false,
      reason: 'too_vague',
      explanation: '"Balanced" has no measurable meaning here.',
      readings: [],
    })
    setup()
    type('make it balanced')

    expect(await screen.findByText(/measurable meaning/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /that's right/i })).not.toBeInTheDocument()
  })

  it('surfaces an interpretation failure instead of saving blindly', async () => {
    api.interpretConstraint.mockRejectedValue(new Error('Rule interpretation is unavailable'))
    setup()
    type('no PE on fridays')

    expect(await screen.findByText(/unavailable/)).toBeInTheDocument()
    expect(api.confirmConstraint).not.toHaveBeenCalled()
  })

  it('does not interpret an empty rule', () => {
    setup()
    fireEvent.click(screen.getByRole('button', { name: 'Add' }))
    expect(api.interpretConstraint).not.toHaveBeenCalled()
  })

  it('saves a plain reading straight away, with an Undo', async () => {
    api.interpretConstraint.mockResolvedValue({ ...READING, confident: true, sentence: 'No PE on Friday.' })
    api.confirmConstraint.mockResolvedValue({ id: 7 })
    api.deleteConstraint.mockResolvedValue(undefined)
    const { onReload } = setup()
    type('no PE on fridays')

    // No "is this what you meant" for a rule that says what was typed.
    await waitFor(() => expect(api.confirmConstraint).toHaveBeenCalledWith(1, READING.rule, 'no PE on fridays'))
    expect(screen.queryByRole('button', { name: /that's right/i })).toBeNull()
    expect(await screen.findByTestId('rule-added')).toHaveTextContent('Added: No PE on Friday.')
    await waitFor(() => expect(onReload).toHaveBeenCalled())

    // Undo removes it and puts the words back to edit.
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }))
    await waitFor(() => expect(api.deleteConstraint).toHaveBeenCalledWith(7))
    expect(screen.getByPlaceholderText(/Math can't immediately follow PE/)).toHaveValue('no PE on fridays')
  })

  it('still asks when the reading guessed something', async () => {
    api.interpretConstraint.mockResolvedValue({ ...READING, confident: false })
    setup()
    type('no PE on fridays')
    expect(await screen.findByRole('button', { name: /that's right/i })).toBeInTheDocument()
    expect(api.confirmConstraint).not.toHaveBeenCalled()
  })
})


describe('ConstraintsTab, answering a question about a rule', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    api.confirmConstraint.mockResolvedValue({ id: 1 })
  })

  it('reads the sentence again with the answer, and shows the result instead of saving it', async () => {
    api.interpretConstraint
      .mockResolvedValueOnce({
        understood: false, reason: 'ambiguous', explanation: 'Two readings.',
        question: 'Should PE be only in periods 1 and 2, or never in periods 1 and 2?',
        readings: ['PE only in periods 1 and 2', 'PE never in periods 1 and 2'], can_answer: true,
      })
      .mockResolvedValueOnce({ ...READING, sentence: 'No PE in period 1 or 2.', confident: true })
    setup()
    type('PE periods 1 and 2')
    fireEvent.click(await screen.findByRole('button', { name: 'PE never in periods 1 and 2' }))

    expect(await screen.findByText('No PE in period 1 or 2.')).toBeInTheDocument()
    expect(api.interpretConstraint).toHaveBeenLastCalledWith(1, 'PE periods 1 and 2', {
      question: 'Should PE be only in periods 1 and 2, or never in periods 1 and 2?',
      answer: 'PE never in periods 1 and 2',
    })
    // Shown to check, even marked confident: the answer may have been read
    // differently from how it was meant.
    expect(api.confirmConstraint).not.toHaveBeenCalled()
  })
})
