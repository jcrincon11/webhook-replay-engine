import asyncio
import json
import os
import socket
import time

import httpx
import pytest
import uvicorn

from app.config import Settings
from app.main import create_app
from app.security import sign
from app.worker import Worker

DB = os.getenv("TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:5441/wre_test")


class Harness:
    """Servidor HTTP real + PostgreSQL real; el worker avanza paso a paso."""

    def __init__(self, app, settings, url):
        self.app, self.settings, self.url = app, settings, url
        self.pool = app.state.pool
        self.http = httpx.AsyncClient(base_url=url, trust_env=False, timeout=15)
        self.worker = Worker(self.pool, settings)

    async def visitor(self):
        r = await self.http.post("/api/workspaces")
        assert r.status_code == 201, r.text
        v = Visitor(self, r.json()["token"])
        v.sources = (await v.get("/api/sources")).json()
        v.source = v.sources[0]
        return v

    async def drain(self, limit=60):
        n = 0
        while n < limit and await self.worker.step():
            n += 1
        return n

    async def close(self):
        await self.worker.close()
        await self.http.aclose()


class Visitor:
    def __init__(self, h, token):
        self.h, self.auth = h, {"authorization": f"Bearer {token}"}

    async def get(self, path, **params):
        return await self.h.http.get(path, params=params, headers=self.auth)

    async def post(self, path, body=None):
        return await self.h.http.post(path, json=body or {}, headers=self.auth)

    async def patch(self, path, body):
        return await self.h.http.patch(path, json=body, headers=self.auth)

    async def send(self, msg_id="msg_1", payload=None, *, raw=None, headers=None, ts=None):
        body = raw if raw is not None else json.dumps(payload or {"amount": 10}).encode()
        ts = ts or int(time.time())
        h = {"webhook-id": msg_id, "webhook-timestamp": str(ts),
             "webhook-signature": sign(self.source["secret"], msg_id, ts, body)}
        return await self.h.http.post(f"/ingest/{self.source['id']}", content=body, headers=h | (headers or {}))

    async def event(self, event_id):
        r = await self.get(f"/api/events/{event_id}")
        assert r.status_code == 200, r.text
        return r.json()

    async def behave(self, behavior):
        r = await self.patch(f"/api/endpoints/{self.source['endpoint']['id']}", {"behavior": behavior})
        assert r.status_code == 200, r.text


@pytest.fixture
async def make_harness():
    running = []

    async def make(**overrides):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        settings = Settings(**({
            "database_url": DB, "self_url": url, "run_worker": False, "backoff_base": 0,
            "delivery_timeout": 0.4, "default_rate": 1000, "max_attempts": 4,
            "workspaces_per_ip_hour": 1000,
        } | overrides))
        app = create_app(settings)
        server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="warning", proxy_headers=False, timeout_graceful_shutdown=1))
        task = asyncio.create_task(server.serve())
        while not server.started:
            if task.done():
                task.result()
                raise RuntimeError("el servidor no arrancó")
            await asyncio.sleep(0.01)
        await app.state.pool.execute("TRUNCATE workspaces CASCADE")
        h = Harness(app, settings, url)
        running.append((h, server, task))
        return h

    yield make
    for h, server, task in running:
        await h.close()
        server.should_exit = True
        await task


@pytest.fixture
async def h(make_harness):
    return await make_harness()


@pytest.fixture
async def v(h):
    return await h.visitor()
