// Background requests (preloads on hover) must never slow down what the user clicks.
//   - they carry the header X-MDM-Background: 1, so the server runs only a few at a time and drops the rest
//   - they can be cancelled (AbortController): the browser stops waiting and the server skips their remaining SQL
//   - they pause for a while when the app is slow (slow answers to clicks, or the server dropping preloads)

let ambient = null   // the options of the requests started inside inBackground()

// Run fn (which starts requests through api.call) as background work that `signal` can cancel.
export function inBackground(signal, fn) {
  const prev = ambient
  ambient = { background: true, signal }
  try { return fn() } finally { ambient = prev }
}
export const requestOptions = () => ambient

const SLOW_MS = 2000       // a click answered slower than this counts as slow
const PAUSE_MS = 20000     // how long background loading pauses
let recent = []            // durations of the last answers to clicks
let dropped = []           // times the server dropped a background request
let pausedUntil = 0

export function noteForeground(ms) {
  recent = [...recent.slice(-2), ms]
  if (recent.length === 3 && recent.filter((x) => x > SLOW_MS).length >= 2) pausedUntil = Date.now() + PAUSE_MS
}
export function noteDropped() {
  const now = Date.now()
  dropped = [...dropped.filter((t) => now - t < 10000), now]
  if (dropped.length >= 2) pausedUntil = now + PAUSE_MS / 2
}
export const backgroundAllowed = () => Date.now() >= pausedUntil
