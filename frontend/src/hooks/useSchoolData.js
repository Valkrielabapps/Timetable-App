import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api } from '../api'
import { keys } from '../queryClient'
import { pickVersions } from '../lib/versions'

/**
 * Per-resource data hooks.
 *
 * These replace App.jsx's lifted `useState` + one big `loadSchoolData`
 * fetching ten endpoints. The problem with that shape was not the initial
 * load - it was that eight mutation handlers called `loadSchoolData` again
 * afterwards, so adding one room re-fetched teachers, constraints, invites
 * and everything else, then replaced all of it.
 *
 * Here a mutation invalidates only the key it actually affected, so the
 * network cost of an edit is proportional to the edit.
 *
 * Every hook takes `schoolId` and is disabled while it is null - the app
 * renders before a school is selected, and `enabled` is what stops a burst
 * of requests for `undefined` on first paint.
 */

// ---------------------------------------------------------------------------
// Rooms
// ---------------------------------------------------------------------------

export function useRooms(schoolId) {
  return useQuery({
    queryKey: keys.rooms(schoolId),
    queryFn: () => api.listRooms(schoolId),
    enabled: schoolId != null,
  })
}

export function useRoomMutations(schoolId) {
  const queryClient = useQueryClient()
  // Invalidate rather than hand-patch the cached array: the server owns
  // ids, defaults and any normalisation, and a locally-patched list drifts
  // from what a refetch would return. The refetch is one endpoint, which is
  // the entire point of the change.
  const invalidate = () => queryClient.invalidateQueries({ queryKey: keys.rooms(schoolId) })

  const create = useMutation({
    mutationFn: (data) => api.createRoom(data),
    onSuccess: invalidate,
  })

  const remove = useMutation({
    mutationFn: (id) => api.deleteRoom(id),
    onSuccess: invalidate,
  })

  return {
    // Kept promise-returning and shaped like the old callbacks so the panels
    // don't have to change at the same time as the data layer - mutateAsync
    // rejects on failure, which is what their try/catch already expects.
    create: (data) => create.mutateAsync(data),
    delete: (id) => remove.mutateAsync(id),
  }
}

// ---------------------------------------------------------------------------
// Timetables
// ---------------------------------------------------------------------------

/**
 * Which timetables this school has, WITHOUT their entries.
 *
 * Used to find one - the newest, or the draft - which is then fetched by id
 * through useTimetable below. The response used to carry every entry of every
 * timetable ever generated: 4MB and 71 queries on a 28-section school with ten
 * generations, to read an id. That was the few-second pause on every visit to
 * the Timetable tab, and it grew with every generation.
 *
 * Now that it is a few hundred bytes, it is held far longer. Timetables appear
 * when one is generated, which this tab does itself and invalidates - the only
 * other source is another admin generating one, and showing that a few minutes
 * late costs nothing next to re-fetching on every tab switch.
 */
export function useTimetables(schoolId) {
  return useQuery({
    queryKey: keys.timetables(schoolId),
    queryFn: () => api.listTimetables(schoolId),
    enabled: schoolId != null,
    staleTime: 5 * 60_000,
  })
}

/**
 * One timetable, polled while the solver is still working on it.
 *
 * Generation runs as a background job on the server (see the module
 * docstring in backend/app/routers/timetables.py), so the row appears with
 * status="generating" and flips to "draft" or "failed" later. This replaces
 * a hand-rolled setInterval + ref + manual clear in App.jsx: the interval
 * here is derived from the data, so it starts and stops on its own and
 * cannot leak past an unmount or a school switch.
 */
export function useTimetable(timetableId) {
  const queryClient = useQueryClient()
  return useQuery({
    queryKey: keys.timetable(timetableId),
    queryFn: async () => {
      const before = queryClient.getQueryData(keys.timetable(timetableId))
      const data = await api.getTimetable(timetableId)
      // A generation just finished: it is now the school's current version,
      // so re-read the list everywhere that picks a version from it.
      if (before?.status === 'generating' && data?.status !== 'generating') {
        queryClient.invalidateQueries({ queryKey: keys.timetables(data.school_id) })
      }
      return data
    },
    enabled: timetableId != null,
    // `false` stops the polling. Returning the interval straight from the
    // status means a reload mid-generation resumes polling with no special
    // case for it - the query just sees "generating" and carries on.
    refetchInterval: (query) => (query.state.data?.status === 'generating' ? 1500 : false),
    // TimetableTab unmounts on every tab switch, so polling pauses while the
    // admin is elsewhere. A row still marked "generating" is therefore
    // untrustworthy the moment they come back and must be re-read; a
    // finished one is not, and re-fetching it would pull hundreds of entry
    // rows on every tab switch - and would also discard the entry patches
    // applied by useApplyEntryUpdates below.
    staleTime: (query) => (query.state.data?.status === 'generating' ? 0 : 30_000),
  })
}

