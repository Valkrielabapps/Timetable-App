# Deployment setup: free hosted database + Google sign-in

This covers two independent pieces of manual setup - only you (the account
owner) can do these, since they involve creating accounts/credentials that
can't be scripted from here. Both are optional in the sense that the app
runs fine without them (SQLite locally, email/password only) - this is
what to do when you're ready to move off a single laptop.

## 0. Production settings that matter for security

Set these on the backend (Railway → the service → Variables). The defaults
in `backend/app/core/config.py` are for a laptop, not the internet:

| Variable | Production value | Why |
| --- | --- | --- |
| `JWT_SECRET` | A long random string, e.g. the output of `python -c "import secrets; print(secrets.token_urlsafe(48))"` | Signs every login. The default is public (it's in this repository): with it, anyone can make themselves a login as any user. Changing it signs everyone out once. |
| `DEBUG` | Unset, or `false` | Debug mode answers server errors with their traceback and serves the interactive API docs at `/docs`. Off by default; only `backend/.env` on a laptop should turn it on. |
| `CORS_ORIGINS` | `https://rivelletimetables.com` (plus any other real frontend URL) | Which websites may call the API from a browser. |
| `MAX_CONCURRENT_GENERATIONS` | Optional, default `3` | How many timetable generations solve at once; the rest queue. Raise it only with more CPU. |

Also worth having, outside the code: two-factor sign-in on GitHub, Railway,
Vercel, Supabase, Cashfree, Resend and the Google account; Supabase's
automatic backups confirmed on; and Supabase's built-in public Data API
turned off (Project Settings → API), since this app talks to the database
directly and never uses it.

## 1. Free hosted Postgres via Supabase

Supabase's free tier gives you a real Postgres database on the internet at
no cost: 500MB storage, 50,000 monthly active users, no credit card
required. Good enough for a pilot with a handful of schools; you'd
outgrow it before it becomes a real cost decision.

1. Go to [supabase.com](https://supabase.com) and sign up (Google sign-in
   works for their own dashboard, separately from this app's).
2. Create a new project. Pick any name/region; set a database password
   and **save it somewhere** - you'll need it in the connection string
   and Supabase won't show it again.
3. Once the project finishes provisioning (~2 minutes), go to
   **Project Settings → Database → Connection string → URI**. Copy it - 
   it looks like:
   `postgresql://postgres:[YOUR-PASSWORD]@db.xxxxxxxxxxxx.supabase.co:5432/postgres`
4. In `backend/.env` (copy from `backend/.env.example` if you don't have
   one yet), set:
   ```
   DATABASE_URL=postgresql://postgres:your-actual-password@db.xxxxxxxxxxxx.supabase.co:5432/postgres
   ```
5. Restart the backend (`uvicorn app.main:app --reload --port 8000`).
   SQLAlchemy creates all the tables automatically on first startup
   (see `app/main.py`), so there's no separate migration step for a
   brand-new database - it'll just work against the empty Supabase
   database the same way it worked against `dev.db`.

**Two things worth knowing:**
- Supabase free projects **pause after a week with no activity** and
  wake up automatically on the next request (with a few seconds of
  delay for that first request). `app/core/database.py`'s
  `pool_pre_ping=True` handles the "connection went stale" side of
  this; the "cold start" delay itself is just something to expect on a
  quiet free-tier project, not a bug.
- If you outgrow the free tier or need it always-warm, Supabase's paid
  tier is a straightforward upgrade from the same dashboard - no data
  migration needed.

## 2. Google sign-in

This lets users click "Continue with Google" on the login page instead
of (or alongside) email/password. It needs a Google Cloud OAuth 2.0
Client ID, which only whoever controls the Google Cloud project can
create.

1. Go to the
   [Google Cloud Console credentials page](https://console.cloud.google.com/apis/credentials)
   and create a project if you don't have one already (top-left project
   selector → New Project).
2. Configure the OAuth consent screen if prompted (**APIs & Services →
   OAuth consent screen**): choose "External," fill in an app name and
   your email as support/developer contact. For a pilot with a small
   number of schools, you can leave it in "Testing" status and add
   specific test-user emails, or publish it - publishing doesn't require
   Google's review unless you request sensitive scopes, and this app
   only requests basic profile/email info.
3. Go to **Credentials → Create Credentials → OAuth client ID**.
   - Application type: **Web application**.
   - Authorized JavaScript origins: add both
     `http://localhost:5173` (for local dev) and whatever domain the
     frontend is actually hosted at once deployed (e.g.
     `https://your-app.com`).
   - You don't need a redirect URI for this flow - the app uses Google
     Identity Services' token-based sign-in, not a redirect-based OAuth
     flow.
4. Copy the resulting **Client ID** (looks like
   `123456789-abc...apps.googleusercontent.com`). You do *not* need the
   client secret - this flow only uses the client ID, verified
   server-side.
5. Set it in **two** places (they must match exactly):
   - `backend/.env`: `GOOGLE_CLIENT_ID=123456789-abc...apps.googleusercontent.com`
   - `frontend/.env` (copy from `frontend/.env.example` if needed):
     `VITE_GOOGLE_CLIENT_ID=123456789-abc...apps.googleusercontent.com`
6. Restart both the backend and the frontend dev server (Vite only
   reads `.env` at startup).

Once both are set, a "Continue with Google" button appears above the
email/password form on the login page. If either side is left blank,
that half quietly stays disabled instead of breaking - the backend
button won't render without `VITE_GOOGLE_CLIENT_ID`, and the backend
endpoint (`POST /api/auth/google`) returns a clear 503 error if someone
manages to call it without `GOOGLE_CLIENT_ID` configured.

**How it links accounts:** if someone signs in with Google using the
same email as an existing email/password account, that Google sign-in
gets linked to the existing account (not a duplicate) - see
`google_login()` in `backend/app/routers/auth.py`.

## 3. Running database migrations on deploy

The deployed backend must apply any new Alembic migrations *before* the
new code starts serving traffic. Otherwise there is a window where code
that expects a new column is live against a database that doesn't have it
yet - which is exactly the failure this setup exists to prevent.

On Railway, set this under **Service -> Settings -> Deploy -> Pre-Deploy
Command**:

```
alembic upgrade head
```

Railway runs it after the build and before the new container takes
traffic, so migrations always land first. It's a no-op when there's
nothing new to apply, so it costs a second or two on deploys that didn't
change the schema.

**Don't call `alembic upgrade head` from inside `app/main.py` at startup
instead.** It looks more convenient - no dashboard setting to remember -
but if the backend ever runs as more than one instance, they race each
other trying to migrate the same database simultaneously.

### One-time setup on an existing database

A database that already has the app's tables (created by the old
`Base.metadata.create_all()` behaviour, before migrations existed) must be
told it is already at the baseline revision, rather than being asked to
create tables that exist:

```bash
alembic stamp head     # records the version WITHOUT running the migration
```

Use `stamp` only for that one-time case. A database that is genuinely
empty should get `alembic upgrade head` instead, which creates the schema
for real.

## 4. Error tracking (Sentry)

Optional but strongly recommended once the app has real users: without it,
a production crash is only visible if someone happens to read Railway's
logs, and an error on a background thread leaves no trace at all beyond a
string in the database.

Sentry is disabled unless a DSN is set, so nothing here affects local
development or CI.

1. Sign up at [sentry.io](https://sentry.io) with the shared account. The
   free tier covers 5,000 errors/month but only **one user seat**, so use
   the common login rather than inviting each other individually.
2. Create **two** projects - they get separate DSNs:
   - one **FastAPI** (Python) project for the backend
   - one **React** project for the frontend
3. Backend: in Railway, set
   ```
   SENTRY_DSN=<the FastAPI project's DSN>
   SENTRY_ENVIRONMENT=production
   ```
4. Frontend: in Vercel, set
   ```
   VITE_SENTRY_DSN=<the React project's DSN>
   ```
   Vite inlines `VITE_` variables at build time, so this needs a
   **redeploy** to take effect, not just a save.

### Verifying it works

- **Backend:** there is no deliberate error route (a temporary one was
  used during setup and removed). To re-check it, add a route that raises,
  deploy, hit it, then take it out again - or just wait for the next real
  error, since the integration is verified and nothing about it is
  conditional on a particular route.
- **Frontend:** open the deployed site's browser console and run
  `setTimeout(() => { throw new Error('Sentry test') })`. Sentry's global
  handler catches it; no code change needed.

**Ad blockers block frontend errors.** Brave Shields (on by default, and
also on in private windows), uBlock Origin and similar block Sentry's
ingest domain outright - the request fails with `ERR_BLOCKED_BY_CLIENT`
and the error is simply never reported. This affects real users, not just
testing: frontend coverage has a genuine hole in it that backend coverage
does not. To test locally, drop Brave's Shields for the site or use a
browser without blocking extensions. To close the hole properly, Sentry
supports tunnelling events through your own domain so they look like
ordinary API calls.

### What is deliberately not sent

Both sides are configured to omit personal data - `send_default_pii` is
off, request bodies are never attached, and `Authorization`/`Cookie`
headers are scrubbed before an event leaves the process (see
`backend/app/core/observability.py` and `frontend/src/observability.js`).
JWTs here stay valid for a week, so a crash report is not somewhere they
can be allowed to appear. `backend/tests/test_observability.py` asserts
this rather than leaving it to inspection.

## 5. Rate limits

Configured in `backend/app/core/rate_limit.py` and applied in the routers.
Set `RATE_LIMIT_ENABLED=false` to turn everything off - an escape hatch if
a limit turns out to be too low for a real school, so it can be retuned
without a rollback.

| Endpoint | Limit | Keyed on |
|---|---|---|
| `POST /api/auth/login` | 10/min, **10/hour per email** | IP + email |
| `POST /api/auth/signup` | 5/hour | IP |
| `POST /api/auth/google` | 20/min | IP |
| `POST /api/auth/forgot-password` | 10/hour, **3/hour per email** | IP + email |
| `POST /api/auth/reset-password` | 10/hour | IP |
| `GET /api/invites/{token}` | 30/hour | IP |
| `POST /api/invites/{token}/accept` | 20/hour | IP |
| `POST /api/constraints/parse` | 60/hour | user |
| `POST /api/constraints/batch` | 20/hour | user |
| `POST /api/setup-extraction` | 10/hour | user |
| `POST /api/timetables/{id}/edit-command` | 40/hour | user |

**Why two keys on the auth routes.** `frontend/vercel.json` proxies
`/api/*` through Vercel, so every request reaches this backend from a
Vercel edge IP; the client IP is read from `X-Forwarded-For` instead. That
header can be forged by anything hitting the Railway URL directly, and
Railway offers no practical way to reject non-Vercel traffic on this plan -
so the IP limit throttles ordinary abuse but is not a defence against a
determined attacker. The per-email quotas are what actually stop
credential stuffing, since rotating IPs is the whole point of that attack
and an email quota holds regardless of where a request claims to be from.

**Why the LLM endpoints are keyed per user.** Each call spends Anthropic
credit. They are already authenticated, so the realistic overspend is one
client looping - not anonymous abuse - and the user id is the meaningful
key. The limits scale with what a call costs: a document extraction is
worth roughly ten constraint parses.

Both mechanisms are in-memory and therefore **per process**. With more
than one backend instance each would enforce its own allowance and the
effective limit would multiply by the instance count; Redis is the fix at
that point - the same threshold at which the background solver thread in
`routers/timetables.py` needs a real task queue.

## 6. Lesson plan documents (Cloudflare R2)

Teachers can write a lesson plan in the app, or upload documents (Word, Excel,
PowerPoint, PDF, pictures, text). Written plans need nothing extra. Uploaded
documents are kept in a private Cloudflare R2 bucket, because Railway's own disk
is wiped on every deploy. Until the four settings below are set, uploading
answers "Uploading documents isn't switched on yet" and everything else works.

1. In the Cloudflare dashboard, open **R2 Object Storage** and create a bucket
   (for example `rivelle-lesson-plans`). Leave it **private**; do not turn on
   public access or a public domain. Files are only ever read back through the
   Rivelle API, after it checks who is asking.
2. In R2, choose **Manage API tokens** and create a token with **Object Read &
   Write**, limited to that bucket. Note the **Access Key ID** and **Secret
   Access Key** (shown once) and your **Account ID** (top right of the R2 page).
3. In Railway, add these variables to the backend service and redeploy:

   | Variable | Value |
   | --- | --- |
   | `R2_ACCOUNT_ID` | your Cloudflare account id |
   | `R2_ACCESS_KEY_ID` | the token's access key id |
   | `R2_SECRET_ACCESS_KEY` | the token's secret |
   | `R2_BUCKET` | the bucket name |

4. The new tables come with the usual `alembic upgrade head` (section 3).

Limits (set in `backend/app/routers/lesson_plans.py`): 5 documents per plan,
15 MB each, and only the file types above; each file's first bytes are checked
against its type. Deleting a plan or a document removes it from the bucket. For
local development, set `FILE_STORAGE_DIR=./uploads` instead of the R2 variables.
