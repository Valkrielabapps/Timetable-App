import { useEffect, useState } from 'react'
import { api, getToken, setToken } from '../api'
import AuthPage from './AuthPage'
import Logo from './Logo'
import AdminTab from './AdminTab'
import AdminRuleEvents from './AdminRuleEvents'
import AdminProblems from './AdminProblems'
import AdminSam from './AdminSam'
import AdminOutreach from './AdminOutreach'
import { DeleteBox } from './AdminData'

/**
 * rivelletimetables.com/admin - the Valkyrie Labs console. A page of its own, outside
 * the school app: its own sign-in, no school sidebar.
 *
 * Only the account the backend recognises as a platform admin
 * (PLATFORM_ADMIN_EMAILS, valkyrielabapps@gmail.com by default) gets past the
 * gate. The check that matters is on the server - every /api/admin call is
 * refused for anyone else - this page just doesn't show them anything.
 */
export default function AdminPage() {
  const [user, setUser] = useState(null)
  const [checking, setChecking] = useState(true)
  // Back from connecting Gmail: Google returns to /admin?outreach=...
  const outreachReturn = new URLSearchParams(window.location.search).get('outreach')
  const [view, setView] = useState(outreachReturn ? 'outreach' : 'dashboard')
  const outreachNotice = {
    gmail_connected: 'Mailbox connected. Sending stays off until you switch it on.',
    gmail_cancelled: 'Connecting the mailbox was cancelled.',
    gmail_failed: 'The mailbox could not be connected. Try again.',
  }[outreachReturn] ?? null

  useEffect(() => {
    async function check() {
      if (!getToken()) {
        setChecking(false)
        return
      }
      try {
        setUser(await api.me())
      } catch {
        setToken(null)
      } finally {
        setChecking(false)
      }
    }
    check()
  }, [])

  function signOut() {
    setToken(null)
    setUser(null)
  }

  if (checking) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50">
        <div className="h-6 w-6 animate-spin rounded-full border-2 border-slate-300 border-t-slate-900" />
      </div>
    )
  }

  if (!user) {
    return <AuthPage initialMode="login" onAuthenticated={setUser} onBack={() => window.location.assign('/')} />
  }

  if (!user.is_platform_admin) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50 p-6">
        <div className="max-w-sm rounded-2xl border border-slate-200 bg-white p-8 text-center">
          <h1 className="text-lg font-semibold">This page isn&rsquo;t available</h1>
          <p className="mt-2 text-sm text-slate-600">You&rsquo;re signed in as {user.email}.</p>
          <div className="mt-6 flex justify-center gap-2">
            <button onClick={() => window.location.assign('/')} className="rounded-md border border-slate-300 px-4 py-2 text-sm font-medium hover:bg-slate-50">
              Go to Rivelle
            </button>
            <button onClick={signOut} className="rounded-md bg-neutral-900 px-4 py-2 text-sm font-medium text-white hover:bg-neutral-700">
              Sign out
            </button>
          </div>
        </div>
      </div>
    )
  }

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-6 px-6 py-4">
          <div className="flex items-center gap-2">
            <Logo className="h-6 text-neutral-900" />
            <span className="rounded bg-neutral-900 px-1.5 py-0.5 text-[11px] font-semibold uppercase tracking-wide text-white">Admin</span>
          </div>
          <nav className="flex gap-1 text-sm" aria-label="Admin sections">
            {[
              ['dashboard', 'Dashboard'],
              ['accounts', 'Accounts'],
              ['outreach', 'Outreach'],
              ['problems', 'Problems'],
              ['rules', 'Rule reading'],
              ['sam', 'Sam'],
            ].map(([id, label]) => (
              <button
                key={id}
                onClick={() => setView(id)}
                aria-current={view === id ? 'page' : undefined}
                className={`rounded-md px-3 py-1.5 font-medium ${view === id ? 'bg-neutral-900 text-white' : 'text-slate-600 hover:bg-slate-100'}`}
              >
                {label}
              </button>
            ))}
          </nav>
          <div className="ml-auto flex items-center gap-4 text-sm">
            <span className="text-slate-500">{user.email}</span>
            <button onClick={signOut} className="font-medium text-slate-700 hover:text-slate-900">
              Sign out
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl px-6 py-8">
        {view === 'dashboard' ? <Dashboard /> : view === 'rules' ? <AdminRuleEvents /> : view === 'problems' ? <AdminProblems /> : view === 'sam' ? <AdminSam /> : view === 'outreach' ? <AdminOutreach notice={outreachNotice} /> : <Accounts />}
      </main>
    </div>
  )
}

