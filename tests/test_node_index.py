"""node_index in the core schema, kept up to date from MDMNodes' change data feed (mdm.node_index).

The SQL runs on DuckDB here: a small stand-in keeps MDMNodes with a version history and a change feed and
translates the three Databricks-only pieces (DESCRIBE HISTORY, table_changes, INSERT OVERWRITE … VERSION AS OF).
The MERGE statements themselves run as written."""

import re
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "app")]

duckdb = pytest.importorskip("duckdb")

from mdm import node_index as ni  # noqa: E402
from mdm.node_index import NodeIndex, index_of  # noqa: E402

NODES = "cat.core.mdmnodes"
COLS = "uid VARCHAR, uid_num BIGINT, name VARCHAR, path_key VARCHAR, parent_uid VARCHAR, depth INT, origin VARCHAR, types VARCHAR[]"


class Lake:
    """MDMNodes with versions and a change feed, the index and its state — on DuckDB."""

    def __init__(self, keep_from: int = 0):
        self.con = duckdb.connect()
        self.lock = threading.Lock()
        self.version = 0
        self.keep_from = keep_from   # changes before this version have been cleaned up
        self.statements: list[str] = []
        self.fail: str | None = None  # a statement containing this text fails
        c = self.con
        c.execute(f"CREATE TABLE nodes ({COLS}, is_deleted BOOLEAN)")
        c.execute(f"CREATE TABLE changes ({COLS}, is_deleted BOOLEAN, _change_type VARCHAR, _commit_version BIGINT)")
        c.execute(f"CREATE TABLE snap ({COLS}, is_deleted BOOLEAN, v BIGINT)")   # every version of every row
        c.execute(f"CREATE TABLE node_index ({COLS}, is_deleted BOOLEAN, src_version BIGINT)")
        c.execute("CREATE TABLE node_index_state (id INT, source_version BIGINT, updated_at TIMESTAMP)")

    # -- writes to MDMNodes (one commit each) --------------------------------------
    def write(self, uid, name, deleted=False, types=("T",), hard=False):
        with self.lock:
            self.version += 1
            v = self.version
            c = self.con
            old = c.execute("SELECT * FROM nodes WHERE uid = ?", [uid]).fetchall()
            row = [uid, int(uid[1:]) if uid[1:].isdigit() else 0, name, f"/{uid}/", None, 1, "manual", list(types), deleted]
            if hard:
                c.execute("DELETE FROM nodes WHERE uid = ?", [uid])
                if old:
                    c.execute("INSERT INTO changes VALUES (?,?,?,?,?,?,?,?,?, 'delete', ?)", list(old[0]) + [v])
            else:
                c.execute("DELETE FROM nodes WHERE uid = ?", [uid])
                c.execute("INSERT INTO nodes VALUES (?,?,?,?,?,?,?,?,?)", row)
                if old:
                    c.execute("INSERT INTO changes VALUES (?,?,?,?,?,?,?,?,?, 'update_preimage', ?)", list(old[0]) + [v])
                    c.execute("INSERT INTO changes VALUES (?,?,?,?,?,?,?,?,?, 'update_postimage', ?)", row + [v])
                else:
                    c.execute("INSERT INTO changes VALUES (?,?,?,?,?,?,?,?,?, 'insert', ?)", row + [v])
            c.execute("INSERT INTO snap SELECT *, ? FROM nodes", [v])
            return v

    def optimize(self):
        """A commit without row changes (OPTIMIZE)."""
        with self.lock:
            self.version += 1
            self.con.execute("INSERT INTO snap SELECT *, ? FROM nodes", [self.version])

    # -- reading the index ---------------------------------------------------------
    def index(self):
        rows = self.con.execute("SELECT uid, name, is_deleted, src_version FROM node_index ORDER BY uid").fetchall()
        return {u: (n, d, v) for u, n, d, v in rows}

    def live_index(self):
        return {u: n for u, (n, d, _) in self.index().items() if not d}

    def live_nodes(self):
        return dict(self.con.execute("SELECT uid, name FROM nodes WHERE NOT is_deleted").fetchall())


