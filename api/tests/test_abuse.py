import json

import pytest

from tests.test_control import dead


async def test_huge_body_is_cut_before_auth(h):
    r = await h.http.post("/api/replay-jobs", content=b'{"x":"' + b"a" * 2_000_000 + b'"}',
                          headers={"content-type": "application/json"})
    assert r.status_code == 413


@pytest.mark.parametrize("raw", [
    r'{"payload":"\"\ud800\"","reason":"x"}', r'{"payload":"{}","reason":"\ud800"}',
    r'{"payload":"{}","reason":"a\u0000"}'])
async def test_text_the_database_cannot_store_is_a_422(h, v, raw):
    eid = await dead(h, v)
    # {"reason":"x"} es válido para descartar: ahí solo se prueba el replay.
    for action in ("replay", "discard") if '"reason":"x"' not in raw else ("replay",):
        r = await h.http.post(f"/api/events/{eid}/{action}", content=raw,
                              headers=v.auth | {"content-type": "application/json"})
        assert r.status_code == 422, r.text


async def test_out_of_range_cursor_is_a_422(v):
    assert (await v.get("/api/events", before=10**20)).status_code == 422


async def test_actions_per_workspace_are_capped_and_reset_frees_them(make_harness):
    h = await make_harness(max_actions_per_workspace=2)
    v = await h.visitor()
    codes = [(await v.post("/api/replay-jobs", {"dry_run": True})).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    await v.post("/api/reset")
    assert (await v.post("/api/replay-jobs", {"dry_run": True})).status_code == 200


async def test_an_event_cannot_be_replayed_forever(make_harness):
    h = await make_harness(max_attempts_per_event=2)
    v = await h.visitor()
    eid = await dead(h, v)
    assert (await v.post(f"/api/events/{eid}/replay")).status_code == 202
    await h.drain()
    r = await v.post(f"/api/events/{eid}/replay")
    assert (r.status_code, r.json()["detail"]) == (409, "attempt_limit")
    assert (await v.post("/api/replay-jobs")).json()["total_matched"] == 0


async def test_visitors_behind_a_proxy_have_separate_limits_and_cannot_spoof(make_harness):
    h = await make_harness(workspaces_per_ip_hour=1, trusted_proxies=1)

    async def new(xff):
        return (await h.http.post("/api/workspaces", headers={"x-forwarded-for": xff})).status_code

    assert [await new("1.1.1.1"), await new("2.2.2.2"), await new("9.9.9.9, 1.1.1.1")] == [201, 201, 429]


async def test_forwarded_header_is_ignored_without_a_proxy(make_harness):
    h = await make_harness(workspaces_per_ip_hour=1)
    codes = [(await h.http.post("/api/workspaces", headers={"x-forwarded-for": ip})).status_code for ip in ("1.1.1.1", "2.2.2.2")]
    assert codes == [201, 429]


async def test_odd_amounts_are_a_permanent_error_not_a_crash(h, v):
    eid = await dead(h, v, payload=json.loads(r'{"amount":"\ud800"}'))
    assert (await v.event(eid))["error_type"] == "http_422"


async def test_id_with_dots_is_rejected(v):
    assert (await v.send("a.1700000000")).status_code == 400


async def test_platform_header_identifies_the_visitor(make_harness):
    h = await make_harness(workspaces_per_ip_hour=1, client_ip_header="x-real-ip")

    async def new(**headers):
        return (await h.http.post("/api/workspaces", headers={k.replace("_", "-"): v for k, v in headers.items()})).status_code

    assert await new(x_real_ip="1.1.1.1") == 201
    assert await new(x_real_ip="2.2.2.2") == 201
    assert await new(x_real_ip="1.1.1.1", x_forwarded_for="9.9.9.9") == 429
