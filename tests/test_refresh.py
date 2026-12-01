"""Refresh: the hierarchy's Refresh and the Self action Refresh read the database, not the app's cache."""
import os
import sys
from pathlib import Path

os.environ["MDM_LOCAL"] = "1"
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "app")]

from fastapi.testclient import TestClient  # noqa: E402

from backend.main import app  # noqa: E402
from mdm.model import K  # noqa: E402
from mdm.repo import MemoryRepo  # noqa: E402
from mdm.seed import all_seed, system_nodes, upgrade_existing  # noqa: E402
from mdm.sqlrepo import FRESH, CachingExecutor  # noqa: E402
from mdm.uid import to_uid  # noqa: E402

c = TestClient(app)
COUNTRIES = to_uid(2030)


class Counter:
    def __init__(self):
        self.n = 0

    def query(self, sql, params=None):
        self.n += 1
        return [{"n": self.n}]


def test_fresh_reads_skip_the_cache_and_replace_the_cached_answer():
    inner = Counter()
    cache = CachingExecutor(inner, "cat.core.mdmnodes", check_seconds=1000)
    cache._version, cache._checked = 1, 1e18   # no version checks in this test
    sql = "SELECT * FROM cat.core.mdmnodes"
    assert cache.query(sql) == [{"n": 1}]
    assert cache.query(sql) == [{"n": 1}]          # from the cache
    token = FRESH.set(True)
    try:
        assert cache.query(sql) == [{"n": 2}]      # from the database
    finally:
        FRESH.reset(token)
    assert cache.query(sql) == [{"n": 2}]          # the fresh answer is now the cached one


def test_the_fresh_header_reaches_the_reads(monkeypatch):
    seen = []
    import backend.core.routes as routes
    orig = routes.svc

    def spy():
        seen.append(FRESH.get())
        return orig()
    monkeypatch.setattr(routes, "svc", spy)
    assert c.get(f"/api/tree/{COUNTRIES}", headers={"X-MDM-Fresh": "1"}).status_code == 200
    assert c.get(f"/api/tree/{COUNTRIES}").status_code == 200
    assert seen[0] is True and seen[-1] is False


def test_refresh_is_a_self_action_on_every_node_also_when_locked():
    n = c.get(f"/api/nodes/{COUNTRIES}").json()
    acts = {a["ui"]: a for a in n["actions"]}
    assert acts["refresh"]["group"] == "Self" and acts["refresh"]["enabled"]
    assert acts["refresh"]["required_level"] == "Reader"
    selfs = [a["ui"] for a in n["actions"] if a["group"] == "Self"]
    assert selfs[-1] == "refresh"
    root = c.get("/api/nodes/MDM-1").json()   # the root is locked
    assert root["locked"] and {a["ui"]: a for a in root["actions"]}["refresh"]["enabled"]


def test_an_existing_installation_gets_refresh_from_mdm_init():
    seeds = all_seed("workspace", "mdm_staging", demo=False)
    import copy
    old = [copy.deepcopy(n) for n in seeds if n["uid"] != K.A_REFRESH]   # as seeded by the previous version
    node_t = next(n for n in old if n["uid"] == K.NT_NODE)
    node_t["properties"] = dict(node_t["properties"], actions=[a for a in node_t["properties"]["actions"] if a != K.A_REFRESH])
    repo = MemoryRepo(old)
    assert repo.insert_missing(seeds, "mdm_init") == 1         # the new Action node
    upgrade_existing(repo, seeds)
    assert K.A_REFRESH in repo.get(K.NT_NODE)["properties"]["actions"]
    assert any(n["uid"] == K.A_REFRESH for n in system_nodes())


def test_the_download_action_and_its_upgrade():
    from mdm.seed import rename_download
    seeds = all_seed("workspace", "mdm_staging", demo=False)
    assert next(n for n in seeds if n["uid"] == K.A_EXPORT)["name"] == "Download"
    import copy
    old = [dict(copy.deepcopy(n), name="Export") if n["uid"] == K.A_EXPORT else n for n in seeds]
    repo = MemoryRepo(old)
    assert rename_download(repo) == ["the Self action Export is called Download now"]
    assert repo.get(K.A_EXPORT)["name"] == "Download" and rename_download(repo) == []
    mine = MemoryRepo([dict(copy.deepcopy(n), name="My CSV") if n["uid"] == K.A_EXPORT else n for n in seeds])
    assert rename_download(mine) == [] and mine.get(K.A_EXPORT)["name"] == "My CSV"   # a name set by hand stays
