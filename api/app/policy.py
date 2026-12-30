"""Qué fallos se reintentan y cuánto se espera."""
import random
from collections.abc import Callable

TRANSIENT_STATUS = {408, 425, 429}


def classify(status: int | None) -> str:
    """None significa que no hubo respuesta: timeout o error de conexión."""
    if status is None or status in TRANSIENT_STATUS or status >= 500:
        return "transient"
    return "delivered" if 200 <= status < 300 else "permanent"


def parse_retry_after(raw: str | None) -> float | None:
    # Solo la forma en segundos; con una fecha se usa la espera normal.
    return float(raw) if raw and raw.isascii() and raw.isdigit() else None


def backoff_seconds(
    attempt: int, *, base: float, cap: float,
    retry_after: float | None = None, rand: Callable[[], float] = random.random,
) -> float:
    """Exponencial con jitter: entre la mitad y el total del tope de cada intento."""
    ceiling = min(cap, base * 2 ** min(attempt - 1, 30))
    delay = ceiling / 2 + rand() * ceiling / 2
    return min(cap, max(delay, retry_after or 0))
