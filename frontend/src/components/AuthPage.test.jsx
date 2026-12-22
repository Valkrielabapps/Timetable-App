import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import AuthPage from './AuthPage'

const api = vi.hoisted(() => ({ login: vi.fn(), signup: vi.fn(), loginWithGoogle: vi.fn(), forgotPassword: vi.fn() }))
vi.mock('../api', () => ({ api, setToken: vi.fn() }))

/**
 * Signing in as an admin or as staff. Same account and password either way;
 * the choice only decides which workspace opens afterwards.
 */

async function signIn(portalName) {
  if (portalName) await userEvent.click(screen.getByRole('button', { name: portalName }))
  await userEvent.type(screen.getByPlaceholderText('you@school.edu'), 'rao@school.edu')
  await userEvent.type(screen.getByPlaceholderText('••••••••'), 'password123')
  await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  api.login.mockResolvedValue({ access_token: 't', user: { id: 1, email: 'rao@school.edu' } })
})

describe('the login page', () => {
  it('offers Admin and Staff, with Admin chosen to start', () => {
    render(<AuthPage onAuthenticated={() => {}} />)
    expect(screen.getByRole('button', { name: 'Admin' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: 'Staff' })).toHaveAttribute('aria-pressed', 'false')
  })

  it('signs in as admin by default', async () => {
    const done = vi.fn()
    render(<AuthPage onAuthenticated={done} />)
    await signIn()
    expect(done).toHaveBeenCalledWith({ id: 1, email: 'rao@school.edu' }, 'admin')
  })

  it('signs in as staff when Staff is chosen, and remembers it', async () => {
    const done = vi.fn()
    render(<AuthPage onAuthenticated={done} />)
    await signIn('Staff')
    expect(api.login).toHaveBeenCalledWith({ email: 'rao@school.edu', password: 'password123' })
    expect(done).toHaveBeenCalledWith({ id: 1, email: 'rao@school.edu' }, 'staff')
    expect(localStorage.getItem('rivelle:portal')).toBe('staff')
  })

  it('opens with the choice made last time', () => {
    localStorage.setItem('rivelle:portal', 'staff')
    render(<AuthPage onAuthenticated={() => {}} />)
    expect(screen.getByRole('button', { name: 'Staff' })).toHaveAttribute('aria-pressed', 'true')
  })

  it('has no choice when creating an account, which is always an admin one', async () => {
    api.signup.mockResolvedValue({ access_token: 't', user: { id: 2, email: 'new@school.edu' } })
    const done = vi.fn()
    localStorage.setItem('rivelle:portal', 'staff')
    render(<AuthPage onAuthenticated={done} initialMode="signup" />)
    expect(screen.queryByRole('button', { name: 'Staff' })).toBeNull()
    await userEvent.type(screen.getByPlaceholderText('you@school.edu'), 'new@school.edu')
    await userEvent.type(screen.getByPlaceholderText('••••••••'), 'password123')
    await userEvent.click(screen.getByRole('button', { name: 'Create account' }))
    expect(done).toHaveBeenCalledWith({ id: 2, email: 'new@school.edu' }, 'admin')
  })
})
