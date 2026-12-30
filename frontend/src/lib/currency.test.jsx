import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { PLANS, detectCurrency, invoiceMailto, planForTeachers, teacherPrice, teacherRates } from './plans'
import PricingPage from '../components/PricingPage'

function inZone(tz) {
  const real = Intl.DateTimeFormat
  vi.spyOn(Intl, 'DateTimeFormat').mockImplementation((...a) => {
    const f = new real(...a)
    return { ...f, resolvedOptions: () => ({ ...f.resolvedOptions(), timeZone: tz }), format: f.format.bind(f) }
  })
}

globalThis.IntersectionObserver ??= class { observe() {} unobserve() {} disconnect() {} }

beforeEach(() => window.localStorage.clear())

afterEach(() => {
  vi.restoreAllMocks()
  window.localStorage.clear()
})

describe('currency by country', () => {
  it('is rupees in India and dollars elsewhere', () => {
    inZone('Asia/Kolkata')
    expect(detectCurrency()).toBe('INR')
    vi.restoreAllMocks()
    inZone('Asia/Dubai')
    expect(detectCurrency()).toBe('USD')
  })

  it('remembers a choice made on the switch', () => {
    inZone('Asia/Kolkata')
    window.localStorage.setItem('timetablz.currency', 'USD')
    expect(detectCurrency()).toBe('USD')
  })

  it('prices teachers in two bands with a minimum, in both currencies', () => {
    expect([1, 30, 32, 50, 51, 80, 100, 120, 150].map((n) => teacherPrice(n))).toEqual(
      [5000, 5000, 5120, 8000, 8120, 11600, 14000, 16400, 20000],
    )
    expect(teacherPrice(50, 'USD')).toBe(150)
    expect(teacherPrice(80, 'USD')).toBe(210)
    expect(teacherPrice(10, 'USD')).toBe(75)
    expect(teacherRates('INR')).toEqual({ first: '₹160', after: '₹120', minimum: '₹5,000' })
  })

  it('picks the plan by teachers: Essential, Growth, then Custom', () => {
    expect([1, 50, 51, 150, 151].map((n) => planForTeachers(n).name)).toEqual(['Essential', 'Essential', 'Growth', 'Growth', 'Custom'])
    expect(PLANS).toHaveLength(2)
  })

  it('builds an invoice email', () => {
    const m = invoiceMailto('Growth', '$210', 80)
    expect(m.startsWith('mailto:support@rivelletimetables.com?subject=')).toBe(true)
    expect(decodeURIComponent(m)).toContain('Number of teachers: 80')
  })

  it('shows dollar prices on the pricing page outside India', () => {
    inZone('Europe/London')
    render(<PricingPage onBack={() => {}} onGetStarted={() => {}} />)
    expect(screen.getAllByText('$3').length).toBeGreaterThan(0)
    expect(screen.queryByText('₹160')).not.toBeInTheDocument()
    expect(screen.getByText(/outside India, in US dollars/)).toBeInTheDocument()
  })
})
