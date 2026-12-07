import { useState } from 'react'

/**
 * What one typed rule was understood to mean, shown before anything is saved.
 *
 * This is the only thing standing between a misread sentence and a wrong
 * timetable, which is worth being explicit about because it looks like a
 * politeness.
 *
 * Rules used to be matched against nine fixed types, and anything outside them
 * was saved as unenforced text - so a misreading announced itself by visibly
 * doing nothing. Rules are now expressed in a general representation that can
 * say far more, and the price is that almost any sentence yields a *valid*
 * rule. A misreading no longer fails; it schedules something nobody asked for,
 * faithfully, with nothing anywhere to show it. Reading against real rules,
 * about a third of the ones that parsed cleanly meant something other than
 * what was typed - and nearly every one of those was obvious on sight:
 *
 *     typed:  PE shouldn't be on two days in a row
 *     read:   PE periods and PE periods are never back to back
 *
 * Nobody confirms that. Which is the point: the person who wrote the sentence
 * is the only one who can tell, and they can only tell if they are shown it.
 *
 * So the sentence is the loudest thing here, the buttons are deliberately not
 * weighted towards accepting, and nothing is pre-confirmed.
 *
 * When something is asked, the answer is given here - a choice to click, a
 * suggested name, or a few typed words - and read together with the sentence
 * (onAnswer). The admin never retypes the whole rule to give one detail.
 * Everything on this panel is written for someone reading quickly, perhaps in
 * a second language: short sentences, common words, the school's own names.
 */
