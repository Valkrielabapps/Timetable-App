import { useMemo, useRef, useState } from 'react'
import {
  DAY_SHORT, calendarUrl, groupCover, myCover, sectionCells, sectionLabel, shortDate,
  teacherCells, teacherDay, teachersWithLessons, sectionsWithLessons, weekLayout,
} from './staffLogic'
import { todayIso, weekdayOf } from '../substitutionSummary'

/**
 * The staff portal's pages that read the timetable: one person's week or day,
 * everyone's weeks, and the cover a teacher has been given. The same pages as
 * the phone app, laid out for a wider screen.
 */

export function Notice({ title, children, action }) {
  return (
    <div className="mx-auto max-w-md rounded-lg border border-slate-200 bg-white p-6 text-center">
      <h2 className="text-base font-semibold text-slate-900">{title}</h2>
      {children && <p className="mt-1 text-sm text-slate-500">{children}</p>}
      {action}
    </div>
  )
}

function Pill({ on, onClick, children }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={on}
      className={`rounded-full border px-3 py-1 text-sm ${
        on ? 'border-neutral-900 bg-neutral-900 text-white' : 'border-slate-300 bg-white text-slate-700 hover:border-slate-400'
      }`}
    >
      {children}
    </button>
  )
}

/** A whole week: days across, periods down. `cells` maps a period id to { top, lines }. */
export function WeekTable({ layout, cells, today, label }) {
  return (
    <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
      <table className="w-full min-w-[34rem] table-fixed border-collapse text-xs" aria-label={label}>
        <thead>
          <tr className="bg-slate-50 text-slate-500">
            <th className="w-12 p-1.5 text-left font-medium" scope="col"><span className="sr-only">Period</span></th>
            {layout.days.map((d) => (
              <th key={d} scope="col" className={`p-1.5 font-medium ${d === today ? 'text-slate-900' : ''}`}>
                {DAY_SHORT[d]}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {layout.rows.map((row) =>
            row.band ? (
              <tr key={row.order} className="bg-slate-50">
                <td colSpan={layout.days.length + 1} className="px-2 py-0.5 text-center text-[10px] uppercase tracking-wide text-slate-400">
                  {row.label}
                </td>
              </tr>
            ) : (
              <tr key={row.order} className="border-t border-slate-100">
                <th scope="row" className="p-1.5 text-left font-medium text-slate-500">{row.label}</th>
                {layout.days.map((d) => {
                  const period = layout.at(d, row.order)
                  const cell = period ? cells.get(period.id) : null
                  return (
                    <td
                      key={d}
                      className={`h-14 border-l border-slate-100 p-1 align-top ${period ? '' : 'bg-slate-50'}`}
                      data-testid={cell ? 'cell' : undefined}
                    >
                      {cell && (
                        <div className="h-full rounded bg-slate-100 px-1.5 py-1">
                          <div className="truncate font-semibold text-slate-900">{cell.top}</div>
                          {cell.lines.map((l) => (
                            <div key={l} className="truncate text-slate-500">{l}</div>
                          ))}
                        </div>
                      )}
                    </td>
                  )
                })}
              </tr>
            ),
          )}
        </tbody>
      </table>
    </div>
  )
}

/** One teacher's day, a card per period. */
function DayList({ periods, entries, teacherId, day }) {
  const rows = useMemo(() => teacherDay(periods, entries, teacherId, day), [periods, entries, teacherId, day])
  return (
    <ul className="flex flex-col gap-2">
      {rows.map(({ period, entries: here }) => {
        const lesson = period.kind ? period.kind === 'lesson' : !period.is_break
        if (!lesson) {
          return (
            <li key={period.id} className="rounded-md bg-slate-100 px-3 py-1.5 text-xs text-slate-500">
              {period.label || 'Break'}
            </li>
          )
        }
        const first = here[0]
        const sections = [...new Set(here.map((e) => e.class_group_name))].join(', ')
        return (
          <li key={period.id} className="flex items-center gap-4 rounded-lg border border-slate-200 bg-white p-3">
            <div className="w-14 shrink-0">
              <div className="text-sm font-semibold text-slate-900">{period.number != null ? `P${period.number}` : period.label}</div>
              {period.label && period.number != null && !period.label.startsWith('Period') && (
                <div className="text-xs text-slate-500">{period.label}</div>
              )}
            </div>
            {first ? (
              <div>
                <div className="text-sm font-semibold text-slate-900">{first.subject_name}</div>
                <div className="text-xs text-slate-500">{[sections, first.room_name].filter(Boolean).join(' · ')}</div>
              </div>
            ) : (
              <div className="text-sm text-slate-500">Free</div>
            )}
          </li>
        )
      })}
    </ul>
  )
}

/** The signed-in teacher's own timetable, by the day or the whole week. */
export function MyTimetable({ data, me, onOpenSettings }) {
  const { periods, timetable } = data
  const layout = useMemo(() => weekLayout(periods), [periods])
  const today = weekdayOf(todayIso())
  const todayShown = layout.days.includes(today) ? today : null
  const [week, setWeek] = useState(false)
  const [picked, setPicked] = useState(null)
  const day = picked ?? todayShown ?? layout.days[0] ?? 0
  const entries = useMemo(() => timetable?.entries ?? [], [timetable])
  const sectionName = useMemo(() => {
    const map = new Map(data.classGroups.map((c) => [c.id, sectionLabel(c)]))
    return (id) => map.get(id)
  }, [data.classGroups])
  const cells = useMemo(() => (me ? teacherCells(entries, me.id, sectionName) : new Map()), [entries, me, sectionName])

  if (!me) {
    return (
      <Notice
        title="Which teacher are you?"
        action={(
          <button type="button" onClick={onOpenSettings} className="mt-4 rounded-md bg-neutral-900 px-4 py-2 text-sm font-medium text-white hover:bg-neutral-700">
            Open Settings
          </button>
        )}
      >
        Choose yourself in Settings, under "I am", and your timetable shows here.
      </Notice>
    )
  }
  if (entries.length === 0) return <NoTimetable />

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-lg font-semibold text-slate-900">{me.name}</h2>
        <div className="flex gap-2">
          <Pill on={!week} onClick={() => setWeek(false)}>Day</Pill>
          <Pill on={week} onClick={() => setWeek(true)}>Week</Pill>
        </div>
      </div>
      {week ? (
        <WeekTable layout={layout} cells={cells} today={todayShown} label={`${me.name}'s week`} />
      ) : (
        <>
          <div className="flex flex-wrap gap-2">
            {layout.days.map((d) => (
              <Pill key={d} on={d === day} onClick={() => setPicked(d)}>{DAY_SHORT[d]}</Pill>
            ))}
          </div>
          <DayList periods={periods} entries={entries} teacherId={me.id} day={day} />
        </>
      )}
    </div>
  )
}

function NoTimetable() {
  return (
    <Notice title="No timetable yet">
      Once your school generates its timetable, it shows here.
    </Notice>
  )
}

/** Every teacher's or section's week, one under another, with a menu to jump to one. */
export function EveryWeek({ data, sections: bySection }) {
  const { periods, timetable, teachers, classGroups } = data
  const entries = useMemo(() => timetable?.entries ?? [], [timetable])
  const layout = useMemo(() => weekLayout(periods), [periods])
  const today = weekdayOf(todayIso())
  const todayShown = layout.days.includes(today) ? today : null
  const people = useMemo(() => {
    if (bySection) return sectionsWithLessons(classGroups, entries).map((s) => ({ id: s.id, name: sectionLabel(s) }))
    return teachersWithLessons(teachers, entries).map((t) => ({ id: t.id, name: t.name }))
  }, [bySection, classGroups, teachers, entries])
  const sectionName = useMemo(() => {
    const map = new Map(classGroups.map((c) => [c.id, sectionLabel(c)]))
    return (id) => map.get(id)
  }, [classGroups])
  const cells = useMemo(() => {
    const out = new Map()
    for (const p of people) {
      out.set(p.id, bySection ? sectionCells(entries, p.id) : teacherCells(entries, p.id, sectionName))
    }
    return out
  }, [people, entries, bySection, sectionName])
  const refs = useRef(new Map())
  const [jump, setJump] = useState('')

  if (entries.length === 0) return <NoTimetable />

  const noun = bySection ? 'section' : 'teacher'
  return (
    <div className="flex flex-col gap-4">
      <label className="flex items-center gap-2 text-sm text-slate-600">
        <span className="shrink-0">Jump to a {noun}</span>
        <select
          value={jump}
          onChange={(e) => {
            setJump(e.target.value)
            refs.current.get(Number(e.target.value))?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
          }}
          aria-label={`Jump to a ${noun}`}
          className="min-w-0 flex-1 rounded-md border border-slate-300 bg-white px-3 py-2 text-sm sm:max-w-xs"
        >
          <option value="">Choose…</option>
          {people.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </select>
      </label>
      {people.map((p) => (
        <section key={p.id} ref={(el) => (el ? refs.current.set(p.id, el) : refs.current.delete(p.id))} aria-label={p.name} className="scroll-mt-4">
          <h3 className="mb-1.5 text-sm font-semibold text-slate-900">{p.name}</h3>
          <WeekTable layout={layout} cells={cells.get(p.id) ?? new Map()} today={todayShown} label={`${p.name}'s week`} />
        </section>
      ))}
    </div>
  )
}

/** The lessons I've been given to cover: today, coming up and the last two weeks. */
export function MySubstitutions({ data, me, school, onOpenSettings }) {
  const today = todayIso()
  const groups = useMemo(() => {
    if (!me) return []
    const entries = data.timetable?.entries ?? []
    const subjects = new Map(entries.map((e) => [e.subject_id, e.subject_name]))
    const items = myCover({ meId: me.id, logs: data.logs, periods: data.periods, entries, teachers: data.teachers, subjects })
    return groupCover(items, today)
  }, [me, data, today])
  const periodLabels = useMemo(() => new Map(data.periods.map((p) => [p.id, p.label])), [data.periods])

  if (!me) {
    return (
      <Notice
        title="Which teacher are you?"
        action={(
          <button type="button" onClick={onOpenSettings} className="mt-4 rounded-md bg-neutral-900 px-4 py-2 text-sm font-medium text-white hover:bg-neutral-700">
            Open Settings
          </button>
        )}
      >
        Your account's email isn't on a teacher here. Choose yourself in Settings, under "I am", and your substitutions show here.
      </Notice>
    )
  }

  return (
    <div className="flex flex-col gap-4">
      <div>
        <h2 className="text-lg font-semibold text-slate-900">My substitutions</h2>
        <p className="text-sm text-slate-500">{me.name}</p>
      </div>
      {groups.length === 0 && <Notice title="No substitutions">When you're given a lesson to cover, it shows here.</Notice>}
      {groups.map(([title, list]) => (
        <section key={title} aria-label={title}>
          <h3 className="mb-1 text-sm font-semibold text-slate-900">{title}</h3>
          <div className="overflow-hidden rounded-lg border border-slate-200 bg-white">
            <div className="grid grid-cols-[4rem_1fr_1.2fr_auto] gap-2 border-b border-slate-200 bg-slate-50 px-3 py-1.5 text-xs font-semibold text-slate-500">
              <span>Period</span><span>Grade</span><span>Subject</span><span className="w-24" />
            </div>
            {list.map((item) => (
              <div key={item.key} className="grid grid-cols-[4rem_1fr_1.2fr_auto] items-center gap-2 border-b border-slate-100 px-3 py-2 last:border-0">
                <span className="text-sm font-semibold text-slate-900">{item.periodLabel}</span>
                <span className="text-sm text-slate-900">{item.classGroup}</span>
                <span>
                  <span className="block text-sm text-slate-900">{item.subject || '-'}</span>
                  <span className="block text-xs text-slate-500">
                    {[title !== 'Today' ? shortDate(item.date) : null, `for ${item.forTeacher}`].filter(Boolean).join(' · ')}
                  </span>
                </span>
                <a
                  href={calendarUrl(item, periodLabels.get(item.periodId), school.name)}
                  target="_blank"
                  rel="noreferrer"
                  className="w-24 text-right text-xs font-medium text-slate-700 underline underline-offset-2 hover:text-slate-900"
                  aria-label={`Add ${item.classGroup} ${item.subject} cover to calendar`}
                >
                  Add to calendar
                </a>
              </div>
            ))}
          </div>
        </section>
      ))}
    </div>
  )
}

