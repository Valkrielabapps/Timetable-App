import { useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import SiteNav from './SiteNav'
import SiteFooter from './SiteFooter'
import {
  CUSTOM, EVERY_PLAN, EXAMPLE_TEACHERS, INVOICE_EMAIL, PLANS, SETUP_FOR_YOU, TEACHER_PRICING, detectCurrency, inr, planForTeachers,
  saveCurrency, teacherPrice, teacherRates, usd,
} from '../lib/plans'

/**
 * Standalone pricing page - reached via `?page=pricing` (see App.jsx,
 * same no-router pattern as AboutPage/SupportPage).
 *
 * Three tiers priced per teacher: Essential (the first 50 teachers),
 * Growth (teachers 51 to 150 at the lower rate) and Custom (contact us).
 * The numbers live in src/lib/plans.js.
 *
 * Currency: rupees for visitors in India, US dollars elsewhere (detected
 * from the browser's time zone, see detectCurrency in src/lib/plans.js);
 * the INR/USD switch changes it. The dollar prices are their own price
 * points (about 35% above the rupee ones), invoiced by email for now
 * because checkout is rupees only.
 */

function pricingTiers(currency) {
  const rates = teacherRates(currency)
  const money = currency === 'USD' ? usd : inr
  const { band1, bandMax } = TEACHER_PRICING
  return [
    {
      name: PLANS[0].name,
      price: rates.first,
      period: 'per teacher / year',
      priceNote: `Up to ${band1} teachers. At least ${rates.minimum} a year.`,
      tagline: PLANS[0].teachers,
      highlights: EVERY_PLAN,
      highlighted: false,
      ctaLabel: 'Start free trial',
    },
    {
      name: PLANS[1].name,
      price: rates.after,
      period: 'per teacher / year',
      priceNote: `For teachers ${band1 + 1} to ${bandMax}. Your first ${band1} stay at ${rates.first}, so ${bandMax} teachers is ${money(teacherPrice(bandMax, currency))} a year.`,
      tagline: PLANS[1].teachers,
      highlights: EVERY_PLAN,
      highlighted: true,
      ctaLabel: 'Start free trial',
    },
    {
      name: CUSTOM.name,
      price: 'Let’s talk',
      priceNote: 'Priced for your school or group.',
      tagline: CUSTOM.teachers,
      highlights: [...EVERY_PLAN, 'Several schools in one account', 'Setup done for you, quoted'],
      highlighted: false,
      ctaLabel: 'Contact us',
      href: '/contact',
    },
  ]
}

const fadeUp = {
  hidden: { opacity: 0, y: 20 },
  show: { opacity: 1, y: 0 },
}

// Billing-specific subset of the same honest-FAQ approach SupportPage.jsx
// uses - every answer here matches what docs/legal/TERMS_OF_SERVICE.md
// actually says (Section 6 pricing, Section 7 payment, Section 8
// refunds), not invented policy. The refund-window language stays vague
// on purpose since the real refund policy is still an open placeholder
// in that document (see [FREE TRIAL / PILOT PERIOD] and Section 8) - 
// update this once that's decided.
export const BILLING_FAQS = [
  {
    q: 'How do I pick a plan?',
    a: `By the number of teachers. The first 50 are ₹160 each a year and teachers 51 to 150 are ₹120 each, with a minimum of ₹5,000 a year. So 30 teachers is ₹5,000, 80 is ₹11,600 and 150 is ₹20,000. More than 150, or several schools, is the Custom plan. Every plan has every feature.`,
  },
  {
    q: 'Can you set it up for us?',
    a: `${SETUP_FOR_YOU} You send us your staff and allotment sheets; we do the rest and hand you a working timetable.`,
  },
  {
    q: 'Does the price include GST?',
    a: 'The price shown is what you pay, in Indian Rupees. If GST becomes applicable to us, it will be shown separately at checkout and on your invoice.',
  },
  {
    q: 'How does the free trial work?',
    a: 'Every new school gets 14 days with everything unlocked, no card needed. After 14 days the school is paused until you choose a plan. Nothing you set up is deleted.',
  },
  {
    q: 'How does billing work?',
    a: 'Plans are paid in advance for one year at a time through Cashfree, our payment processor, and do not renew automatically. If you cancel during the year, we refund the unused full months (see our Refund and Cancellation Policy).',
  },
  {
    q: 'Can I change plans later?',
    a: 'Yes. If your school hires more teachers than you paid for, at any time from Settings > Plan & billing.',
  },
  {
    q: 'What happens when my year ends?',
    a: 'Nothing is deleted. For 15 days after the end date everything keeps working while you renew. After that the school is paused until you renew, and everything comes back exactly as you left it.',
  },
]

/** The FAQs as a visitor paying in dollars should read them. */
export function billingFaqs(currency) {
  if (currency !== 'USD') return BILLING_FAQS
  const [, ...rest] = BILLING_FAQS
  const pick = {
    q: 'How do I pick a plan?',
    a: `By the number of teachers. The first 50 are $3 each a year and teachers 51 to 150 are $2 each, with a minimum of $75 a year. So 80 teachers is $210 and 150 is $350. More than 150, or several schools, is the Custom plan. Every plan has every feature.`,
  }
  const abroad = {
    q: 'We’re outside India. How do we pay?',
    a: `Prices outside India are in US dollars. Start the free trial as usual; when you’re ready to buy, choose your plan in Settings > Plan & billing and we’ll email you an invoice, or write to ${INVOICE_EMAIL}. Any local taxes or bank charges on your side are yours.`,
  }
  return [
    pick,
    abroad,
    ...rest.map((f) =>
      f.q === 'Does the price include GST?'
        ? { q: 'Does the price include tax?', a: 'The price shown is what we invoice, in US dollars. Indian GST does not apply to schools outside India.' }
        : f.q === 'How does billing work?'
          ? { ...f, a: 'Plans are paid in advance for one year at a time, by invoice, and do not renew automatically. If you cancel during the year, we refund the unused full months (see our Refund and Cancellation Policy).' }
          : f,
    ),
  ]
}

function BillingFaqItem({ item, isOpen, onToggle }) {
  return (
    <div className="border-b border-neutral-200">
      <button onClick={onToggle} className="flex w-full items-center justify-between gap-4 py-5 text-left">
        <span className="text-[15px] font-medium text-neutral-900">{item.q}</span>
        <svg
          width="18"
          height="18"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
          className={`shrink-0 text-neutral-500 transition-transform duration-200 ${isOpen ? 'rotate-180' : ''}`}
        >
          <path d="m6 9 6 6 6-6" />
        </svg>
      </button>
      <AnimatePresence initial={false}>
        {isOpen && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: 'auto', opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.2, ease: 'easeOut' }}
            className="overflow-hidden"
          >
            <p className="pb-5 pr-8 text-sm leading-relaxed text-neutral-600">{item.a}</p>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}

function PricingCard({ tier, onGetStarted, delay }) {
  return (
    <motion.div
      initial="hidden"
      animate="show"
      variants={fadeUp}
      transition={{ duration: 0.4, delay }}
      className={`flex flex-col rounded-2xl p-8 ${
        tier.highlighted ? 'border-2 border-neutral-900 bg-neutral-50' : 'border border-neutral-200'
      }`}
    >
      <div className="flex items-center gap-2.5">
        <p className="text-lg font-semibold text-neutral-900">{tier.name}</p>
        {tier.highlighted && (
          <span className="rounded-full bg-neutral-900 px-2.5 py-0.5 text-[11px] font-medium text-white">Most schools</span>
        )}
      </div>
      <p className="mt-1 text-sm text-neutral-600">{tier.tagline}</p>

      <p className="mt-6">
        {tier.pricePrefix && <span className="text-sm text-neutral-500">{tier.pricePrefix}</span>}
        <span className="text-3xl font-semibold tracking-tight text-neutral-900">{tier.price}</span>
        {tier.period && <span className="ml-1 text-sm text-neutral-500">{tier.period}</span>}
      </p>
      {tier.priceNote && <p className="mt-1 text-xs text-neutral-500">{tier.priceNote}</p>}
      <button
        onClick={() => (tier.href ? window.location.assign(tier.href) : onGetStarted())}
        className={`mt-6 rounded-md px-5 py-2.5 text-sm font-medium ${
          tier.highlighted ? 'bg-neutral-900 text-white hover:bg-neutral-700' : 'border border-neutral-300 text-neutral-900 hover:bg-neutral-50'
        }`}
      >
        {tier.ctaLabel}
      </button>

      <ul className="mt-8 space-y-3 border-t border-neutral-200 pt-6">
        {tier.highlights.map((h) => (
          <li key={h} className="flex items-start gap-2.5 text-sm text-neutral-700">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="mt-0.5 shrink-0 text-neutral-500">
              <path d="M20 6 9 17l-5-5" />
            </svg>
            {h}
          </li>
        ))}
      </ul>
    </motion.div>
  )
}

function TeacherCalculator({ currency }) {
  const [teachers, setTeachers] = useState(60)
  const money = currency === 'USD' ? usd : inr
  const n = Math.max(0, Math.floor(Number(teachers) || 0))
  const plan = n > 0 ? planForTeachers(n) : null
  return (
    <div className="mt-12 rounded-2xl border border-neutral-200 p-8">
      <h2 className="text-xl font-semibold tracking-tight text-neutral-900">What will it cost for your school?</h2>
      <div className="mt-5 flex flex-wrap items-end gap-6">
        <label className="flex flex-col gap-1 text-sm text-neutral-600">
          Number of teachers
          <input
            type="number"
            min="1"
            inputMode="numeric"
            value={teachers}
            onChange={(e) => setTeachers(e.target.value)}
            className="w-36 rounded-md border border-neutral-300 px-3 py-2 text-base text-neutral-900 focus:border-neutral-900 focus:outline-none"
          />
        </label>
        <p aria-live="polite" className="text-neutral-900">
          {plan === null ? (
            <span className="text-neutral-500">Enter how many teachers you have.</span>
          ) : plan.id === 'business' ? (
            <span className="text-lg font-medium">That’s a Custom plan. <a className="underline" href="/contact">Contact us</a> for a quote.</span>
          ) : (
            <>
              <span className="text-3xl font-semibold tracking-tight">{money(teacherPrice(n, currency))}</span>
              <span className="ml-1 text-sm text-neutral-500">a year · {plan.name} plan</span>
            </>
          )}
        </p>
      </div>
      <table className="mt-6 w-full max-w-xl text-sm">
        <thead>
          <tr className="border-b border-neutral-200 text-left text-neutral-500">
            <th className="py-2 font-medium">Teachers</th>
            <th className="py-2 font-medium">Per year</th>
            <th className="py-2 font-medium">Per teacher</th>
          </tr>
        </thead>
        <tbody>
          {EXAMPLE_TEACHERS.map((t) => (
            <tr key={t} className="border-b border-neutral-100">
              <td className="py-2">{t}</td>
              <td className="py-2">{money(teacherPrice(t, currency))}</td>
              <td className="py-2 text-neutral-600">{money(Math.round(teacherPrice(t, currency) / t))}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export default function PricingPage({ onBack, onGetStarted }) {
  const [currency, setCurrencyState] = useState(detectCurrency)
  const [openFaq, setOpenFaq] = useState(0)
  const tiers = pricingTiers(currency)
  const faqs = billingFaqs(currency)
  function setCurrency(c) {
    setCurrencyState(c)
    saveCurrency(c)
  }

  return (
    <div className="min-h-screen bg-white text-neutral-900">
      <SiteNav current="pricing" />

      <div className="mx-auto max-w-6xl px-6 py-16">
        <motion.div initial="hidden" animate="show" variants={fadeUp} transition={{ duration: 0.5 }}>
          <h1 className="font-serif text-4xl font-medium tracking-tight text-neutral-900 md:text-5xl">
            Find the plan that works for your school
          </h1>
          <p className="mt-4 max-w-2xl text-neutral-600">
            Priced by the number of teachers in your school. Every plan has{' '}
            <strong className="text-neutral-800">every feature</strong>,{' '}
            <strong className="text-neutral-800">unlimited people and AI</strong>, and clean exports.
          </p>
          <p className="mt-2 text-sm text-neutral-500">Start with a 14-day free trial, everything unlocked, no card needed. Prices are per year.</p>

          {/* Rupees in India, dollars elsewhere; both are real price points. */}
          <div className="mt-8 inline-flex items-center rounded-full border border-neutral-200 bg-neutral-50 p-1 text-sm">
            {['INR', 'USD'].map((c) => (
              <button
                key={c}
                onClick={() => setCurrency(c)}
                className={`rounded-full px-4 py-1.5 font-medium transition-colors ${
                  currency === c ? 'bg-neutral-900 text-white' : 'text-neutral-600 hover:text-neutral-900'
                }`}
              >
                {c}
              </button>
            ))}
          </div>
          {currency === 'USD' && (
            <p className="mt-3 text-sm text-neutral-500">Prices for schools outside India, in US dollars. We invoice you by email.</p>
          )}
        </motion.div>

        <div className="mt-10 grid gap-6 md:grid-cols-3">
          {tiers.map((tier, i) => (
            <PricingCard key={tier.name} tier={tier} onGetStarted={onGetStarted} delay={i * 0.08} />
          ))}
        </div>

        <TeacherCalculator currency={currency} />

        <motion.div
          initial="hidden"
          whileInView="show"
          viewport={{ once: true, amount: 0.3 }}
          variants={fadeUp}
          transition={{ duration: 0.5 }}
          className="mx-auto mt-20 max-w-xl"
        >
          <h2 className="text-xl font-semibold tracking-tight text-neutral-900">Billing questions</h2>
          <div className="mt-4">
            {faqs.map((item, i) => (
              <BillingFaqItem
                key={item.q}
                item={item}
                isOpen={openFaq === i}
                onToggle={() => setOpenFaq(openFaq === i ? -1 : i)}
              />
            ))}
          </div>
        </motion.div>

        <motion.div
          initial="hidden"
          whileInView="show"
          viewport={{ once: true, amount: 0.3 }}
          variants={fadeUp}
          transition={{ duration: 0.5 }}
          className="mt-16 flex flex-col items-start justify-between gap-4 rounded-xl border border-neutral-200 px-8 py-8 md:flex-row md:items-center"
        >
          <p className="text-lg font-medium text-neutral-900">More than 150 teachers, several schools, or want us to set it up?</p>
          <button
            onClick={() => window.location.assign('/contact')}
            className="rounded-md bg-neutral-900 px-5 py-2.5 text-sm font-medium text-white hover:bg-neutral-700"
          >
            Get in touch
          </button>
        </motion.div>
      </div>
      <SiteFooter />
    </div>
  )
}
