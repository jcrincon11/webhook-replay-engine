import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import control, demo, ingest
from .config import Settings
from .db import connect, migrate
from .limits import BodyLimit
from .realtime import HourlyLimiter, Hub
from .worker import Worker

log = logging.getLogger("app")


async def _purge_loop(pool, settings):
    while True:
        try:
            await demo.purge_expired(pool, settings)
        except Exception:
            log.exception("falló la limpieza de espacios vencidos")
        await asyncio.sleep(3600)


def loopback_client(s: Settings) -> httpx.AsyncClient:
    # Uvicorn cierra las conexiones inactivas a los 5 s. El cliente las suelta antes para no reutilizar una ya cerrada.
    return httpx.AsyncClient(base_url=s.self_url, trust_env=False, timeout=15,
                             limits=httpx.Limits(keepalive_expiry=2))


def create_app(settings: Settings | None = None) -> FastAPI:
    s = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        pool = await connect(s.database_url)
        await migrate(pool)
        hub, ready, worker = Hub(s.database_url), asyncio.Event(), Worker(pool, s)
        loopback = loopback_client(s)
        app.state.pool, app.state.settings, app.state.hub = pool, s, hub
        app.state.loopback, app.state.limiter = loopback, HourlyLimiter(s.workspaces_per_ip_hour)
        tasks = [asyncio.create_task(hub.run(ready)), asyncio.create_task(_purge_loop(pool, s))]
        if s.run_worker:
            tasks.append(asyncio.create_task(worker.run()))
        await ready.wait()
        yield
        for t in tasks:
            t.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.gather(*tasks, return_exceptions=True)
        await worker.close()
        await loopback.aclose()
        await pool.close()

    app = FastAPI(title="Webhook Replay Engine", lifespan=lifespan)
    # El doble, porque un payload editado viaja como texto JSON y las comillas van escapadas.
    app.add_middleware(BodyLimit, limit=s.max_body_bytes * 2 + 4096)

    @app.exception_handler(RequestValidationError)
    async def invalid_input(_request, e: RequestValidationError):
        # Sin devolver el valor recibido: puede contener texto que no se puede codificar.
        fields = sorted({".".join(map(str, x["loc"])) for x in e.errors()})
        return JSONResponse({"detail": "invalid_input", "fields": [f.encode("utf-8", "replace").decode() for f in fields]}, 422)

    if s.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in s.cors_origins.split(",")],
                           allow_methods=["GET", "POST", "PATCH"], allow_headers=["authorization", "content-type"])

    @app.middleware("http")
    async def security_headers(request, call_next):
        response = await call_next(request)
        response.headers["x-content-type-options"] = "nosniff"
        response.headers["referrer-policy"] = "no-referrer"
        if not request.url.path.startswith("/docs"):  # Swagger carga su interfaz desde un CDN
            response.headers["content-security-policy"] = (
                "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                f"object-src 'none'; base-uri 'none'; frame-ancestors {s.frame_ancestors}")
        return response

    @app.get("/healthz")
    async def healthz():
        await app.state.pool.fetchval("SELECT 1")
        return {"ok": True}

    app.include_router(ingest.router)
    app.include_router(control.public)
    app.include_router(control.router)
    app.include_router(demo.router, include_in_schema=False)
    if Path(s.static_dir).is_dir():
        app.mount("/", StaticFiles(directory=s.static_dir, html=True))
    return app
