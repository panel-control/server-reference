"""Transport-neutral Panel Control endpoints: Request in, (status, json body) out.

Check order: lockout (by socket peer, never X-Forwarded-For), token, X-Panel-Device, binding,
then hello_required / unsupported_contract, then body validation.
"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from . import passphrase as pp
from .enablement import default_enabled
from .host import Host
from .lockout import Lockout
from .runtime import DeviceRuntime
from .validation import clean_caps, clean_device, validate_hello, validate_state

_LOGGER = logging.getLogger(__name__)

MAX_WAIT_S = 55
HEARTBEAT_S = 60
POLL_WAIT_S = 25
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


@dataclass
class Request:
    method: str  # "GET" | "POST"
    endpoint: str  # "hello" | "state" | "commands" | "config"
    remote: str  # socket peer ip
    headers: Mapping[str, str] = field(default_factory=dict)
    query: Mapping[str, str] = field(default_factory=dict)
    body: Any = None  # parsed JSON; None when absent or unparseable


Response = tuple[int, dict]


def dumps(body: dict) -> str:
    """Compact wire form (contract 'Compact wire rule')."""
    return json.dumps(body, separators=(",", ":"))


def _err(status: int, code: str, detail: str | None = None) -> Response:
    body = {"error": code}
    if detail:
        body["detail"] = detail
    return status, body


@dataclass
class Entry:
    runtime: DeviceRuntime
    passphrase: str
    device_id: str | None = None


class PanelServer:
    def __init__(self, host: Host | None = None, now: Callable[[], float] = lambda: time.time()) -> None:
        self.host = host or Host()
        self._now = now
        self.lockout = Lockout(now=now)
        self.entries: dict[str, Entry] = {}

    def add_entry(self, entry_id: str, passphrase: str, device_id: str | None = None,
                  declared: list | None = None, device: dict | None = None) -> DeviceRuntime:
        """Register an entry (replacing and closing an existing one). Without a hello, state/commands/config answer 409."""
        self.remove_entry(entry_id)
        rt = DeviceRuntime(entry_id, default_enabled, self._now)
        rt.restore(clean_caps(declared) if isinstance(declared, list) else [], clean_device(device))
        self.entries[entry_id] = Entry(rt, passphrase, device_id)
        return rt

    def remove_entry(self, entry_id: str) -> None:
        old = self.entries.pop(entry_id, None)
        if old:
            old.runtime.close()

    def _auth(self, req: Request) -> Entry | Response:
        """Return the Entry or an error response; binds an unbound entry to X-Panel-Device."""
        ip = req.remote
        if self.lockout.is_locked(ip):
            _LOGGER.debug("Request from %s rejected: locked out", ip)
            return _err(429, "locked_out")
        h = next((v for k, v in req.headers.items() if k.lower() == "authorization"), "")
        scheme, _, token = h.partition(" ")
        found = next(((eid, e) for eid, e in self.entries.items()
                      if scheme.lower() == "bearer" and token.strip() and pp.matches(e.passphrase, token)), None)
        if found is None:
            self.lockout.record_failure(ip)
            _LOGGER.warning("Unauthorized request from %s: token matches no entry", ip)
            if self.lockout.is_locked(ip):
                _LOGGER.warning("Too many failed auth attempts from %s: locked out", ip)
            return _err(401, "unauthorized")
        self.lockout.record_success(ip)
        eid, entry = found
        device_id = next((v for k, v in req.headers.items() if k.lower() == "x-panel-device"), "")
        if not _UUID.fullmatch(device_id):
            _LOGGER.warning("Bad X-Panel-Device header from %s", ip)
            return _err(400, "bad_device_id")
        if entry.device_id is None:
            if any(e.device_id == device_id for e in self.entries.values()):
                _LOGGER.warning("Entry %s: device %s is already bound to another entry", eid, device_id)
                return _err(409, "device_mismatch")
            entry.device_id = device_id
            _LOGGER.info("Entry %s: bound to device %s", eid, device_id)
            self.host.entry_bound(eid, device_id)
        elif entry.device_id != device_id:
            _LOGGER.warning("Entry %s: device_mismatch, bound to %s but request has %s", eid, entry.device_id, device_id)
            return _err(409, "device_mismatch")
        _LOGGER.debug("Authenticated request: entry %s device %s", eid, device_id)
        entry.runtime.touch()
        return entry

    def _eid(self, entry: Entry) -> str:
        return entry.runtime.entry_id

    async def handle(self, req: Request) -> Response:
        routes = {("POST", "hello"): self._hello, ("POST", "state"): self._state,
                  ("GET", "commands"): self._commands, ("GET", "config"): self._config}
        fn = routes.get((req.method.upper(), req.endpoint))
        if fn is None:
            return _err(404, "not_found")
        a = self._auth(req)
        if not isinstance(a, Entry):
            return a
        if req.endpoint != "hello" and a.runtime.needs_hello:
            _LOGGER.debug("hello_required for entry %s", self._eid(a))
            return _err(409, "hello_required")
        return await fn(a, req)

    async def _hello(self, a: Entry, req: Request) -> Response:
        eid, rt, body = self._eid(a), a.runtime, req.body
        if isinstance(body, dict) and "contract" in body and not (
                type(body["contract"]) is int and body["contract"] == 2):
            _LOGGER.warning("Entry %s: unsupported contract %r", eid, str(body["contract"])[:20])
            return _err(400, "unsupported_contract")
        if (bad := validate_hello(body)) is not None:
            _LOGGER.warning("Entry %s: invalid hello payload: %s", eid, bad)
            return _err(400, "invalid_payload", bad)
        old = set(rt.declared)
        rt.apply_hello(body)
        if set(rt.declared) != old:
            _LOGGER.info("Entry %s: hello from %s, agent %s, contract 2, capabilities %s", eid,
                         rt.device.get("model"), body["agent_version"], sorted(rt.declared))
        else:
            _LOGGER.debug("Entry %s: hello, capabilities unchanged", eid)
        rt.set_enabled(self.host.compute_enabled(eid, rt))
        self.host.hello_received(eid, rt)
        return 200, {"contract": 2, "heartbeat_s": HEARTBEAT_S, "poll_wait_s": POLL_WAIT_S,
                     "config": rt.config(rt.enabled)}

    async def _state(self, a: Entry, req: Request) -> Response:
        eid, rt, body = self._eid(a), a.runtime, req.body
        if (bad := validate_state(body)) is not None:
            _LOGGER.warning("Entry %s: invalid state payload: %s", eid, bad)
            return _err(400, "invalid_payload", bad)
        _LOGGER.debug("Entry %s: state with %d values, %d acks", eid, len(body["values"]), len(body["acks"]))
        values = rt.apply_state(body, rt.enabled)
        self.host.state_received(eid, values)
        return 200, {"config_rev": rt.config(rt.enabled)["config_rev"]}

    async def _commands(self, a: Entry, req: Request) -> Response:
        eid, rt = self._eid(a), a.runtime
        try:
            wait = float(req.query.get("wait", 0))
        except ValueError:
            wait = 0
        wait = min(wait, MAX_WAIT_S) if wait > 0 else 0  # inf clamps, nan/negative are 0
        cmds = await rt.wait_commands(wait)
        rt.touch()
        _LOGGER.debug("Entry %s: long-poll (wait %.0fs) returned %d commands", eid, wait, len(cmds))
        return 200, {"config_rev": rt.config(rt.enabled)["config_rev"], "commands": [
            {"id": c["id"], "capability": c["capability"], "value": c["value"],
             "issued_at": c["issued_at"]} for c in cmds]}

    async def _config(self, a: Entry, req: Request) -> Response:
        c = a.runtime.config(a.runtime.enabled)
        _LOGGER.debug("Entry %s: config served, rev %s", self._eid(a), c["config_rev"])
        return 200, {"config_rev": c["config_rev"], "enabled": c["enabled"], "interval_s": c["interval_s"]}
