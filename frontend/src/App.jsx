import { useEffect, useRef, useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { api, getToken, setToken } from './api'
import LandingPage from './components/LandingPage'
import AuthPage from './components/AuthPage'
import AcceptInvitePage from './components/AcceptInvitePage'
import ResetPasswordPage from './components/ResetPasswordPage'
import PrivacyPolicyPage from './components/PrivacyPolicyPage'
import TermsOfServicePage from './components/TermsOfServicePage'
import AcceptTermsPage from './components/AcceptTermsPage'
import StaffPortal from './staff/StaffPortal'
import { readPortal, savePortal } from './staff/portal'
import PricingPage from './components/PricingPage'
import SupportPage from './components/SupportPage'
import WhyTimetablzPage from './components/WhyTimetablzPage'
import AboutPage from './components/AboutPage'
import CustomersPage from './components/CustomersPage'
import Sidebar from './components/Sidebar'
import FirstRunWelcome from './components/FirstRunWelcome'
import DashboardTab from './components/DashboardTab'
import CalendarTab from './components/CalendarTab'
import LessonPlansPage from './lessonPlans/LessonPlansPage'
import { whoAmI } from './staff/staffLogic'
import DemoTab from './components/DemoTab'
import SettingsTab from './components/SettingsTab'
import SupportWidget from './components/SupportWidget'
import { clearSamChats } from './lib/samBus'
import PaymentStatusPage from './components/PaymentStatusPage'
import UpgradePrompt from './components/UpgradePrompt'
import PlanPicker from './components/PlanPicker'
import LockedScreen from './components/LockedScreen'
import FreeCountdown from './components/FreeCountdown'
import AdminPage from './components/AdminPage'
import { prefetchTimetableStructure } from './components/TimetableStructurePanel'
import PlanBanner from './components/PlanBanner'
import { useEntitlements } from './hooks/useEntitlements'
import RefundPolicyPage from './components/RefundPolicyPage'
import ContactPage from './components/ContactPage'
import { confirmDialog } from './components/confirmDialog'
import DataEntryTab from './components/DataEntryTab'
import ConstraintsTab from './components/ConstraintsTab'
import TimetableTab from './components/TimetableTab'
import SetupProgressBar from './components/SetupProgressBar'
import { useSetupProgress } from './hooks/useSetupProgress'
import { useQueryClient } from '@tanstack/react-query'

import { prefetchCurrentTimetable, useTimetables } from './hooks/useSchoolData'
import { pickVersions } from './lib/versions'
import { pageFromLocation } from './lib/sitePages'
import InfoTip from './components/InfoTip'

// Substitutions used to be its own tab here, but it's really a sibling
// view of the generated schedule (same data - entries, periods, teachers
// - different lens), not a distinct workflow, so it now lives as a
// Schedule/Substitutions toggle inside TimetableTab.jsx instead of adding
// to this top-level count.
// The header's numbered steps, in the order the work is done. The first
// three are pages of the same Data Entry screen (tab 'entry' + a sub-view),
// so each step names both; Constraints and Timetable are tabs of their own.
// Set when someone picks "Buy now" on the plan picker before signing up; read
// once they have a school, to send them to checkout.
// Set once the visitor has gone from the homepage into the app this tab.
const IN_APP_KEY = 'timetablz:in-app'
const PLAN_INTENT_KEY = 'timetablz:plan-intent'

const BASE_TABS = [
  { id: 'setup', label: 'Setup', tab: 'entry', subView: 'setup' },
  { id: 'subjects', label: 'Subjects', tab: 'entry', subView: 'subjects' },
  { id: 'teachers', label: 'Teachers', tab: 'entry', subView: 'teachers' },
  // Each section's weekly plan: its subjects, periods and teachers. Comes
  // after Subjects and Teachers because it uses both.
  { id: 'plans', label: 'Class plans', tab: 'entry', subView: 'plan' },
  { id: 'constraints', label: 'Constraints', tab: 'constraints' },
  { id: 'timetable', label: 'Timetable', tab: 'timetable' },
]

/**
 * Top-level shell. Owns: the logged-in user, which school/section is
 * selected, and which tab is active. Everything else is fetched by the
 * individual tab components so this file doesn't become a god-component.
 */
// The sidebar on the Timetable step: a thin rail at the left edge that opens it
// when the pointer gets there. Everywhere else it's just the sidebar.
function SidebarDrawer({ tucked, children }) {
  const [open, setOpen] = useState(false)
  const panel = useRef(null)
  // Closed by where the pointer is rather than by it leaving the panel: a fast
  // move can pass the rail without ever being inside the panel to leave it.
  useEffect(() => {
    if (!open) return undefined
    const onMove = (e) => {
      if (panel.current && e.clientX > panel.current.getBoundingClientRect().right + 8) setOpen(false)
    }
    window.addEventListener('pointermove', onMove)
    return () => window.removeEventListener('pointermove', onMove)
  }, [open])
  if (!tucked) return children
  return (
    <>
      <button
        type="button"
        className="tw-rail"
        data-testid="nav-open-sidebar"
        aria-label="Open sidebar"
        title="Open sidebar"
        onMouseEnter={() => setOpen(true)}
        onClick={() => setOpen(true)}
      >
        ›
      </button>
      <div ref={panel} className="tw-drawerside" data-open={open ? '1' : undefined}>
        {children}
      </div>
    </>
  )
}

function App() {
  const queryClient = useQueryClient()
  const [user, setUser] = useState(null)
  // How this person signed in: as an admin (the workspace below) or as staff
  // (the portal that mirrors the phone app). Chosen on the login page.
  const [portal, setPortal] = useState(readPortal)
  const [checkingSession, setCheckingSession] = useState(true)

  const [schools, setSchools] = useState([])
  const [selectedSchoolId, setSelectedSchoolId] = useState(null)
  const [classGroups, setClassGroups] = useState([])
  const [selectedClassGroupId, setSelectedClassGroupId] = useState(null)
  // Goes up each time a section is picked in the sidebar, so the Timetable step
  // can open it even if it was already the selected one.
  const [openSectionSignal, setOpenSectionSignal] = useState(0)
  // What a setup-check Fix button asked to open - see handleFix.
  const [focus, setFocus] = useState(null)
  const [teachers, setTeachers] = useState([])
  // Subjects/periods/rooms - lifted up here (alongside classGroups/
  // teachers, which already lived here) rather than kept local to
  // DataEntryTab, because DataEntryTab gets unmounted every time the
  // admin switches to another top-level tab (`{tab === 'entry' && (...)}`
  // in the render below) - any state kept inside it is destroyed on
  // every tab switch and has to be re-fetched from scratch on the way
  // back, which is exactly why switching to Constraints and back used to
  // cost a fresh multi-request reload of data that was on screen seconds
  // earlier. App.jsx never unmounts, so state kept here survives tab
  // switches for free.
  const [subjects, setSubjects] = useState([])
  const [periods, setPeriods] = useState([])
  // Constraints - same reasoning as subjects/periods/rooms above: lifted
  // here instead of fetched independently by ConstraintsTab (which
  // unmounts on every tab switch) and *again* by useSetupProgress (for
  // the header bar/OverviewTab), which together used to mean opening
  // Constraints cost two redundant round trips (constraints + a second,
  // already-answered fetch of classGroups) before anything on the page
  // could render.
  const [constraints, setConstraints] = useState([])
  // Team membership/invites - same reasoning as constraints above:
  // TeamTab used to fetch these itself on every mount, and since it fully
  // remounts on every tab switch (App.jsx's `key={tab}`), the "Owner"
  // badge and member list took a visible several seconds to appear on
  // every single visit to Team, even though nothing about who has access
  // to a school changes from one tab switch to the next.
  const [members, setMembers] = useState([])
  const [invites, setInvites] = useState([])
  // Every SubjectRequirement across every section in the school (periods/
  // week + preferred/assistant teacher per subject per section), fetched
  // once as a flat list - same "lift it so a tab switch can't throw it
  // away" reasoning as subjects/periods/rooms above, but school-wide
  // rather than per-section-and-lazy the way this used to be cached.
  // Needed in full, always, now that TeachersSection.jsx sums each
  // teacher's committed periods/week *across every section* for the live
  // workload total - a lazy per-visited-section cache would silently
  // undercount any section the admin hasn't happened to open yet, which
  // defeats the point of a workload warning.
  const [allRequirements, setAllRequirements] = useState([])
  // The timetable is no longer lifted here. It used to be, because
  // TimetableTab unmounts on every tab switch and state kept inside it was
  // lost each time; React Query's cache survives the unmount instead, so
  // the tab can own its own data again (see useTimetable in
  // hooks/useSchoolData.js, which also replaces the polling that lived
  // here).
  const [tab, setTab] = useState('dashboard')
  // Which Settings section opens; set when something sends the admin
  // straight to Plan & billing (an upgrade prompt or the renewal banner).
  const [settingsSection, setSettingsSection] = useState('school')
  // Which of Data Entry's three sub-pages (subjects/teachers/plan) is
  // active - lifted up here rather than kept local to DataEntryTab so
  // the header progress bar and OverviewTab's step cards can jump
  // straight to e.g. "Teachers" instead of just landing on Data Entry
  // and making the admin find the right sub-page themselves.
  const [dataEntrySubView, setDataEntrySubView] = useState('subjects')
  // When set, the Timetable tab starts generating as it opens.
  const [autoGenerate, setAutoGenerate] = useState(false)
  // Whether loadSchools()/loadSchoolData() have resolved at least once
  // for the current user/school - distinct from schools.length === 0 /
  // classGroups.length === 0, which is also true *while the fetch is
  // still in flight* right after login. Without this, the "Create your
  // school" prompt and FirstRunWelcome (both genuine "you truly have
  // none of these yet" screens) briefly flash on every sign-in, since
  // their trigger condition is indistinguishable from "still loading"
  // by array length alone. Gate rendering on these instead of on the
  // arrays themselves, and show a spinner for that brief window.
  const [schoolsReady, setSchoolsReady] = useState(false)
  const [schoolDataReady, setSchoolDataReady] = useState(false)
  const [error, setError] = useState(null)
  // Add-school is a small modal rather than window.prompt() - a native
  // browser dialog looked jarring next to an otherwise fully custom UI,
  // and couldn't show a "please wait" state or a proper error.
  const [addSchoolOpen, setAddSchoolOpen] = useState(false)
  const [newSchoolName, setNewSchoolName] = useState('')
  const [newInstitutionType, setNewInstitutionType] = useState('school') // 'school' | 'college'
  const [creatingSchool, setCreatingSchool] = useState(false)
  // Unauthenticated visitors see LandingPage.jsx first (marketing page,
  // "Get started"/"Sign in" CTAs), not straight-to-login - this flips to
  // true once one of those is clicked, revealing AuthPage. Reset to false
  // on logout so signing out lands back on the marketing page, not a bare
  // login form.
  //
  // Also seeded from `?start=auth` on initial load - PricingPage's CTAs
  // are a real navigation (full page reload, no client router - see
  // legalPage below), not a same-page state flip, so a "Get started"
  // click there has to encode the intent in the URL it navigates to
  // rather than just calling setShowAuth(true) directly.
  const [showAuth, setShowAuth] = useState(
    () => new URLSearchParams(window.location.search).get('start') === 'auth'
  )
  // "Get started free" shows the plan picker first (PlanPicker); picking
  // Free or Pro then opens AuthPage on its sign-up form. ?start=plans is the
  // same thing from the public pages, which navigate with a full reload.
  const [showPlans, setShowPlans] = useState(
    () => new URLSearchParams(window.location.search).get('start') === 'plans'
  )
  const [authMode, setAuthMode] = useState('login')
  // A signed-in visitor still lands on the homepage first, with "Open app"
  // in place of "Sign in" / "Get started". Remembered for the browser tab
  // (sessionStorage), so a refresh while working stays in the app but a new
  // visit to rivelletimetables.com starts at the homepage. Links that are clearly
  // meant for the app (invites, password resets, the payment return page,
  // or a CTA from a public page) go straight in.
  const [enteredApp, setEnteredApp] = useState(() => {
    const params = new URLSearchParams(window.location.search)
    if (params.get('start') || params.get('invite') || params.get('reset')) return true
    try {
      return sessionStorage.getItem(IN_APP_KEY) === '1'
    } catch {
      return false
    }
  })
  function enterApp() {
    try {
      sessionStorage.setItem(IN_APP_KEY, '1')
    } catch {
      // storage unavailable: just enter for this page load
    }
    setEnteredApp(true)
  }

  // Drop `?start=auth` once read above - same reasoning as
  // handleInviteAccepted/handlePasswordReset below (replaceState, not a
  // real navigation, so it doesn't re-trigger on a later refresh/back).
  useEffect(() => {
    const start = new URLSearchParams(window.location.search).get('start')
    if (start === 'auth' || start === 'plans') {
      window.history.replaceState(null, '', window.location.pathname)
    }
  }, [])

  // This app has no client-side router (see AcceptInvitePage.jsx's
  // docstring) - an invite link is just `?invite=<token>` on the same
  // URL, checked once on load. Kept in state (not re-read from the URL
  // on every render) so it doesn't reappear if the user navigates within
  // the app after accepting/dismissing it.
  const [inviteToken] = useState(() => new URLSearchParams(window.location.search).get('invite'))
  const [inviteHandled, setInviteHandled] = useState(false)

  // Same reasoning as inviteToken above - a password-reset link is
  // `?reset=<token>` on the same URL, checked once on load.
  const [resetToken] = useState(() => new URLSearchParams(window.location.search).get('reset'))
  const [resetHandled, setResetHandled] = useState(false)

  // Same "no client-side router, so read it once from the URL" pattern as
  // inviteToken/resetToken above - LandingPage.jsx's footer links to
  // `?page=privacy` / `?page=terms` with a plain <a>, which triggers a
  // real navigation (full reload) rather than a route change, so this
  // only needs to be read on initial mount, not watched afterwards.
  const [legalPage] = useState(() => pageFromLocation(window.location))

  // On load, if a token is already stored, validate it via /auth/me instead
  // of bouncing straight to the login screen.
  useEffect(() => {
    async function checkSession() {
      if (!getToken()) {
        setCheckingSession(false)
        return
      }
      try {
        setUser(await api.me())
      } catch {
        setToken(null)
      } finally {
        setCheckingSession(false)
      }
    }
    checkSession()
  }, [])

  useEffect(() => {
    if (!user || portal === 'staff') return
    loadSchools()
  }, [user, portal])

  useEffect(() => {
    if (!selectedSchoolId || portal === 'staff') return
    // So Setup's week structure is already there the first time it's opened,
    // and the timetable by the time the Timetable tab is.
    prefetchTimetableStructure(selectedSchoolId)
    prefetchCurrentTimetable(queryClient, selectedSchoolId)
    setSchoolDataReady(false)
    loadSchoolData(selectedSchoolId)
  }, [selectedSchoolId, portal])

  async function loadSchools() {
    try {
      const list = await api.listSchools()
      setSchools(list)
      setError(null)
      if (list.length > 0) setSelectedSchoolId((prev) => prev ?? list[0].id)
    } catch (err) {
      setError(err.message)
    } finally {
      setSchoolsReady(true)
    }
  }

  async function loadSchoolData(schoolId) {
    try {
      // Members/invites are admin-only endpoints (GET .../members and
      // .../invites both 403 a viewer) - skipped entirely for a non-admin
      // rather than let that 403 reject this whole Promise.all and leave
      // every other tab (Subjects, Teachers, Timetable, ...) with no data
      // at all just because Team isn't something a viewer can see anyway
      // (App.jsx only adds the Team tab for `role === 'admin'`).
      const isAdmin = schools.find((s) => s.id === schoolId)?.role === 'admin'
      const [cg, t, s, p, c, mem, inv, reqs] = await Promise.all([
        api.listClassGroups(schoolId),
        api.listTeachers(schoolId),
        api.listSubjects(schoolId),
        api.listPeriods(schoolId),
        api.listConstraints(schoolId),
        isAdmin ? api.listMembers(schoolId) : Promise.resolve([]),
        isAdmin ? api.listInvites(schoolId) : Promise.resolve([]),
        api.listAllRequirements(schoolId),
      ])
      setClassGroups(cg)
      setTeachers(t)
      setSubjects(s)
      setPeriods(p)
      setConstraints(c)
      setMembers(mem)
      setInvites(inv)
      setAllRequirements(reqs)
      setError(null)
      setSelectedClassGroupId((prev) =>
        cg.some((c) => c.id === prev) ? prev : cg[0]?.id ?? null
      )
    } catch (err) {
      setError(err.message)
    } finally {
      setSchoolDataReady(true)
    }
  }

  // Narrower than loadSchoolData (which also re-fetches classGroups/
  // teachers/subjects/periods/rooms/timetables) - a constraint add/edit/
  // delete/scope-change can't affect any of those, but a full re-fetch of
  // *constraints* specifically is still needed after one (rather than
  // patching the changed row locally) because each card's `conflicts` is
  // computed server-side against every other constraint, so adding or
  // editing one can change what a completely different card should show.
  async function reloadConstraints() {
    try {
      setConstraints(await api.listConstraints(selectedSchoolId))
    } catch (err) {
      setError(err.message)
    }
  }

  // Narrower than loadSchoolData, same reasoning as reloadConstraints
  // above - an invite/role-change/remove/revoke only ever affects the
  // member/invite lists, not any of the school's other data.
  async function reloadTeam() {
    try {
      const [mem, inv] = await Promise.all([api.listMembers(selectedSchoolId), api.listInvites(selectedSchoolId)])
      setMembers(mem)
      setInvites(inv)
    } catch (err) {
      setError(err.message)
    }
  }

  async function submitAddSchool(e) {
    e.preventDefault()
    if (!newSchoolName.trim() || creatingSchool) return
    setCreatingSchool(true)
    try {
      const school = await api.createSchool({
        name: newSchoolName.trim(),
        institution_type: newInstitutionType,
      })
      setError(null)
      await loadSchools()
      setSelectedSchoolId(school.id)
      setAddSchoolOpen(false)
      setNewSchoolName('')
      setNewInstitutionType('school')
    } catch (err) {
      setError(err.message)
    } finally {
      setCreatingSchool(false)
    }
  }

  async function handleAddClassGroup(grade, name) {
    try {
      await api.createClassGroup({ school_id: selectedSchoolId, grade, name })
      setError(null)
      await loadSchoolData(selectedSchoolId)
    } catch (err) {
      setError(err.message)
    }
  }

  // Bulk sibling of handleAddClassGroup - used by BulkAddClassGroups.jsx's
  // range form (e.g. "Grade 1-12" x "Sections A-C" = 36 in one go).
  // Fires every create in parallel and reloads once at the end, rather
  // than calling handleAddClassGroup in a loop (which would reload school
  // data after every single one - wasteful for dozens of creates, and the
  // repeated re-renders would fight with the form's own submitting state).
  async function handleAddClassGroups(pairs) {
    try {
      await Promise.all(
        pairs.map(({ grade, name }) => api.createClassGroup({ school_id: selectedSchoolId, grade, name }))
      )
      setError(null)
      await loadSchoolData(selectedSchoolId)
    } catch (err) {
      setError(err.message)
      // Some may have succeeded before one failed - refresh regardless so
      // the sidebar/list reflects whatever did get created rather than
      // looking stale until the next unrelated reload.
      await loadSchoolData(selectedSchoolId)
    }
  }

  async function handleUpdateClassGroup(classGroupId, data) {
    try {
      await api.updateClassGroup(classGroupId, data)
      setError(null)
      await loadSchoolData(selectedSchoolId)
    } catch (err) {
      setError(err.message)
    }
  }

  // Renames a grade heading for every section under it at once - "grade"
  // is just a shared string, not its own row, so fixing a shared typo
  // (or relabeling "Grade 8" to "Grade VIII") shouldn't require editing
  // each section individually. oldGrade is the sidebar's grouping key,
  // which is the literal string "Ungrouped" for sections with no grade.
  async function handleRenameGrade(oldGrade, newGrade) {
    try {
      const targets = classGroups.filter((cg) => (cg.grade || 'Ungrouped') === oldGrade)
      await Promise.all(
        targets.map((cg) => api.updateClassGroup(cg.id, { grade: newGrade.trim() || null }))
      )
      setError(null)
      await loadSchoolData(selectedSchoolId)
    } catch (err) {
      setError(err.message)
      await loadSchoolData(selectedSchoolId)
    }
  }

  // Persists the sidebar's admin-customized grade order - see
  // School.grade_order's docstring on the backend. Updates `schools`
  // locally from the response instead of a full loadSchoolData() reload,
  // since reordering grades can't have changed anything else.
  async function handleReorderGrades(newOrder) {
    try {
      const updated = await api.updateSchoolGradeOrder(selectedSchoolId, newOrder)
      setSchools((prev) => prev.map((s) => (s.id === selectedSchoolId ? updated : s)))
      setError(null)
    } catch (err) {
      setError(err.message)
    }
  }

  // Lets an admin fix a school's school-vs-college label after creation - 
  // previously only set once, in the create-school modal, with no way to
  // change it and no indicator anywhere showing which one a school was
  // (see docs/ARCHITECTURE.md's "School vs. college" section). Same
  // local-patch pattern as handleReorderGrades above: this can't have
  // changed anything else, so there's no need for a full reload.
  async function handleUpdateInstitutionType(newType) {
    try {
      const updated = await api.updateSchoolInstitutionType(selectedSchoolId, newType)
      setSchools((prev) => prev.map((s) => (s.id === selectedSchoolId ? updated : s)))
      setError(null)
    } catch (err) {
      setError(err.message)
    }
  }

  // Settings > School profile. Same local-patch pattern as the two
  // handlers above. Throws so the form can show the error inline.
  async function handleRenameSchool(name) {
    const updated = await api.updateSchoolName(selectedSchoolId, name)
    setSchools((prev) => prev.map((s) => (s.id === selectedSchoolId ? updated : s)))
  }

  async function handleSaveSchoolProfile(profile) {
    const updated = await api.updateSchoolProfile(selectedSchoolId, profile)
    setSchools((prev) => prev.map((s) => (s.id === selectedSchoolId ? updated : s)))
  }

  async function handleDeleteClassGroup(classGroup) {
    const label = classGroup.grade ? `${classGroup.grade} - ${classGroup.name}` : classGroup.name
    const ok = await confirmDialog({
      title: `Delete Section ${label}?`,
      message: "This also removes its subject requirements and any generated timetable entries for this section. This can't be undone.",
      confirmLabel: 'Delete section',
      danger: true,
    })
    if (!ok) return
    try {
      await api.deleteClassGroup(classGroup.id)
      setError(null)
      // If the deleted section was selected, loadSchoolData's own
      // fallback logic (`cg.some((c) => c.id === prev) ? prev : cg[0]?.id
      // ?? null`) picks another one automatically - nothing extra needed
      // here.
      await loadSchoolData(selectedSchoolId)
    } catch (err) {
      setError(err.message)
    }
  }

  function handleLogout() {
    // Replaces the old stopTimetablePolling() call. Clearing rather than just
    // stopping matters now that data lives in the query cache: without this,
    // the next person to log in on this browser would briefly see the
    // previous user's schools and timetables from cache before their own
    // requests resolved.
    queryClient.clear()
    // Sam's conversations are kept in this browser per person; a shared
    // computer shouldn't hand them to whoever signs in next.
    clearSamChats()
    setToken(null)
    setUser(null)
    setSchools([])
    setSelectedSchoolId(null)
    setClassGroups([])
    setSelectedClassGroupId(null)
    setTeachers([])
    setSubjects([])
    setPeriods([])
    setConstraints([])
    setMembers([])
    setInvites([])
    setAllRequirements([])
    setShowAuth(false)
    setShowPlans(false)
    try {
      sessionStorage.removeItem(IN_APP_KEY)
    } catch {
      // ignore
    }
    setEnteredApp(false)
    setSchoolsReady(false)
    setSchoolDataReady(false)
  }

  function handleInviteAccepted(acceptedUser) {
    setInviteHandled(true)
    // Drop the ?invite=... param so refreshing/navigating later doesn't
    // re-show this screen - replaceState rather than a real navigation
    // since there's no router to do it "properly" with.
    window.history.replaceState(null, '', window.location.pathname)
    enterApp()
    setUser(acceptedUser)
  }

  function handlePasswordReset(resetUser) {
    setResetHandled(true)
    window.history.replaceState(null, '', window.location.pathname)
    enterApp()
    setUser(resetUser)
  }

  const selectedSchool = schools.find((s) => s.id === selectedSchoolId)
  const selectedClassGroup = classGroups.find((c) => c.id === selectedClassGroupId)

  // Single source of truth for "how close is this section to a
  // generated timetable" - shared by the header's compact bar, the
  // Constraints/Timetable tabs' muted-until-ready styling below, and
  // OverviewTab's detailed step cards (see useSetupProgress.js). Called
  // unconditionally (rules-of-hooks) - before login or without a
  // selected section, schoolId/classGroupId are null and the hook just
  // never fires its fetch.
  // Setup progress needs to know whether a draft timetable exists. The
  // timetable itself now lives in TimetableTab, but this is the same query
  // key, so React Query serves both from one request rather than each
  // fetching its own copy.
  const { data: schoolTimetables = [], isFetched: timetablesFetched } = useTimetables(selectedSchoolId)
  const { data: entitlements } = useEntitlements(user ? selectedSchoolId : null)
  function openBilling() {
    setSettingsSection('billing')
    setTab('settings')
  }
  // Chose "Buy now" on the plan picker: once signed up with a school selected,
  // go straight to Plan & billing to pay (the order needs a school, and
  // Cashfree needs a phone number, which that page asks for).
  useEffect(() => {
    if (!user || !selectedSchoolId) return
    if (sessionStorage.getItem(PLAN_INTENT_KEY)) {
      sessionStorage.removeItem(PLAN_INTENT_KEY)
      openBilling()
    }
  }, [user, selectedSchoolId])
  const locked = entitlements?.status === 'locked'
  // The version the school works from (see lib/versions.js).
  const latestTimetable = pickVersions(schoolTimetables).current

  const setupProgress = useSetupProgress({
    schoolId: selectedClassGroup ? selectedSchoolId : null,
    classGroupId: selectedClassGroupId,
    classGroupLabel: selectedClassGroup ? `Section ${selectedClassGroup.name}` : null,
    // periods/subjects/teachers/constraints/allRequirements are already
    // loaded and kept live here - handed to the hook instead of it
    // independently re-fetching the same lists on every tab switch (this
    // used to include its own listConstraints/listTimetables calls,
    // redundant with both App.jsx's own load and ConstraintsTab's).
    periods,
    subjects,
    teachers,
    constraints,
    hasTimetable: latestTimetable?.status === 'draft',
    allRequirements,
  })

  // Public, no-auth-required pages - checked before the invite/reset/
  // session logic below since they don't depend on any of it (a signed-
  // out visitor, or someone with an unrelated ?invite=/?reset= link still
  // in their address bar, should see the legal page they clicked through
  // to, not get routed into an unrelated flow first).
  // Cashfree's return_url. Checks the order with the backend itself; see
  // PaymentStatusPage for why arriving here proves nothing on its own.
  // rivelletimetables.com/admin: the separate Valkyrie Labs admin console, with its
  // own sign-in and nothing from the school app around it (AdminPage).
  if (window.location.pathname.replace(/\/+$/, '') === '/admin' || legalPage === 'admin') {
    return <AdminPage />
  }
  if (legalPage === 'payment-status') {
    return (
      <PaymentStatusPage
        orderId={new URLSearchParams(window.location.search).get('order_id')}
        onDone={() => window.location.assign('/')}
      />
    )
  }
  if (legalPage === 'privacy') {
    return <PrivacyPolicyPage onBack={() => window.location.assign('/')} />
  }
  if (legalPage === 'refunds') {
    return <RefundPolicyPage onBack={() => window.location.assign('/')} />
  }
  if (legalPage === 'contact') {
    return <ContactPage onBack={() => window.location.assign('/')} />
  }
  if (legalPage === 'terms') {
    return <TermsOfServicePage onBack={() => window.location.assign('/')} />
  }
  if (legalPage === 'pricing') {
    return (
      <PricingPage
        onBack={() => window.location.assign('/')}
        onGetStarted={() => window.location.assign('/?start=plans')}
      />
    )
  }
  if (legalPage === 'support') {
    return (
      <SupportPage
        onBack={() => window.location.assign('/')}
        onGetStarted={() => window.location.assign('/?start=plans')}
      />
    )
  }
  if (legalPage === 'why') {
    return (
      <WhyTimetablzPage
        onBack={() => window.location.assign('/')}
        onGetStarted={() => window.location.assign('/?start=plans')}
      />
    )
  }
  if (legalPage === 'about') {
    return (
      <AboutPage
        onBack={() => window.location.assign('/')}
        onGetStarted={() => window.location.assign('/?start=plans')}
      />
    )
  }
  if (legalPage === 'customers') {
    return (
      <CustomersPage
        onBack={() => window.location.assign('/')}
        onGetStarted={() => window.location.assign('/?start=plans')}
      />
    )
  }

  if (inviteToken && !inviteHandled) {
    return <AcceptInvitePage token={inviteToken} onAccepted={handleInviteAccepted} />
  }

  if (resetToken && !resetHandled) {
    return <ResetPasswordPage token={resetToken} onReset={handlePasswordReset} />
  }

  if (checkingSession) {
    // A blank screen while the session check runs read as a frozen/broken
    // app on a slow connection - a small centered spinner at least signals
    // something is happening.
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50">
        <div className="h-6 w-6 animate-spin rounded-full border-2 border-slate-300 border-t-slate-900" />
      </div>
    )
  }

  if (!user) {
    const signIn = () => {
      setAuthMode('login')
      setShowAuth(true)
    }
    if (showAuth) {
      return (
        <AuthPage
          initialMode={authMode}
          onAuthenticated={(u, as) => {
            setPortal(as === 'staff' ? 'staff' : 'admin')
            enterApp()
            setUser(u)
          }}
          onBack={() => setShowAuth(false)}
        />
      )
    }
    if (showPlans) {
      return (
        <PlanPicker
          onBack={() => setShowPlans(false)}
          onSignIn={signIn}
          onChoose={(planId, opts) => {
            if (planId === 'business') {
              window.location.assign('/contact')
              return
            }
            if (opts?.buy) sessionStorage.setItem(PLAN_INTENT_KEY, planId)
            else sessionStorage.removeItem(PLAN_INTENT_KEY)
            setAuthMode('signup')
            setShowAuth(true)
          }}
        />
      )
    }
    return <LandingPage onGetStarted={() => setShowPlans(true)} onSignIn={signIn} />
  }

  // The current Terms must be accepted before anything else: first sign-in,
  // or the terms changed since (backend/app/core/terms.py).
  if (user.needs_terms && enteredApp) {
    return <AcceptTermsPage user={user} onAccepted={setUser} onSignOut={handleLogout} />
  }

  // Signed in, but arrived fresh at rivelletimetables.com: show the homepage, with
  // every CTA opening the app.
  if (!enteredApp) {
    return <LandingPage signedIn onGetStarted={enterApp} onSignIn={enterApp} />
  }

  // Signed in as staff: the portal that mirrors the phone app, instead of the
  // admin workspace. "Open the admin workspace" in its Settings switches back.
  if (portal === 'staff') {
    return (
      <StaffPortal
        user={user}
        onSignOut={handleLogout}
        onOpenAdmin={() => {
          savePortal('admin')
          setPortal('admin')
        }}
      />
    )
  }

  const isViewer = selectedSchool?.role === 'viewer'
  // Dashboard, Settings and Sign out live in the left sidebar; the header
  // only carries the three working tabs.
  const TABS = BASE_TABS
  const isAdmin = selectedSchool?.role === 'admin'

  // Jumps to a tab and, for Data Entry, straight to the right sub-page
  // (subjects/teachers/plan) instead of leaving the admin to find it - 
  // used by both the header progress bar and OverviewTab's step cards.
  function handleNavigate(tabId, subView) {
    setTab(tabId)
    if (subView) setDataEntrySubView(subView)
    // Class plans open on a section: the one picked before, else the first.
    if (subView === 'plan' && !selectedClassGroupId && classGroups[0]) setSelectedClassGroupId(classGroups[0].id)
  }

  // From the Dashboard's sections list: select that section, then open
  // either its weekly plan (Data Entry) or its timetable.
  function handleOpenSection(classGroupId, target) {
    setSelectedClassGroupId(classGroupId)
    if (target === 'timetable') {
      setTab('timetable')
    } else {
      setDataEntrySubView('plan')
      setTab('entry')
    }
  }

  // A setup-check problem's Fix button (SetupCheckPanel on the Timetable
  // page): open the exact thing it's about. `focus` is read by the page that
  // opens - the teachers list finds that teacher, a section's plan opens that
  // block, the Constraints page that rule. `n` makes a second click on the
  // same Fix count as new. (The state itself is declared with the others at
  // the top, before any early return.)
  function handleFix(fix) {
    // Pages act on it as they open; cleared afterwards so coming back to
    // the page later doesn't point at it again.
    const next = (kind) => {
      setFocus((f) => ({ kind, id: fix.id, n: (f?.n ?? 0) + 1 }))
      setTimeout(() => setFocus((f) => (f ? { ...f, kind: null } : f)), 800)
    }
    if (fix.type === 'section' && fix.id != null) {
      setFocus(null)
      handleOpenSection(fix.id, 'plan')
    } else if (fix.type === 'block') {
      next('block')
      handleOpenSection(fix.class_group_id, 'plan')
    } else if (fix.type === 'teacher') {
      next('teacher')
      handleNavigate('entry', 'teachers')
    } else if (fix.type === 'teachers') {
      setFocus(null)
      handleNavigate('entry', 'teachers')
    } else if (fix.type === 'rule') {
      next('rule')
      setTab('constraints')
    } else {
      // rooms, periods: both on Setup
      setFocus(null)
      handleNavigate('entry', 'setup')
    }
  }

  // Data Entry has two distinct modes: school-wide (Subjects/Teachers/
  // Setup, each reached via its own sidebar item, no section implied) and
  // section-scoped (a section's plan, reached by clicking that section in
  // the sidebar). Whichever mode is active determines whether the sidebar
  // should show a section as selected - showing one while browsing the
  // whole school's teacher list is exactly the "why does the sidebar say
  // Section 8-B while I'm looking at every teacher" confusion this avoids.
  const inSchoolWideDataEntry =
    tab === 'entry' && (dataEntrySubView === 'subjects' || dataEntrySubView === 'teachers' || dataEntrySubView === 'setup')
  // Only a section's own plan is about one section. Every other page - the
  // Dashboard, Constraints, the whole-school Timetable, Calendar, Settings,
  // Demo - covers the whole school, so no section is shown as selected there.
  const sectionScoped = tab === 'entry' && !inSchoolWideDataEntry
  // The Timetable step uses the whole window, with the sidebar tucked away at
  // the left edge until the pointer reaches it.
  const fullWindow = tab === 'timetable' && !!selectedSchool && schoolDataReady && !locked

  return (
    <div
      className={`flex bg-slate-50 text-slate-900 ${fullWindow ? 'h-screen overflow-hidden' : 'min-h-screen'}`}
    >
      {schools.length > 0 ? (
        <SidebarDrawer tucked={fullWindow}>
        <Sidebar
          schoolName={selectedSchool?.name}
          institutionType={selectedSchool?.institution_type}
          onUpdateInstitutionType={handleUpdateInstitutionType}
          schools={schools}
          selectedSchoolId={selectedSchoolId}
          onSelectSchool={setSelectedSchoolId}
          onAddSchool={() => setAddSchoolOpen(true)}
          classGroups={classGroups}
          selectedClassGroupId={sectionScoped ? selectedClassGroupId : null}
          onSelectClassGroup={(id) => {
            setSelectedClassGroupId(id)
            setOpenSectionSignal((n) => n + 1)
            setDataEntrySubView('plan')
            // From the Dashboard or Settings there's nothing section-
            // specific to show, so picking a section opens its plan.
            if (['dashboard', 'start', 'calendar', 'lessonplans', 'settings', 'demo', 'constraints'].includes(tab)) setTab('entry')
          }}
          onAddClassGroup={handleAddClassGroup}
          onAddClassGroups={handleAddClassGroups}
          onDeleteClassGroup={handleDeleteClassGroup}
          onUpdateClassGroup={handleUpdateClassGroup}
          onRenameGrade={handleRenameGrade}
          gradeOrder={selectedSchool?.grade_order}
          onReorderGrades={handleReorderGrades}
          activeTab={tab}
          onGoToDashboard={() => setTab('dashboard')}
          onGoToCalendar={() => setTab('calendar')}
          onGoToLessonPlans={() => setTab('lessonplans')}
          planBadge={<FreeCountdown entitlements={entitlements} onUpgrade={openBilling} />}
          onGoToDemo={() => setTab('demo')}
          onGoToSettings={() => {
            setSettingsSection('school')
            setTab('settings')
          }}
          onSignOut={handleLogout}
          onOpenStaff={() => {
            savePortal('staff')
            setPortal('staff')
          }}
          readOnly={isViewer}
        />
        </SidebarDrawer>
      ) : null}

      <div className="flex min-w-0 flex-1 flex-col">
        <div className="flex flex-wrap items-center gap-4 border-b border-slate-200 bg-white px-6 py-3">
          {selectedSchool ? (
            <div className="mr-4 flex items-center gap-1.5 text-sm">
              <span className="font-semibold">{selectedSchool.name}</span>
              {isViewer && (
                <span className="ml-2 rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-medium uppercase tracking-wide text-slate-500">
                  View only
                </span>
              )}
            </div>
          ) : (
            <span className="mr-4 text-sm text-slate-500">Create a school to get started</span>
          )}

          {selectedSchool && (
            <div className="ml-auto flex items-center gap-3">
              <SetupProgressBar progress={setupProgress} onNavigate={handleNavigate} />
              <nav className="flex gap-1 text-sm">
                {TABS.map((t, index) => {
                  // Constraints/Timetable can't do anything useful until
                  // the basics exist (no subjects/teachers means an empty
                  // Constraints screen and a Timetable tab that can only
                  // fail) - muted rather than hidden or disabled, so
                  // someone who wants to peek still can.
                  const muted = ['constraints', 'timetable'].includes(t.id) && !setupProgress.allRequiredDone
                  const active = tab === t.tab && (!t.subView || dataEntrySubView === t.subView)
                  return (
                    <button
                      key={t.id}
                      data-testid={`nav-${t.id}`}
                      onClick={() => handleNavigate(t.tab, t.subView)}
                      aria-current={active ? 'page' : undefined}
                      className={`relative rounded-md px-3 py-1.5 font-medium ${
                        active ? 'text-white' : muted ? 'text-slate-300 hover:bg-slate-100 hover:text-slate-500' : 'text-slate-500 hover:bg-slate-100'
                      }`}
                    >
                      {active && (
                        <motion.span
                          layoutId="tab-active-pill"
                          transition={{ type: 'spring', stiffness: 500, damping: 40 }}
                          className="absolute inset-0 rounded-md bg-neutral-900"
                        />
                      )}
                      <span className="relative z-10 flex items-center gap-2">
                        {/* Step number: the tabs are the order of work. */}
                        <span
                          aria-hidden="true"
                          className="flex h-6 w-6 flex-none items-center justify-center rounded-full border-4 border-current text-[11px] font-semibold leading-none"
                        >
                          {index + 1}
                        </span>
                        {t.label}
                      </span>
                    </button>
                  )
                })}
              </nav>
            </div>
          )}

          {schools.length === 0 && (
            // The sidebar (which normally holds Sign out) only shows once a
            // school exists, so a brand-new account needs it here.
            <button onClick={handleLogout} className="ml-auto rounded-md px-2.5 py-1.5 text-sm text-slate-400 hover:bg-slate-100 hover:text-slate-700">
              Sign out
            </button>
          )}
        </div>

        <div className={fullWindow ? 'flex min-h-0 flex-1 flex-col' : 'flex-1 overflow-y-auto px-10 py-8'}>
          {!schoolsReady ? (
            <div className="flex items-center gap-2 text-sm text-slate-400">
              <div className="h-4 w-4 animate-spin rounded-full border-2 border-slate-300 border-t-slate-500" />
              Loading…
            </div>
          ) : schools.length === 0 ? (
            <button
              onClick={() => setAddSchoolOpen(true)}
              className="rounded-md bg-neutral-900 px-4 py-2 text-sm font-medium text-white hover:bg-neutral-700"
            >
              Create your school
            </button>
          ) : null}

          {error && <p className="mb-4 text-sm text-red-600">{error}</p>}

          {selectedSchool && !schoolDataReady && (
            <div className="flex items-center gap-2 text-sm text-slate-400">
              <div className="h-4 w-4 animate-spin rounded-full border-2 border-slate-300 border-t-slate-500" />
              Loading…
            </div>
          )}

          {selectedSchool && schoolDataReady && (
            // No exit animation (and no AnimatePresence) here on purpose:
            // an in-flight async update on the outgoing tab (e.g. Data
            // Entry's periods/week field saving right as you switch tabs)
            // can re-render it mid-exit, which can prevent Framer
            // Motion's exit-complete callback from ever firing - leaving
            // a zero-opacity but still-laid-out copy of the old tab stuck
            // in the DOM forever, pushing the new content down. Plain
            // key-based remounting has no exit phase to get stuck in, so
            // this can't happen; the enter animation below still plays.
            <>
            <PlanBanner entitlements={entitlements} isAdmin={isAdmin} onRenew={openBilling} />
            {locked && tab !== 'settings' ? (
              <LockedScreen entitlements={entitlements} isAdmin={isAdmin} onUpgrade={openBilling} />
            ) : (
            <motion.div
              key={tab}
              initial={{ opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.15, ease: 'easeOut' }}
              className={fullWindow ? 'min-h-0 flex-1' : undefined}
            >
                {/* Overview is the one tab that still needs a section to
                    do anything (it tracks one section's progress toward a
                    generated timetable), so a school with none yet sees
                    the "add your first section" flow here instead of it
                    blocking every other tab - Subjects/Teachers and even
                    Constraints are school-wide and don't need one. */}
                {tab === 'dashboard' && (
                  classGroups.length > 0 ? (
                    <DashboardTab
                      user={user}
                      school={selectedSchool}
                      classGroups={classGroups}
                      teachers={teachers}
                      subjects={subjects}
                      constraints={constraints}
                      periods={periods}
                      allRequirements={allRequirements}
                      progress={setupProgress}
                      onNavigate={handleNavigate}
                      onOpenSection={handleOpenSection}
                      readOnly={isViewer}
                    />
                  ) : isViewer ? (
                    <p className="text-sm text-slate-500">
                      {selectedSchool.name} doesn't have any grades/sections set up yet. An admin
                      needs to add one before there's anything here to view.
                    </p>
                  ) : (
                    <FirstRunWelcome
                      schoolName={selectedSchool.name}
                      institutionType={selectedSchool.institution_type}
                      onAddClassGroup={handleAddClassGroup}
                      onAddClassGroups={handleAddClassGroups}
                    />
                  )
                )}
                {tab === 'entry' && (
                  <DataEntryTab
                    schoolId={selectedSchoolId}
                    classGroupId={selectedClassGroupId}
                    institutionType={selectedSchool?.institution_type}
                    gradeDayLimits={selectedSchool?.grade_day_limits ?? null}
                    onSaveGradeDayLimits={async (limits) => {
                      const updated = await api.updateGradeDayLimits(selectedSchoolId, limits)
                      setSchools((prev) => prev.map((s) => (s.id === selectedSchoolId ? updated : s)))
                    }}
                    fixedPeriods={selectedSchool?.fixed_periods ?? null}
                    onSaveFixedPeriods={async (rules) => {
                      const updated = await api.updateFixedPeriods(selectedSchoolId, rules)
                      setSchools((prev) => prev.map((s) => (s.id === selectedSchoolId ? updated : s)))
                    }}
                    subjects={subjects}
                    setSubjects={setSubjects}
                    teachers={teachers}
                    setTeachers={setTeachers}
                    periods={periods}
                    setPeriods={setPeriods}
                    classGroups={classGroups}
                    setClassGroups={setClassGroups}
                    allRequirements={allRequirements}
                    setAllRequirements={setAllRequirements}
                    onReloadSchoolData={() => loadSchoolData(selectedSchoolId)}
                    readOnly={isViewer}
                    subView={dataEntrySubView}
                    onSubViewChange={setDataEntrySubView}
                    focus={focus}
                  />
                )}
                {tab === 'constraints' && (
                  <ConstraintsTab
                    schoolId={selectedSchoolId}
                    classGroups={classGroups}
                    constraints={constraints}
                    onReload={reloadConstraints}
                    readOnly={isViewer}
                    standardRules={selectedSchool?.standard_rules ?? null}
                    subjects={subjects}
                    focusRuleId={focus?.kind === 'rule' ? focus.id : null}
                    focusKey={focus?.n}
                    onSaveStandardRules={async (rules) => {
                      const updated = await api.updateStandardRules(selectedSchoolId, rules)
                      setSchools((prev) => prev.map((s) => (s.id === selectedSchoolId ? updated : s)))
                    }}
                  />
                )}
                {tab === 'timetable' && (
                  selectedClassGroup ? (
                    <TimetableTab
                      schoolId={selectedSchoolId}
                      classGroup={selectedClassGroup}
                      classGroups={classGroups}
                      teachers={teachers}
                      subjects={subjects}
                      periods={periods}
                      constraints={constraints}
                      readOnly={isViewer}
                      onOpenConstraints={() => setTab('constraints')}
                      onFix={handleFix}
                      openSectionSignal={openSectionSignal}
                      autoGenerate={autoGenerate}
                      onAutoGenerated={() => setAutoGenerate(false)}
                    />
                  ) : (
                    <p className="p-8 text-sm text-slate-500">
                      No grades/sections yet. The timetable is generated per section, so add one
                      from the sidebar first.
                    </p>
                  )
                )}
                {tab === 'calendar' && (
                  <CalendarTab
                    schoolId={selectedSchoolId}
                    periods={periods}
                    teachers={teachers}
                    classGroups={classGroups}
                    onNavigate={handleNavigate}
                  />
                )}
                {tab === 'lessonplans' && (
                  <LessonPlansPage
                    schoolId={selectedSchoolId}
                    teachers={teachers}
                    me={whoAmI(teachers ?? [], user?.email, null)}
                    canReview={!isViewer}
                  />
                )}
                {tab === 'demo' && <DemoTab />}
                {tab === 'settings' && (
                  <SettingsTab
                    key={settingsSection}
                    initialSection={settingsSection}
                    user={user}
                    onUserUpdated={setUser}
                    school={selectedSchool}
                    onRenameSchool={handleRenameSchool}
                    onUpdateInstitutionType={handleUpdateInstitutionType}
                    onSaveProfile={handleSaveSchoolProfile}
                    isAdmin={isAdmin}
                    members={members}
                    invites={invites}
                    onReloadTeam={reloadTeam}
                    onDataCleared={() => Promise.all([loadSchools(), loadSchoolData(selectedSchoolId)])}
                  />
                )}
            </motion.div>
            )}
            </>
          )}
        </div>
      </div>

      <SupportWidget
        schoolId={selectedSchoolId}
        screen={tab === 'entry' ? dataEntrySubView : tab}
        onNavigate={handleNavigate}
        canEdit={!isViewer}
        userId={user?.id}
        onOpenRef={(ref) => {
          // A section, teacher, subject, rule or version Sam named.
          if (ref.type === 'section') handleOpenSection(ref.id, 'plan')
          else if (ref.type === 'teacher' || ref.type === 'rule') handleFix({ type: ref.type, id: ref.id })
          else if (ref.type === 'subject') handleNavigate('entry', 'subjects')
          else if (ref.type === 'version') setTab('timetable')
        }}
        onDataChanged={() => {
          // Sam changed something: show it everywhere straight away.
          if (selectedSchoolId) loadSchoolData(selectedSchoolId)
          reloadConstraints()
        }}
      />
      <UpgradePrompt isAdmin={isAdmin} onSeePlans={openBilling} />

      <AnimatePresence>
      {addSchoolOpen && (
        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.15 }}
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4"
        >
          <motion.form
            initial={{ opacity: 0, scale: 0.97, y: 6 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            exit={{ opacity: 0, scale: 0.97, y: 6 }}
            transition={{ duration: 0.15, ease: 'easeOut' }}
            onSubmit={submitAddSchool}
            className="w-full max-w-sm rounded-lg border border-slate-200 bg-white p-6 shadow-lg"
          >
            <h2 className="text-lg font-semibold">New school</h2>

            <span className="mb-1 mt-4 flex items-center gap-1.5 text-xs font-medium text-slate-500">
              Type
              <InfoTip label="Type">
                Just sets sensible defaults (terminology, which optional fields show up). You can
                still use anything either way.
              </InfoTip>
            </span>
            <div className="flex gap-2">
              {[
                { value: 'school', label: 'School' },
                { value: 'college', label: 'College' },
              ].map((opt) => (
                <button
                  key={opt.value}
                  type="button"
                  onClick={() => setNewInstitutionType(opt.value)}
                  className={`flex-1 rounded-md border px-3 py-2 text-sm font-medium ${
                    newInstitutionType === opt.value
                      ? 'border-neutral-900 bg-neutral-900 text-white'
                      : 'border-slate-300 text-slate-600 hover:bg-slate-50'
                  }`}
                >
                  {opt.label}
                </button>
              ))}
            </div>

            <label className="mb-1 mt-4 block text-xs font-medium text-slate-500" htmlFor="new-school-name">
              {newInstitutionType === 'college' ? 'College name' : 'School name'}
            </label>
            <input
              id="new-school-name"
              autoFocus
              value={newSchoolName}
              onChange={(e) => setNewSchoolName(e.target.value)}
              placeholder={newInstitutionType === 'college' ? 'e.g. Riverside College of Engineering' : 'e.g. Riverside Public School'}
              className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-neutral-900 focus:outline-none"
            />
            <div className="mt-5 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => {
                  setAddSchoolOpen(false)
                  setNewSchoolName('')
                  setNewInstitutionType('school')
                }}
                className="rounded-md px-3 py-2 text-sm font-medium text-slate-500 hover:bg-slate-100"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={!newSchoolName.trim() || creatingSchool}
                className="rounded-md bg-neutral-900 px-4 py-2 text-sm font-medium text-white hover:bg-neutral-700 disabled:opacity-50"
              >
                {creatingSchool ? 'Creating…' : 'Create school'}
              </button>
            </div>
          </motion.form>
        </motion.div>
      )}
      </AnimatePresence>
    </div>
  )
}

export default App
