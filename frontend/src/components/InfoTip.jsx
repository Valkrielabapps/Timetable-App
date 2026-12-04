import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'

/**
 * A small ⓘ next to a label that shows an explanation when hovered, focused
 * or tapped.
 *
 * Replaces the paragraphs of small grey text that used to sit under labels
 * all over the app: hardly anyone read them, and they pushed the controls
 * apart. What a setting does lives here now; warnings, errors and anything
 * someone must know before they act stay on screen.
 *
 * The text is always in the page (hidden until opened) so a screen reader
 * reads it as the button's description, and the box is position: fixed so a
 * scrolling panel or a card with overflow hidden can't cut it off.
 *
 *   <InfoTip label="Class teacher period">Each section with its own…</InfoTip>
 */
export default function InfoTip({ label, children, className = '' }) {
  const id = useId()
  const btn = useRef(null)
  const box = useRef(null)
  const [hover, setHover] = useState(false)
  const [pinned, setPinned] = useState(false)
  const [pos, setPos] = useState(null)
  const open = hover || pinned
  const closeTimer = useRef(null)

  const show = () => {
    clearTimeout(closeTimer.current)
    setHover(true)
  }
  // A short delay so the pointer can travel from the icon into the box.
  const hide = () => {
    clearTimeout(closeTimer.current)
    closeTimer.current = setTimeout(() => setHover(false), 120)
  }
  useEffect(() => () => clearTimeout(closeTimer.current), [])

  useLayoutEffect(() => {
    if (!open || !btn.current || !box.current) return
    const place = () => {
      const r = btn.current.getBoundingClientRect()
      const w = box.current.offsetWidth
      const h = box.current.offsetHeight
      const gap = 8
      const vw = window.innerWidth
      const vh = window.innerHeight
      let left = r.left + r.width / 2 - w / 2
      left = Math.max(12, Math.min(left, vw - w - 12))
      let top = r.bottom + gap
      if (top + h > vh - 12 && r.top - gap - h > 12) top = r.top - gap - h
      setPos({ top, left })
    }
    place()
    window.addEventListener('scroll', place, true)
    window.addEventListener('resize', place)
    return () => {
      window.removeEventListener('scroll', place, true)
      window.removeEventListener('resize', place)
    }
  }, [open])

  useEffect(() => {
    if (!pinned) return
    const onKey = (e) => {
      if (e.key === 'Escape') {
        setPinned(false)
        setHover(false)
      }
    }
    const onDown = (e) => {
      if (!btn.current?.contains(e.target) && !box.current?.contains(e.target)) setPinned(false)
    }
    document.addEventListener('keydown', onKey)
    document.addEventListener('pointerdown', onDown)
    return () => {
      document.removeEventListener('keydown', onKey)
      document.removeEventListener('pointerdown', onDown)
    }
  }, [pinned])

  return (
    <span className={`inline-flex align-middle ${className}`} onMouseEnter={show} onMouseLeave={hide}>
      <button
        ref={btn}
        type="button"
        aria-label={label ? `About ${label}` : 'More information'}
        aria-describedby={id}
        aria-expanded={open}
        onFocus={show}
        onBlur={() => !pinned && hide()}
        onClick={(e) => {
          e.preventDefault()
          e.stopPropagation()
          setPinned((p) => !p)
        }}
        onKeyDown={(e) => e.key === 'Escape' && (setPinned(false), setHover(false))}
        // Sized in em so it follows the text it sits beside (about 85% of it,
        // never under 12px); the invisible ::before keeps a finger-sized
        // target on phones. The "i" is drawn, not typed, so it's centred
        // whatever the font's spacing.
        className="relative inline-flex h-[0.85em] min-h-3 w-[0.85em] min-w-3 flex-none items-center justify-center rounded-full text-slate-400 before:absolute before:-inset-2 before:content-[''] hover:text-slate-700 focus:outline-none focus-visible:text-slate-700 focus-visible:ring-2 focus-visible:ring-neutral-900 focus-visible:ring-offset-1"
      >
        <svg viewBox="0 0 16 16" width="100%" height="100%" fill="none" aria-hidden="true">
          <circle cx="8" cy="8" r="7.25" stroke="currentColor" strokeWidth="1.5" />
          <circle cx="8" cy="4.9" r="1.05" fill="currentColor" />
          <path d="M8 7.4v4.2" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
        </svg>
      </button>
      <span
        ref={box}
        id={id}
        role="tooltip"
        hidden={!open}
        style={{ top: pos?.top ?? -9999, left: pos?.left ?? -9999 }}
        className="fixed z-[1000] w-max max-w-[18rem] whitespace-normal rounded-lg border border-slate-200 bg-white px-3 py-2 text-left text-[13px] font-normal normal-case leading-snug tracking-normal text-slate-700 shadow-lg"
      >
        {children}
      </span>
    </span>
  )
}
