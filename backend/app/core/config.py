"""
Application configuration.

Settings are loaded from environment variables (or a local .env file, see
backend/.env.example). Using pydantic-settings means every setting is
validated and typed instead of read ad-hoc with os.environ.get().
"""
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # PostgreSQL connection string, e.g.
    # postgresql://user:password@localhost:5432/timetable
    database_url: str = "sqlite:///./dev.db"

    # Comma-separated list of allowed frontend origins for CORS.
    cors_origins: str = "http://localhost:5173"

    app_name: str = "Timetable Generator API"
    # Off unless set: debug mode answers a server error with its traceback,
    # and turns on the interactive API docs (/docs). Local development sets
    # DEBUG=true in .env (see .env.example); production leaves it unset.
    debug: bool = False

    # JWT signing secret. MUST be overridden (via .env) for anything beyond
    # local development - this default is intentionally not secret.
    jwt_secret: str = "dev-only-secret-change-me"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60 * 24 * 7  # 7 days

    # Hard cap on how long the CP-SAT solver searches before giving up and
    # reporting "unknown" instead of a definite answer. Generation runs as
    # a background job (see app/routers/timetables.py), so this can be
    # generous without risking an HTTP timeout - the frontend polls for
    # the result instead of waiting on one long request.
    solver_time_limit_seconds: int = 60

    # Seed for the solver's randomized search (see app/services/solver.py).
    # Unset = a fresh random seed per generation, so regenerating can give a
    # different valid timetable. Set it to get the same timetable every time
    # for the same data, e.g. when reproducing a bug.
    solver_random_seed: int | None = None

    # Used by app/services/llm_constraint_parser.py. If unset, constraint
    # parsing silently falls back to the regex-based parser
    # (app/services/constraint_parser.py) - the app works either way, the
    # LLM parser just understands a much wider range of phrasing and
    # constraint types.
    anthropic_api_key: str | None = None

    # Overridable via the LLM_MODEL env var, so a model can be swapped (e.g.
    # to claude-sonnet-5 if Haiku's parsing turns out too shallow for real
    # constraint phrasing) without a deploy. Unversioned alias on purpose:
    # it tracks the current Haiku 4.5 snapshot rather than pinning one.
    llm_model: str = "claude-haiku-4-5"
    # Sam, the in-app helper (app/services/sam.py). Its own setting so the
    # helper can move to a different model than rule reading. SAM_MODEL.
    sam_model: str = "claude-haiku-5-5"

    # Rate limiting, on by default. Turned off in the test suite (see
    # tests/conftest.py), which signs up dozens of users from one client and
    # would otherwise spend most of its run being throttled. Also an operational
    # escape hatch: if a limit turns out to be set too low for a real school,
    # this buys time to retune it without a rollback.
    rate_limit_enabled: bool = True
    # Calls to the AI model the whole site may make, whatever the number of
    # accounts - the ceiling on the AI bill. Raise them if real use gets near.
    ai_calls_per_hour: int = 300
    ai_calls_per_day: int = 2000

    # Where uploaded lesson plans (and any future uploaded documents) are kept:
    # Cloudflare R2, which speaks the S3 API. Unset = uploading a file answers
    # 503 "storage isn't set up" while written lesson plans still work. Railway's
    # own disk is wiped on every deploy, so it is never used for real files.
    # See app/services/file_storage.py.
    r2_account_id: str | None = None
    r2_access_key_id: str | None = None
    r2_secret_access_key: str | None = None
    r2_bucket: str | None = None
    # Local development and tests only: keep files in this folder instead.
    file_storage_dir: str | None = None

    # Sentry DSN for error tracking. Unset by default, which disables Sentry
    # entirely (see app/core/observability.py) - so local dev, tests and CI
    # never report anything, and a missing DSN is a supported state rather
    # than a misconfiguration.
    sentry_dsn: str | None = None

    # Tags every event so production errors are distinguishable from anything
    # reported by a developer machine that happens to have a DSN set.
    sentry_environment: str = "development"

    # Fraction of requests traced for performance monitoring, 0.0-1.0.
    # Defaults to 0 (errors only): traces consume the same quota as errors on
    # Sentry's free tier, and this app's slow path (timetable generation) is
    # already a deliberate background job rather than something a trace would
    # explain.
    sentry_traces_sample_rate: float = 0.0

    # Google Cloud OAuth 2.0 Client ID (Web application type), used to
    # verify the ID token Google's Sign-In button hands back to the
    # frontend. Must match the client ID configured in the frontend
    # (VITE_GOOGLE_CLIENT_ID) - Google's library rejects a token whose
    # audience doesn't match what we verify against. Unset by default:
    # the "Sign in with Google" button hides itself on the frontend and
    # the backend endpoint returns a clear error if this is missing.
    google_client_id: str | None = None

    # Sales outreach (app/services/outreach.py) sends from a Gmail mailbox
    # through Google's HTTPS API - Railway blocks SMTP. A "Web application"
    # OAuth client in Google Cloud, with this redirect URI added to it.
    outreach_google_client_id: str | None = None
    outreach_google_client_secret: str | None = None
    outreach_google_redirect_uri: str = "https://rivelletimetables.com/api/admin/outreach/gmail/callback"
    # Or from a Zoho Mail mailbox, through Zoho's Mail REST API: a
    # "Server-based Application" client at api-console.zoho.in (or .com for
    # accounts outside India) with this redirect URI.
    outreach_zoho_client_id: str | None = None
    outreach_zoho_client_secret: str | None = None
    outreach_zoho_accounts_url: str = "https://accounts.zoho.in"
    outreach_zoho_redirect_uri: str = "https://rivelletimetables.com/api/admin/outreach/zoho/callback"

    # Used by app/services/email_service.py to actually send invite emails
    # via Resend's HTTP API (https://resend.com). If unset, invite creation
    # silently skips sending - the invite is still created and its link is
    # still returned in the API response, so the admin can copy/send it
    # manually (same behavior as before this was wired up). Get a key at
    # resend.com/api-keys.
    resend_api_key: str | None = None
    # Resend requires "Name <email>" format. The default is Resend's shared
    # onboarding@resend.dev sender, which works out of the box with no
    # domain setup but is best for testing only - verify your own sending
    # domain in Resend and set this to something like
    # "Timetable App <notifications@yourdomain.com>" before relying on this
    # for real users (unverified-domain mail is more likely to land in spam
    # and can only send to the Resend account's own verified address).
    email_from_address: str = "Rivelle <onboarding@resend.dev>"
    # Base URL of the deployed frontend (no trailing slash), used to build
    # the invite link included in the email - e.g. "https://app.example.com".
    # Defaults to the local Vite dev server so invite emails work out of the
    # box in development; MUST be set to the real deployed frontend URL in
    # production or invite links will point at localhost.
    frontend_base_url: str = "http://localhost:5173"
    # Inbox that tickets from the in-app support button are sent to (see
    # app/routers/support.py). Not secret, so a default is fine; override
    # with SUPPORT_EMAIL if tickets should land somewhere else.
    support_email: str = "support@rivelletimetables.com"

    # How long a forgot-password link stays valid before it's rejected as
    # expired (see PasswordResetToken / app/routers/auth.py). Short on
    # purpose - this is a bearer link that could leak via a forwarded
    # email or shared inbox, so it shouldn't stay usable indefinitely.
    password_reset_expire_minutes: int = 60

    # Cashfree Payment Gateway (app/services/cashfree_service.py). Unset by
    # default: the payment endpoints return a clear 503 until both keys are
    # present, and nothing else in the app depends on them. CASHFREE_ENV is
    # "sandbox" unless explicitly set to "production" - test keys against the
    # live API (or the reverse) simply fail, but defaulting to sandbox means a
    # misconfiguration can never take real money.
    cashfree_app_id: str | None = None
    cashfree_secret_key: str | None = None
    cashfree_env: str = "sandbox"
    # Optional per-order webhook URL (must be public https), e.g.
    # https://<your-backend>/api/payments/webhook. Leave unset if the webhook
    # is configured in the Cashfree dashboard instead; either works.
    cashfree_notify_url: str | None = None
    # Price of the Pro plan in whole rupees, charged per year. Server-side on
    # purpose: the client only ever says which plan, never how much.
    pro_plan_price_inr: int = 4999
    # Plan limits (app/services/plans.py). On by default; the test suite
    # turns them off the same way it turns off rate limiting, since most
    # tests build schools far bigger than the Free plan allows. The plan
    # tests switch them back on.
    plan_limits_enabled: bool = True
    # Who can open the Rivelle admin page (rivelletimetables.com/admin): custom
    # offers, mark paid, extend free days, downgrade, all accounts. Only the
    # Valkyrie Labs account by default; PLATFORM_ADMIN_EMAILS overrides it
    # (comma-separated) if that ever needs to change.
    platform_admin_emails: str = "valkyrielabapps@gmail.com"
    # Seller details printed on invoices (app/services/billing.py).
    invoice_seller_name: str = "Arpith David Ratnaraj, trading as Rivelle"
    invoice_seller_address: str = "Chennai, Tamil Nadu, India"
    invoice_seller_email: str = "support@rivelletimetables.com"
    # Leave unset until GST-registered; when set it's printed on invoices.
    invoice_seller_gstin: str | None = None


    @field_validator(
        "anthropic_api_key",
        "sentry_dsn",
        "google_client_id",
        "outreach_google_client_id",
        "outreach_google_client_secret",
        "outreach_zoho_client_id",
        "outreach_zoho_client_secret",
        "resend_api_key",
        "cashfree_app_id",
        "cashfree_secret_key",
        "cashfree_notify_url",
        "invoice_seller_gstin",
        mode="before",
    )
    @classmethod
    def _blank_is_unset(cls, value):
        """Treat an empty env var as unset rather than as an empty string.

        .env.example ships each of these as `KEY=` so it is obvious they
        exist, which means anyone who copies it gets "" rather than None.
        Every consumer of these settings tests them for falsiness so the
        behaviour was already correct, but "" is not None, and code (and
        tests) that reasonably check `is None` would disagree with code that
        checks `if not ...` about whether the feature is configured.

        Normalising here means there is exactly one representation of
        "not configured" regardless of whether the variable is absent,
        empty, or whitespace.
        """
        if isinstance(value, str) and not value.strip():
            return None
        return value


# Signing secrets that are public - the default above and the one in
# .env.example - so tokens signed with them can be forged by anyone.
_PUBLIC_SECRETS = {"dev-only-secret-change-me", "change-me-to-a-long-random-string"}


def check_production_secrets(config: "Settings") -> None:
    """Refuse to run against a real database with a guessable JWT secret.

    With the default secret anyone could sign a login as any user, and
    nothing would look wrong - so this stops the server from starting
    instead of letting it run open. SQLite means a laptop or the test
    suite, where the default is fine.
    """
    if config.database_url.startswith("sqlite"):
        return
    if config.jwt_secret in _PUBLIC_SECRETS or len(config.jwt_secret) < 32:
        raise RuntimeError(
            "JWT_SECRET is unset, a public default, or shorter than 32 characters. Set it to a long "
            "random string (see docs/DEPLOYMENT.md) - with the current value anyone could forge a login."
        )


settings = Settings()
