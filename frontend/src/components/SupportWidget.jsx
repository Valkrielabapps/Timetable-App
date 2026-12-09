import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { api } from '../api'
import { onAskSam, onImport, recentImport } from '../lib/samBus'
import { friendlyError } from '../lib/samErrors'
import BulkImportPanel from './BulkImportPanel'
import ClassPlanImport from './ClassPlanImport'

/**
 * Floating help button, bottom-right of every signed-in screen. Clicking it
 * opens a panel with Sam, the in-app helper (POST /api/schools/{id}/sam):
 * people ask their doubts and Sam answers from the help guide and, read-only,
 * from their own school. When Sam can't help it offers a ticket, pre-filled
 * with the conversation, which the user can check and send. The conversation
 * lives here only (closing the panel keeps it; reloading the page starts
 * over); nothing is stored on the server.
 *
 * Below the chat, and on their own before a school exists (Sam needs one):
 *
 *   - Raise a support ticket: a form that's emailed to the support inbox
 *     (POST /api/support/tickets; Reply-To is the user, so replies go
 *     straight back to them).
 *   - Help & FAQ: the public Support page, in a new tab.
 *   - Schedule a call: opens BOOKING_URL when one is set. Until then it
 *     opens the ticket form pre-filled as a call request, so it still does
 *     something useful.
 *
 * If the ticket can't be sent (email not configured, or Resend is down)
 * the form says so and shows the address to write to, rather than
 * claiming it went through.
 */

// Paste your Calendly / Google Calendar booking link here when you have one.
const BOOKING_URL = ''
const SUPPORT_EMAIL = 'support@rivelletimetables.com'

const CATEGORIES = [
  { value: 'question', label: 'A question' },
  { value: 'problem', label: 'Something is broken' },
  { value: 'feature', label: 'Feature request' },
  { value: 'billing', label: 'Billing' },
  { value: 'other', label: 'Other' },
]

// Starter questions for the screen the user is on.
const SUGGESTIONS = {
  timetable: ['Why did my timetable fail to generate?', 'How do I move a lesson?', "Who's free in period 3 on Monday?"],
  constraints: ['How do I write a rule?', "What's the difference between a must and a preference?", 'Can I paste several rules at once?'],
  plan: ['How do I copy a plan to other sections?', 'How do I set up an elective block?', 'Can I fill in every class from a file?'],
  teachers: ['How do I import my staff list?', 'How do I mark when a teacher is unavailable?', 'What are short forms?'],
  subjects: ['How do I split a lab into batches?', 'How do I import my subjects?', 'What are short forms?'],
  setup: ['How do I add breaks?', "Can I start from last year's timetable?", 'How do I make some grades finish early?'],
  settings: ['How do I pay for a plan?', 'How do I invite a colleague?', 'Where are my invoices?'],
}
// What Sam can open an attached file as: the app's own upload for each.
const IMPORT_KINDS = {
  teachers: 'staff list',
  subjects: 'subject list',
  rooms: 'room list',
  class_plans: 'class plans',
  last_year: 'last year’s timetable',
}
const FILE_TYPES = '.xlsx,.csv,.docx,.pdf,.png,.jpg,.jpeg,.webp'

const DEFAULT_SUGGESTIONS = ['How do I set up my school?', 'Is my school ready to generate a timetable?', 'How do I arrange cover for an absent teacher?']

function transcript(messages) {
  return messages
    .filter((m) => !m.error)
    .map((m) => `${m.role === 'user' ? 'Me' : 'Sam'}: ${m.content}`)
    .join('\n\n')
}

