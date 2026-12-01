"""Background requests of the UI: preloads on hover. They must never slow down what a user clicks.

A request with the header `X-MDM-Background: 1`
  - runs only when one of the BACKGROUND_SLOTS (2) is free in this app instance; otherwise it is answered at
    once with 204 and the header X-MDM-Dropped, and the browser drops it — clicks and saves are never limited;
  - is cancelled when the browser gives up on it (the user moved on): its next SQL statement does not reach the
    warehouse (mdm.sqlrepo.CANCEL) and the request ends with 499.
"""

from __future__ import annotations

import asyncio
import json
import threading

from mdm.sqlrepo import CANCEL

BACKGROUND_SLOTS = 2
HEADER = b"x-mdm-background"


def is_background(scope) -> bool:
    return scope.get("type") == "http" and any(k == HEADER and v == b"1" for k, v in scope.get("headers") or [])


async def _answer(send, status: int, body: dict) -> None:
    data = json.dumps(body).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(data)).encode())]})
    await send({"type": "http.response.body", "body": data})


class BackgroundGuard:
    """Pure ASGI middleware (it needs the raw receive channel to notice a cancelled request)."""

    def __init__(self, app, slots: int = BACKGROUND_SLOTS):
        self.app = app
        self.slots = slots
        self.busy = 0
        self.served = self.dropped = self.cancelled = 0

    async def __call__(self, scope, receive, send):
        if not is_background(scope):
            return await self.app(scope, receive, send)
        if self.busy >= self.slots:   # dropped: 204 with a marker (a 4xx would show as an error in the browser)
            self.dropped += 1
            await send({"type": "http.response.start", "status": 204, "headers": [(b"x-mdm-dropped", b"1")]})
            await send({"type": "http.response.body", "body": b""})
            return
        self.busy += 1
        gone = threading.Event()
        token = CANCEL.set(gone)
        try:
            # the request body first, then watch the connection: http.disconnect = the browser cancelled it
            queued = []
            while True:
                m = await receive()
                if m["type"] == "http.disconnect":
                    gone.set()
                    self.cancelled += 1
                    return
                queued.append(m)
                if not m.get("more_body"):
                    break
            disconnected = asyncio.Event()

            async def replay():
                if queued:
                    return queued.pop(0)
                await disconnected.wait()
                return {"type": "http.disconnect"}

            async def watch():
                m = await receive()
                if m["type"] == "http.disconnect":
                    gone.set()
                    disconnected.set()

            watcher = asyncio.create_task(watch())
            started = False

            async def tracked_send(m):
                nonlocal started
                if m["type"] == "http.response.start":
                    started = True
                if gone.is_set():
                    return   # nobody listens any more
                await send(m)

            try:
                await self.app(scope, replay, tracked_send)
                self.served += 1
            except Exception as e:  # noqa: BLE001 - a cancelled request ends quietly
                from mdm.sqlrepo import Cancelled
                if isinstance(e, Cancelled) or gone.is_set():
                    self.cancelled += 1
                    if not started and not gone.is_set():
                        await _answer(send, 499, {"error": "cancelled"})
                    return
                raise
            finally:
                watcher.cancel()
        finally:
            CANCEL.reset(token)
            self.busy -= 1
