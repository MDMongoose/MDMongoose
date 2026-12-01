"""Configure Load: Keys are several columns; the mapping is one SQL expression per property of the Record Type."""
import os
import sys
from pathlib import Path

import pytest

os.environ["MDM_LOCAL"] = "1"
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "app")]

from mdm import load  # noqa: E402
from mdm.hierarchy import RuleError  # noqa: E402
from mdm.sources import SqlSourceReader  # noqa: E402
from test_features import ALICE, KNA1, svc  # noqa: E402,F401


def test_entries_old_and_new():
    assert load.parse_mapping_entry("upper(trim(NAME1)) => Legal Name") == ("upper(trim(NAME1))", "Legal Name")
    assert load.parse_mapping_entry("NAME1 || '|' || ORT01 => Label") == ("NAME1 || '|' || ORT01", "Label")
    # earlier versions: "<column> => <property> | <transform>"
    assert load.parse_mapping_entry("NAME1 => Legal Name | trim()") == ("trim(NAME1)", "Legal Name")
    assert load.parse_mapping_entry("First Name => First | upper()") == ("upper(`First Name`)", "First")
    assert load.parse_mapping_entry("LAND1 => Country | —") == ("LAND1", "Country")
    assert load.mapping_entry(" lower(SMTP_ADDR) ", "Email") == "lower(SMTP_ADDR) => Email"


def test_map_rows_columns_and_expressions():
    cfg = {"mapping": [("NAME1", "Name"), ("upper(trim(LAND1))", "Country"), ("NAME1 || ' / ' || ORT01", "Label"),
                       ("`First Name`", "First")]}
    rows = [{"NAME1": "Acme", "LAND1": " de ", "ORT01": "Berlin", "First Name": "Ann"},
            {"NAME1": "Beta", "LAND1": None, "ORT01": "Wien", "First Name": None}]
    assert load.map_rows(cfg, rows) == [
        {"Name": "Acme", "Country": "DE", "Label": "Acme / Berlin", "First": "Ann"},
        {"Name": "Beta", "Country": None, "Label": "Beta / Wien", "First": None}]
    assert load.map_rows({"mapping": []}, rows) == [{}, {}]      # nothing mapped, nothing loaded
    with pytest.raises(ValueError, match="mapping of Bad"):
        load.map_rows({"mapping": [("no_such_col + 1", "Bad")]}, rows)


def test_config_rows_are_the_record_type_properties(svc):  # noqa: F811
    cfg = svc.load_config(ALICE, KNA1)
    assert [m["property"] for m in cfg["mapping"]] == ["KUNNR", "NAME1", "LAND1", "ORT01", "STCEG", "TELF1", "SMTP_ADDR"]
    assert all(m["expression"] == m["property"] for m in cfg["mapping"]) and cfg["mapping_saved"]   # demo: 1:1
    assert "transforms" not in cfg
    rt = next(t for t in cfg["record_types"] if t["name"] == "kna1Record")
    assert rt["props"][0] == "KUNNR"
    assert not any(t["name"] == "Record" for t in cfg["record_types"])   # system properties only: not a choice


def test_save_keeps_record_type_properties_with_an_expression(svc):  # noqa: F811
    cfg = svc.load_config(ALICE, KNA1)
    rows = {m["property"]: dict(m, expression="") for m in cfg["mapping"]}
    rows["NAME1"]["expression"] = "upper(NAME1)"
    rows["LAND1"]["expression"] = "LAND1"
    body = dict(cfg, keys=["KUNNR", "LAND1"], mapping=list(rows.values()) + [{"property": "Invented", "expression": "1"}])
    svc.save_load_config(ALICE, KNA1, body)
    p = svc.repo.get(KNA1)["properties"]
    assert p["Column Mapping"] == ["upper(NAME1) => NAME1", "LAND1 => LAND1"]   # empty rows and unknown ones: not saved
    assert p["Keys"] == ["KUNNR", "LAND1"]
    again = svc.load_config(ALICE, KNA1)
    assert again["mapping_saved"] and {m["property"]: m["expression"] for m in again["mapping"]}["NAME1"] == "upper(NAME1)"
    assert again["keys"] == ["KUNNR", "LAND1"]


