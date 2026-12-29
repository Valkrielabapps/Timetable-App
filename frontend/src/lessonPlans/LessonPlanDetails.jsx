import { useState } from 'react'
import { api } from '../api'
import { formatSize, statusInfo } from './lessonPlanLogic'

export function StatusChip({ status }) {
  const info = statusInfo(status)
  return <span className={`shrink-0 rounded-full px-2.5 py-0.5 text-xs font-medium ${info.tone}`}>{info.label}</span>
}

/** What a plan says: the written part, the documents (downloadable), and the reviewer's verdict. */
export default function LessonPlanDetails({ schoolId, plan }) {
  const [error, setError] = useState(null)

  const open = async (file) => {
    setError(null)
    try {
      await api.downloadLessonPlanFile(schoolId, plan.id, file)
    } catch (e) {
      setError(e.message)
    }
  }

  return (
    <div className="flex flex-col gap-3 border-t border-slate-100 pt-3">
      {plan.content ? (
        <p className="whitespace-pre-wrap text-sm text-slate-800">{plan.content}</p>
      ) : (
        <p className="text-sm text-slate-500">No written plan, see the documents.</p>
      )}

      {plan.files.length > 0 && (
        <ul className="flex flex-col gap-1" aria-label="Documents">
          {plan.files.map((f) => (
            <li key={f.id}>
              <button
                type="button"
                onClick={() => open(f)}
                className="flex w-full items-center justify-between gap-2 rounded-md bg-slate-50 px-3 py-2 text-left text-sm hover:bg-slate-100"
              >
                <span className="min-w-0 truncate font-medium text-slate-900">{f.filename}</span>
                <span className="shrink-0 text-xs text-slate-500">{formatSize(f.size_bytes)} · Download</span>
              </button>
            </li>
          ))}
        </ul>
      )}

      {error && <p role="alert" className="text-sm text-rose-700">{error}</p>}

      {plan.reviewed_at && (
        <div className={`rounded-md px-3 py-2 text-sm ${plan.status === 'approved' ? 'bg-emerald-50 text-emerald-900' : 'bg-rose-50 text-rose-900'}`}>
          <p className="font-medium">
            {plan.status === 'approved' ? 'Approved' : 'Changes asked for'}
            {plan.reviewed_by_name ? ` by ${plan.reviewed_by_name}` : ''}
          </p>
          {plan.reviewer_comment && <p className="mt-1 whitespace-pre-wrap">{plan.reviewer_comment}</p>}
        </div>
      )}
    </div>
  )
}
