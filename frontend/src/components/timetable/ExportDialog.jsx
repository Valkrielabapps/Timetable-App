import { useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../../api'

/**
 * What to export: the whole school, one or more parts of it (its classes and
 * the teachers who teach them), or chosen classes and teachers - one by one,
 * or a range from one to another. The backend builds only those pages
 * (app/routers/timetables.py:_export_selection), so a single class comes back
 * in a moment instead of the whole school's hundred pages.
 */
const CATEGORIES = [['pre_primary', 'Pre-primary'], ['primary', 'Primary'], ['middle', 'Middle'], ['high', 'High school']]
const sectionLabel = (s) => (s.grade ? `${s.grade} ${s.name}` : s.name)
const norm = (x) => (x || '').toLowerCase()

function plural(n, one, many = `${one}s`) {
  return `${n} ${n === 1 ? one : many}`
}

export default function ExportDialog({ schoolId, sections, teachers, entries, initialFormat = 'pdf', busy, onExport, onClose }) {
  const [format, setFormat] = useState(initialFormat)
  const [scope, setScope] = useState('whole') // 'whole' | 'categories' | 'pick'
  const [withClasses, setWithClasses] = useState(true)
  const [withTeachers, setWithTeachers] = useState(true)
  const [cats, setCats] = useState(() => new Set())
  const [pickedSections, setPickedSections] = useState(() => new Set())
  const [pickedTeachers, setPickedTeachers] = useState(() => new Set())
  const [gradeCategory, setGradeCategory] = useState(null)
  const box = useRef(null)

  useEffect(() => {
    let live = true
    api.getGradeCategories(schoolId)
      .then((rows) => live && setGradeCategory(Object.fromEntries(rows.map((r) => [r.grade, r.category]))))
      .catch(() => live && setGradeCategory({}))
    return () => { live = false }
  }, [schoolId])

  useEffect(() => {
    box.current?.querySelector('button, input')?.focus()
    const onKey = (e) => e.key === 'Escape' && onClose()
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [onClose])

  // Who has a page: a section or teacher with at least one lesson.
  const { sectionsWithLessons, teachersWithLessons, teachersOf } = useMemo(() => {
    const sw = new Set()
    const tw = new Set()
    const of = new Map()
    for (const e of entries || []) {
      sw.add(e.class_group_id)
      if (e.teacher_id) {
        tw.add(e.teacher_id)
        if (!of.has(e.class_group_id)) of.set(e.class_group_id, new Set())
        of.get(e.class_group_id).add(e.teacher_id)
      }
    }
    return { sectionsWithLessons: sw, teachersWithLessons: tw, teachersOf: of }
  }, [entries])

  const inCategory = (s, key) => gradeCategory && gradeCategory[s.grade] === key
  const present = CATEGORIES.filter(([key]) => sections.some((s) => inCategory(s, key)))

  // The pages this export will hold, worked out the way the backend does.
  const chosen = useMemo(() => {
    let secs = new Set()
    let tchs = new Set()
    if (scope === 'whole') {
      secs = new Set(sections.map((s) => s.id))
      tchs = new Set(teachers.map((t) => t.id))
    } else if (scope === 'categories') {
      for (const s of sections) {
        if (![...cats].some((key) => inCategory(s, key))) continue
        secs.add(s.id)
        for (const t of teachersOf.get(s.id) || []) tchs.add(t)
        if (s.class_teacher_id) tchs.add(s.class_teacher_id)
      }
    } else {
      secs = new Set(pickedSections)
      tchs = new Set(pickedTeachers)
    }
    if (scope !== 'pick') {
      if (!withClasses) secs = new Set()
      if (!withTeachers) tchs = new Set()
    }
    return { secs, tchs }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scope, cats, pickedSections, pickedTeachers, withClasses, withTeachers, sections, teachers, teachersOf, gradeCategory])

  const classPages = [...chosen.secs].filter((id) => sectionsWithLessons.has(id)).length
  const teacherPages = [...chosen.tchs].filter((id) => teachersWithLessons.has(id)).length
  const pages = classPages + teacherPages

  function submit() {
    const parts = withClasses && withTeachers ? undefined : withClasses ? 'classes' : 'teachers'
    if (scope === 'whole') onExport(format, { parts })
    else if (scope === 'categories') onExport(format, { categories: [...cats], parts })
    else onExport(format, { sections: [...pickedSections], teachers: [...pickedTeachers] })
  }

  const radio = (value, title, hint) => (
    <label className={`flex cursor-pointer gap-2 rounded-md border p-2 ${scope === value ? 'border-neutral-900 bg-slate-50' : 'border-slate-200'}`}>
      <input type="radio" name="export-scope" checked={scope === value} onChange={() => setScope(value)} className="mt-0.5" />
      <span><span className="block font-medium text-slate-900">{title}</span><span className="text-xs text-slate-500">{hint}</span></span>
    </label>
  )

  return (
    <div role="dialog" aria-modal="true" aria-label="Export the timetable"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div ref={box} className="flex max-h-[90vh] w-full max-w-2xl flex-col rounded-xl bg-white shadow-xl">
        <div className="flex items-center justify-between border-b border-slate-100 px-5 py-3">
          <h3 className="text-base font-semibold">Export the timetable</h3>
          <div className="flex gap-1 rounded-md bg-slate-100 p-0.5 text-sm" role="radiogroup" aria-label="Format">
            {[['pdf', 'PDF'], ['xlsx', 'Excel']].map(([value, text]) => (
              <button key={value} type="button" role="radio" aria-checked={format === value} onClick={() => setFormat(value)}
                className={`rounded px-3 py-1 font-medium ${format === value ? 'bg-white shadow-sm' : 'text-slate-600'}`}>
                {text}
              </button>
            ))}
          </div>
        </div>

        <div className="flex flex-col gap-3 overflow-y-auto px-5 py-4 text-sm">
          <div className="grid gap-2 sm:grid-cols-3">
            {radio('whole', 'Whole school', 'Every class and teacher')}
            {radio('categories', 'Part of the school', 'Classes and their teachers')}
            {radio('pick', 'Choose', 'Specific classes or teachers, or a range')}
          </div>

          {scope === 'categories' && (
            <fieldset className="flex flex-wrap gap-2">
              <legend className="sr-only">Parts of the school</legend>
              {gradeCategory === null && <span className="text-slate-500">Loading…</span>}
              {gradeCategory && present.length === 0 && (
                <span className="text-slate-500">No grade is in a part of the school yet. Set them in Settings &gt; School categories.</span>
              )}
              {present.map(([key, text]) => {
                const n = sections.filter((s) => inCategory(s, key)).length
                return (
                  <label key={key} className="flex cursor-pointer items-center gap-1.5 rounded-full border border-slate-300 px-3 py-1">
                    <input type="checkbox" checked={cats.has(key)} onChange={(e) => setCats((c) => {
                      const next = new Set(c)
                      if (e.target.checked) next.add(key)
                      else next.delete(key)
                      return next
                    })} />
                    {text} <span className="text-slate-500">({plural(n, 'class', 'classes')})</span>
                  </label>
                )
              })}
            </fieldset>
          )}

          {scope === 'pick' ? (
            <div className="grid gap-3 sm:grid-cols-2">
              <PickList title="Classes" items={sections.map((s) => ({ id: s.id, label: sectionLabel(s), off: !sectionsWithLessons.has(s.id) }))}
                chosen={pickedSections} onChange={setPickedSections} />
              <PickList title="Teachers" items={teachers.map((t) => ({ id: t.id, label: t.name, off: !teachersWithLessons.has(t.id) }))}
                chosen={pickedTeachers} onChange={setPickedTeachers} />
            </div>
          ) : (
            <div className="flex flex-wrap gap-4">
              <label className="flex items-center gap-1.5"><input type="checkbox" checked={withClasses} onChange={(e) => setWithClasses(e.target.checked)} /> Class timetables</label>
              <label className="flex items-center gap-1.5"><input type="checkbox" checked={withTeachers} onChange={(e) => setWithTeachers(e.target.checked)} /> Teacher timetables</label>
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 px-5 py-3">
          <span className="text-sm text-slate-600" aria-live="polite">
            {pages === 0 ? 'Nothing chosen yet' : [classPages && plural(classPages, 'class timetable'), teacherPages && plural(teacherPages, 'teacher timetable')]
              .filter(Boolean).join(' and ')}
          </span>
          <div className="flex gap-2">
            <button type="button" onClick={onClose} className="rounded-md border border-slate-300 px-3.5 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50">
              Cancel
            </button>
            <button type="button" onClick={submit} disabled={busy || pages === 0}
              className="rounded-md bg-neutral-900 px-3.5 py-1.5 text-sm font-medium text-white hover:bg-neutral-700 disabled:opacity-50">
              {busy ? 'Preparing…' : `Download ${format === 'pdf' ? 'PDF' : 'Excel'}`}
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}

/** A list to tick: one by one, everything, or a range from one item to another. */
function PickList({ title, items, chosen, onChange }) {
  const [search, setSearch] = useState('')
  const [from, setFrom] = useState(items[0]?.id ?? '')
  const [to, setTo] = useState(items[items.length - 1]?.id ?? '')
  const shown = items.filter((x) => norm(x.label).includes(norm(search.trim())))
  const set = (ids, on) => {
    const next = new Set(chosen)
    for (const id of ids) {
      if (on) next.add(id)
      else next.delete(id)
    }
    onChange(next)
  }
  function tickRange() {
    const a = items.findIndex((x) => x.id === Number(from))
    const b = items.findIndex((x) => x.id === Number(to))
    if (a < 0 || b < 0) return
    set(items.slice(Math.min(a, b), Math.max(a, b) + 1).map((x) => x.id), true)
  }
  const select = 'min-w-0 flex-1 rounded border border-slate-300 px-1.5 py-1 text-sm'
  return (
    <fieldset className="flex min-w-0 flex-col gap-1.5 rounded-md border border-slate-200 p-2">
      <legend className="px-1 font-medium text-slate-900">{title} <span className="font-normal text-slate-500">({chosen.size} chosen)</span></legend>
      <div className="flex items-center gap-1">
        <select aria-label={`${title}: range from`} value={from} onChange={(e) => setFrom(e.target.value)} className={select}>
          {items.map((x) => <option key={x.id} value={x.id}>{x.label}</option>)}
        </select>
        <span className="text-slate-500">to</span>
        <select aria-label={`${title}: range to`} value={to} onChange={(e) => setTo(e.target.value)} className={select}>
          {items.map((x) => <option key={x.id} value={x.id}>{x.label}</option>)}
        </select>
        <button type="button" onClick={tickRange} className="flex-none rounded border border-slate-300 px-2 py-1 text-xs font-medium hover:bg-slate-50">
          Add range
        </button>
      </div>
      <input type="search" aria-label={`Search ${title.toLowerCase()}`} placeholder="Search…" value={search}
        onChange={(e) => setSearch(e.target.value)} className="rounded border border-slate-300 px-2 py-1 text-sm" />
      <div className="flex gap-3 text-xs">
        <button type="button" className="font-medium text-slate-700 underline-offset-2 hover:underline" onClick={() => set(shown.map((x) => x.id), true)}>
          Tick {search.trim() ? 'shown' : 'all'}
        </button>
        <button type="button" className="font-medium text-slate-700 underline-offset-2 hover:underline" onClick={() => set(shown.map((x) => x.id), false)}>
          Clear {search.trim() ? 'shown' : 'all'}
        </button>
      </div>
      <div className="max-h-48 overflow-y-auto">
        {shown.map((x) => (
          <label key={x.id} className="flex cursor-pointer items-center gap-2 rounded px-1 py-0.5 hover:bg-slate-50">
            <input type="checkbox" checked={chosen.has(x.id)} onChange={(e) => set([x.id], e.target.checked)} />
            <span className={x.off ? 'text-slate-400' : ''}>{x.label}</span>
            {x.off && <span className="text-xs text-slate-400">no lessons</span>}
          </label>
        ))}
        {shown.length === 0 && <p className="px-1 py-1 text-xs text-slate-500">No matches</p>}
      </div>
    </fieldset>
  )
}