export default function ConstraintInterpretation({
  typed,
  interpretation,
  answered,
  saving,
  onConfirm,
  onReword,
  onCancel,
  onAddAll,
  onAnswer,
}) {
  const { understood, sentence, unknown_names: unknownNames = [], suggestions = {} } = interpretation
  const blocked = unknownNames.length > 0

  if (!understood) {
    return (
      <NotUnderstood typed={typed} interpretation={interpretation} answered={answered} onReword={onReword}
        onCancel={onCancel} onAddAll={onAddAll} onAnswer={onAnswer} saving={saving} />
    )
  }

  return (
    <div data-testid="rule-interpretation" className="flex flex-col gap-3 rounded-md border border-slate-300 bg-slate-50 p-4">
      <Typed typed={typed} answered={answered} tone="slate" />

      <div className="flex flex-col gap-1">
        <p className="text-xs uppercase tracking-wide text-slate-500">
          This is the rule we will apply
        </p>
        {/* Larger and darker than the input above it. Whatever else is on this
            panel, the sentence is the thing that has to be read. */}
        <p className="text-base font-medium leading-snug text-slate-900">{sentence}</p>
        <p className="text-xs text-slate-500">Check it carefully. Nothing is saved until you say yes.</p>
      </div>

      {blocked && (
        <div className="flex flex-col gap-2 rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900">
          {/* Caught here rather than at generation time, where it would be a
              warning on a timetable that has already been built. */}
          {unknownNames.map((name) => (
            <UnknownName key={name} name={name} matches={suggestions[name] || []} saving={saving}
              onPick={(match) => onAnswer?.(`Who is “${name}”?`, `By “${name}” I mean ${match}.`)} />
          ))}
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          data-testid="rule-confirm"
          disabled={saving || blocked}
          onClick={onConfirm}
          className="rounded-md bg-neutral-900 px-3.5 py-1.5 text-sm font-medium text-white hover:bg-neutral-700 disabled:opacity-50"
        >
          {saving ? 'Saving…' : "Yes, that's right"}
        </button>
        {/* Same visual weight as each other, and neither of them styled as the
            lesser option: "no" has to be as easy as "yes" or the check stops
            being a check. */}
        <button
          type="button"
          disabled={saving}
          onClick={onReword}
          className="rounded-md border border-slate-300 px-3.5 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
        >
          No, let me reword it
        </button>
        <button
          type="button"
          disabled={saving}
          onClick={onCancel}
          className="text-sm text-slate-500 underline underline-offset-2 hover:text-slate-700 disabled:opacity-50"
        >
          Cancel
        </button>
      </div>
    </div>
  )
}

function Typed({ typed, answered, tone }) {
  const label = tone === 'amber' ? 'text-amber-800' : 'text-slate-500'
  const text = tone === 'amber' ? 'text-amber-900' : 'text-slate-600'
  return (
    <div className="flex flex-col gap-1">
      <p className={`text-xs uppercase tracking-wide ${label}`}>You typed</p>
      <p className={`text-sm ${text}`}>{typed}</p>
      {answered && <p className={`text-sm ${text}`}>Your answer: {answered}</p>}
    </div>
  )
}

/** A name in the rule the school doesn't have, with the ones it may mean. */
function UnknownName({ name, matches, saving, onPick }) {
  return (
    <div data-testid="unknown-name" className="flex flex-col gap-1.5">
      <p>
        “{name}” isn&apos;t in your school&apos;s data, so this rule can&apos;t be saved yet.
        {matches.length === 0 && ' Add it on the Data tab, or reword the rule with a name you already have.'}
      </p>
      {matches.length > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          <span>Did you mean:</span>
          {matches.map((match) => (
            <button key={match} type="button" disabled={saving} onClick={() => onPick(match)}
              className="rounded-md border border-amber-400 bg-white px-2.5 py-1 text-sm font-medium text-amber-900 hover:bg-amber-100 disabled:opacity-50">
              {match}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

/**
 * The parser declining, rather than guessing.
 *
 * Worth showing as prominently as a successful reading. A rule it refuses to
 * guess at is a rule that would otherwise have been wrong, so this is the
 * system working - but only if the admin is told what to do about it. So a
 * question comes with its answers: the readings to pick from, the names it
 * may mean, or a box for a few words. A rule the timetable can't apply is
 * said so plainly, with nothing asked, since no answer could change that.
 */
function NotUnderstood({ typed, interpretation, answered, onReword, onCancel, onAddAll, onAnswer, saving }) {
  const {
    reason, explanation, question, readings = [], unknown_names: unknownNames = [], suggestions = {},
    can_answer: canAnswer,
  } = interpretation
  const [answer, setAnswer] = useState('')
  const several = reason === 'several'
  const choices = several ? [] : readings
  const matches = unknownNames.flatMap((name) => (suggestions[name] || []).map((match) => ({ name, match })))

  function send(text) {
    const said = text.trim()
    if (said && onAnswer) onAnswer(question || '', said)
  }

  return (
    <div data-testid="rule-interpretation" className="flex flex-col gap-3 rounded-md border border-amber-300 bg-amber-50 p-4">
      <Typed typed={typed} answered={answered} tone="amber" />

      <div className="flex flex-col gap-1.5">
        <p className="text-sm font-medium text-amber-900">{HEADINGS[reason] ?? HEADINGS.ambiguous}</p>
        {explanation && <p className="text-sm text-amber-900">{explanation}</p>}
        {NEXT_STEP[reason] && <p className="text-sm text-amber-900">{NEXT_STEP[reason]}</p>}
        {several && readings.length > 0 && (
          <ul className="ml-4 list-disc text-sm text-amber-900">
            {readings.map((reading) => (
              <li key={reading}>{reading}</li>
            ))}
          </ul>
        )}
        {question && <p className="text-sm font-medium text-amber-900">{question}</p>}

        {(choices.length > 0 || matches.length > 0) && (
          <div className="flex flex-col items-start gap-1.5" data-testid="rule-choices">
            {choices.map((reading) => (
              <button key={reading} type="button" disabled={saving} onClick={() => send(reading)}
                className="rounded-md border border-amber-400 bg-white px-3 py-1.5 text-left text-sm text-amber-900 hover:bg-amber-100 disabled:opacity-50">
                {reading}
              </button>
            ))}
            {matches.map(({ name, match }) => (
              <button key={`${name}:${match}`} type="button" disabled={saving}
                onClick={() => send(`By “${name}” I mean ${match}.`)}
                className="rounded-md border border-amber-400 bg-white px-3 py-1.5 text-left text-sm text-amber-900 hover:bg-amber-100 disabled:opacity-50">
                Yes, {match}
              </button>
            ))}
          </div>
        )}

        {canAnswer && question && onAnswer && (
          <form
            className="flex items-center gap-2"
            onSubmit={(e) => {
              e.preventDefault()
              send(answer)
            }}
          >
            <input
              data-testid="rule-answer"
              value={answer}
              onChange={(e) => setAnswer(e.target.value)}
              placeholder={choices.length || matches.length ? 'Or type your answer' : 'Type your answer'}
              className="min-w-0 flex-1 rounded-md border border-amber-300 bg-white px-2.5 py-1.5 text-sm focus:outline-none"
            />
            <button type="submit" disabled={saving || !answer.trim()}
              className="rounded-md bg-neutral-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-neutral-700 disabled:opacity-50">
              {saving ? 'Reading…' : 'Answer'}
            </button>
          </form>
        )}
      </div>

      <div className="flex items-center gap-2">
        {several && onAddAll && (
          <button
            type="button"
            onClick={onAddAll}
            disabled={saving}
            className="rounded-md bg-neutral-900 px-3.5 py-1.5 text-sm font-medium text-white hover:bg-neutral-700 disabled:opacity-50"
          >
            {saving ? 'Adding…' : `Add all ${readings.length}`}
          </button>
        )}
        <button
          type="button"
          onClick={onReword}
          className={several || choices.length || canAnswer
            ? 'rounded-md border border-amber-300 bg-white px-3.5 py-1.5 text-sm font-medium text-amber-900 hover:bg-amber-100'
            : 'rounded-md bg-neutral-900 px-3.5 py-1.5 text-sm font-medium text-white hover:bg-neutral-700'}
        >
          Reword it
        </button>
        <button
          type="button"
          onClick={onCancel}
          className="text-sm text-amber-800 underline underline-offset-2 hover:text-amber-950"
        >
          Cancel
        </button>
      </div>
    </div>
  )
}

// Said in the admin's terms, not the parser's. "not_supported" in particular
// is not their fault and shouldn't read like it is - the rule is fine, the app
// can't do it yet - and "parser_failed" is ours.
export const HEADINGS = {
  several: 'Your message has more than one rule',
  ambiguous: 'This rule can mean more than one thing',
  too_vague: 'We need one more detail',
  unknown_reference: "We don't know one of the names",
  not_a_rule: "This doesn't look like a timetable rule",
  contradictory: 'This rule contradicts itself',
  not_supported: "Rivelle can't apply this kind of rule yet",
  parser_failed: 'Something went wrong on our side',
}

// What happens now, for the outcomes where nothing can be asked.
export const NEXT_STEP = {
  not_supported: 'Nothing was saved, and your timetable will not change. You can add the parts Rivelle can apply as separate rules.',
  not_a_rule: 'Nothing was saved. Rules say when lessons can or can’t happen, or how many a teacher or class gets.',
  contradictory: 'Nothing was saved. Reword it so it asks for one thing.',
}
