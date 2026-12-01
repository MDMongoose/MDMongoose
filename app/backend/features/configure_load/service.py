"""Configure Load of a Table node."""

from __future__ import annotations

from mdm import names
from mdm.hierarchy import RuleError, chain_of
from mdm.model import K, clone
from mdm.permissions import READER, User
from mdm.uid import to_uid as _uid


class ConfigureLoadService:
    def load_config(self, user: User, uid: str) -> dict:
        from mdm import load
        cat = self._cat()
        t = self._node(uid)
        if K.NT_TABLE not in t["types"]:
            raise RuleError(f"'{t['name']}' is not a Table")
        chain = chain_of(self.repo, t)
        level = self._level(user, chain)
        cfg = load.table_config(t)
        rt = cat.types.get(cfg["record_type"])
        saved = {prop: expr for expr, prop in cfg["mapping"]}
        rt_props = _record_props(rt)
        parts = (cfg["source"] or "..").split(".")
        while len(parts) < 3:
            parts.insert(0, "")
        if not parts[1]:
            parts[1] = names.STAGING
        if not parts[0] and self.sources:
            cats = _listing(("c",), self.sources.catalogs)
            parts[0] = cats[0] if cats else ""
        return {   # what the source table holds (columns, change data feed) comes later: load_source
            "uid": uid, "name": t["name"], "path": " / ".join(c["name"] for c in chain[:-1]),
            "types": [cat.namer()(x) for x in t["types"]], "can_edit": level >= self._action_level(K.A_CONFIGURE_LOAD) and not t["locked"],
            "modified_at": t["modified_at"], "dataset": f"rec_{cfg['key']}",
            "catalog": parts[0], "schema": parts[1], "table": parts[2], "keys": cfg["keys"],
            "name_expression": cfg["name_expression"],
            "record_type": {"uid": rt["uid"], "name": rt["name"], "props": rt_props} if rt else None,
            "record_types": [{"uid": x["uid"], "name": x["name"], "props": _record_props(x)} for x in cat.types.values()
                             if x["uid_num"] > 1000],   # none chosen: nothing is loaded
            # one row per property of the Record Type, in its order; the SQL expression that fills it ("" = not loaded)
            "mapping": [{"property": p, "expression": saved.get(p, "")} for p in rt_props],
            "mapping_saved": bool(cfg["mapping"]),
            # mapped properties the Record Type no longer has: dropped at the next save
            "mapping_dropped": [p for p in saved if p not in rt_props],
            "load_mode": "incremental" if cfg["load_mode"] == load.LOAD_INCREMENTAL else "full",
            "schedule": cfg["schedule"],
            "delete_mode": {load.DELETE_SOFT: "soft", load.DELETE_HARD: "hard", load.DELETE_KEEP: "keep"}.get(cfg["delete_mode"], "soft"),
            "record_icon": cfg["record_icon"] or "", "max_child_depth": t["max_child_depth"],
            "run_golden": cfg["run_golden"], "expectations": cfg["expectations"],
            "cdf_version": (t["properties"] or {}).get("_cdf_version"),
        }

    def _has_cdf(self, name: str) -> bool | None:
        f = getattr(self.sources, "has_cdf", None)
        return f(name) if f else None

    def source_cdf(self, user: User, name: str) -> dict:
        return {"table": name, "cdf": self._has_cdf(name)}

    def save_load_config(self, user: User, uid: str, body: dict) -> dict:
        from mdm import load
        cat = self._cat()
        t = self._node(uid)
        chain = chain_of(self.repo, t)
        self._need_action(user, chain, K.A_CONFIGURE_LOAD)
        self._not_locked(t)
        n = clone(t)
        p = n["properties"]
        name = ".".join(x for x in (body.get("catalog"), body.get("schema"), body.get("table")) if x)
        if not body.get("table"):
            raise RuleError("choose a source table")
        if name != p.get("Table Name") and self._has_cdf(name) is False:
            raise RuleError(f"{name} has no change data feed. Load the source into {names.STAGING} as a Delta table with "
                            f"CDF on: ALTER TABLE {name} SET TBLPROPERTIES (delta.enableChangeDataFeed = true)")
        keys = [k for k in body.get("keys") or [] if k]
        if not keys:
            raise RuleError("choose at least one key column")
        p["Table Name"] = name
        p["Keys"] = keys
        p["Name Expression"] = body.get("name_expression") or ""
        rt = body.get("record_type")
        if isinstance(rt, dict):
            rt = rt.get("uid")
        if rt:
            p["Record Type"] = self._parse("Link(NodeType)", rt, cat.resolver())
            n["allowed_child_types"] = [p["Record Type"]]
        else:   # none: nothing is mapped, so nothing is loaded
            p["Record Type"] = None
        # the Record Type defines the properties: one SQL expression per property; empty ones are not loaded
        allowed = set(_record_props(cat.types.get(p.get("Record Type"))))
        p["Column Mapping"] = [load.mapping_entry(m["expression"], m["property"]) for m in body.get("mapping") or []
                               if (m.get("expression") or "").strip() and m.get("property") in allowed]
        p["Load Mode"] = load.LOAD_INCREMENTAL if body.get("load_mode") == "incremental" else _uid(1301)
        p["Schedule"] = (body.get("schedule") or "").strip()
        p["Delete Mode"] = {"soft": load.DELETE_SOFT, "hard": load.DELETE_HARD, "keep": load.DELETE_KEEP}[body.get("delete_mode") or "soft"]
        p["Record Icon"] = body.get("record_icon") or None
        p["Run Golden After Load"] = bool(body.get("run_golden"))
        if body.get("expectations") is not None:
            p["Expectations"] = [e for e in body["expectations"] if e.strip()]
        if body.get("max_child_depth") not in (None, ""):
            n["max_child_depth"] = max(1, int(body["max_child_depth"]))
        if p["Schedule"] and len(p["Schedule"].split()) != 5:
            raise RuleError("Schedule must be a 5-field cron expression, e.g. 0 2 * * *")
        self._save_from_dialog([n], user, {uid: body["expected"]} if body.get("expected") else None)
        return {"saved": True, "dataset": f"rec_{load.dataset_key(n)}"}

    def load_source(self, user: User, uid: str, catalog: str = "", schema: str = "", table: str = "") -> dict:
        """Everything about the chosen source in one answer, read in parallel: the catalog, schema and table
        lists for the pickers (cached for a few minutes), the table's columns (from its definition, no rows) and
        whether its change data feed is on."""
        from ...core.service import in_parallel
        t = self._node(uid)
        self._need(user, chain_of(self.repo, t), READER)
        if not self.sources:
            return {"catalogs": [], "schemas": [], "tables": [], "columns": [], "cdf": None}
        full = f"{catalog}.{schema}.{table}" if catalog and schema and table else ""

        def safe(f, default):
            def run():
                try:
                    return f()
                except Exception:  # noqa: BLE001 - shown as empty; Preview 10 rows shows the error
                    return default
            return run
        got = in_parallel(
            catalogs=safe(lambda: _listing(("c",), self.sources.catalogs), []),
            schemas=safe(lambda: _listing(("s", catalog), lambda: self.sources.schemas(catalog)), []) if catalog else None,
            tables=safe(lambda: _listing(("t", catalog, schema), lambda: self.sources.tables(catalog, schema)), [])
            if catalog and schema else None,
            columns=safe(lambda: self.sources.columns(full), []) if full else None,
            cdf=safe(lambda: self._has_cdf(full), None) if full else None)
        return {"catalogs": got.get("catalogs") or [], "schemas": got.get("schemas") or [],
                "tables": got.get("tables") or [], "columns": got.get("columns") or [], "cdf": got.get("cdf")}

    def source_catalog(self, user: User, catalog: str = "", schema: str = "") -> dict:
        if not self.sources:
            return {"catalogs": [], "schemas": [], "tables": []}
        return {"catalogs": self.sources.catalogs(),
                "schemas": self.sources.schemas(catalog) if catalog else [],
                "tables": self.sources.tables(catalog, schema) if catalog and schema else []}

    def load_preview(self, user: User, uid: str, body: dict) -> dict:
        from mdm import load
        t = self._node(uid)
        self._need(user, chain_of(self.repo, t), READER)
        if not self.sources:
            raise RuleError("no source reader configured")
        name = ".".join(x for x in (body.get("catalog"), body.get("schema"), body.get("table")) if x)
        cfg = {"mapping": [((m.get("expression") or "").strip(), m["property"]) for m in body.get("mapping") or []
                           if (m.get("expression") or "").strip() and m.get("property")],
               "name_expression": body.get("name_expression") or "", "keys": body.get("keys") or []}
        try:
            if cfg["mapping"] and hasattr(self.sources, "sample_mapped"):   # the warehouse computes the expressions
                cols, rows, vals = self.sources.sample_mapped(name, [e for e, _ in cfg["mapping"]], 10)
                mapped = [{p: (None if v is None else str(v)) for (_, p), v in zip(cfg["mapping"], vs)} for vs in vals]
            else:
                cols, rows = self.sources.sample(name, 10)
                mapped = load.map_rows(cfg, [{k: (None if v is None else str(v)) for k, v in r.items()} for r in rows])
        except Exception as e:  # noqa: BLE001 - a wrong expression: shown in the dialog
            raise RuleError(f"preview failed: {str(e).splitlines()[0][:400]}") from e
        out = []
        for r, props in zip(rows, mapped):
            data = {k: (None if v is None else str(v)) for k, v in r.items()}
            key = load.source_key(data, cfg["keys"]) if cfg["keys"] else ""
            out.append({"key": key, "name": load.record_name(cfg, data, key), "properties": props})
        return {"columns": cols, "raw": rows, "records": out}


def _record_props(rt: dict | None) -> list[str]:
    """The properties a Record Type defines (its own definitions, in order); Record itself defines only system
    properties, so it has none to map."""
    if not rt or rt["uid"] == K.NT_RECORD:
        return []
    return [d["name"] for d in (rt.get("properties") or {}).get("property_defs", []) if d.get("name")]


_LISTINGS: dict = {}
LISTING_TTL = 300   # seconds: catalog, schema and table lists change rarely


def _listing(key: tuple, fetch):
    import time
    hit = _LISTINGS.get(key)
    if hit and time.time() - hit[0] < LISTING_TTL:
        return hit[1]
    val = fetch()
    _LISTINGS[key] = (time.time(), val)
    return val
