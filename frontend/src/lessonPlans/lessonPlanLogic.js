import { addDays, shortDate } from '../staff/staffLogic'
import { todayIso, weekdayOf } from '../substitutionSummary'

/**
 * The plain rules behind the lesson-plan screens: how a status reads, how a
 * date range is written, and which documents the school will accept - the same
 * limits the server enforces (backend app/routers/lesson_plans.py), so a bad
 * file is caught before it is sent.
 */

export const STATUS = {
  submitted: { label: 'Waiting for review', tone: 'bg-amber-100 text-amber-900' },
  approved: { label: 'Approved', tone: 'bg-emerald-100 text-emerald-900' },
  changes_requested: { label: 'Changes asked for', tone: 'bg-rose-100 text-rose-900' },
}

export const MAX_FILE_MB = 15
export const MAX_FILES = 5
export const FILE_TYPES = ['pdf', 'doc', 'docx', 'xls', 'xlsx', 'ppt', 'pptx', 'odt', 'ods', 'odp', 'rtf', 'txt', 'csv', 'png', 'jpg', 'jpeg']
export const FILE_ACCEPT = FILE_TYPES.map((t) => `.${t}`).join(',')

export function statusInfo(status) {
  return STATUS[status] ?? { label: status, tone: 'bg-slate-100 text-slate-700' }
}

/** "Mon 14 Dec" for one day, "Mon 14 Dec – Fri 18 Dec" for a stretch. */
export function formatRange(from, to) {
  if (!from) return ''
  if (!to || to === from) return shortDate(from)
  return `${shortDate(from)} – ${shortDate(to)}`
}

export function formatSize(bytes) {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

/** Monday to Friday of the week a date falls in. */
export function weekOf(iso) {
  const monday = addDays(iso, -weekdayOf(iso))
  return { from: monday, to: addDays(monday, 4) }
}

export { todayIso }

/** Why this file can't be attached, or null if it can. `taken` = documents the plan already holds. */
export function fileProblem(file, taken = 0) {
  const ext = (file.name.split('.').pop() ?? '').toLowerCase()
  if (!FILE_TYPES.includes(ext)) {
    return `${file.name}: use Word, Excel, PowerPoint, PDF, a picture or a text file.`
  }
  if (file.size === 0) return `${file.name} is empty.`
  if (file.size > MAX_FILE_MB * 1024 * 1024) return `${file.name} is over ${MAX_FILE_MB} MB.`
  if (taken >= MAX_FILES) return `A lesson plan can have up to ${MAX_FILES} documents.`
  return null
}

/** The form's own checks, before anything is sent. Returns a message or null. */
export function planProblem({ title, from, to, content, documents }) {
  if (!title.trim()) return 'Give the lesson plan a title.'
  if (!from) return 'Choose the day it starts.'
  if (to && to < from) return "The plan can't end before it starts."
  if (!content.trim() && documents === 0) return 'Write the plan, or attach a document.'
  return null
}

/** Count of plans per status, for the review filters. */
export function countByStatus(plans) {
  const out = { all: plans.length, submitted: 0, approved: 0, changes_requested: 0 }
  for (const p of plans) if (p.status in out) out[p.status] += 1
  return out
}
