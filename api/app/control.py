"""API de la consola: inspección, replay, descarte, pausa y auditoría."""
import asyncio
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import AfterValidator, BaseModel, Field, StringConstraints

from . import demo
from .ingest import parse_json

MAX_BATCH = 500


def storable(text: str) -> str:
    """PostgreSQL no guarda NUL ni sustitutos Unicode sueltos."""
    if "\0" in text:
        raise ValueError("NUL")
    text.encode("utf-8")  # UnicodeEncodeError es un ValueError
    return text


Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300), AfterValidator(storable)]
Status = Literal["queued", "delivering", "delivered", "dlq", "duplicate", "discarded"]


async def workspace(request: Request) -> UUID:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    ws = None
    if scheme.lower() == "bearer" and token:
        ws = await request.app.state.pool.fetchval(
            "SELECT id FROM workspaces WHERE token_hash = $1 AND created_at > now() - make_interval(hours => $2)",
            demo.token_hash(token), request.app.state.settings.workspace_ttl_hours)
    if not ws:
        raise HTTPException(401, "invalid_token")
    return ws


WS = Annotated[UUID, Depends(workspace)]
public = APIRouter(prefix="/api")
router = APIRouter(prefix="/api")


class ReplayIn(BaseModel):
    payload: Annotated[str, AfterValidator(storable)] | None = None
    reason: Reason | None = None
    dry_run: bool = False


class BatchIn(BaseModel):
    source_id: UUID | None = None
    error_class: Literal["transient", "permanent"] | None = None
    dry_run: bool = False


class DiscardIn(BaseModel):
    reason: Reason


class EndpointIn(BaseModel):
    paused: bool | None = None
    behavior: Literal["healthy", "down", "slow", "rate_limited"] | None = None
    rate_per_second: float | None = Field(None, ge=0.1, le=100)
    url: str | None = Field(None, max_length=2000)


class TrafficIn(BaseModel):
    scenario: demo.Scenario = "mixed"
    source_id: UUID | None = None
    count: int = Field(1, ge=1, le=50)


async def audit(conn, s, ws: UUID, action: str, event_id: UUID | None = None, **detail) -> None:
    # Toda acción pasa por aquí, así que este tope también limita replays, revisiones y simulaciones.
    if await conn.fetchval("SELECT count(*) FROM audit_log WHERE workspace_id = $1", ws) >= s.max_actions_per_workspace:
        raise HTTPException(429, "workspace_action_limit")
    await conn.execute("INSERT INTO audit_log (workspace_id, action, event_id, detail) VALUES ($1,$2,$3,$4)",
                       ws, action, event_id, detail)


def client_ip(request: Request) -> str:
    """Cada proxy agrega la IP que vio al final de la lista; lo anterior lo puede inventar el cliente."""
    s = request.app.state.settings
    if s.client_ip_header and (ip := request.headers.get(s.client_ip_header)):
        return ip.strip()
    hops = [h.strip() for h in ",".join(request.headers.getlist("x-forwarded-for")).split(",") if h.strip()]
    n = s.trusted_proxies
    if n and len(hops) >= n:
        return hops[-n]
    return request.client.host if request.client else "?"


@public.post("/workspaces", status_code=201)
async def new_workspace(request: Request):
    st = request.app.state
    if not st.limiter.allow(client_ip(request)):
        raise HTTPException(429, "too_many_workspaces")
    if await st.pool.fetchval("SELECT count(*) FROM workspaces") >= st.settings.max_workspaces:
        raise HTTPException(503, "demo_full")
    return {"token": await demo.create_workspace(st.pool, st.settings)}


@router.get("/sources")
async def sources(request: Request, ws: WS):
    rows = await request.app.state.pool.fetch(
        """SELECT s.id, s.name, s.event_type, s.secret, jsonb_build_object('id', ep.id, 'name', ep.name, 'url', ep.url,
             'behavior', ep.behavior, 'paused', ep.paused, 'rate_per_second', ep.rate_per_second,
             'waiting', (SELECT count(*) FROM events e WHERE e.endpoint_id = ep.id AND e.status IN ('queued','delivering')),
             'recoverable', (SELECT count(*) FROM events e WHERE e.workspace_id = $1 AND e.endpoint_id = ep.id
                AND e.status = 'dlq' AND e.error_class = 'transient')) AS endpoint
           FROM sources s JOIN endpoints ep ON ep.source_id = s.id WHERE s.workspace_id = $1 ORDER BY s.position""", ws)
    return [dict(r) for r in rows]


