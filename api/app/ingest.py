"""Frontera de entrada: verifica, deduplica y persiste antes de responder 202."""
import hashlib
import json
import re
from uuid import UUID

import asyncpg
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from .security import SignatureError, mask_headers, verify

router = APIRouter()
MAX_REJECTIONS = 500
# Sin puntos: el punto separa las partes del texto firmado.
EVENT_ID = re.compile(r"[A-Za-z0-9_:\-]{1,255}")


async def read_limited(request: Request, limit: int) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            raise HTTPException(413, "body_too_large")
    return bytes(body)


def parse_json(raw: bytes) -> str:
    """Devuelve el texto exacto recibido si es JSON válido; si no, lanza ValueError."""
    text = raw.decode("utf-8")
    try:
        json.loads(text)
    except RecursionError as e:
        raise ValueError("demasiados niveles") from e
    return text


@router.post("/ingest/{source_id}")
async def ingest(source_id: str, request: Request):
    try:
        return await _ingest(source_id, request)
    except asyncpg.ForeignKeyViolationError:  # un Reset borró el original mientras se registraba la copia
        raise HTTPException(503, "retry", headers={"retry-after": "1"}) from None


async def _ingest(source_id: str, request: Request):
    pool, s = request.app.state.pool, request.app.state.settings
    try:
        sid = UUID(source_id)
    except ValueError:
        raise HTTPException(404, "unknown_source") from None
    src = await pool.fetchrow(
        """SELECT s.id, s.workspace_id, s.secret, ep.id AS endpoint_id
           FROM sources s JOIN endpoints ep ON ep.source_id = s.id WHERE s.id = $1""", sid)
    if not src:
        raise HTTPException(404, "unknown_source")
    raw = await read_limited(request, s.max_body_bytes)

    async def reject(status: int, reason: str):
        await pool.execute(
            """INSERT INTO ingest_rejections (workspace_id, source_id, reason) SELECT $1, $2, $3
               WHERE (SELECT count(*) FROM ingest_rejections WHERE workspace_id = $1) < $4""",
            src["workspace_id"], sid, reason, MAX_REJECTIONS)
        return JSONResponse({"detail": reason}, status)

    try:
        msg_id = verify(src["secret"], request.headers, raw)
    except SignatureError as e:
        return await reject(401, e.reason)
    if not EVENT_ID.fullmatch(msg_id):
        return await reject(400, "invalid_event_id")
    try:
        text = parse_json(raw)
    except ValueError:
        return await reject(400, "invalid_json")

    digest = hashlib.sha256(raw).hexdigest()
    async with pool.acquire() as conn, conn.transaction():
        if await conn.fetchval("SELECT count(*) FROM events WHERE workspace_id = $1",
                               src["workspace_id"]) >= s.max_events_per_workspace:
            raise HTTPException(429, "workspace_event_limit")
        # El índice único decide quién llegó primero, incluso con peticiones simultáneas.
        event_id = await conn.fetchval(
            """INSERT INTO events (workspace_id, source_id, endpoint_id, external_event_id, headers, body, payload_hash, status)
               VALUES ($1,$2,$3,$4,$5,$6,$7,'queued')
               ON CONFLICT (source_id, external_event_id) WHERE duplicate_of IS NULL DO NOTHING RETURNING id""",
            src["workspace_id"], sid, src["endpoint_id"], msg_id, mask_headers(request.headers), text, digest)
        if event_id:
            return JSONResponse({"event_id": str(event_id), "status": "queued"}, 202)
        dup = await conn.fetchrow(
            """INSERT INTO events (workspace_id, source_id, endpoint_id, external_event_id, headers, body, payload_hash,
                 status, duplicate_of, payload_mismatch)
               SELECT $1,$2,$3,$4,$5,$6,$7,'duplicate', o.id, o.payload_hash <> $7 FROM events o
               WHERE o.source_id = $2 AND o.external_event_id = $4 AND o.duplicate_of IS NULL
               RETURNING id, duplicate_of, payload_mismatch""",
            src["workspace_id"], sid, src["endpoint_id"], msg_id, mask_headers(request.headers), text, digest)
    if not dup:  # el original se borró justo entre las dos consultas (Reset)
        raise HTTPException(503, "retry", headers={"retry-after": "1"})
    return {"event_id": str(dup["id"]), "status": "duplicate", "duplicate_of": str(dup["duplicate_of"]),
            "payload_mismatch": dup["payload_mismatch"]}
