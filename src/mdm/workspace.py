"""The Databricks identity MDMongoose acts as when it calls Databricks APIs (jobs, files, users, the SQL warehouse).

  - Jobs and pipelines: their run identity — the deployer, or the service principal in `run_as` (databricks.yml).
  - The app: its own service principal (created by Databricks Apps), unless the target names a service principal
    (databricks.yml `service_principal`, dev / uat / prod): then the app signs in as that one with its OAuth secret
    (app/backend/core/config.py), and everything it does in Databricks is done as that service principal.

Everything goes through client(), so the switch is made in one place.
"""

from __future__ import annotations

import threading

_client = None
_lock = threading.Lock()
IDENTITY = ""   # the named service principal's application id, when the app signed in as it


def client():
    """The WorkspaceClient to use: the named service principal's once use_service_principal() ran, else the
    default credentials of the environment (the app's own service principal, or the job's run identity)."""
    if _client is not None:
        return _client
    from databricks.sdk import WorkspaceClient
    return WorkspaceClient()


def use_service_principal(client_id: str, client_secret: str, host: str | None = None):
    """From now on act as the service principal `client_id` (OAuth machine-to-machine). Returns its client."""
    global _client, IDENTITY
    from databricks.sdk import WorkspaceClient
    w = WorkspaceClient(host=host, client_id=client_id, client_secret=client_secret, auth_type="oauth-m2m")
    with _lock:
        _client, IDENTITY = w, client_id
    return w


def reset() -> None:
    """Tests: back to the default credentials."""
    global _client, IDENTITY
    with _lock:
        _client, IDENTITY = None, ""
