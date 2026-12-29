/**
 * Thin wrapper around fetch() for the backend API.
 *
 * All calls go through the `/api` prefix, which vite.config.js proxies to
 * the FastAPI backend during local dev. Every function returns parsed JSON
 * and throws an Error with a readable message on non-2xx responses, so
 * components can just try/catch or let it bubble to a state.error field.
 *
 * Auth: the JWT from login/signup is kept in localStorage (this is a real
 * standalone app, not a sandboxed artifact, so persisting it across page
 * reloads is expected) and attached to every request automatically.
 */

const TOKEN_KEY = "timetable_auth_token";

export function getToken() {
  try {
    return localStorage.getItem(TOKEN_KEY);
  } catch {
    return null; // no storage (blocked, or the build-time prerender)
  }
}

export function setToken(token) {
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
}

/**
 * Turn a failed response into an Error worth showing a user.
 *
 * Shared by every call below, which previously each had their own copy of
 * this block. Beyond the duplication, that meant a 429 surfaced as the raw
 * `429 "Too many requests..."` - status code and JSON quotes included - in
 * whatever toast the caller rendered.
 *
 * 429 is singled out because it is the one failure the user can actually do
 * something about: wait. Retry-After (set by backend/app/core/rate_limit.py)
 * says how long, so say so rather than making them guess.
 */
async function toError(res) {
  let detail = res.statusText;
  try {
    const body = await res.json();
    if (body.detail) {
      // FastAPI's validation errors are a list; each carries a sentence
      // ("Value error, Use at least 8 characters...") worth showing as is.
      detail = typeof body.detail === "string"
        ? body.detail
        : Array.isArray(body.detail) && body.detail.every((d) => typeof d?.msg === "string")
          ? body.detail.map((d) => d.msg.replace(/^Value error, /, "")).join(" ")
          : JSON.stringify(body.detail);
    }
  } catch {
    // response wasn't JSON; fall back to statusText
  }

  // 402 = a plan limit (backend app/services/plans.py). The message is
  // written for the admin ("The Free plan includes up to 5 sections..."), so
  // it's shown without the status code, and UpgradePrompt is told so it can
  // offer the upgrade wherever in the app the limit was hit.
  if (res.status === 402) {
    const error = new Error(detail);
    error.status = 402;
    error.planLimit = true;
    if (typeof window !== "undefined") {
      window.dispatchEvent(new CustomEvent("timetablz:plan-limit", { detail: { message: detail } }));
    }
    return error;
  }

  if (res.status === 429) {
    const seconds = parseInt(res.headers.get("Retry-After") || "", 10);
    const wait = Number.isFinite(seconds)
      ? seconds < 60
        ? ` Try again in ${seconds} seconds.`
        : ` Try again in ${Math.ceil(seconds / 60)} minutes.`
      : "";
    const error = new Error(`${detail}${wait}`);
    error.status = 429;
    error.retryAfter = Number.isFinite(seconds) ? seconds : null;
    return error;
  }

  // 502/504: the server took too long to reply, or restarted, and the
  // connection was cut on the way (Vercel's proxy or Railway's). The work may
  // still have finished on the server, so the message says to check first.
  if ([502, 503, 504].includes(res.status) && !(detail && detail !== res.statusText)) {
    const error = new Error("The server took too long to reply. It may still have finished, so check before trying again.");
    error.status = res.status;
    error.timedOut = true;
    return error;
  }

  const error = new Error(`${res.status} ${detail}`);
  error.status = res.status;
  return error;
}

async function request(path, options = {}) {
  const token = getToken();
  const headers = { "Content-Type": "application/json", ...options.headers };
  if (token) headers.Authorization = `Bearer ${token}`;

  const res = await fetch(`/api${path}`, { ...options, headers });

  if (!res.ok) throw await toError(res);
  if (res.status === 204) return null;
  return res.json();
}

