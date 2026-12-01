"""Loading source records into MDMNodes.

The load pipeline (pipelines/load.py) builds, for every Table node, a cleaned
staging snapshot `rec_<key>` (SDP, expectations, AUTO CDC FROM SNAPSHOT, SCD1).
`merge_records` then diffs that snapshot against the Table node's Record
children by source key + record hash and upserts only what changed. Values the
user marked UserDefined are never overwritten.
"""

from __future__ import annotations

import re
from typing import Any

from .matching.spec import MATCH_PROPS
from .model import K, clone, new_node, now_iso
from .repo import NodeRepo
from .uid import to_uid

LOAD_INCREMENTAL = to_uid(1302)  # LoadModes/incremental: rows missing from the source are kept


def dataset_key(table_node: dict) -> str:
    """Stable, SQL-safe dataset suffix for a Table node: <name>_<uidnum>."""
    safe = re.sub(r"[^a-z0-9]+", "_", table_node["name"].lower()).strip("_") or "t"
    return f"{safe}_{table_node['uid_num']}"


# Column Mapping entries: "<SQL expression> => <property of the Record Type>", e.g. "upper(trim(NAME1)) => Name".
# The expression is Databricks SQL over the source row: a column name, or any expression of its columns.
# Entries of earlier versions, "<column> => <property> | <transform>", are read as the same expression.
OLD_TRANSFORMS = {"trim()": "trim({c})", "upper()": "upper({c})", "lower()": "lower({c})",
                  "upper(trim())": "upper(trim({c}))", "title()": "initcap({c})"}
DELETE_SOFT, DELETE_HARD, DELETE_KEEP = to_uid(1371), to_uid(1372), to_uid(1373)
_PLAIN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def parse_mapping_entry(entry: str) -> tuple[str, str]:
    """'upper(NAME1) => Legal Name' -> ('upper(NAME1)', 'Legal Name');
    the old 'NAME1 => Legal Name | trim()' -> ('trim(NAME1)', 'Legal Name')."""
    expr, _, rest = entry.rpartition("=>")
    expr, prop = expr.strip(), rest.strip()
    head, sep, tr = rest.rpartition("|")
    if sep and tr.strip().lower() in OLD_TRANSFORMS | {"—": "", "none": ""}:
        prop = head.strip()
        tmpl = OLD_TRANSFORMS.get(tr.strip().lower())
        if tmpl:
            expr = tmpl.format(c=expr if _PLAIN.fullmatch(expr) else "`" + expr.replace("`", "``") + "`")
    return expr, (prop or expr)


def mapping_entry(expression: str, prop: str) -> str:
    return f"{expression.strip()} => {prop.strip()}"


def table_config(table_node: dict) -> dict:
    p = table_node["properties"] or {}
    return {
        "uid": table_node["uid"], "key": dataset_key(table_node), "source": p.get("Table Name"),
        "keys": list(p.get("Keys") or []), "record_type": p.get("Record Type"),
        "expectations": list(p.get("Expectations") or []), "load_mode": p.get("Load Mode"),
        "name_expression": p.get("Name Expression") or "",
        "mapping": [m for m in (parse_mapping_entry(e) for e in (p.get("Column Mapping") or []) if "=>" in e) if m[0]],
        "delete_mode": p.get("Delete Mode") or DELETE_SOFT, "schedule": p.get("Schedule") or "",
        "record_icon": p.get("Record Icon"), "run_golden": bool(p.get("Run Golden After Load")),
    }


def eval_name(expr: str, row: dict) -> str | None:
    """Tiny subset of SQL for the NAME expression: columns, 'literals', ||, trim/upper/lower()."""
    if not expr or not expr.strip():
        return None
    out = []
    for tok in re.split(r"\|\|", expr):
        t = tok.strip()
        m = re.fullmatch(r"'((?:[^']|'')*)'", t)
        if m:
            out.append(m.group(1).replace("''", "'"))
            continue
        m = re.fullmatch(r"(trim|upper|lower)\(\s*(\w+)\s*\)", t, re.I)
        col = m.group(2) if m else t
        v = row.get(col)
        if v is None:
            v = next((row[k] for k in row if k.lower() == col.lower()), None)
        v = "" if v is None else str(v)
        if m:
            v = {"trim": v.strip(), "upper": v.upper(), "lower": v.lower()}[m.group(1).lower()]
        out.append(v)
    s = "".join(out).strip()
    return s or None


