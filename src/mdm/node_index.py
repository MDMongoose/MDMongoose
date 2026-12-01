"""node_index — the app's search and lookup index, kept up to date from MDMNodes' change data feed.

    <catalog>.<core>.node_index         uid → name, path_key, types… (clustered by uid), one row per node
    <catalog>.<core>.node_index_state   one row: the MDMNodes version the index is up to date with

The index is a plain Delta table next to MDMNodes. Nothing rebuilds it on a schedule: whoever needs it current
catches it up.

  - catch_up() reads the MDMNodes changes since the version in node_index_state (table_changes) and MERGEs the
    latest change of every node into the index; then the state moves on. If those changes are no longer
    available (the change history was cleaned up) or there is no state yet, the index is built again from MDMNodes.
  - The app catches up before a search or a typed-Link lookup when MDMNodes has a newer version than the index
    (ensure), and in the background right after its own saves (changed). The jobs catch up as their last step.

Every index row carries the MDMNodes version it was taken from (src_version) and a deleted node stays as a
deleted row, so running the same catch-up twice, or two of them at the same time (two app instances, parallel
load tasks), never moves a node back to an older state. Readers still take the node itself from MDMNodes: the
index only tells which uids to read.
"""

from __future__ import annotations

import threading
import time

from .sqlrepo import Cancelled

COLUMNS = ["uid", "uid_num", "name", "path_key", "parent_uid", "depth", "origin", "types"]

INDEX_DDL = """CREATE {head} {index} (
  uid STRING NOT NULL, uid_num BIGINT, name STRING, path_key STRING, parent_uid STRING, depth INT,
  origin STRING, types ARRAY<STRING>, is_deleted BOOLEAN, src_version BIGINT
)
CLUSTER BY (uid)
COMMENT 'MDMongoose search and lookup index of MDMNodes (kept up to date from its change data feed)'"""

STATE_DDL = """CREATE TABLE IF NOT EXISTS {state} (id INT, source_version BIGINT, updated_at TIMESTAMP)
COMMENT 'The MDMNodes version node_index is up to date with'"""


def index_of(nodes_table: str) -> str:
    """node_index lives next to MDMNodes (the core schema)."""
    return nodes_table.rsplit(".", 1)[0] + ".node_index" if "." in nodes_table else "node_index"


def changes_source(changes: str) -> str:
    """The latest change of every node in `changes` (a table_changes(...) call or, in tests, a view with the same
    columns): one row per uid with gone = deleted (hard or soft) and v = its MDMNodes version."""
    cols = ", ".join(COLUMNS)
    return f"""SELECT {cols}, gone, v FROM (
  SELECT {cols}, (_change_type = 'delete' OR coalesce(is_deleted, false)) AS gone, _commit_version AS v,
         row_number() OVER (PARTITION BY uid ORDER BY _commit_version DESC,
                                CASE WHEN _change_type = 'delete' THEN 1 ELSE 0 END) AS rn
  FROM {changes} WHERE _change_type <> 'update_preimage') AS c
WHERE rn = 1"""


def merge_sql(index: str, source: str) -> str:
    """Apply `source` (changes_source) to the index: newer versions win, deleted nodes stay as deleted rows."""
    sets = ", ".join(f"{c} = s.{c}" for c in COLUMNS[1:])
    cols = ", ".join(COLUMNS)
    vals = ", ".join(f"s.{c}" for c in COLUMNS)
    return f"""MERGE INTO {index} AS t
USING ({source}) AS s
ON t.uid = s.uid
WHEN MATCHED AND s.v >= coalesce(t.src_version, -1) THEN UPDATE SET {sets}, is_deleted = s.gone, src_version = s.v
WHEN NOT MATCHED THEN INSERT ({cols}, is_deleted, src_version) VALUES ({vals}, s.gone, s.v)"""


def state_sql(state: str, version: int) -> str:
    """Move the state on to `version` (never back)."""
    return f"""MERGE INTO {state} AS t
USING (SELECT 1 AS id, CAST({int(version)} AS BIGINT) AS source_version) AS s
ON t.id = s.id
WHEN MATCHED AND (t.source_version IS NULL OR t.source_version < s.source_version)
  THEN UPDATE SET source_version = s.source_version, updated_at = current_timestamp()
WHEN NOT MATCHED THEN INSERT (id, source_version, updated_at) VALUES (s.id, s.source_version, current_timestamp())"""


