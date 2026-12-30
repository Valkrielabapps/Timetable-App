import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '../api'
import { startCheckout } from '../payments'
import { useEntitlements } from '../hooks/useEntitlements'
import {
  CUSTOM, PLANS, PLAN_NAMES, SETUP_FOR_YOU, TEACHER_PRICING, detectCurrency, inr, invoiceMailto, planForTeachers, saveCurrency,
  teacherPrice, teacherRates, usd,
} from '../lib/plans'
import InfoTip from './InfoTip'

// The API sends UTC timestamps without a zone suffix.
export function parseUtc(value) {
  if (!value) return null
  return new Date(/([zZ]|[+-]\d\d:\d\d)$/.test(value) ? value : `${value}Z`)
}

export function formatDate(value) {
  const date = parseUtc(value)
  return date ? date.toLocaleDateString(undefined, { day: 'numeric', month: 'long', year: 'numeric' }) : ''
}


/**
 * Settings > Plan & billing: the school's plan, where it is in its year
 * (active / grace / expired), how much of each limit is used, and - for
 * admins - Pay now / Renew through Cashfree checkout.
 *
 * Everything shown comes from GET /api/schools/{id}/entitlements, which reads
 * the same plan definitions the backend enforces, so the numbers here are
 * the real limits. The plan only changes after the backend has confirmed a
 * payment with Cashfree.
 */
