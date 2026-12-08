"""Per-device runtime state: declared capabilities, command queue, availability.

No host-framework imports. The enabled set lives in `self.enabled` and is set
only via `set_enabled()` (the host calls it at setup and on every registry
change). `enabled_default` seeds it on hello/restore only until the first
explicit `set_enabled`. The `enabled` argument of `config()` / `apply_state()` is
used only to compute their result and never changes the runtime's set.

Commands are fire-once: `take_commands()` removes them, unacked ones are not
redelivered. A command is delivered while now - issued_at <= 300 s (300 ok, 301 expired), except `sleep`: 30 s.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import math
import time
import zlib
from pathlib import Path
from typing import Any, Callable

CATALOG = {
    c["id"]: c
    for c in json.loads((Path(__file__).parent / "catalog.json").read_text())["capabilities"]
}
COMMAND_TTL = 300
# a press made while the device was unreachable must never fire after it comes back
COMMAND_TTL_S = {"sleep": 30}
_LOG = logging.getLogger(__name__)
_CTRL = re.compile(r"[\x00-\x1f\x7f-\x9f  ]")


def _coerce(cat: dict, v):
    """A value whose type does not match the capability is treated as null (unknown)."""
    t = cat["type"]
    if v is None:
        return None
    if t == "number":
        try:
            return v if not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v) else None
        except OverflowError:
            return None
    if t == "boolean":
        return v if isinstance(v, bool) else None
    if t == "text":
        return v if isinstance(v, str) else None
    if t == "enum":
        return v if isinstance(v, str) and v in (cat.get("values") or []) else None
    return None


class DeviceRuntime:
    def __init__(self, entry_id: str, enabled_default: Callable[[str], bool],
                 now: Callable[[], float] = lambda: time.time()) -> None:  # late-bound: freezable
        self.entry_id = entry_id
        self._default = enabled_default
        self._now = now
        self.declared: dict[str, dict] = {}
        self.device: dict[str, str] = {}  # hello device block minus serial_number
        self.enabled: set[str] = set()
        self._explicit = False
        self.needs_hello = False
        self.last_contact: float | None = None
        self.last_acks: list[dict] = []
        self._queue: dict[str, dict] = {}
        self._recent: dict[str, str] = {}  # last 64 command ids -> capability, for ack logs
        self._counter = 0
        self._waiter: asyncio.Future | None = None

    def _declare(self, caps: list[dict]) -> None:
        for c in caps:
            if c["id"] not in CATALOG:
                raise ValueError(f"unknown capability {c['id']}")
        self.declared = {c["id"]: c for c in caps}
        if not self._explicit:
            self.enabled = {i for i in self.declared if self._default(i)}
        self._queue = {k: v for k, v in self._queue.items() if k in self.declared}

    def set_enabled(self, enabled: set[str]) -> None:
        self.enabled = set(enabled)
        self._explicit = True
        self._queue = {k: v for k, v in self._queue.items() if k in self.enabled}

    def restore(self, declared: list[dict], device: dict | None = None) -> None:
        self._declare(declared)
        self.device = dict(device or {})
        self.needs_hello = True

    def apply_hello(self, hello: dict) -> None:
        self._declare(hello.get("capabilities", []))
        self.device = {k: v for k, v in hello.get("device", {}).items() if k != "serial_number"}
        self.needs_hello = False
        self.touch()

    def touch(self) -> None:
        self.last_contact = self._now()

    def available(self, heartbeat_s: int = 60) -> bool:
        return self.last_contact is not None and self._now() - self.last_contact <= 3 * heartbeat_s

    def clock_offset(self, device_time: int) -> int:
        return int(round(device_time - self._now()))

    def config(self, enabled: set[str]) -> dict:
        ids = sorted(i for i in enabled if i in self.declared)
        intervals = {}
        for i in ids:
            report = CATALOG[i]["report"]
            if report == "interval":
                intervals[i] = CATALOG[i]["interval_s"]
            elif report == "hello":
                intervals[i] = 86400
        body = json.dumps({"enabled": ids, "interval_s": intervals},
                          sort_keys=True, separators=(",", ":"))
        return {"config_rev": zlib.crc32(body.encode()), "enabled": ids, "interval_s": intervals}

    def apply_state(self, state: dict, enabled: set[str]) -> dict[str, Any]:
        self.touch()
        self.last_acks = list(state.get("acks", []))
        failed = [a for a in self.last_acks if isinstance(a, dict) and a.get("ok") is False]
        for a in failed[:5]:
            err = _CTRL.sub(" ", str(a.get("error") or ""))[:100]
            cid = _CTRL.sub(" ", str(a.get("id")))[:32]
            _LOG.warning("device %s: command %s (capability %s) failed: %s", self.entry_id,
                         cid, self._recent.get(a["id"] if isinstance(a.get("id"), str) else "", "unknown"), err)
        if len(failed) > 5:
            _LOG.warning("device %s: %d more failed acks not shown", self.entry_id, len(failed) - 5)
        ok = lambda i: i in self.declared and i in enabled  # noqa: E731
        out = {i: _coerce(CATALOG[i], v) for i, v in state.get("values", {}).items()
               if ok(i) and i != "clock_offset" and CATALOG[i]["access"] != "w"}
        if ok("clock_offset") and "time" in state:
            out["clock_offset"] = self.clock_offset(state["time"])
        return out

    def queue_command(self, capability: str, value) -> str:
        cat = CATALOG.get(capability)
        if cat is None or capability not in self.declared:
            raise ValueError(f"undeclared capability {capability}")
        if capability not in self.enabled:
            raise ValueError(f"disabled capability {capability}")
        if cat["access"] == "r":
            raise ValueError(f"read-only capability {capability}")
        t = cat["type"]
        if t == "none":
            value = None
        elif t == "boolean":
            if not isinstance(value, bool):
                raise ValueError("boolean expected")
        elif t == "number":
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError("number expected")
            decl = self.declared[capability]
            lo = max(x for x in (cat["min"], decl.get("min")) if x is not None) if (
                cat["min"] is not None or decl.get("min") is not None) else None
            hi = min(x for x in (cat["max"], decl.get("max")) if x is not None) if (
                cat["max"] is not None or decl.get("max") is not None) else None
            if (lo is not None and value < lo) or (hi is not None and value > hi):
                raise ValueError(f"{capability} out of range")
            value = round(value, 2)
            if value == int(value):
                value = int(value)
        else:
            raise ValueError(f"{capability} not commandable")
        self._counter += 1
        _LOG.debug("device %s: queued command %s for %s", self.entry_id, f"c{self._counter:x}", capability)
        cid = f"c{self._counter:x}"
        self._recent[cid] = capability
        while len(self._recent) > 64:
            del self._recent[next(iter(self._recent))]
        self._queue[capability] = {"id": cid, "capability": capability, "value": value,
                                   "issued_at": int(self._now())}
        if self._waiter and not self._waiter.done():
            self._waiter.set_result(None)
        return cid

    def take_commands(self) -> list[dict]:
        now = self._now()
        cmds = [c for c in self._queue.values() if now - c["issued_at"] <= COMMAND_TTL_S.get(c["capability"], COMMAND_TTL)]
        self._queue = {}
        return cmds

    def close(self) -> None:
        """Wake an in-flight long poll so it returns [] (like a superseded one)."""
        if self._waiter and not self._waiter.done():
            self._waiter.set_result("superseded")

    async def wait_commands(self, wait: float) -> list[dict]:
        if self._queue:
            return self.take_commands()
        if self._waiter and not self._waiter.done():
            self._waiter.set_result("superseded")
        fut = self._waiter = asyncio.get_running_loop().create_future()
        try:
            await asyncio.wait_for(asyncio.shield(fut), wait)
        except asyncio.TimeoutError:
            return []
        finally:
            if self._waiter is fut:
                self._waiter = None
        return [] if fut.result() == "superseded" else self.take_commands()
