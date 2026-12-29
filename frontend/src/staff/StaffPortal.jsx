import { useCallback, useEffect, useMemo, useState } from 'react'
import { api } from '../api'
import Logo from '../components/Logo'
import SubstitutionsTab from '../components/SubstitutionsTab'
import MyLessonPlans from '../lessonPlans/MyLessonPlans'
import ReviewLessonPlans from '../lessonPlans/ReviewLessonPlans'
import { pickVersions } from '../lib/versions'
import { compareNames } from '../sorting'
import { EveryWeek, MySubstitutions, MyTimetable, Notice } from './StaffViews'
import { whoAmI } from './staffLogic'

/**
 * The staff portal: what the phone app gives a teacher or coordinator, on the
 * website. Sign in as staff and you get the same three tabs and menu -
 * Menu, Substitution, Settings - and the same pages: your own timetable, any
 * teacher's or section's week, the cover you've been given, and (for a
 * school's admins) making substitutions.
 *
 * It reads through the same API the app does; nothing here needs a new
 * endpoint. The data is fetched once per school and refreshed on request.
 */

const SCHOOL_KEY = 'rivelle:staff-school'
const meKey = (schoolId) => `rivelle:staff-me:${schoolId}`

function read(key) {
  try {
    return localStorage.getItem(key)
  } catch {
    return null
  }
}

function write(key, value) {
  try {
    if (value == null) localStorage.removeItem(key)
    else localStorage.setItem(key, String(value))
  } catch {
    // ignore
  }
}

/** A school's periods, teachers, sections, current timetable and saved cover. */
function useStaffData(schoolId) {
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)

  const load = useCallback(async () => {
    if (!schoolId) return
    setLoading(true)
    setError(null)
    try {
      const [periods, teachers, classGroups, versions, logs] = await Promise.all([
        api.listPeriods(schoolId),
        api.listTeachers(schoolId),
        api.listClassGroups(schoolId),
        api.listTimetables(schoolId),
        api.listSubstitutionLogs(schoolId),
      ])
      const current = pickVersions(versions).current
      const timetable = current ? await api.getTimetable(current.id) : null
      setData({ periods, teachers, classGroups, timetable, logs })
    } catch (err) {
      setError(err.message || "Couldn't load the school.")
    } finally {
      setLoading(false)
    }
  }, [schoolId])

  useEffect(() => {
    setData(null)
    load()
  }, [load])

  return { data, loading, error, reload: load }
}

const TABS = [
  { id: 'menu', label: 'Menu' },
  { id: 'substitution', label: 'Substitution' },
  { id: 'settings', label: 'Settings' },
]

const TITLES = {
  'make-cover': 'Make substitutions',
  'my-timetable': 'My timetable',
  teachers: "Teachers' timetables",
  classes: 'Class timetables',
  'lesson-plans': 'Lesson plans',
  'review-plans': 'Review lesson plans',
}

