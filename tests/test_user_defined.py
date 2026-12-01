"""A property a dialog changes becomes UserDefined (a load or a golden-record run does not overwrite it)."""
from test_features import ALICE, KNA1, RULE, svc  # noqa: F401
from mdm.model import K


def ud(s, uid):
    return s.repo.get(uid).get("user_defined") or {}


def test_configure_load_marks_only_what_it_changed(svc):  # noqa: F811
    cfg = svc.load_config(ALICE, KNA1)
    svc.save_load_config(ALICE, KNA1, dict(cfg, keys=["KUNNR", "LAND1"], schedule="0 3 * * *"))
    flags = ud(svc, KNA1)
    assert flags.get("Keys") and flags.get("Schedule")
    assert not flags.get("Table Name") and not flags.get("Column Mapping")   # saved unchanged
    assert not any(k.startswith("_") for k in flags)


def test_edit_marks_manual_nodes_too(svc):  # noqa: F811
    uid = svc.add_child(ALICE, K.REFERENCE_DATA, "My folder", [], {"Icon": "flag"})["uid"]
    assert ud(svc, uid) == {}                                          # Add Child: only what is checked
    svc.edit(ALICE, uid, {"Max Child Depth": 3})
    assert ud(svc, uid).get("Max Child Depth") is True                  # Edit: a changed value is the user's


def test_add_child_marks_only_the_checked_properties(svc):  # noqa: F811
    uid = svc.add_child(ALICE, K.REFERENCE_DATA, "Checked", [], {"Icon": "flag", "Max Child Depth": 2},
                        {"Icon": True, "Max Child Depth": False, "Not A Property": True})["uid"]
    assert ud(svc, uid) == {"Icon": True}


def test_edit_keeps_a_switch_turned_off_before_saving(svc):  # noqa: F811
    uid = svc.add_child(ALICE, K.REFERENCE_DATA, "Switch", [], {})["uid"]
    svc.edit(ALICE, uid, {"Icon": "flag", "Max Child Depth": 4}, None, {"Icon": True, "Max Child Depth": False})
    assert ud(svc, uid) == {"Icon": True}
    svc.edit(ALICE, uid, {}, None, {"Icon": False})                      # only the switch
    assert ud(svc, uid) == {}


def test_survivorship_editor_marks_changed_rules(svc):  # noqa: F811
    ed = svc.rule_editor(ALICE, RULE)
    rules = ed["rules"]
    rules[0] = dict(rules[0], ignore_empty=not rules[0].get("ignore_empty", True))
    svc.save_rule(ALICE, RULE, {"rules": rules})
    kids = {c["properties"].get("Property"): c for c in svc.repo.children(RULE)}
    changed = kids[rules[0]["property"]]
    assert (changed.get("user_defined") or {}).get("Ignore Empty") is True
    other = kids[rules[1]["property"]]
    assert not (other.get("user_defined") or {}).get("Ignore Empty")


def test_unchanged_dialog_save_marks_nothing(svc):  # noqa: F811
    before = dict(ud(svc, KNA1))
    svc.save_load_config(ALICE, KNA1, svc.load_config(ALICE, KNA1))
    assert ud(svc, KNA1) == before
