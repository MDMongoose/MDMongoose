import { useEffect, useRef, useState } from 'react'
import { ICON_NAMES, Icon } from '../../components/icons.jsx'
import { useDialogData } from '../../core/dialogData.js'
import { Dialog, Field, RunStatus, useBusy, useRun } from '../../components/Dialogs.jsx'
import { configureLoadApi } from './api.js'
import { Select } from '../../components/Select.jsx'
import { HELP } from '../../core/docs.js'

// Configure Load: the source table of a Table node, its key, name, column mapping, load mode, schedule
// and delete behaviour, with a preview.

export const loadConfigKey = (uid) => `dlg:load-config:${uid}`

const PLAIN = /^[A-Za-z_][A-Za-z0-9_]*$/
// Mapping 1:1 — an empty row gets the column of exactly the same name, if the source has one
export const fill11 = (rows, cols) => rows.map((m) => (m.expression || !cols.includes(m.property) ? m
  : { ...m, expression: PLAIN.test(m.property) ? m.property : `\`${m.property.replaceAll('`', '``')}\`` }))

export default function LoadDialog({ node, actions, onClose, onSaved }) {
  // the settings first (preloaded on hover); what the source holds follows in one request
  const [d, dErr] = useDialogData(loadConfigKey(node.uid), () => configureLoadApi.loadConfig(node.uid))
  const [c, setC] = useState(null)
  const base = useRef(null)   // the settings as loaded: newer ones replace them only while nothing was edited
  useEffect(() => {
    if (!d) return
    setC((x) => (x && x.uid === d.uid && JSON.stringify(x) !== JSON.stringify(base.current) ? x : d))
    base.current = d
  }, [d])
  const srcKey = c ? `dlg:load-source:${node.uid}:${c.catalog}|${c.schema}|${c.table}` : null
  const [srcGot] = useDialogData(srcKey, () => configureLoadApi.loadSource(node.uid, c.catalog, c.schema, c.table))
  const lastSrc = useRef(null)
  if (srcGot) lastSrc.current = srcGot
  const src = srcGot || lastSrc.current || { catalogs: [], schemas: [], tables: [], columns: [], cdf: undefined }
  const cat = src
  const cols = c?.table ? src.columns : []
  const cdf = c?.table ? (srcGot ? srcGot.cdf : undefined) : undefined
  const [pv, setPv] = useState(null)
  const [busy, err, run, setErr] = useBusy()
  useEffect(() => { if (dErr) setErr(dErr) }, [dErr])  // eslint-disable-line react-hooks/exhaustive-deps
  const loadAction = actions.find((a) => a.ui === 'load_children')
  const loader = useRun(node, loadAction || { uid: '' })
  if (!c) return <Dialog title="Configure Load" help={HELP.configure_load} onClose={onClose} busy={!err}><div className="dbody">{err ? <div className="error">{err}</div> : <div className="empty">Loading…</div>}</div></Dialog>

  const set = (p) => setC({ ...c, ...p })
  const mapping = c.mapping
  const setMap = (i, p) => set({ mapping: mapping.map((m, j) => (j === i ? { ...m, ...p } : m)) })
  const keyCols = [...new Set([...c.keys, ...cols])]
  const toggleKey = (x) => set({ keys: c.keys.includes(x) ? c.keys.filter((k) => k !== x) : [...c.keys, x] })
  const chooseType = (uid) => {
    const rt = c.record_types.find((t) => t.uid === uid)
    set({ record_type: rt || null, mapping: (rt?.props || []).map((p) => ({ property: p, expression: '' })) })
  }
  const editable = c.can_edit
  const save = (thenLoad) => run(async () => {
    const r = await configureLoadApi.saveLoadConfig(node.uid, { ...c, expected: c.modified_at })
    if (thenLoad && loadAction) { await loader.start(); return }
    onSaved(`Load configuration saved — pipeline dataset ${r.dataset} is updated on the next load`)
  })
  return (
    <Dialog title="Configure Load" help={HELP.configure_load} labelledBy="dpt" onClose={onClose} busy={busy} busyLabel="Working…"
      sub={<>Table <strong style={{ color: 'var(--ink)' }}>{c.name}</strong> <span className="mono">{c.uid}</span> under {c.path} (types: {c.types.join(' + ')}). Action of NodeType Table · <span className="mono">dataset {c.dataset}</span>. {c.record_type
        ? <>Children are loaded as <strong style={{ color: 'var(--ink)' }}>Record + {c.record_type.name}</strong> nodes (origin: loaded).</>
        : <>No Record Type is chosen: <strong style={{ color: 'var(--ink)' }}>nothing is loaded</strong>.</>}</>}
      footer={<>
        <button className="btn" disabled={!c.table} onClick={() => run(async () => setPv(await configureLoadApi.loadPreview(node.uid, c)))}>Preview 10 rows</button>
        <div className="r"><button className="btn" onClick={onClose}>{loader.mine ? 'Close' : 'Cancel'}</button>
          {loadAction && <button className="btn" disabled={!editable || busy || loader.running || cdf === false} onClick={() => save(true)}><Icon name="bolt" size={13} />Save &amp; load now</button>}
          <button className="btn pri" disabled={!editable || busy || cdf === false} onClick={() => save(false)}>Save &amp; update pipeline</button></div>
      </>}>
      <div className="dbody" style={{ gap: 18 }}>
        <div className="stack" style={{ gap: 10 }}>
          <div className="row" style={{ justifyContent: 'space-between' }}>
            <h2 className="sec">1 · Source</h2>
            {c.table && !srcGot && <span className="faint" role="status" style={{ fontSize: 12 }}><span className="spin sm" aria-hidden="true" /> checking the source…</span>}
            {c.table && cdf === true && <span className="cdf on" title="delta.enableChangeDataFeed = true">✓ Change data feed on</span>}
            {c.table && cdf === false && <span className="cdf off" title="The load reads the table's change data feed">Change data feed off</span>}
          </div>
          <div className="note blue" style={{ fontSize: 12 }}>The source must be a Delta table with change data feed enabled — usually in <span className="mono">mdm_staging</span>, loaded there by an upstream process. Only its changes are read on each load.</div>
          {c.table && cdf === false && <div className="error" style={{ fontSize: 12 }}>Enable it first: <span className="mono">ALTER TABLE {c.catalog}.{c.schema}.{c.table} SET TBLPROPERTIES (delta.enableChangeDataFeed = true)</span></div>}
          <div className="grid3">
            <Field label="Catalog" htmlFor="cat"><Select id="cat" className="in" value={c.catalog} onChange={(e) => set({ catalog: e.target.value, schema: '', table: '' })}>
              {[c.catalog, ...cat.catalogs.filter((x) => x !== c.catalog)].filter(Boolean).map((x) => <option key={x}>{x}</option>)}{!c.catalog && <option value="">—</option>}</Select></Field>
            <Field label="Schema" htmlFor="sch"><Select id="sch" className="in" value={c.schema} onChange={(e) => set({ schema: e.target.value, table: '' })}>
              <option value="">—</option>{[...new Set([c.schema, ...cat.schemas])].filter(Boolean).map((x) => <option key={x}>{x}</option>)}</Select></Field>
            <Field label="Table" htmlFor="tbl"><Select id="tbl" className="in" value={c.table} onChange={(e) => set({ table: e.target.value })}>
              <option value="">—</option>{[...new Set([c.table, ...cat.tables])].filter(Boolean).map((x) => <option key={x}>{x}</option>)}</Select></Field>
            <Field label="Key columns → source key" hint="click the columns that identify a source row; the numbers give their order in the key" style={{ gridColumn: '1 / -1' }}>
              <div className="row" style={{ gap: 6 }} role="group" aria-label="Key columns">
                {keyCols.map((x) => {
                  const i = c.keys.indexOf(x)
                  return <button key={x} type="button" className={`chip pick ${i >= 0 ? 'on' : ''}`} aria-pressed={i >= 0} onClick={() => toggleKey(x)}>
                    {i >= 0 && <span className="num">{i + 1}</span>}<span className="mono">{x}</span></button>
                })}
                {!keyCols.length && <span className="faint" style={{ fontSize: 12.5 }}>{c.table ? 'Reading the columns…' : 'Choose a table to see its columns.'}</span>}
              </div></Field>
            <Field label="NAME expression" style={{ gridColumn: 'span 2' }} htmlFor="nm"><input id="nm" className="in mono" value={c.name_expression} placeholder="KUNNR || ' · ' || NAME1" onChange={(e) => set({ name_expression: e.target.value })} /></Field>
            <Field label="Child type (Record Type)" htmlFor="ct"><Select id="ct" className="in" value={c.record_type?.uid || ''} onChange={(e) => chooseType(e.target.value)}>
              <option value="">— none (nothing is loaded) —</option>{c.record_types.map((t) => <option key={t.uid} value={t.uid}>{t.name}</option>)}</Select></Field>
            <Field label="Expectations" hint="one SQL condition per line; failing rows are dropped" style={{ gridColumn: 'span 2' }} htmlFor="exp">
              <textarea id="exp" className="in mono" rows={2} value={c.expectations.join('\n')} onChange={(e) => set({ expectations: e.target.value.split('\n') })} /></Field>
          </div>
        </div>
        <div className="stack" style={{ gap: 10 }}>
          <h2 className="sec">2 · Property ← column mapping</h2>
          <div className="box">
            <table className="pv">
              <thead><tr><th style={{ width: '34%' }}>Property{c.record_type ? ` (${c.record_type.name})` : ''}</th><th>SQL expression over the source row</th></tr></thead>
              <tbody>
                {mapping.map((m, i) => (
                  <tr key={m.property}>
                    <td className="mono">{m.property}</td>
                    <td><input className="in sm mono" list="srccols" aria-label={`Expression for ${m.property}`} value={m.expression}
                      placeholder="Empty or SQL Expression" onChange={(e) => setMap(i, { expression: e.target.value })} /></td>
                  </tr>
                ))}
                {mapping.length === 0 && <tr><td colSpan={2} className="faint">{!c.record_type
                  ? 'No Record Type is chosen, so nothing is mapped and nothing is loaded. Choose a Child type (Record Type): its properties become the rows of this mapping.'
                  : 'The Record Type has no properties, so only the records themselves (key and name) are loaded.'}</td></tr>}
              </tbody>
            </table>
            <datalist id="srccols">{cols.map((x) => <option key={x} value={x} />)}</datalist>
          </div>
          {cols.length > 0 && mapping.length > 0 && <div className="row">
            <button className="lnk" title="Fill the empty expressions with the column of the same name as the property" onClick={() => set({ mapping: fill11(mapping, cols) })}>Mapping 1:1</button></div>}
        </div>
        <div className="stack" style={{ gap: 10 }}>
          <h2 className="sec">3 · Load</h2>
          <div role="radiogroup" aria-label="Load mode" className="row" style={{ flexWrap: 'nowrap' }}>
            <button role="radio" aria-checked={c.load_mode === 'incremental'} className={`card-radio ${c.load_mode === 'incremental' ? 'on' : ''}`} style={{ flex: 1 }} onClick={() => set({ load_mode: 'incremental' })}><strong>Incremental (change data feed)</strong><span className="sub">only inserts, updates and deletes committed to the source since the last load</span></button>
            <button role="radio" aria-checked={c.load_mode === 'full'} className={`card-radio ${c.load_mode === 'full' ? 'on' : ''}`} style={{ flex: 1 }} onClick={() => set({ load_mode: 'full' })}><strong>Full reload</strong><span className="sub">rebuilds the dataset from the whole source and compares it with the loaded records</span></button>
          </div>
          <div className="grid2">
            <Field label="Schedule (cron, UTC)" hint="run by the hourly mdm_refresh job" htmlFor="cron"><input id="cron" className="in mono" value={c.schedule} placeholder="0 2 * * *" onChange={(e) => set({ schedule: e.target.value })} /></Field>
            <Field label="When a source row is deleted" htmlFor="del"><Select id="del" className="in" value={c.delete_mode} onChange={(e) => set({ delete_mode: e.target.value })}>
              <option value="soft">Soft-delete data node</option><option value="hard">Hard delete</option><option value="keep">Keep</option></Select></Field>
            <Field label="Icon for loaded Record nodes" htmlFor="dicon"><Select id="dicon" className="in" value={c.record_icon} onChange={(e) => set({ record_icon: e.target.value })}>
              <option value="">Inherit from Record type</option>{ICON_NAMES.map((i) => <option key={i}>{i}</option>)}</Select></Field>
            <Field label="Max child depth of this table" htmlFor="dmax"><input id="dmax" type="number" min="1" className="in" value={c.max_child_depth ?? 1} onChange={(e) => set({ max_child_depth: e.target.value })} /></Field>
          </div>
          <label className="row" style={{ gap: 8, fontSize: 13 }}><input type="checkbox" checked={c.run_golden} onChange={() => set({ run_golden: !c.run_golden })} />Run matching &amp; golden-record build after each load</label>
        </div>
        {pv && (
          <div className="stack">
            <h2 className="sec">Preview · first {pv.records.length} rows as Record nodes</h2>
            <div className="box" style={{ maxHeight: 260 }}>
              <table className="pv">
                <thead><tr><th>Source key</th><th>Name</th>{Object.keys(pv.records[0]?.properties || {}).map((k) => <th key={k}>{k}</th>)}</tr></thead>
                <tbody>{pv.records.map((r, i) => <tr key={i}><td className="mono">{r.key}</td><td>{r.name}</td>{Object.values(r.properties).map((v, j) => <td key={j}>{v ?? ''}</td>)}</tr>)}</tbody>
              </table>
            </div>
          </div>
        )}
        <RunStatus run={loader.run} err={loader.err} />
        {!editable && <div className="note blue" style={{ fontSize: 12 }}>Read-only: you need Modifier (or above) on this table and it must be unlocked.</div>}
        {err && <div className="error">{err}</div>}
      </div>
    </Dialog>
  )
}
