import asyncio
import time


async def test_delivery_records_the_attempt(h, v):
    eid = (await v.send()).json()["event_id"]
    assert await h.drain() == 1
    e = await v.event(eid)
    assert e["status"] == "delivered"
    [a] = e["attempts"]
    assert (a["attempt_no"], a["http_status"], a["outcome"]) == (1, 200, "delivered")
    assert a["latency_ms"] >= 0
    assert a["request_headers"]["webhook-signature"] == "[oculto]"


async def test_intermittent_503_is_retried_until_it_works(h, v):
    eid = (await v.send(payload={"amount": 1, "simulate": "flaky"})).json()["event_id"]
    await h.drain()
    e = await v.event(eid)
    assert e["status"] == "delivered"
    assert [a["http_status"] for a in e["attempts"]] == [503, 503, 200]


async def test_schema_error_goes_to_dlq_without_retrying(h, v):
    eid = (await v.send(payload={"amount": "diez"})).json()["event_id"]
    await h.drain()
    e = await v.event(eid)
    assert (e["status"], e["error_class"], e["error_type"]) == ("dlq", "permanent", "http_422")
    assert len(e["attempts"]) == 1


async def test_outage_exhausts_attempts_then_goes_to_dlq(h, v):
    await v.behave("down")
    eid = (await v.send()).json()["event_id"]
    await h.drain()
    e = await v.event(eid)
    assert (e["status"], e["error_class"], e["error_type"]) == ("dlq", "transient", "http_503")
    assert len(e["attempts"]) == 4


async def test_timeout_is_transient(h, v):
    eid = (await v.send(payload={"amount": 1, "simulate": "slow_once"})).json()["event_id"]
    await h.drain()
    e = await v.event(eid)
    assert e["status"] == "delivered"
    assert [a["error_type"] for a in e["attempts"]] == ["timeout", None]


async def test_unreachable_target_is_recorded_as_connection_error(make_harness):
    # Windows tarda unos 2 s en rechazar una conexión local.
    h = await make_harness(delivery_timeout=8)
    v = await h.visitor()
    await h.pool.execute("UPDATE endpoints SET url = 'http://127.0.0.1:1/'")
    eid = (await v.send()).json()["event_id"]
    assert await h.worker.step()
    e = await v.event(eid)
    assert (e["status"], e["attempts"][0]["error_type"]) == ("queued", "connection_error")


async def test_retry_waits_for_the_backoff(make_harness):
    h = await make_harness(backoff_base=60, backoff_cap=60)
    v = await h.visitor()
    await v.behave("down")
    await v.send()
    assert await h.drain() == 1


async def test_paused_destination_holds_events(h, v):
    ep = v.source["endpoint"]["id"]
    await v.patch(f"/api/endpoints/{ep}", {"paused": True})
    eid = (await v.send()).json()["event_id"]
    assert await h.drain() == 0
    await v.patch(f"/api/endpoints/{ep}", {"paused": False})
    await h.drain()
    assert (await v.event(eid))["status"] == "delivered"


async def test_rate_limit_is_per_destination(h, v):
    await v.patch(f"/api/endpoints/{v.source['endpoint']['id']}", {"rate_per_second": 1})
    await v.send("a")
    await v.send("b")
    v.source = v.sources[1]
    await v.send("c")
    assert await h.drain() == 2  # uno por destino; "b" espera su turno


async def test_concurrent_workers_never_share_an_event(h, v):
    for i in range(12):
        await v.send(f"m{i}")
    while any(await asyncio.gather(*(h.worker.step() for _ in range(6)))):
        pass
    assert await h.pool.fetchval("SELECT count(*) FROM delivery_attempts") == 12
    assert await h.pool.fetchval("SELECT max(attempt_count) FROM events") == 1


async def test_event_of_a_dead_worker_is_recovered_and_its_late_result_ignored(h, v):
    eid = (await v.send()).json()["event_id"]
    stale = await h.worker.claim()
    assert await h.drain() == 0
    await h.pool.execute("UPDATE events SET due_at = now() - interval '1 second'")
    assert await h.drain() == 1
    await h.worker.finish(stale, 422, None, 5, "tarde", {})
    e = await v.event(eid)
    assert e["status"] == "delivered"
    assert len(e["attempts"]) == 1


async def test_event_that_keeps_killing_workers_ends_in_dlq(h, v):
    eid = (await v.send()).json()["event_id"]
    for _ in range(4):
        assert await h.worker.claim()
        await h.pool.execute("UPDATE events SET due_at = now() - interval '1 second'")
    await h.drain()
    e = await v.event(eid)
    assert (e["status"], e["error_type"]) == ("dlq", "worker_lost")


async def test_background_worker_delivers_and_stops(h, v):
    task = asyncio.create_task(h.worker.run())
    eid = (await v.send()).json()["event_id"]
    deadline = time.monotonic() + 5
    while (await v.event(eid))["status"] != "delivered":
        assert time.monotonic() < deadline
        await asyncio.sleep(0.05)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def test_open_ingest_transaction_does_not_block_delivery(h, v):
    await v.send("a")
    async with h.pool.acquire() as conn, conn.transaction():
        await conn.execute(
            """INSERT INTO events (workspace_id, source_id, endpoint_id, external_event_id, headers, body, payload_hash, status)
               SELECT workspace_id, source_id, endpoint_id, 'b', headers, body, payload_hash, 'queued' FROM events""")
        assert await h.worker.claim()


async def test_a_destination_cannot_take_every_lane(h, v):
    for i in range(4):
        await v.send(f"m{i}")
    claimed = [await h.worker.claim() for _ in range(4)]
    assert sum(c is not None for c in claimed) == h.settings.max_in_flight_per_endpoint == 2
    v.source = v.sources[1]
    await v.send("otro")
    assert (await h.worker.claim())["external_event_id"] == "otro"
