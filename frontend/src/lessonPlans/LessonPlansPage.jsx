import { useState } from 'react'
import MyLessonPlans from './MyLessonPlans'
import ReviewLessonPlans from './ReviewLessonPlans'

/** The admin workspace's Lesson plans screen: review everyone's, or hand in your own. */
export default function LessonPlansPage({ schoolId, teachers, me, canReview = true }) {
  const [view, setView] = useState(canReview ? 'review' : 'mine')
  return (
    <div className="flex flex-col gap-4">
      <div>
        <h1 className="text-xl font-semibold text-slate-900">Lesson plans</h1>
        <p className="text-sm text-slate-500">Teachers hand in plans for the day or the week, written or as documents. Read them and approve, or ask for changes.</p>
      </div>
      {canReview && (
      <div className="flex gap-2" role="group" aria-label="Lesson plans view">
        {[['review', 'Review'], ['mine', 'My own plans']].map(([id, label]) => (
          <button
            key={id}
            type="button"
            aria-pressed={view === id}
            onClick={() => setView(id)}
            className={`rounded-full border px-3 py-1 text-sm ${
              view === id ? 'border-neutral-900 bg-neutral-900 text-white' : 'border-slate-300 bg-white text-slate-700 hover:border-slate-400'
            }`}
          >
            {label}
          </button>
        ))}
      </div>
      )}
      {view === 'review' && canReview
        ? <ReviewLessonPlans schoolId={schoolId} />
        : <MyLessonPlans schoolId={schoolId} teachers={teachers} me={me} />}
    </div>
  )
}