export default function StaffPortal({ user, onSignOut, onOpenAdmin }) {
  const [schools, setSchools] = useState(null)
  const [schoolsError, setSchoolsError] = useState(null)
  const [schoolId, setSchoolId] = useState(null)
  const [page, setPage] = useState('menu')

  useEffect(() => {
    let cancelled = false
    api.listSchools().then(
      (list) => {
        if (cancelled) return
        setSchools(list)
        const saved = Number(read(SCHOOL_KEY))
        const pick = list.find((s) => s.id === saved) ?? (list.length === 1 ? list[0] : null)
        setSchoolId(pick?.id ?? null)
      },
      (err) => !cancelled && setSchoolsError(err.message || "Couldn't load your schools."),
    )
    return () => { cancelled = true }
  }, [])

  const school = schools?.find((s) => s.id === schoolId) ?? null
  const { data, loading, error, reload } = useStaffData(school?.id)
  const [chosenMe, setChosenMe] = useState(null)
  useEffect(() => {
    const saved = school ? Number(read(meKey(school.id))) : 0
    setChosenMe(saved || null)
  }, [school])
  const me = useMemo(() => (data ? whoAmI(data.teachers, user?.email, chosenMe) : null), [data, user, chosenMe])
  const isAdmin = school?.role === 'admin'

  function chooseSchool(id) {
    write(SCHOOL_KEY, id)
    setSchoolId(id)
    setPage('menu')
  }

  function chooseMe(id) {
    if (school) write(meKey(school.id), id)
    setChosenMe(id)
  }

  const shell = (children) => (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3">
          <Logo variant="wordmark" className="h-6" />
          <span className="rounded-full bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-600">Staff</span>
          {school && <span className="min-w-0 truncate text-sm text-slate-600">{school.name}</span>}
          <div className="ml-auto flex items-center gap-3">
            {school && (
              <button
                type="button"
                onClick={reload}
                disabled={loading}
                className="text-sm text-slate-600 underline underline-offset-2 hover:text-slate-900 disabled:opacity-50"
              >
                {loading ? 'Refreshing…' : 'Refresh'}
              </button>
            )}
          </div>
        </div>
        {school && (
          <nav aria-label="Staff sections" className="mx-auto flex max-w-5xl gap-1 px-4">
            {TABS.map((t) => {
              const on = (t.id === 'menu' && (page === 'menu' || TITLES[page])) || t.id === page
              return (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => setPage(t.id)}
                  aria-current={on ? 'page' : undefined}
                  className={`border-b-2 px-3 py-2 text-sm font-medium ${
                    on ? 'border-neutral-900 text-slate-900' : 'border-transparent text-slate-500 hover:text-slate-800'
                  }`}
                >
                  {t.label}
                </button>
              )
            })}
          </nav>
        )}
      </header>
      <main className="mx-auto max-w-5xl px-4 py-6">{children}</main>
    </div>
  )

  if (schoolsError) {
    return shell(
      <Notice
        title="Couldn't load your schools"
        action={<button type="button" onClick={onSignOut} className="mt-4 text-sm underline">Sign out</button>}
      >
        {schoolsError}
      </Notice>,
    )
  }
  if (!schools) return shell(<Spinner />)
  if (schools.length === 0) {
    return shell(
      <Notice
        title="No school yet"
        action={<button type="button" onClick={onSignOut} className="mt-4 text-sm underline">Sign out</button>}
      >
        Your account isn't part of a school. Ask your school's admin to invite {user?.email}, then sign in again.
      </Notice>,
    )
  }
  if (!school) return shell(<SchoolPicker schools={schools} onPick={chooseSchool} />)

  const body = () => {
    if (page === 'settings') {
      return (
        <SettingsPage
          user={user} school={school} schools={schools} data={data} me={me} chosenMe={chosenMe}
          onChooseMe={chooseMe}
          onSwitchSchool={() => { write(SCHOOL_KEY, null); setSchoolId(null) }}
          onSignOut={onSignOut}
          onOpenAdmin={schools.some((s) => s.role === 'admin') ? onOpenAdmin : null}
        />
      )
    }
    if (!data) {
      if (error) {
        return (
          <Notice
            title="Couldn't load the school"
            action={<button type="button" onClick={reload} className="mt-4 rounded-md bg-neutral-900 px-4 py-2 text-sm font-medium text-white">Try again</button>}
          >
            {error}
          </Notice>
        )
      }
      return <Spinner />
    }
    switch (page) {
      case 'substitution':
        return <MySubstitutions data={data} me={me} school={school} onOpenSettings={() => setPage('settings')} />
      case 'make-cover':
        return isAdmin
          ? <SubstitutionsTab schoolId={school.id} teachers={data.teachers} classGroups={data.classGroups} />
          : <Notice title="Admins only">Only a school's admins can make substitutions.</Notice>
      case 'lesson-plans':
        return <MyLessonPlans schoolId={school.id} teachers={data.teachers} me={me} />
      case 'review-plans':
        return isAdmin
          ? <ReviewLessonPlans schoolId={school.id} />
          : <Notice title="Admins only">Only a school's admins can review lesson plans.</Notice>
      case 'my-timetable':
        return <MyTimetable data={data} me={me} onOpenSettings={() => setPage('settings')} />
      case 'teachers':
        return <EveryWeek data={data} sections={false} />
      case 'classes':
        return <EveryWeek data={data} sections />
      default:
        return <MenuPage user={user} me={me} isAdmin={isAdmin} onOpen={setPage} />
    }
  }

  return shell(
    <>
      {TITLES[page] && (
        <div className="mb-4 flex items-center gap-3">
          <button type="button" onClick={() => setPage('menu')} className="text-sm text-slate-600 underline underline-offset-2 hover:text-slate-900">
            ← Menu
          </button>
          <h1 className="text-lg font-semibold">{TITLES[page]}</h1>
        </div>
      )}
      {body()}
    </>,
  )
}

function Spinner() {
  return (
    <div className="flex justify-center py-16" role="status" aria-label="Loading">
      <div className="h-6 w-6 animate-spin rounded-full border-2 border-slate-300 border-t-slate-900" />
    </div>
  )
}

