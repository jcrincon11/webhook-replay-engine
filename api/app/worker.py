"""Entrega de eventos. PostgreSQL es la cola: SKIP LOCKED reparte el trabajo entre workers."""
import asyncio
import logging
import time
from uuid import uuid4

import asyncpg
import httpx

from .config import Settings
from .db import connect, migrate
from .policy import backoff_seconds, classify, parse_retry_after
from .security import mask_headers, sign

log = logging.getLogger("worker")
IDLE_SECONDS = 0.2
EXCERPT_BYTES = 2048

# Reserva un turno del destino (rate limit) y toma de él un solo evento.
# El destino con el turno más antiguo va primero, así ninguno acapara la cola.
# NO KEY UPDATE: un bloqueo más fuerte chocaría con las inserciones de eventos (llave foránea)
# y, con ingesta constante, el destino se saltaría siempre.
LOCK_ENDPOINT = """
SELECT ep.id, ep.url, s.secret FROM endpoints ep JOIN sources s ON s.id = ep.source_id
WHERE NOT ep.paused AND ep.next_slot_at <= now() AND ep.id IN (
    SELECT endpoint_id FROM events WHERE status IN ('queued','delivering') AND due_at <= now())
  AND (SELECT count(*) FROM events e WHERE e.endpoint_id = ep.id
    AND e.status = 'delivering' AND e.due_at > now()) < $1
ORDER BY ep.next_slot_at LIMIT 1 FOR NO KEY UPDATE OF ep SKIP LOCKED
"""
CLAIM_EVENT = """
UPDATE events e SET status = 'delivering', lease_token = $2, attempt_count = attempt_count + 1,
  cycle_attempts = cycle_attempts + 1, due_at = now() + make_interval(secs => $3), updated_at = now()
WHERE e.id = (
  SELECT id FROM events WHERE endpoint_id = $1
    AND status IN ('queued','delivering') AND due_at <= now()
  ORDER BY due_at LIMIT 1 FOR UPDATE SKIP LOCKED)
RETURNING e.*, COALESCE((SELECT r.body FROM event_revisions r
  WHERE r.event_id = e.id AND r.revision_no = e.revision_no), e.body) AS current_body
"""