export default function SupportWidget({ schoolId, userId, screen, onNavigate, onDataChanged, onOpenRef, canEdit = true }) {
  const [menuOpen, setMenuOpen] = useState(false)
  const [form, setForm] = useState(null) // null | { category, subject, message }
  // { role, content, ticket?, error?, actions?, choices? } - kept per school
  // in this browser, so the thread survives a reload (see loadChat).
  // Each person's own conversation with each school: never shared.
  const chatKey = schoolId == null ? null : userId != null ? `${userId}:${schoolId}` : String(schoolId)
  const [messages, setMessages] = useState(() => loadChat(chatKey))
  // The chat came back from an earlier visit: say so once, above it.
  const [resumed, setResumed] = useState(() => messages.length > 0)
  const [stage, setStage] = useState(0) // what the thinking line says
  const [draft, setDraft] = useState('')
  const [thinking, setThinking] = useState(false)
  const [slow, setSlow] = useState(false) // still waiting after a few seconds
  const [failures, setFailures] = useState(0) // answers in a row that failed
  const [bigText, setBigText] = useState(() => loadPref('rivelle:sam:big-text'))
  const launcherRef = useRef(null)
  const panelRef = useRef(null)
  const dragRef = useRef(null)
  const [panelPosition, setPanelPosition] = useState(null)
  const logRef = useRef(null)
  const savedScroll = useRef(null)
  const online = useOnline()
  const [nextStep, setNextStep] = useState(null)
  const [attachment, setAttachment] = useState(null) // a File for the next message
  const [importing, setImporting] = useState(null) // { kind, file } in the upload window
  // Besides the chat, the panel can show: what Sam remembers ('notes'), the
  // changes made through Sam ('history') or what Sam can do ('about').
  const [sideView, setSideView] = useState(null)
  const notesOpen = sideView !== null
  const [moreOpen, setMoreOpen] = useState(false)
  const [history, setHistory] = useState(null)
  const [caps, setCaps] = useState(null)
  const [notes, setNotes] = useState(null) // what Sam remembers, when that list is open
  const fileRef = useRef(null)
  const [lastImport, setLastImport] = useState(() => recentImport())
  const menuRef = useRef(null)
  const askRef = useRef(null)
  const endRef = useRef(null)
  const inputRef = useRef(null)
  const canAsk = schoolId != null

  useEffect(() => {
    function movePanel(event) {
      const drag = dragRef.current
      if (!drag) return
      const maxLeft = Math.max(8, window.innerWidth - drag.width - 8)
      const maxTop = Math.max(8, window.innerHeight - drag.height - 8)
      const left = Math.min(maxLeft, Math.max(8, drag.left + event.clientX - drag.x))
      const top = Math.min(maxTop, Math.max(8, drag.top + event.clientY - drag.y))
      setPanelPosition({ left, top })
    }
    function stopDragging() {
      dragRef.current = null
    }
    window.addEventListener('pointermove', movePanel)
    window.addEventListener('pointerup', stopDragging)
    window.addEventListener('pointercancel', stopDragging)
    return () => {
      window.removeEventListener('pointermove', movePanel)
      window.removeEventListener('pointerup', stopDragging)
      window.removeEventListener('pointercancel', stopDragging)
    }
  }, [])

  // Back to the same place in the conversation when it's opened again.
  useLayoutEffect(() => {
    const el = logRef.current
    if (!menuOpen || !el) return
    el.scrollTop = savedScroll.current ?? el.scrollHeight
  }, [menuOpen, notesOpen])

  // Going somewhere from the chat closes the floating panel.
  function closeForNavigation() {
    setMenuOpen(false)
  }

  function startPanelDrag(event) {
    if ((event.button != null && event.button !== 0) || (event.target instanceof Element && event.target.closest('button, input, textarea, a, [role="menu"]'))) return
    const panel = panelRef.current
    if (!panel) return
    event.preventDefault()
    const rect = panel.getBoundingClientRect()
    dragRef.current = {
      x: event.clientX,
      y: event.clientY,
      left: rect.left,
      top: rect.top,
      width: rect.width,
      height: rect.height,
    }
    setPanelPosition({ left: rect.left, top: rect.top })
  }

  // Another school picked: its own conversation.
  const chatSchool = useRef(chatKey)
  useEffect(() => {
    if (chatSchool.current === chatKey) return
    chatSchool.current = chatKey
    const loaded = loadChat(chatKey)
    setMessages(loaded)
    setResumed(loaded.length > 0)
  }, [chatKey])
  useEffect(() => {
    if (chatSchool.current === chatKey) saveChat(chatKey, messages)
  }, [chatKey, messages])

  useEffect(() => {
    if (!menuOpen) return undefined
    function onDown(e) {
      if (form) return
      if (menuRef.current && !menuRef.current.contains(e.target)) setMenuOpen(false)
    }
    function onKey(e) {
      if (e.key === 'Escape' && !form && !importing) closePanel()
    }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [menuOpen, form, importing])

  useEffect(() => {
    endRef.current?.scrollIntoView?.({ block: 'end' })
  }, [messages, thinking])

  useEffect(() => {
    if (menuOpen && canAsk) inputRef.current?.focus()
  }, [menuOpen, canAsk])

  // The one next step for the school, fresh each time the panel opens.
  useEffect(() => {
    if (!menuOpen || !canAsk) return undefined
    let live = true
    api.samNext(schoolId).then((n) => live && setNextStep(n)).catch(() => live && setNextStep(null))
    return () => {
      live = false
    }
  }, [menuOpen, canAsk, schoolId])

  const importingRef = useRef(null)
  importingRef.current = importing
  useEffect(
    () =>
      onImport((r) => {
        setLastImport(r)
        if (!importingRef.current) return
        // Uploads opened from the chat report back into it.
        const text = !r.ok
          ? `Couldn’t read ${r.file || 'the file'}: ${r.error}`
          : r.stage === 'preview'
            ? `Read ${r.file || 'the file'}. Check what was found in the upload window${r.notes?.length ? `, ${r.notes.length} thing${r.notes.length === 1 ? '' : 's'} to look at` : ''}.`
            : r.stage === 'saved'
              ? `Saved from ${r.file || 'the file'}${r.notes?.length ? `, ${r.notes.length} row${r.notes.length === 1 ? '' : 's'} skipped` : ''}.`
              : null
        if (text) addSystem(text, r.ok ? 'info' : 'error')
      }),
    [],
  )

  // "Ask Sam about this" from anywhere in the app.
  useEffect(
    () =>
      onAskSam((question) => {
        setMenuOpen(true)
        askRef.current?.(question)
      }),
    [],
  )

  function openTicket(preset = {}) {
    setForm({ category: 'question', subject: '', message: '', ...preset })
  }

  async function ask(text) {
    const file = attachment
    const question = text.trim() || (file ? 'I’ve attached a file.' : '')
    if (!question || thinking || !canAsk) return
    if (typeof navigator !== 'undefined' && navigator.onLine === false) return
    const userMsg = file
      ? { role: 'user', content: `${question}\n[Attached: ${file.name}]`, file, at: Date.now() }
      : { role: 'user', content: question, at: Date.now() }
    const history = [...messages, userMsg]
    setMessages(history)
    setDraft('')
    setAttachment(null)
    setThinking(true)
    setSlow(false)
    const slowTimer = setTimeout(() => setSlow(true), SLOW_MS)
    setStage(0)
    const stageTimer = setTimeout(() => setStage(1), 1500)
    try {
      const imp = recentImport()
      const res = await withTimeout(api.askSam(schoolId, {
        // The whole thread (the server keeps the latest word for word and a
        // short record of the rest).
        messages: history
          .filter((m) => !m.error && m.role !== 'system')
          .slice(-80)
          .map((m) => ({ role: m.role, content: withCardNotes(m).slice(0, 2000) })),
        language: 'en',
        screen: screen || null,
        ...(file && { attachment: { name: file.name.slice(0, 200), type: file.type || null, size: file.size } }),
        ...(imp && {
          recent_import: {
            what: imp.what,
            file: imp.file || null,
            stage: imp.stage,
            ok: imp.ok,
            error: imp.error || null,
            notes: imp.notes,
            minutes_ago: Math.round((Date.now() - imp.at) / 60000),
          },
        }),
      }), TIMEOUT_MS)
      setFailures(0)
      setMessages((prev) => [
        ...prev,
        {
          role: 'assistant',
          at: Date.now(),
          content: res.reply || 'Check this and press Apply.',
          ticket: res.ticket || null,
          actions: (res.actions || []).map((a) => ({ ...a, state: 'pending', at: Date.now() })),
          choices: res.choices?.options?.length ? res.choices : null,
          refs: res.refs || [],
          sources: res.sources || null,
          notesChanged: res.notes_changed || [],
          importOffer: res.open_import && file ? { kind: res.open_import, file } : null,
          buttons: res.buttons || [],
          blocked: res.blocked || [],
        },
      ])
    } catch (err) {
      setFailures((n) => n + 1)
      setMessages((prev) => [...prev, { role: 'assistant', error: true, content: friendlyError(err), retry: question }])
    } finally {
      clearTimeout(slowTimer)
      clearTimeout(stageTimer)
      setThinking(false)
      setSlow(false)
    }
  }

  // Ask the last question again, after a failed answer.
  function retry(i, question) {
    setMessages((prev) => prev.filter((_, j) => j !== i && j !== i - 1))
    setTimeout(() => askRef.current?.(question), 0)
  }

  function sendFeedback(i, fb) {
    const m = messages[i]
    const question = [...messages.slice(0, i)].reverse().find((x) => x.role === 'user')?.content || ''
    setMessages((prev) => prev.map((x, j) => (j === i ? { ...x, feedback: fb } : x)))
    if (!fb.sent) return
    api.samFeedback(schoolId, {
      helpful: fb.helpful, reason: fb.reason || null, comment: fb.comment || null,
      question: question.slice(0, 2000), reply: (m?.content || '').slice(0, 4000), screen: screen || null,
    }).catch(() => {}) // feedback never gets in the way
  }

  function closePanel() {
    savedScroll.current = logRef.current?.scrollTop ?? null
    setMenuOpen(false)
    // Back to where they were.
    setTimeout(() => launcherRef.current?.focus(), 0)
  }

  askRef.current = ask

  // A status line in the chat (not from Sam, not sent to Sam).
  function addSystem(text, tone = 'info', extra = {}) {
    setMessages((prev) => [...prev, { role: 'system', content: text, tone, at: Date.now(), ...extra }])
  }

  // After a change: where the school stands now, if that moved.
  async function recheckProgress() {
    try {
      const before = nextStep
      const now = await api.samNext(schoolId)
      setNextStep(now)
      if (!now?.next || (before && before.done === now.done && before.next?.title === now.next.title)) return
      addSystem(
        now.stage === 'has_timetable'
          ? 'Setup is complete.'
          : `Setup: ${now.done} of ${now.total} steps done. Next: ${now.next.title}.`,
        'info',
      )
    } catch {
      // Just a nicety.
    }
  }

  // A timetable being made from the chat: follow it until it's done.
  async function watchGeneration(watch) {
    addSystem(`Making ${watch.label}… this usually takes under a minute.`, 'progress', { watch: watch.timetable_id })
    for (let i = 0; i < 60; i++) {
      await new Promise((r) => setTimeout(r, i === 0 ? 1500 : 3000))
      let tt
      try {
        tt = await api.getTimetable(watch.timetable_id)
      } catch {
        continue
      }
      if (tt?.status && tt.status !== 'generating') {
        const ok = tt.status !== 'failed'
        const loosened = ok && tt.compromise && !tt.compromise.accepted ? (tt.compromise.rules || []).length : 0
        setMessages((prev) => prev.map((m) => (m.watch === watch.timetable_id ? { ...m, tone: 'done', content: `Started making ${watch.label}.` } : m)))
        addSystem(
          !ok ? `${watch.label} couldn’t be made.`
            : loosened ? `${watch.label} is ready, with compromises: ${loosened} rule${loosened === 1 ? '' : 's'} couldn’t all be kept. Review them on the Timetable screen.`
              : `${watch.label} is ready.`,
          !ok ? 'error' : loosened ? 'info' : 'success',
          { generation: { ok, label: watch.label, compromise: loosened > 0 } },
        )
        onDataChanged?.()
        return
      }
    }
    addSystem(`${watch.label} is taking longer than usual. Open Timetable to see how it’s going.`, 'info')
  }

  async function openHistory() {
    setSideView('history')
    setHistory(null)
    try {
      setHistory(await api.samHistory(schoolId))
    } catch {
      setHistory([])
    }
  }

  async function openAbout() {
    setSideView('about')
    if (caps) return
    try {
      setCaps(await api.samCapabilities(schoolId))
    } catch {
      setCaps(null)
    }
  }

  async function undoFromHistory(h) {
    try {
      const res = await api.samUndo(schoolId, h.undo_token)
      addSystem(res.message || 'Undone.', 'success')
      onDataChanged?.()
    } catch (err) {
      addSystem(friendlyError(err), 'error')
    }
    openHistory()
  }

  async function openNotes() {
    setSideView('notes')
    setNotes(null)
    try {
      setNotes(await api.samNotes(schoolId))
    } catch {
      setNotes([])
    }
  }

  async function forgetNote(id) {
    try {
      await api.samForgetNote(schoolId, id)
      setNotes((n) => n?.filter((x) => x.id !== id) ?? n)
      setMessages((prev) =>
        prev.map((m) => (m.notesChanged?.some((c) => c.id === id)
          ? { ...m, notesChanged: m.notesChanged.map((c) => (c.id === id ? { ...c, action: 'forgotten' } : c)) }
          : m)),
      )
    } catch {
      // Already gone: nothing to do.
    }
  }

  // A change card's buttons. Index of the message and of the card in it.
  function setCard(mi, ai, patch) {
    setMessages((prev) =>
      prev.map((m, i) => (i !== mi ? m : { ...m, actions: m.actions.map((a, j) => (j !== ai ? a : { ...a, ...patch })) })),
    )
  }

  async function confirmCard(mi, ai, card) {
    setCard(mi, ai, { state: 'working', error: null })
    try {
      const res = await api.samConfirm(schoolId, card.token)
      setCard(mi, ai, { state: 'done', result: res })
      if (res?.watch?.timetable_id) watchGeneration(res.watch)
      else recheckProgress()
      onDataChanged?.()
    } catch (err) {
      setCard(mi, ai, { state: 'pending', error: (err.message || "That couldn't be done.").replace(/^\d{3}\s+/, '') })
    }
  }

  async function undoCard(mi, ai, card) {
    setCard(mi, ai, { state: 'working', error: null })
    try {
      const res = await api.samUndo(schoolId, card.result.undo_token)
      setCard(mi, ai, { state: 'undone', result: res })
      onDataChanged?.()
    } catch (err) {
      setCard(mi, ai, { state: 'done', error: (err.message || "That couldn't be undone.").replace(/^\d{3}\s+/, '') })
    }
  }

  function sendToSupport(ticket) {
    const convo = transcript(messages)
    const message = `${ticket?.summary ? `${ticket.summary}\n\n` : ''}--- Conversation with Sam ---\n${convo}`.slice(0, 5000)
    openTicket({ subject: (ticket?.subject || 'Question from the app').slice(0, 150), message })
  }

  function scheduleCall() {
    if (BOOKING_URL) {
      window.open(BOOKING_URL, '_blank', 'noopener,noreferrer')
    } else {
      openTicket({
        category: 'other',
        subject: 'Please schedule a call',
        message: 'Best days and times to reach me:\n\nPhone number (optional):\n\nWhat I would like to discuss:\n',
      })
    }
  }

  const importTrouble = lastImport && (!lastImport.ok || lastImport.notes?.length > 0) && recentImport()
  const suggestions = [
    ...(importTrouble ? [lastImport.ok ? 'Is there anything wrong with the file I just uploaded?' : "Why didn't my file upload work?"] : []),
    ...(nextStep?.next?.title === 'Fix a problem before generating' ? ['Explain this setup issue'] : []),
    ...(screen && screen !== 'dashboard' ? ['What can I do on this page?'] : []),
    'What should I do next?',
    ...(SUGGESTIONS[screen] || DEFAULT_SUGGESTIONS),
  ].slice(0, 5)
  const step = nextStep?.next

  return (
    <>
      <div
        ref={menuRef}
        className="fixed bottom-5 right-5 z-40 flex flex-col items-end gap-3"
      >
        <AnimatePresence>
          {menuOpen && (
            <motion.div
              ref={panelRef}
              initial={{ opacity: 0, y: 8, scale: 0.98 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, y: 8, scale: 0.98 }}
              transition={{ duration: 0.15, ease: 'easeOut' }}
              role="dialog"
              aria-label={canAsk ? 'Ask Sam' : 'Help'}
              style={panelPosition
                ? { position: 'fixed', left: panelPosition.left, top: panelPosition.top, right: 'auto', bottom: 'auto' }
                : { position: 'fixed', right: '1.25rem', bottom: '5rem' }}
              className={`flex w-[min(23rem,calc(100vw-2.5rem))] flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xl ${canAsk ? 'h-[min(34rem,calc(100dvh-7rem))]' : ''} ${bigText ? 'sam-big' : ''}`}
            >
              <div
                onPointerDown={startPanelDrag}
                title="Drag to move"
                className="flex cursor-grab touch-none select-none items-center gap-3 border-b border-slate-100 px-4 py-3 active:cursor-grabbing"
              >
                <span aria-hidden="true" className="flex h-8 w-8 flex-none items-center justify-center rounded-full bg-neutral-900 text-sm font-semibold text-white">
                  {canAsk ? 'S' : '?'}
                </span>
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-semibold">{canAsk ? 'Sam' : 'Need help?'}</p>
                  <p className="text-xs text-slate-500">
                    {canAsk
                      ? nextStep?.school
                        ? <>
                            <span className="block truncate">{nextStep.school}</span>
                            <span className="block">{nextStep.timetable ? `${nextStep.timetable.label} in use` : 'No timetable yet'}</span>
                          </>
                        : 'Ask anything about using Rivelle'
                      : 'We usually reply within one working day.'}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => {
                    setBigText((v) => !v)
                    savePref('rivelle:sam:big-text', !bigText)
                  }}
                  aria-pressed={bigText}
                  aria-label={bigText ? 'Smaller text' : 'Larger text'}
                  title={bigText ? 'Smaller text' : 'Larger text'}
                  className="rounded-md px-1.5 py-1 text-xs font-semibold text-slate-500 hover:bg-slate-100"
                >
                  A{bigText ? '−' : '+'}
                </button>
                {canAsk && notesOpen && (
                  <button
                    type="button"
                    onClick={() => setSideView(null)}
                    className="rounded-md px-2 py-1 text-xs font-medium text-slate-500 hover:bg-slate-100"
                  >
                    Back to chat
                  </button>
                )}
                {canAsk && !notesOpen && (
                  <span className="relative">
                    <button
                      type="button"
                      onClick={() => setMoreOpen((v) => !v)}
                      aria-expanded={moreOpen}
                      aria-haspopup="menu"
                      className="rounded-md px-2 py-1 text-xs font-medium text-slate-500 hover:bg-slate-100"
                    >
                      More
                    </button>
                    {moreOpen && (
                      <span role="menu" className="absolute right-0 top-full z-10 mt-1 flex w-48 flex-col rounded-md border border-slate-200 bg-white py-1 text-left shadow-lg">
                        {[
                          ['What Sam can do', openAbout],
                          ['Changes made', openHistory],
                          ['What Sam remembers', openNotes],
                        ].map(([label, fn]) => (
                          <button
                            key={label}
                            type="button"
                            role="menuitem"
                            onClick={() => {
                              setMoreOpen(false)
                              fn()
                            }}
                            className="px-3 py-1.5 text-left text-xs text-slate-700 hover:bg-slate-50"
                          >
                            {label}
                          </button>
                        ))}
                      </span>
                    )}
                  </span>
                )}
                {canAsk && messages.length > 0 && !notesOpen && (
                  <button
                    type="button"
                    onClick={() => setMessages([])}
                    disabled={thinking}
                    className="rounded-md px-2 py-1 text-xs font-medium text-slate-500 hover:bg-slate-100 disabled:opacity-50"
                  >
                    Clear chat
                  </button>
                )}
                <button
                  type="button"
                  onClick={closePanel}
                  aria-label="Close Sam"
                  title="Close (Esc)"
                  className="rounded-md px-1.5 py-1 text-slate-500 hover:bg-slate-100"
                >
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
                    <path d="M18 6 6 18M6 6l12 12" />
                  </svg>
                </button>
              </div>

              {canAsk && sideView === 'history' && (
                <div className="flex-1 overflow-y-auto px-4 py-3 text-sm" data-testid="sam-history">
                  <p className="text-xs text-slate-500">Changes made through Sam for this school, newest first.</p>
                  {history === null && <p className="mt-3 text-slate-400">Loading…</p>}
                  {history?.length === 0 && <p className="mt-3 text-slate-500">No changes yet.</p>}
                  <ul className="mt-3 space-y-2">
                    {history?.map((h) => (
                      <li key={h.id} className="rounded-md border border-slate-200 p-2">
                        <p className="text-xs text-slate-500">
                          {h.op === 'undo' ? 'Undo' : h.status === 'applied' ? 'Applied' : h.status === 'failed' ? 'Didn’t work' : 'In progress'}
                          {h.undone ? ' · undone later' : ''} · {h.by} · {new Date(h.created_at).toLocaleString()}
                        </p>
                        <p className="font-medium text-slate-900">{h.title}</p>
                        {h.message && <p className="text-xs text-slate-600">{h.message}</p>}
                        {h.undo_token && (
                          <button type="button" onClick={() => undoFromHistory(h)} className="mt-1 rounded-md border border-slate-300 px-2 py-0.5 text-xs font-medium hover:bg-slate-50">
                            Undo
                          </button>
                        )}
                      </li>
                    ))}
                  </ul>
                  <p className="mt-3 text-xs text-slate-500">Undo works for an hour, for the person who made the change. After that, change it back on the screens, or ask Sam.</p>
                </div>
              )}
              {canAsk && sideView === 'about' && (
                <div className="flex-1 overflow-y-auto px-4 py-3 text-sm" data-testid="sam-about">
                  {!caps && <p className="text-slate-400">Loading…</p>}
                  {caps && (
                    <>
                      <AboutList title="Sam can answer" items={caps.answers} />
                      {caps.prepares?.length > 0 && <AboutList title="Sam can prepare for you" items={caps.prepares} />}
                      <p className="mt-3 text-xs font-semibold text-slate-800">What happens to changes</p>
                      <p className="mt-0.5 text-xs text-slate-700">{caps.applies_after_ok}</p>
                      {caps.needs_details?.length > 0 && <AboutList title="Sam will ask first about" items={caps.needs_details} />}
                      {caps.privacy && (
                        <div data-testid="sam-about-privacy">
                          <p className="mt-3 text-xs font-semibold text-slate-800">Your data</p>
                          <p className="mt-0.5 text-xs text-slate-700">To answer, Sam sends only what the question needs to {caps.privacy.provider}. {caps.privacy.training}</p>
                          <AboutList title="Sent" items={caps.privacy.sent} />
                          <AboutList title="Never sent" items={caps.privacy.not_sent} />
                          <p className="mt-2 text-xs text-slate-700">{caps.privacy.chat_kept}</p>
                          <p className="mt-1 text-xs text-slate-700">{caps.privacy.server_kept}</p>
                        </div>
                      )}
                      <p className="mt-3 text-xs font-semibold text-slate-800">Not Sam: do these on the screens or with support</p>
                      <ul className="mt-1 space-y-0.5 text-xs text-slate-700">
                        {caps.not_sam.map((n) => (
                          <li key={n.what}>· {n.what}: <span className="text-slate-500">{n.where}</span></li>
                        ))}
                      </ul>
                    </>
                  )}
                </div>
              )}
              {canAsk && sideView === 'notes' && (
                <div className="flex-1 overflow-y-auto px-4 py-3 text-sm" data-testid="sam-notes">
                  <p className="text-xs text-slate-500">
                    Things your school told Sam that aren’t saved anywhere else in Rivelle. Sam uses them in every chat.
                  </p>
                  {notes === null && <p className="mt-3 text-slate-400">Loading…</p>}
                  {notes?.length === 0 && <p className="mt-3 text-slate-500">Nothing yet. Tell Sam something worth remembering, like “Saturday is a half day”.</p>}
                  <ul className="mt-3 space-y-2">
                    {notes?.map((n) => (
                      <li key={n.id} className="flex items-start gap-2 rounded-md border border-slate-200 p-2">
                        <span className="flex-1 text-slate-800">{n.text}</span>
                        {canEdit && (
                          <button type="button" onClick={() => forgetNote(n.id)} className="text-xs font-medium text-slate-500 hover:text-red-600">
                            Forget
                          </button>
                        )}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {canAsk && !notesOpen && (
                <>
                  <div ref={logRef} className="flex-1 space-y-3 overflow-y-auto px-4 py-3" role="log" aria-live="polite" aria-label="Conversation with Sam">
                    {failures >= 2 && (
                      <div className="rounded-lg border border-slate-300 bg-slate-50 p-3 text-xs text-slate-700" role="note">
                        <p className="font-medium text-slate-900">Sam is having trouble right now.</p>
                        <p className="mt-0.5">You can keep working in the app as usual, or tell the support team and they’ll help.</p>
                        <button type="button" onClick={() => sendToSupport(null)} className="mt-2 rounded-md border border-slate-300 bg-white px-2.5 py-1 font-medium hover:bg-slate-100">
                          Contact support
                        </button>
                      </div>
                    )}
                    {messages.length === 0 && (
                      <div>
                        <p className="text-sm text-slate-700">
                          Hi, I'm Sam. Ask me how to do something, or what to do next.
                        </p>
                        <ul className="mt-2 space-y-0.5 text-xs text-slate-600" aria-label="What Sam can do">
                          <li>· Explain any screen, message or timetable word</li>
                          <li>· Check your setup and say what’s missing</li>
                          <li>· Help with uploads and read your files the right way</li>
                          {canEdit && <li>· Make changes for you, after you check and Apply</li>}
                          <li>· You can always do it yourself on the screens too</li>
                        </ul>
                        <p className="mt-2 text-xs text-slate-500" data-testid="sam-privacy-note">
                          Sam sends your question and the school details it needs to our AI provider to answer. Please
                          don’t share phone numbers or personal details. <button type="button" onClick={openAbout} className="underline">Your data</button>
                        </p>
                        {step && (
                          <div className="mt-3 rounded-lg border border-slate-200 bg-slate-50 p-3" data-testid="sam-next-step">
                            <p className="text-xs font-medium text-slate-500">
                              Next step{nextStep.total ? ` · ${nextStep.done} of ${nextStep.total} done` : ''}
                            </p>
                            {nextStep.steps?.length > 0 && (
                              <ol className="mt-1.5 space-y-0.5 text-xs" aria-label="Setup steps">
                                {nextStep.steps.map((st) => (
                                  <li key={st.title} className={st.done ? 'text-slate-400 line-through' : 'text-slate-700'}>
                                    <span aria-hidden="true">{st.done ? '✓ ' : '○ '}</span>
                                    <span className="sr-only">{st.done ? 'Done: ' : 'Not done yet: '}</span>
                                    {st.title}
                                  </li>
                                ))}
                              </ol>
                            )}
                            <p className="mt-1.5 text-sm font-medium text-slate-900">{step.title}</p>
                            <p className="mt-0.5 text-xs text-slate-600">{step.why}</p>
                            {step.tab && onNavigate && (
                              <button
                                type="button"
                                onClick={() => {
                                  onNavigate(step.tab, step.subView || undefined)
                                  closeForNavigation()
                                }}
                                className="mt-2 rounded-md bg-neutral-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-neutral-700"
                              >
                                Take me there
                              </button>
                            )}
                          </div>
                        )}
                        <div className="mt-3 flex flex-col items-start gap-2">
                          {suggestions.map((q) => (
                            <button
                              key={q}
                              type="button"
                              onClick={() => ask(q)}
                              className="rounded-full border border-slate-200 px-3 py-1.5 text-left text-xs text-slate-700 hover:border-slate-300 hover:bg-slate-50"
                            >
                              {q}
                            </button>
                          ))}
                        </div>
                      </div>
                    )}
                    {resumed && messages.length > 0 && (
                      <p className="text-center text-xs text-slate-500" data-testid="sam-resumed">
                        Picking up where you left off
                      </p>
                    )}
                    {messages.map((m, i) => m.role === 'system' ? (
                      <SystemLine
                        key={i}
                        m={m}
                        onOpen={onNavigate ? () => { onNavigate('timetable'); closeForNavigation() } : null}
                        onWhy={() => ask('Why couldn’t my timetable be made, and what is the smallest change that would fix it?')}
                        onExplainCompromise={() => ask('Which rules were loosened in the new timetable, and what can I do about each?')}
                      />
                    ) : (
                      <div key={i} className={m.role === 'user' ? 'flex justify-end' : ''}>
                        <div
                          className={
                            m.role === 'user'
                              ? 'max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-br-sm bg-neutral-900 px-3 py-2 text-sm text-white'
                              : m.error
                                ? 'rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700'
                                : 'whitespace-pre-wrap text-sm leading-relaxed text-slate-800'
                          }
                        >
                          <span className="sr-only">{m.role === 'user' ? 'You said: ' : m.error ? 'Problem: ' : 'Sam: '}</span>
                          {m.error && <span aria-hidden="true" className="mr-1 font-semibold">!</span>}
                          {m.role === 'assistant' && !m.error ? <Answer text={m.content} /> : m.content}
                        </div>
                        {m.blocked?.map((b, k) => (
                          <div key={k} className="mt-2 rounded-lg border border-slate-300 bg-slate-50 p-2.5 text-xs" data-testid="sam-blocked">
                            <p className="font-medium text-slate-900">
                              <span aria-hidden="true">⊘ </span>
                              {b.title}
                            </p>
                            <p className="mt-0.5 text-slate-700">{b.reason}</p>
                          </div>
                        ))}
                        {m.buttons?.length > 0 && (
                          <div className="mt-2 flex flex-wrap gap-2" data-testid="sam-buttons">
                            {m.buttons.map((b) => (
                              <button
                                key={b.label}
                                type="button"
                                onClick={() => {
                                  onNavigate?.(b.tab, b.subView || undefined)
                                  closeForNavigation()
                                }}
                                className="rounded-md border border-neutral-900 bg-white px-3 py-1.5 text-xs font-medium text-neutral-900 hover:bg-neutral-50"
                              >
                                {b.label} →
                              </button>
                            ))}
                          </div>
                        )}
                        {m.error && (
                          <ManualRoute
                            onRetry={m.retry && i === messages.length - 1 ? () => retry(i, m.retry) : null}
                            step={nextStep?.next}
                            onNavigate={
                              onNavigate
                                ? (tab, sub) => {
                                    onNavigate(tab, sub)
                                    closeForNavigation()
                                  }
                                : null
                            }
                          />
                        )}
                        {m.role === 'assistant' && !m.error && (
                          <MessageExtras
                            m={m}
                            canEdit={canEdit}
                            onForget={forgetNote}
                            onFeedback={(fb) => sendFeedback(i, fb)}
                            onSimpler={i === messages.length - 1 && !thinking ? () => ask('Please explain that more simply, one step at a time.') : null}
                            onOpenRef={
                              onOpenRef
                                ? (ref) => {
                                    onOpenRef(ref)
                                    closeForNavigation()
                                  }
                                : null
                            }
                          />
                        )}
                        {m.actions?.map((card, ai) => (
                          <ActionCard
                            key={ai}
                            card={card}
                            onConfirm={() => confirmCard(i, ai, card)}
                            onCancel={() => setCard(i, ai, { state: 'cancelled' })}
                            onCheck={() => setCard(i, ai, { state: 'checking' })}
                            onBack={() => setCard(i, ai, { state: 'pending' })}
                            onUndo={() => undoCard(i, ai, card)}
                            onManual={
                              onNavigate
                                ? (tab, sub) => {
                                    onNavigate(tab, sub || undefined)
                                    closeForNavigation()
                                  }
                                : null
                            }
                            onShow={
                              onNavigate && card.result?.navigate
                                ? () => {
                                    onNavigate(card.result.navigate.tab, card.result.navigate.subView || undefined)
                                    closeForNavigation()
                                  }
                                : null
                            }
                          />
                        ))}
                        {m.choices && i === messages.length - 1 && !thinking && (
                          <div className="mt-2 flex flex-wrap items-center gap-2" data-testid="sam-choices">
                            <span className="w-full text-xs font-medium text-slate-600">Sam needs one detail:</span>
                            {m.choices.options.map((o) => (
                              <button
                                key={o}
                                type="button"
                                onClick={() => ask(o)}
                                className="rounded-full border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-800 hover:border-slate-400 hover:bg-slate-50"
                              >
                                {o}
                              </button>
                            ))}
                          </div>
                        )}
                        {m.importOffer && (
                          <div className="mt-2 rounded-lg border border-slate-300 bg-white p-3 text-sm" data-testid="sam-import">
                            <p className="font-medium text-slate-900">
                              Read {m.importOffer.file.name} as your {IMPORT_KINDS[m.importOffer.kind]}
                            </p>
                            <p className="mt-0.5 text-xs text-slate-600">
                              You’ll see what was read and can check it before anything is saved.
                            </p>
                            <button
                              type="button"
                              onClick={() => setImporting(m.importOffer)}
                              className="mt-2 rounded-md bg-neutral-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-neutral-700"
                            >
                              Open
                            </button>
                          </div>
                        )}
                        {(m.ticket || m.error) && (
                          <button
                            type="button"
                            onClick={() => sendToSupport(m.ticket)}
                            className="mt-2 inline-flex items-center gap-1.5 rounded-md border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                          >
                            Send this to the support team
                          </button>
                        )}
                      </div>
                    ))}
                    {thinking && (
                      <p className="text-sm text-slate-500" role="status">
                        {slow ? 'Still working… this can take a little longer on a slow connection.' : stage ? 'Checking your school’s saved data…' : 'Reading your question…'}
                      </p>
                    )}
                    <div ref={endRef} />
                  </div>

                  {!online && (
                    <div className="border-t border-slate-300 bg-slate-100 px-3 py-2 text-xs text-slate-800" role="status" data-testid="sam-offline">
                      <span className="font-semibold">You’re offline.</span> Sam will be back when your internet is. Your chat is kept.
                    </div>
                  )}
                  {(() => {
                    const waiting = messages.flatMap((m) => m.actions || []).filter((a) => a.state === 'pending' || a.state === 'checking')
                    if (!waiting.length) return null
                    return (
                      <div className="flex items-center gap-2 border-t border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900" data-testid="sam-waiting" role="status">
                        <span className="flex-1">
                          <span className="font-semibold">Waiting for you: </span>
                          {waiting.length === 1 ? waiting[0].title : `${waiting.length} changes to review`}
                        </span>
                        <button
                          type="button"
                          onClick={() => logRef.current?.querySelector('[data-pending="true"]')?.scrollIntoView?.({ block: 'center' })}
                          className="rounded-md border border-amber-300 bg-white px-2 py-0.5 font-medium hover:bg-amber-100"
                        >
                          Review
                        </button>
                      </div>
                    )
                  })()}
                  {attachment && (
                    <div className="flex items-center gap-2 border-t border-slate-100 px-3 pt-2 text-xs text-slate-600">
                      <span className="truncate">Attached: {attachment.name}</span>
                      <button
                        type="button"
                        onClick={() => setAttachment(null)}
                        aria-label="Remove the attached file"
                        className="rounded px-1 text-slate-400 hover:text-slate-700"
                      >
                        ×
                      </button>
                    </div>
                  )}
                  <form
                    onSubmit={(e) => {
                      e.preventDefault()
                      ask(draft)
                    }}
                    className="flex items-end gap-2 border-t border-slate-100 px-3 py-3"
                  >
                    <input
                      ref={fileRef}
                      type="file"
                      accept={FILE_TYPES}
                      className="sr-only"
                      data-testid="sam-file"
                      onChange={(e) => {
                        setAttachment(e.target.files?.[0] ?? null)
                        e.target.value = ''
                      }}
                    />
                    <button
                      type="button"
                      onClick={() => fileRef.current?.click()}
                      aria-label="Attach a file"
                      title="Attach a file"
                      className="flex h-[38px] w-9 flex-none items-center justify-center rounded-md border border-slate-300 text-slate-600 hover:bg-slate-50"
                    >
                      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                        <path d="m21 12-8.5 8.5a5 5 0 0 1-7-7L14 5a3.5 3.5 0 0 1 5 5l-8.5 8.5a2 2 0 0 1-3-3L15 8" />
                      </svg>
                    </button>
                    <label htmlFor="sam-input" className="sr-only">
                      Your question
                    </label>
                    <textarea
                      id="sam-input"
                      ref={inputRef}
                      value={draft}
                      onChange={(e) => setDraft(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' && !e.shiftKey) {
                          e.preventDefault()
                          ask(draft)
                        }
                      }}
                      rows={1}
                      maxLength={2000}
                      placeholder="Why can't I generate a timetable?"
                      className="max-h-28 min-h-[38px] flex-1 resize-none rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-neutral-900 focus:outline-none"
                    />
                    <button
                      type="submit"
                      disabled={thinking || !online || (!draft.trim() && !attachment)}
                      className="h-[38px] rounded-md bg-neutral-900 px-3 text-sm font-medium text-white hover:bg-neutral-700 disabled:opacity-40"
                    >
                      Send
                    </button>
                  </form>
                </>
              )}

              <div className={canAsk ? 'flex flex-wrap gap-x-4 gap-y-1 border-t border-slate-100 bg-slate-50 px-4 py-2 text-xs' : ''}>
                {canAsk ? (
                  <>
                    <button type="button" onClick={() => openTicket()} className="text-slate-600 hover:text-slate-900">
                      Raise a support ticket
                    </button>
                    <a href="/support" target="_blank" rel="noopener noreferrer" className="text-slate-600 hover:text-slate-900">
                      Help & FAQ
                    </a>
                    <button type="button" onClick={scheduleCall} className="text-slate-600 hover:text-slate-900">
                      Schedule a call
                    </button>
                  </>
                ) : (
                  <div role="menu">
                    <MenuItem
                      icon={<path d="M4 6h16v12H4zM4 7l8 6 8-6" />}
                      title="Raise a support ticket"
                      body="Tell us what's wrong or what you need"
                      onClick={() => openTicket()}
                    />
                    <MenuItem
                      icon={
                        <>
                          <circle cx="12" cy="12" r="9" />
                          <path d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .9-1 1.6V14M12 17h.01" />
                        </>
                      }
                      title="Help & FAQ"
                      body="Answers to common questions"
                      external
                      onClick={() => window.open('/support', '_blank', 'noopener,noreferrer')}
                    />
                    <MenuItem
                      icon={
                        <>
                          <rect x="4" y="5" width="16" height="15" rx="2" />
                          <path d="M8 3v4M16 3v4M4 10h16" />
                        </>
                      }
                      title="Schedule a call"
                      body="Talk to us about setup or your timetable"
                      external={Boolean(BOOKING_URL)}
                      onClick={scheduleCall}
                    />
                  </div>
                )}
              </div>
            </motion.div>
          )}
        </AnimatePresence>

        <button
          ref={launcherRef}
          onClick={() => (menuOpen ? closePanel() : setMenuOpen(true))}
          aria-expanded={menuOpen}
          aria-label={menuOpen ? 'Close help' : canAsk ? 'Ask Sam' : 'Open help menu'}
          className="flex h-12 items-center gap-2 rounded-full bg-neutral-900 pl-4 pr-5 text-sm font-medium text-white shadow-lg shadow-black/20 transition-transform hover:scale-[1.03] hover:bg-neutral-800 active:scale-95"
        >
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            {menuOpen ? (
              <path d="M18 6 6 18M6 6l12 12" />
            ) : (
              <path d="M21 12a8 8 0 0 1-11.8 7L4 20l1-4.6A8 8 0 1 1 21 12Z" />
            )}
          </svg>
          {menuOpen ? 'Close' : canAsk ? 'Ask Sam' : 'Help'}
        </button>
      </div>

      {importing && (
        <ImportWindow
          schoolId={schoolId}
          kind={importing.kind}
          file={importing.file}
          onChanged={() => onDataChanged?.()}
          onClose={() => setImporting(null)}
        />
      )}

      <AnimatePresence>
        {form && <TicketModal initial={form} schoolId={schoolId} onClose={() => setForm(null)} />}
      </AnimatePresence>
    </>
  )
}

function useOnline() {
  const [online, setOnline] = useState(() => typeof navigator === 'undefined' || navigator.onLine !== false)
  useEffect(() => {
    const up = () => setOnline(true)
    const down = () => setOnline(false)
    window.addEventListener('online', up)
    window.addEventListener('offline', down)
    return () => {
      window.removeEventListener('online', up)
      window.removeEventListener('offline', down)
    }
  }, [])
  return online
}

const SLOW_MS = 8000
const TIMEOUT_MS = 60000

function withTimeout(promise, ms) {
  let timer
  const timeout = new Promise((_, reject) => {
    timer = setTimeout(() => {
      const e = new Error('timeout')
      e.timeout = true
      reject(e)
    }, ms)
  })
  return Promise.race([promise, timeout]).finally(() => clearTimeout(timer))
}

function loadPref(key) {
  try {
    return window.localStorage.getItem(key) === '1'
  } catch {
    return false
  }
}

function savePref(key, on) {
  try {
    window.localStorage.setItem(key, on ? '1' : '0')
  } catch {
    // Not saved: fine for this visit.
  }
}

// After a failed answer: try again, or do it without Sam.
function ManualRoute({ onRetry, step, onNavigate }) {
  return (
    <div className="mt-2 rounded-md border border-slate-200 bg-white p-2.5 text-xs text-slate-700" data-testid="sam-manual">
      <p className="font-medium text-slate-900">What you can do</p>
      <div className="mt-1.5 flex flex-wrap gap-2">
        {onRetry && (
          <button type="button" onClick={onRetry} className="rounded-md bg-neutral-900 px-2.5 py-1 font-medium text-white hover:bg-neutral-700">
            Try again
          </button>
        )}
        {step?.tab && onNavigate && (
          <button type="button" onClick={() => onNavigate(step.tab, step.subView || undefined)} className="rounded-md border border-slate-300 px-2.5 py-1 font-medium hover:bg-slate-50">
            Do it myself: {step.title}
          </button>
        )}
        <a href="/support" target="_blank" rel="noopener noreferrer" className="rounded-md border border-slate-300 px-2.5 py-1 font-medium hover:bg-slate-50">
          Read the help guide
        </a>
      </div>
    </div>
  )
}

const FEEDBACK_REASONS = [
  ['wrong', 'Wrong'],
  ['unclear', 'Unclear'],
  ['not_helpful', 'Didn’t help'],
  ['sensitive', 'Shared something it shouldn’t'],
  ['other', 'Something else'],
]

// Was this answer helpful? Small, optional, never blocks anything.
function Feedback({ fb, onChange, onSimpler, copyText }) {
  const [comment, setComment] = useState('')
  if (fb?.sent) {
    return <p className="mt-1 text-xs text-slate-500" role="status">Thanks, this helps us make Sam better.</p>
  }
  if (fb && !fb.helpful) {
    return (
      <div className="mt-1.5 rounded-md bg-slate-50 p-2 text-xs" data-testid="sam-feedback-reasons">
        <p className="text-slate-700">What was wrong? (optional)</p>
        <div className="mt-1 flex flex-wrap gap-1.5" role="group" aria-label="What was wrong">
          {FEEDBACK_REASONS.map(([key, label]) => (
            <button
              key={key}
              type="button"
              aria-pressed={fb.reason === key}
              onClick={() => onChange({ ...fb, reason: key })}
              className={`rounded-full border px-2.5 py-0.5 ${fb.reason === key ? 'border-neutral-900 bg-neutral-900 text-white' : 'border-slate-300 bg-white text-slate-700 hover:bg-slate-100'}`}
            >
              {fb.reason === key ? '✓ ' : ''}
              {label}
            </button>
          ))}
        </div>
        <label className="sr-only" htmlFor="sam-fb-comment">Anything to add</label>
        <input
          id="sam-fb-comment"
          value={comment}
          onChange={(e) => setComment(e.target.value)}
          maxLength={1000}
          placeholder="Anything to add (optional)"
          className="mt-1.5 w-full rounded-md border border-slate-300 bg-white px-2 py-1 text-xs"
        />
        <div className="mt-1.5 flex gap-2">
          <button type="button" onClick={() => onChange({ ...fb, comment, sent: true })} className="rounded-md bg-neutral-900 px-2.5 py-1 font-medium text-white hover:bg-neutral-700">
            Send
          </button>
          <button type="button" onClick={() => onChange(null)} className="rounded-md px-2.5 py-1 text-slate-600 hover:bg-slate-100">
            Never mind
          </button>
        </div>
      </div>
    )
  }
  return (
    <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-slate-500">
      <CopyButton text={copyText} />
      <span>Was this helpful?</span>
      <button type="button" onClick={() => onChange({ helpful: true, sent: true })} className="rounded-md border border-slate-200 px-2 py-0.5 hover:bg-slate-100">
        Yes
      </button>
      <button type="button" onClick={() => onChange({ helpful: false })} className="rounded-md border border-slate-200 px-2 py-0.5 hover:bg-slate-100">
        No
      </button>
      {onSimpler && (
        <button type="button" onClick={onSimpler} className="rounded-md border border-slate-200 px-2 py-0.5 hover:bg-slate-100">
          Explain more simply
        </button>
      )}
    </div>
  )
}

// One of Sam's answers: the short part first; anything after a "Details:"
// line is behind Show details.
function Answer({ text }) {
  const [open, setOpen] = useState(false)
  const clean = (text || '').replace(/\*\*(.+?)\*\*/g, '$1')
  const at = clean.search(/\n\s*Details:\s*\n?/i)
  if (at < 0) return clean
  const short = clean.slice(0, at).trim()
  const more = clean.slice(at).replace(/^\s*Details:\s*/i, '').trim()
  return (
    <>
      {short}
      {open && <span className="mt-2 block border-l-2 border-slate-200 pl-2 text-slate-700">{more}</span>}
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="mt-1 block text-xs font-medium text-slate-600 underline hover:text-slate-900"
      >
        {open ? 'Hide details' : 'Show details'}
      </button>
    </>
  )
}

// A status line from the app, not from Sam: uploads, timetables being made.
function SystemLine({ m, onOpen, onWhy, onExplainCompromise }) {
  const tone = {
    progress: 'border-slate-300 bg-white text-slate-700',
    success: 'border-emerald-300 bg-emerald-50 text-emerald-900',
    error: 'border-red-300 bg-red-50 text-red-900',
  }[m.tone] || 'border-slate-200 bg-slate-50 text-slate-600'
  const mark = { progress: '…', success: '✓', error: '!' }[m.tone] || '•'
  return (
    <div className="flex justify-center" data-testid="sam-system" role="status">
      <div className={`max-w-[95%] rounded-full border px-3 py-1 text-xs ${tone}`}>
        <span className="sr-only">Update: </span>
        <span aria-hidden="true" className="mr-1 font-semibold">{mark}</span>
        {m.tone === 'progress' && <span className="sam-spin mr-1 inline-block" aria-hidden="true" />}
        {m.content}
        {m.generation?.ok && onOpen && !m.generation.compromise && (
          <button type="button" onClick={onOpen} className="ml-2 font-medium underline">Open it</button>
        )}
        {m.generation && !m.generation.ok && (
          <button type="button" onClick={onWhy} className="ml-2 font-medium underline">Ask Sam why</button>
        )}
        {m.generation?.compromise && (
          <button type="button" onClick={onExplainCompromise} className="ml-2 font-medium underline">What was loosened?</button>
        )}
      </div>
    </div>
  )
}

function CopyButton({ text }) {
  const [copied, setCopied] = useState(false)
  return (
    <button
      type="button"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText((text || '').replace(/\*\*(.+?)\*\*/g, '$1'))
          setCopied(true)
          setTimeout(() => setCopied(false), 1500)
        } catch {
          // Clipboard blocked: the text is on screen to select by hand.
        }
      }}
      className="rounded-md border border-slate-200 px-2 py-0.5 hover:bg-slate-100"
    >
      {copied ? 'Copied' : 'Copy'}
    </button>
  )
}

function AboutList({ title, items }) {
  return (
    <>
      <p className="mt-3 text-xs font-semibold text-slate-800 first:mt-0">{title}</p>
      <ul className="mt-1 space-y-0.5 text-xs text-slate-700">
        {items.map((i) => <li key={i}>· {i}</li>)}
      </ul>
    </>
  )
}

// Under one of Sam's replies: notes it saved or forgot, links to what it
// named, and where the answer came from.
const REF_WORD = { section: 'Open', teacher: 'Open', subject: 'Open', rule: 'Open rule', version: 'Open' }

function MessageExtras({ m, canEdit, onForget, onOpenRef, onFeedback, onSimpler }) {
  const s = m.sources
  let from = null
  if (s) {
    const bits = []
    if (s.saved?.length) bits.push(`your saved data (${s.saved.join(', ')})`)
    if (s.checked?.length) bits.push(`Rivelle's checks (${s.checked.join(', ')})`)
    if (s.notes) bits.push('Sam’s notes')
    if (s.conversation) bits.push('what you told me')
    from = bits.length ? `Based on ${bits.join(' · ')}` : 'Based on the help guide'
  }
  return (
    <>
      {m.notesChanged?.map((n) => (
        <p key={n.id} className="mt-1.5 flex items-center gap-2 text-xs text-slate-600">
          <span>
            {n.action === 'remembered' ? 'Remembered: ' : 'Forgotten: '}
            <span className="text-slate-800">{n.text}</span>
          </span>
          {n.action === 'remembered' && canEdit && (
            <button type="button" onClick={() => onForget(n.id)} className="font-medium text-slate-500 underline hover:text-slate-800">
              Forget
            </button>
          )}
        </p>
      ))}
      {onOpenRef && m.refs?.length > 0 && (
        <div className="mt-1.5 flex flex-wrap gap-1.5" data-testid="sam-refs">
          {m.refs.map((r) => (
            <button
              key={`${r.type}-${r.id}`}
              type="button"
              onClick={() => onOpenRef(r)}
              className="rounded-md bg-slate-100 px-2 py-0.5 text-xs text-slate-700 hover:bg-slate-200"
            >
              {REF_WORD[r.type] || 'Open'} {r.label}
            </button>
          ))}
        </div>
      )}
      {from && <p className="mt-1 text-xs text-slate-500" data-testid="sam-source">{from}</p>}
      <Feedback fb={m.feedback} onChange={onFeedback} onSimpler={onSimpler} copyText={m.content} />
    </>
  )
}

// The conversation, kept per school in this browser. Files aren't kept (an
// offer to open one can't come back), and a card that was waiting for
// Confirm long enough for its token to run out comes back as expired.
const CHAT_KEY = (key) => `rivelle:sam:${key}`
const CARD_LIFE_MS = 14 * 60 * 1000
// How long a conversation is kept in the browser.
const CHAT_DAYS = 30

function loadChat(key) {
  if (key == null) return []
  try {
    const raw = window.localStorage.getItem(CHAT_KEY(key))
    const saved = raw ? JSON.parse(raw) : []
    if (!Array.isArray(saved)) return []
    const now = Date.now()
    return saved.filter((m) => !m.at || now - m.at < CHAT_DAYS * 86400000).map((m) => ({
      ...m,
      actions: m.actions?.map((a) =>
        ['pending', 'checking', 'working'].includes(a.state) && !(a.at && now - a.at < CARD_LIFE_MS)
          ? { ...a, state: 'expired' }
          : a.state === 'working' ? { ...a, state: 'pending' } : a,
      ),
    }))
  } catch {
    return []
  }
}

function saveChat(key, messages) {
  if (key == null) return
  try {
    const keep = messages.slice(-100).map(({ file, importOffer, ...m }) => m) // eslint-disable-line no-unused-vars
    if (keep.length) window.localStorage.setItem(CHAT_KEY(key), JSON.stringify(keep))
    else window.localStorage.removeItem(CHAT_KEY(key))
  } catch {
    // Storage full or blocked: the chat still works for this visit.
  }
}

// What became of a message's change cards, added to it when the conversation
// goes back to Sam, so Sam knows what was confirmed.
function withCardNotes(m) {
  if (!m.actions?.length) return m.content
  const notes = m.actions.map((a) => {
    const outcome = {
      pending: 'not confirmed yet',
      checking: 'not confirmed yet',
      expired: 'not confirmed in time, nothing changed',
      working: 'being done',
      cancelled: 'cancelled by the user',
      done: `confirmed: ${a.result?.message || 'done'}`,
      undone: `confirmed, then undone`,
    }[a.state]
    return `[Card "${a.title}": ${outcome}]`
  })
  return `${m.content}\n${notes.join('\n')}`
}

// Where each kind of change is done by hand, for when Sam's way fails.
const MANUAL = {
  add_sections: ['entry', 'plan', 'Add sections in the left sidebar'],
  set_week: ['entry', 'setup', 'Open Setup'],
  add_subjects: ['entry', 'subjects', 'Open Subjects'],
  change_subject: ['entry', 'subjects', 'Open Subjects'],
  add_teachers: ['entry', 'teachers', 'Open Teachers'],
  change_teacher: ['entry', 'teachers', 'Open Teachers'],
  teacher_unavailable: ['entry', 'teachers', 'Open Teachers'],
  plan_rows: ['entry', 'plan', 'Open Class plans'],
  copy_plan: ['entry', 'plan', 'Open Class plans'],
  add_rules: ['constraints', null, 'Open Constraints'],
  delete_rules: ['constraints', null, 'Open Constraints'],
  rule_strength: ['constraints', null, 'Open Constraints'],
  generate: ['timetable', null, 'Open Timetable'],
  update_timetable: ['timetable', null, 'Open Timetable'],
  move_lesson: ['timetable', null, 'Open Timetable'],
  lock_lessons: ['timetable', null, 'Open Timetable'],
  cover: ['timetable', null, 'Open Timetable, then Substitutions'],
  send_cover: ['timetable', null, 'Open Timetable, then Substitutions'],
  invite: ['settings', null, 'Open Settings, then Team'],
}

function ActionCard({ card, onConfirm, onCancel, onUndo, onShow, onCheck, onBack, onManual }) {
  const { state, result } = card
  const changes = card.changes || []
  const [all, setAll] = useState(false)
  const shown = all ? changes : changes.slice(0, 4)
  const total = changes.length + (card.more || 0)
  const waiting = state === 'pending' || state === 'checking'
  return (
    <div
      className={`mt-2 rounded-lg border bg-white p-3 text-sm ${card.danger ? 'border-red-300' : waiting ? 'border-neutral-900' : 'border-slate-300'}`}
      data-testid="sam-action"
      data-pending={waiting ? 'true' : undefined}
    >
      <p className="mb-1 text-[11px] font-semibold uppercase tracking-wide text-slate-500">
        {waiting ? 'Proposed change · needs your OK' : state === 'done' ? 'Change made' : state === 'undone' ? 'Change undone' : 'Proposed change'}
      </p>
      {card.context && <p className="mb-1 text-xs text-slate-600">{card.context}</p>}
      {card.affects?.length > 0 && (
        <p className="mb-1 text-xs text-slate-600">
          <span className="font-medium text-slate-800">Affects: </span>
          {card.affects.join(', ')}
        </p>
      )}
      {card.understood && (
        <p className="mb-1.5 text-xs text-slate-600">
          <span className="font-medium text-slate-800">What I understood: </span>
          {card.understood}
        </p>
      )}
      <p className="font-medium text-slate-900">{card.title}</p>
      <ul className="mt-1.5 list-disc space-y-0.5 pl-4 text-xs text-slate-700">
        {shown.map((c, k) => (
          <li key={k}>{c}</li>
        ))}
      </ul>
      {changes.length > 4 && (
        <button type="button" onClick={() => setAll((v) => !v)} aria-expanded={all} className="mt-1 text-xs font-medium text-slate-700 underline">
          {all ? 'Show less' : `Review all ${total} changes`}
        </button>
      )}
      {waiting && (
        <p className="mt-1.5 text-xs text-slate-600">
          {total} change{total === 1 ? '' : 's'} ·{' '}
          {card.danger || card.undoable === false ? 'can’t be undone' : 'can be undone for an hour'}
          {card.double_check ? ' · sends emails' : ''}
        </p>
      )}
      {card.warnings?.length > 0 && state !== 'done' && state !== 'undone' && (
        <ul className="mt-2 space-y-0.5 rounded-md border border-amber-200 bg-amber-50 px-2.5 py-1.5 text-xs text-amber-900" aria-label="Please check">
          <li className="font-semibold">Please check:</li>
          {card.warnings.map((w, k) => (
            <li key={k}>{w}</li>
          ))}
        </ul>
      )}
      {card.error && (
        <div className="mt-2 text-xs">
          <p className="text-red-700">
            <span className="font-semibold">Couldn’t do it: </span>
            {card.error}
          </p>
          {onManual && MANUAL[card.kind] && (
            <button
              type="button"
              onClick={() => onManual(MANUAL[card.kind][0], MANUAL[card.kind][1])}
              className="mt-1.5 rounded-md border border-slate-300 px-2.5 py-1 font-medium text-slate-700 hover:bg-slate-50"
            >
              Do it in the app instead: {MANUAL[card.kind][2]}
            </button>
          )}
        </div>
      )}

      {state === 'checking' && (
        <div className="mt-2.5 rounded-md bg-slate-50 p-2.5 text-xs">
          <p className="font-medium text-slate-800">This sends emails that can’t be taken back. Send now?</p>
          <div className="mt-2 flex gap-2">
            <button
              type="button"
              onClick={onConfirm}
              className="rounded-md bg-neutral-900 px-3 py-1.5 font-medium text-white hover:bg-neutral-700"
            >
              Yes, send
            </button>
            <button type="button" onClick={onBack} className="rounded-md px-3 py-1.5 font-medium text-slate-600 hover:bg-slate-100">
              Not now
            </button>
          </div>
        </div>
      )}
      {(state === 'pending' || state === 'working') && (
        <div className="mt-2.5 flex gap-2">
          <button
            type="button"
            onClick={card.double_check && state === 'pending' ? onCheck : onConfirm}
            disabled={state === 'working'}
            className={`rounded-md px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50 ${
              card.danger ? 'bg-red-600 hover:bg-red-700' : 'bg-neutral-900 hover:bg-neutral-700'
            }`}
          >
            {state === 'working' ? 'Working…' : card.danger ? 'Delete' : 'Apply'}
          </button>
          <button
            type="button"
            onClick={onCancel}
            disabled={state === 'working'}
            className="rounded-md px-3 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-100 disabled:opacity-50"
          >
            Cancel
          </button>
          {onManual && MANUAL[card.kind] && (
            <button
              type="button"
              onClick={() => onManual(MANUAL[card.kind][0], MANUAL[card.kind][1])}
              className="ml-auto rounded-md px-2 py-1.5 text-xs font-medium text-slate-600 underline hover:text-slate-900"
            >
              See where
            </button>
          )}
        </div>
      )}
      {state === 'cancelled' && <p className="mt-2 text-xs text-slate-500">Cancelled. Nothing was changed.</p>}
      {state === 'expired' && (
        <p className="mt-2 text-xs text-slate-500">This wasn’t confirmed in time, so nothing was changed. Ask again if you still want it.</p>
      )}
      {(state === 'done' || state === 'undone') && result && (
        <div className="mt-2 text-xs">
          <p className="font-medium text-emerald-700" role="status">
            {result.message}
          </p>
          {result.details?.length > 0 && (
            <ul className="mt-1 list-disc pl-4 text-slate-600">
              {result.details.map((d, k) => (
                <li key={k}>{d}</li>
              ))}
            </ul>
          )}
          <div className="mt-2 flex gap-2">
            {state === 'done' && result.undo_token && (
              <button
                type="button"
                onClick={onUndo}
                className="rounded-md border border-slate-300 px-2.5 py-1 font-medium text-slate-700 hover:bg-slate-50"
              >
                Undo
              </button>
            )}
            {onShow && (
              <button
                type="button"
                onClick={onShow}
                className="rounded-md border border-slate-300 px-2.5 py-1 font-medium text-slate-700 hover:bg-slate-50"
              >
                Show me
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  )
}

// The app's own upload for a file dropped into the chat, in a window over
// the page: same preview, same questions, same Import button.
function ImportWindow({ schoolId, kind, file, onChanged, onClose }) {
  useEffect(() => {
    const onKey = (e) => e.key === 'Escape' && onClose()
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [onClose])
  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-slate-900/40 p-4 sm:p-8"
      onMouseDown={(e) => e.target === e.currentTarget && onClose()}
    >
      <div role="dialog" aria-modal="true" aria-label={`Upload your ${IMPORT_KINDS[kind]}`} className="w-full max-w-3xl rounded-xl bg-white p-5 shadow-xl">
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-base font-semibold">Upload your {IMPORT_KINDS[kind]}</h2>
          <button type="button" onClick={onClose} className="rounded-md px-2 py-1 text-sm text-slate-500 hover:bg-slate-100">
            Close
          </button>
        </div>
        {kind === 'class_plans' || kind === 'last_year' ? (
          <ClassPlanImport
            schoolId={schoolId}
            file={file}
            inputId="sam-class-plans"
            withStaffList={kind === 'last_year'}
            {...(kind === 'last_year' && { title: 'Start from last year’s timetable' })}
            onDone={onChanged}
          />
        ) : (
          <BulkImportPanel schoolId={schoolId} resource={kind} file={file} onImported={onChanged} />
        )}
      </div>
    </div>
  )
}

function MenuItem({ icon, title, body, onClick, external }) {
  return (
    <button
      role="menuitem"
      onClick={onClick}
      className="flex w-full items-start gap-3 px-4 py-3 text-left hover:bg-slate-50"
    >
      <span className="mt-0.5 flex h-8 w-8 flex-none items-center justify-center rounded-lg bg-slate-100 text-slate-700">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          {icon}
        </svg>
      </span>
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-1 text-sm font-medium text-slate-800">
          {title}
          {external && (
            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="text-slate-400">
              <path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5" />
            </svg>
          )}
        </span>
        <span className="block text-xs text-slate-500">{body}</span>
      </span>
    </button>
  )
}

function TicketModal({ initial, schoolId, onClose }) {
  const [category, setCategory] = useState(initial.category)
  const [subject, setSubject] = useState(initial.subject)
  const [message, setMessage] = useState(initial.message)
  const [state, setState] = useState('editing') // editing | sending | sent
  const [error, setError] = useState(null)
  const [touched, setTouched] = useState(false)

  useEffect(() => {
    function onKey(e) {
      if (e.key === 'Escape' && state !== 'sending') onClose()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [onClose, state])

  const missing = !subject.trim() || !message.trim()

  async function submit(e) {
    e.preventDefault()
    setTouched(true)
    if (missing) return
    setState('sending')
    setError(null)
    try {
      await api.createSupportTicket({
        category,
        subject: subject.trim(),
        message: message.trim(),
        school_id: schoolId ?? null,
      })
      setState('sent')
    } catch (err) {
      setError(err.message || `Couldn't send right now. Please email ${SUPPORT_EMAIL}.`)
      setState('editing')
    }
  }

  return (
    <motion.div
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0 }}
      transition={{ duration: 0.15 }}
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4"
      onMouseDown={(e) => e.target === e.currentTarget && state !== 'sending' && onClose()}
    >
      <motion.div
        initial={{ opacity: 0, scale: 0.97, y: 6 }}
        animate={{ opacity: 1, scale: 1, y: 0 }}
        exit={{ opacity: 0, scale: 0.97, y: 6 }}
        transition={{ duration: 0.15, ease: 'easeOut' }}
        role="dialog"
        aria-modal="true"
        aria-labelledby="ticket-title"
        className="w-full max-w-lg rounded-xl border border-slate-200 bg-white p-6 shadow-xl"
      >
        {state === 'sent' ? (
          <div className="flex flex-col items-start gap-3">
            <span className="flex h-10 w-10 items-center justify-center rounded-full bg-neutral-900 text-white">
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                <path d="M20 6 9 17l-5-5" />
              </svg>
            </span>
            <h2 id="ticket-title" className="text-lg font-semibold">Ticket sent</h2>
            <p className="text-sm text-slate-500">
              We've got it and will reply to your email, usually within one working day.
            </p>
            <button
              onClick={onClose}
              className="mt-2 rounded-md bg-neutral-900 px-4 py-2 text-sm font-medium text-white hover:bg-neutral-700"
            >
              Done
            </button>
          </div>
        ) : (
          <form onSubmit={submit} noValidate>
            <h2 id="ticket-title" className="text-lg font-semibold">Raise a support ticket</h2>
            <p className="mt-1 text-sm text-slate-500">We'll reply to the email you signed in with.</p>

            <label htmlFor="ticket-category" className="mb-1 mt-5 block text-xs font-medium text-slate-500">
              What's this about?
            </label>
            <select
              id="ticket-category"
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              className="w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm focus:border-neutral-900 focus:outline-none"
            >
              {CATEGORIES.map((c) => (
                <option key={c.value} value={c.value}>
                  {c.label}
                </option>
              ))}
            </select>

            <label htmlFor="ticket-subject" className="mb-1 mt-4 block text-xs font-medium text-slate-500">
              Subject
            </label>
            <input
              id="ticket-subject"
              autoFocus={!initial.subject}
              value={subject}
              onChange={(e) => setSubject(e.target.value)}
              maxLength={150}
              placeholder="Timetable won't generate for Grade 8"
              className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-neutral-900 focus:outline-none"
            />

            <label htmlFor="ticket-message" className="mb-1 mt-4 block text-xs font-medium text-slate-500">
              Details
            </label>
            <textarea
              id="ticket-message"
              autoFocus={Boolean(initial.subject)}
              value={message}
              onChange={(e) => setMessage(e.target.value)}
              maxLength={5000}
              rows={6}
              placeholder="What were you trying to do, and what happened instead?"
              className="w-full resize-y rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-neutral-900 focus:outline-none"
            />

            {touched && missing && (
              <p className="mt-2 text-xs text-red-600">Add a subject and some details first.</p>
            )}
            {error && <p className="mt-2 text-xs text-red-600">{error}</p>}

            <div className="mt-5 flex items-center justify-between gap-3">
              <a href={`mailto:${SUPPORT_EMAIL}`} className="text-xs text-slate-400 hover:text-slate-600">
                Or email {SUPPORT_EMAIL}
              </a>
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={onClose}
                  disabled={state === 'sending'}
                  className="rounded-md px-3 py-2 text-sm font-medium text-slate-500 hover:bg-slate-100"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={state === 'sending'}
                  className="rounded-md bg-neutral-900 px-4 py-2 text-sm font-medium text-white hover:bg-neutral-700 disabled:opacity-50"
                >
                  {state === 'sending' ? 'Sending…' : 'Send ticket'}
                </button>
              </div>
            </div>
          </form>
        )}
      </motion.div>
    </motion.div>
  )
}
