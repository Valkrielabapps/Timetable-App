import { useMemo, useState } from 'react'
import SearchableSelect from './SearchableSelect'
import { compareNames, sortSections } from '../sorting'
import InfoTip from './InfoTip'

/**
 * Freezing a subject: its lessons stay exactly where they are - periods,
 * teachers, rooms - in the sections chosen, and everything else is
 * regenerated around them. See backend/app/services/subject_freezing.py.
 *
 * The subjects offered, and where, come from the version on screen: a
 * subject can only be frozen where it has lessons to keep.
 *
 * Two ways in: a subject first (then where - the whole school, some grades,
 * some sections), or classes first (then any of the subjects taught in
 * them, several at once - one freeze each, limited to those classes).
 *
 *   freezes    the server's list (api.listSubjectFreezes)
 *   entries    the version on screen's lessons
 *   onFreeze   ({ subject_id, scope, grades?, class_group_ids?, block_mode }) => Promise
 *   onUnfreeze (freezeId) => Promise
 */
export default function SubjectFreezePanel({
  freezes, entries, sections, canFreeze, busy, onFreeze, onUnfreeze,
}) {
  const [error, setError] = useState(null)
  const [subjectId, setSubjectId] = useState(null)
  const [scope, setScope] = useState('school')
  const [grades, setGrades] = useState([])
  const [sectionIds, setSectionIds] = useState([])
  const [blockMode, setBlockMode] = useState('subject')
  const [mode, setMode] = useState('subject') // 'subject' | 'class'

  // subject id -> { name, sections: Set, blocks: Map(section id -> block entries) }
  const taught = useMemo(() => {
    const out = new Map()
    for (const e of entries) {
      if (!out.has(e.subject_id)) out.set(e.subject_id, { name: e.subject_name, sections: new Set(), blockIds: new Set() })
      const s = out.get(e.subject_id)
      s.sections.add(e.class_group_id)
      if (e.elective_block_id != null) s.blockIds.add(`${e.class_group_id}:${e.elective_block_id}`)
    }
    return out
  }, [entries])

  // Where each subject is already frozen, so the form doesn't offer it twice.
  const frozenWhere = useMemo(() => {
    const out = new Map()
    for (const f of freezes) {
      if (!out.has(f.subject_id)) out.set(f.subject_id, new Set())
      for (const id of f.class_group_ids) out.get(f.subject_id).add(id)
    }
    return out
  }, [freezes])

  const chosen = subjectId != null ? taught.get(subjectId) : null
  const subjectSections = chosen
    ? sortSections(sections.filter((cg) => chosen.sections.has(cg.id) && !frozenWhere.get(subjectId)?.has(cg.id)))
    : []
  const subjectGrades = [...new Set(subjectSections.map((cg) => cg.grade).filter(Boolean))]
  const inScope = subjectSections.filter((cg) =>
    scope === 'school' ? true : scope === 'grades' ? grades.includes(cg.grade) : sectionIds.includes(cg.id))
  const scopeHasBlock = chosen != null && inScope.some((cg) =>
    [...chosen.blockIds].some((key) => key.startsWith(`${cg.id}:`)))
  // The other subjects that share a block with this one, to name them.
  const blockMates = useMemo(() => {
    if (!chosen) return []
    const keys = chosen.blockIds
    const names = new Set()
    for (const e of entries) {
      if (e.elective_block_id != null && keys.has(`${e.class_group_id}:${e.elective_block_id}`) && e.subject_id !== subjectId) {
        names.add(e.subject_name)
      }
    }
    return [...names].sort(compareNames)
  }, [chosen, entries, subjectId])

  const chooseSubject = (id) => {
    setSubjectId(id)
    setGrades([])
    setSectionIds([])
    setBlockMode('subject')
    setError(null)
  }
  const toggle = (list, setList, value) =>
    setList(list.includes(value) ? list.filter((v) => v !== value) : [...list, value])

  const submit = async () => {
    setError(null)
    const body = {
      subject_id: subjectId,
      scope,
      grades: scope === 'grades' ? grades : null,
      class_group_ids: scope === 'sections' ? sectionIds : null,
      block_mode: scopeHasBlock ? blockMode : 'subject',
    }
    const shown = {
      subject: chosen.name,
      sectionIds: inScope.map((cg) => cg.id),
      scopeLabel: scope === 'school'
        ? 'Whole school'
        : scope === 'grades'
          ? grades.join(', ')
          : inScope.map((cg) => (cg.grade ? `${cg.grade} - ${cg.name}` : cg.name)).join(', '),
    }
    // It shows in the list straight away, so the form is done with now. If it's
    // refused the choices come back, to fix and try again.
    const chosenBefore = { subjectId, scope, grades, sectionIds, blockMode }
    chooseSubject(null)
    setScope('school')
    try {
      await onFreeze(body, shown)
    } catch (err) {
      setSubjectId(chosenBefore.subjectId)
      setScope(chosenBefore.scope)
      setGrades(chosenBefore.grades)
      setSectionIds(chosenBefore.sectionIds)
      setBlockMode(chosenBefore.blockMode)
      setError(err.message)
    }
  }
  const unfreeze = async (id) => {
    setError(null)
    try {
      await onUnfreeze(id)
    } catch (err) {
      setError(err.message)
    }
  }

  const ready = chosen && inScope.length > 0
  const subjectOptions = [...taught.entries()].map(([id, s]) => ({ value: id, label: s.name }))

  return (
    <div className="flex flex-col gap-4">
      {freezes.length === 0 ? (
        <p className="text-sm text-slate-600">No subjects are frozen.</p>
      ) : (
        <ul className="flex flex-col gap-2" aria-label="Frozen subjects">
          {freezes.map((f) => (
            <li key={f.id} className="rounded-md border border-sky-200 bg-white px-3 py-2 text-sm">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <span className="font-medium text-slate-900">❄ {f.subject}</span>
                  <span className="text-slate-600">
                    {' '}· {f.scope_label}
                    {f.scope !== 'sections' && ` (${f.section_count} section${f.section_count === 1 ? '' : 's'})`}
                    {f.frozen_from && ` · from ${f.frozen_from}`}
                  </span>
                  {f.in_blocks && (
                    <div className="text-xs text-slate-500">
                      {f.block_mode === 'block'
                        ? 'With its whole elective block'
                        : `Just ${f.subject} in its elective block - the other subjects' teachers can change`}
                    </div>
                  )}
                </div>
                {canFreeze && (
                  <button
                    type="button"
                    disabled={busy || f.pending}
                    onClick={() => unfreeze(f.id)}
                    className="rounded border border-slate-300 px-2 py-0.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                  >
                    Unfreeze
                  </button>
                )}
              </div>
              {f.stale_reasons.length > 0 && (
                <div className="mt-1.5 rounded bg-amber-50 px-2 py-1.5 text-xs text-amber-900">
                  <p className="font-medium">Out of date - generating will stop until it&rsquo;s unfrozen:</p>
                  <ul className="list-disc pl-4">
                    {f.stale_reasons.map((r) => <li key={r}>{r}</li>)}
                  </ul>
                </div>
              )}
              {f.notes.length > 0 && (
                <ul className="mt-1.5 list-disc pl-4 text-xs text-slate-600">
                  {f.notes.map((n) => <li key={n}>{n}</li>)}
                </ul>
              )}
            </li>
          ))}
        </ul>
      )}

      {canFreeze && (
        <div className="flex flex-col gap-3 rounded-md border border-slate-200 bg-white p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h4 className="flex items-center gap-1.5 text-sm font-semibold text-slate-900">Freeze subjects<InfoTip label="Freeze subjects">Keeps their lessons from the version on screen - same periods, teachers and rooms - and regenerates
              everything else around them.</InfoTip></h4>
            <div className="inline-flex rounded-md bg-slate-100 p-0.5 text-xs" role="radiogroup" aria-label="Freeze by">
              {[['subject', 'A subject'], ['class', 'Classes']].map(([value, text]) => (
                <button key={value} type="button" role="radio" aria-checked={mode === value} onClick={() => setMode(value)}
                  className={`rounded px-2.5 py-1 font-medium ${mode === value ? 'bg-white shadow-sm' : 'text-slate-600'}`}>
                  {text}
                </button>
              ))}
            </div>
          </div>
          {mode === 'class' ? (
            <FreezeByClass sections={sections} taught={taught} frozenWhere={frozenWhere} entries={entries} busy={busy}
              onFreeze={onFreeze} onError={setError} />
          ) : (<>
          <SearchableSelect
            ariaLabel="Subject to freeze"
            value={subjectId}
            onChange={chooseSubject}
            options={subjectOptions}
            placeholder="Choose a subject…"
            className="w-full sm:w-64"
          />
          {chosen && subjectSections.length === 0 && (
            <p className="text-xs text-slate-500">{chosen.name} is already frozen everywhere it&rsquo;s taught.</p>
          )}
          {chosen && subjectSections.length > 0 && (
            <>
              <fieldset className="flex flex-col gap-1.5 text-sm">
                <legend className="mb-1 text-xs font-medium text-slate-500">Where</legend>
                {[
                  ['school', `Whole school (${subjectSections.length} section${subjectSections.length === 1 ? '' : 's'})`],
                  ['grades', 'Some grades'],
                  ['sections', 'Some sections'],
                ].map(([value, label]) => (
                  <label key={value} className="flex items-center gap-2">
                    <input type="radio" name="freeze-scope" checked={scope === value} onChange={() => setScope(value)} />
                    {label}
                  </label>
                ))}
              </fieldset>
              {scope === 'grades' && (
                <div className="flex flex-wrap gap-x-4 gap-y-1 text-sm" role="group" aria-label="Grades">
                  {subjectGrades.map((g) => (
                    <label key={g} className="flex items-center gap-1.5">
                      <input type="checkbox" checked={grades.includes(g)} onChange={() => toggle(grades, setGrades, g)} />
                      {g}
                    </label>
                  ))}
                </div>
              )}
              {scope === 'sections' && (
                <div className="flex flex-wrap gap-x-4 gap-y-1 text-sm" role="group" aria-label="Sections">
                  {subjectSections.map((cg) => {
                    const label = cg.grade ? `${cg.grade} - ${cg.name}` : cg.name
                    return (
                      <label key={cg.id} className="flex items-center gap-1.5">
                        <input type="checkbox" checked={sectionIds.includes(cg.id)}
                          onChange={() => toggle(sectionIds, setSectionIds, cg.id)} />
                        {label}
                      </label>
                    )
                  })}
                </div>
              )}
              {scopeHasBlock && (
                <fieldset className="flex flex-col gap-1.5 text-sm">
                  <legend className="mb-1 text-xs font-medium text-slate-500">
                    {chosen.name} is in an elective block{blockMates.length ? ` with ${blockMates.join(', ')}` : ''}
                  </legend>
                  <label className="flex items-start gap-2">
                    <input type="radio" name="freeze-block" className="mt-1" checked={blockMode === 'subject'}
                      onChange={() => setBlockMode('subject')} />
                    <span>
                      Just {chosen.name}
                      <span className="block text-xs text-slate-500">
                        The block keeps its periods; its other subjects&rsquo; teachers can change.
                      </span>
                    </span>
                  </label>
                  <label className="flex items-start gap-2">
                    <input type="radio" name="freeze-block" className="mt-1" checked={blockMode === 'block'}
                      onChange={() => setBlockMode('block')} />
                    <span>
                      The whole block
                      <span className="block text-xs text-slate-500">Every subject in it stays exactly as it is.</span>
                    </span>
                  </label>
                </fieldset>
              )}
              <div>
                <button
                  type="button"
                  disabled={!ready || busy}
                  onClick={submit}
                  className="rounded-md bg-sky-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
                >
                  Freeze {chosen.name}
                  {ready && scope !== 'school' ? ` in ${inScope.length} section${inScope.length === 1 ? '' : 's'}` : ''}
                </button>
              </div>
            </>
          )}
          </>)}
        </div>
      )}
      {error && <p role="alert" className="text-sm text-red-600">{error}</p>}
    </div>
  )
}

