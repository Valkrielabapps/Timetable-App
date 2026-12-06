import { useEffect, useMemo, useState } from 'react'
import { api } from '../api'
import { reportImport } from '../lib/samBus'
import AskSamButton from './AskSamButton'

const RESOURCES = {
  subjects: {
    label: 'Subjects',
    columns: 'name, required_room_type',
    smart: 'Upload your subject list as Excel, CSV, a Word document, a PDF or a photo, in any layout. You check what we found before anything is saved.',
    // What the reader takes (app/services/smart_import.py:read_sheets). PDFs
    // and photos are read by the AI, on plans that include it.
    accept: '.csv,.xlsx,.xls,.docx,.txt,.pdf,.png,.jpg,.jpeg,.webp',
  },
  rooms: { label: 'Rooms', columns: 'name, capacity, room_type' },
  teachers: {
    label: 'Teachers',
    columns: 'name, email, max_periods_per_week, qualified_subjects, qualified_grades (empty = every grade)',
    note: 'Teachers already here keep their subjects; the file only adds to them.',
    smart: 'Upload your staff list as Excel, CSV, a Word document, a PDF or a photo, in any layout. We pick out names, subjects, classes and workload, and you check it all before anything is saved.',
    accept: '.csv,.xlsx,.xls,.docx,.txt,.pdf,.png,.jpg,.jpeg,.webp',
  },
  'class-groups': { label: 'Class groups (sections)', columns: 'name, grade, student_count' },
}

/**
 * Upload a CSV or .xlsx to create/update many rows at once, instead of
 * one at a time through the panels below. Upserts by name (see
 * backend/app/services/bulk_import.py) so re-uploading the same file
 * after fixing a typo updates rather than duplicates, and one bad row
 * doesn't block the rest of the file - the result summary below the
 * form always shows created/updated counts plus any per-row errors.
 *
 * Teachers' "qualified_subjects" column is matched against subjects
 * already in this school, so import subjects first if you're doing a
 * from-scratch setup. Their "qualified_grades" column is matched against
 * the grades of the school's sections ("6", "Class 6" and "Grade 6" all
 * work, "6-8" is a range), and an empty cell means every grade.
 *
 * `resource` locks this panel to exactly one resource type - no dropdown
 * to switch it. Each embedding page (Subjects, Teachers) is already
 * unambiguous about what it imports, so offering "import rooms" from the
 * Teachers page (or vice versa) was a leftover from when this was one
 * shared panel with a "pick a resource" step; letting the Teachers page
 * import Subjects was actively confusing, not just superfluous.
 */
