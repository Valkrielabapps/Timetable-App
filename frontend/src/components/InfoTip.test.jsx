import { describe, expect, it } from 'vitest'
import { act, fireEvent, render, screen } from '@testing-library/react'
import InfoTip from './InfoTip'

describe('InfoTip', () => {
  it('hides the explanation until asked, but a screen reader still gets it', () => {
    render(<InfoTip label="Zero period">A free slot for activities.</InfoTip>)
    const button = screen.getByRole('button', { name: 'About Zero period' })
    const tip = screen.getByText('A free slot for activities.')
    expect(tip).not.toBeVisible()
    expect(button).toHaveAccessibleDescription('A free slot for activities.')
  })

  it('opens on hover and closes when the pointer leaves', async () => {
    render(<InfoTip label="Rooms">Optional.</InfoTip>)
    const button = screen.getByRole('button', { name: 'About Rooms' })
    fireEvent.mouseEnter(button.parentElement)
    expect(screen.getByText('Optional.')).toBeVisible()
    fireEvent.mouseLeave(button.parentElement)
    await act(() => new Promise((r) => setTimeout(r, 200)))
    expect(screen.getByText('Optional.')).not.toBeVisible()
  })

  it('opens on tap and closes with Escape or a tap elsewhere', () => {
    render(<><InfoTip label="Rooms">Optional.</InfoTip><p>outside</p></>)
    const button = screen.getByRole('button', { name: 'About Rooms' })
    fireEvent.click(button)
    expect(button).toHaveAttribute('aria-expanded', 'true')
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(screen.getByText('Optional.')).not.toBeVisible()

    fireEvent.click(button)
    expect(screen.getByText('Optional.')).toBeVisible()
    fireEvent.pointerDown(screen.getByText('outside'))
    expect(screen.getByText('Optional.')).not.toBeVisible()
  })

  it('opens on keyboard focus', () => {
    render(<InfoTip label="Type">Only changes wording.</InfoTip>)
    act(() => screen.getByRole('button', { name: 'About Type' }).focus())
    expect(screen.getByText('Only changes wording.')).toBeVisible()
  })
})
