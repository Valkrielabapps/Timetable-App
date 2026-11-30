import React from 'react'
import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({ admin: { sam: vi.fn() } }))
vi.mock('../api', () => ({ api }))
import AdminSam from './AdminSam'

describe('the admin page’s Sam tab', () => {
  it('shows usage, failures by kind, by school, and the latest changes', async () => {
    api.admin.sam.mockResolvedValue({
      days: 30,
      totals: { questions: 12, input_tokens: 4000, output_tokens: 900, proposals: 3, applied: 2, ai_errors: 1, tool_errors: 0, action_errors: 0 },
      by_school: [{ school_id: 1, school: 'Keren School', questions: 12, input_tokens: 4000, output_tokens: 900, proposals: 3, applied: 2, ai_errors: 1, tool_errors: 0, action_errors: 0 }],
      actions: [{ id: 5, school: 'Keren School', kind: 'add_sections', op: 'apply', status: 'applied', title: 'Add 2 sections', message: 'Added 2 sections.', created_at: '2026-11-30T10:00:00Z' }],
    })
    render(<AdminSam />)
    expect(await screen.findByTestId('sam-total-questions')).toHaveTextContent('12')
    expect(screen.getByTestId('sam-total-ai_errors')).toHaveTextContent('1')
    expect(screen.getAllByText('Keren School').length).toBeGreaterThan(0)
    expect(screen.getByText('Add 2 sections')).toBeInTheDocument()
    expect(screen.getByText('Apply · applied')).toBeInTheDocument()
  })
})
