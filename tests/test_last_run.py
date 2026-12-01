"""A dialog opened again shows the last run that affects its node: started by the app (also while queued), or any
job run in the run log; with its state, start time and who started it."""
import os
import sys
import time
from pathlib import Path

os.environ["MDM_LOCAL"] = "1"
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "app")]

from fastapi.testclient import TestClient  # noqa: E402

from backend.core.config import _utc, activity_of  # noqa: E402
from backend.core.deps import runner  # noqa: E402
from backend.main import app  # noqa: E402
from mdm.model import K  # noqa: E402
from mdm.uid import to_uid  # noqa: E402

c = TestClient(app)
CUSTOMER = to_uid(2050)


def _kna1():
    from backend.core.deps import svc
    return next(n for n in svc().repo.search("kna1", 20) if n["name"] == "kna1")["uid"]


def _wait(run_id, timeout=20):
    t = time.time()
    while time.time() - t < timeout:
        st = c.get(f"/api/runs/{run_id}").json()
        if st["state"] in ("SUCCESS", "FAILED"):
            return st
        time.sleep(0.2)
    raise AssertionError("run did not finish")


def test_times_and_activities():
    assert _utc("2026-11-30 17:02:11") == "2026-11-30T17:02:11Z"
    assert _utc("2026-11-30T18:02:11+01:00") == "2026-11-30T17:02:11Z"
    assert _utc(None) is None
    assert activity_of("pipeline:mdm_load") == "load" and activity_of("job:mdm_match") == "match"
    assert activity_of("mdm_custom.x") is None


def test_a_started_load_is_shown_again_and_after_it_finished():
    kna1 = _kna1()
    started = c.post(f"/api/nodes/{kna1}/actions/{K.A_LOAD_CHILDREN}/run", json={}).json()
    assert started["started_at"].endswith("Z") and started["triggered_by"]
    last = c.get("/api/last-run", params={"nodes": kna1, "action": K.A_LOAD_CHILDREN}).json()["run"]
    assert last["run_id"] == started["run_id"] and last["started_at"] == started["started_at"]
    _wait(started["run_id"])
    last = c.get("/api/last-run", params={"nodes": kna1, "action": K.A_LOAD_CHILDREN}).json()["run"]
    assert last["state"] == "SUCCESS" and last["started_at"]


def test_the_run_log_answers_when_the_app_did_not_start_it():
    kna1 = _kna1()
    rid = c.post(f"/api/nodes/{kna1}/actions/{K.A_LOAD_CHILDREN}/run", json={}).json()["run_id"]
    _wait(rid)
    runner().started.clear()          # another app instance, or a restart: only the log knows
    last = c.get("/api/last-run", params={"nodes": kna1, "activities": "load"}).json()["run"]
    assert last["activity"] == "load" and last["state"] == "SUCCESS" and last["started_at"].endswith("Z")
    assert last["run_id"] == rid      # the job run of that activity


def test_a_golden_records_run_is_shown_with_its_steps():
    out = c.post(f"/api/golden-run/{CUSTOMER}/run", json={"only": "match", "preview": True}).json()
    last = c.get("/api/last-run", params={"nodes": CUSTOMER, "activities": "match,golden", "flows": "true"}).json()["run"]
    assert last["run_id"] == out["run_id"] and last["flow"] and last["preview"] and last["steps"]
    _wait(out["run_id"])


def test_nothing_ran_and_unknown_nodes():
    assert c.get("/api/last-run", params={"nodes": "MDM-ZZZZZZ", "activities": "load"}).json() == {"run": None}
    assert c.get("/api/last-run", params={"nodes": to_uid(2030), "activities": "export"}).json() == {"run": None}