@router.patch("/endpoints/{endpoint_id}")
async def update_endpoint(endpoint_id: UUID, body: EndpointIn, request: Request, ws: WS):
    changes = body.model_dump(exclude_none=True)
    if not changes:
        raise HTTPException(422, "nothing_to_change")
    if "url" in changes:
        if not request.app.state.settings.allow_custom_targets:
            raise HTTPException(403, "custom_targets_disabled")
        if urlsplit(changes["url"]).scheme not in ("http", "https"):
            raise HTTPException(422, "invalid_url")
    async with request.app.state.pool.acquire() as conn, conn.transaction():
        # Las columnas salen de los campos de EndpointIn, nunca del texto del cliente.
        sets = ", ".join(f"{c} = ${i}" for i, c in enumerate(changes, 3))
        name = await conn.fetchval(f"UPDATE endpoints SET {sets} WHERE id = $1 AND workspace_id = $2 RETURNING name",
                                   endpoint_id, ws, *changes.values())
        if not name:
            raise HTTPException(404)
        await audit(conn, request.app.state.settings, ws, "endpoint_update", endpoint=name, **changes)
    return {"ok": True}


@router.get("/events")
async def list_events(request: Request, ws: WS, status: Status | None = None, source_id: UUID | None = None,
                      q: Annotated[str, Query(max_length=255)] = "", before: Annotated[int | None, Query(ge=0, le=2**63 - 1)] = None,
                      limit: Annotated[int, Query(ge=1, le=100)] = 50):
    rows = await request.app.state.pool.fetch(
        """SELECT e.id, e.seq, e.external_event_id, s.name AS source, e.status, e.attempt_count, e.cycle_attempts, e.error_class,
             e.error_type, e.payload_mismatch, e.revision_no, e.replay_job_id IS NOT NULL AS replayed,
             CASE WHEN e.status = 'queued' THEN e.due_at END AS next_attempt_at, e.created_at
           FROM events e JOIN sources s ON s.id = e.source_id
           WHERE e.workspace_id = $1 AND ($2::text IS NULL OR e.status = $2) AND ($3::uuid IS NULL OR e.source_id = $3)
             AND ($4 = '' OR position(lower($4) IN lower(e.external_event_id)) > 0) AND ($5::bigint IS NULL OR e.seq < $5)
           ORDER BY e.seq DESC LIMIT $6""", ws, status, source_id, q.replace("\0", ""), before, limit + 1)
    items = [dict(r) for r in rows[:limit]]
    return {"items": items, "next": items[-1]["seq"] if len(rows) > limit else None}


@router.get("/events/{event_id}")
async def get_event(event_id: UUID, request: Request, ws: WS):
    pool = request.app.state.pool
    e = await pool.fetchrow(
        """SELECT e.*, s.name AS source, ep.name AS endpoint FROM events e JOIN sources s ON s.id = e.source_id
           JOIN endpoints ep ON ep.id = e.endpoint_id WHERE e.id = $1 AND e.workspace_id = $2""", event_id, ws)
    if not e:
        raise HTTPException(404)
    attempts = await pool.fetch("SELECT * FROM delivery_attempts WHERE event_id = $1 ORDER BY attempt_no", event_id)
    revisions = await pool.fetch("SELECT * FROM event_revisions WHERE event_id = $1 ORDER BY revision_no", event_id)
    hidden = {"lease_token", "workspace_id"}
    return {k: v for k, v in e.items() if k not in hidden} | {
        "attempts": [{k: v for k, v in a.items() if k not in hidden} for a in attempts],
        "revisions": [dict(r) for r in revisions]}


async def _reachable(url: str) -> bool:
    parts = urlsplit(url)
    try:
        async with asyncio.timeout(2):
            _, w = await asyncio.open_connection(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80))
        w.close()
        return True
    except (OSError, TimeoutError, ValueError):
        return False


async def _endpoint_checks(rows) -> list[dict]:
    """Comprueba pausa y conexión TCP. No envía el evento: el receptor podría procesarlo."""
    up = await asyncio.gather(*(_reachable(r["url"]) for r in rows))
    return [{"name": n, "ok": ok, "endpoint": r["name"]} for r, u in zip(rows, up)
            for n, ok in (("destino activo", not r["paused"]), ("destino accesible", u))]


