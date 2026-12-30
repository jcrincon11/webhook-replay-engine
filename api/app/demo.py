"""Modo demo: espacios por visitante, receptor simulado y generador de tráfico."""
import asyncio
import hashlib
import json
import random
import re
import secrets
import time
from collections import Counter
from typing import Literal
from uuid import UUID, uuid4

import asyncpg
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from .config import Settings
from .ingest import parse_json, read_limited
from .security import SignatureError, new_secret, sign, verify

router = APIRouter()
SOURCES = [
    ("Pasarela de pagos", "pago.aprobado", "Contabilidad"),
    ("ERP", "factura.emitida", "Facturación"),
    ("Firma electrónica", "documento.firmado", "Radicación"),
]
Scenario = Literal["mixed", "healthy", "duplicate", "flaky", "slow_once", "schema_error", "invalid_signature", "expired"]


def token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


async def create_workspace(pool: asyncpg.Pool, s: Settings) -> str:
    token = secrets.token_urlsafe(32)
    async with pool.acquire() as conn, conn.transaction():
        ws = await conn.fetchval("INSERT INTO workspaces (token_hash) VALUES ($1) RETURNING id", token_hash(token))
        for i, (name, event_type, destination) in enumerate(SOURCES):
            sid = await conn.fetchval(
                "INSERT INTO sources (workspace_id, position, name, event_type, secret) VALUES ($1,$2,$3,$4,$5) RETURNING id",
                ws, i, name, event_type, new_secret())
            ep = uuid4()
            await conn.execute(
                "INSERT INTO endpoints (id, workspace_id, source_id, name, url, rate_per_second) VALUES ($1,$2,$3,$4,$5,$6)",
                ep, ws, sid, destination, sim_url(s, ep), s.default_rate)
    return token


def sim_url(s: Settings, endpoint_id: UUID) -> str:
    return f"{s.self_url.rstrip('/')}/sim/{endpoint_id}"


async def reset_workspace(pool: asyncpg.Pool, s: Settings, ws: UUID) -> None:
    async with pool.acquire() as conn, conn.transaction():
        for table in ("events", "replay_jobs", "ingest_rejections", "audit_log"):
            await conn.execute(f"DELETE FROM {table} WHERE workspace_id = $1", ws)
        await conn.execute(
            """UPDATE endpoints SET behavior = 'healthy', paused = false, rate_per_second = $2,
                 url = $3 || '/sim/' || id, next_slot_at = now() WHERE workspace_id = $1""",
            ws, s.default_rate, s.self_url.rstrip("/"))
        await conn.execute("INSERT INTO audit_log (workspace_id, action) VALUES ($1, 'reset')", ws)


async def purge_expired(pool: asyncpg.Pool, s: Settings) -> int:
    result = await pool.execute(
        "DELETE FROM workspaces WHERE created_at < now() - make_interval(hours => $1)", s.workspace_ttl_hours)
    return int(result.split()[-1])


@router.post("/sim/{endpoint_id}")
async def simulated_receiver(endpoint_id: UUID, request: Request):
    """Hace de sistema destino. Exige firma válida, así que nadie más puede usarlo."""
    s = request.app.state.settings
    ep = await request.app.state.pool.fetchrow(
        "SELECT ep.behavior, s.secret FROM endpoints ep JOIN sources s ON s.id = ep.source_id WHERE ep.id = $1", endpoint_id)
    if not ep:
        raise HTTPException(404)
    raw = await read_limited(request, s.max_body_bytes)
    try:
        verify(ep["secret"], request.headers, raw)
    except SignatureError as e:
        return JSONResponse({"error": e.reason}, 401)
    try:
        data = json.loads(parse_json(raw))
    except ValueError:
        return JSONResponse({"error": "json inválido"}, 400)
    data = data if isinstance(data, dict) else {}
    raw_attempt = request.headers.get("x-attempt", "1")
    attempt = int(raw_attempt) if re.fullmatch(r"[0-9]{1,4}", raw_attempt) else 1
    simulate = data.get("simulate")

    if ep["behavior"] == "slow" or (simulate == "slow_once" and attempt < 2):
        await asyncio.sleep(s.delivery_timeout * 1.5)
    if ep["behavior"] == "down" or (simulate == "flaky" and attempt < 3):
        return JSONResponse({"error": "servicio no disponible"}, 503)
    if ep["behavior"] == "rate_limited":
        return JSONResponse({"error": "demasiadas peticiones"}, 429, headers={"retry-after": "2"})
    amount = data.get("amount", 0)
    if isinstance(amount, bool) or not isinstance(amount, (int, float)):
        return JSONResponse({"error": "esquema inválido", "field": "amount", "expected": "number"}, 422)
    await asyncio.sleep(random.uniform(0.01, 0.06))
    return {"ok": True}


def _message(source, scenario: str) -> dict:
    msg_id = f"evt_{secrets.token_hex(6)}"
    amount = random.randrange(20, 900) * 1000
    payload = {"id": msg_id, "type": source["event_type"], "amount": amount, "currency": "COP",
               "customer": random.choice(["Café Andino", "Textiles Boyacá", "Clínica del Norte", "Ferretería Suba"])}
    if scenario in ("flaky", "slow_once"):
        payload["simulate"] = scenario
    if scenario == "schema_error":
        payload["amount"] = f"{amount} pesos"
    body = json.dumps(payload, ensure_ascii=False).encode()
    ts = int(time.time()) - (3600 if scenario == "expired" else 0)
    signature = sign(new_secret() if scenario == "invalid_signature" else source["secret"], msg_id, ts, body)
    return {"url": f"/ingest/{source['id']}", "content": body, "headers": {
        "content-type": "application/json", "webhook-id": msg_id,
        "webhook-timestamp": str(ts), "webhook-signature": signature}}


async def generate_traffic(client, sources, scenario: str, count: int) -> Counter:
    """Envía por HTTP al endpoint público, igual que lo haría un proveedor."""
    if scenario == "mixed":
        plan = ["healthy"] * 6 + ["flaky"] * 4 + ["slow_once"] * 2 + ["schema_error"] * 2 + ["duplicate"] * 2 \
            + ["invalid_signature", "expired"]
    else:
        plan = [scenario] * count
    messages = []
    for i, name in enumerate(plan):
        m = _message(sources[i % len(sources)], name)
        messages += [m, m] if name == "duplicate" else [m]
    gate = asyncio.Semaphore(8)

    async def send(m):
        async with gate:
            return str((await client.post(m["url"], content=m["content"], headers=m["headers"])).status_code)

    return Counter(await asyncio.gather(*map(send, messages)))
