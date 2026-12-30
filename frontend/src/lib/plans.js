/**
 * The plans as the website and the app show them. The backend's catalogue
 * (backend/app/services/plans.py) is what's charged and enforced; keep the
 * two in step when prices change.
 */
// Priced per teacher, per year, in two bands. Essential: the first 50 teachers
// at 160 each. Growth: teachers 51 to 150 at 120 each (the first 50 still cost
// 160, so there is no jump when a school crosses 50). More than 150 teachers,
// several schools, or setting the school up for you is Custom: contact us.
// Outside India the plans are priced in US dollars (about 35% above the rupee
// price). Those are invoiced by email for now - checkout is rupees only.
export const TEACHER_PRICING = {
  band1: 50,
  bandMax: 150,
  inr: { rate1: 160, rate2: 120, minimum: 5000 },
  usd: { rate1: 3, rate2: 2, minimum: 75 },
}

export const PLANS = [
  { id: 'essential', name: 'Essential', teachers: 'Up to 50 teachers', minTeachers: 1, maxTeachers: 50 },
  { id: 'growth', name: 'Growth', teachers: '51 to 150 teachers', minTeachers: 51, maxTeachers: 150 },
]

export const CUSTOM = {
  id: 'business',
  name: 'Custom',
  teachers: 'More than 150 teachers, several schools, or setup done for you',
}

export const PLAN_NAMES = {
  free: 'Free trial',
  essential: 'Essential',
  growth: 'Growth',
  starter: 'Starter',
  standard: 'Standard',
  plus: 'Plus',
  pro: 'Pro',
  business: 'Custom',
}

/** A year's price for this many teachers, as a number, in 'INR' or 'USD'. */
export function teacherPrice(teachers, currency = 'INR') {
  const n = Math.max(0, Math.floor(Number(teachers) || 0))
  const { rate1, rate2, minimum } = currency === 'USD' ? TEACHER_PRICING.usd : TEACHER_PRICING.inr
  const total = rate1 * Math.min(n, TEACHER_PRICING.band1) + rate2 * Math.max(0, n - TEACHER_PRICING.band1)
  return Math.max(minimum, total)
}

/** Per-teacher rates as text: "₹160" and "₹120". */
export function teacherRates(currency = 'INR') {
  const { rate1, rate2 } = currency === 'USD' ? TEACHER_PRICING.usd : TEACHER_PRICING.inr
  const fmt = currency === 'USD' ? usd : inr
  return { first: fmt(rate1), after: fmt(rate2), minimum: fmt(teacherPrice(0, currency)) }
}

/** The plan for a number of teachers; CUSTOM above the self-serve limit. */
export function planForTeachers(teachers) {
  return PLANS.find((p) => teachers <= p.maxTeachers) ?? CUSTOM
}

/** Price examples the pricing page shows: [teachers, price in the currency]. */
export const EXAMPLE_TEACHERS = [30, 50, 80, 120, 150]

export const EVERY_PLAN = ['Every feature', 'Unlimited people and AI', 'Exports without the watermark', 'Email support']

export const SETUP_FOR_YOU =
  'Want us to set it up for you: your staff, subjects, every class’s plan and your first timetable? That is quoted for your school. Contact us.'

export const inr = (n) => `₹${Number(n).toLocaleString('en-IN')}`

export const usd = (n) => `$${Number(n).toLocaleString('en-US')}`

/**
 * 'INR' for visitors in India, 'USD' everywhere else. Read from the
 * browser's time zone (India has one, Asia/Kolkata), so there's no lookup
 * and nothing is sent anywhere. A choice made with the INR/USD switch on the
 * pricing page wins, and ?currency=usd / inr in the address forces one.
 */
const CURRENCY_KEY = 'timetablz.currency'
export function detectCurrency() {
  if (typeof window === 'undefined') return 'INR'
  try {
    const forced = new URLSearchParams(window.location.search).get('currency')?.toUpperCase()
    if (forced === 'INR' || forced === 'USD') return forced
    const saved = window.localStorage.getItem(CURRENCY_KEY)
    if (saved === 'INR' || saved === 'USD') return saved
  } catch {
    // Storage blocked: fall through to the time zone.
  }
  try {
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || ''
    return tz === 'Asia/Kolkata' || tz === 'Asia/Calcutta' ? 'INR' : 'USD'
  } catch {
    return 'INR'
  }
}

export function saveCurrency(c) {
  try {
    window.localStorage.setItem(CURRENCY_KEY, c)
  } catch {
    // Not remembered; it's only a convenience.
  }
}

export const INVOICE_EMAIL = 'support@rivelletimetables.com'
export function invoiceMailto(planName, price, teachers) {
  const subject = `Invoice request: ${planName}, ${teachers} teachers (${price})`
  const body = `Hello,\n\nPlease send us an invoice for the ${planName} plan covering ${teachers} teachers, ${price} a year.\n\nSchool name:\nCountry:\nNumber of teachers: ${teachers}\nBilling address:\n\nThank you.`
  return `mailto:${INVOICE_EMAIL}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`
}
