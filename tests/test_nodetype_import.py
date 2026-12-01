"""Import table in the NodeType tab of Add Child: the columns and types of a Unity Catalog table."""
import os
import sys
from pathlib import Path

os.environ["MDM_LOCAL"] = "1"
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "app")]

from fastapi.testclient import TestClient  # noqa: E402

from backend.main import app  # noqa: E402
from mdm.sources import SqlSourceReader  # noqa: E402

c = TestClient(app)


class Describe:
    def query(self, sql, params=None):
        assert sql == "DESCRIBE TABLE `cat`.`sch`.`t`"
        return [{"col_name": "id", "data_type": "bigint"}, {"col_name": "name", "data_type": "string"},
                {"col_name": "amount", "data_type": "decimal(10,2)"}, {"col_name": "", "data_type": ""},
                {"col_name": "# Partition Information", "data_type": ""}, {"col_name": "id", "data_type": "bigint"}]


def test_column_types_stop_before_the_partition_information():
    cols = SqlSourceReader(Describe()).column_types("cat.sch.t")
    assert cols == [{"name": "id", "type": "bigint"}, {"name": "name", "type": "string"},
                    {"name": "amount", "type": "decimal(10,2)"}]


def test_the_pickers_and_the_columns_of_a_demo_table():
    cat = c.get("/api/source-catalog").json()["catalogs"][0]
    sch = c.get("/api/source-catalog", params={"catalog": cat}).json()["schemas"][0]
    table = c.get("/api/source-catalog", params={"catalog": cat, "schema": sch}).json()["tables"][0]
    r = c.get("/api/nodetypes/table-columns", params={"table": f"{cat}.{sch}.{table}"})
    assert r.status_code == 200
    cols = r.json()["columns"]
    assert cols and all(set(x) == {"name", "type"} for x in cols)


def test_a_bad_or_unknown_table_is_a_clear_error():
    assert c.get("/api/nodetypes/table-columns", params={"table": "only.two"}).status_code == 400
    r = c.get("/api/nodetypes/table-columns", params={"table": "a.b.c"})
    assert r.status_code == 400 and "a.b.c" in r.json()["error"]


def test_only_who_may_add_a_nodetype_can_read_columns():
    import pytest
    import test_levels
    from backend.service import Forbidden
    from mdm.sources import DemoSourceReader
    s = test_levels.svc.__wrapped__()   # the services with one group per permission level
    s.sources = DemoSourceReader()
    with pytest.raises(Forbidden):
        s.nodetype_table_columns(test_levels.who("Reader"), "a.b.c")


def test_a_nodetype_is_created_under_the_chosen_parent():
    import test_levels
    from mdm.hierarchy import RuleError
    from mdm.model import K
    from mdm.uid import to_uid
    import pytest
    s = test_levels.svc.__wrapped__()
    admin = test_levels.ADMIN
    ref = next(n for n in s.repo.search("Reference Data", 10) if n["name"] == "Reference Data")["uid"]   # no rules
    uid = s.create_node_type(admin, ref, "Country Extra", "box", [{"name": "ISO3", "base": "String"}], [])["uid"]
    assert s.repo.get(uid)["parent_uid"] == ref
    assert s._cat().type_uid("Country Extra") == uid        # found as a NodeType outside Model / NodeTypes too
    uid2 = s.create_node_type(admin, None, "In Types Folder", "box", [], [])["uid"]
    assert s.repo.get(uid2)["parent_uid"] == K.MODEL_NODE_TYPES
    with pytest.raises(RuleError, match="not allowed"):   # Countries allows Country children only
        s.create_node_type(admin, to_uid(2030), "Nope", "box", [], [])
