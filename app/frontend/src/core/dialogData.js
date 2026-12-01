import { useCallback, useEffect, useRef, useState } from 'react'
import { isFresh, load, peek, promote } from './cache.js'

// The data a dialog opens with, through the shared cache (key 'dlg:...'):
//   - a preload on hover (preloadDialog) is used, and not cancelled once the dialog uses it;
//   - a dialog opened again shows its last data at once and refreshes it quietly;
//   - onFresh(data, cached) decides whether newer data replaces what is shown (an edited form keeps the edits).
const FRESH_MS = 30000

export function useDialogData(key, fetcher, onFresh) {
  const [data, setData] = useState(() => (key ? peek(key) : undefined))
  const [err, setErr] = useState(null)
  const fresh = useRef(onFresh)
  fresh.current = onFresh
  const fetch = useRef(fetcher)
  fetch.current = fetcher
  const shown = useRef(data)

  const apply = useCallback((d) => {
    const before = shown.current
    if (before !== undefined && JSON.stringify(before) === JSON.stringify(d)) return
    if (fresh.current && before !== undefined && fresh.current(d, before) === false) return
    shown.current = d
    setData(d)
  }, [])

  const reload = useCallback(() => (key ? load(key, () => fetch.current()).then((d) => { apply(d); return d }) : Promise.resolve()), [key, apply])

  useEffect(() => {
    if (!key) return
    let live = true
    const cached = peek(key)
    shown.current = cached
    setData(cached)
    setErr(null)
    promote(key)
    if (cached !== undefined && isFresh(key, FRESH_MS)) return   // a preload or a moment ago: nothing to refresh
    load(key, () => fetch.current())
      .then((d) => { if (live) apply(d) })
      .catch((e) => { if (live && shown.current === undefined) setErr(e.message) })
    return () => { live = false }
  }, [key])  // eslint-disable-line react-hooks/exhaustive-deps

  return [data, err, reload]
}