NOT_LOADED = "no Record Type — nothing is loaded until one is chosen in Configure Load"


def not_loaded(cfg: dict) -> str | None:
    """Why a Table is not loaded, or None. Without a Record Type nothing is mapped, so nothing is loaded."""
    return None if cfg.get("record_type") else NOT_LOADED


def default_mapping(props: list[str], columns: list[str]) -> list[str]:
    """Mapping 1:1: every property that has a column of exactly the same name gets that column."""
    have = set(columns)
    return [mapping_entry(p if _PLAIN.fullmatch(p) else "`" + p.replace("`", "``") + "`", p) for p in props if p in have]


def explicit_mappings(repo: NodeRepo, columns_of, user: str = "mdm_init") -> list[str]:
    """Upgrade: earlier versions loaded every source column when a Table had no Column Mapping; now only mapped
    properties load. Such Tables get the Mapping 1:1 of their Record Type (properties with a column of the same
    name), so they load what they loaded before for those properties. `columns_of(table_name)` lists the columns
    of a source table. Returns notes."""
    notes = []
    for t in repo.by_types([K.NT_TABLE]):
        p = t["properties"] or {}
        if not p.get("Table Name") or p.get("Column Mapping"):
            continue
        if not p.get("Record Type"):
            notes.append(f"Table {t['name']} ({t['uid']}): {NOT_LOADED}")
            continue
        rt = repo.get(p["Record Type"])
        props = [d["name"] for d in ((rt or {}).get("properties") or {}).get("property_defs", []) if d.get("name")]
        try:
            cols = list(columns_of(p["Table Name"]))
        except Exception as e:  # noqa: BLE001 - the source is not there (yet): mapped at the next run
            notes.append(f"Table {t['name']} ({t['uid']}): no mapping yet, {p['Table Name']} not readable ({e})")
            continue
        mapping = default_mapping(props, cols)
        repo.upsert([dict(t, properties={**p, "Column Mapping": mapping})], user)
        notes.append(f"Table {t['name']} ({t['uid']}): mapped 1:1 — {len(mapping)} of {len(props)} properties")
    return notes


def map_row(cfg: dict, data: dict) -> dict:
    """Source columns -> Record properties: only the mapped ones (Column Mapping)."""
    return map_rows(cfg, [data])[0]


def map_rows(cfg: dict, rows: list[dict]) -> list[dict]:
    """map_row for many rows. An expression that is a column name takes the value; any other expression is
    evaluated as SQL over the rows (DuckDB here; Databricks SQL in the load job and the warehouse preview).
    Raises ValueError naming the property whose expression fails."""
    if not cfg["mapping"]:
        return [{} for _ in rows]   # nothing mapped, nothing loaded
    cols = list(dict.fromkeys(c for r in rows for c in r))
    exprs = [(e, p) for e, p in cfg["mapping"]]
    computed = {i: e for i, (e, _) in enumerate(exprs) if e not in cols and e.strip("`") not in cols}
    values: dict[int, list] = {}
    if computed and rows:
        values = _evaluate(computed, cols, rows, exprs)
    out = []
    for r_i, r in enumerate(rows):
        props = {}
        for i, (e, prop) in enumerate(exprs):
            v = values[i][r_i] if i in values else r.get(e, r.get(e.strip("`")))
            props[prop] = None if v is None else str(v)
        out.append(props)
    return out


def _evaluate(computed: dict[int, str], cols: list[str], rows: list[dict], exprs) -> dict[int, list]:
    import duckdb
    import pyarrow as pa
    con = duckdb.connect()
    tbl = pa.table({c: pa.array([None if r.get(c) is None else str(r.get(c)) for r in rows], pa.string()) for c in cols})
    con.register("src", tbl)
    out = {}
    for i, e in computed.items():
        try:
            got = con.execute(f"SELECT CAST(({e.replace('`', chr(34))}) AS VARCHAR) FROM src").fetchall()
        except Exception as err:  # noqa: BLE001
            raise ValueError(f"mapping of {exprs[i][1]}: {e} — {str(err).splitlines()[0]}") from err
        out[i] = [g[0] for g in got]
    return out


