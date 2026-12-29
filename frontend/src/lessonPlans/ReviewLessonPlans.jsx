import { useMemo, useState } from 'react'
import { api } from '../api'
import { compareNames } from '../sorting'
import LessonPlanDetails, { StatusChip } from './LessonPlanDetails'
import { countByStatus, formatRange } from './lessonPlanLogic'
import { useLessonPlans } from './useLessonPlans'

const FILTERS = [
  ['submitted', 'Waiting'],
  ['changes_requested', 'Changes asked for'],
  ['approved', 'Approved'],
  ['all', 'All'],
]

/**
 * For an admin or supervisor: every teacher's lesson plans, newest first,
 * with the ones waiting for review up front. Read a plan and its documents,
 * then approve it or send it back with a comment.
 */
export default function ReviewLessonPlans({ schoolId }) {
  const { plans, error, reload } = useLessonPlans(schoolId)
  const [filter, setFilter] = useState('submitted')
  const [teacher, setTeacher] = useState('')
  const [open, setOpen] = useState(null)
  const [comment, setComment] = useState('')
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState(null)

  const counts = useMemo(() => countByStatus(plans ?? []), [plans])
  const people = useMemo(() => {
    const seen = new Map()
    for (const p of plans ?? []) seen.set(p.teacher_id ?? `n:${p.teacher_name}`, p.teacher_name)
    return [...seen.entries()].sort((a, b) => compareNames(a[1], b[1]))
  }, [plans])

  const shown = (plans ?? []).filter(
    (p) => (filter === 'all' || p.status === filter) && (!teacher || String(p.teacher_id ?? `n:${p.teacher_name}`) === teacher),
  )

  const toggle = (plan) => {
    setOpen(open === plan.id ? null : plan.id)
    setComment(plan.reviewer_comment ?? '')
    setProblem(null)
  }

  const review = async (plan, decision) => {
    if (decision === 'request_changes' && !comment.trim()) {
      setProblem('Say what needs to change, so the teacher knows.')
      return
    }
    setBusy(true)
    setProblem(null)
    try {
      await api.reviewLessonPlan(schoolId, plan.id, decision, comment.trim())
      setOpen(null)
      await reload()
    } catch (e) {
      setProblem(e.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="mx-auto flex max-w-3xl flex-col gap-4">
      <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Show">
        {FILTERS.map(([id, label]) => (
          <button
            key={id}
            type="button"
            aria-pressed={filter === id}
            onClick={() => setFilter(id)}
            className={`rounded-full border px-3 py-1 text-sm ${
              filter === id ? 'border-neutral-900 bg-neutral-900 text-white' : 'border-slate-300 bg-white text-slate-700 hover:border-slate-400'
            }`}
          >
            {label} ({counts[id]})
          </button>
        ))}
        {people.length > 1 && (
          <select
            aria-label="Teacher"
            value={teacher}
            onChange={(e) => setTeacher(e.target.value)}
            className="ml-auto rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm"
          >
            <option value="">All teachers</option>
            {people.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
          </select>
        )}
      </div>

      {error && <p role="alert" className="rounded-md bg-rose-50 px-3 py-2 text-sm text-rose-800">{error}</p>}
      {!plans && !error && (
        <div className="flex justify-center py-10" role="status" aria-label="Loading">
          <div className="h-6 w-6 animate-spin rounded-full border-2 border-slate-300 border-t-slate-900" />
        </div>
      )}
      {plans && shown.length === 0 && (
        <p className="rounded-lg border border-dashed border-slate-300 p-6 text-center text-sm text-slate-500">
          {plans.length === 0 ? "No lesson plans have been handed in yet." : 'Nothing here.'}
        </p>
      )}

      <ul className="flex flex-col gap-3">
        {shown.map((plan) => (
          <li key={plan.id} className="rounded-lg border border-slate-200 bg-white p-4">
            <button
              type="button"
              onClick={() => toggle(plan)}
              aria-expanded={open === plan.id}
              className="flex w-full items-start justify-between gap-3 text-left"
            >
              <span className="min-w-0">
                <span className="block text-base font-semibold text-slate-900">{plan.title}</span>
                <span className="block text-sm text-slate-500">
                  {plan.teacher_name} · {formatRange(plan.date_from, plan.date_to)}
                  {plan.files.length > 0 && ` · ${plan.files.length} document${plan.files.length === 1 ? '' : 's'}`}
                </span>
              </span>
              <StatusChip status={plan.status} />
            </button>

            {open === plan.id && (
              <div className="mt-3 flex flex-col gap-3">
                <LessonPlanDetails schoolId={schoolId} plan={plan} />
                <label className="flex flex-col gap-1 text-sm font-medium text-slate-800">
                  Comment for the teacher
                  <textarea
                    value={comment}
                    onChange={(e) => setComment(e.target.value)}
                    rows={3}
                    maxLength={4000}
                    placeholder="Required if you ask for changes."
                    className="rounded-md border border-slate-300 px-3 py-2 text-sm font-normal"
                  />
                </label>
                {problem && <p role="alert" className="text-sm text-rose-700">{problem}</p>}
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => review(plan, 'approve')}
                    className="rounded-md bg-neutral-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-50"
                  >
                    Approve
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => review(plan, 'request_changes')}
                    className="rounded-md border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-800 disabled:opacity-50"
                  >
                    Ask for changes
                  </button>
                </div>
              </div>
            )}
          </li>
        ))}
      </ul>
    </div>
  )
}
