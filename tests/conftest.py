"""Each protocol test runs twice: straight against the core, and over HTTP against the aiohttp server."""
import json
from pathlib import Path

import jsonschema
import pytest

from panel_control_server.core import PanelServer, Request, dumps
from panel_control_server.server import create_app

DEV = "0b9d7f2e-4c1a-4e5b-9a3d-6f1e2c3b4a5d"
OTHER = "11111111-2222-4333-8444-555555555555"
PASS = "maple-orbit-tiger-quilt-ember"
CONTRACT = Path(__file__).resolve().parents[1] / "contract"


def schema(name):
    return json.loads((CONTRACT / "schema" / f"{name}.schema.json").read_text())


class FakeDevice:
    """Replays contract fixtures; success bodies are checked against the schemas."""

    def __init__(self, send, token: str = PASS, device_id: str | None = DEV):
        self.send, self.token, self.device_id = send, token, device_id

    def headers(self):
        h = {"Authorization": f"Bearer {self.token}"}
        if self.device_id is not None:
            h["X-Panel-Device"] = self.device_id
        return h

    async def _call(self, method, endpoint, sch, query=None, body=None, headers=None):
        status, raw = await self.send(method, endpoint, self.headers() if headers is None else headers,
                                      query or {}, body)
        data = json.loads(raw)
        jsonschema.validate(data, schema(sch if status == 200 else "error"))
        return status, data, raw

    async def hello(self, fixture="hello-ey21"):
        if isinstance(fixture, str):
            fixture = json.loads((CONTRACT / "fixtures" / "valid" / f"{fixture}.json").read_text())
        return await self._call("POST", "hello", "hello-response", body=fixture)

    async def state(self, values, acks=(), time=1763200000, body=None):
        body = body if body is not None else {"time": time, "values": values, "acks": list(acks)}
        return await self._call("POST", "state", "state-response", body=body)

    async def commands(self, wait=0):
        return await self._call("GET", "commands", "commands-response", query={"wait": str(wait)})

    async def config(self):
        return await self._call("GET", "config", "config")


class Setup:
    def __init__(self, panel, send):
        self.panel, self.send = panel, send
        self.dev = FakeDevice(send)
        self.rt = panel.entries["e1"].runtime

    def other(self, token=PASS, device_id=DEV):
        return FakeDevice(self.send, token, device_id)


@pytest.fixture(params=["core", "http"])
async def setup(request, aiohttp_client, tmp_path):
    if request.param == "core":
        panel = PanelServer()
        panel.add_entry("e1", PASS)

        async def send(method, endpoint, headers, query, body):
            status, out = await panel.handle(Request(method, endpoint, "1.2.3.4", headers, query, body))
            return status, dumps(out)
    else:
        app = create_app(tmp_path / "state.json")
        app["panel"].add_entry("e1", PASS)
        client = await aiohttp_client(app)
        panel = app["panel"]

        async def send(method, endpoint, headers, query, body):
            resp = await client.request(method, f"/api/panel_control/{endpoint}", headers=headers,
                                        params=query, json=body)
            return resp.status, await resp.text()
    return Setup(panel, send)
