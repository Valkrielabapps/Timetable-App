import { useEffect, useState } from 'react'
import { api } from '../api'

/**
 * Sam, for the Rivelle team: how much it's used, what it costs in AI
 * tokens, failures counted apart (the AI service, Sam's lookups, the
 * changes themselves), and the latest changes it made for schools.
 * See backend/app/services/sam_audit.py.
 */
const COLS = [
  ['questions', 'Questions'],
  ['input_tokens', 'Tokens in'],
  ['output_tokens', 'Tokens out'],
  ['proposals', 'Cards'],
  ['applied', 'Applied'],
  ['ai_errors', 'AI failed'],
  ['tool_errors', 'Lookups failed'],
  ['action_errors', 'Changes failed'],
]

export default function AdminSam() {
  const [days, setDays] = useState(30)
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)

  useEffect(() => {
    let live = true
    setError(null)
    api.admin
      .sam(days)
      .then((d) => live && setData(d))
      .catch((e) => live && setError(e.message))
    return () => {
      live = false
    }
  }, [days])

  const t = data?.totals ?? {}
  return (
    <div className="space-y-6">
      <div className="flex items-center gap-3">
        <h2 className="text-lg font-semibold">Sam</h2>
        <label className="text-sm text-slate-600">
          Last{' '}
          <select value={days} onChange={(e) => setDays(Number(e.target.value))} className="rounded border border-slate-300 px-1 py-0.5">
            {[7, 30, 90, 365].map((d) => (
              <option key={d} value={d}>{d} days</option>
            ))}
          </select>
        </label>
      </div>
      {error && <p className="text-sm text-red-600">{error}</p>}
      {data && (
        <>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            {COLS.map(([k, label]) => (
              <div key={k} className="rounded-lg border border-slate-200 bg-white p-3">
                <p className="text-xs text-slate-500">{label}</p>
                <p className="text-lg font-semibold" data-testid={`sam-total-${k}`}>{(t[k] ?? 0).toLocaleString()}</p>
              </div>
            ))}
          </div>

          <section>
            <h3 className="mb-2 text-sm font-semibold text-slate-700">By school</h3>
            <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
              <table className="w-full text-left text-sm">
                <thead className="bg-slate-50 text-xs text-slate-500">
                  <tr>
                    <th className="px-3 py-2">School</th>
                    {COLS.map(([k, label]) => <th key={k} className="px-3 py-2">{label}</th>)}
                  </tr>
                </thead>
                <tbody>
                  {data.by_school.length === 0 && (
                    <tr><td className="px-3 py-3 text-slate-500" colSpan={COLS.length + 1}>No one has asked Sam anything yet.</td></tr>
                  )}
                  {data.by_school.map((r) => (
                    <tr key={r.school_id} className="border-t border-slate-100">
                      <td className="px-3 py-2">{r.school}</td>
                      {COLS.map(([k]) => <td key={k} className="px-3 py-2 tabular-nums">{(r[k] ?? 0).toLocaleString()}</td>)}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section>
            <h3 className="mb-2 text-sm font-semibold text-slate-700">Latest changes made through Sam</h3>
            <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200 bg-white text-sm">
              {data.actions.length === 0 && <li className="px-3 py-3 text-slate-500">None yet.</li>}
              {data.actions.map((a) => (
                <li key={a.id} className="px-3 py-2">
                  <p>
                    <span className={`mr-2 rounded px-1.5 py-0.5 text-xs font-medium ${a.status === 'applied' ? 'bg-emerald-50 text-emerald-800' : a.status === 'failed' ? 'bg-red-50 text-red-800' : 'bg-slate-100 text-slate-700'}`}>
                      {a.op === 'undo' ? 'Undo' : 'Apply'} · {a.status}
                    </span>
                    <span className="font-medium">{a.title || a.kind}</span>
                    <span className="text-slate-500"> · {a.school} · {new Date(a.created_at).toLocaleString()}</span>
                  </p>
                  {a.message && <p className="text-xs text-slate-600">{a.message}</p>}
                </li>
              ))}
            </ul>
          </section>
        </>
      )}
    </div>
  )
}
