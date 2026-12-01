import { useEffect, useMemo, useState } from 'react'
import { Dialog, UserDefinedCheck, useBusy } from '../../components/Dialogs.jsx'
import { Select } from '../../components/Select.jsx'
import { api } from '../../core/api.js'
import { ArrayItems, DefsTable, NodePicker, StewardTable, Value } from '../../core/Properties.jsx'
import { FieldInput, loadTypeDefs } from '../add_child/AddChildDialog.jsx'

// Edit: the node's properties in a dialog laid out like Add Child — its Types, then the properties of its types,
// the Node and Governance properties behind "More properties". Saving sends only what changed.
// Every property has its UserDefined switch: changing a value checks it; it can be unchecked before saving.
const NODE_TYPE = 'MDM-1E'
const BASIC = ['Node', 'Governance']   // shown with "More properties"
const PTYPE_UID = { UID: 'MDM-A', Number: 'MDM-B', Float: 'MDM-C', String: 'MDM-D', Timestamp: 'MDM-E', Link: 'MDM-F', Enum: 'MDM-G', Array: 'MDM-H', Expression: 'MDM-I', Icon: 'MDM-J', Boolean: 'MDM-K' }
const WIDE = ['Array', 'Expression']

export default function EditNodeDialog({ node, meta, isAdmin, onClose, onSaved, onGo }) {
  const can = node.can || {}
  const def = node.definition
  const typesRow = node.properties.find((p) => p.name === 'Types')
  const startTypes = useMemo(() => (typesRow?.value || []).filter((u) => u !== NODE_TYPE), [typesRow])
  const [types, setTypes] = useState(startTypes)
  const [draft, setDraft] = useState({})          // name → new value
  const [itemsDraft, setItemsDraft] = useState({}) // name → picked items (Link / Array labels)
  const [stew, setStew] = useState(null)
  const [defDraft, setDefDraft] = useState(null)
  const [actDraft, setActDraft] = useState(null)
  const [added, setAdded] = useState({})          // properties of types added here: type uid → defs
  const [more, setMore] = useState(false)
  const [ud, setUd] = useState({})                // name → UserDefined as switched here
  const [busy, err, run] = useBusy()

  const allTypes = meta?.node_types || []
  const typeName = (u) => allTypes.find((t) => t.uid === u)?.name || (typesRow?.items || []).find((i) => i.uid === u)?.name || u
  const newTypes = types.filter((t) => !startTypes.includes(t))
  useEffect(() => {
    newTypes.filter((t) => !added[t]).forEach((t) => loadTypeDefs(t).then((pd) => setAdded((a) => ({ ...a, [t]: pd }))).catch(() => {}))
  }, [types])  // eslint-disable-line react-hooks/exhaustive-deps

  // the editable properties of the types that stay, grouped like the Properties card
  const keep = new Set([NODE_TYPE, ...types])
  const editable = (p) => !p.read_only && p.name !== 'Types' && !(p.group === 'Governance' && !can.govern) && !p.from_origin
    && (p.defined_by_uids || []).some((u) => keep.has(u))
  const rows = node.properties.filter(editable)
  const groups = []
  for (const p of rows) {
    let g = groups.find((x) => x.name === p.group)
    if (!g) groups.push(g = { name: p.group, rows: [] })
    g.rows.push(p)
  }
  const have = new Set(node.properties.map((p) => p.name))
  const extra = []   // properties of types added in this dialog
  newTypes.forEach((t) => (added[t] || []).forEach((d) => {
    if (have.has(d.name) || extra.some((x) => x.name === d.name)) return
    extra.push({ name: d.name, base: d.base, ptype: d.ptype || d.base, from: 'from ' + typeName(t) })
  }))
  const shown = groups.filter((g) => more || !BASIC.includes(g.name))
  const hidden = groups.filter((g) => BASIC.includes(g.name)).reduce((n, g) => n + g.rows.length, 0)

  const defs = defDraft || (def?.property_defs || []).map((d) => ({ name: d.name, base: d.base, param: d.param, group: d.group, priority: d.priority }))
  const acts = actDraft || def?.actions || []
  const typesChanged = types.join() !== startTypes.join()
  const udOf = (p) => (p.name in ud ? ud[p.name] : !!p.user_defined)
  const udChanged = Object.keys(ud).filter((k) => ud[k] !== !!node.properties.find((p) => p.name === k)?.user_defined)
  const changed = typesChanged || Object.keys(draft).length > 0 || !!stew || !!defDraft || !!actDraft || udChanged.length > 0
  const set = (name, v, items) => {
    setDraft((d) => ({ ...d, [name]: v }))
    if (items) setItemsDraft((x) => ({ ...x, [name]: items }))
    setUd((u) => ({ ...u, [name]: true }))   // an edited value is the user's: UserDefined (can be unchecked)
  }

  const save = () => run(async () => {
    const changes = Object.fromEntries(Object.entries(draft).filter(([k]) => rows.some((p) => p.name === k) || extra.some((x) => x.name === k)))
    for (const x of extra) if (changes[x.name] === '') delete changes[x.name]
    if (typesChanged) changes.Types = types
    if (stew) changes.Steward = stew.length ? (await api.resolvePermissions(stew)).uids : []
    // UserDefined of every changed value (as switched) and of every switch turned here
    const flags = Object.fromEntries([...new Set([...Object.keys(changes).filter((k) => k !== 'Types'), ...udChanged])]
      .map((k) => [k, k in ud ? ud[k] : !!node.properties.find((p) => p.name === k)?.user_defined]))
    if (Object.keys(changes).length || Object.keys(flags).length) await api.edit(node.uid, changes, node.modified_at, flags)
    if (def?.kind === 'NodeType' && (defDraft || actDraft)) {
      const fresh = Object.keys(changes).length ? await api.node(node.uid) : node
      await api.saveNodeType(node.uid, { property_defs: defs, actions: acts.map((a) => a.uid), expected: fresh.modified_at })
    }
    onSaved(`Saved the changes of ${draft.Name || node.name}`)
  })

  const field = (p) => {
    const value = p.name in draft ? draft[p.name] : p.value
    const wide = WIDE.includes(p.base) || p.name === 'Steward'
    return (
      <div key={p.name} className={wide ? 'span2' : ''}>
        <label className="lbl">{p.name} <span className="ptag">{p.ptype}</span></label>
        {p.name === 'Steward' && p.own
          ? <StewardTable row={p} edit isAdmin={isAdmin} own={stew || p.own.map((o) => ({ group: o.group, level: o.level }))}
              setOwn={(o) => { setStew(o); setUd((u) => ({ ...u, Steward: true })) }} />
          : <Value row={{ ...p, itemsDraft: itemsDraft[p.name] }} value={value} edit onGo={onGo} onChange={(v, items) => set(p.name, v, items)} />}
        <div><UserDefinedCheck name={p.name} checked={udOf(p)} disabled={p.can_user_define === false}
          onChange={(v) => setUd((u) => ({ ...u, [p.name]: v }))} /></div>
      </div>
    )
  }

  return (
    <Dialog title={`Edit ${node.name}`} onClose={onClose} busy={busy} busyLabel="Saving…"
      footer={<div className="r"><button className="btn" onClick={onClose}>Cancel</button>
        <button className="btn pri" disabled={busy || !changed || (draft.Name ?? node.name).trim() === ''} onClick={save}>Save</button></div>}>
      <div className="dbody">
        <div style={{ fontSize: 13, color: 'var(--ink-2)' }}>Node: <strong>{node.path.map((p) => p.name).join(' / ')}</strong> <span className="mono faint">{node.uid}</span></div>
        {err && <div className="error">{err}</div>}
        {typesRow && !typesRow.read_only && (
          <div>
            <span className="lbl">Types <span className="ptag">Array(NodeType)</span></span>
            <div className="row" style={{ gap: 6 }}>
              <span className="chip" style={{ background: 'var(--bg)', paddingRight: 8 }}><span className="mono faint">{NODE_TYPE}</span>Node</span>
              {types.map((t) => (
                <span key={t} className="chip"><span className="mono faint">{t}</span>{typeName(t)}
                  <button className="ib ghost" onClick={() => setTypes(types.filter((x) => x !== t))} aria-label={`Remove type ${typeName(t)}`}>×</button></span>
              ))}
              <Select className="in sm dashed" aria-label="Add type" value="" searchPlaceholder="Search types…" onChange={(e) => e.target.value && setTypes([...types, e.target.value])}>
                <option value="">+ Add type…</option>
                {allTypes.filter((t) => t.uid !== NODE_TYPE && !types.includes(t.uid)).map((t) => <option key={t.uid} value={t.uid}>{t.uid} — {t.name}</option>)}
              </Select>
            </div>
            <div className="faint" style={{ fontSize: 12, marginTop: 6 }}>The form below is the union of all its types’ properties.</div>
          </div>
        )}
        {shown.map((g) => (
          <section key={g.name} className="fgroup" aria-label={g.name}>
            <h2 className="sec">{g.name}</h2>
            <div className="grid2">{g.rows.map(field)}</div>
          </section>
        ))}
        {extra.length > 0 && (
          <section className="fgroup" aria-label="Added types">
            <h2 className="sec">Added types</h2>
            <div className="grid2">{extra.map((f) => (
              <div key={f.name} className={WIDE.includes(f.base) ? 'span2' : ''}>
                <label className="lbl">{f.name} <span className="ptag">{f.ptype}</span><span className="hint" style={{ fontSize: 11 }}>{f.from}</span></label>
                <FieldInput f={f} value={draft[f.name]} onChange={(v) => set(f.name, v)} />
                <div><UserDefinedCheck name={f.name} checked={!!ud[f.name]} onChange={(v) => setUd((u) => ({ ...u, [f.name]: v }))} /></div>
              </div>))}</div>
          </section>
        )}
        {def?.kind === 'NodeType' && def.editable && (
          <>
            <section className="fgroup" aria-label="Properties"><h2 className="sec">Properties</h2>
              <DefsTable defs={defs} edit onChange={setDefDraft} onGo={onGo} ptypeUid={(b) => PTYPE_UID[b]} /></section>
            <section className="fgroup" aria-label="Actions"><h2 className="sec">Actions</h2>
              <ol className="arr">
                <ArrayItems items={acts} edit onGo={onGo} onChange={setActDraft} />
                <li><NodePicker ptype="Array(Node)" placeholder="+ Add action…" exclude={acts.map((a) => a.uid)} onPick={(o) => setActDraft([...acts, { uid: o.uid, name: o.name }])} /></li>
              </ol></section>
          </>
        )}
        {(hidden > 0) && <button className="lnk" style={{ alignSelf: 'flex-start', fontSize: 12.5 }} onClick={() => setMore(!more)}>
          {more ? 'Fewer properties' : `More properties (${hidden}): ${BASIC.join(', ')}`}</button>}
      </div>
    </Dialog>
  )
}
