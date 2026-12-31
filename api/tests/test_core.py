import pytest
import uvicorn

from app.config import Settings
from app.main import loopback_client
from app.policy import backoff_seconds, classify, parse_retry_after
from app.security import SignatureError, mask_headers, sign, verify

SECRET = "whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw"
NOW = 1_700_000_000
BODY = b'{"id":"evt_1"}'


def headers(msg_id="msg_1", ts=NOW, body=BODY, secret=SECRET):
    return {
        "webhook-id": msg_id,
        "webhook-timestamp": str(ts),
        "webhook-signature": sign(secret, msg_id, ts, body),
    }


def test_signature_matches_standard_webhooks_vector():
    # Vector publicado en la documentación de Standard Webhooks / Svix.
    got = sign(SECRET, "msg_p5jXN8AQM9LWM0D4loKWxJek", 1614265330, b'{"test": 2432232314}')
    assert got == "v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE="


def test_valid_signature_returns_message_id():
    assert verify(SECRET, headers(), BODY, now=NOW) == "msg_1"


def test_any_signature_in_the_list_is_accepted_for_secret_rotation():
    h = headers()
    h["webhook-signature"] = "v1,AAAA " + h["webhook-signature"]
    assert verify(SECRET, h, BODY, now=NOW) == "msg_1"


@pytest.mark.parametrize(
    "change,body,reason",
    [
        ({}, b'{"id":"evt_2"}', "invalid_signature"),
        ({"webhook-id": "msg_2"}, BODY, "invalid_signature"),
        ({"webhook-timestamp": str(NOW + 1)}, BODY, "invalid_signature"),
        ({"webhook-signature": "v1,ñandú"}, BODY, "invalid_signature"),
        ({"webhook-signature": ""}, BODY, "missing_headers"),
        ({"webhook-timestamp": "ayer"}, BODY, "invalid_timestamp"),
    ],
)
def test_tampering_is_rejected(change, body, reason):
    with pytest.raises(SignatureError) as e:
        verify(SECRET, headers() | change, body, now=NOW)
    assert e.value.reason == reason


@pytest.mark.parametrize("offset", [-301, 301])
def test_timestamp_outside_window_is_rejected(offset):
    with pytest.raises(SignatureError) as e:
        verify(SECRET, headers(ts=NOW + offset), BODY, now=NOW)
    assert e.value.reason == "timestamp_out_of_window"


def test_sensitive_headers_are_masked():
    masked = mask_headers({
        "Authorization": "Bearer abc", "Cookie": "s=1", "X-Api-Key": "k", "X-Auth-Token": "t",
        "Webhook-Signature": "v1,zzz", "Content-Type": "application/json", "webhook-id": "msg_1",
    })
    assert masked == {
        "authorization": "[oculto]", "cookie": "[oculto]", "x-api-key": "[oculto]",
        "x-auth-token": "[oculto]", "webhook-signature": "[oculto]",
        "content-type": "application/json", "webhook-id": "msg_1",
    }


@pytest.mark.parametrize(
    "status,expected",
    [(200, "delivered"), (204, "delivered"), (302, "permanent"), (400, "permanent"), (401, "permanent"),
     (422, "permanent"), (408, "transient"), (425, "transient"), (429, "transient"), (500, "transient"),
     (503, "transient"), (None, "transient")],
)
def test_classification(status, expected):
    assert classify(status) == expected


def test_backoff_grows_exponentially_with_bounded_jitter():
    assert backoff_seconds(1, base=1, cap=30, rand=lambda: 0.0) == 0.5
    assert backoff_seconds(1, base=1, cap=30, rand=lambda: 1.0) == 1
    assert backoff_seconds(3, base=1, cap=30, rand=lambda: 1.0) == 4
    assert backoff_seconds(5000, base=1, cap=30, rand=lambda: 1.0) == 30


def test_retry_after_raises_the_wait_but_never_above_the_cap():
    assert backoff_seconds(1, base=1, cap=30, retry_after=10, rand=lambda: 1.0) == 10
    assert backoff_seconds(1, base=1, cap=30, retry_after=9999, rand=lambda: 1.0) == 30


@pytest.mark.parametrize("raw,expected", [("7", 7.0), ("-3", None), ("nan", None), ("Wed, 21 Oct", None), (None, None)])
def test_retry_after_parsing(raw, expected):
    assert parse_retry_after(raw) == expected


async def test_loopback_drops_idle_connections_before_the_server_does():
    # Si ambos esperan lo mismo, el cliente reutiliza una conexión que el servidor acaba de cerrar.
    client = loopback_client(Settings(database_url="postgresql://x"))
    try:
        assert client._transport._pool._keepalive_expiry < uvicorn.Config("x").timeout_keep_alive
    finally:
        await client.aclose()
