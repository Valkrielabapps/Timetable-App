import { useEffect, useState } from 'react'
import { api } from '../api'
import { reportImport } from '../lib/samBus'
import AskSamButton from './AskSamButton'
import InfoTip from './InfoTip'

/**
 * Every section's weekly plan from the school's allotment sheet - a table per
 * class with Subjects, Periods and Teacher (backend app/services/class_plan.py).
 *
 * Reads the file, shows what it found, and asks about everything the sheet
 * leaves open (which sections, who a name is, whether two teachers split two
 * sections, how a combined entry like "Maths/Bio" should go). Nothing is saved
 * until every question is answered and the school clicks Fill in.
 */
const DAY_NAMES = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']

export default function ClassPlanImport({
  schoolId,
  file: givenFile,
  onDone,
  inputId = 'class-plan-file',
  withStaffList = false,
  title = 'Fill in every class from your file',
  blurb = 'Upload your allotment or staff sheet, in any layout: a table per class, a grid of periods, a list under each teacher, or last year’s timetable (Excel, Word, CSV, a PDF or a photo). We make the sections and fill in every plan from it.',
}) {
  const [file, setFile] = useState(givenFile ?? null)
  const [staffFile, setStaffFile] = useState(null)
  const [reading, setReading] = useState(false)
  const [preview, setPreview] = useState(null)
  const [answers, setAnswers] = useState({})
  // New teachers the school took off the list: not added when saving.
  const [removed, setRemoved] = useState([])
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState(null)
  const [result, setResult] = useState(null)
  // What the school has already (week, sections, teachers) and the import
  // it can still undo - said before a file is read.
  const [status, setStatus] = useState(null)
  const [undone, setUndone] = useState(null)
  const [dragging, setDragging] = useState(false)
  // Saving was cut off on the way back (502/504): the import may have gone through.
  const [cutOff, setCutOff] = useState(false)

  function loadStatus() {
    const p = api.classPlanStatus?.(schoolId)
    if (p && p.then) p.then(setStatus).catch(() => {})
  }
  useEffect(loadStatus, [schoolId]) // eslint-disable-line react-hooks/exhaustive-deps

  async function read(f) {
    setReading(true)
    setError(null)
    setResult(null)
    try {
      const pv = staffFile ? await api.classPlanPreview(schoolId, f, staffFile) : await api.classPlanPreview(schoolId, f)
      setPreview(pv)
      setAnswers({})
      setRemoved([])
      reportImport({
        what: title, file: f?.name, stage: 'preview', ok: true,
        notes: [
          `Read: ${pv.summary?.classes ?? 0} classes, ${pv.summary?.subjects ?? 0} subject plans${pv.from_timetable ? ', as last year’s timetable' : ''}`,
          ...(pv.week ? [`Week from the file: days ${pv.week.days.join(', ')} (0 = Monday), ${pv.week.periods} periods a day`] : []),
          ...(pv.found || []).map((x) => `Also read: ${x}`),
          ...(pv.new_teachers?.length ? [`New teachers it would add: ${pv.new_teachers.slice(0, 30).join(', ')}`] : []),
          ...(pv.new_subjects?.length ? [`New subjects it would add: ${pv.new_subjects.slice(0, 30).join(', ')}`] : []),
          ...(pv.checks || []),
          ...(pv.skipped?.length ? [`Left out because they have 0 periods: ${pv.skipped.join(', ')}`] : []),
          ...(pv.questions || []).map((q) => `Question asked: ${q.text}${q.details?.length ? ` (${q.details.slice(0, 8).join('; ')})` : ''}`),
        ],
      })
    } catch (err) {
      setError(err.message)
      setPreview(null)
      reportImport({ what: title, file: f?.name, stage: 'reading', ok: false, error: err.message })
    } finally {
      setReading(false)
    }
  }

  // The file from step 3: read it straight away.
  useEffect(() => {
    if (givenFile) {
      setFile(givenFile)
      read(givenFile)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [givenFile])

  // Saving was cut off on the way back: ask the server every few seconds
  // whether this import went in. If it did, it's shown as done, so it isn't
  // saved a second time.
  async function waitForImport(startedAt) {
    for (let i = 0; i < 20; i++) {
      await new Promise((r) => setTimeout(r, 3000))
      let st = null
      try {
        st = await api.classPlanStatus?.(schoolId)
      } catch {
        continue
      }
      if (!st) continue
      setStatus(st)
      const imp = st.last_import
      if (imp?.created_at && new Date(imp.created_at).getTime() >= startedAt - 60000) {
        // What it made, from the import's own record (counts, not lists).
        setResult({ ...(imp.summary || {}), import: imp })
        setPreview(null)
        setCutOff(false)
        setError(null)
        reportImport({ what: title, stage: 'saved', ok: true, notes: ['Finished after the reply was cut off'] })
        await onDone?.({ import: imp })
        return
      }
    }
  }

  async function save(sent = answers) {
    setSaving(true)
    setError(null)
    const startedAt = Date.now()
    try {
      const plan = removed.length ? { ...preview.plan, skip_teachers: removed } : preview.plan
      const res = await api.classPlanCommit(schoolId, plan, sent, file?.name)
      setResult(res)
      setCutOff(false)
      setUndone(null)
      setPreview(null)
      loadStatus()
      reportImport({ what: title, stage: 'saved', ok: true })
      await onDone?.(res)
    } catch (err) {
      // Cut off on the way back: the import may have finished. Asking for the
      // status shows "Imported ... Undo" if it did.
      setError(err.timedOut
        ? 'The server is taking a while to reply. Checking whether the import finished… (if nothing changes in a minute, press Fill in the plans again).'
        : err.message)
      if (err.timedOut) {
        setCutOff(true)
        waitForImport(startedAt)
      }
      reportImport({ what: title, stage: 'saving', ok: false, error: err.message })
    } finally {
      setSaving(false)
    }
  }

  async function undo(importId) {
    setError(null)
    try {
      const res = await api.classPlanUndo(schoolId, importId)
      setUndone(res)
      setResult(null)
      loadStatus()
      await onDone?.(null)
    } catch (err) {
      setError(err.message)
    }
  }

  // The last import that can still be undone: the one just saved, or one
  // from earlier (the page was reloaded since).
  const lastImport = result?.import ?? status?.last_import ?? null
  const count = (x) => (Array.isArray(x) ? x.length : Number(x) || 0)

  return (
    <section
      aria-label={title}
      className={`rounded-lg border p-4 text-sm ${dragging ? 'border-neutral-900 bg-white ring-2 ring-neutral-900/10' : 'border-slate-200 bg-slate-50'}`}
      onDragOver={(e) => {
        if (preview) return
        e.preventDefault()
        setDragging(true)
      }}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget)) setDragging(false)
      }}
      onDrop={(e) => {
        if (preview) return
        e.preventDefault()
        setDragging(false)
        const f = e.dataTransfer?.files?.[0]
        if (f) {
          setFile(f)
          setResult(null)
        }
      }}
    >
      <p className="font-medium text-slate-900">{title}</p>
      <p className="mt-0.5 text-xs text-slate-600">{blurb}</p>
      {!preview && <WhatChanges status={status} />}

      {!preview && (
        <form
          className="mt-3 flex flex-wrap items-center gap-2"
          onSubmit={(e) => {
            e.preventDefault()
            if (file) read(file)
          }}
        >
          <input
            type="file"
            id={inputId}
            accept=".xlsx,.xls,.csv,.docx,.pdf,.png,.jpg,.jpeg,.webp"
            className="sr-only"
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
          />
          <label htmlFor={inputId} className="cursor-pointer rounded-md border border-slate-300 bg-white px-3.5 py-1.5 font-medium text-slate-700 hover:bg-slate-50">
            Choose file
          </label>
          {file ? <span className="max-w-[220px] truncate text-slate-500">{file.name}</span>
            : <span className="text-xs text-slate-400">or drop the file here</span>}
          {withStaffList && (
            <>
              <input
                type="file"
                id={`${inputId}-staff`}
                accept=".xlsx,.xls,.csv,.docx,.pdf,.png,.jpg,.jpeg,.webp"
                className="sr-only"
                onChange={(e) => setStaffFile(e.target.files?.[0] ?? null)}
              />
              <label
                htmlFor={`${inputId}-staff`}
                className="cursor-pointer rounded-md border border-dashed border-slate-300 bg-white px-3.5 py-1.5 text-slate-600 hover:bg-slate-50"
              >
                {staffFile ? `Staff list: ${staffFile.name}` : '+ Staff list (optional)'}
              </label>
              <InfoTip label="Staff list">
                Add your staff list too and every short name in the timetable (“KRITHI”, “V’G”, “SUBHA”) is matched to the
                full name on it, using the subject where two names are alike. Everyone on the list is added as a teacher.
              </InfoTip>
            </>
          )}
          <button disabled={!file || reading} className="rounded-md bg-neutral-900 px-3.5 py-1.5 font-medium text-white hover:bg-neutral-700 disabled:opacity-50">
            {reading ? 'Reading…' : 'Read file'}
          </button>
        </form>
      )}


      {error && (
        <div className="mt-2">
          <p className="text-red-600">{error}</p>
          <AskSamButton />
        </div>
      )}

      {undone && (
        <p className="mt-3 rounded-md bg-slate-100 px-3 py-2 text-slate-700" role="status">
          Import undone: what it added is gone and what it changed is back
          {undone.kept > 0 ? `, except ${undone.kept} ${undone.kept === 1 ? 'thing' : 'things'} you changed again since, which ${undone.kept === 1 ? 'was' : 'were'} kept` : ''}.
        </p>
      )}

      {result && (
        <p className="mt-3 rounded-md bg-emerald-50 px-3 py-2 text-emerald-800" role="status">
          Done: {count(result.sections) > 0 && `${count(result.sections)} new sections, `}
          {count(result.requirements)} subject plans
          {result.blocks > 0 && `, ${result.blocks} choice blocks`}
          {count(result.subjects) > 0 && `, ${count(result.subjects)} new subjects`}
          {count(result.teachers) > 0 && `, ${count(result.teachers)} new teachers`}
          {result.periods > 0 && `, and your week (${result.periods} periods)`}
          {result.fixed > 0 && `, ${result.fixed} fixed periods`}
          {result.rules > 0 && `, ${result.rules} rules keeping who teaches when (on the Constraints page)`}
          {result.shorter > 0 && `, shorter days for ${result.shorter} ${result.shorter === 1 ? 'grade' : 'grades'}`}.
          {result.kept_as_version && (
            <>
              {' '}Last year’s timetable is kept as Version {result.kept_as_version.version} ({result.kept_as_version.lessons}{' '}
              lessons{result.kept_as_version.not_placed > 0 ? `, ${result.kept_as_version.not_placed} that didn’t fit your week left out` : ''}):
              open it on the Timetable tab.
            </>
          )}
        </p>
      )}

      {(!preview || cutOff) && lastImport && <UndoImport imp={lastImport} justNow={!!result} onUndo={() => undo(lastImport.id)} />}

      {preview && (
        <PreviewSteps
          preview={preview}
          answers={answers}
          setAnswers={setAnswers}
          removed={removed}
          setRemoved={setRemoved}
          saving={saving}
          onSave={save}
          onCancel={() => setPreview(null)}
        />
      )}
    </section>
  )
}

