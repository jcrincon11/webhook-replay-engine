import asyncio
import logging
import time
from collections import defaultdict, deque

import asyncpg

log = logging.getLogger("realtime")


class Hub:
    """Una sola conexión LISTEN por proceso reparte los avisos entre los navegadores."""

    MAX_PER_WORKSPACE = 5

    def __init__(self, url: str):
        self.url = url
        self.subs: dict[str, set[asyncio.Event]] = defaultdict(set)

    def subscribe(self, ws: str) -> asyncio.Event | None:
        if len(self.subs[ws]) >= self.MAX_PER_WORKSPACE:
            return None
        signal = asyncio.Event()
        self.subs[ws].add(signal)
        return signal

    def unsubscribe(self, ws: str, signal: asyncio.Event) -> None:
        self.subs[ws].discard(signal)
        if not self.subs[ws]:
            del self.subs[ws]

    def _on_notify(self, _conn, _pid, _channel, ws: str) -> None:
        for signal in self.subs.get(ws, ()):
            signal.set()

    async def run(self, ready: asyncio.Event) -> None:
        while True:
            conn = None
            try:
                conn = await asyncpg.connect(self.url)
                lost = asyncio.Event()
                conn.add_termination_listener(lambda _: lost.set())
                await conn.add_listener("changes", self._on_notify)
                ready.set()
                await lost.wait()
            except (OSError, asyncpg.PostgresError) as e:
                log.warning("LISTEN caído (%s); reconecta en 1 s", type(e).__name__)
            finally:
                if conn and not conn.is_closed():
                    conn.terminate()
            await asyncio.sleep(1)


class HourlyLimiter:
    def __init__(self, limit: int):
        self.limit, self.hits = limit, {}

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        # Limpia claves viejas para que el diccionario no crezca sin fin.
        self.hits = {k: d for k, d in self.hits.items() if d[-1] > now - 3600}
        hits = self.hits.setdefault(key, deque([now - 7200]))
        while len(hits) > 1 and hits[0] <= now - 3600:
            hits.popleft()
        if sum(t > now - 3600 for t in hits) >= self.limit:
            return False
        hits.append(now)
        return True
