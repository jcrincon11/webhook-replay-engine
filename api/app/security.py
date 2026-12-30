"""Firma HMAC (formato Standard Webhooks) y enmascarado de cabeceras."""
import base64
import hashlib
import hmac
import re
import secrets
import time
from collections.abc import Mapping

TOLERANCE_SECONDS = 300
MASK = "[oculto]"
_SENSITIVE = re.compile(r"authorization|cookie|token|secret|password|signature|api-?key", re.I)


class SignatureError(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def new_secret() -> str:
    return "whsec_" + base64.b64encode(secrets.token_bytes(24)).decode()


def sign(secret: str, msg_id: str, timestamp: int, body: bytes) -> str:
    """Firma id + timestamp + cuerpo: cambiar cualquiera de los tres la invalida."""
    key = base64.b64decode(secret.removeprefix("whsec_"))
    digest = hmac.new(key, f"{msg_id}.{timestamp}.".encode() + body, hashlib.sha256).digest()
    return "v1," + base64.b64encode(digest).decode()


def verify(secret: str, headers: Mapping[str, str], body: bytes, now: float | None = None) -> str:
    """Devuelve el id del mensaje o lanza SignatureError."""
    msg_id = headers.get("webhook-id")
    raw_ts = headers.get("webhook-timestamp")
    signatures = headers.get("webhook-signature")
    if not (msg_id and raw_ts and signatures):
        raise SignatureError("missing_headers")
    if not re.fullmatch(r"[0-9]{1,12}", raw_ts):
        raise SignatureError("invalid_timestamp")
    timestamp = int(raw_ts)
    if abs((time.time() if now is None else now) - timestamp) > TOLERANCE_SECONDS:
        raise SignatureError("timestamp_out_of_window")
    expected = sign(secret, msg_id, timestamp, body).encode()
    # Varias firmas separadas por espacio permiten rotar el secreto sin cortes.
    if not any(hmac.compare_digest(expected, s.encode()) for s in signatures.split(" ")):
        raise SignatureError("invalid_signature")
    return msg_id


def mask_headers(headers: Mapping[str, str]) -> dict[str, str]:
    return {k.lower(): MASK if _SENSITIVE.search(k) else v for k, v in headers.items()}