class Worker:
    def __init__(self, pool: asyncpg.Pool, settings: Settings):
        self.pool, self.s = pool, settings
        self.http = httpx.AsyncClient(
            follow_redirects=False, trust_env=False, timeout=settings.delivery_timeout,
            limits=httpx.Limits(max_connections=settings.worker_concurrency * 2),
        )

    async def close(self) -> None:
        await self.http.aclose()

    async def claim(self) -> dict | None:
        async with self.pool.acquire() as conn, conn.transaction():
            ep = await conn.fetchrow(LOCK_ENDPOINT, self.s.max_in_flight_per_endpoint)
            if not ep:
                return None
            event = await conn.fetchrow(CLAIM_EVENT, ep["id"], uuid4(), self.s.lease_seconds)
            if not event:
                return None
            await conn.execute(
                "UPDATE endpoints SET next_slot_at = now() + make_interval(secs => 1 / rate_per_second) WHERE id = $1",
                ep["id"],
            )
            return dict(event) | {"url": ep["url"], "secret": ep["secret"]}

    async def step(self) -> bool:
        """Procesa un evento. Devuelve False si no había nada listo."""
        event = await self.claim()
        if event:
            await self._process(event)
        return event is not None

    async def _process(self, event: dict) -> None:
        # El intento se cuenta al tomar el evento: uno que tumba al worker no se repite sin fin.
        if event["cycle_attempts"] > self.s.max_attempts:
            await self.finish(event, None, "worker_lost", 0, "", {})
            return
        body = event["current_body"].encode()
        msg_id, ts = event["external_event_id"], int(time.time())
        headers = {
            "content-type": "application/json",
            "webhook-id": msg_id,
            "webhook-timestamp": str(ts),
            "webhook-signature": sign(event["secret"], msg_id, ts, body),
            "x-attempt": str(event["cycle_attempts"]),
        }
        if event["replay_job_id"]:
            headers |= {"x-replay-attempt": "true", "x-replay-job": str(event["replay_job_id"])}
        status = error = retry_after = None
        excerpt = b""
        start = time.perf_counter()
        try:
            # Límite total; el de httpx es por operación y un goteo lento lo burlaría.
            async with asyncio.timeout(self.s.delivery_timeout):
                async with self.http.stream("POST", event["url"], content=body, headers=headers) as r:
                    async for chunk in r.aiter_bytes():
                        excerpt += chunk
                        if len(excerpt) >= EXCERPT_BYTES:
                            break
                    status, retry_after = r.status_code, parse_retry_after(r.headers.get("retry-after"))
        except (TimeoutError, httpx.TimeoutException):
            error = "timeout"
        except (httpx.HTTPError, httpx.InvalidURL):
            error = "connection_error"
        latency = (time.perf_counter() - start) * 1000
        # PostgreSQL no admite NUL en texto y el destino puede responder cualquier cosa.
        text = excerpt[:EXCERPT_BYTES].decode("utf-8", "replace").replace("\0", "")
        await self.finish(event, status, error, latency, text, headers, retry_after)

    async def finish(self, event, status, error, latency_ms, excerpt, headers, retry_after=None) -> None:
        outcome = classify(status)
        if outcome != "delivered" and not error:
            error = f"http_{status}"
        delay = 0.0
        if outcome == "delivered":
            new_status = "delivered"
        elif outcome == "permanent" or event["cycle_attempts"] >= self.s.max_attempts:
            new_status = "dlq"
        else:
            new_status = "queued"
            delay = backoff_seconds(event["cycle_attempts"], base=self.s.backoff_base,
                                    cap=self.s.backoff_cap, retry_after=retry_after)
        async with self.pool.acquire() as conn, conn.transaction():
            # Si el arriendo venció y otro worker lo tomó, este resultado llega tarde y se descarta.
            owned = await conn.fetchval(
                """UPDATE events SET status = $3, lease_token = NULL, error_class = $4, error_type = $5,
                     due_at = now() + make_interval(secs => $6), updated_at = now()
                   WHERE id = $1 AND lease_token = $2 RETURNING id""",
                event["id"], event["lease_token"], new_status,
                None if outcome == "delivered" else outcome, error, delay,
            )
            if not owned:
                log.warning("resultado tardío descartado: evento %s", event["id"])
                return
            await conn.execute(
                """INSERT INTO delivery_attempts (workspace_id, event_id, attempt_no, revision_no, replay_job_id,
                     target_url, http_status, latency_ms, outcome, error_type, request_headers, response_excerpt)
                   VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)""",
                event["workspace_id"], event["id"], event["attempt_count"], event["revision_no"],
                event["replay_job_id"], event["url"], status, latency_ms, outcome, error,
                mask_headers(headers), excerpt,
            )
            if event["replay_job_id"] and new_status != "queued":
                column = "succeeded" if new_status == "delivered" else "failed"
                await conn.execute(f"UPDATE replay_jobs SET {column} = {column} + 1 WHERE id = $1",
                                   event["replay_job_id"])

    async def run(self) -> None:
        """Un solo lazo consulta la cola; las entregas corren aparte, hasta el tope de concurrencia."""
        free = asyncio.Semaphore(self.s.worker_concurrency)

        async def deliver(event):
            try:
                await self._process(event)
            except Exception:
                # El arriendo vencerá y el evento volverá a tomarse.
                log.exception("falló la entrega del evento %s", event["id"])
            finally:
                free.release()

        async with asyncio.TaskGroup() as tg:
            while True:
                await free.acquire()
                event, pause = None, IDLE_SECONDS
                try:
                    event = await self.claim()
                except Exception:
                    log.exception("no se pudo leer la cola; reintenta en 1 s")
                    pause = 1
                if event:
                    tg.create_task(deliver(event))
                else:
                    free.release()
                    await asyncio.sleep(pause)


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = Settings()
    pool = await connect(settings.database_url)
    await migrate(pool)
    worker = Worker(pool, settings)
    log.info("worker listo")
    try:
        await worker.run()
    finally:
        await worker.close()
        await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
