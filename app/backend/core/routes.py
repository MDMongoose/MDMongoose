"""Endpoints of the main screen: hierarchy, node views, editing, search, background runs."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse

from mdm.model import K

from .config import ENVIRONMENT, LOCAL, TABLE
from .deps import me, runner, svc

router = APIRouter()

@router.get("/api/me")
def api_me(request: Request):
    u = me(request)
    return {"name": u.name, "groups": sorted(u.groups), "is_admin": u.is_admin, "root": K.ROOT,
            "local": LOCAL, "table": TABLE, "environment": ENVIRONMENT}


@router.get("/api/prefetch")
def api_prefetch(request: Request, levels: int = 5, per: int = 40, as_group: str | None = None):
    """First 40 children of every node in the top 5 levels, for the UI cache at start."""
    return svc().prefetch(me(request, as_group), max(1, min(levels, 6)), max(1, min(per, 100)))


@router.get("/api/tree/{uid}")
def api_tree(uid: str, request: Request, as_group: str | None = None, k: str | None = None):
    return svc().tree(me(request, as_group), uid, key=k)


@router.get("/api/nodes/{uid}")
def api_node(uid: str, request: Request, as_group: str | None = None, k: str | None = None):
    return svc().node_view(me(request, as_group), uid, key=k)


@router.get("/api/open/{uid}")
def api_open(uid: str, request: Request, as_group: str | None = None, k: str | None = None):
    """One click in the UI: the hierarchy around the node and its property page together.
    k: the node's path_key, when the UI knows it (saves the lookup of the node's location)."""
    return svc().open(me(request, as_group), uid, key=k)


@router.get("/api/search")
def api_search(q: str, request: Request, kind: str = "", under: str = "", limit: int = 50):
    """Name / UID search; `under`: only below that node (the hierarchy's selected node)."""
    return svc().search(me(request), q, kind, max(1, min(limit, 200)), under)


@router.get("/api/meta")
def api_meta(request: Request):
    return svc().meta(me(request))


@router.get("/api/options")
def api_options(ptype: str, request: Request, q: str = "", offset: int = 0, limit: int = 200):
    return svc().options(me(request), ptype, q, offset, limit)


@router.post("/api/node-views")
def api_node_views(request: Request, body: dict[str, Any] = Body(...), as_group: str | None = None):
    """Views of many nodes at once — the UI preloads the children of the opened node."""
    return svc().node_views(me(request, as_group), list(body.get("uids") or []))


@router.get("/api/nodes/{uid}/children")
def api_children_page(uid: str, request: Request, offset: int = 0, limit: int = 40, q: str = "",
                      as_group: str | None = None):
    return svc().children_page(me(request, as_group), uid, offset, limit, q)


@router.patch("/api/nodes/{uid}")
def api_edit(uid: str, request: Request, body: dict[str, Any] = Body(...)):
    return svc().edit(me(request), uid, body.get("changes") or {}, body.get("expected"), body.get("user_defined"))


@router.post("/api/nodes/{uid}/lock")
def api_lock(uid: str, request: Request):
    return svc().toggle_lock(me(request), uid)


@router.post("/api/nodes/{uid}/move")
def api_move(uid: str, request: Request, body: dict[str, Any] = Body(...)):
    return svc().change_parent(me(request), uid, body["new_parent"])


@router.post("/api/nodes/{uid}/actions/{action_uid}/run")
def api_run_action(uid: str, action_uid: str, request: Request, body: dict[str, Any] = Body(default={})):
    u = me(request)
    _, action = svc().check_action(u, uid, action_uid)
    if action["ui"] == "run_export":  # views: created by the app right away; the rest: mdm_export job
        out = svc().refresh_export(u, uid)
        if out.get("run_id"):
            return out
        rid = f"local-{len(runner().local_runs) + 1}"
        runner().local_runs[rid] = {"run_id": rid, "state": out["state"], "message": out["message"]}
        rec = runner().remember(rid, [uid], u.name, "export", action_uid)
        return {"run_id": rid, "state": out["state"], "started_at": rec["started_at"], "triggered_by": u.name}
    if action["ui"] == "train_matching":  # fail here, not minutes later in the job
        from mdm.matching.spec import load_spec
        node = svc().repo.get(uid) or {}
        rule = (node.get("properties") or {}).get("Match Rule") if K.NT_MASTER_DATA in node.get("types", []) else uid
        if load_spec(svc().repo, rule).method != "splink":
            return JSONResponse({"error": "only Exact keys + Splink has a model to train — save the rule with that "
                                          "strategy first"}, status_code=400)
    if action["mode"] not in ("job", "pipeline"):
        return JSONResponse({"error": "this action runs in the UI"}, status_code=400)
    return runner().start(action["handler"], uid, u.name, (body or {}).get("options"), action_uid=action_uid)


@router.get("/api/nodes/{uid}/valid-parents")
def api_valid_parents(uid: str, request: Request, q: str = "", offset: int = 0, limit: int = 100):
    return svc().valid_parents(me(request), uid, q, offset, limit)


@router.put("/api/nodetypes/{uid}")
def api_save_nodetype(uid: str, request: Request, body: dict[str, Any] = Body(...)):
    return svc().save_node_type(me(request), uid, body.get("property_defs") or [], body.get("actions"),
                                body.get("default_icon"), body.get("expected"))


@router.get("/api/log")
def api_log(request: Request, uid: str = "", activity: str = "", limit: int = 50):
    """mdm_log rows (all jobs). Admins see every row; others the rows of nodes they can read."""
    from mdm import runlog
    u = me(request)
    if not uid and not u.is_admin:
        return JSONResponse({"error": "pass uid (only admins list the whole log)"}, status_code=403)
    if uid:
        svc().node_view(u, uid)  # raises when the user cannot read the node
    return runlog.sink_for(svc().repo).read(node_uid=uid or None, activity=activity or None, limit=min(limit, 500))


@router.post("/api/permissions/resolve")
def api_resolve_permissions(request: Request, body: dict[str, Any] = Body(...)):
    """[{group, level}] → Permission node uids (creates missing ones; admins only)."""
    return {"uids": svc().resolve_permissions(me(request), body.get("entries") or [])}


@router.get("/api/last-run")
def api_last_run(request: Request, nodes: str, activities: str = "", action: str = "", flows: bool = False):
    """The last run that affects the nodes a dialog shows (running or finished), so a dialog opened again shows
    it: the newest of the runs this app started (also while still queued) and the run log (any job, any trigger).
    `activities`: run log activities; `action`: an Action node uid (its runs and its activity); `flows`: Golden
    records runs. Only nodes the user can read are looked at."""
    from mdm import runlog
    from .config import _utc, activity_of
    u, s, r = me(request), svc(), runner()
    uids = s.readable_uids(u, [x for x in nodes.split(",") if x][:10])
    acts = [a for a in activities.split(",") if a]
    if action:
        act = activity_of(((s.repo.get(action) or {}).get("properties") or {}).get("handler"))
        if act and act not in acts:
            acts.append(act)
    if not uids:
        return {"run": None}
    cands = []
    mem = r.latest_started(uids, acts, action or None, flows)
    if mem:
        mem = {**mem, "state": None, "finished_at": None, "message": None}
        cands.append(mem)
    try:
        logged = runlog.sink_for(s.repo).latest([(n, a) for n in uids for a in acts]) if acts else {}
    except Exception:  # noqa: BLE001 - no run log yet
        logged = {}
    for row in logged.values():
        cands.append({"run_id": str(row.get("job_run_id") or row["run_id"]), "started_at": _utc(row.get("started_at")),
                      "finished_at": _utc(row.get("finished_at")), "state": row.get("status"),
                      "triggered_by": row.get("triggered_by"), "activity": row.get("activity"),
                      "message": row.get("message"), "flow": False, "preview": row.get("mode") == "preview"})
    if mem and mem.get("flow"):   # the jobs of that flow (in the log too) are shown as the flow
        steps = (r.local_runs.get(mem["run_id"]) or {}).get("steps") or []
        inner = {str(x.get("run_id")) for x in steps if x.get("run_id")}
        cands = [x for x in cands if x is mem or x.get("run_id") not in inner]
    if not cands:
        return {"run": None}
    run = max(cands, key=lambda c: c.get("started_at") or "")
    if run["state"] in (None, "RUNNING") or (run["run_id"].isdigit() and not run.get("url")):
        try:   # the live state (and the run page) from the job, or the app's own flow / local run
            st = r.status(run["run_id"], with_log=False)
        except Exception:  # noqa: BLE001 - the job API is not reachable: keep what the log says
            st = {}
        if st.get("state") and st["state"] != "UNKNOWN":
            for k, v in st.items():
                if v is None or k == "log" or (k == "started_at" and run.get("started_at")):
                    continue
                run[k] = v
        elif run["state"] is None:
            run["state"] = "UNKNOWN"
    run.pop("nodes", None)
    run.pop("action_uid", None)
    return {"run": run}


@router.get("/api/runs/{run_id}")
def api_run(run_id: str):
    return runner().status(run_id)


@router.get("/api/health")
def health():
    return {"ok": True}
