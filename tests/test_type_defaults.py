"""Every NodeType can be added to an existing node, or used for a new one, and saved without other changes."""
import pytest

import test_levels
from mdm.model import K
from mdm.uid import to_uid


@pytest.fixture
def svc():
    return test_levels.svc.__wrapped__()


ADMIN = test_levels.ADMIN


def _ref(s):
    return next(n for n in s.repo.search("Reference Data", 10) if n["name"] == "Reference Data")["uid"]


def test_every_nodetype_saves_without_changes(svc):
    ref = _ref(svc)
    failed = []
    for t in svc._cat().types.values():
        uid = svc.add_child(ADMIN, ref, f"probe {t['name']}", [], {})["uid"]
        node = svc.repo.get(uid)
        for what, call in (("add the type", lambda: svc.edit(ADMIN, uid, {"Types": [*node["types"], t["uid"]]})),
                           ("save again", lambda: svc.edit(ADMIN, uid, {})),
                           ("new node", lambda: svc.add_child(ADMIN, ref, f"new {t['name']}", [t["uid"]], {}))):
            try:
                call()
            except Exception as e:  # noqa: BLE001
                failed.append(f"{t['name']} — {what}: {e}")
    assert failed == []


def test_export_defaults(svc):
    ref = _ref(svc)
    a = svc.add_child(ADMIN, ref, "Country Codes", [], {})["uid"]
    svc.edit(ADMIN, a, {"Types": [*svc.repo.get(a)["types"], K.NT_EXPORT]})
    p = svc.repo.get(a)["properties"]
    assert p["Export Type"] == to_uid(1384)          # CSV: nothing is created in the database before it runs
    assert p["Root Node"] == a                       # its own branch
    assert p["Object Name"] == "country_codes" and p["Location"].endswith("/country_codes.csv")
    b = svc.add_child(ADMIN, ref, "Country Codes", [K.NT_EXPORT], {})["uid"]   # same name: its own file
    assert svc.repo.get(b)["properties"]["Object Name"] == f"country_codes_{b.lower().replace('-', '_')}"
    svc.edit(ADMIN, a, {"Root Node": to_uid(2030)})   # set values stay
    assert svc.repo.get(a)["properties"]["Root Node"] == to_uid(2030)
