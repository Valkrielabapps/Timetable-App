import { askSam } from '../lib/samBus'

/** A small "Ask Sam about this" link, next to an import error or warning. */
export default function AskSamButton({ question = 'What went wrong with my file, and what should I do?', label = 'Ask Sam about this', className = '' }) {
  return (
    <button
      type="button"
      onClick={() => askSam(question)}
      className={`mt-1.5 inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 ${className}`}
    >
      {label}
    </button>
  )
}
