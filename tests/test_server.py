"""HTTP-only: admin API, persistence, CLI flow."""
import json

from conftest import DEV, FakeDevice
from panel_control_server.server import create_app


async def test_admin_flow_and_persistence(aiohttp_client, tmp_path):
    state = tmp_path / "s.json"
    client = await aiohttp_client(create_app(state))
    pair = await (await client.post("/_sim/pair")).json()
    assert pair["entry"] == "e1"

    async def send(method, endpoint, headers, query, body):
        r = await client.request(method, f"/api/panel_control/{endpoint}", headers=headers, params=query, json=body)
        return r.status, await r.text()

    dev = FakeDevice(send, pair["token"])
    await dev.hello()
    await dev.state({"battery_level": 55})
    assert (await (await client.get("/_sim/state")).json()) == {"e1": {"battery_level": 55}}
    [d] = await (await client.get("/_sim/devices")).json()
    assert d["device_id"] == DEV and d["last_contact"] and d["device"]["model"]
    r = await client.post("/_sim/send", json={"entry": "e1", "command": "brightness", "args": 30})
    assert r.status == 200
    assert (await dev.commands())[1]["commands"][0]["value"] == 30
    assert (await client.post("/_sim/send", json={"entry": "e1", "command": "brightness", "args": 999})).status == 400
    assert json.loads(state.read_text())["e1"]["device_id"] == DEV

    # restart: entry restored, needs hello again
    client2 = await aiohttp_client(create_app(state))
    [d] = await (await client2.get("/_sim/devices")).json()
    assert d["needs_hello"] and d["capabilities"]

    new = await (await client.post("/_sim/unbind", json={"entry": "e1"})).json()
    assert new["token"] != pair["token"]
    assert (await dev.hello())[0] == 401
    assert (await FakeDevice(send, new["token"], "11111111-2222-4333-8444-555555555555").hello())[0] == 200


async def test_admin_rejects_non_loopback(aiohttp_client):
    from unittest.mock import patch
    client = await aiohttp_client(create_app())
    with patch("panel_control_server.server.LOOPBACK", ()):
        assert (await client.get("/_sim/devices")).status == 403


async def test_sim_request_log_enable_and_faults(aiohttp_client, tmp_path):
    log = tmp_path / "req.log"
    client = await aiohttp_client(create_app(tmp_path / "s.json", log))
    pair = await (await client.post("/_sim/pair")).json()

    async def send(method, endpoint, headers, query, body):
        r = await client.request(method, f"/api/panel_control/{endpoint}", headers=headers, params=query, json=body)
        return r.status, await r.text()

    dev = FakeDevice(send, pair["token"])
    await client.post("/_sim/enable", json={"entry": "e1", "enabled": ["brightness"]})
    await client.post("/_sim/fault", json={"endpoint": "hello", "faults": [
        {"status": 429, "body": {"error": "locked_out"}}, {"patch": {"heartbeat_s": 2}, "times": None}]})
    assert (await dev.hello())[0] == 429
    status, body, _ = await dev.hello()
    assert status == 200 and body["heartbeat_s"] == 2 and body["config"]["enabled"] == ["brightness"]
    assert (await dev.hello())[1]["heartbeat_s"] == 2  # times null = forever
    text = log.read_text()
    assert f"POST /api/panel_control/hello auth=Bearer {pair['token']} body=" in text
    assert f"dev={DEV}\n" in text and "CLIENT-ERROR" not in text
    await dev.state({"battery_level": 5, "brightness": 7})
    assert (await (await client.get("/_sim/state")).json()) == {"e1": {"brightness": 7}}
    await client.post("/_sim/fault", json={"endpoint": "commands", "faults": {"nowait": True}})
    assert (await dev.commands(wait=30))[1]["commands"] == []
