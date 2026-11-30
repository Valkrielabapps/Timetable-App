import { describe, expect, it } from 'vitest'
import { clearSamChats } from './samBus'

describe('signing out', () => {
  it('removes every Sam conversation kept in this browser, and keeps preferences', () => {
    window.localStorage.setItem('rivelle:sam:7:3', '[]')
    window.localStorage.setItem('rivelle:sam:3', '[]')
    window.localStorage.setItem('rivelle:sam:big-text', '1')
    clearSamChats()
    expect(window.localStorage.getItem('rivelle:sam:7:3')).toBeNull()
    expect(window.localStorage.getItem('rivelle:sam:3')).toBeNull()
    expect(window.localStorage.getItem('rivelle:sam:big-text')).toBe('1')
  })
})
