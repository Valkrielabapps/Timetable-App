// How the rest of the app talks to Sam (components/SupportWidget.jsx)
// without passing props through every screen.
//
// reportImport: an upload panel says what happened to the user's latest
// file - the exact messages they saw - so Sam explains it from those rather
// than guessing.
// askSam: open Sam's panel and ask a question, e.g. from an "Ask Sam about
// this" button next to an import error.

const IMPORT_EVENT = 'rivelle:import'
const ASK_EVENT = 'rivelle:ask-sam'

let latest = null

/**
 * @param {{what: string, file?: string, stage: 'reading'|'preview'|'saving'|'saved',
 *          ok: boolean, error?: string, notes?: string[]}} report
 */
export function reportImport(report) {
  latest = {
    ...report,
    notes: (report.notes || []).filter(Boolean).map(String).slice(0, 40),
    at: Date.now(),
  }
  window.dispatchEvent(new CustomEvent(IMPORT_EVENT, { detail: latest }))
}

/** The latest upload, if it was in the last half hour. */
export function recentImport() {
  if (!latest || Date.now() - latest.at > 30 * 60 * 1000) return null
  return latest
}

export function onImport(fn) {
  const h = (e) => fn(e.detail)
  window.addEventListener(IMPORT_EVENT, h)
  return () => window.removeEventListener(IMPORT_EVENT, h)
}

export function askSam(question) {
  window.dispatchEvent(new CustomEvent(ASK_EVENT, { detail: { question } }))
}

export function onAskSam(fn) {
  const h = (e) => fn(e.detail.question)
  window.addEventListener(ASK_EVENT, h)
  return () => window.removeEventListener(ASK_EVENT, h)
}

/** For tests. */
export function _resetSamBus() {
  latest = null
}

/** Sign-out: remove every Sam conversation kept in this browser, so the next
 * person on a shared computer starts with none. */
export function clearSamChats() {
  try {
    const gone = []
    for (let i = 0; i < window.localStorage.length; i++) {
      const k = window.localStorage.key(i)
      if (k && /^rivelle:sam:\d/.test(k)) gone.push(k)
    }
    gone.forEach((k) => window.localStorage.removeItem(k))
  } catch {
    // Storage blocked: nothing was kept anyway.
  }
}