const FILTERS = [
  ['all', 'All'],
  ['free', 'Free period'],
  ['active', 'Paid'],
  ['grace', 'Grace'],
  ['locked', 'Locked'],
]

function Dashboard() {
  const [stats, setStats] = useState(null)
  const [filter, setFilter] = useState('all')
  const [error, setError] = useState(null)
  const [refresh, setRefresh] = useState(0)

  useEffect(() => {
    api.admin.stats().then(setStats).catch((e) => setError(e.message))
  }, [refresh])

  const inr = (n) => `₹${Number(n ?? 0).toLocaleString('en-IN')}`

  return (
    <div className="flex flex-col gap-8">
      {error && <p className="text-sm text-red-600">{error}</p>}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label="Schools" value={stats?.schools} hint={stats ? `${stats.accounts} user accounts` : ''} />
        <Stat
          label="Paying"
          value={stats ? Object.values(stats.paying).reduce((a, b) => a + b, 0) : null}
          hint={stats ? `${stats.paying.essential ?? 0} Essential · ${stats.paying.growth ?? 0} Growth · ${stats.paying.business ?? 0} Custom${['starter', 'standard', 'plus', 'pro'].some((k) => stats.paying[k]) ? ` · ${(stats.paying.starter ?? 0) + (stats.paying.standard ?? 0) + (stats.paying.plus ?? 0) + (stats.paying.pro ?? 0)} on earlier plans` : ''}` : ''}
        />
        <Stat
          label="On free period"
          value={stats?.by_status.free}
          hint={stats ? `${stats.free_ending_within_3_days} ending within 3 days` : ''}
        />
        <Stat
          label="Grace / locked"
          value={stats ? `${stats.by_status.grace} / ${stats.by_status.locked}` : null}
          hint="Need to renew or upgrade"
        />
        <Stat label="Revenue this month" value={stats ? inr(stats.revenue_this_month_inr) : null} hint="From issued invoices" />
        <Stat label="Revenue to date" value={stats ? inr(stats.revenue_total_inr) : null} hint={stats ? `${stats.invoices} invoices` : ''} />
        <Stat label="Open offers" value={stats?.open_offers} hint="Custom plans waiting for payment" />
      </div>

      <div className="flex flex-wrap gap-2" role="group" aria-label="Filter schools by status">
        {FILTERS.map(([id, label]) => (
          <button
            key={id}
            onClick={() => setFilter(id)}
            aria-pressed={filter === id}
            className={`rounded-full border px-3 py-1 text-sm ${filter === id ? 'border-neutral-900 bg-neutral-900 text-white' : 'border-slate-300 bg-white text-slate-700 hover:bg-slate-50'}`}
          >
            {label}
          </button>
        ))}
        <button onClick={() => setRefresh((n) => n + 1)} className="ml-auto text-sm text-slate-500 underline underline-offset-2">
          Refresh numbers
        </button>
      </div>

      <AdminTab statusFilter={filter} />
    </div>
  )
}

function Stat({ label, value, hint }) {
  return (
    <div className="rounded-lg border border-slate-200 bg-white p-4">
      <p className="text-xs font-medium uppercase tracking-wide text-slate-500">{label}</p>
      <p className="mt-1 text-2xl font-semibold tracking-tight">{value ?? '…'}</p>
      {hint && <p className="mt-0.5 text-xs text-slate-500">{hint}</p>}
    </div>
  )
}

