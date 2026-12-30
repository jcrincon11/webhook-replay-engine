import asyncio
import json

import pytest


async def dead(h, v, msg_id="msg_1", payload=None):
    eid = (await v.send(msg_id, payload or {"amount": "diez"})).json()["event_id"]
    await h.drain()
    assert (await v.event(eid))["status"] == "dlq"
    return eid


async def test_edited_replay_delivers_and_keeps_the_original(h, v):
    eid = await dead(h, v)
    r = await v.post(f"/api/events/{eid}/replay", {"payload": '{"amount": 10}', "reason": "monto en texto"})
    assert r.status_code == 202, r.text
    await h.drain()
    e = await v.event(eid)
    assert e["status"] == "delivered"
    assert e["body"] == '{"amount": "diez"}'
    assert [(x["revision_no"], x["body"], x["reason"]) for x in e["revisions"]] == [(1, '{"amount": 10}', "monto en texto")]
    last = e["attempts"][-1]
    assert last["revision_no"] == 1
    assert last["request_headers"]["x-replay-attempt"] == "true"
    assert last["request_headers"]["webhook-id"] == "msg_1"
    [job] = (await v.get("/api/replay-jobs")).json()
    assert (job["total_matched"], job["succeeded"], job["failed"]) == (1, 1, 0)


async def test_edit_requires_reason_and_valid_json(h, v):
    eid = await dead(h, v)
    assert (await v.post(f"/api/events/{eid}/replay", {"payload": "{}"})).status_code == 422
    assert (await v.post(f"/api/events/{eid}/replay", {"payload": "{x", "reason": "r"})).status_code == 422
    assert (await v.event(eid))["status"] == "dlq"


async def test_replay_gets_a_fresh_set_of_attempts(h, v):
    await v.behave("down")
    eid = await dead(h, v, payload={"amount": 1})
    await v.post(f"/api/events/{eid}/replay")
    await h.drain()
    e = await v.event(eid)
    assert e["status"] == "dlq"
    assert [a["attempt_no"] for a in e["attempts"]] == list(range(1, 9))
    [job] = (await v.get("/api/replay-jobs")).json()
    assert (job["succeeded"], job["failed"]) == (0, 1)


async def test_batch_replay_only_touches_what_the_filter_matches(h, v):
    await v.behave("down")
    ids = [await dead(h, v, f"m{i}", {"amount": 1}) for i in range(3)]
    await v.behave("healthy")
    bad = await dead(h, v, "malo")
    r = await v.post("/api/replay-jobs", {"error_class": "transient"})
    assert (r.status_code, r.json()["total_matched"]) == (202, 3)
    await h.drain()
    assert {(await v.event(i))["status"] for i in ids} == {"delivered"}
    assert (await v.event(bad))["status"] == "dlq"


async def test_dry_run_reports_without_changing_events(h, v):
    eid = await dead(h, v)
    before = await v.event(eid)
    one = await v.post(f"/api/events/{eid}/replay", {"dry_run": True})
    assert one.status_code == 200
    assert one.json()["dry_run"] is True
    assert {c["name"]: c["ok"] for c in one.json()["checks"]} == {"destino activo": True, "destino accesible": True}
    assert one.json()["likely_to_fail"] == 1
    batch = (await v.post("/api/replay-jobs", {"dry_run": True})).json()
    assert batch["total_matched"] == 1
    assert await v.event(eid) == before
    assert await h.drain() == 0


async def test_simultaneous_replays_queue_the_event_once(h, v):
    eid = await dead(h, v)
    rs = await asyncio.gather(*(v.post(f"/api/events/{eid}/replay") for _ in range(5)))
    assert sorted(r.status_code for r in rs) == [202, 409, 409, 409, 409]


async def test_only_finished_events_can_be_replayed(h, v):
    eid = (await v.send()).json()["event_id"]
    assert (await v.post(f"/api/events/{eid}/replay")).status_code == 409


async def test_only_temporary_failures_count_as_recoverable(h, v):
    await dead(h, v, "malo")
    assert (await v.get("/api/sources")).json()[0]["endpoint"]["recoverable"] == 0
    await v.behave("down")
    await dead(h, v, "caido", {"amount": 1})
    assert (await v.get("/api/sources")).json()[0]["endpoint"]["recoverable"] == 1