const SHORT_DAY = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']

/** What an import will and won't change, said before a file is read. */
function WhatChanges({ status }) {
  if (!status) return null
  const lines = []
  if (status.week) {
    const counts = Object.entries(status.week.periods).map(([d, n]) => [Number(d), n])
    const usual = counts.map(([, n]) => n).sort((a, b) => counts.filter(([, x]) => x === b).length - counts.filter(([, x]) => x === a).length)[0]
    const days = status.week.days
    const odd = counts.filter(([, n]) => n !== usual).map(([d, n]) => `${SHORT_DAY[d]} ${n}`)
    lines.push(`Your week is set up (${SHORT_DAY[days[0]]}–${SHORT_DAY[days[days.length - 1]]}, ${usual} periods a day${odd.length ? `; ${odd.join(', ')}` : ''}), so the file won’t change it. If last year’s was different, you’ll see that before anything is saved.`)
  } else {
    lines.push('Your week isn’t set up yet, so last year’s is used. You can change it afterwards.')
  }
  if (status.sections > 0) {
    lines.push(`You have ${status.sections} sections (${status.sections_with_plan} with a plan) and ${status.teachers} teachers. Teachers and subjects already here are matched, not added twice. For sections in the file that already have a plan, you choose whether to replace it or add to it.`)
  }
  lines.push('You can undo an import for a day after it’s made.')
  return (
    <ul aria-label="What the import changes" className="mt-2 space-y-0.5 text-xs text-slate-600">
      {lines.map((l) => <li key={l}>{l}</li>)}
    </ul>
  )
}

