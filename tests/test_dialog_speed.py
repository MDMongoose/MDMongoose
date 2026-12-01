"""Faster dialogs: background requests that never slow down clicks, lighter dialog data, counts loaded later."""

import asyncio
import os
import sys
import threading
import time
from pathlib import Path

import pytest

os.environ["MDM_LOCAL"] = "1"
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "app"), str(ROOT / "tests")]

from backend.core.background import BackgroundGuard  # noqa: E402
from backend.service import MdmService  # noqa: E402
from mdm import runlog  # noqa: E402
from mdm.matching import run as mr  # noqa: E402
from mdm.matching.spec import STATUS_NOT, STATUS_OPEN, STATUS_SAME, load_spec  # noqa: E402
from mdm.repo import MemoryRepo  # noqa: E402
from mdm.seed import all_seed  # noqa: E402
from mdm.sqlrepo import CANCEL, Cancelled, SqlExecutor, _timed  # noqa: E402
from test_core import ADMIN, CUSTOMER, MATCH_RULE, load_demo  # noqa: E402


@pytest.fixture
def svc():
    s = MdmService(MemoryRepo(all_seed("workspace", "mdm_staging", demo=True)))
    load_demo(s)
    return s


# ---------------------------------------------------------------------------- background requests
def _scope(background=True):
    return {"type": "http", "method": "GET", "path": "/api/x",
            "headers": [(b"x-mdm-background", b"1")] if background else []}


class Recorder:
    def __init__(self):
        self.sent = []

    async def __call__(self, m):
        self.sent.append(m)

    @property
    def status(self):
        return next((m["status"] for m in self.sent if m["type"] == "http.response.start"), None)


def test_background_requests_have_a_few_slots_and_clicks_none():
    started, release = [], asyncio.Event

    async def main():
        gate = release()

        async def app(scope, receive, send):
            started.append(scope)
            await gate.wait()
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"{}"})

        guard = BackgroundGuard(app, slots=2)

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        recs = [Recorder() for _ in range(4)]
        tasks = [asyncio.create_task(guard(_scope(), receive, recs[i])) for i in range(2)]
        await asyncio.sleep(0.05)
        await guard(_scope(), receive, recs[2])          # a third background request: dropped at once (204)
        click = asyncio.create_task(guard(_scope(False), receive, recs[3]))   # a click: never limited
        await asyncio.sleep(0.05)
        gate.set()
        await asyncio.gather(*tasks, click)
        return recs, guard

    recs, guard = asyncio.run(main())
    assert recs[2].status == 204 and guard.dropped == 1
    assert (b"x-mdm-dropped", b"1") in next(m for m in recs[2].sent if m["type"] == "http.response.start")["headers"]
    assert [r.status for r in (recs[0], recs[1], recs[3])] == [200, 200, 200]
    assert guard.busy == 0 and len(started) == 3


def test_a_cancelled_background_request_stops_before_its_next_statement():
    ran = []

    class Engine(SqlExecutor):
        @_timed
        def query(self, sql, params=None):
            ran.append(sql)
            return []

    engine = Engine()
    seen = {}

    async def main():
        disconnect = asyncio.Event()

        async def app(scope, receive, send):
            def work():   # a sync endpoint in a worker thread, like FastAPI runs it (context copied)
                engine.query("SELECT 1")
                time.sleep(0.3)   # meanwhile the browser cancels
                try:
                    engine.query("SELECT 2")
                except Cancelled:
                    seen["cancelled"] = True
                    raise
            await asyncio.to_thread(work)

        calls = {"n": 0}

        async def receive():
            calls["n"] += 1
            if calls["n"] == 1:
                return {"type": "http.request", "body": b"", "more_body": False}
            await disconnect.wait()
            return {"type": "http.disconnect"}

        rec = Recorder()
        guard = BackgroundGuard(app)
        t = asyncio.create_task(guard(_scope(), receive, rec))
        await asyncio.sleep(0.1)
        disconnect.set()
        await t
        return guard, rec

    guard, rec = asyncio.run(main())
    assert ran == ["SELECT 1"] and seen.get("cancelled")
    assert guard.cancelled == 1 and rec.sent == []   # nothing is sent to a browser that left
    assert CANCEL.get() is None


def test_a_request_that_is_not_cancelled_runs_all_its_statements():
    ran = []

    class Engine(SqlExecutor):
        @_timed
        def query(self, sql, params=None):
            ran.append(sql)
            return []

    ev = threading.Event()
    tok = CANCEL.set(ev)
    try:
        Engine().query("A")
        Engine().query("B")
        ev.set()
        with pytest.raises(Cancelled):
            Engine().query("C")
    finally:
        CANCEL.reset(tok)
    assert ran == ["A", "B"]


# ---------------------------------------------------------------------------- lighter dialog data
def test_run_log_latest_per_node_in_one_read():
    sink = runlog.MemoryLogSink()
    for i, (node, act) in enumerate([("T1", "load"), ("T1", "load"), ("T2", "load"), ("R", "match"), ("T1", "match")]):
        sink.start({"run_id": str(i), "node_uid": node, "activity": act, "started_at": f"2026-11-25T10:0{i}:00",
                    "status": "SUCCESS"})
    got = sink.latest([("T1", "load"), ("T2", "load"), ("R", "match"), ("X", "golden")])
    assert got[("T1", "load")]["run_id"] == "1" and got[("T2", "load")]["run_id"] == "2"
    assert got[("R", "match")]["run_id"] == "3" and ("X", "golden") not in got