export default function BulkImportPanel({ schoolId, onImported, resource, onFileRead, file: givenFile }) {
  const [file, setFile] = useState(null)
  const [uploading, setUploading] = useState(false)
  const [result, setResult] = useState(null)
  const [error, setError] = useState(null)
  // A school's own sheet is shown first and saved only on Import.
  const [preview, setPreview] = useState(null)
  const [saving, setSaving] = useState(false)

  const meta = RESOURCES[resource]
  const what = `${meta.label} list`

  async function handleUpload(e) {
    e.preventDefault()
    if (!file) return
    if (await read(file)) e.target.reset()
  }

  // Reads a file (picked here, or handed over - e.g. dropped into Sam's
  // chat). True when it was read.
  async function read(file) {
    setUploading(true)
    setError(null)
    setResult(null)
    setPreview(null)
    try {
      if (meta.smart) {
        const pv = await api.bulkImportPreview(resource, schoolId, file)
        setPreview(pv)
        reportImport({
          what, file: file.name, stage: 'preview', ok: true,
          notes: [
            ...(pv.checks || []),
            ...(pv.doubtful?.length ? [`Not sure about (shown in amber): ${pv.doubtful.join(', ')}`] : []),
          ],
        })
        // The caller may keep the file: the same sheet often holds every class's plan.
        onFileRead?.(file)
      } else {
        const res = await api.bulkImport(resource, schoolId, file)
        setResult(res)
        reportImport({ what, file: file.name, stage: 'saved', ok: true, notes: res.errors })
        if (onImported) await onImported()
      }
      setFile(null)
      return true
    } catch (err) {
      setError(err.message)
      reportImport({ what, file: file.name, stage: 'reading', ok: false, error: err.message })
      return false
    } finally {
      setUploading(false)
    }
  }

  // A file handed over: read straight away when there's a preview to check
  // first; a plain import (rooms) waits for the Import button.
  useEffect(() => {
    if (!givenFile) return
    if (meta.smart) read(givenFile)
    else setFile(givenFile)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [givenFile])

  async function handleCommit(rows, remember = [], leftOut = 0) {
    setSaving(true)
    setError(null)
    try {
      // Short forms the answers confirmed are kept, so no import asks again.
      const res = remember.length
        ? await api.bulkImportCommit(resource, schoolId, rows, remember)
        : await api.bulkImportCommit(resource, schoolId, rows)
      // Keep how it was read alongside what was saved.
      setResult({ ...res, sheet: preview.sheet, read_as: preview.read_as, matched: preview.matched, left_out: leftOut })
      reportImport({ what, stage: 'saved', ok: true, notes: res.errors })
      setPreview(null)
      if (onImported) await onImported()
    } catch (err) {
      setError(err.message)
      reportImport({ what, stage: 'saving', ok: false, error: err.message })
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="rounded-lg border border-slate-200 p-4">
      <h3 className="text-sm font-medium">Bulk import {meta.label.toLowerCase()}</h3>
      <p className="mt-1 text-xs text-slate-500">
        {meta.smart ?? 'Upload a CSV or Excel file to add or update many at once.'}
        {meta.note && <> {meta.note}</>}
      </p>

      <form onSubmit={handleUpload} className="mt-3 flex flex-wrap items-center gap-2">
        {/* The native file input renders as plain text in some browsers,
            not obviously clickable next to the "Import" button - hidden
            (not removed, still what actually opens the file dialog and
            holds the value) in favor of a label styled to look like the
            other secondary buttons on this page. */}
        <input
          type="file"
          id={`bulk-import-file-${resource}`}
          accept={meta.accept ?? (meta.smart ? '.csv,.xlsx,.docx,.pdf,.png,.jpg,.jpeg,.webp' : '.csv,.xlsx')}
          disabled={uploading || saving}
          onChange={(e) => setFile(e.target.files?.[0] ?? null)}
          className="sr-only"
        />
        <label
          htmlFor={`bulk-import-file-${resource}`}
          className={`rounded-md border border-slate-300 px-3.5 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 ${
            uploading ? 'pointer-events-none opacity-50' : 'cursor-pointer'
          }`}
        >
          Choose file
        </label>
        {file && <span className="max-w-[200px] truncate text-sm text-slate-500">{file.name}</span>}
        <button
          disabled={!file || uploading || saving}
          className="rounded-md bg-neutral-900 px-3.5 py-1.5 text-sm font-medium text-white hover:bg-neutral-700 disabled:opacity-50"
        >
          {meta.smart ? (uploading ? 'Reading…' : 'Read file') : uploading ? 'Importing…' : 'Import'}
        </button>
        <a
          href={api.bulkImportTemplateUrl(resource)}
          className="text-xs text-slate-500 underline hover:text-slate-700"
        >
          Download template
        </a>
      </form>

      {!meta.smart && <p className="mt-2 text-xs text-slate-400">Columns: {meta.columns}</p>}

      {error && (
        <div className="mt-2">
          <p className="text-sm text-red-600">{error}</p>
          <AskSamButton />
        </div>
      )}

      {preview && (
        <ImportPreview
          preview={preview}
          saving={saving}
          onImport={handleCommit}
          onCancel={() => setPreview(null)}
        />
      )}

      {result && (
        <div className="mt-3 rounded-md bg-slate-50 p-3 text-xs">
          <p className="font-medium text-slate-700">
            {result.created} created, {result.updated} updated
            {result.left_out > 0 && `, ${result.left_out} left out by you`}
            {result.errors.length > 0 && `, ${result.errors.length} row(s) skipped`}
          </p>
          {result.read_as?.length > 0 && (
            <p className="mt-1.5 text-slate-600">
              Read {source(result.sheet) ? `${source(result.sheet)}, ` : ''}
              taking {result.read_as.join(', ')}.
            </p>
          )}
          {result.matched?.length > 0 && (
            <p className="mt-1 text-slate-600">Matched {result.matched.join(', ')}.</p>
          )}
          {result.new_subjects?.length > 0 && (
            <p className="mt-1 text-slate-600">
              Added {result.new_subjects.length === 1 ? 'a new subject' : `${result.new_subjects.length} new subjects`}:{' '}
              {result.new_subjects.join(', ')}.
            </p>
          )}
          {result.errors.length > 0 && (
            <>
              <ul className="mt-1.5 list-disc space-y-0.5 pl-4 text-amber-700">
                {result.errors.map((msg, i) => (
                  <li key={i}>{msg}</li>
                ))}
              </ul>
              <AskSamButton question="Why were some rows skipped, and how do I add them?" />
            </>
          )}
        </div>
      )}
    </div>
  )
}

// Where in the file the list was found: an Excel sheet by its name, a Word
// document's table or text as the backend describes it, nothing for a CSV.
function source(sheet) {
  if (!sheet || sheet === 'CSV') return ''
  return sheet.includes('the document') ? sheet : `the sheet \u201c${sheet}\u201d`
}

function plural(n, one, many = `${one}s`) {
  return `${n} ${n === 1 ? one : many}`
}

/**
 * The sheet as it will be saved, before anything is: how it was read, the
 * first rows (and any row with something to check), readings only the AI
 * made in amber, and what the checks found. Import saves exactly these rows.
 */
const NO_QUESTIONS = []
const norm = (x) => x.trim().toLowerCase().replace(/\s+/g, ' ')

/**
 * The previewed rows with the chosen answers made: each answer is a list of
 * {row, field, remove, add} (backend/app/services/smart_import.py:make_questions,
 * apply_edits does the same there).
 */
export function applyEdits(rows, edits) {
  const out = rows.map((r) => ({ ...r }))
  for (const e of edits) {
    const r = out[e.row]
    if (!r) continue
    const gone = new Set(e.remove.map(norm))
    if (e.field === 'name') {
      if (gone.has(norm(r.name || ''))) r.name = e.add[0]
    } else {
      const items = (r[e.field] || '').split(';').map((x) => x.trim()).filter((x) => x && !gone.has(norm(x)))
      for (const a of e.add) if (!items.some((x) => norm(x) === norm(a))) items.push(a)
      r[e.field] = items.join(';')
    }
  }
  return out
}

function ImportPreview({ preview, saving, onImport, onCancel }) {
  const teachers = preview.kind === 'teachers'
  const questions = preview.questions || NO_QUESTIONS
  const [answers, setAnswers] = useState({})
  const unanswered = questions.filter((q) => answers[q.id] === undefined).length
  const rows = useMemo(
    () => applyEdits(preview.rows, questions.flatMap((q) => (answers[q.id] === undefined ? [] : q.options[answers[q.id]].edits))),
    [preview.rows, questions, answers],
  )
  const remember = questions.flatMap((q) => (answers[q.id] === undefined ? [] : q.options[answers[q.id]].remember || []))
  const doubtful = new Set(preview.doubtful)
  const notes = preview.row_notes
  // Every row is shown, and each can be corrected or left out: what's ticked,
  // as corrected here, is exactly what Import saves.
  const [fixes, setFixes] = useState({})
  const [left, setLeft] = useState(() => new Set())
  const edited = useMemo(
    () => rows.map((r, i) => (fixes[i] ? { ...r, ...fixes[i] } : r)),
    [rows, fixes],
  )
  const keep = edited.filter((r, i) => !left.has(i) && (r.name || '').trim())
  const what = teachers ? 'teacher' : 'subject'
  const count = keep.length
  const pending = new Set(questions.filter((q) => answers[q.id] === undefined)
    .flatMap((q) => q.options.flatMap((o) => o.edits.map((e) => e.row))))
  const fix = (i, field, value) => setFixes((m) => ({ ...m, [i]: { ...m[i], [field]: value } }))
  const leave = (i, out) => setLeft((s) => {
    const next = new Set(s)
    if (out) next.add(i)
    else next.delete(i)
    return next
  })

  return (
    <section aria-label="Check before importing" className="mt-3 rounded-md border border-slate-200 bg-white p-3 text-xs">
      <p className="text-sm font-medium text-slate-800">
        We found {plural(preview.total, what)}
        {teachers && ` and ${plural(preview.subject_count, 'subject')}`}. Here’s how we read it.
      </p>
      {preview.read_as.length > 0 && (
        <p className="mt-1 text-slate-600">
          {source(preview.sheet) ? `From ${source(preview.sheet)}, taking ` : 'Taking '}
          {preview.read_as.join(', ')}.
        </p>
      )}
      {preview.used_ai === false && (
        <p className="mt-1 rounded-md bg-slate-50 px-2 py-1.5 text-slate-700">
          Read with the built-in rules only: the AI wasn&rsquo;t available just now. Short forms the rules don&rsquo;t know
          are kept as typed, so check the names below and fix any, or try again in a little while.
        </p>
      )}
      {preview.matched.length > 0 && (
        <p className="mt-1 text-slate-600">
          Matched{' '}
          {preview.matched.map((m, i) => (
            <span key={m}>
              {i > 0 && ', '}
              {doubtful.has(m) ? (
                <mark className="rounded bg-amber-100 px-0.5 text-amber-900" title="Only the AI read it this way: check it">
                  {m}?
                </mark>
              ) : (
                m
              )}
            </span>
          ))}
          .
        </p>
      )}
      {preview.new_subjects.length > 0 && (
        <p className="mt-1 text-slate-600">
          {plural(preview.new_subjects.length, 'new subject')} will be added: {preview.new_subjects.join(', ')}.
        </p>
      )}
      {preview.will_update > 0 && (
        <p className="mt-1 text-slate-600">
          {plural(preview.will_update, `${what} is`, `${what}s are`)} already here
          {teachers ? ' and keep what they teach; the sheet adds to it.' : ' and will be updated.'}
        </p>
      )}

      {preview.checks.length > 0 && (
        <div className="mt-2 rounded-md border border-amber-200 bg-amber-50 p-2 text-amber-900">
          <p className="font-medium">Worth checking</p>
          <ul className="mt-1 list-disc space-y-0.5 pl-4">
            {preview.checks.map((c) => (
              <li key={c}>{c}</li>
            ))}
          </ul>
          <p className="mt-1">Import anyway, or fix the sheet and read it again.</p>
        </div>
      )}

      {questions.length > 0 && (
        <div className="mt-2 rounded-md border border-sky-200 bg-sky-50 p-2 text-slate-800">
          <p className="font-medium">
            {questions.length === 1 ? 'One question' : `${questions.length} questions`} before importing, so nothing
            is guessed
          </p>
          <ol className="mt-1.5 space-y-2">
            {questions.map((q, qi) => (
              <li key={q.id}>
                <fieldset>
                  <legend className="font-medium">{qi + 1}. {q.text}</legend>
                  <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1">
                    {q.options.map((o, oi) => (
                      <label key={o.label} className="flex cursor-pointer items-center gap-1.5">
                        <input
                          type="radio"
                          name={`q-${q.id}`}
                          checked={answers[q.id] === oi}
                          onChange={() => setAnswers((a) => ({ ...a, [q.id]: oi }))}
                        />
                        {o.label}
                      </label>
                    ))}
                  </div>
                </fieldset>
              </li>
            ))}
          </ol>
        </div>
      )}

      {teachers ? (
        <TeacherRows
          rows={edited}
          notes={notes}
          existing={preview.existing_teachers || {}}
          pending={pending}
          left={left}
          onFix={fix}
          onLeave={leave}
        />
      ) : (
        <SubjectRows
          rows={edited}
          notes={notes}
          existing={preview.existing_subjects || []}
          pending={pending}
          left={left}
          onRename={(i, name) => fix(i, 'name', name)}
          onLeave={leave}
        />
      )}

      <div className="mt-3 flex gap-2">
        <button
          type="button"
          onClick={() => onImport(keep, remember, preview.total - keep.length)}
          disabled={saving || count === 0 || unanswered > 0}
          className="rounded-md bg-neutral-900 px-3.5 py-1.5 text-sm font-medium text-white hover:bg-neutral-700 disabled:opacity-50"
        >
          {saving
            ? 'Importing…'
            : unanswered > 0
              ? `Answer ${unanswered === 1 ? 'the question' : `${unanswered} questions`} to import`
              : `Import ${plural(count, what)}`}
        </button>
        <button
          type="button"
          onClick={onCancel}
          disabled={saving}
          className="rounded-md border border-slate-300 px-3.5 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
        >
          Cancel
        </button>
      </div>
    </section>
  )
}

const STATUS = {
  here: { text: 'Already here', cls: 'bg-slate-100 text-slate-700', tip: 'Matches a subject the school already has' },
  new: { text: 'New', cls: 'bg-emerald-50 text-emerald-800', tip: 'Will be added as a new subject' },
  suggested: { text: 'Suggested', cls: 'bg-sky-100 text-sky-900', tip: 'Answer the question above to settle it' },
  out: { text: 'Left out', cls: 'bg-slate-100 text-slate-500', tip: 'Won’t be imported' },
}

/**
 * A subject list's rows, every one of them: whether each is a subject
 * already here, a new one or a suggestion still to answer, its notes, and
 * a name the school can fix or a tick to leave it out. What's ticked, as
 * named here, is exactly what Import saves.
 */
function SubjectRows({ rows, notes, existing, pending, left, onRename, onLeave }) {
  const here = new Set(existing.map(norm))
  const kept = rows.filter((r, i) => !left.has(i) && (r.name || '').trim())
  const times = {}
  for (const r of kept) times[norm(r.name)] = (times[norm(r.name)] || 0) + 1
  return (
    <div className="mt-2 max-h-96 overflow-auto rounded-md border border-slate-100">
      <table className="w-full text-left">
        <thead className="sticky top-0 bg-white text-slate-500">
          <tr>
            <th className="w-8 py-1 pl-2 font-medium"><span className="sr-only">Import</span></th>
            <th className="py-1 pr-3 font-medium">Subject</th>
            <th className="py-1 pr-3 font-medium">Room type</th>
            <th className="py-1 pr-2 font-medium">Status</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => {
            const out = left.has(i)
            const name = row.name || ''
            const status = out ? 'out' : pending.has(i) ? 'suggested' : here.has(norm(name)) ? 'here' : 'new'
            const twice = !out && name.trim() && times[norm(name)] > 1
            const n = [...(notes[i] || []), ...(twice ? ['Also on another row: saved once'] : [])]
            return (
              <tr key={i} className={`border-t border-slate-100 align-top ${out ? 'opacity-60' : n.length ? 'bg-amber-50' : ''}`}>
                <td className="py-1 pl-2">
                  <input
                    type="checkbox"
                    aria-label={`Import ${name || `row ${i + 1}`}`}
                    checked={!out}
                    onChange={(e) => onLeave(i, !e.target.checked)}
                  />
                </td>
                <td className="py-1 pr-3 text-slate-800">
                  <input
                    aria-label={`Name of row ${i + 1}`}
                    value={name}
                    disabled={out}
                    maxLength={100}
                    onChange={(e) => onRename(i, e.target.value)}
                    className="w-full min-w-[10rem] rounded border border-transparent px-1 py-0.5 hover:border-slate-300 focus:border-neutral-900 focus:outline-none disabled:bg-transparent"
                  />
                  {n.map((note) => (
                    <div key={note} className="px-1 text-amber-800">{note}</div>
                  ))}
                </td>
                <td className="py-1 pr-3">{row.required_room_type || '—'}</td>
                <td className="py-1 pr-2">
                  <span title={STATUS[status].tip} className={`whitespace-nowrap rounded px-1.5 py-0.5 font-medium ${STATUS[status].cls}`}>
                    {STATUS[status].text}
                  </span>
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

const items = (v) => (v || '').split(/[;,]/).map((x) => x.trim()).filter(Boolean)

const TEACHER_STATUS = {
  here: { text: 'Already here', cls: 'bg-slate-100 text-slate-700' },
  new: { text: 'New', cls: 'bg-emerald-50 text-emerald-800' },
  suggested: { text: 'Suggested', cls: 'bg-sky-100 text-sky-900' },
  out: { text: 'Left out', cls: 'bg-slate-100 text-slate-500' },
}

/** What importing this row does to a teacher already here: it only adds. */
function addsTo(row, was) {
  const have = new Set(was.subjects.map(norm))
  const subjects = items(row.qualified_subjects).filter((x) => !have.has(norm(x)))
  const grades = was.grades.length ? items(row.qualified_grades).filter((g) => !was.grades.map(norm).includes(norm(g))) : []
  const out = []
  if (subjects.length) out.push(`adds ${subjects.join(', ')}`)
  if (grades.length) out.push(`adds ${grades.join(', ')}`)
  if (row.email && norm(row.email) !== norm(was.email || '')) out.push(`email ${row.email}`)
  if (row.max_periods_per_week && String(row.max_periods_per_week) !== String(was.max_periods_per_week ?? '')) {
    out.push(`at most ${row.max_periods_per_week} a week`)
  }
  return out.length ? out.join('; ') : 'no change'
}

/**
 * A staff list's rows, every one: new or already here (and what the import
 * adds for them - it never removes anything), subjects and grades that can be
 * corrected, notes, and a tick to leave a row out. What's ticked, as
 * corrected here, is exactly what Import saves.
 */
function TeacherRows({ rows, notes, existing, pending, left, onFix, onLeave }) {
  const here = Object.fromEntries(Object.entries(existing).map(([n, v]) => [norm(n), v]))
  const kept = rows.filter((r, i) => !left.has(i) && (r.name || '').trim())
  const times = {}
  for (const r of kept) times[norm(r.name)] = (times[norm(r.name)] || 0) + 1
  const input = 'w-full rounded border border-transparent px-1 py-0.5 hover:border-slate-300 focus:border-neutral-900 focus:outline-none disabled:bg-transparent'
  return (
    <div className="mt-2 max-h-[28rem] overflow-auto rounded-md border border-slate-100">
      <table className="w-full min-w-[44rem] text-left">
        <thead className="sticky top-0 bg-white text-slate-500">
          <tr>
            <th className="w-8 py-1 pl-2 font-medium"><span className="sr-only">Import</span></th>
            <th className="py-1 pr-2 font-medium">Teacher</th>
            <th className="py-1 pr-2 font-medium">Subjects</th>
            <th className="py-1 pr-2 font-medium">Grades</th>
            <th className="py-1 pr-2 font-medium">Periods a week</th>
            <th className="py-1 pr-2 font-medium">Status</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => {
            const out = left.has(i)
            const name = row.name || ''
            const was = here[norm(name)]
            const status = out ? 'out' : pending.has(i) ? 'suggested' : was ? 'here' : 'new'
            const twice = !out && name.trim() && times[norm(name)] > 1
            const n = [...(notes[i] || []), ...(twice ? ['Also on another row: combined into one teacher'] : [])]
            const field = (key, label, extra = {}) => (
              <input
                aria-label={`${label} of row ${i + 1}`}
                value={(row[key] || '').split(';').join('; ')}
                disabled={out}
                onChange={(e) => onFix(i, key, e.target.value)}
                className={input}
                {...extra}
              />
            )
            return (
              <tr key={i} className={`border-t border-slate-100 align-top ${out ? 'opacity-60' : n.length ? 'bg-amber-50' : ''}`}>
                <td className="py-1 pl-2">
                  <input type="checkbox" aria-label={`Import ${name || `row ${i + 1}`}`} checked={!out}
                    onChange={(e) => onLeave(i, !e.target.checked)} />
                </td>
                <td className="min-w-[10rem] py-1 pr-2 text-slate-800">
                  {field('name', 'Name', { maxLength: 100 })}
                  {row.email && <div className="px-1 text-slate-500">{row.email}</div>}
                  {n.map((note) => <div key={note} className="px-1 text-amber-800">{note}</div>)}
                </td>
                <td className="min-w-[10rem] py-1 pr-2">{field('qualified_subjects', 'Subjects', { placeholder: 'None' })}</td>
                <td className="min-w-[8rem] py-1 pr-2">
                  {field('qualified_grades', 'Grades', { placeholder: was ? 'Unchanged' : 'Every grade' })}
                </td>
                <td className="py-1 pr-2">{row.max_periods_per_week || '—'}</td>
                <td className="py-1 pr-2">
                  <span className={`whitespace-nowrap rounded px-1.5 py-0.5 font-medium ${TEACHER_STATUS[status].cls}`}>
                    {TEACHER_STATUS[status].text}
                  </span>
                  {was && !out && <div className="mt-0.5 text-slate-500">{addsTo(row, was)}</div>}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