const sectionLabel = (cg) => (cg.grade ? `${cg.grade} - ${cg.name}` : cg.name)

/**
 * Classes first: pick one or more classes, then tick the subjects to freeze
 * in them - several at once. Each subject becomes one freeze limited to the
 * chosen classes it's taught in (scope "sections"), so it shows in the list
 * and unfreezes on its own, exactly like one made subject first.
 */
function FreezeByClass({ sections, taught, frozenWhere, entries, busy, onFreeze, onError }) {
  const [picked, setPicked] = useState([])
  const [subjects, setSubjects] = useState([])
  const [wholeBlocks, setWholeBlocks] = useState(false)
  const [search, setSearch] = useState('')
  const [saving, setSaving] = useState(false)

  // Classes with lessons in the version on screen, in school order.
  const withLessons = useMemo(() => {
    const ids = new Set(entries.map((e) => e.class_group_id))
    return sortSections(sections.filter((cg) => ids.has(cg.id)))
  }, [sections, entries])
  const grades = [...new Set(withLessons.map((cg) => cg.grade).filter(Boolean))]
  const shown = withLessons.filter((cg) => sectionLabel(cg).toLowerCase().includes(search.trim().toLowerCase()))

  // For each subject: the chosen classes it can still be frozen in.
  const options = useMemo(() => {
    const out = []
    for (const [id, s] of taught) {
      const where = picked.filter((cid) => s.sections.has(cid) && !frozenWhere.get(id)?.has(cid))
      if (where.length) {
        out.push({ id, name: s.name, where, inBlock: where.some((cid) => [...s.blockIds].some((k) => k.startsWith(`${cid}:`))) })
      }
    }
    return out.sort((a, b) => compareNames(a.name, b.name))
  }, [taught, picked, frozenWhere])
  const ticked = options.filter((o) => subjects.includes(o.id))
  const anyBlock = ticked.some((o) => o.inBlock)

  const togglePicked = (id) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]))
  const toggleSubject = (id) => setSubjects((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]))
  const pickGrade = (g) => {
    const ids = withLessons.filter((cg) => cg.grade === g).map((cg) => cg.id)
    const all = ids.every((id) => picked.includes(id))
    setPicked((p) => (all ? p.filter((id) => !ids.includes(id)) : [...new Set([...p, ...ids])]))
  }

  async function submit() {
    onError(null)
    setSaving(true)
    const byId = new Map(sections.map((cg) => [cg.id, cg]))
    const failed = []
    for (const o of ticked) {
      try {
        await onFreeze(
          { subject_id: o.id, scope: 'sections', grades: null, class_group_ids: o.where,
            block_mode: o.inBlock && wholeBlocks ? 'block' : 'subject' },
          { subject: o.name, sectionIds: o.where, scopeLabel: o.where.map((id) => sectionLabel(byId.get(id))).join(', ') },
        )
      } catch (err) {
        failed.push(`${o.name}: ${err.message}`)
      }
    }
    setSaving(false)
    setSubjects(failed.length ? ticked.filter((o) => failed.some((f) => f.startsWith(`${o.name}:`))).map((o) => o.id) : [])
    if (failed.length) onError(failed.join(' '))
  }

  const chip = 'cursor-pointer rounded border border-slate-300 px-2 py-0.5 text-xs font-medium text-slate-700 hover:bg-slate-50'
  return (
    <div className="flex flex-col gap-3 text-sm">
      <fieldset className="flex flex-col gap-1.5">
        <legend className="mb-1 text-xs font-medium text-slate-500">Classes ({picked.length} chosen)</legend>
        {grades.length > 1 && (
          <div className="flex flex-wrap gap-1" aria-label="Whole grades">
            {grades.map((g) => (
              <button key={g} type="button" className={chip} onClick={() => pickGrade(g)}>{g}</button>
            ))}
          </div>
        )}
        {withLessons.length > 8 && (
          <input type="search" aria-label="Search classes" placeholder="Search classes…" value={search}
            onChange={(e) => setSearch(e.target.value)} className="rounded border border-slate-300 px-2 py-1" />
        )}
        <div className="flex max-h-40 flex-wrap gap-x-4 gap-y-1 overflow-y-auto" role="group" aria-label="Classes">
          {shown.map((cg) => (
            <label key={cg.id} className="flex items-center gap-1.5">
              <input type="checkbox" checked={picked.includes(cg.id)} onChange={() => togglePicked(cg.id)} />
              {sectionLabel(cg)}
            </label>
          ))}
        </div>
      </fieldset>

      {picked.length > 0 && (
        <fieldset className="flex flex-col gap-1.5">
          <legend className="mb-1 flex w-full items-center justify-between text-xs font-medium text-slate-500">
            <span>Subjects to freeze</span>
            {options.length > 1 && (
              <button type="button" className="font-medium text-slate-700 underline-offset-2 hover:underline"
                onClick={() => setSubjects(ticked.length === options.length ? [] : options.map((o) => o.id))}>
                {ticked.length === options.length ? 'Clear all' : 'Tick all'}
              </button>
            )}
          </legend>
          {options.length === 0 && <p className="text-xs text-slate-500">Everything taught here is already frozen.</p>}
          <div className="flex flex-wrap gap-x-4 gap-y-1" role="group" aria-label="Subjects to freeze">
            {options.map((o) => (
              <label key={o.id} className="flex items-center gap-1.5">
                <input type="checkbox" checked={subjects.includes(o.id)} onChange={() => toggleSubject(o.id)} />
                {o.name}
                {picked.length > 1 && o.where.length < picked.length && (
                  <span className="text-xs text-slate-500">in {o.where.length} of {picked.length}</span>
                )}
              </label>
            ))}
          </div>
        </fieldset>
      )}

      {anyBlock && (
        <label className="flex items-start gap-2">
          <input type="checkbox" className="mt-1" checked={wholeBlocks} onChange={(e) => setWholeBlocks(e.target.checked)} />
          <span>
            Keep their whole elective blocks
            <span className="block text-xs text-slate-500">
              Otherwise only the ticked subjects are kept; the blocks keep their periods and the other subjects&rsquo; teachers can change.
            </span>
          </span>
        </label>
      )}

      <div>
        <button type="button" disabled={!ticked.length || busy || saving} onClick={submit}
          className="rounded-md bg-sky-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50">
          {saving ? 'Freezing…' : ticked.length
            ? `Freeze ${ticked.length === 1 ? ticked[0].name : `${ticked.length} subjects`} in ${picked.length === 1
              ? sectionLabel(sections.find((cg) => cg.id === picked[0])) : `${picked.length} classes`}`
            : 'Freeze'}
        </button>
      </div>
    </div>
  )
}