class DuckExecutor:
    """The executor NodeIndex talks to, translating the Databricks-only SQL."""

    def __init__(self, lake: Lake, recent=None):
        self.lake = lake
        if recent is not None:
            self.recent_version = recent

    def _sql(self, sql):
        lake = self.lake
        if lake.fail and lake.fail in sql:
            raise RuntimeError(f"failing on purpose: {lake.fail}")
        sql = sql.replace(NODES, "nodes").replace(index_of(NODES) + "_state", "node_index_state") \
                 .replace(index_of(NODES), "node_index").replace("current_timestamp()", "current_timestamp")
        m = re.search(r"table_changes\('nodes', (\d+), (\d+)\)", sql)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if a < lake.keep_from:
                raise RuntimeError("DELTA_MISSING_CHANGE_DATA: change data for that version was cleaned up")
            sql = sql.replace(m.group(0), f"(SELECT * FROM changes WHERE _commit_version BETWEEN {a} AND {b})")
        m = re.match(r"INSERT OVERWRITE node_index (SELECT .*) FROM nodes VERSION AS OF (\d+) WHERE NOT is_deleted$",
                     " ".join(sql.split()))
        if m:
            sel, v = m.group(1), int(m.group(2))
            return [("DELETE FROM node_index", None),
                    (f"INSERT INTO node_index {sel} FROM snap WHERE v = {v} AND NOT is_deleted", None)]
        return [(sql, None)]

    def query(self, sql, params=None):
        self.lake.statements.append(" ".join(sql.split())[:80])
        if sql.startswith("DESCRIBE HISTORY"):
            if self.lake.fail and self.lake.fail in sql:
                raise RuntimeError("no history")
            return [{"version": str(self.lake.version)}]   # the warehouse answers with text
        out = []
        with self.lake.lock:
            for s, _ in self._sql(sql):
                cur = self.lake.con.execute(s)
                if cur.description:
                    cols = [d[0] for d in cur.description]
                    out = [dict(zip(cols, r)) for r in cur.fetchall()]
        return out

    query_fresh = query

    def execute(self, sql, params=None):
        rows = self.query(sql, params)
        return rows[0] if rows else {}


@pytest.fixture
def lake():
    return Lake()


def keeper(lake, **kw):
    return NodeIndex(DuckExecutor(lake, **{k: v for k, v in kw.items() if k == "recent"}), NODES,
                     background=kw.get("background", False))


def test_index_lives_next_to_mdmnodes():
    assert index_of("workspace.mdm_core_dev.mdmnodes") == "workspace.mdm_core_dev.node_index"
    from mdm import names
    names.configure("workspace", "mdm_core")
    assert names.index_table() == "workspace.mdm_core.node_index"


def test_first_catch_up_builds_then_only_changes_are_read(lake):
    lake.write("U1", "Acme")
    lake.write("U2", "Beta")
    k = keeper(lake)
    r = k.catch_up()
    assert r["mode"] == "rebuild" and r["version"] == 2
    assert lake.live_index() == {"U1": "Acme", "U2": "Beta"}
    lake.write("U3", "Gamma")            # new
    lake.write("U1", "Acme Corp")        # renamed
    lake.write("U2", "Beta", deleted=True)  # soft-deleted
    r = k.catch_up()
    assert r == {**r, "mode": "changes", "from": 3, "version": 5}
    assert lake.live_index() == {"U1": "Acme Corp", "U3": "Gamma"} == lake.live_nodes()
    assert k.catch_up()["mode"] == "current"


def test_hard_delete_and_a_node_changed_twice_in_one_range(lake):
    lake.write("U1", "A")
    k = keeper(lake)
    k.catch_up()
    lake.write("U1", "B")
    lake.write("U1", "C")
    lake.write("U2", "X")
    lake.write("U2", "X", hard=True)
    k.catch_up()
    assert lake.live_index() == {"U1": "C"} == lake.live_nodes()
    assert lake.index()["U2"][1] is True   # stays as a deleted row: an older replay cannot bring it back