/**
 * Fetches the school's timetable list and the version the Timetable tab will
 * show, into the cache, as soon as the school is opened - so the tab usually
 * has it before anyone clicks there, instead of two requests one after the
 * other once they do. Same keys and freshness as useTimetables/useTimetable.
 */
export async function prefetchCurrentTimetable(queryClient, schoolId) {
  if (schoolId == null) return
  try {
    const list = await queryClient.fetchQuery({
      queryKey: keys.timetables(schoolId), queryFn: () => api.listTimetables(schoolId), staleTime: 5 * 60_000,
    })
    const { shownId } = pickVersions(list)
    if (shownId != null) {
      await queryClient.prefetchQuery({
        queryKey: keys.timetable(shownId), queryFn: () => api.getTimetable(shownId), staleTime: 30_000,
      })
    }
  } catch {
    // Only a head start: the tab fetches it itself if this didn't work.
  }
}

export function useGenerateTimetable(schoolId) {
  const queryClient = useQueryClient()
  const generate = useMutation({
    // { update: true }: keep every lesson that's still right (the plan changed).
    mutationFn: (options) => (options?.update ? api.updateTimetable(schoolId) : api.generateTimetable(schoolId, options)),
    onSuccess: (created) => {
      // Seed the cache with the row the server just returned so the polling
      // query starts from it rather than waiting a round trip to discover a
      // timetable it was already handed.
      queryClient.setQueryData(keys.timetable(created.id), created)
      // Put the new row in the list straight away too. The tab shows the
      // newest id in this list; left to the refetch, it kept pointing at the
      // previous timetable for a round trip after the request returned, so
      // the old grid flashed up between the spinner and the new result.
      const { entries: _entries, ...summary } = created
      queryClient.setQueryData(keys.timetables(schoolId), (prev = []) =>
        prev.some((t) => t.id === created.id) ? prev : [...prev, summary],
      )
      queryClient.invalidateQueries({ queryKey: keys.timetables(schoolId) })
    },
  })
  return { generate: (options) => generate.mutateAsync(options), isGenerating: generate.isPending }
}

/**
 * Patch specific entries into the cached timetable after a lock/move/swap.
 *
 * Deliberately not an invalidation. PATCH and swap return exactly the rows
 * that changed, and re-fetching a school-wide timetable (hundreds of rows)
 * to reflect one lock toggle is what used to make that toggle take 5-10
 * seconds to show its new state.
 */
export function useApplyEntryUpdates(timetableId) {
  const queryClient = useQueryClient()
  return ({ entries = [], violations, removed_ids: removedIds = [] }) => {
    queryClient.setQueryData(keys.timetable(timetableId), (prev) => {
      if (!prev) return prev
      return {
        ...prev,
        entries: [
          ...prev.entries
            .filter((e) => !removedIds.includes(e.id))
            .map((e) => entries.find((u) => u.id === e.id) ?? e),
          ...entries.filter((u) => !prev.entries.some((e) => e.id === u.id)),
        ],
        // Recomputed server-side with every edit and patched in alongside the
        // rows. Left out, the warning band would go stale the moment a slot
        // moved - which is exactly when it has something to say.
        violations: violations ?? prev.violations,
      }
    })
  }
}

export function useElectiveBlocks(schoolId) {
  return useQuery({
    queryKey: keys.electiveBlocks(schoolId),
    queryFn: () => api.listElectiveBlocks(schoolId),
    enabled: schoolId != null,
  })
}

export function useElectiveBlockMutations(schoolId) {
  const queryClient = useQueryClient()
  // Invalidated, not patched: the server validates the whole set of options
  // against the section's other subjects and blocks, and the row it settles on
  // is the one to show.
  const invalidate = () =>
    queryClient.invalidateQueries({ queryKey: keys.electiveBlocks(schoolId) })

  const create = useMutation({
    mutationFn: (data) => api.createElectiveBlock(data),
    onSuccess: invalidate,
  })
  const update = useMutation({
    mutationFn: ({ id, data }) => api.updateElectiveBlock(id, data),
    onSuccess: invalidate,
  })
  const remove = useMutation({
    mutationFn: (id) => api.deleteElectiveBlock(id),
    onSuccess: invalidate,
  })

  return {
    create: (data) => create.mutateAsync(data),
    update: (id, data) => update.mutateAsync({ id, data }),
    delete: (id) => remove.mutateAsync(id),
    // Deleting a subject removes it from every block (and a block left empty),
    // and deleting a teacher clears them as an option's preferred teacher -
    // both server-side, so the cached blocks have to be re-read afterwards.
    invalidate,
  }
}

