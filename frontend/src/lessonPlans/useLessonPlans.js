import { useCallback, useEffect, useState } from 'react'
import { api } from '../api'

/** A school's lesson plans (a teacher's own, or everyone's for an admin), reloadable. */
export function useLessonPlans(schoolId, options = {}) {
  const { mine = false } = options
  const [plans, setPlans] = useState(null)
  const [error, setError] = useState(null)

  const reload = useCallback(async () => {
    if (!schoolId) return
    setError(null)
    try {
      setPlans(await api.listLessonPlans(schoolId, { mine }))
    } catch (e) {
      setError(e.message)
    }
  }, [schoolId, mine])

  useEffect(() => {
    reload()
  }, [reload])

  return { plans, error, reload }
}