def test_replays_and_overlapping_catch_ups_never_go_back(lake):
    """Two app instances or parallel load tasks catching up the same or overlapping ranges, in any order."""
    lake.write("U1", "A")
    k = keeper(lake)
    k.catch_up()
    lake.write("U1", "B")      # v2
    lake.write("U2", "New")    # v3
    lake.write("U2", "New", deleted=True)  # v4
    lake.write("U1", "C")      # v5
    ex = DuckExecutor(lake)
    ex.execute(ni.merge_sql(index_of(NODES), ni.changes_source(f"table_changes('{NODES}', 2, 5)")))
    want = lake.index()
    for a, b in [(2, 3), (2, 2), (3, 4), (2, 5), (4, 5), (2, 3)]:   # older and overlapping ranges after the newest
        ex.execute(ni.merge_sql(index_of(NODES), ni.changes_source(f"table_changes('{NODES}', {a}, {b})")))
        assert lake.index() == want
    assert lake.live_index() == {"U1": "C"}


def test_state_never_moves_back(lake):
    lake.write("U1", "A")
    k = keeper(lake)
    k.catch_up()
    ex = DuckExecutor(lake)
    ex.execute(ni.state_sql(k.state, 0))
    assert k.synced_version() == 1


def test_cleaned_up_changes_rebuild_the_index(lake):
    lake.write("U1", "A")
    k = keeper(lake)
    k.catch_up()
    lake.write("U2", "B")
    lake.write("U1", "A", deleted=True)
    lake.keep_from = 3   # the change of v2 is gone
    r = k.catch_up()
    assert r["mode"] == "rebuild" and "not readable" in r["reason"]
    assert lake.live_index() == {"U2": "B"} == lake.live_nodes()


def test_commits_without_row_changes(lake):
    lake.write("U1", "A")
    k = keeper(lake)
    k.catch_up()
    lake.optimize()
    assert k.catch_up()["mode"] == "changes"
    assert k.catch_up()["mode"] == "current"


def test_create_makes_the_tables_and_a_new_index_is_built_on_the_next_catch_up():
    lake = Lake()
    lake.con.execute("DROP TABLE node_index")
    lake.con.execute("DROP TABLE node_index_state")
    lake.write("U1", "A")
    ex = DuckExecutor(lake)
    k = NodeIndex(ex, NODES)
    ddl = []
    ex_query = ex.query

    def q(sql, params=None):
        if sql.startswith("CREATE"):   # DuckDB has no CLUSTER BY / COMMENT: keep the columns
            ddl.append(sql)
            cols = sql[sql.index("(") + 1: sql.index(")\n") if ")\n" in sql else sql.rindex(")")]
            name = "node_index" if "node_index (" in sql.replace(index_of(NODES), "node_index") else "node_index_state"
            cols = cols.replace("STRING", "VARCHAR").replace("ARRAY<VARCHAR>", "VARCHAR[]").replace("NOT NULL", "")
            return ex_query(f"CREATE TABLE IF NOT EXISTS {name} ({cols})")
        if sql.startswith("DESCRIBE TABLE"):
            raise RuntimeError("TABLE_OR_VIEW_NOT_FOUND")
        return ex_query(sql, params)
    ex.query = ex.query_fresh = q
    assert k.create() == [f"{index_of(NODES)}: created"]
    assert any("CLUSTER BY (uid)" in d for d in ddl)
    assert k.catch_up()["mode"] == "rebuild"
    assert lake.live_index() == {"U1": "A"}


# -- the app: ensure before a search, changed after a save --------------------------------------------------
def test_ensure_uses_the_cache_version_and_only_catches_up_when_behind(lake):
    lake.write("U1", "A")
    seen = {"v": None}
    k = keeper(lake, recent=lambda: seen["v"])
    assert k.ensure() and lake.live_index() == {"U1": "A"}
    seen["v"] = lake.version
    n = len(lake.statements)
    assert k.ensure()
    assert len(lake.statements) == n   # current: no statement at all
    lake.write("U2", "B")              # another writer; the cache notices the new version
    seen["v"] = lake.version
    assert k.ensure() and lake.live_index() == {"U1": "A", "U2": "B"}


