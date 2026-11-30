// What went wrong, in words someone can act on.
export function friendlyError(err) {
  if (err?.timeout) {
    return 'This took too long, maybe because the internet is slow right now. Try again, or do it yourself in the app.'
  }
  if (err instanceof TypeError || /failed to fetch|network/i.test(err?.message || '')) {
    return 'Couldn’t reach Rivelle. Check your internet connection, then try again.'
  }
  if (err?.status === 429) {
    return 'You’ve asked Sam a lot in a short time. Please wait a few minutes and try again. You can keep working in the app meanwhile.'
  }
  const text = (err?.message || '').replace(/^\d{3}\s+/, '').trim()
  if (err?.status === 402 && text) return text
  if (!text || /^\d{3}$/.test(text)) {
    return 'Sam couldn’t answer just now. Try again in a minute, or do it yourself in the app.'
  }
  return text
}
