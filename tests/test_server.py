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
