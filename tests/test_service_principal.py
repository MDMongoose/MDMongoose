"""dev / uat / prod: the app acts as the service principal named in databricks.yml (OAuth secret from a secret scope);
free: the app's own identity. Jobs pass the names to the app through the mdm_core job's arguments."""
import base64
import os
import sys
import types
from pathlib import Path

import pytest

os.environ["MDM_LOCAL"] = "1"
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "app")]

from backend.core import config  # noqa: E402
from mdm import workspace  # noqa: E402

SP = "11111111-2222-3333-4444-555555555555"


class FakeClient:
    """databricks.sdk.WorkspaceClient: records how it was made; the own identity can read the secret."""
    made: list = []
    secrets_store = {("mdm-sp", "client-secret"): base64.b64encode(b"s3cret").decode()}
    fail_sign_in = False

    def __init__(self, **kw):
        self.kw = kw
        FakeClient.made.append(kw)
        store = FakeClient.secrets_store
        self.secrets = types.SimpleNamespace(
            get_secret=lambda scope, key: types.SimpleNamespace(value=store[(scope, key)]))
        self.current_user = types.SimpleNamespace(me=self._me)
        args = ["--catalog", "cat", "--core_schema", "mdm_core_uat", "--target", "uat", "--service_principal", SP,
                "--sp_secret_scope", "mdm-sp", "--sp_secret_key", "client-secret", "--action", "match"]
        task = types.SimpleNamespace(spark_python_task=types.SimpleNamespace(parameters=args))
        self.jobs = types.SimpleNamespace(get=lambda jid: types.SimpleNamespace(settings=types.SimpleNamespace(tasks=[task])))

    def _me(self):
        if FakeClient.fail_sign_in:
            raise RuntimeError("invalid_client")
        return types.SimpleNamespace(display_name="mdm-sp", user_name=SP)


@pytest.fixture
def sdk(monkeypatch):
    import databricks.sdk
    FakeClient.made, FakeClient.fail_sign_in = [], False
    monkeypatch.setattr(databricks.sdk, "WorkspaceClient", FakeClient)
    monkeypatch.setattr(config, "LOCAL", False)
    monkeypatch.setenv("MDM_CORE_JOB_ID", "42")
    for v in ("MDM_SERVICE_PRINCIPAL", "MDM_SP_SECRET_SCOPE", "MDM_SP_SECRET_KEY"):
        monkeypatch.delenv(v, raising=False)
    workspace.reset()
    yield
    workspace.reset()


def test_settings_come_from_the_mdm_core_job(sdk):
    kv = config._settings_from_jobs()
    assert kv["--service_principal"] == SP and kv["--sp_secret_scope"] == "mdm-sp"


def test_the_app_signs_in_as_the_named_service_principal(sdk):
    assert config._use_named_service_principal(config._settings_from_jobs()) == SP
    w = workspace.client()
    assert w.kw == {"host": None, "client_id": SP, "client_secret": "s3cret", "auth_type": "oauth-m2m"}
    assert config._workspace_client() is w            # warehouse, jobs, users: all as the named one
    assert workspace.IDENTITY == SP


def test_free_keeps_the_apps_own_identity(sdk):
    assert config._use_named_service_principal({"--service_principal": "", "--sp_secret_scope": ""}) == ""
    assert workspace.client().kw == {}                 # default credentials (the app's own service principal)


def test_a_missing_secret_or_scope_stops_the_app_with_a_clear_message(sdk):
    with pytest.raises(RuntimeError, match="sp_secret_scope"):
        config._use_named_service_principal({"--service_principal": SP})
    with pytest.raises(RuntimeError, match="cannot read the secret mdm-sp/other"):
        config._use_named_service_principal({"--service_principal": SP, "--sp_secret_scope": "mdm-sp",
                                             "--sp_secret_key": "other"})
    FakeClient.fail_sign_in = True
    with pytest.raises(RuntimeError, match="cannot sign in"):
        config._use_named_service_principal(config._settings_from_jobs())


def test_jobs_keep_their_run_identity(sdk):
    from mdm import pipeline_runs  # noqa: F401 - uses workspace.client(): the job's own credentials
    assert workspace.client().kw == {}


def test_the_bundle_passes_the_service_principal_to_the_app_and_init():
    jobs = (ROOT / "resources" / "jobs.yml").read_text()
    assert jobs.count('--service_principal, "${var.service_principal}"') == 2   # mdm_init and mdm_core
    assert '--sp_secret_scope, "${var.sp_secret_scope}"' in jobs
