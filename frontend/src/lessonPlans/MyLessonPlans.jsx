import { useMemo, useState } from 'react'
import { api } from '../api'
import { compareNames } from '../sorting'
import LessonPlanDetails, { StatusChip } from './LessonPlanDetails'
import LessonPlanForm from './LessonPlanForm'
import { formatRange } from './lessonPlanLogic'
import { useLessonPlans } from './useLessonPlans'

/**
 * A teacher's own lesson plans: hand one in (written or as documents), see
 * whether it's been approved, read what the admin asked to change, and change
 * or remove it. `me` is the teacher record this account is; without one, the
 * teacher is chosen here (an admin writing their own plan, say).
 */
export default function MyLessonPlans({ schoolId, teachers, me }) {
  const { plans, error, reload } = useLessonPlans(schoolId, { mine: true })
  const [picked, setPicked] = useState(null)
  const [mode, setMode] = useState(null) // null | 'new' | plan id being edited
  const [open, setOpen] = useState(null)
  const [confirming, setConfirming] = useState(null)
  const [problem, setProblem] = useState(null)

  const sorted = useMemo(() => [...(teachers ?? [])].sort((a, b) => compareNames(a.name, b.name)), [teachers])
  const teacherId = me?.id ?? picked

  const remove = async (plan) => {
    setProblem(null)
    try {
      await api.deleteLessonPlan(schoolId, plan.id)
      setConfirming(null)
      setOpen(null)
      await reload()
    } catch (e) {
      setProblem(e.message)
    }
  }

  const done = async () => {
    setMode(null)
    await reload()
  }

  return (
    <div className="mx-auto flex max-w-2xl flex-col gap-4">
      {!me && (
        <label className="flex flex-col gap-1 rounded-lg border border-slate-200 bg-white p-4 text-sm font-medium text-slate-800">
          Which teacher are you?
          <select
            value={picked ?? ''}
            onChange={(e) => setPicked(e.target.value ? Number(e.target.value) : null)}
            className="rounded-md border border-slate-300 bg-white px-3 py-2 text-sm font-normal"
          >
            <option value="">Choose yourself</option>
            {sorted.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
          </select>
        </label>
      )}

      {mode === null && (
        <button
          type="button"
          onClick={() => setMode('new')}
          disabled={!teacherId}
          className="self-start rounded-md bg-neutral-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-40"
        >
          New lesson plan
        </button>
      )}
      {mode === 'new' && <LessonPlanForm schoolId={schoolId} teacherId={teacherId} onSaved={done} onCancel={() => setMode(null)} />}

      {error && <p role="alert" className="rounded-md bg-rose-50 px-3 py-2 text-sm text-rose-800">{error}</p>}
      {problem && <p role="alert" className="rounded-md bg-rose-50 px-3 py-2 text-sm text-rose-800">{problem}</p>}
      {!plans && !error && (
        <div className="flex justify-center py-10" role="status" aria-label="Loading">
          <div className="h-6 w-6 animate-spin rounded-full border-2 border-slate-300 border-t-slate-900" />
        </div>
      )}
      {plans && plans.length === 0 && mode === null && (
        <p className="rounded-lg border border-dashed border-slate-300 p-6 text-center text-sm text-slate-500">
          You haven't handed in a lesson plan yet.
        </p>
      )}

      <ul className="flex flex-col gap-3">
        {(plans ?? []).map((plan) => (
          <li key={plan.id} className="rounded-lg border border-slate-200 bg-white p-4">
            {mode === plan.id ? (
              <LessonPlanForm schoolId={schoolId} teacherId={plan.teacher_id} plan={plan} onSaved={done} onCancel={() => setMode(null)} />
            ) : (
              <div className="flex flex-col gap-3">
                <button
                  type="button"
                  onClick={() => setOpen(open === plan.id ? null : plan.id)}
                  aria-expanded={open === plan.id}
                  className="flex items-start justify-between gap-3 text-left"
                >
                  <span className="min-w-0">
                    <span className="block text-base font-semibold text-slate-900">{plan.title}</span>
                    <span className="block text-sm text-slate-500">
                      {formatRange(plan.date_from, plan.date_to)}
                      {plan.files.length > 0 && ` · ${plan.files.length} document${plan.files.length === 1 ? '' : 's'}`}
                    </span>
                  </span>
                  <StatusChip status={plan.status} />
                </button>
                {plan.status === 'changes_requested' && open !== plan.id && plan.reviewer_comment && (
                  <p className="rounded-md bg-rose-50 px-3 py-2 text-sm text-rose-900">{plan.reviewer_comment}</p>
                )}
                {open === plan.id && (
                  <>
                    <LessonPlanDetails schoolId={schoolId} plan={plan} />
                    <div className="flex flex-wrap gap-2">
                      <button type="button" onClick={() => setMode(plan.id)} className="rounded-md border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-800">
                        Edit
                      </button>
                      {confirming === plan.id ? (
                        <>
                          <button type="button" onClick={() => remove(plan)} className="rounded-md bg-rose-700 px-3 py-2 text-sm font-medium text-white">
                            Yes, delete it
                          </button>
                          <button type="button" onClick={() => setConfirming(null)} className="rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800">
                            Keep it
                          </button>
                        </>
                      ) : (
                        <button type="button" onClick={() => setConfirming(plan.id)} className="rounded-md border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-800">
                          Delete
                        </button>
                      )}
                    </div>
                  </>
                )}
              </div>
            )}
          </li>
        ))}
      </ul>
    </div>
  )
}