// ---------------------------------------------------------------------------
// Frozen sections
// ---------------------------------------------------------------------------

/**
 * Which sections are frozen, and which of those no longer match what they
 * were frozen with. Always re-read when the Timetable tab opens: a plan
 * edited on another page is what makes a frozen section out of date, and the
 * warning is only useful if it is current.
 */
/** Open, rename or delete a timetable version; the list is re-read after each. */
export function useVersionActions(schoolId) {
  const queryClient = useQueryClient()
  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: keys.timetables(schoolId) })
    // Frozen status names the version each section is kept from.
    queryClient.invalidateQueries({ queryKey: ['frozenStatus', schoolId] })
    queryClient.invalidateQueries({ queryKey: ['subjectFreezes', schoolId] })
  }
  const open = useMutation({ mutationFn: (id) => api.makeTimetableCurrent(id), onSuccess: refresh })
  const rename = useMutation({ mutationFn: ({ id, name }) => api.renameTimetable(id, name), onSuccess: refresh })
  const remove = useMutation({ mutationFn: (id) => api.deleteTimetable(id), onSuccess: refresh })
  return {
    open: (id) => open.mutateAsync(id),
    rename: (id, name) => rename.mutateAsync({ id, name }),
    remove: (id) => remove.mutateAsync(id),
  }
}

/** The setup check above Generate - see components/SetupCheckPanel.jsx. */
export function useSetupCheck(schoolId) {
  return useQuery({
    queryKey: ['setupCheck', schoolId],
    queryFn: () => api.setupCheck(schoolId),
    enabled: schoolId != null,
    staleTime: 0,
  })
}

export function useFrozenStatus(schoolId, timetableId) {
  return useQuery({
    queryKey: keys.frozenStatus(schoolId, timetableId),
    queryFn: () => api.getFrozenStatus(schoolId),
    enabled: schoolId != null,
    staleTime: 0,
  })
}

/** Freeze or unfreeze sections; the response is every section's new status. */
// Freezing shows at once and the server is told afterwards, one request at a
// time and in order, so quick clicks can't overtake each other. Only the last
// answer is applied: an earlier one doesn't know about the clicks after it.
export function useSetFrozen(schoolId, timetableId) {
  const queryClient = useQueryClient()
  const key = keys.frozenStatus(schoolId, timetableId)
  const mutationKey = ['setFrozen', schoolId]
  const mutation = useMutation({
    mutationKey,
    scope: { id: `freeze-${schoolId}` },
    mutationFn: ({ ids, frozen }) => api.setFrozen(schoolId, ids, frozen),
    onMutate: ({ ids, frozen }) => {
      queryClient.cancelQueries({ queryKey: key })
      const before = new Map((queryClient.getQueryData(key) ?? []).map((row) => [row.class_group_id, row]))
      queryClient.setQueryData(key, (rows = []) => {
        const known = new Set(rows.map((row) => row.class_group_id))
        const mark = (row) => (frozen
          ? { ...row, frozen: true, stale_reason: null }
          : { ...row, frozen: false, frozen_at: null, frozen_from: null, frozen_from_timetable_id: null, stale_reason: null })
        return [
          ...rows.map((row) => (ids.includes(row.class_group_id) ? mark(row) : row)),
          ...ids.filter((id) => !known.has(id)).map((id) => mark({ class_group_id: id })),
        ]
      })
      return { before }
    },
    onError: (_err, { ids }, context) => {
      queryClient.setQueryData(key, (rows = []) => rows
        .map((row) => (ids.includes(row.class_group_id) ? context?.before.get(row.class_group_id) : row))
        .filter(Boolean))
    },
    onSuccess: (statuses) => {
      if (queryClient.isMutating({ mutationKey }) <= 1) queryClient.setQueryData(key, statuses)
    },
  })
  return { setFrozen: (ids, frozen) => mutation.mutateAsync({ ids, frozen }) }
}

// ---------------------------------------------------------------------------
// Frozen subjects
// ---------------------------------------------------------------------------

