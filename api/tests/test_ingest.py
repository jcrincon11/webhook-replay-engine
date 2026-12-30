import asyncio
import time


async def test_valid_webhook_is_persisted_before_202(v):
    r = await v.send("msg_1", {"amount": 10}, headers={"authorization": "Bearer secreto"})
    assert r.status_code == 202
    e = await v.event(r.json()["event_id"])
    assert (e["status"], e["external_event_id"], e["body"]) == ("queued", "msg_1", '{"amount": 10}')
    assert e["headers"]["authorization"] == "[oculto]"
    assert e["headers"]["webhook-signature"] == "[oculto]"


async def test_duplicate_is_recorded_but_delivered_once(h, v):
    first = (await v.send("msg_1")).json()
    r = await v.send("msg_1")
    assert r.status_code == 200
    assert r.json()["status"] == "duplicate"
    assert r.json()["duplicate_of"] == first["event_id"]
    assert r.json()["payload_mismatch"] is False
    assert await h.drain() == 1


async def test_same_id_with_another_body_is_flagged(v):
    await v.send("msg_1", {"amount": 10})
    r = await v.send("msg_1", {"amount": 99})
    assert r.json()["payload_mismatch"] is True


async def test_simultaneous_copies_create_a_single_event(v):
    rs = await asyncio.gather(*(v.send("msg_1") for _ in range(20)))
    assert sorted(r.status_code for r in rs) == [200] * 19 + [202]


async def test_same_id_in_two_sources_is_not_a_duplicate(v):
    assert (await v.send("msg_1")).status_code == 202
    v.source = v.sources[1]
    assert (await v.send("msg_1")).status_code == 202


async def test_unauthenticated_payload_is_rejected_and_not_stored(v):
    r = await v.send("msg_1", headers={"webhook-signature": "v1,falsa"})
    assert r.status_code == 401
    assert r.json()["detail"] == "invalid_signature"
    assert (await v.get("/api/events")).json()["items"] == []
    assert (await v.get("/api/metrics")).json()["rejected"] == 1


async def test_old_capture_is_rejected(v):
    r = await v.send("msg_1", ts=int(time.time()) - 3600)
    assert (r.status_code, r.json()["detail"]) == (401, "timestamp_out_of_window")


async def test_malformed_bodies_are_rejected(v):
    assert (await v.send("a", raw=b"{no json")).status_code == 400
    assert (await v.send("b", raw=b"\xff\xfe")).status_code == 400
    assert (await v.send("c", raw=b"[" * 30_000)).status_code == 400
    assert (await v.send("d", raw=b'"' + b"x" * 300_000 + b'"')).status_code == 413
    assert (await v.send("e" * 300)).status_code == 400


async def test_unknown_source_is_404(h):
    assert (await h.http.post("/ingest/00000000-0000-0000-0000-000000000000")).status_code == 404
    assert (await h.http.post("/ingest/no-uuid")).status_code == 404


async def test_workspace_event_cap(make_harness):
    h = await make_harness(max_events_per_workspace=2)
    v = await h.visitor()
    assert [(await v.send(f"m{i}")).status_code for i in range(3)] == [202, 202, 429]


async def test_non_ascii_id_is_rejected_because_it_could_not_be_delivered(v):
    body, ts = b"{}", int(time.time())
    from app.security import sign
    r = await v.h.http.post(f"/ingest/{v.source['id']}", content=body, headers=[
        (b"webhook-id", b"\xe9"), (b"webhook-timestamp", str(ts).encode()),
        (b"webhook-signature", sign(v.source["secret"], "é", ts, body).encode())])
    assert (r.status_code, r.json()["detail"]) == (400, "invalid_event_id")


async def test_duplicate_during_reset_asks_to_retry(h, v):
    await v.send("a")
    async with h.pool.acquire() as conn:
        tx = conn.transaction()
        await tx.start()
        await conn.execute("DELETE FROM events")
        pending = asyncio.create_task(v.send("a"))
        await asyncio.sleep(0.5)
        await tx.commit()
    # Según el instante exacto se acepta como nuevo o se pide reintentar; nunca un 500.
    assert (await pending).status_code in (202, 503)
