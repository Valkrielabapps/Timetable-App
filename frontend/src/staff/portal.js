/**
 * Which way someone signed in: as a school's admin (the full workspace) or as
 * staff (the portal that mirrors the phone app). Remembered in the browser so
 * a refresh, or the next visit, opens the same one; the login page offers the
 * choice again each time.
 */
export const PORTAL_KEY = 'rivelle:portal'

export function readPortal() {
  try {
    return localStorage.getItem(PORTAL_KEY) === 'staff' ? 'staff' : 'admin'
  } catch {
    return 'admin'
  }
}

export function savePortal(portal) {
  try {
    localStorage.setItem(PORTAL_KEY, portal === 'staff' ? 'staff' : 'admin')
  } catch {
    // storage unavailable: the choice lasts this page load
  }
}