// Separate from request() because a plain <a href> download can't attach
// an Authorization header - and every /api endpoint now requires one,
// including exports (see app/core/access.py's require_school_access
// rollout across every router). Fetches the file with auth, then
// triggers a save exactly like a normal link would have, via a temporary
// blob URL and a synthetic click.
async function downloadFile(path, filename) {
  const token = getToken();
  const headers = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  const res = await fetch(`/api${path}`, { headers });
  if (!res.ok) throw await toError(res);
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  // The server's name for the file when it gives one ("timetable_Primary.pdf").
  const given = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") || "");
  a.download = given ? given[1] : filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

// Separate from request() because bulk-import posts multipart/form-data
// (a file, not JSON) - must NOT set a Content-Type header (the browser
// sets its own with the multipart boundary) or the upload gets mangled.
async function uploadFile(path, schoolId, file, extra = {}) {
  const token = getToken();
  const headers = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  const body = new FormData();
  body.append("school_id", schoolId);
  body.append("file", file);
  for (const [k, v] of Object.entries(extra)) if (v) body.append(k, v);

  const res = await fetch(`/api${path}`, { method: "POST", headers, body });
  if (!res.ok) throw await toError(res);
  return res.json();
}

// Setup extraction's upload endpoint takes only a file - no school_id
// form field, since the school is already in the URL path - so it can't
// reuse uploadFile() above, which always appends school_id to the body.
async function uploadFileOnly(path, file) {
  const token = getToken();
  const headers = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  const body = new FormData();
  body.append("file", file);

  const res = await fetch(`/api${path}`, { method: "POST", headers, body });
  if (!res.ok) throw await toError(res);
  return res.json();
}

function summaryQuery(date, category) {
  const q = new URLSearchParams({ date });
  if (category) q.set("category", category);
  return q.toString();
}

const get = (path) => request(path);
const post = (path, body) => request(path, { method: "POST", body: JSON.stringify(body) });
const put = (path, body) => request(path, { method: "PUT", body: JSON.stringify(body) });
const patch = (path, body) => request(path, { method: "PATCH", body: JSON.stringify(body) });
const del = (path) => request(path, { method: "DELETE" });

export const api = {
  // Auth
  signup: (data) => post("/auth/signup", data),
  login: (data) => post("/auth/login", data),
  // `credential` is the ID token Google's Sign-In button hands back via
  // its callback - see components/AuthPage.jsx and
  // backend/app/routers/auth.py's /auth/google endpoint, which verifies
  // it server-side rather than trusting it as-is.
  loginWithGoogle: (credential) => post("/auth/google", { credential }),
  me: () => get("/auth/me"),
  // Records that the signed-in person accepted this version of the Terms of
  // Service and Privacy Policy - see backend/app/core/terms.py.
  acceptTerms: (version) => post("/auth/accept-terms", { version }),
  updateMe: (data) => patch("/auth/me", data),
  forgotPassword: (email) => post("/auth/forgot-password", { email }),
  resetPassword: (token, newPassword) => post("/auth/reset-password", { token, new_password: newPassword }),

  // Schools
  listSchools: () => get("/schools"),
  createSchool: (data) => post("/schools", data),
  updateSchoolGradeOrder: (schoolId, gradeOrder) =>
    put(`/schools/${schoolId}/grade-order`, { grade_order: gradeOrder }),
  // Shorter school days for some grades (Grades 1 and 2 home after period 6).
  updateGradeDayLimits: (schoolId, limits) => put(`/schools/${schoolId}/grade-day-limits`, { limits }),
  updateFixedPeriods: (schoolId, rules) => put(`/schools/${schoolId}/fixed-periods`, { rules }),
  // Problems that will stop a timetable, found without running the solver.
  setupCheck: (schoolId) => get(`/schools/${schoolId}/setup-check`),
  clearSchoolData: (schoolId, confirm) => post(`/schools/${schoolId}/clear-data`, { confirm }),
  // "Send to Rivelle support": the school's setup, with what they were
  // looking at, saved for the Rivelle admin page.
  sendToSupport: (schoolId, message, context = {}) =>
    post(`/schools/${schoolId}/support-snapshot`, { message, context }),
  updateStandardRules: (schoolId, rules) => put(`/schools/${schoolId}/standard-rules`, rules),
  updateSchoolInstitutionType: (schoolId, institutionType) =>
    put(`/schools/${schoolId}/institution-type`, { institution_type: institutionType }),
  updateSchoolName: (schoolId, name) => put(`/schools/${schoolId}/name`, { name }),
  updateSchoolProfile: (schoolId, profile) => put(`/schools/${schoolId}/profile`, profile),

  // Support ticket from the floating help button - emailed to the
  // support inbox (backend/app/routers/support.py).
  createSupportTicket: (data) => post("/support/tickets", data),
  // Sam, the in-app helper (backend app/routers/sam.py).
  askSam: (schoolId, data) => post(`/schools/${schoolId}/sam`, data),
  samNext: (schoolId) => get(`/schools/${schoolId}/sam/next`),
  samConfirm: (schoolId, token) => post(`/schools/${schoolId}/sam/actions/confirm`, { token }),
  samUndo: (schoolId, token) => post(`/schools/${schoolId}/sam/actions/undo`, { token }),
  samNotes: (schoolId) => get(`/schools/${schoolId}/sam/notes`),
  samFeedback: (schoolId, data) => post(`/schools/${schoolId}/sam/feedback`, data),
  samHistory: (schoolId) => get(`/schools/${schoolId}/sam/history`),
  samCapabilities: (schoolId) => get(`/schools/${schoolId}/sam/capabilities`),
  samForgetNote: (schoolId, noteId) => del(`/schools/${schoolId}/sam/notes/${noteId}`),
  // Cashfree checkout (backend app/routers/payments.py). The server picks
  // the amount; the client only says which school and plan.
  createPaymentOrder: (data) => post("/payments/create-order", data),
  getPaymentOrder: (orderId) => get(`/payments/orders/${encodeURIComponent(orderId)}`),
  // Plans (backend app/services/plans.py is the source of truth).
  getPlans: () => get("/plans"),
  getEntitlements: (schoolId) => get(`/schools/${schoolId}/entitlements`),
  getInvoices: (schoolId) => get(`/schools/${schoolId}/invoices`),
  downloadInvoice: (invoice) => downloadFile(`/invoices/${invoice.id}/pdf`, `${invoice.number}.pdf`),
  // Rivelle staff only (backend app/routers/admin.py).
  admin: {
    schools: (q) => get(`/admin/schools${q ? `?q=${encodeURIComponent(q)}` : ''}`),
    createOffer: (schoolId, data) => post(`/admin/schools/${schoolId}/offers`, data),
    cancelOffer: (offerId) => del(`/admin/offers/${offerId}`),
    markPaid: (schoolId, data) => post(`/admin/schools/${schoolId}/mark-paid`, data),
    extendFree: (schoolId, days) => post(`/admin/schools/${schoolId}/extend-free`, { days }),
    downgrade: (schoolId) => post(`/admin/schools/${schoolId}/downgrade`, {}),
    invoices: () => get('/admin/invoices'),
    stats: () => get('/admin/stats'),
    accounts: (q) => get(`/admin/accounts${q ? `?q=${encodeURIComponent(q)}` : ''}`),
    account: (id) => get(`/admin/accounts/${id}`),
    // Deletes for good (backend app/services/erase.py). `confirm` is the
    // account's email / the school's name, typed out.
    deleteAccount: (id, confirm, deleteSchools = false) =>
      request(`/admin/accounts/${id}`, { method: 'DELETE', body: JSON.stringify({ confirm, delete_schools: deleteSchools }) }),
    schoolData: (id) => get(`/admin/schools/${id}/data`),
    downloadSchoolData: (school) =>
      downloadFile(`/admin/schools/${school.id}/data`, `${school.name.replace(/[^A-Za-z0-9]+/g, '-')}-data.json`),
    deleteSchool: (id, confirm) => request(`/admin/schools/${id}`, { method: 'DELETE', body: JSON.stringify({ confirm }) }),
    ruleEvents: (params = {}) => {
      const qs = new URLSearchParams(Object.entries(params).filter(([, v]) => v)).toString()
      return get(`/admin/rule-events${qs ? `?${qs}` : ''}`)
    },
    triageRuleEvent: (id, triage) => request(`/admin/rule-events/${id}`, { method: 'PATCH', body: JSON.stringify({ triage }) }),
    // Where schools get stuck (backend app/services/problem_log.py).
    sam: (days = 30) => get(`/admin/sam?days=${days}`),
    problems: (params = {}) => {
      const qs = new URLSearchParams(Object.entries(params).filter(([, v]) => v)).toString()
      return get(`/admin/problems${qs ? `?${qs}` : ''}`)
    },
    updateProblem: (id, data) => request(`/admin/problems/${id}`, { method: 'PATCH', body: JSON.stringify(data) }),
    downloadProblemSnapshot: (p) => downloadFile(`/admin/problems/${p.id}/snapshot`, `problem-${p.id}-school-${p.school_id}.json`),
    // Sales outreach (backend app/routers/outreach.py).
    outreach: {
      overview: () => get('/admin/outreach/overview'),
      schools: (params = {}) => {
        const qs = new URLSearchParams(
          Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== ''),
        ).toString()
        return get(`/admin/outreach/schools${qs ? `?${qs}` : ''}`)
      },
      addSchool: (data) => post('/admin/outreach/schools', data),
      editSchool: (id, data) => request(`/admin/outreach/schools/${id}`, { method: 'PATCH', body: JSON.stringify(data) }),
      deleteSchool: (id) => del(`/admin/outreach/schools/${id}`),
      importWorkbook: (file) => uploadFileOnly('/admin/outreach/import', file),
      findContacts: (schoolIds) => post('/admin/outreach/find-contacts', { school_ids: schoolIds }),
      job: () => get('/admin/outreach/job'),
      draft: (schoolIds) => post('/admin/outreach/drafts', { school_ids: schoolIds }),
      messages: (params = {}) => {
        const qs = new URLSearchParams(Object.entries(params).filter(([, v]) => v)).toString()
        return get(`/admin/outreach/messages${qs ? `?${qs}` : ''}`)
      },
      editMessage: (id, data) => request(`/admin/outreach/messages/${id}`, { method: 'PATCH', body: JSON.stringify(data) }),
      approve: (schoolIds) => post('/admin/outreach/approve', { school_ids: schoolIds }),
      cancel: (schoolIds) => post('/admin/outreach/cancel', { school_ids: schoolIds }),
      settings: () => get('/admin/outreach/settings'),
      saveSettings: (data) => request('/admin/outreach/settings', { method: 'PUT', body: JSON.stringify(data) }),
      connectGmail: () => get('/admin/outreach/gmail/connect'),
      connectZoho: () => get('/admin/outreach/zoho/connect'),
      disconnectGmail: () => post('/admin/outreach/gmail/disconnect', {}),
      sendTest: () => post('/admin/outreach/send-test', {}),
      checkReplies: () => post('/admin/outreach/check-replies', {}),
    },
  },

  // Subjects
  listSubjects: (schoolId) => get(`/subjects?school_id=${schoolId}`),
  createSubject: (data) => post("/subjects", data),
  updateSubject: (id, data) => put(`/subjects/${id}`, data),
  deleteSubject: (id) => del(`/subjects/${id}`),

  // Rooms
  listRooms: (schoolId) => get(`/rooms?school_id=${schoolId}`),
  createRoom: (data) => post("/rooms", data),
  deleteRoom: (id) => del(`/rooms/${id}`),

  // Periods
  listPeriods: (schoolId) => get(`/periods?school_id=${schoolId}`),
  createPeriod: (data) => post("/periods", data),
  updatePeriod: (id, data) => put(`/periods/${id}`, data),
  deletePeriod: (id) => del(`/periods/${id}`),
  // The week described once - periods a day, breaks, class teacher and zero
  // periods - instead of period by period. Saving makes the periods and
  // returns a report of anything that had to change with them. See
  // backend/app/services/timetable_structure.py.
  getTimetableStructure: (schoolId) => get(`/schools/${schoolId}/timetable-structure`),
  saveTimetableStructure: (schoolId, structure) =>
    put(`/schools/${schoolId}/timetable-structure`, structure),

  // Teachers
  listTeachers: (schoolId) => get(`/teachers?school_id=${schoolId}`),
  createTeacher: (data) => post("/teachers", data),
  updateTeacher: (id, data) => put(`/teachers/${id}`, data),
  deleteTeacher: (id) => del(`/teachers/${id}`),

  // Class groups (sections, grouped by `grade` for the sidebar tree)
  listClassGroups: (schoolId) => get(`/class-groups?school_id=${schoolId}`),
  createClassGroup: (data) => post("/class-groups", data),
  updateClassGroup: (id, data) => put(`/class-groups/${id}`, data),
  // Frozen sections keep their timetable through later generations - see
  // backend/app/services/freezing.py. Both return every section's status.
  getFrozenStatus: (schoolId) => get(`/class-groups/frozen-status?school_id=${schoolId}`),
  setFrozen: (schoolId, classGroupIds, frozen) =>
    post("/class-groups/freeze", { school_id: schoolId, class_group_ids: classGroupIds, frozen }),
  // Frozen subjects: one subject's lessons kept in place in the sections
  // chosen - see backend/app/services/subject_freezing.py.
  listSubjectFreezes: (schoolId) => get(`/subject-freezes?school_id=${schoolId}`),
  // body: { subject_id, scope: "school" | "grades" | "sections", grades?, class_group_ids?, block_mode }
  freezeSubject: (schoolId, body) => post("/subject-freezes", { school_id: schoolId, ...body }),
  unfreezeSubject: (schoolId, freezeId) => del(`/subject-freezes/${freezeId}?school_id=${schoolId}`),
  deleteClassGroup: (id) => del(`/class-groups/${id}`),

  // Subject requirements (nested under class groups)
  listRequirements: (classGroupId) => get(`/class-groups/${classGroupId}/requirements`),
  listAllRequirements: (schoolId) => get(`/class-groups/requirements?school_id=${schoolId}`),
  createRequirement: (classGroupId, data) =>
    post(`/class-groups/${classGroupId}/requirements`, data),
  // One request for "Copy N subjects to M sections" (was N x M in parallel).
  copyRequirements: (classGroupId, data) =>
    post(`/class-groups/${classGroupId}/requirements/copy`, data),
  updateRequirement: (id, data) => put(`/class-groups/requirements/${id}`, data),
  deleteRequirement: (id) => del(`/class-groups/requirements/${id}`),

  // Constraints
  listConstraints: (schoolId) => get(`/constraints?school_id=${schoolId}`),
  parseConstraint: (schoolId, text) => post("/constraints/parse", { school_id: schoolId, text }),
  // Batch counterpart to parseConstraint - `text` can contain several
  // rules at once (one per line works best); returns one parse-response
  // per distinct rule found. See backend/app/routers/constraints.py's
  // POST /batch docstring for how it splits multi-rule text with and
  // without an LLM available.
  parseConstraintsBatch: (schoolId, text) => post("/constraints/batch", { school_id: schoolId, text }),
  // Read one rule and say what it was understood to mean, WITHOUT saving it.
  // The two halves of entering a rule are deliberately separate calls: the
  // general rule representation can express far more than the old fixed types,
  // and the price of that is that a misreading no longer announces itself by
  // failing to parse - it produces a valid rule that quietly schedules
  // something nobody asked for. The sentence this returns is what the admin
  // checks before anything is written.
  // `clarification` ({ question, answer }) is the admin's answer to the one
  // question asked about this sentence - read together with it, so the rule
  // is never retyped to give a single missing detail.
  interpretConstraint: (schoolId, text, clarification) =>
    post("/constraints/interpret", clarification
      ? { school_id: schoolId, text, clarification }
      : { school_id: schoolId, text }),
  // Save a rule the admin has just been shown and accepted. Takes the rule
  // back rather than the text, so what gets stored is what they read - a
  // re-parse could return something different, and then the sentence they
  // agreed to would not be the rule in the database.
  confirmConstraint: (schoolId, rule, sourceText) =>
    post("/constraints/confirm", { school_id: schoolId, rule, source_text: sourceText }),
  // Tells the Rivelle team a reading was turned down (Cancel / Reword it),
  // so misreadings can be found and fixed. Changes nothing for the school.
  reportRuleFeedback: (schoolId, text, action, shown) =>
    post("/constraints/feedback", { school_id: schoolId, text, action, shown: shown || null }),
  // Re-parses new text into an EXISTING constraint (same id) instead of
  // creating a new one - used by the Edit affordance on a constraint card.
  reparseConstraint: (id, text) => put(`/constraints/${id}/reparse`, { text }),
  // Direct field edit - used for the scope picker (parameters.class_group_ids)
  // without re-typing/re-parsing the whole rule.
  updateConstraint: (id, data) => put(`/constraints/${id}`, data),
  deleteConstraint: (id) => del(`/constraints/${id}`),
  // Several at once, in one request - Select mode on the Constraints tab.
  deleteConstraints: (schoolId, ids) => post(`/constraints/delete-many`, { school_id: schoolId, ids }),

  // Timetables - generation runs as a background job (see
  // backend/app/routers/timetables.py). generateTimetable() kicks the job
  // off and returns immediately with status="generating"; getTimetable()
  // polls for the job's current state (TimetableTab.jsx polls this on an
  // interval until status is no longer "generating").
  // keepPlaced fills the gaps around what's on the current version.
  generateTimetable: (schoolId, { keepPlaced = false } = {}) =>
    post(`/timetables/generate?school_id=${schoolId}${keepPlaced ? '&keep_placed=true' : ''}`),
  // Small changes without rebuilding (backend app/services/adjust.py): what
  // the plan says that the timetable doesn't; a new version keeping every
  // lesson still right; one teacher in another's place.
  timetableChanges: (schoolId) => get(`/timetable-updates/changes?school_id=${schoolId}`),
  updateTimetable: (schoolId) => post(`/timetable-updates/update?school_id=${schoolId}`),
  replaceTeacher: (data) => post('/timetable-updates/replace-teacher', data),
  // A new, empty version to build by hand.
  startBlankTimetable: (schoolId) => post(`/timetables/blank?school_id=${schoolId}`),
  // The lessons the school's plan asks for, and who can take each.
  // See backend/app/services/lesson_placing.py.
  listLessons: (schoolId) => get(`/timetables/lessons?school_id=${schoolId}`),
  // What a teacher's lessons would break in each period, ahead of a drag.
  forecast: (timetableId, teacherId) => post(`/timetables/${timetableId}/forecast`, { teacher_id: teacherId }),
  placeLesson: (timetableId, data) => post(`/timetables/${timetableId}/place-lesson`, data),
  removeSlot: (timetableId, classGroupId, periodId) =>
    post(`/timetables/${timetableId}/remove-slot`, { class_group_id: classGroupId, period_id: periodId }),
  // Undoing a removal: the same lessons back in their places.
  restoreSlot: (timetableId, entries) =>
    post(`/timetables/${timetableId}/restore-slot`, {
      entries: entries.map((e) => ({
        class_group_id: e.class_group_id,
        subject_id: e.subject_id,
        teacher_id: e.teacher_id,
        assistant_teacher_id: e.assistant_teacher_id ?? null,
        room_id: e.room_id ?? null,
        period_id: e.period_id,
        locked: !!e.locked,
        lab_batch: e.lab_batch ?? null,
        elective_block_id: e.elective_block_id ?? null,
        elective_option_id: e.elective_option_id ?? null,
      })),
    }),
  getTimetable: (id) => get(`/timetables/${id}`),
  // Summaries only - no entries. Callers use this to find a timetable (the
  // newest, or the draft) and then fetch that one with getTimetable. See
  // TimetableSummaryOut in backend/app/schemas/timetable.py for why it stopped
  // carrying entries.
  listTimetables: (schoolId) => get(`/timetables?school_id=${schoolId}`),
  // Versions: open one (it becomes the one the school works from), rename it,
  // or delete it. See backend app/services/versions.py.
  makeTimetableCurrent: (id) => post(`/timetables/${id}/make-current`, {}),
  renameTimetable: (id, name) => patch(`/timetables/${id}`, { name }),
  deleteTimetable: (id) => del(`/timetables/${id}`),
  // Manual editing of one already-generated slot - lock/unlock it (kept in
  // place on the next regenerate) and/or drag it to a free period.
  // See PATCH /api/timetables/entries/{id} in backend/app/routers/timetables.py.
  updateTimetableEntry: (entryId, data) => patch(`/timetables/entries/${entryId}`, data),
  // Dragging a slot onto another *filled* slot swaps them (moving just one
  // would look like a double-booking until the other moves out of the
  // way too) - see POST .../entries/{id}/swap-with/{id} in the same router.
  swapTimetableEntries: (entryId, otherEntryId) =>
    post(`/timetables/entries/${entryId}/swap-with/${otherEntryId}`),
  // Move everything in one section's period to another, swapping with
  // whatever is already there. The drag unit is the slot, not the entry: an
  // elective block has one entry per option and a split lab one per batch,
  // and moving one of them alone would tear the block apart. All-or-nothing
  // on the server. See move_slot in backend/app/routers/timetables.py.
  // While a slot is dragged: every period it could go to, ok / warn / blocked
  // with the reason. See move_targets in backend/app/routers/timetables.py.
  // Keep a timetable made with compromises as it is (the notice goes away).
  acceptCompromise: (timetableId) => post(`/timetables/${timetableId}/accept-compromise`, {}),
  moveTargets: (timetableId, classGroupId, fromPeriodId) =>
    post(`/timetables/${timetableId}/move-targets`, {
      class_group_id: classGroupId,
      from_period_id: fromPeriodId,
    }),
  // A blocked move: ways to make room for it by moving what's in the way
  // first. See suggest_move / move_chain in backend/app/routers/timetables.py.
  suggestMove: (timetableId, classGroupId, fromPeriodId, toPeriodId) =>
    post(`/timetables/${timetableId}/suggest-move`, {
      class_group_id: classGroupId,
      from_period_id: fromPeriodId,
      to_period_id: toPeriodId,
    }),
  moveChain: (timetableId, steps) =>
    post(`/timetables/${timetableId}/move-chain`, {
      steps: steps.map((s) => ({
        class_group_id: s.class_group_id,
        from_period_id: s.from_period_id,
        to_period_id: s.to_period_id,
      })),
    }),
  moveSlot: (timetableId, classGroupId, fromPeriodId, toPeriodId) =>
    post(`/timetables/${timetableId}/move-slot`, {
      class_group_id: classGroupId,
      from_period_id: fromPeriodId,
      to_period_id: toPeriodId,
    }),
  // Lock or unlock a whole slot - a block is locked as a unit.
  lockSlot: (timetableId, classGroupId, periodId, locked) =>
    post(`/timetables/${timetableId}/lock-slot`, {
      class_group_id: classGroupId,
      period_id: periodId,
      locked,
    }),
  // Conversational editing - plain-English text resolved server-side
  // (via Claude, grounded against this timetable's actual entries and
  // the school's actual periods) into a lock/move/swap, applied through
  // the same conflict-checked logic as the two calls above. No non-LLM
  // fallback for this one - see backend/app/services/edit_command_parser.py's
  // docstring for why; a 503 here means "not configured", not a bug.
  editTimetableByCommand: (timetableId, text) => post(`/timetables/${timetableId}/edit-command`, { text }),
  // Triggers a browser download of the exported file - see downloadFile
  // above for why this can't just be a plain <a href> anymore.
  // `{ watermark: false }` leaves the Rivelle name off (paid plans only;
  // a Free school gets a 402, which opens the upgrade prompt).
  // Part of the school only: `sections` and `teachers` (ids), `categories`
  // ("primary", "middle"...: their classes and the teachers who teach them),
  // `parts` ("classes" or "teachers" only). Nothing given: the whole school.
  downloadTimetableExport: (id, format, { watermark = true, sections, teachers, categories, parts } = {}) => {
    const q = new URLSearchParams({ format });
    if (!watermark) q.set("branding", "false");
    if (sections?.length) q.set("sections", sections.join(","));
    if (teachers?.length) q.set("teachers", teachers.join(","));
    if (categories?.length) q.set("categories", categories.join(","));
    if (parts) q.set("parts", parts);
    return downloadFile(`/timetables/${id}/export?${q}`, `timetable_${id}.${format}`);
  },
  // One timetable per combination of elective choices, for one section - what
  // each student actually attends.
  downloadStudentTimetables: (id, format, classGroupId, sectionLabel, { watermark = true } = {}) =>
    downloadFile(
      `/timetables/${id}/export?format=${format}&class_group_id=${classGroupId}&student_combinations=true${watermark ? "" : "&branding=false"}`,
      `student_timetables_${sectionLabel.replace(/[^A-Za-z0-9]+/g, "_").replace(/^_+|_+$/g, "") || "section"}.${format}`,
    ),

  // Elective blocks: subjects one section studies at the same time, each
  // student taking one. Options are sent as a whole set, because every way a
  // block goes wrong is about overlap - see backend/app/routers/elective_blocks.py.
  listElectiveBlocks: (schoolId) => get(`/elective-blocks?school_id=${schoolId}`),
  createElectiveBlock: (data) => post("/elective-blocks", data),
  updateElectiveBlock: (id, data) => put(`/elective-blocks/${id}`, data),
  deleteElectiveBlock: (id) => del(`/elective-blocks/${id}`),

  // Bulk import - upload a CSV/.xlsx of subjects, rooms, teachers, or
  // class groups instead of adding them one at a time. See
  // backend/app/services/bulk_import.py and the /bulk-import routes on
  // each resource's router. `resource` is one of "subjects", "rooms",
  // "teachers", "class-groups" (matches the router prefix).
  bulkImport: (resource, schoolId, file) => uploadFile(`/${resource}/bulk-import`, schoolId, file),
  bulkImportTemplateUrl: (resource) => `/api/${resource}/bulk-import/template`,
  // A school's own sheet (subjects, teachers): read and shown first, saved
  // only when the school clicks Import. See app/services/smart_import.py.
  bulkImportPreview: (resource, schoolId, file) => uploadFile(`/${resource}/bulk-import/preview`, schoolId, file),
  bulkImportCommit: (resource, schoolId, rows, remember = []) =>
    post(`/${resource}/bulk-import/commit`, { school_id: schoolId, rows, remember }),
  shortForms: (schoolId) => get(`/schools/${schoolId}/short-forms`),
  addShortForm: (schoolId, body) => post(`/schools/${schoolId}/short-forms`, body),
  deleteShortForm: (schoolId, id) => del(`/schools/${schoolId}/short-forms/${id}`),
  // Every section's weekly plan from the allotment sheet (backend
  // app/services/class_plan.py): read and asked about first, then saved.
  // staffFile (optional): the staff list, so short names are matched to full ones.
  classPlanPreview: (schoolId, file, staffFile) =>
    uploadFile('/class-plan/preview', schoolId, file, { staff_file: staffFile }),
  classPlanCommit: (schoolId, plan, answers, fileName) =>
    post('/class-plan/commit', { school_id: schoolId, plan, answers, ...(fileName ? { file_name: fileName.slice(0, 200) } : {}) }),
  // What the school has set up already, and the import it can still undo.
  classPlanStatus: (schoolId) => get(`/class-plan/status?school_id=${schoolId}`),
  classPlanUndo: (schoolId, importId) => post('/class-plan/undo', { school_id: schoolId, import_id: importId }),

  // Setup-from-document extraction - upload an arbitrary spreadsheet
  // (not in bulk-import's expected column format) and let Claude propose
  // teachers/subjects/class groups from it. extractSetup() is read-only
  // (nothing created yet); commitSetupExtraction() actually creates the
  // admin-reviewed subset. See backend/app/services/setup_extractor.py
  // and app/routers/setup_extraction.py.
  extractSetup: (schoolId, file) => uploadFileOnly(`/schools/${schoolId}/setup-extraction`, file),
  commitSetupExtraction: (schoolId, payload) => post(`/schools/${schoolId}/setup-extraction/commit`, payload),

  // Members & invites - see backend/app/core/access.py for the role model
  // (admin/viewer, owner is always an implicit admin) and
  // backend/app/routers/schools.py + invites.py for these endpoints.
  listMembers: (schoolId) => get(`/schools/${schoolId}/members`),
  updateMemberRole: (schoolId, userId, role) => patch(`/schools/${schoolId}/members/${userId}`, { role }),
  removeMember: (schoolId, userId) => del(`/schools/${schoolId}/members/${userId}`),
  listInvites: (schoolId) => get(`/schools/${schoolId}/invites`),
  createInvite: (schoolId, email, role) => post(`/schools/${schoolId}/invites`, { email, role }),
  revokeInvite: (schoolId, inviteId) => del(`/schools/${schoolId}/invites/${inviteId}`),
  // Public - no auth required, since whoever clicked the invite link
  // likely isn't logged in yet.
  previewInvite: (token) => get(`/invites/${token}`),
  acceptInvite: (token, data) => post(`/invites/${token}/accept`, data),

  // Lesson plans: written or uploaded by a teacher, approved by an admin
  // (backend app/routers/lesson_plans.py). A teacher gets only their own.
  listLessonPlans: (schoolId, { status, teacherId, mine } = {}) => {
    const q = new URLSearchParams();
    if (status) q.set("status", status);
    if (teacherId) q.set("teacher_id", teacherId);
    if (mine) q.set("mine", "true");
    const qs = q.toString();
    return get(`/schools/${schoolId}/lesson-plans${qs ? `?${qs}` : ""}`);
  },
  createLessonPlan: (schoolId, data) => post(`/schools/${schoolId}/lesson-plans`, data),
  updateLessonPlan: (schoolId, planId, data) => patch(`/schools/${schoolId}/lesson-plans/${planId}`, data),
  deleteLessonPlan: (schoolId, planId) => del(`/schools/${schoolId}/lesson-plans/${planId}`),
  uploadLessonPlanFile: (schoolId, planId, file) =>
    uploadFileOnly(`/schools/${schoolId}/lesson-plans/${planId}/files`, file),
  deleteLessonPlanFile: (schoolId, planId, fileId) =>
    del(`/schools/${schoolId}/lesson-plans/${planId}/files/${fileId}`),
  downloadLessonPlanFile: (schoolId, planId, file) =>
    downloadFile(`/schools/${schoolId}/lesson-plans/${planId}/files/${file.id}`, file.filename),
  reviewLessonPlan: (schoolId, planId, decision, comment) =>
    post(`/schools/${schoolId}/lesson-plans/${planId}/review`, { decision, comment: comment || null }),

  // Substitutions
  listSubstitutionLogs: (schoolId) => get(`/schools/${schoolId}/substitutions`),
  saveSubstitutionLog: (schoolId, data) => post(`/schools/${schoolId}/substitutions`, data),
  // Email each covering teacher their cover with calendar invites
  // (backend app/services/substitution_notify.py).
  notifySubstitutions: (schoolId, data) => post(`/schools/${schoolId}/substitutions/notify`, data),
  // One date's cover - for a part of the school ("primary", ...) or, with no
  // category, the whole school.
  getSubstitutionSummary: (schoolId, date, category) =>
    get(`/schools/${schoolId}/substitutions/summary?${summaryQuery(date, category)}`),
  downloadSubstitutionSummaryPdf: (schoolId, date, category) =>
    downloadFile(
      `/schools/${schoolId}/substitutions/summary.pdf?${summaryQuery(date, category)}`,
      `substitutions-${date}-${category || "whole-school"}.pdf`,
    ),
  // Which part of the school each grade belongs to (Settings).
  getGradeCategories: (schoolId) => get(`/schools/${schoolId}/grade-categories`),
  saveGradeCategories: (schoolId, categories) => put(`/schools/${schoolId}/grade-categories`, { categories }),
};