REQUEUE = """status = 'queued', due_at = now(), cycle_attempts = 0, error_class = NULL, error_type = NULL,
             replay_job_id = $1, updated_at = now()"""


@router.post("/events/{event_id}/replay")
async def replay_one(event_id: UUID, body: ReplayIn, request: Request, ws: WS):
    pool, s = request.app.state.pool, request.app.state.settings
    if body.payload is not None:
        if not body.reason:
            raise HTTPException(422, "reason_required")
        raw = body.payload.encode()
        if len(raw) > s.max_body_bytes:
            raise HTTPException(413, "body_too_large")
        try:
            parse_json(raw)
        except ValueError:
            raise HTTPException(422, "invalid_json") from None
    detail = {"reason": body.reason, "edited": body.payload is not None, "dry_run": body.dry_run}
    async with pool.acquire() as conn, conn.transaction():
        # El bloqueo hace que dos clics simultáneos produzcan un solo replay.
        e = await conn.fetchrow(
            """SELECT e.status, e.attempt_count, e.error_class, e.revision_no, ep.name, ep.url, ep.paused FROM events e
               JOIN endpoints ep ON ep.id = e.endpoint_id WHERE e.id = $1 AND e.workspace_id = $2 FOR UPDATE OF e""",
            event_id, ws)
        if not e:
            raise HTTPException(404)
        if e["status"] not in ("dlq", "delivered"):
            raise HTTPException(409, "not_replayable")
        if e["attempt_count"] >= s.max_attempts_per_event:
            raise HTTPException(409, "attempt_limit")
        job = await conn.fetchval(
            "INSERT INTO replay_jobs (workspace_id, filter_query, dry_run, total_matched) VALUES ($1,$2,$3,1) RETURNING id",
            ws, {"event_id": str(event_id)}, body.dry_run)
        await audit(conn, s, ws, "replay", event_id, job_id=str(job), **detail)
        if not body.dry_run:
            revision = e["revision_no"]
            if body.payload is not None:
                revision += 1
                await conn.execute("INSERT INTO event_revisions (event_id, revision_no, body, reason) VALUES ($1,$2,$3,$4)",
                                   event_id, revision, body.payload, body.reason)
            await conn.execute(f"UPDATE events SET {REQUEUE}, revision_no = $3 WHERE id = $2", job, event_id, revision)
            return JSONResponse({"job_id": str(job), "dry_run": False, "total_matched": 1}, 202)
    return {"job_id": str(job), "dry_run": True, "total_matched": 1, "checks": await _endpoint_checks([e]),
            "likely_to_fail": int(e["error_class"] == "permanent" and body.payload is None)}


@router.post("/replay-jobs")
async def replay_batch(body: BatchIn, request: Request, ws: WS):
    flt = body.model_dump(mode="json", exclude={"dry_run"}, exclude_none=True)
    s = request.app.state.settings
    async with request.app.state.pool.acquire() as conn, conn.transaction():
        rows = await conn.fetch(
            """SELECT id, endpoint_id, error_class FROM events WHERE workspace_id = $1 AND status = 'dlq'
                 AND ($2::uuid IS NULL OR source_id = $2) AND ($3::text IS NULL OR error_class = $3)
                 AND attempt_count < $5
               ORDER BY seq LIMIT $4 FOR UPDATE SKIP LOCKED""", ws, body.source_id, body.error_class, MAX_BATCH, s.max_attempts_per_event)
        job = await conn.fetchval(
            "INSERT INTO replay_jobs (workspace_id, filter_query, dry_run, total_matched) VALUES ($1,$2,$3,$4) RETURNING id",
            ws, flt, body.dry_run, len(rows))
        await audit(conn, s, ws, "replay_batch", job_id=str(job), filter=flt, total=len(rows), dry_run=body.dry_run)
        out = {"job_id": str(job), "dry_run": body.dry_run, "total_matched": len(rows)}
        if not body.dry_run:
            await conn.execute(f"UPDATE events SET {REQUEUE} WHERE id = ANY($2::uuid[])", job, [r["id"] for r in rows])
            return JSONResponse(out, 202)
        eps = await conn.fetch("SELECT name, url, paused FROM endpoints WHERE id = ANY($1::uuid[])",
                               list({r["endpoint_id"] for r in rows}))
    return out | {"checks": await _endpoint_checks(eps),
                  "likely_to_fail": sum(r["error_class"] == "permanent" for r in rows)}