def _pairs(svc):
    """Match the demo, then give the queue open and decided pairs: three decisions, five open pairs."""
    mr.run(svc.repo, MATCH_RULE, user="t")
    spec = load_spec(svc.repo, MATCH_RULE)
    import itertools
    recs = [r["uid"] for s in spec.sources for r in svc.repo.children(s["uid"])]
    pairs = list(itertools.combinations(recs, 2))[:8]
    for (a, b), st in zip(pairs, ("same", "not", "same", "open", "open", "open", "open", "open")):
        mr.decide(svc.repo, MATCH_RULE, a, b, st, "anna")
    spec = load_spec(svc.repo, MATCH_RULE)
    for n, score in zip(svc.repo.children(spec.pairs_folder["uid"]), (0.91, 0.72, 0.88, 0.97, 0.75, 0.8, 0.79, 0.93)):
        n = dict(n, properties={**n["properties"], "Score": score})
        svc.repo.upsert([n], "t")
    return mr.review_queue(svc.repo, MATCH_RULE, limit=10_000)


def test_review_queue_is_sorted_limited_and_counted_by_the_repository(svc):
    full = _pairs(svc)
    spec = load_spec(svc.repo, MATCH_RULE)
    nodes = [n for n in svc.repo.children(spec.pairs_folder["uid"])]
    status = [(n["properties"] or {}).get("Status") for n in nodes]
    assert full["open_count"] == sum(1 for s in status if s in (None, "", STATUS_OPEN))
    assert full["decided_count"] == sum(1 for s in status if s in (STATUS_SAME, STATUS_NOT)) >= 3
    scores = [p["score"] for p in full["open"]]
    assert scores == sorted(scores, reverse=True)
    top = mr.review_queue(svc.repo, MATCH_RULE, limit=2, parts=("open",))
    assert [p["uid"] for p in top["open"]] == [p["uid"] for p in full["open"][:2]] and "decided" not in top
    dec = mr.review_queue(svc.repo, MATCH_RULE, parts=("decided",), counts=False)
    assert len(dec["decided"]) == full["decided_count"] and "open_count" not in dec
    assert all(p["status"] != "Open" for p in dec["decided"])


def test_review_endpoint_per_tab(svc):
    _pairs(svc)
    o = svc.match_review(ADMIN, CUSTOMER, "open")
    d = svc.match_review(ADMIN, CUSTOMER, "decided")
    assert "open" in o and "decided" not in o and o["open_count"] >= 1
    assert "decided" in d and "open" not in d and d["decided_count"] >= 3


def test_golden_run_opens_without_pairs_and_counts_them_after(svc):
    _pairs(svc)
    v = svc.golden_run_view(ADMIN, CUSTOMER)
    assert "open" not in v["match"] and "open_count" not in v["match"]
    assert v["tables"] and all("last_load" in t for t in v["tables"])
    p = svc.golden_run_pairs(ADMIN, CUSTOMER)
    full = mr.review_queue(svc.repo, MATCH_RULE, limit=10_000)
    assert p["open_count"] == full["open_count"] and p["decided_count"] == full["decided_count"]
    assert [x["uid"] for x in p["open"]] == [x["uid"] for x in full["open"][:10]]


def test_golden_run_view_reads_the_run_log_once(svc, monkeypatch):
    calls = []
    real = runlog.MemoryLogSink.latest
    monkeypatch.setattr(runlog.MemoryLogSink, "latest", lambda self, w: (calls.append(w), real(self, w))[1])
    monkeypatch.setattr(runlog.MemoryLogSink, "read", lambda *a, **k: pytest.fail("one read per table"))
    v = svc.golden_run_view(ADMIN, CUSTOMER)
    assert len(calls) == 1 and len(calls[0]) == len(v["tables"]) + 2


def test_configure_load_source_in_one_request(svc):
    from mdm.sources import DemoSourceReader
    svc.sources = DemoSourceReader()
    t = svc.golden_run_view(ADMIN, CUSTOMER)["tables"][0]
    cfg = svc.load_config(ADMIN, t["uid"])
    assert "cdf" not in cfg   # comes with the source
    src = svc.load_source(ADMIN, t["uid"], cfg["catalog"], cfg["schema"], cfg["table"])
    assert cfg["catalog"] in src["catalogs"] and cfg["table"] in src["tables"]
    assert src["columns"] and src["cdf"] is True
    empty = svc.load_source(ADMIN, t["uid"], cfg["catalog"], "", "")
    assert empty["tables"] == [] and empty["columns"] == [] and empty["cdf"] is None


def test_golden_setup_columns_route_is_not_taken_for_a_uid():
    from fastapi.testclient import TestClient
    from backend.main import app
    c = TestClient(app)
    r = c.get("/api/golden-setup/table-columns?uids=")
    assert r.status_code == 200 and r.json() == []


def test_app_previews_do_not_reload_the_catalog(svc, monkeypatch):
    from mdm import golden
    forced = []
    real = svc.catalog.refresh
    monkeypatch.setattr(svc.catalog, "refresh", lambda force=False: (forced.append(force), real(force))[1])
    svc.golden_plan(ADMIN, CUSTOMER)
    rule = svc.repo.get(CUSTOMER)["properties"]["Survivorship Rule"]
    svc.rule_simulate(ADMIN, rule, {"limit": 5})
    assert forced and not any(forced)
    forced.clear()
    golden.plan(svc.repo, svc.catalog, CUSTOMER)   # jobs and direct calls still reload it
    assert forced == [True]