class NodeIndex:
    """Keeps <core>.node_index up to date with MDMNodes for one executor (the app's warehouse, or a job's Spark).

    background=True (the app): changed() starts the catch-up in a background thread right after a save."""

    RETRY_SECONDS = 60.0   # after a failed catch-up the index is not used (searches read MDMNodes) for this long
    SETTLE_SECONDS = 0.3   # a burst of saves (a dialog saving several parts) gets one catch-up

    def __init__(self, executor, nodes_table: str, index_table: str | None = None, background: bool = False):
        self.x, self.nodes = executor, nodes_table
        self.index = index_table or index_of(nodes_table)
        self.state = self.index + "_state"
        self.background = background
        self._synced: int | None = None   # the version this process last saw the index at
        self._dirty = False                # this process wrote MDMNodes since then
        self._retry_at = 0.0
        self._lock = threading.Lock()
        self._kick_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self.last: dict = {}               # the last catch-up (diagnostics)

    # -- set-up (mdm_init) ---------------------------------------------------------
    def create(self) -> list[str]:
        """Create the index and its state, or replace an index of an older layout. Returns notes."""
        notes = []
        try:
            cols = {r.get("col_name") for r in self.x.query(f"DESCRIBE TABLE {self.index}")}
        except Exception:  # noqa: BLE001 - not there yet
            cols = set()
        if cols and not {"is_deleted", "src_version"} <= cols:
            self.x.execute(INDEX_DDL.format(head="OR REPLACE TABLE", index=self.index))
            notes.append(f"{self.index}: replaced (older layout)")
            cols = set()
        elif not cols:
            self.x.execute(INDEX_DDL.format(head="TABLE IF NOT EXISTS", index=self.index))
            notes.append(f"{self.index}: created")
        self.x.execute(STATE_DDL.format(state=self.state))
        if not cols:   # a new index starts empty: forget an old state so the next catch-up builds it
            self.x.execute(f"DELETE FROM {self.state}")
        return notes

    # -- versions ------------------------------------------------------------------
    def source_version(self) -> int:
        """The latest version of MDMNodes (never from a cache)."""
        return int(self.x.query_fresh(f"DESCRIBE HISTORY {self.nodes} LIMIT 1")[0]["version"])

    def synced_version(self) -> int | None:
        rows = self.x.query_fresh(f"SELECT max(source_version) AS v FROM {self.state}")
        v = rows[0].get("v") if rows else None
        return None if v is None else int(v)

    # -- catching up ---------------------------------------------------------------
    def catch_up(self, latest: int | None = None) -> dict:
        """Bring the index up to the latest MDMNodes version: its changes, or a rebuild when they are not available."""
        t = time.perf_counter()
        latest = self.source_version() if latest is None else latest
        synced = self.synced_version()
        if synced is not None and synced >= latest:
            out = {"mode": "current", "version": synced}
        elif synced is None:
            out = self.rebuild(latest, "no state yet")
        else:
            try:
                src = changes_source(f"table_changes('{self.nodes}', {synced + 1}, {latest})")
                self.x.execute(merge_sql(self.index, src))
                self.x.execute(state_sql(self.state, latest))
                out = {"mode": "changes", "from": synced + 1, "version": latest}
            except Cancelled:
                raise
            except Exception as e:  # noqa: BLE001 - changes not available (cleaned up, change feed off at the time)
                out = self.rebuild(latest, f"changes {synced + 1}..{latest} not readable: {str(e)[:200]}")
        out["ms"] = round((time.perf_counter() - t) * 1000)
        self._synced = out["version"]
        self.last = out
        return out

    def rebuild(self, version: int | None = None, reason: str = "") -> dict:
        """The whole index again from MDMNodes as of `version` (default: the latest)."""
        version = self.source_version() if version is None else int(version)
        cols = ", ".join(COLUMNS)
        self.x.execute(f"INSERT OVERWRITE {self.index} SELECT {cols}, false AS is_deleted, "
                       f"CAST({version} AS BIGINT) AS src_version FROM {self.nodes} VERSION AS OF {version} "
                       "WHERE NOT is_deleted")
        self.x.execute(state_sql(self.state, version))
        return {"mode": "rebuild", "version": version, "reason": reason}

    # -- the app -------------------------------------------------------------------
    def _known_latest(self) -> int | None:
        """The MDMNodes version the executor's cache checked recently (CachingExecutor), without a query."""
        recent = getattr(self.x, "recent_version", None)
        return recent() if callable(recent) else None

    def ensure(self) -> bool:
        """Before reading the index: catch it up when MDMNodes is newer. False when the index cannot be used now
        (then the caller reads MDMNodes)."""
        if time.monotonic() < self._retry_at:
            return False
        known = self._known_latest()
        if not self._dirty and known is not None and self._synced is not None and self._synced >= known:
            return True
        with self._lock:   # one catch-up per process at a time; a search waits for the one running
            try:
                self._dirty = False
                latest = self.source_version()
                if self._synced is not None and self._synced >= latest:
                    return True   # nothing new since this process last caught up
                self.catch_up(latest)
                return True
            except Cancelled:   # the browser gave up on this request: the next read catches up
                self._dirty = True
                raise
            except Exception as e:  # noqa: BLE001 - no index (mdm_init not run yet), no rights…: read MDMNodes
                self._retry_at = time.monotonic() + self.RETRY_SECONDS
                self.last = {"mode": "failed", "error": str(e)[:300]}
                print(f"node_index catch-up failed, searching MDMNodes for {self.RETRY_SECONDS:.0f}s: {e}")
                return False

    def changed(self) -> None:
        """This process wrote MDMNodes: the next index read catches up first; the app starts it now in the background."""
        self._dirty = True
        if self.background:
            self._kick()

    def _kick(self) -> None:
        with self._kick_lock:
            if self._thread is not None and self._thread.is_alive():
                return   # the running one goes on while there are new saves
            self._thread = threading.Thread(target=self._run, name="mdm-node-index", daemon=True)
            self._thread.start()

    def _run(self) -> None:
        for _ in range(20):
            time.sleep(self.SETTLE_SECONDS)
            if not self._dirty:
                return
            if not self.ensure():
                return

    def wait_idle(self, timeout: float = 10.0) -> None:
        """Tests: wait for the background catch-up."""
        th = self._thread
        if th is not None:
            th.join(timeout)


def catch_up_quietly(executor, nodes_table: str) -> dict:
    """Jobs: catch the index up as the last step; a problem is printed, never fails the job."""
    try:
        r = NodeIndex(executor, nodes_table).catch_up()
        print(f"node_index: {r}")
        return r
    except Exception as e:  # noqa: BLE001
        print(f"node_index not caught up ({e}); the app catches it up before its next search")
        return {"mode": "failed", "error": str(e)}