def test_saved_mappings_the_record_type_lost_are_listed(svc):  # noqa: F811
    t = svc.repo.get(KNA1)
    svc.repo.upsert([dict(t, properties={**t["properties"], "Column Mapping": ["NAME1 => NAME1", "X => Gone"]})], "t")
    assert svc.load_config(ALICE, KNA1)["mapping_dropped"] == ["Gone"]


def test_preview_shows_a_wrong_expression_clearly(svc):  # noqa: F811
    cfg = svc.load_config(ALICE, KNA1)
    cfg["mapping"][1]["expression"] = "NAME1 +"   # NAME1
    with pytest.raises(RuleError, match="preview failed"):
        svc.load_preview(ALICE, KNA1, cfg)


class Warehouse:
    def __init__(self):
        self.sql = None

    def query(self, sql, params=None):
        self.sql = sql
        return [{"A": "x", "__mdm_m0": "X", "__mdm_m1": None}]


def test_the_warehouse_computes_the_expressions_for_the_preview():
    w = Warehouse()
    cols, rows, vals = SqlSourceReader(w).sample_mapped("c.s.t", ["upper(A)", "B || 'z'"], 10)
    assert "CAST((upper(A)) AS STRING) AS `__mdm_m0`" in w.sql and w.sql.endswith("FROM `c`.`s`.`t` LIMIT 10")
    assert cols == ["A"] and rows == [{"A": "x"}] and vals == [["X", None]]


def test_the_load_job_maps_with_the_same_expressions():
    pyspark = pytest.importorskip("pyspark")  # noqa: F841
    from pyspark.sql import SparkSession
    from mdm.load_spark import prepare_changes
    spark = SparkSession.builder.master("local[1]").config("spark.ui.enabled", "false").getOrCreate()
    df = spark.createDataFrame([("1", "Acme", " de ", "Ann")], ["KUNNR", "NAME1", "LAND1", "First Name"])
    cfg = {"keys": ["KUNNR"], "name_expression": "", "mapping": [
        ("NAME1", "Name"), ("upper(trim(LAND1))", "Country"), ("`First Name`", "First"),
        load.parse_mapping_entry("NAME1 => Legal | upper()")]}
    row = prepare_changes(df, cfg, incremental=False).collect()[0]
    assert row["source_key"] == "1"
    assert dict(row["props"]) == {"Name": "Acme", "Country": "DE", "First": "Ann", "Legal": "ACME"}
    empty = prepare_changes(df, dict(cfg, mapping=[]), incremental=False).collect()[0]
    assert dict(empty["props"]) == {}                                        # nothing mapped, nothing loaded


def test_without_a_record_type_nothing_is_loaded(svc):  # noqa: F811
    from test_features import source_rows
    cfg = svc.load_config(ALICE, KNA1)
    svc.save_load_config(ALICE, KNA1, dict(cfg, record_type=None))
    t = svc.repo.get(KNA1)
    assert t["properties"]["Record Type"] is None
    again = svc.load_config(ALICE, KNA1)
    assert again["record_type"] is None and again["mapping"] == []
    before = len(svc.repo.children(KNA1))
    res = load.merge_records(svc.repo, t, source_rows("src_sap_kna1"))
    assert res["skipped"].startswith("no Record Type") and len(svc.repo.children(KNA1)) == before


def test_upgrade_maps_old_tables_1_to_1(svc):  # noqa: F811
    t = svc.repo.get(KNA1)
    props = {k: v for k, v in t["properties"].items() if k != "Column Mapping"}
    svc.repo.upsert([dict(t, properties=props)], "t")   # as saved by an earlier version: no mapping
    notes = load.explicit_mappings(svc.repo, lambda name: ["KUNNR", "NAME1", "LAND1", "EXTRA"])
    assert any("kna1" in n and "3 of 7" in n for n in notes)
    assert svc.repo.get(KNA1)["properties"]["Column Mapping"] == ["KUNNR => KUNNR", "NAME1 => NAME1", "LAND1 => LAND1"]
    assert not any("kna1" in n for n in load.explicit_mappings(svc.repo, lambda name: []))   # done once
