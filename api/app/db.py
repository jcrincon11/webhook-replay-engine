import hashlib
import json
from pathlib import Path

import asyncpg

SCHEMA = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")


async def _init(conn: asyncpg.Connection) -> None:
    await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")


async def connect(url: str) -> asyncpg.Pool:
    return await asyncpg.create_pool(url, min_size=2, max_size=15, init=_init, command_timeout=30)


async def migrate(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn, conn.transaction():
        # Si arrancan varios procesos a la vez, solo uno aplica el esquema.
        await conn.execute("SELECT pg_advisory_xact_lock(727001)")
        # Repetir el DDL con tráfico en curso puede causar un deadlock: solo se aplica si cambió.
        await conn.execute("CREATE TABLE IF NOT EXISTS schema_version (hash text NOT NULL)")
        current = hashlib.sha256(SCHEMA.encode()).hexdigest()
        if await conn.fetchval("SELECT hash FROM schema_version") != current:
            await conn.execute(SCHEMA)
            await conn.execute("DELETE FROM schema_version")
            await conn.execute("INSERT INTO schema_version VALUES ($1)", current)