def test_own_save_catches_up_in_the_background(lake):
    lake.write("U1", "A")
    k = keeper(lake, recent=lambda: None, background=True)
    k.SETTLE_SECONDS = 0.01
    k.ensure()
    lake.write("U1", "Renamed")
    k.changed()
    k.wait_idle()
    assert lake.live_index() == {"U1": "Renamed"}
    assert not k._dirty


def test_a_burst_of_saves_gets_one_background_thread(lake):
    lake.write("U1", "A")
    k = keeper(lake, recent=lambda: None, background=True)
    k.SETTLE_SECONDS = 0.05
    k.ensure()
    threads = set()
    for i in range(5):
        lake.write(f"U{i + 2}", f"N{i}")
        k.changed()
        threads.add(k._thread)
    k.wait_idle()
    assert len(threads) == 1
    assert len(lake.live_index()) == 6


def test_a_search_waits_for_the_running_catch_up(lake):
    lake.write("U1", "A")
    k = keeper(lake, recent=lambda: None)
    k.ensure()
    lake.write("U2", "B")
    k.changed()
    slow = threading.Event()
    orig = k.catch_up

    def slow_catch_up(latest=None):
        slow.set()
        time.sleep(0.2)
        return orig(latest)
    k.catch_up = slow_catch_up
    t = threading.Thread(target=k.ensure)
    t.start()
    slow.wait(2)
    assert k.ensure()                    # waits for the lock, then sees it current
    assert lake.live_index() == {"U1": "A", "U2": "B"}
    t.join()


def test_a_failing_index_is_left_alone_for_a_while(lake, capsys):
    lake.write("U1", "A")
    k = keeper(lake, recent=lambda: None)
    lake.fail = "node_index"
    assert k.ensure() is False
    assert k.last["mode"] == "failed"
    lake.fail = None
    assert k.ensure() is False           # not retried at once: searches read MDMNodes meanwhile
    k._retry_at = 0
    assert k.ensure() is True


def test_jobs_catch_up_quietly(lake, capsys):
    lake.write("U1", "A")
    assert ni.catch_up_quietly(DuckExecutor(lake), NODES)["mode"] == "rebuild"
    lake.fail = "DESCRIBE HISTORY"
    assert ni.catch_up_quietly(DuckExecutor(lake), NODES)["mode"] == "failed"
    assert "the app catches it up" in capsys.readouterr().out


# -- SqlRepo: which reads go through the index ------------------------------------------------------------
class Recorder:
    def __init__(self):
        self.sql = []

    def query(self, sql, params=None):
        self.sql.append(" ".join(sql.split()))
        return []

    query_fresh = query

    def execute(self, sql, params=None):
        self.query(sql, params)
        return {"num_affected_rows": 1, "num_updated_rows": 0, "num_inserted_rows": 1}


class FakeIdx:
    def __init__(self, ok):
        self.ok, self.ensured, self.changes = ok, 0, 0

    def ensure(self):
        self.ensured += 1
        return self.ok

    def changed(self):
        self.changes += 1


def _repo(ok=True):
    from mdm.sqlrepo import SqlRepo
    x = Recorder()
    r = SqlRepo(x, "cat.core.mdmnodes", "cat.core.node_index")
    r.idx = FakeIdx(ok)
    return r, x


def test_search_and_typed_lookup_use_a_current_index():
    r, x = _repo(ok=True)
    r.search("acme")
    r.named("Acme", types=["MDM-1"], exact=False)
    assert r.idx.ensured == 2
    idx_reads = [s for s in x.sql if "FROM cat.core.node_index" in s]
    assert len(idx_reads) == 2 and all("NOT is_deleted" in s for s in idx_reads)


def test_search_reads_mdmnodes_when_the_index_cannot_be_used():
    r, x = _repo(ok=False)
    r.search("acme")
    r.named("Acme", types=["MDM-1"], exact=False)
    assert not any("node_index" in s for s in x.sql)
    assert any("FROM cat.core.mdmnodes" in s and "lower(name) LIKE" in s for s in x.sql)


