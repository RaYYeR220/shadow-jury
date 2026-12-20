"""The ASGI application: HTTP in, `Service.handle`, wait for durability, HTTP out."""
from __future__ import annotations

import json
import logging
import os

from .journal import Journal
from .planning import load_planner, policy_from_env
from .service import Page, Service

log = logging.getLogger("exposure")

JSON_HEADERS = [(b"content-type", b"application/json")]
INTERNAL = json.dumps({"error": {"code": "internal", "message": "internal error"}}).encode()


class App:
    def __init__(self, data_dir: str | None = None):
        self.data_dir = data_dir or os.environ.get("EXPOSURE_DATA", "/var/lib/exposure")
        self.service: Service | None = None

    def start(self) -> None:
        policy = policy_from_env()
        self.service = Service(Journal(self.data_dir), load_planner(), policy)
        log.info("ready: data in %s, PLANNER=%s", self.data_dir, policy)

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "lifespan":
            await self._lifespan(receive, send)
        elif scope["type"] == "http":
            await self._http(scope, receive, send)

    async def _lifespan(self, receive, send) -> None:
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                try:
                    self.start()
                except Exception as error:  # pylint: disable=broad-exception-caught
                    log.exception("start-up failed")
                    await send({"type": "lifespan.startup.failed", "message": str(error)})
                    return
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                if self.service is not None:
                    self.service.journal.close()
                await send({"type": "lifespan.shutdown.complete"})
                return

    async def _http(self, scope, receive, send) -> None:
        chunks = []
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunks.append(message.get("body", b""))
            if not message.get("more_body"):
                break
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        service = self.service
        try:
            status, payload = await service.handle_async(scope["method"], scope["path"],
                                             scope.get("query_string", b"").decode("latin-1"),
                                             headers, b"".join(chunks))
            await service.journal.wait()
            response_headers = JSON_HEADERS
            if payload is None:
                data = b""
            elif isinstance(payload, Page):         # not JSON (the dashboard)
                data, response_headers = payload.body, payload.headers
            elif isinstance(payload, bytes):        # already JSON (export)
                data = payload
            else:
                data = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        except Exception:  # pylint: disable=broad-exception-caught
            log.exception("%s %s failed", scope["method"], scope["path"])
            status, data, response_headers = 500, INTERNAL, JSON_HEADERS
        await send({"type": "http.response.start", "status": status,
                    "headers": [] if status == 204 else
                    response_headers + [(b"content-length", str(len(data)).encode())]})
        await send({"type": "http.response.body", "body": data})


app = App()