def source_key(row: dict, keys: list[str]) -> str:
    return "|".join("" if row.get(k) is None else str(row.get(k)) for k in keys)


def _record_name(row: dict, key: str) -> str:
    for col, v in row.items():
        if "name" in col.lower() and v not in (None, ""):
            return f"{v}"
    return key


def record_name(cfg: dict, data: dict, key: str) -> str:
    return eval_name(cfg["name_expression"], data) or _record_name(data, key)


def merge_records(repo: NodeRepo, table_node: dict, rows: list[dict], user: str = "mdm_load",
                  full_snapshot: bool | None = None) -> dict:
    """rows: dicts of source columns plus `_record_hash`. Returns counts."""
    cfg = table_config(table_node)
    if not_loaded(cfg):
        return {"skipped": not_loaded(cfg), "inserted": 0, "updated": 0, "deleted": 0}
    if full_snapshot is None:
        full_snapshot = cfg["load_mode"] != LOAD_INCREMENTAL
    if not cfg["keys"]:
        raise ValueError(f"Table '{table_node['name']}' has no Keys")
    existing = {n["source_key"]: n for n in repo.children(table_node["uid"]) if n["origin"] == "loaded"}
    types = [t for t in [cfg["record_type"], K.NT_RECORD] if t]
    # the stored hash covers the source row AND the mapping config, so a changed mapping or
    # NAME expression re-maps every record on the next load
    import hashlib
    fp = hashlib.sha256(repr((cfg["mapping"], cfg["name_expression"], types)).encode()).hexdigest()[:8]
    stamp = now_iso()
    new_rows, changed = [], []
    datas = [{k: (None if v is None else str(v)) for k, v in row.items() if not k.startswith("_")} for row in rows]
    mapped: dict[str, dict] = {}   # source key → properties, all rows mapped at once (SQL expressions)
    for data, props in zip(datas, map_rows(cfg, datas)):
        mapped.setdefault(source_key(data, cfg["keys"]), props)
    seen = set()
    for row in rows:
        h = f"{row.get('_record_hash')}:{fp}"
        data = {k: (None if v is None else str(v)) for k, v in row.items() if not k.startswith("_")}
        key = source_key(data, cfg["keys"])
        if key in seen:
            continue
        seen.add(key)
        props = mapped[key]
        cur = existing.get(key)
        if cur is None:
            new_rows.append((key, h, data, props))
        elif cur["record_hash"] != h:
            n = clone(cur)
            ud = n.get("user_defined") or {}
            # UserDefined values stay, and so does what matching wrote (Golden UID, Match Score, ...)
            kept = {k: v for k, v in (n["properties"] or {}).items() if ud.get(k) or k in MATCH_PROPS}
            n["properties"] = {**{k: v for k, v in props.items() if not ud.get(k) and k not in MATCH_PROPS}, **kept,
                               "Loaded At": stamp}
            if not ud.get("Name"):
                n["name"] = record_name(cfg, data, key)
            n["record_hash"] = h
            changed.append(n)
    nums = repo.allocate(len(new_rows)) if new_rows else []
    created = []
    for num, (key, h, data, props) in zip(nums, new_rows):
        n = new_node(num, record_name(cfg, data, key), types, table_node, origin="loaded",
                     source_table_uid=table_node["uid"], source_key=key, record_hash=h, icon=cfg["record_icon"],
                     max_child_depth=0, properties={**props, "Loaded At": stamp})
        created.append(n)
    gone = [n for k, n in existing.items() if k not in seen and not n["locked"]] if full_snapshot else []
    removed, hard = [], []
    if cfg["delete_mode"] == DELETE_HARD:
        hard = [n["uid"] for n in gone]
    elif cfg["delete_mode"] != DELETE_KEEP:
        removed = [dict(n, is_deleted=True) for n in gone]
    repo.upsert(created + changed + removed, user)
    if hard:
        repo.hard_delete(hard)
    return {"table": table_node["name"], "inserted": len(created), "updated": len(changed),
            "deleted": len(removed) + len(hard), "unchanged": len(seen) - len(created) - len(changed)}
