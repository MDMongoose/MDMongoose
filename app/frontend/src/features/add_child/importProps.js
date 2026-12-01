// Importing the properties of a new NodeType: from the columns of a Unity Catalog table, or from a CSV file
// with two columns, name and type. Imported properties go to the end of the list; names already in it are skipped.

export const PT_BASES = ['UID', 'Number', 'Float', 'String', 'Timestamp', 'Link', 'Enum', 'Array', 'Expression', 'Icon', 'Boolean']
export const WITH_PARAM = new Set(['Link', 'Enum', 'Array', 'Expression'])

// A Unity Catalog / SQL column type → PropertyType ({ base, param }); null when it is not a known type.
export function fromSqlType(type) {
  const t = String(type || '').trim().toLowerCase()
  if (!t) return null
  if (/^(string|varchar|char|text)\b/.test(t)) return { base: 'String', param: '' }
  if (/^(tinyint|smallint|int|integer|bigint|long|short|byte)\b/.test(t)) return { base: 'Number', param: '' }
  if (/^(float|double|real|decimal|numeric|dec)\b/.test(t)) return { base: 'Float', param: '' }
  if (/^(boolean|bool)\b/.test(t)) return { base: 'Boolean', param: '' }
  if (/^(timestamp|timestamp_ntz|timestamp_ltz|date|datetime)\b/.test(t)) return { base: 'Timestamp', param: '' }
  if (/^array\s*</.test(t)) return { base: 'Array', param: 'String' }
  if (/^(struct|map|variant|binary|interval|object|void|geography|geometry)\b/.test(t)) return { base: 'String', param: '' }
  return null
}

// A type as written in the CSV: a PropertyType (String, Link(Customer), Enum(Countries), Array(Contact)…, any case)
// or a SQL type (bigint, decimal(10,2), varchar(40)…). Unknown → null.
export function fromTypeText(text) {
  const s = String(text || '').trim()
  if (!s) return null
  const m = s.match(/^([A-Za-z]+)\s*(?:\((.*)\))?$/)
  if (m) {
    const base = PT_BASES.find((b) => b.toLowerCase() === m[1].toLowerCase())
    if (base && (WITH_PARAM.has(base) || m[2] === undefined)) return { base, param: WITH_PARAM.has(base) ? (m[2] || '').trim() : '' }
  }
  return fromSqlType(s)
}

// CSV text → [[cell, …], …]: comma or semicolon separated (whichever the first line uses), "quoted" cells.
export function parseCsv(text) {
  const src = String(text || '').replace(/^﻿/, '')
  const first = src.split(/\r?\n/, 1)[0] || ''
  const sep = (first.match(/;/g) || []).length > (first.match(/,/g) || []).length ? ';' : ','
  const rows = []
  let row = [], cell = '', quoted = false
  for (let i = 0; i < src.length; i++) {
    const c = src[i]
    if (quoted) {
      if (c === '"' && src[i + 1] === '"') { cell += '"'; i++ } else if (c === '"') quoted = false
      else cell += c
    } else if (c === '"' && cell === '') quoted = true
    else if (c === sep) { row.push(cell); cell = '' }
    else if (c === '\n' || c === '\r') {
      if (c === '\r' && src[i + 1] === '\n') i++
      row.push(cell); rows.push(row); row = []; cell = ''
    } else cell += c
  }
  if (cell !== '' || row.length) { row.push(cell); rows.push(row) }
  return rows.filter((r) => r.some((x) => x.trim() !== ''))
}

// The CSV's rows → { props: [{ name, base, param }], problems: [text] }. A first row "name,type" is a header.
export function propsFromCsv(text) {
  const rows = parseCsv(text)
  if (rows.length && /^name$/i.test((rows[0][0] || '').trim()) && /^type$/i.test((rows[0][1] || '').trim())) rows.shift()
  const props = [], problems = []
  rows.forEach((r, i) => {
    const name = (r[0] || '').trim()
    if (!name) { problems.push(`row ${i + 1}: no name`); return }
    const t = fromTypeText(r[1])
    if (!t) problems.push(`${name}: type “${(r[1] || '').trim() || 'empty'}” is not known — set to String`)
    props.push({ name, ...(t || { base: 'String', param: '' }) })
  })
  return { props, problems }
}

// The columns of a table ([{ name, type }]) → props; types it does not know become String.
export function propsFromColumns(columns) {
  const props = [], problems = []
  for (const c of columns || []) {
    const t = fromSqlType(c.type)
    if (!t) problems.push(`${c.name}: type “${c.type}” is not known — set to String`)
    props.push({ name: c.name, ...(t || { base: 'String', param: '' }) })
  }
  return { props, problems }
}

// Append props to the property list: empty rows go, existing rows stay, names already there are skipped.
export function appendProps(defs, props, group = 'General') {
  const kept = defs.filter((d) => d.name.trim())
  const have = new Set(kept.map((d) => d.name.trim().toLowerCase()))
  const priority = kept.at(-1)?.priority ?? 10
  const added = [], skipped = []
  for (const p of props) {
    const key = p.name.trim().toLowerCase()
    if (have.has(key)) { skipped.push(p.name); continue }
    have.add(key)
    added.push({ name: p.name.trim(), base: p.base, param: p.param || '', group, priority })
  }
  return { defs: [...kept, ...added], added: added.length, skipped }
}
