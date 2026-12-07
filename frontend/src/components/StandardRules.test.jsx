import React from 'react'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import StandardRules, { isDemanding } from './StandardRules'

describe('the tick-box rules on the Constraints page', () => {
  it('shows the defaults: caps off at 30 and 6, spreading and one-a-day on', () => {
    render(<StandardRules rules={null} onSave={vi.fn()} />)
    const boxes = screen.getAllByRole('checkbox')
    expect(boxes.map((b) => b.checked)).toEqual([false, false, true, true, true])
    expect(screen.getByLabelText('Number of early periods').value).toBe('5')
    expect(screen.getByLabelText('Number of periods in a week').value).toBe('30')
    expect(screen.getByLabelText('Number of periods in a day').value).toBe('6')
  })

  it('ticking a box saves it with its number', async () => {
    const onSave = vi.fn(() => Promise.resolve())
    render(<StandardRules rules={null} onSave={onSave} />)
    fireEvent.click(screen.getAllByRole('checkbox')[0])
    await waitFor(() => expect(onSave).toHaveBeenCalledWith({ teacher_week_max: { on: true, value: 30 } }))
  })

  it('changing a number saves it, and a bad number is refused', async () => {
    const onSave = vi.fn(() => Promise.resolve())
    render(<StandardRules rules={{ teacher_day_max: { on: true, value: 6 } }} onSave={onSave} />)
    const day = screen.getByLabelText('Number of periods in a day')
    fireEvent.change(day, { target: { value: '7' } })
    fireEvent.blur(day)
    await waitFor(() => expect(onSave).toHaveBeenCalledWith({ teacher_day_max: { on: true, value: 7 } }))

    onSave.mockClear()
    fireEvent.change(day, { target: { value: '40' } })
    fireEvent.blur(day)
    expect(onSave).not.toHaveBeenCalled()
    expect(screen.getByRole('alert').textContent).toContain('1 to 16')
  })

  it('is read-only for viewers', () => {
    render(<StandardRules rules={null} onSave={vi.fn()} readOnly />)
    expect(screen.getAllByRole('checkbox').every((b) => b.disabled)).toBe(true)
  })

  it('demanding subjects: picked from their names, and the school can change them', async () => {
    expect(['Maths', 'Social Science', 'SST', 'Physics', 'EVS'].every(isDemanding)).toBe(true)
    expect(['English', 'PE', 'Art', 'Physics Lab'].some(isDemanding)).toBe(false)

    const onSave = vi.fn(() => Promise.resolve())
    const subjects = [{ id: 1, name: 'Maths' }, { id: 2, name: 'Music' }]
    render(<StandardRules rules={null} onSave={onSave} subjects={subjects} />)
    // One dropdown, saying what counts now.
    const toggle = screen.getByRole('button', { name: 'Demanding subjects: Maths' })
    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByRole('checkbox', { name: 'Maths' })).toBeChecked()
    expect(screen.getByRole('checkbox', { name: 'Music' })).not.toBeChecked()

    fireEvent.click(screen.getByRole('checkbox', { name: 'Maths' }))
    await waitFor(() => expect(onSave).toHaveBeenCalledWith({
      core_morning: { on: true, value: 5, include: [], exclude: [1] },
    }))
    onSave.mockClear()
    fireEvent.click(screen.getByRole('checkbox', { name: 'Music' }))
    await waitFor(() => expect(onSave).toHaveBeenCalledWith({
      core_morning: { on: true, value: 5, include: [2], exclude: [] },
    }))
  })

  it('the demanding subjects dropdown closes with Escape or a click outside', () => {
    const subjects = [{ id: 1, name: 'Maths' }, { id: 2, name: 'Physics' }, { id: 3, name: 'Chemistry' }, { id: 4, name: 'Biology' }]
    render(<StandardRules rules={null} onSave={vi.fn(() => Promise.resolve())} subjects={subjects} />)
    const toggle = screen.getByRole('button', { name: /^Demanding subjects: Maths, Physics, Chemistry \+1 more$/ })
    fireEvent.click(toggle)
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(toggle)
    fireEvent.pointerDown(document.body)
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
  })
})