export default function BillingSection({ school, isAdmin }) {
  const { data: ent, isLoading } = useEntitlements(school?.id)
  const defaultPhone = school?.profile?.phone ?? ''
  const [phone, setPhone] = useState(defaultPhone)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)

  const status = ent?.status ?? 'free'
  const paidPlan = ent?.paid_plan
  const onBusiness = paidPlan === 'business' && status !== 'locked'
  const teacherCount = ent?.usage?.teachers ?? 0
  const renewing = PLANS.some((p) => p.id === paidPlan)
  // How many teachers to pay for: what the school has paid for when
  // renewing, otherwise its teachers so far. Never fewer than it has now.
  const [count, setCount] = useState(null)
  const startingCount = Math.max(teacherCount, renewing ? ent?.limits?.max_teachers ?? 0 : 0, 1)
  const teachers = Math.max(1, Math.floor(Number(count ?? startingCount) || 0))
  const chosen = planForTeachers(teachers)
  const tooBig = chosen.id === CUSTOM.id
  const tooFew = teachers < teacherCount
  // A custom plan offered to this school from the admin page. When there is
  // one, Pay now pays it (price, length and limits come from the offer).
  const offer = ent?.offer ?? null
  // Outside India the plans are priced in US dollars and invoiced by email
  // (checkout is rupees only). A custom offer is always in rupees.
  const [currencyChoice, setCurrencyChoice] = useState(detectCurrency)
  const abroad = currencyChoice === 'USD' && !offer
  const currency = abroad ? 'USD' : 'INR'
  const money = abroad ? usd : inr
  const rates = teacherRates(currency)
  const price = money(teacherPrice(teachers, currency))
  function switchCurrency(c) {
    setCurrencyChoice(c)
    saveCurrency(c)
  }
  const { data: invoices = [] } = useQuery({
    queryKey: ['invoices', school?.id],
    queryFn: () => api.getInvoices(school.id),
    enabled: school?.id != null,
  })

  async function handlePay(e) {
    e.preventDefault()
    setError(null)
    const digits = phone.replace(/[\s\-()]/g, '').replace(/^\+?91(?=\d{10}$)/, '').replace(/^0(?=\d{10}$)/, '')
    if (!/^[6-9]\d{9}$/.test(digits)) {
      setError('Enter a valid 10-digit mobile number. Cashfree needs one for every payment.')
      return
    }
    setBusy(true)
    try {
      await startCheckout({ schoolId: school.id, phone: digits, teachers, ...(offer ? { offerId: offer.id } : {}) })
      // _self: the browser is leaving for Cashfree. _modal: we've navigated
      // to the status page. Either way there's nothing more to do here.
    } catch (err) {
      setError(err.message || 'Could not start the payment. Please try again.')
      setBusy(false)
    }
  }

  const statusLine = {
    free: ent?.free_days_left != null
      ? `${ent.free_days_left} ${ent.free_days_left === 1 ? 'day' : 'days'} left of your 14 free days`
      : null,
    locked: paidPlan
      ? `Your ${PLAN_NAMES[paidPlan] ?? 'paid'} plan has ended. Renew to unlock the school.`
      : 'Your 14 free days are over. Choose a plan to unlock the school.',
    active: ent?.plan_valid_until ? `Active until ${formatDate(ent.plan_valid_until)}` : 'Active',
    grace: `Ended on ${formatDate(ent?.plan_valid_until)}. ${PLAN_NAMES[paidPlan] ?? 'Paid'} features stay on until ${formatDate(ent?.grace_ends_at)}.`,
  }[status]

  return (
    <section className="rounded-lg border border-slate-200 bg-white p-6">
      <h3 className="flex items-center gap-1.5 text-base font-semibold">Plan &amp; billing<InfoTip label="Plan and billing">Your school&rsquo;s plan and what it includes.</InfoTip></h3>

      <div
        className={`mt-5 rounded-lg border px-5 py-4 ${
          status === 'grace' || status === 'locked' ? 'border-amber-200 bg-amber-50' : 'border-slate-200 bg-slate-50'
        }`}
      >
        <div className="flex flex-wrap items-baseline justify-between gap-3">
          <div>
            <p className="text-sm text-slate-500">Current plan</p>
            <p className="mt-0.5 text-lg font-semibold">
              {isLoading ? '…' : status === 'locked' ? 'Paused' : PLAN_NAMES[ent?.plan] ?? 'Free trial'}
            </p>
          </div>
          {statusLine && <p className="text-sm text-slate-600">{statusLine}</p>}
        </div>

        {ent && (
          <dl className="mt-4 grid gap-3 sm:grid-cols-4">
            <Usage label="Teachers" used={ent.usage.teachers} limit={ent.limits.max_teachers} />
            <Usage label="Sections" used={ent.usage.sections} limit={ent.limits.max_sections} />
            <Usage label="People with access" used={ent.usage.members} limit={ent.limits.max_members} />
            <Usage
              label="AI actions this month"
              used={ent.usage.ai_actions_this_month}
              limit={ent.limits.ai_actions_per_month}
            />
          </dl>
        )}
      </div>

      {offer && (
        <div className="mt-5 rounded-lg border border-neutral-900 px-5 py-4">
          <p className="text-xs font-medium uppercase tracking-wide text-slate-500">Your custom plan</p>
          <p className="mt-1 text-lg font-semibold">{offer.name}</p>
          <p className="mt-1 text-sm text-slate-600">
            ₹{offer.price_inr.toLocaleString('en-IN')} for {offer.period_days === 365 ? '1 year' : `${offer.period_days} days`}
            {' · '}
            {offer.max_sections == null ? 'unlimited sections' : `up to ${offer.max_sections} sections`}
            {' · '}
            {offer.max_members == null ? 'unlimited people' : `up to ${offer.max_members} people`}
          </p>
          {offer.note && <p className="mt-2 text-sm text-slate-500">{offer.note}</p>}
        </div>
      )}

      {onBusiness && !offer ? (
        <p className="mt-5 text-sm text-slate-500">
          Your school is on the Custom plan. For changes, write to{' '}
          <a className="underline" href="mailto:support@rivelletimetables.com">support@rivelletimetables.com</a>.
        </p>
      ) : isAdmin ? (
        <form onSubmit={handlePay} className="mt-6 flex flex-col gap-4">
          {offer ? (
            <div>
              <p className="text-sm font-medium text-slate-900">Pay for {offer.name}</p>
              <p className="mt-1 text-sm text-slate-500">Your plan starts as soon as the payment is confirmed.</p>
            </div>
          ) : tooBig ? (
            <p className="text-sm text-slate-600">
              Online checkout covers up to {TEACHER_PRICING.bandMax} teachers. For more, or several schools, the
              {' '}{CUSTOM.name} plan is priced for your school. <a className="underline" href="/contact">Contact us</a>{' '}
              and we’ll send you an offer to pay here.
            </p>
          ) : (
            <fieldset>
              <legend className="text-sm font-medium text-slate-900">
                {renewing ? 'Renew for a year' : 'Choose how many teachers to cover'}
              </legend>
              <p className="mt-1 text-sm text-slate-500">
                {rates.first} per teacher a year for the first {TEACHER_PRICING.band1}, {rates.after} each for teachers{' '}
                {TEACHER_PRICING.band1 + 1} to {TEACHER_PRICING.bandMax}, and at least {rates.minimum} a year. Every plan
                has every feature, unlimited people and AI, and clean exports. Your school has {teacherCount}{' '}
                {teacherCount === 1 ? 'teacher' : 'teachers'}.
                {renewing && status === 'active' && ' The new year starts when your current one ends, so renewing early loses nothing.'}
              </p>
              <label className="mt-3 flex max-w-xs flex-col gap-1">
                <span className="text-xs font-medium text-slate-500">Number of teachers</span>
                <input
                  type="number"
                  min={Math.max(1, teacherCount)}
                  max={TEACHER_PRICING.bandMax}
                  inputMode="numeric"
                  value={count ?? startingCount}
                  onChange={(e) => setCount(e.target.value)}
                  className="rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-neutral-900 focus:outline-none"
                />
              </label>
              <p className="mt-2 text-sm text-slate-700">
                {chosen.name} plan · <strong>{price}</strong> a year
              </p>
              {tooFew && <p className="mt-1 text-xs text-red-600">Your school already has {teacherCount} teachers. Choose {teacherCount} or more.</p>}
              <p className="mt-2 text-xs text-slate-500">{SETUP_FOR_YOU}</p>
            </fieldset>
          )}
          {abroad && !tooBig ? (
            <div>
              <a
                href={invoiceMailto(chosen.name, price, teachers)}
                className="inline-block rounded-md bg-neutral-900 px-5 py-2.5 text-sm font-medium text-white hover:bg-neutral-700"
              >
                Request an invoice · {chosen.name} · {teachers} teachers · {price}
              </a>
              <p className="mt-2 text-xs text-slate-500">
                Prices outside India are in US dollars. This opens an email to us; we reply with an invoice, and your
                plan starts when it’s paid.{' '}
                <button type="button" onClick={() => switchCurrency('INR')} className="underline">
                  In India? Pay in rupees
                </button>
              </p>
            </div>
          ) : !tooBig || offer ? (
            <>
              <label className="flex max-w-xs flex-col gap-1">
                <span className="text-xs font-medium text-slate-500">Mobile number for the payment receipt</span>
                <input
                  type="tel"
                  inputMode="numeric"
                  autoComplete="tel"
                  value={phone}
                  onChange={(e) => setPhone(e.target.value)}
                  placeholder="98765 43210"
                  className="rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-neutral-900 focus:outline-none"
                />
              </label>
              {error && <p className="text-sm text-red-600">{error}</p>}
              <div>
                <button
                  type="submit"
                  disabled={busy || tooFew}
                  className="rounded-md bg-neutral-900 px-5 py-2.5 text-sm font-medium text-white hover:bg-neutral-700 disabled:opacity-60"
                >
                  {busy
                    ? 'Opening secure checkout…'
                    : offer
                      ? `Pay now · ${inr(offer.price_inr)}`
                      : `${renewing ? 'Renew now' : 'Pay now'} · ${chosen.name} · ${teachers} teachers · ${price}`}
                </button>
                <p className="mt-2 text-xs text-slate-400">
                  Payments are processed securely by Cashfree. More than {TEACHER_PRICING.bandMax} teachers or several schools?{' '}
                  <a className="underline" href="/contact">Contact us about {CUSTOM.name}</a>.
                  {!offer && (
                    <>
                      {' '}Outside India?{' '}
                      <button type="button" onClick={() => switchCurrency('USD')} className="underline">
                        See prices in US dollars
                      </button>
                      .
                    </>
                  )}
                </p>
              </div>
            </>
          ) : null}
        </form>
      ) : (
        <p className="mt-5 text-sm text-slate-500">Only a school admin can change the plan.</p>
      )}

      {invoices.length > 0 && (
        <div className="mt-8">
          <h4 className="text-sm font-semibold">Invoices</h4>
          <ul className="mt-2 divide-y divide-slate-100 rounded-lg border border-slate-200">
            {invoices.map((inv) => (
              <li key={inv.id} className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 text-sm">
                <span>
                  <span className="font-medium">{inv.number}</span>
                  <span className="text-slate-500"> · {formatDate(inv.issued_at)} · {inv.description}</span>
                </span>
                <span className="flex items-center gap-4">
                  <span>₹{Number(inv.amount).toLocaleString('en-IN')}</span>
                  <button onClick={() => api.downloadInvoice(inv)} className="text-xs font-medium underline underline-offset-2">
                    Download PDF
                  </button>
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  )
}

function Usage({ label, used, limit }) {
  const unlimited = limit == null
  const pct = unlimited || !limit ? 0 : Math.min(100, Math.round((used / limit) * 100))
  const full = !unlimited && used >= limit
  return (
    <div>
      <dt className="text-xs text-slate-500">{label}</dt>
      <dd className={`mt-0.5 text-sm font-medium ${full ? 'text-red-600' : 'text-slate-900'}`}>
        {used}
        {unlimited ? <span className="font-normal text-slate-400"> · unlimited</span> : ` / ${limit}`}
      </dd>
      {!unlimited && (
        <div className="mt-1 h-1.5 w-full rounded-full bg-slate-200" aria-hidden="true">
          <div className={`h-1.5 rounded-full ${full ? 'bg-red-500' : 'bg-neutral-900'}`} style={{ width: `${pct}%` }} />
        </div>
      )}
    </div>
  )
}