@router.get("/replay-jobs")
async def replay_jobs(request: Request, ws: WS):
    return [dict(r) for r in await request.app.state.pool.fetch(
        """SELECT id, filter_query, triggered_by, dry_run, total_matched, succeeded, failed, created_at
           FROM replay_jobs WHERE workspace_id = $1 ORDER BY created_at DESC LIMIT 50""", ws)]


@router.post("/events/{event_id}/discard")
async def discard(event_id: UUID, body: DiscardIn, request: Request, ws: WS):
    async with request.app.state.pool.acquire() as conn, conn.transaction():
        status = await conn.fetchval("SELECT status FROM events WHERE id = $1 AND workspace_id = $2 FOR UPDATE", event_id, ws)
        if not status:
            raise HTTPException(404)
        if status != "dlq":
            raise HTTPException(409, "not_in_dlq")
        await conn.execute("UPDATE events SET status = 'discarded', updated_at = now() WHERE id = $1", event_id)
        await audit(conn, request.app.state.settings, ws, "discard", event_id, reason=body.reason)
    return {"ok": True}


@router.get("/audit")
async def audit_log(request: Request, ws: WS):
    return [dict(r) for r in await request.app.state.pool.fetch(
        """SELECT a.id, a.actor, a.action, a.event_id, e.external_event_id, a.detail, a.created_at
           FROM audit_log a LEFT JOIN events e ON e.id = a.event_id
           WHERE a.workspace_id = $1 ORDER BY a.id DESC LIMIT 100""", ws)]


@router.get("/rejections")
async def rejections(request: Request, ws: WS):
    return [dict(r) for r in await request.app.state.pool.fetch(
        """SELECT r.id, s.name AS source, r.reason, r.created_at FROM ingest_rejections r JOIN sources s ON s.id = r.source_id
           WHERE r.workspace_id = $1 ORDER BY r.id DESC LIMIT 100""", ws)]


@router.get("/metrics")
async def metrics(request: Request, ws: WS):
    r = await request.app.state.pool.fetchrow(
        """SELECT count(*) AS received,
             count(*) FILTER (WHERE status IN ('queued','delivering')) AS queued,
             count(*) FILTER (WHERE status = 'delivered') AS delivered, count(*) FILTER (WHERE status = 'dlq') AS dlq,
             count(*) FILTER (WHERE status = 'duplicate') AS duplicates, count(*) FILTER (WHERE status = 'discarded') AS discarded,
             (SELECT count(*) FROM ingest_rejections WHERE workspace_id = $1) AS rejected,
             (SELECT count(*) FROM delivery_attempts WHERE workspace_id = $1) AS attempts,
             (SELECT percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) FROM delivery_attempts WHERE workspace_id = $1) AS p95_ms
           FROM events WHERE workspace_id = $1""", ws)
    settled = r["delivered"] + r["dlq"] + r["discarded"]
    return dict(r) | {"delivery_rate": r["delivered"] / settled if settled else None}


@router.post("/demo/traffic")
async def traffic(body: TrafficIn, request: Request, ws: WS):
    st = request.app.state
    rows = await st.pool.fetch(
        "SELECT id, event_type, secret FROM sources WHERE workspace_id = $1 AND ($2::uuid IS NULL OR id = $2) ORDER BY position",
        ws, body.source_id)
    if not rows:
        raise HTTPException(404)
    return {"responses": await demo.generate_traffic(st.loopback, rows, body.scenario, body.count)}


@router.post("/reset")
async def reset(request: Request, ws: WS):
    await demo.reset_workspace(request.app.state.pool, request.app.state.settings, ws)
    return {"ok": True}


@router.get("/stream")
async def stream(request: Request, ws: WS):
    """SSE: avisa que algo cambió; la consola vuelve a pedir lo que esté mostrando."""
    hub = request.app.state.hub
    signal = hub.subscribe(str(ws))
    if signal is None:
        raise HTTPException(429, "too_many_streams")

    async def body():
        try:
            yield "event: ready\ndata: {}\n\n"
            while True:
                try:
                    async with asyncio.timeout(15):
                        await signal.wait()
                    signal.clear()
                    yield "event: change\ndata: {}\n\n"
                    await asyncio.sleep(0.25)  # agrupa ráfagas
                except TimeoutError:
                    yield ": sigue vivo\n\n"
        finally:
            hub.unsubscribe(str(ws), signal)

    return StreamingResponse(body(), media_type="text/event-stream",
                             headers={"cache-control": "no-cache", "x-accel-buffering": "no"})
