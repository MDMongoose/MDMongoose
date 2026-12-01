// In-browser cache of everything the UI has loaded; cached views show at once and refresh in the background.
import { backgroundAllowed, inBackground } from './background.js'

const store = new Map()      // key -> { data, at }
const inflight = new Map()   // key -> Promise
const MAX = 12000
let queue = []
let running = 0
const PREFETCH_PARALLEL = 2

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b)

// Background loads in flight (hover preloads): cancelled when no longer needed, unless a click joined them.
const bg = new Map()   // key -> { ctl, keep, hover, at }
let dialogKey = null   // the one dialog preload that may run

// A click (or an opening dialog) uses a background load in flight: it must finish, never be cancelled.
export function promote(...keys) { for (const k of keys) { const b = bg.get(k); if (b) b.keep = true } }

function startBackground(keys, start, hover = false) {
  const ctl = new AbortController()
  const entry = { ctl, keep: false, hover, at: Date.now() }
  for (const k of keys) bg.set(k, entry)
  return Promise.resolve(inBackground(ctl.signal, start))
    .finally(() => { for (const k of keys) if (bg.get(k) === entry) bg.delete(k) })
}

function cancel(entry) {
  if (!entry || entry.keep) return
  entry.ctl.abort()
  for (const [k, b] of bg) if (b === entry) bg.delete(k)
}

// The oldest running hover preload gives way to a newer hover (the user moved on).
function makeRoomForHover() {
  const hovers = [...new Set([...bg.values()].filter((b) => b.hover && !b.keep))].sort((a, b) => a.at - b.at)
  while (hovers.length >= PREFETCH_PARALLEL) cancel(hovers.shift())
}

export const isFresh = (key, ms) => { const e = store.get(key); return !!e && Date.now() - e.at < ms }
export const isLoading = (key) => inflight.has(key)

function put(key, data) {
  store.delete(key)
  store.set(key, { data, at: Date.now() })
  if (store.size > MAX) store.delete(store.keys().next().value)
}

export function peek(key) { return store.get(key)?.data }

export function load(key, fetcher) {
  if (inflight.has(key)) { promote(key); return inflight.get(key) }
  const p = fetcher().then((d) => { put(key, d); return d }).finally(() => inflight.delete(key))
  inflight.set(key, p)
  return p
}

export function swr(key, fetcher, onFresh, onError) {
  const cached = peek(key)
  const wasRunning = inflight.has(key)
  let p = load(key, fetcher)
  if (wasRunning) p = p.catch(() => load(key, fetcher))
  p.then((d) => { if (cached === undefined || !same(cached, d)) onFresh(d) })
    .catch((e) => { if (cached === undefined && onError) onError(e) })
  return cached
}

// One request that fills two keys (the hierarchy and the property page of a node: /api/open). A key already
// loading keeps its own request.
export function loadPair(keyA, keyB, fetchBoth, pick = (r) => [r.tree, r.node]) {
  promote(keyA, keyB)
  if (inflight.has(keyA) && inflight.has(keyB)) return Promise.all([inflight.get(keyA), inflight.get(keyB)])
  const both = fetchBoth()
  const one = (key, i) => {
    if (inflight.has(key)) return inflight.get(key)
    const p = both.then((r) => { const d = pick(r)[i]; put(key, d); return d })
      .finally(() => { if (inflight.get(key) === p) inflight.delete(key) })
    p.catch(() => {})
    inflight.set(key, p)
    return p
  }
  return Promise.all([one(keyA, 0), one(keyB, 1)])
}

// a pair load in the background (hover): queued like prefetch, at most PREFETCH_PARALLEL at a time
export function prefetchPair(keyA, keyB, fetchBoth) {
  if ((store.has(keyA) && store.has(keyB)) || inflight.has(keyA) || inflight.has(keyB) || queue.some((q) => q.key === keyA)) return
  if (!backgroundAllowed()) return
  makeRoomForHover()
  queue.unshift({ key: keyA, hover: true, run: () => startBackground([keyA, keyB], () => loadPairQuiet(keyA, keyB, fetchBoth), true) })
  queue = queue.slice(0, 20)
  pump()
}

function loadPairQuiet(keyA, keyB, fetchBoth) {   // like loadPair, without promoting (it is the background load)
  const both = fetchBoth()
  const one = (key, i) => {
    if (inflight.has(key)) return inflight.get(key)
    const p = both.then((r) => { const d = [r.tree, r.node][i]; put(key, d); return d })
      .finally(() => { if (inflight.get(key) === p) inflight.delete(key) })
    p.catch(() => {})
    inflight.set(key, p)
    return p
  }
  return Promise.all([one(keyA, 0), one(keyB, 1)])
}

// The data of a dialog, loaded while the pointer rests on its action button. One at a time: a newer one
// cancels the older (unless the dialog already opened and uses it). Skipped while the app is slow.
export function preloadDialog(key, fetcher) {
  if (dialogKey && dialogKey !== key) cancel(bg.get(dialogKey))
  dialogKey = key
  if (isFresh(key, 30000) || inflight.has(key) || !backgroundAllowed()) return
  startBackground([key], () => loadQuiet(key, fetcher)).catch(() => {})
}
export function cancelDialogPreload(key) {
  if (key && dialogKey === key) { cancel(bg.get(key)); dialogKey = null }
}

function loadQuiet(key, fetcher) {   // load without promoting
  if (inflight.has(key)) return inflight.get(key)
  const p = fetcher().then((d) => { put(key, d); return d }).finally(() => inflight.delete(key))
  inflight.set(key, p)
  return p
}

export function prefetch(key, fetcher) {
  if (store.has(key) || inflight.has(key) || queue.some((q) => q.key === key)) return
  if (!backgroundAllowed()) return
  queue.unshift({ key, fetcher })
  queue = queue.slice(0, 20)
  pump()
}

function pump() {
  while (running < PREFETCH_PARALLEL && queue.length) {
    const { key, fetcher, run } = queue.shift()
    if (inflight.has(key) || (!run && store.has(key))) continue
    running++
    ;(run ? run() : startBackground([key], () => loadQuiet(key, fetcher))).catch(() => {}).finally(() => { running--; pump() })
  }
}

export function preloadMany(keys, fetchAll, keyOf) {
  const want = keys.filter((k) => !store.has(k) && !inflight.has(k))
  if (!want.length || !backgroundAllowed()) return
  const all = inBackground(undefined, () => fetchAll(want)).then((res) => { for (const [id, data] of Object.entries(res || {})) put(keyOf(id), data); return res })
  for (const k of want) {
    const p = all.then(() => { if (!store.has(k)) throw new Error('not preloaded'); return store.get(k).data })
      .finally(() => { if (inflight.get(k) === p) inflight.delete(k) })
    p.catch(() => {})
    inflight.set(k, p)
  }
}

export function clearCache() { store.clear(); queue = [] }
// Refresh: forget the cached entries whose key starts with `prefix` (they load again when shown); replace one
export function dropPrefix(prefix) { for (const k of [...store.keys()]) if (k.startsWith(prefix)) store.delete(k) }
export function replace(key, data) { put(key, data) }

// After a change: the dialogs' cached data is dropped (it may show what was just changed); the hierarchy and
// property pages stay and refresh when shown (they always revalidate).
export function dropDialogData() { for (const k of [...store.keys()]) if (k.startsWith('dlg:')) store.delete(k) }

export function seed(key, data) { if (!store.has(key)) put(key, data) }
