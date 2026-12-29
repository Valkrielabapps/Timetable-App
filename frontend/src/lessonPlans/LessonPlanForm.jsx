import { useRef, useState } from 'react'
import { api } from '../api'
import {
  FILE_ACCEPT, MAX_FILES, MAX_FILE_MB, fileProblem, formatSize, planProblem, todayIso, weekOf,
} from './lessonPlanLogic'

/**
 * Write a lesson plan, or attach documents, or both - then hand it in. Also
 * used to change a plan already handed in (`plan`), where documents can be
 * taken off as well as added. Handing in again sends the plan back to the
 * admin to review.
 *
 * Saving is several calls (the plan, then each document), so a document that
 * fails to upload doesn't lose the written plan: the plan is kept, the failed
 * documents stay in the list, and the message says which ones to try again.
 */
export default function LessonPlanForm({ schoolId, teacherId, plan = null, onSaved, onCancel }) {
  const [saved, setSaved] = useState(plan) // the plan as it exists on the server, once it does
  const [title, setTitle] = useState(plan?.title ?? '')
  const [from, setFrom] = useState(plan?.date_from ?? todayIso())
  const [to, setTo] = useState(plan?.date_to ?? plan?.date_from ?? todayIso())
  const [content, setContent] = useState(plan?.content ?? '')
  const [kept, setKept] = useState(plan?.files ?? [])
  const [removed, setRemoved] = useState([])
  const [adding, setAdding] = useState([])
  const [message, setMessage] = useState(null)
  const [busy, setBusy] = useState(false)
  const picker = useRef(null)

  const held = kept.length + adding.length

  const pick = (list) => {
    const problems = []
    const next = [...adding]
    for (const file of list) {
      const problem = fileProblem(file, kept.length + next.length)
      if (problem) problems.push(problem)
      else next.push(file)
    }
    setAdding(next)
    setMessage(problems.length ? problems.join(' ') : null)
    if (picker.current) picker.current.value = ''
  }

  const setDay = (iso) => {
    setFrom(iso)
    setTo(iso)
  }
  const setWeek = () => {
    const week = weekOf(from)
    setFrom(week.from)
    setTo(week.to)
  }

  const submit = async (e) => {
    e.preventDefault()
    const problem = planProblem({ title, from, to, content, documents: held })
    if (problem) {
      setMessage(problem)
      return
    }
    setBusy(true)
    setMessage(null)
    try {
      const body = { title: title.trim(), date_from: from, date_to: to || from, content }
      let current = saved
      if (current) {
        current = await api.updateLessonPlan(schoolId, current.id, body)
      } else {
        current = await api.createLessonPlan(schoolId, { ...body, teacher_id: teacherId })
      }
      setSaved(current)

      for (const file of removed) await api.deleteLessonPlanFile(schoolId, current.id, file.id)
      setRemoved([])

      const failed = []
      for (const file of adding) {
        try {
          await api.uploadLessonPlanFile(schoolId, current.id, file)
        } catch (err) {
          failed.push({ file, reason: err.message })
        }
      }
      if (failed.length) {
        setAdding(failed.map((f) => f.file))
        setMessage(
          `Your lesson plan is saved, but ${failed.map((f) => `${f.file.name} (${f.reason})`).join('; ')} couldn't be uploaded. Try those again.`,
        )
        return
      }
      onSaved?.()
    } catch (err) {
      setMessage(err.message)
    } finally {
      setBusy(false)
    }
  }

  const field = 'w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm'

  return (
    <form onSubmit={submit} className="flex flex-col gap-4 rounded-lg border border-slate-200 bg-white p-4" aria-label={plan ? 'Edit lesson plan' : 'New lesson plan'}>
      <label className="flex flex-col gap-1 text-sm font-medium text-slate-800">
        Title
        <input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={160} placeholder="e.g. Fractions, week 3" className={field} />
      </label>

      <fieldset className="flex flex-col gap-2">
        <legend className="text-sm font-medium text-slate-800">Which days</legend>
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" onClick={() => setDay(todayIso())} className="rounded-full border border-slate-300 px-3 py-1 text-sm hover:border-slate-400">Today</button>
          <button type="button" onClick={setWeek} className="rounded-full border border-slate-300 px-3 py-1 text-sm hover:border-slate-400">This week (Mon–Fri)</button>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <label className="flex items-center gap-2">
            From
            <input type="date" value={from} onChange={(e) => { setFrom(e.target.value); if (to < e.target.value) setTo(e.target.value) }} className="rounded-md border border-slate-300 px-2 py-1.5" />
          </label>
          <label className="flex items-center gap-2">
            To
            <input type="date" value={to} min={from} onChange={(e) => setTo(e.target.value)} className="rounded-md border border-slate-300 px-2 py-1.5" />
          </label>
        </div>
      </fieldset>

      <label className="flex flex-col gap-1 text-sm font-medium text-slate-800">
        Write your plan
        <textarea
          value={content}
          onChange={(e) => setContent(e.target.value)}
          rows={8}
          maxLength={20000}
          placeholder="What you will teach, activities, homework, anything the coordinator should know."
          className={`${field} font-normal`}
        />
      </label>

      <div className="flex flex-col gap-2">
        <p className="text-sm font-medium text-slate-800">Or attach documents</p>
        <p className="text-xs text-slate-500">
          Word, Excel, PowerPoint, PDF, a picture or a text file. Up to {MAX_FILES} documents, {MAX_FILE_MB} MB each.
        </p>
        <input
          ref={picker}
          type="file"
          multiple
          accept={FILE_ACCEPT}
          aria-label="Attach documents"
          onChange={(e) => pick([...e.target.files])}
          className="text-sm"
        />
        {(kept.length > 0 || adding.length > 0) && (
          <ul className="flex flex-col gap-1">
            {kept.map((f) => (
              <li key={`k${f.id}`} className="flex items-center justify-between gap-2 rounded-md bg-slate-50 px-3 py-2 text-sm">
                <span className="min-w-0 truncate">{f.filename} <span className="text-slate-500">· {formatSize(f.size_bytes)}</span></span>
                <button
                  type="button"
                  onClick={() => { setKept(kept.filter((x) => x.id !== f.id)); setRemoved([...removed, f]) }}
                  className="text-slate-600 underline underline-offset-2 hover:text-slate-900"
                  aria-label={`Remove ${f.filename}`}
                >
                  Remove
                </button>
              </li>
            ))}
            {adding.map((f, i) => (
              <li key={`n${i}-${f.name}`} className="flex items-center justify-between gap-2 rounded-md bg-slate-50 px-3 py-2 text-sm">
                <span className="min-w-0 truncate">{f.name} <span className="text-slate-500">· {formatSize(f.size)} · to upload</span></span>
                <button
                  type="button"
                  onClick={() => setAdding(adding.filter((_, j) => j !== i))}
                  className="text-slate-600 underline underline-offset-2 hover:text-slate-900"
                  aria-label={`Remove ${f.name}`}
                >
                  Remove
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>

      {message && <p role="alert" className="rounded-md bg-rose-50 px-3 py-2 text-sm text-rose-800">{message}</p>}

      <div className="flex flex-wrap gap-2">
        <button
          type="submit"
          disabled={busy}
          className="rounded-md bg-neutral-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-50"
        >
          {busy ? 'Saving…' : saved ? 'Save and hand in again' : 'Hand in for review'}
        </button>
        <button type="button" onClick={onCancel} disabled={busy} className="rounded-md border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-800">
          {saved && !plan ? 'Close' : 'Cancel'}
        </button>
      </div>
    </form>
  )
}
