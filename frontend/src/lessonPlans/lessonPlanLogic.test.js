import { describe, expect, it } from 'vitest'
import { countByStatus, fileProblem, formatRange, formatSize, planProblem, statusInfo, weekOf } from './lessonPlanLogic'

const file = (name, size = 1000) => ({ name, size })

describe('lesson plan rules', () => {
  it('names each status', () => {
    expect(statusInfo('submitted').label).toBe('Waiting for review')
    expect(statusInfo('approved').label).toBe('Approved')
    expect(statusInfo('changes_requested').label).toBe('Changes asked for')
    expect(statusInfo('weird').label).toBe('weird')
  })

  it('writes a date range', () => {
    expect(formatRange('2026-12-14', '2026-12-14')).toBe(formatRange('2026-12-14', null))
    expect(formatRange('2026-12-14', '2026-12-18')).toContain(' – ')
    expect(formatRange('', null)).toBe('')
  })

  it('finds the Monday-to-Friday of any day', () => {
    expect(weekOf('2026-12-16')).toEqual({ from: '2026-12-14', to: '2026-12-18' }) // Wednesday
    expect(weekOf('2026-12-14')).toEqual({ from: '2026-12-14', to: '2026-12-18' }) // Monday
    expect(weekOf('2026-12-20')).toEqual({ from: '2026-12-14', to: '2026-12-18' }) // Sunday
  })

  it('writes sizes', () => {
    expect(formatSize(500)).toBe('500 B')
    expect(formatSize(2048)).toBe('2 KB')
    expect(formatSize(3 * 1024 * 1024)).toBe('3.0 MB')
  })

  it('accepts office files, PDFs, pictures and text, and refuses the rest', () => {
    for (const n of ['a.pdf', 'a.DOCX', 'a.xlsx', 'a.pptx', 'a.png', 'a.jpeg', 'a.txt']) expect(fileProblem(file(n))).toBeNull()
    expect(fileProblem(file('virus.exe'))).toMatch(/use Word/i)
    expect(fileProblem(file('page.html'))).toMatch(/use Word/i)
    expect(fileProblem(file('noext'))).toMatch(/use Word/i)
  })

  it('refuses empty, oversized and too many files', () => {
    expect(fileProblem(file('a.pdf', 0))).toMatch(/empty/)
    expect(fileProblem(file('a.pdf', 16 * 1024 * 1024))).toMatch(/over 15 MB/)
    expect(fileProblem(file('a.pdf'), 5)).toMatch(/up to 5/)
    expect(fileProblem(file('a.pdf'), 4)).toBeNull()
  })

  it('checks the form before sending', () => {
    const ok = { title: 'T', from: '2026-12-14', to: '2026-12-14', content: 'x', documents: 0 }
    expect(planProblem(ok)).toBeNull()
    expect(planProblem({ ...ok, title: '  ' })).toMatch(/title/)
    expect(planProblem({ ...ok, from: '' })).toMatch(/starts/)
    expect(planProblem({ ...ok, to: '2026-12-01' })).toMatch(/end before/)
    expect(planProblem({ ...ok, content: ' ' })).toMatch(/Write the plan, or attach/)
    expect(planProblem({ ...ok, content: '', documents: 1 })).toBeNull()
  })

  it('counts plans by status', () => {
    const plans = [{ status: 'submitted' }, { status: 'submitted' }, { status: 'approved' }]
    expect(countByStatus(plans)).toEqual({ all: 3, submitted: 2, approved: 1, changes_requested: 0 })
  })
})
