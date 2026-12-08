"""Reference Panel Control server: the contract routes on the core, JSON-file persistence, loopback-only /_sim/ admin API."""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path

from aiohttp import web

from .core.enablement import default_enabled
from .core import Host, PanelServer, Request, dumps, generate_passphrase

_LOGGER = logging.getLogger(__name__)
LOOPBACK = ("127.0.0.1", "::1")


class ReferenceHost(Host):
    """Persists entries to a JSON file; keeps latest values in memory."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self.panel: PanelServer | None = None
        self.values: dict[str, dict] = {}
        self.enabled: dict[str, list[str]] = {}

    def load(self, panel: PanelServer) -> None:
        self.panel = panel
        if self.path and self.path.exists():
            for eid, d in json.loads(self.path.read_text()).items():
                panel.add_entry(eid, d["passphrase"], d.get("device_id"), d.get("declared"), d.get("device"))

    def save(self) -> None:
        if not self.path:
            return
        data = {eid: {"passphrase": e.passphrase, "device_id": e.device_id,
                      "declared": list(e.runtime.declared.values()), "device": e.runtime.device}
                for eid, e in self.panel.entries.items()}
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # holds passphrases
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, self.path)

    def compute_enabled(self, entry_id, runtime):
        # simulator-only: /_sim/enable pins the enabled set; None = catalog defaults
        e = self.enabled.get(entry_id)
        return set(e) if e is not None else super().compute_enabled(entry_id, runtime)

    def entry_bound(self, entry_id, device_id):
        self.save()

    def hello_received(self, entry_id, runtime):
        self.save()

    def state_received(self, entry_id, values):
        self.values.setdefault(entry_id, {}).update(values)


def _merge(dst: dict, patch: dict) -> dict:
    for k, v in patch.items():
        dst[k] = _merge(dst[k], v) if isinstance(v, dict) and isinstance(dst.get(k), dict) else v
    return dst


def _log_request(app, request: web.Request, text: str) -> None:
    if app["request_log"]:
        h = request.headers
        with open(app["request_log"], "a") as f:
            f.write(f"{request.method} {request.path_qs} auth={h.get('Authorization', '')} "
                    f"body={text}\ndev={h.get('X-Panel-Device', '')}\n".replace("\r", " "))


def _next_fault(app, endpoint: str):
    q = app["faults"].get(endpoint)
    if not q:
        return None
    f = q[0]
    if f["times"] is not None:
        f["times"] -= 1
        if f["times"] <= 0:
            q.pop(0)
    return f


def _contract_handler(endpoint: str):
    async def handler(request: web.Request) -> web.Response:
        app = request.app
        try:
            text = await request.text()
            body = json.loads(text)
        except Exception:  # noqa: BLE001 - any parse failure is invalid_payload
            body = None
        _log_request(app, request, text.replace("\n", " ") if body is not None or text else "")
        f = _next_fault(app, endpoint)
        if f and ("status" in f or "body" in f):  # scripted reply, the core is not consulted
            if f.get("delay"):
                await asyncio.sleep(f["delay"])
            out = f.get("body", "")
            return web.Response(text=out if isinstance(out, str) else dumps(out),
                                content_type="application/json", status=f.get("status", 200))
        query = {**request.query, "wait": "0"} if f and f.get("nowait") else request.query
        status, out = await app["panel"].handle(Request(
            request.method, endpoint, request.remote or "", request.headers, query, body))
        if f and f.get("patch") and status == 200:
            _merge(out, f["patch"])
        if f and f.get("delay"):
            await asyncio.sleep(f["delay"])
        if status in (400, 404) and app["request_log"]:  # the client sent something the contract rejects
            with open(app["request_log"], "a") as lf:
                lf.write(f"CLIENT-ERROR {endpoint} {status}\n")
        return web.Response(text=dumps(out), content_type="application/json", status=status)
    return handler


def _admin(fn):
    async def wrapper(request: web.Request) -> web.Response:
        if request.remote not in LOOPBACK:
            raise web.HTTPForbidden()
        try:
            body = await request.json() if request.can_read_body else {}
            return web.json_response(fn(request.app, request.query, body))
        except (KeyError, ValueError) as e:
            return web.json_response({"error": str(e)}, status=400)
    return wrapper


def _entry(app, eid):
    if eid not in app["panel"].entries:
        raise KeyError(f"unknown entry {eid}")
    return app["panel"].entries[eid]


def _pair(app, q, body):
    panel = app["panel"]
    n = 1
    while f"e{n}" in panel.entries:
        n += 1
    token = generate_passphrase()
    panel.add_entry(f"e{n}", token)
    app["host"].save()
    return {"entry": f"e{n}", "token": token}


def _devices(app, q, body):
    return [{"entry": eid, "device_id": e.device_id, "last_contact": e.runtime.last_contact,
             "device": e.runtime.device, "capabilities": sorted(e.runtime.declared),
             "enabled": sorted(e.runtime.enabled), "needs_hello": e.runtime.needs_hello}
            for eid, e in app["panel"].entries.items()]


def _state(app, q, body):
    eids = [q["entry"]] if "entry" in q else list(app["panel"].entries)
    return {eid: app["host"].values.get(eid, {}) for eid in eids if _entry(app, eid)}


def _send(app, q, body):
    cid = _entry(app, body["entry"]).runtime.queue_command(body["command"], body.get("args"))
    return {"id": cid}


def _enable(app, q, body):
    e = _entry(app, body["entry"])
    ids = body.get("enabled")
    if ids is None:
        app["host"].enabled.pop(body["entry"], None)
        ids = [i for i in e.runtime.declared if default_enabled(i)]
    else:
        app["host"].enabled[body["entry"]] = list(ids)
    e.runtime.set_enabled(set(ids))
    return {"enabled": sorted(e.runtime.enabled)}


def _fault(app, q, body):
    """Scripted replies for a contract endpoint, consumed in order. Entry keys: status/body (static reply),
    patch (deep-merged into the real 200 reply), delay (s), nowait (poll returns at once), times (default 1, null = forever)."""
    if body["endpoint"] not in ("hello", "state", "commands", "config"):
        raise ValueError("unknown endpoint")
    items = body.get("faults", [])
    app["faults"][body["endpoint"]] = [{"times": 1, **f} for f in (items if isinstance(items, list) else [items])]
    return {"queued": len(app["faults"][body["endpoint"]])}


def _unbind(app, q, body):
    _entry(app, body["entry"])
    token = generate_passphrase()  # new passphrase = unbind (contract); device must hello again
    app["panel"].add_entry(body["entry"], token)
    app["host"].values.pop(body["entry"], None)
    app["host"].save()
    return {"entry": body["entry"], "token": token}


def create_app(state_file: Path | str | None = None, request_log: Path | str | None = None) -> web.Application:
    app = web.Application()
    host = ReferenceHost(Path(state_file) if state_file else None)
    panel = PanelServer(host)
    host.load(panel)
    app["panel"], app["host"] = panel, host
    app["request_log"], app["faults"] = str(request_log) if request_log else None, {}
    for method, ep in (("POST", "hello"), ("POST", "state"), ("GET", "commands"), ("GET", "config")):
        app.router.add_route(method, f"/api/panel_control/{ep}", _contract_handler(ep))
    for method, name, fn in (("POST", "pair", _pair), ("GET", "devices", _devices), ("GET", "state", _state),
                             ("POST", "send", _send), ("POST", "unbind", _unbind),
                             ("POST", "enable", _enable), ("POST", "fault", _fault)):
        app.router.add_route(method, f"/_sim/{name}", _admin(fn))

    async def close_entries(app):
        for eid in list(panel.entries):
            panel.entries[eid].runtime.close()  # release in-flight long polls so shutdown is prompt
    app.on_shutdown.append(close_entries)
    return app