/**
 * Every frozen subject - where, from which version, and whether it still
 * matches the plan. Re-read with the timetable, like frozen sections.
 */
export function useSubjectFreezes(schoolId, timetableId) {
  return useQuery({
    queryKey: keys.subjectFreezes(schoolId, timetableId),
    queryFn: () => api.listSubjectFreezes(schoolId),
    enabled: schoolId != null,
    staleTime: 0,
  })
}

/** Freeze or unfreeze a subject. The timetable is re-read too: which of its
 * lessons are frozen - and so can't be dragged or locked - has changed. */
export function useSubjectFreezeActions(schoolId, timetableId) {
  const queryClient = useQueryClient()
  const key = keys.subjectFreezes(schoolId, timetableId)
  const mutationKey = ['subjectFreeze', schoolId]
  const scope = { id: `subject-freeze-${schoolId}` }
  // The list, and the frozen marks on the lessons that follow from it. The marks
  // are worked out here rather than by reading the whole timetable again, which
  // took seconds and could overwrite an edit made in the meantime.
  const show = (statuses) => {
    queryClient.setQueryData(key, statuses)
    queryClient.setQueryData(keys.timetable(timetableId), (prev) => (
      prev ? { ...prev, entries: markSubjectFrozen(prev.entries, statuses) } : prev
    ))
  }
  const hooks = (optimistic) => ({
    mutationKey,
    scope,
    onMutate: (variables) => {
      queryClient.cancelQueries({ queryKey: key })
      const before = queryClient.getQueryData(key) ?? []
      show(optimistic(before, variables))
      return { before }
    },
    onError: (_err, _variables, context) => {
      if (context) show(context.before)
    },
    onSuccess: (statuses) => {
      if (queryClient.isMutating({ mutationKey }) <= 1) show(statuses)
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['lessons', schoolId] }),
  })
  const freeze = useMutation({
    mutationFn: ({ body }) => api.freezeSubject(schoolId, body),
    ...hooks((rows, { body, shown }) => [...rows, {
      id: nextPendingFreezeId--, subject_id: body.subject_id, scope: body.scope, grades: body.grades, block_mode: body.block_mode,
      subject: shown?.subject ?? '', scope_label: shown?.scopeLabel ?? '', class_group_ids: shown?.sectionIds ?? [],
      section_count: shown?.sectionIds?.length ?? 0, in_blocks: false, frozen_from: null, stale_reasons: [], notes: [], pending: true,
    }]),
  })
  const unfreeze = useMutation({
    mutationFn: (id) => api.unfreezeSubject(schoolId, id),
    ...hooks((rows, id) => rows.filter((f) => f.id !== id)),
  })
  return {
    // `shown` says how to show it until the server answers.
    freeze: (body, shown) => freeze.mutateAsync({ body, shown }),
    unfreeze: (id) => unfreeze.mutateAsync(id),
  }
}

let nextPendingFreezeId = -1

/** Which lessons these subject freezes keep. Lessons that don't change keep
 *  their identity, so only the grids they're in redraw. */
export function markSubjectFrozen(entries, freezes) {
  const subjects = new Set()
  const blocks = new Set()
  for (const f of freezes) {
    const sections = new Set(f.class_group_ids)
    for (const id of sections) subjects.add(`${id}:${f.subject_id}`)
    if (f.block_mode !== 'block') continue
    for (const e of entries) {
      if (e.elective_block_id != null && e.subject_id === f.subject_id && sections.has(e.class_group_id)) {
        blocks.add(`${e.class_group_id}:${e.elective_block_id}`)
      }
    }
  }
  return entries.map((e) => {
    const frozen = subjects.has(`${e.class_group_id}:${e.subject_id}`)
      || (e.elective_block_id != null && blocks.has(`${e.class_group_id}:${e.elective_block_id}`))
    return !!e.subject_frozen === frozen ? e : { ...e, subject_frozen: frozen }
  })
}


/**
 * What the plan now says that the shown timetable doesn't (backend
 * app/services/adjust.py), for the "the plan has changed" bar.
 */
export function usePlanChanges(schoolId, timetable, enabled = true) {
  return useQuery({
    queryKey: ['timetable-changes', schoolId, timetable?.id, timetable?.status],
    queryFn: () => api.timetableChanges(schoolId),
    enabled: enabled && schoolId != null && timetable?.status === 'draft',
  })
}

/** Everything fetched again - after a change made outside the cache (replacing a teacher). */
export function useRefreshAll() {
  const queryClient = useQueryClient()
  return () => queryClient.invalidateQueries()
}