async def test_discard_needs_a_reason_and_is_audited(h, v):
    eid = await dead(h, v)
    assert (await v.post(f"/api/events/{eid}/discard", {"reason": "  "})).status_code == 422
    assert (await v.post(f"/api/events/{eid}/discard", {"reason": "pedido de prueba"})).status_code == 200
    assert (await v.event(eid))["status"] == "discarded"
    assert (await v.post(f"/api/events/{eid}/replay")).status_code == 409
    entry = (await v.get("/api/audit")).json()[0]
    assert (entry["action"], entry["event_id"], entry["detail"]["reason"]) == ("discard", eid, "pedido de prueba")


async def test_visitors_cannot_see_or_touch_each_other(h, v):
    eid = await dead(h, v)
    other = await h.visitor()
    ep = v.source["endpoint"]["id"]
    assert (await other.get(f"/api/events/{eid}")).status_code == 404
    assert (await other.post(f"/api/events/{eid}/replay")).status_code == 404
    assert (await other.post(f"/api/events/{eid}/discard", {"reason": "x"})).status_code == 404
    assert (await other.patch(f"/api/endpoints/{ep}", {"paused": True})).status_code == 404
    assert (await other.post("/api/replay-jobs", {})).json()["total_matched"] == 0
    assert (await other.get("/api/events")).json()["items"] == []
    await other.post("/api/reset")
    assert (await v.event(eid))["status"] == "dlq"


@pytest.mark.parametrize("path", ["/api/events", "/api/metrics", "/api/sources", "/api/audit", "/api/stream"])
async def test_api_requires_a_valid_token(h, path):
    assert (await h.http.get(path)).status_code == 401
    assert (await h.http.get(path, headers={"authorization": "Bearer falso"})).status_code == 401


async def test_reset_clears_events_and_restores_destinations(h, v):
    await v.behave("down")
    await dead(h, v)
    assert (await v.post("/api/reset")).status_code == 200
    assert (await v.get("/api/events")).json()["items"] == []
    assert (await v.get("/api/sources")).json()[0]["endpoint"]["behavior"] == "healthy"


async def test_reset_during_a_delivery_does_not_break_the_worker(h, v):
    await v.send()
    claimed = await h.worker.claim()
    await v.post("/api/reset")
    await h.worker.finish(claimed, 200, None, 5, "ok", {})
    assert (await v.get("/api/events")).json()["items"] == []


async def test_custom_targets_are_off_by_default(h, v, make_harness):
    path = f"/api/endpoints/{v.source['endpoint']['id']}"
    assert (await v.patch(path, {"url": "http://169.254.169.254/"})).status_code == 403


async def test_events_filter_and_paginate(h, v):
    for i in range(5):
        await v.send(f"pago_{i}")
    page = (await v.get("/api/events", limit=2)).json()
    assert [e["external_event_id"] for e in page["items"]] == ["pago_4", "pago_3"]
    page = (await v.get("/api/events", limit=2, before=page["next"])).json()
    assert [e["external_event_id"] for e in page["items"]] == ["pago_2", "pago_1"]
    assert len((await v.get("/api/events", q="PAGO_3")).json()["items"]) == 1
    assert (await v.get("/api/events", q="%")).json()["items"] == []
    assert (await v.get("/api/events", status="dlq")).json()["items"] == []


async def test_mixed_traffic_produces_every_outcome(h, v):
    r = await v.post("/api/demo/traffic", {"scenario": "mixed"})
    assert r.status_code == 200, r.text
    assert r.json()["responses"] == {"202": 16, "200": 2, "401": 2}
    await h.drain()
    m = (await v.get("/api/metrics")).json()
    assert (m["delivered"], m["dlq"], m["duplicates"], m["rejected"], m["queued"]) == (14, 2, 2, 2, 0)
    assert m["delivery_rate"] == pytest.approx(14 / 16)
    assert m["p95_ms"] > 0


async def test_stream_announces_changes(h, v):
    async with h.http.stream("GET", "/api/stream", headers=v.auth) as r:
        lines = r.aiter_lines()
        assert await asyncio.wait_for(anext(lines), 3) == "event: ready"
        await v.send()

        async def change():
            async for line in lines:
                if line == "event: change":
                    return True

        assert await asyncio.wait_for(change(), 3)


async def test_workspace_creation_is_limited_per_ip(make_harness):
    h = await make_harness(workspaces_per_ip_hour=2)
    assert [(await h.http.post("/api/workspaces")).status_code for _ in range(3)] == [201, 201, 429]


async def test_expired_workspaces_are_purged(h, v):
    from app.demo import purge_expired
    await h.pool.execute("UPDATE workspaces SET created_at = now() - interval '2 days'")
    assert (await v.get("/api/events")).status_code == 401
    assert await purge_expired(h.pool, h.settings) == 1