/** The latest import, with Undo for a day after it. Asks first. */
function UndoImport({ imp, justNow, onUndo }) {
  const [asking, setAsking] = useState(false)
  const [busy, setBusy] = useState(false)
  const s = imp.summary || {}
  const what = [
    s.sections ? `${s.sections} sections` : null,
    s.teachers ? `${s.teachers} teachers` : null,
    s.subjects ? `${s.subjects} subjects` : null,
    s.requirements ? `${s.requirements} subject plans` : null,
    s.blocks ? `${s.blocks} choice blocks` : null,
    s.rules ? `${s.rules} rules` : null,
    s.periods ? 'the week' : null,
    s.version ? `Version ${s.version} (last year’s timetable)` : null,
  ].filter(Boolean)
  const until = imp.undo_until ? new Date(imp.undo_until) : null
  const when = imp.created_at ? new Date(imp.created_at) : null
  return (
    <div className="mt-3 rounded-md border border-slate-200 bg-white px-3 py-2 text-xs text-slate-600">
      {!asking ? (
        <div className="flex flex-wrap items-center gap-2">
          <span>
            {justNow ? 'Not what you expected?' : `Imported ${imp.file_name ? `“${imp.file_name}” ` : ''}${when ? `on ${when.toLocaleString([], { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' })}` : ''}.`}
            {until ? ` You can undo it until ${until.toLocaleString([], { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' })}.` : ''}
          </span>
          <button type="button" onClick={() => setAsking(true)}
            className="rounded-md border border-slate-300 px-2.5 py-1 font-medium text-slate-700 hover:bg-slate-50">
            Undo this import
          </button>
        </div>
      ) : (
        <div role="alertdialog" aria-label="Undo the import?">
          <p className="text-slate-800">
            This removes what the import added{what.length ? ` (${what.join(', ')})` : ''} and puts back what it changed or
            replaced. Anything you’ve changed since in what it added goes too.
          </p>
          <div className="mt-2 flex gap-2">
            <button type="button" disabled={busy}
              onClick={async () => { setBusy(true); await onUndo(); setBusy(false); setAsking(false) }}
              className="rounded-md bg-neutral-900 px-3 py-1.5 font-medium text-white hover:bg-neutral-700 disabled:opacity-50">
              {busy ? 'Undoing…' : 'Undo the import'}
            </button>
            <button type="button" onClick={() => setAsking(false)}
              className="rounded-md border border-slate-300 px-3 py-1.5 font-medium text-slate-700 hover:bg-slate-50">
              Keep it
            </button>
          </div>
        </div>
      )}
    </div>
  )
}

/**
 * What was read, one box at a time: what the file is, the week, the
 * teachers and subjects it adds, what's worth checking, then each question
 * on its own, and last the plans themselves with the button that saves them.
 * Back and Next move between boxes; a question's Next waits for an answer.
 */
function PreviewSteps({ preview, answers, setAnswers, removed, setRemoved, saving, onSave, onCancel }) {
  const questions = preview.questions ?? []
  const steps = []
  steps.push({ key: 'read', title: 'What we read' })
  if (preview.new_teachers?.length > 0 || preview.staff_listed > 0) steps.push({ key: 'teachers', title: 'Teachers' })
  if (preview.new_subjects?.length > 0) steps.push({ key: 'subjects', title: 'Subjects' })
  if (preview.checks?.length > 0) steps.push({ key: 'checks', title: 'Worth checking' })
  questions.forEach((q, i) => steps.push({ key: `q:${q.id}`, title: `Question ${i + 1} of ${questions.length}`, q }))
  steps.push({ key: 'done', title: 'Ready to fill in' })
  const [at, setAt] = useState(0)
  const step = steps[Math.min(at, steps.length - 1)]
  // A tick-box question starts at its suggested ticks, so it's never waiting.
  const given = { ...Object.fromEntries(questions.filter((q) => q.multi).map((q) => [q.id, q.suggested])), ...answers }
  const unanswered = questions.filter((q) => !answerOk(q, given[q.id]))
  const waiting = step.q && !answerOk(step.q, given[step.q.id])

  function applySuggested() {
    setAnswers(Object.fromEntries(questions.map((q) => [q.id, answers[q.id] ?? q.suggested])))
    setAt(steps.length - 1)
  }

  return (
    <div className="mt-3 flex flex-col gap-3">
      <ol aria-label="Steps" className="flex flex-wrap gap-1.5">
        {steps.map((s, i) => {
          const answered = s.q && answerOk(s.q, given[s.q.id])
          return (
            <li key={s.key}>
              <button
                type="button"
                onClick={() => setAt(i)}
                aria-current={i === at ? 'step' : undefined}
                aria-label={`Go to step ${i + 1}: ${s.title}`}
                className={`h-2 rounded-full transition-all ${i === at ? 'w-6 bg-neutral-900'
                  : answered || (!s.q && i < at) ? 'w-2 bg-emerald-500' : s.q ? 'w-2 bg-sky-300' : 'w-2 bg-slate-300'}`}
              />
            </li>
          )
        })}
      </ol>

      <div className="rounded-lg border border-slate-200 bg-white p-4" role="group" aria-label={step.title}>
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
            Step {at + 1} of {steps.length} · {step.title}
          </p>
          {/* Only where there's something to answer: on the questions themselves. */}
          {step.q && (
            <button
              type="button"
              onClick={applySuggested}
              className="rounded-md border border-slate-300 px-2.5 py-1 text-xs font-medium hover:bg-slate-50"
            >
              Use the suggested answers
            </button>
          )}
        </div>
        <div className="mt-2">
          <StepBody step={step} preview={preview} answers={given} setAnswers={setAnswers}
            removed={removed} setRemoved={setRemoved} />
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        {at > 0 && (
          <button type="button" onClick={() => setAt(at - 1)}
            className="rounded-md border border-slate-300 bg-white px-4 py-2 font-medium hover:bg-slate-50">
            Back
          </button>
        )}
        {step.key !== 'done' ? (
          <button
            type="button"
            onClick={() => setAt(at + 1)}
            disabled={waiting}
            className="rounded-md bg-neutral-900 px-4 py-2 font-medium text-white hover:bg-neutral-700 disabled:opacity-50"
          >
            {waiting ? 'Pick an answer to go on' : 'Next'}
          </button>
        ) : (
          <button
            type="button"
            onClick={unanswered.length ? () => setAt(steps.findIndex((s) => s.q && !answerOk(s.q, given[s.q.id]))) : () => onSave(given)}
            disabled={saving}
            className="rounded-md bg-neutral-900 px-4 py-2 font-medium text-white hover:bg-neutral-700 disabled:opacity-50"
          >
            {saving
              ? 'Filling in…'
              : unanswered.length
                ? `Answer ${unanswered.length === 1 ? 'the question' : `${unanswered.length} questions`} first`
                : 'Fill in the plans'}
          </button>
        )}
        <AskSamButton
          label="Ask Sam about this file"
          question="Explain what you read in the file I just uploaded and the questions you're asking me, in simple words."
          className="ml-auto mt-0"
        />
        <button type="button" onClick={onCancel} className="text-sm text-slate-500 underline-offset-2 hover:underline">
          Cancel
        </button>
      </div>
    </div>
  )
}

/** The week as it was read for one section, to check against the file. */
function WeekGrid({ lessons, label }) {
  const [open, setOpen] = useState(false)
  const days = [...new Set(lessons.map((l) => l.day))].sort((a, b) => a - b)
  const periods = Math.max(0, ...lessons.map((l) => l.period))
  const at = new Map(lessons.map((l) => [`${l.day}:${l.period}`, l]))
  return (
    <div className="mb-1">
      <button type="button" onClick={() => setOpen((o) => !o)} className="text-xs text-sky-700 underline-offset-2 hover:underline"
        aria-expanded={open}>
        {open ? 'Hide the week' : 'Show the week as read'}
      </button>
      {open && (
        <div className="mt-1 overflow-x-auto">
          <table aria-label={`The week read for ${label}`} className="border-collapse text-[11px]">
            <thead>
              <tr>
                <th className="border border-slate-200 px-1" />
                {Array.from({ length: periods }, (_, i) => (
                  <th key={i} className="border border-slate-200 px-1 font-medium text-slate-500">{i + 1}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {days.map((d) => (
                <tr key={d}>
                  <th className="border border-slate-200 px-1 text-left font-medium text-slate-500">{DAY_NAMES[d]}</th>
                  {Array.from({ length: periods }, (_, i) => {
                    const l = at.get(`${d}:${i + 1}`)
                    return (
                      <td key={i} className="border border-slate-200 px-1 align-top">
                        {l && (<><span className="block text-slate-800">{l.code}</span>
                          <span className="block text-slate-500">{(l.teachers || []).join(', ')}</span></>)}
                      </td>
                    )
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}

/** An answer that can be sent: picked, and for a typed answer, typed. */
function answerOk(q, a) {
  if (!a) return false
  if (a.startsWith('text:')) return a.slice(5).trim().length > 0
  return true
}

function Chips({ items }) {
  return (
    <ul className="mt-1.5 flex flex-wrap gap-1.5">
      {items.map((x) => (
        <li key={x} className="rounded-full border border-slate-200 bg-slate-50 px-2 py-0.5 text-xs text-slate-700">{x}</li>
      ))}
    </ul>
  )
}

/** Each choice ticked or not; the answer is "pick:0,2" ("no" when none). */
function TickBoxes({ q, answer, setAnswers }) {
  const ticked = new Set(answer === 'yes' ? q.choices.map((c) => c.key)
    : answer && answer.startsWith('pick:') ? answer.slice(5).split(',').filter(Boolean) : [])
  function flip(key) {
    const next = new Set(ticked)
    next.has(key) ? next.delete(key) : next.add(key)
    const keys = q.choices.map((c) => c.key).filter((k) => next.has(k))
    setAnswers((a) => ({ ...a, [q.id]: keys.length ? `pick:${keys.join(',')}` : 'no' }))
  }
  return (
    <div className="mt-2 flex flex-col gap-1.5">
      {q.choices.map((c) => (
        <label key={c.key} className={`flex cursor-pointer items-start gap-2 rounded-md border px-3 py-2 text-slate-700 ${
          ticked.has(c.key) ? 'border-neutral-900 bg-slate-50' : 'border-slate-200 hover:bg-slate-50'}`}>
          <input type="checkbox" className="mt-0.5" checked={ticked.has(c.key)} onChange={() => flip(c.key)} />
          <span>{c.label}</span>
        </label>
      ))}
    </div>
  )
}

function StepBody({ step, preview, answers, setAnswers, removed = [], setRemoved = () => {} }) {
  const [typedText, setTypedText] = useState({})
  if (step.key === 'read') {
    return (
      <div className="flex flex-col gap-2 text-slate-700">
        <p className="text-slate-800">
          We found plans for <strong>{preview.summary.classes} classes</strong>
          {preview.lessons_per_week ? ` (your week has ${preview.lessons_per_week} lessons)` : ''}.
        </p>
        {preview.from_timetable && (
          <p className="text-xs text-slate-600">
            Read as last year’s timetable: each section’s periods of every subject counted from its week, with the
            teacher who took them and the class teacher.
          </p>
        )}
        {preview.week && (
          <p className="text-xs text-slate-600">
            Your week isn’t set up yet, so we’ll use last year’s:{' '}
            {preview.week.days.map((d) => DAY_NAMES[d]).join(', ')}, {preview.week.periods} periods a day
            {Object.keys(preview.week.day_periods || {}).length > 0
              ? ` (${Object.entries(preview.week.day_periods).map(([d, n]) => `${DAY_NAMES[d]} ${n}`).join(', ')})`
              : ''}
            {preview.week.breaks?.length > 0
              ? `, with ${preview.week.breaks.map((b) => `${b.name.toLowerCase()} after period ${b.after}`).join(' and ')}`
              : ''}
            . You can change it afterwards in Setup.
          </p>
        )}
        {preview.found?.length > 0 && (
          <div className="text-xs text-slate-600">
            <p>Also read from the timetable:</p>
            <ul className="mt-0.5 list-disc pl-4">
              {preview.found.map((f) => <li key={f}>{f}</li>)}
            </ul>
          </div>
        )}
        {preview.skipped?.length > 0 && (
          <p className="text-xs text-slate-600">Left out because they have 0 periods: {preview.skipped.join(', ')}.</p>
        )}
      </div>
    )
  }
  if (step.key === 'teachers') {
    return (
      <div className="text-sm text-slate-700">
        {preview.staff_listed > 0 && (
          <p className="text-xs text-slate-600">Names matched to your staff list ({preview.staff_listed} people).</p>
        )}
        {preview.new_teachers?.length > 0 ? (
          <>
            <p className="mt-1">
              New teachers that will be added ({preview.new_teachers.length - removed.length}):
            </p>
            <ul className="mt-2.5 flex flex-wrap gap-2.5">
              {preview.new_teachers.filter((t) => !removed.includes(t)).map((t) => (
                <li key={t} className="relative rounded-full border border-slate-200 bg-slate-50 px-2.5 py-0.5 text-xs text-slate-700">
                  {t}
                  {/* A small cross on the top right corner of each name. */}
                  <button
                    type="button"
                    onClick={() => setRemoved((r) => [...r, t])}
                    aria-label={`Don't add ${t}`}
                    title={`Don't add ${t}`}
                    className="absolute -right-1.5 -top-1.5 flex h-4 w-4 items-center justify-center rounded-full border border-slate-300 bg-white text-[10px] leading-none text-slate-500 shadow-sm hover:border-red-300 hover:bg-red-50 hover:text-red-600"
                  >
                    ×
                  </button>
                </li>
              ))}
            </ul>
            {removed.length > 0 && (
              <div className="mt-3 text-xs text-slate-600">
                <p>
                  Not adding ({removed.length}). Their periods stay in the plan without a teacher, for you to fill in later:
                </p>
                <ul className="mt-1 flex flex-wrap gap-1.5">
                  {removed.map((t) => (
                    <li key={t} className="flex items-center gap-1 rounded-full border border-dashed border-slate-300 py-0.5 pl-2 pr-1 text-slate-400 line-through">
                      {t}
                      <button
                        type="button"
                        onClick={() => setRemoved((r) => r.filter((x) => x !== t))}
                        aria-label={`Add ${t} back`}
                        title={`Add ${t} back`}
                        className="rounded-full px-1 text-slate-500 no-underline hover:bg-slate-200 hover:text-slate-800"
                        style={{ textDecoration: 'none' }}
                      >
                        ↺
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </>
        ) : <p className="mt-1">No new teachers: everyone is already here.</p>}
      </div>
    )
  }
  if (step.key === 'subjects') {
    return (
      <div className="text-sm text-slate-700">
        <p>New subjects that will be added ({preview.new_subjects.length}):</p>
        <Chips items={preview.new_subjects} />
        <p className="mt-2 text-xs text-slate-500">A short code nobody knows yet (like “ESK”) is asked about next.</p>
      </div>
    )
  }
  if (step.key === 'checks') {
    return (
      <div className="text-amber-900">
        <p className="font-medium">Worth checking before the timetable is made</p>
        <ul className="mt-1 list-disc space-y-1 pl-4 text-xs">
          {preview.checks.map((c) => <li key={c}>{c}</li>)}
        </ul>
        <p className="mt-2 text-xs">You can fill in the plans anyway and change them afterwards.</p>
      </div>
    )
  }
  if (step.q) {
    const q = step.q
    const typed = typedText
    const setTyped = setTypedText
    return (
      <fieldset>
        <legend className="font-medium text-slate-800">{q.text}</legend>
        {q.details?.length > 0 && (
          <ul className="mt-1.5 max-h-40 list-disc overflow-y-auto pl-4 text-xs text-slate-600">
            {q.details.map((d) => <li key={d}>{d}</li>)}
          </ul>
        )}
        {q.note && <p className="mt-1 text-xs text-slate-500">{q.note}</p>}
        {q.multi ? <TickBoxes q={q} answer={answers[q.id]} setAnswers={setAnswers} /> : (
        <div className="mt-2 flex flex-col gap-1.5">
          {q.options.map((o) => (
            <label key={o.key} className={`flex cursor-pointer items-start gap-2 rounded-md border px-3 py-2 text-slate-700 ${
              answers[q.id] === o.key ? 'border-neutral-900 bg-slate-50' : 'border-slate-200 hover:bg-slate-50'}`}>
              <input
                type="radio"
                name={`plan-${q.id}`}
                className="mt-0.5"
                checked={o.input ? (answers[q.id] || '').startsWith(o.key) : answers[q.id] === o.key}
                onChange={() => setAnswers((a) => ({ ...a, [q.id]: o.input ? `${o.key}${typed[q.id] ?? ''}` : o.key }))}
              />
              <span className="flex-1">
                {o.label}
                {o.key === q.suggested && <span className="ml-1 text-xs text-slate-400">(suggested)</span>}
                {o.input && (
                  <input
                    type="text"
                    aria-label={o.label}
                    placeholder={o.input}
                    value={typed[q.id] ?? ''}
                    onChange={(e) => {
                      const v = e.target.value
                      setTyped((t) => ({ ...t, [q.id]: v }))
                      setAnswers((a) => ({ ...a, [q.id]: `${o.key}${v}` }))
                    }}
                    className="mt-1.5 block w-full rounded-md border border-slate-300 px-2 py-1 text-sm"
                  />
                )}
              </span>
            </label>
          ))}
        </div>
        )}
      </fieldset>
    )
  }
  // The last box: the plans as they'll be saved.
  return (
    <div className="text-sm text-slate-700">
      <p>
        Ready to fill in {preview.summary.classes} classes
        {preview.summary.subjects ? ` (${preview.summary.subjects} subject plans)` : ''}.
      </p>
      <details className="mt-2 rounded-md border border-slate-200 px-3 py-2">
        <summary className="cursor-pointer font-medium">What we read for each class</summary>
        <div className="mt-2 grid gap-3 sm:grid-cols-2">
          {preview.plan.tables.map((t) => (
            <div key={t.id}>
              <p className="font-medium text-slate-800">
                {t.label}
                <span className="ml-1 text-xs font-normal text-slate-500">
                  {t.sections_q ? '(sections: see question)' : `→ ${t.sections.map((x) => `${t.grade} ${x}`).join(', ')}`}
                </span>
              </p>
              {preview.plan.timetable?.lessons?.[t.label] && (
                <WeekGrid lessons={preview.plan.timetable.lessons[t.label]} label={t.label} />
              )}
              <ul className="text-xs text-slate-600">
                {t.items.map((it) => (
                  <li key={it.id}>
                    {it.raw} · {it.periods} ·{' '}
                    {it.split
                      ? it.split.map((x) => `${x.name} ${x.periods} (${x.days.map((d) => DAY_NAMES[d]).join(', ')})`).join(', ')
                      : it.teachers.join(' / ') || 'no teacher'}
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      </details>
    </div>
  )
}