def test_lookups_by_uid_do_not_wait_for_the_index():
    r, x = _repo(ok=True)
    r.get_many(["MDM-1"])
    assert r.idx.ensured == 0


def test_every_write_tells_the_index():
    from mdm.model import new_node
    r, x = _repo()
    root = {"uid": "MDM-1", "path": [], "parent_uid": None}
    n = new_node(5, "N", [], root)
    r.upsert([n], "me")
    r.insert_missing([n], "me")
    node = dict(n, path=["MDM-1"])
    r.soft_delete_subtree(node, True, "me")
    r.move_subtree(node, {"uid": "MDM-2", "path": ["MDM-1"]}, "me")
    r.lift_children(node, "me")
    r.hard_delete(["MDM-5"])
    assert r.idx.changes == 6


def test_the_app_keeps_the_index_in_the_core_schema(monkeypatch):
    from mdm.sqlrepo import CachingExecutor
    c = CachingExecutor(Recorder(), "cat.core.mdmnodes", ("cat.core.node_index",), check_seconds=10)
    assert c.recent_version() is None
    c._version, c._checked = 7, time.monotonic()
    assert c.recent_version() == 7


@pytest.mark.skipif("pyspark" not in sys.modules and __import__("importlib").util.find_spec("pyspark") is None,
                    reason="pyspark not installed")
def test_the_databricks_sql_parses():
    """The statements as Databricks gets them (CLUSTER BY, table_changes, VERSION AS OF) are valid Spark SQL."""
    from pyspark.sql import SparkSession
    s = (SparkSession.builder.master("local[1]").appName("mdm-index-parse")
         .config("spark.ui.enabled", "false").getOrCreate())
    parse = s._jsparkSession.sessionState().sqlParser().parsePlan
    idx = index_of(NODES)
    stmts = [ni.INDEX_DDL.format(head="TABLE IF NOT EXISTS", index=idx), ni.INDEX_DDL.format(head="OR REPLACE TABLE", index=idx),
             ni.STATE_DDL.format(state=idx + "_state"), ni.state_sql(idx + "_state", 12),
             ni.merge_sql(idx, ni.changes_source(f"table_changes('{NODES}', 3, 9)"))]
    seen = []

    class Grab:
        def execute(self, sql, params=None):
            seen.append(sql)
            return {}
    k = NodeIndex(Grab(), NODES)
    k.rebuild(9)
    for sql in stmts + seen:
        parse(sql)


def test_an_index_catch_up_keeps_the_cached_mdmnodes_reads():
    from mdm.sqlrepo import CachingExecutor
    inner = Recorder()
    c = CachingExecutor(inner, "cat.core.mdmnodes", ("cat.core.node_index",), check_seconds=1000)
    c._checked, c._version = time.monotonic(), 1
    c.query("SELECT 1 FROM cat.core.mdmnodes WHERE a")
    c.query("SELECT uid FROM cat.core.node_index WHERE b")
    assert len(c._data) == 2
    c.execute("MERGE INTO cat.core.node_index AS t USING (SELECT 1) s ON 1=1 WHEN MATCHED THEN DELETE")
    assert [k[0] for k in c._data] == ["SELECT 1 FROM cat.core.mdmnodes WHERE a"]
    c.execute("MERGE INTO cat.core.node_index_state AS t USING (SELECT 1) s ON 1=1 WHEN MATCHED THEN DELETE")
    c.execute("INSERT INTO cat.core.mdm_log VALUES (1)")
    assert len(c._data) == 1
    c.execute("UPDATE `cat`.`core`.`mdmnodes` SET a = 1")
    assert len(c._data) == 0


def test_a_cancelled_request_does_not_switch_the_index_off(lake):
    from mdm.sqlrepo import Cancelled
    lake.write("U1", "A")
    k = keeper(lake, recent=lambda: None)

    def cancelled(latest=None):
        raise Cancelled("the request was cancelled")
    orig, k.catch_up = k.catch_up, cancelled
    with pytest.raises(Cancelled):
        k.ensure()
    k.catch_up = orig
    assert k.ensure() is True and lake.live_index() == {"U1": "A"}