function SchoolPicker({ schools, onPick }) {
  return (
    <div className="mx-auto flex max-w-md flex-col gap-3">
      <h1 className="text-xl font-semibold">Choose your school</h1>
      {schools.map((s) => (
        <button
          key={s.id}
          type="button"
          onClick={() => onPick(s.id)}
          className="flex items-center justify-between rounded-lg border border-slate-200 bg-white p-4 text-left hover:border-slate-400"
        >
          <span className="font-medium">{s.name}</span>
          <span className="text-xs text-slate-500">{s.role === 'admin' ? 'Admin' : 'Viewer'}</span>
        </button>
      ))}
    </div>
  )
}

function MenuPage({ user, me, isAdmin, onOpen }) {
  const first = (user?.name ?? '').trim().split(/\s+/)[0]
  const items = [
    ...(isAdmin ? [['make-cover', "Mark who's away and choose who covers", 'Admin']] : []),
    ['my-timetable', me ? `Your week, as ${me.name}` : 'Your own week', null],
    ['teachers', "Any teacher's week", null],
    ['classes', "Any section's week", null],
    ['lesson-plans', 'Write or upload your plan for the day or week', null],
    ...(isAdmin ? [['review-plans', "Read teachers' plans, approve or ask for changes", 'Admin']] : []),
  ]
  return (
    <div className="mx-auto flex max-w-2xl flex-col gap-3">
      <h1 className="mb-1 text-2xl font-semibold">{first ? `Hello, ${first}` : 'Menu'}</h1>
      {items.map(([id, about, badge], i) => (
        <button
          key={id}
          type="button"
          onClick={() => onOpen(id)}
          className="flex items-center gap-4 rounded-lg border border-slate-200 bg-white p-4 text-left hover:border-slate-400"
        >
          <span className="w-6 text-base text-slate-400">{i + 1}</span>
          <span className="min-w-0 flex-1">
            <span className="block text-base font-semibold text-slate-900">{TITLES[id]}</span>
            <span className="block text-sm text-slate-500">{about}</span>
          </span>
          {badge && <span className="text-xs text-slate-500">{badge}</span>}
          <span aria-hidden className="text-xl text-slate-400">›</span>
        </button>
      ))}
    </div>
  )
}

function SettingsPage({ user, school, schools, data, me, chosenMe, onChooseMe, onSwitchSchool, onSignOut, onOpenAdmin }) {
  const teachers = useMemo(() => [...(data?.teachers ?? [])].sort((a, b) => compareNames(a.name, b.name)), [data])
  return (
    <div className="mx-auto flex max-w-2xl flex-col gap-4">
      <h1 className="text-2xl font-semibold">Settings</h1>

      <Card title="I am" about="So My timetable and My substitutions show your lessons.">
        <select
          aria-label="Which teacher are you?"
          value={me?.id ?? ''}
          onChange={(e) => onChooseMe(e.target.value ? Number(e.target.value) : null)}
          className="w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm"
        >
          <option value="">Choose yourself</option>
          {teachers.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
        </select>
        {me && chosenMe == null && <p className="text-xs text-slate-500">Matched by your email.</p>}
      </Card>

      <Card title="Google Calendar">
        <p className="text-sm text-slate-600">
          Each lesson on the Substitution page has an "Add to calendar" link: it opens Google Calendar with the lesson filled in,
          at its period's time if your school has period times set.
        </p>
        <p className="text-sm text-slate-600">
          The cover emails your school sends also carry a calendar invite: open one in Gmail and click Yes, and changes and
          cancellations update your calendar by themselves.
        </p>
        <p className="text-xs text-slate-500">
          {me?.email ? `Invites go to ${me.email}.` : 'Ask your school to add your email to your teacher record so the invites reach you.'}
        </p>
      </Card>

      <Card title="Account">
        <p className="text-sm text-slate-900">{user?.email}</p>
        <p className="text-xs text-slate-500">{school.name} · {school.role === 'admin' ? 'Admin' : 'Viewer'}</p>
        <div className="mt-2 flex flex-wrap gap-2">
          {schools.length > 1 && <Button onClick={onSwitchSchool}>Switch school</Button>}
          {onOpenAdmin && <Button onClick={onOpenAdmin}>Open the admin workspace</Button>}
          <Button onClick={onSignOut}>Sign out</Button>
        </div>
      </Card>
    </div>
  )
}

function Card({ title, about, children }) {
  return (
    <section className="flex flex-col gap-2 rounded-lg border border-slate-200 bg-white p-4" aria-label={title}>
      <h2 className="text-base font-semibold">{title}</h2>
      {about && <p className="text-sm text-slate-500">{about}</p>}
      {children}
    </section>
  )
}

function Button({ onClick, children }) {
  return (
    <button type="button" onClick={onClick} className="rounded-md border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-800 hover:border-slate-400">
      {children}
    </button>
  )
}