function Accounts() {
  const [rows, setRows] = useState(null)
  const [openId, setOpenId] = useState(null)
  const [q, setQ] = useState('')
  const [error, setError] = useState(null)

  function load(query = q) {
    api.admin.accounts(query).then(setRows).catch((e) => setError(e.message))
  }
  useEffect(() => {
    load('')
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold tracking-tight">Accounts</h2>
          <p className="mt-1 text-sm text-slate-500">Every user, and the schools they own or were invited to.</p>
        </div>
        <form
          onSubmit={(e) => {
            e.preventDefault()
            load(q)
          }}
          className="flex gap-2"
        >
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search name or email"
            aria-label="Search accounts"
            className="w-60 rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-neutral-900 focus:outline-none"
          />
          <button className="rounded-md border border-slate-300 px-3 py-2 text-sm font-medium hover:bg-slate-50">Search</button>
        </form>
      </div>
      {error && <p className="text-sm text-red-600">{error}</p>}
      <div className="overflow-hidden rounded-lg border border-slate-200 bg-white">
        <table className="w-full text-left text-sm">
          <thead className="bg-slate-50 text-xs uppercase tracking-wide text-slate-500">
            <tr>
              <th className="px-4 py-2.5 font-medium">Account</th>
              <th className="px-4 py-2.5 font-medium">Sign-in</th>
              <th className="px-4 py-2.5 font-medium">Owns</th>
              <th className="px-4 py-2.5 font-medium">Member of</th>
              <th className="px-4 py-2.5 font-medium" />
            </tr>
          </thead>
          <tbody>
            {rows == null && (
              <tr>
                <td colSpan={5} className="px-4 py-8 text-center text-slate-400">Loading…</td>
              </tr>
            )}
            {rows?.length === 0 && (
              <tr>
                <td colSpan={5} className="px-4 py-8 text-center text-slate-400">No accounts found.</td>
              </tr>
            )}
            {rows?.map((a) => (
              <AccountRow key={a.id} account={a} open={openId === a.id} onToggle={() => setOpenId(openId === a.id ? null : a.id)} onDeleted={() => { setOpenId(null); load() }} />
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function AccountRow({ account: a, open, onToggle, onDeleted }) {
  const [detail, setDetail] = useState(null)
  const [err, setErr] = useState(null)
  const [deleting, setDeleting] = useState(false)
  const [alsoSchools, setAlsoSchools] = useState(false)
  useEffect(() => {
    if (open && !detail) api.admin.account(a.id).then(setDetail).catch((e) => setErr(e.message))
  }, [open, detail, a.id])
  return (
    <>
      <tr className="border-t border-slate-100">
        <td className="px-4 py-3">
          <p className="font-medium">{a.name || '-'}</p>
          <p className="text-xs text-slate-500">{a.email}</p>
        </td>
        <td className="px-4 py-3 text-slate-600">{a.google ? 'Google' : 'Email'}</td>
        <td className="px-4 py-3 text-slate-600">{a.owns.length ? a.owns.join(', ') : '-'}</td>
        <td className="px-4 py-3 text-slate-600">{a.member_of.length ? a.member_of.join(', ') : '-'}</td>
        <td className="px-4 py-3 text-right">
          <button onClick={onToggle} aria-expanded={open} className="rounded-md border border-slate-300 px-3 py-1.5 text-xs font-medium hover:bg-slate-50">
            {open ? 'Close' : 'Details'}
          </button>
        </td>
      </tr>
      {open && (
        <tr className="border-t border-slate-100 bg-slate-50/60">
          <td colSpan={5} className="px-4 py-4">
            {err && <p className="text-sm text-red-600">{err}</p>}
            {!detail && !err && <p className="text-sm text-slate-500">Loading…</p>}
            {detail && (
              <div className="flex flex-col gap-3 text-sm">
                <p className="text-slate-700">
                  Email {detail.email_verified ? 'verified' : 'not verified'} · signs in with {detail.google ? 'Google' : 'email and password'}
                  {detail.platform_admin && ' · Rivelle admin'}
                </p>
                <div>
                  <p className="text-xs font-medium uppercase tracking-wide text-slate-500">Terms accepted</p>
                  {detail.terms.length === 0 ? (
                    <p className="text-slate-600">Not yet.</p>
                  ) : (
                    <ul className="text-slate-600">
                      {detail.terms.map((t) => (
                        <li key={t.version + t.accepted_at}>
                          Version {t.version} on {new Date(t.accepted_at).toLocaleString('en-IN')} from {t.ip_address || 'unknown IP'}
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
                {!deleting ? (
                  <button
                    onClick={() => setDeleting(true)}
                    disabled={detail.platform_admin}
                    title={detail.platform_admin ? 'Admin accounts can’t be deleted here' : undefined}
                    className="w-fit rounded-md border border-red-200 px-3 py-1.5 text-xs font-medium text-red-700 hover:bg-red-50 disabled:opacity-50"
                  >
                    Delete account…
                  </button>
                ) : (
                  <DeleteBox
                    what="this account"
                    confirmText={detail.email}
                    note="Removes the login and their access to every school. Their terms acceptances are kept as a record."
                    extra={
                      detail.owns.length > 0 && (
                        <label className="flex items-start gap-2 text-red-800">
                          <input type="checkbox" checked={alsoSchools} onChange={(e) => setAlsoSchools(e.target.checked)} className="mt-0.5" />
                          <span>
                            Also delete the {detail.owns.length === 1 ? 'school' : 'schools'} they own ({detail.owns.map((s) => s.name).join(', ')}) and
                            all {detail.owns.length === 1 ? 'its' : 'their'} data. Without this the account can’t be deleted.
                          </span>
                        </label>
                      )
                    }
                    onCancel={() => setDeleting(false)}
                    onDelete={async (typed) => {
                      await api.admin.deleteAccount(a.id, typed, alsoSchools)
                      onDeleted()
                    }}
                  />
                )}
              </div>
            )}
          </td>
        </tr>
      )}
    </>
  )
}
