"""Payload validation for hello/state (hand-written like ha-control; the schemas are checked in tests)."""
from __future__ import annotations

import math

from .runtime import CATALOG

MAX_STR = 200
MAX_TIME = 4102444800  # year 2100
_DEVICE_REQ = ("manufacturer", "model", "sw_version")
_DEVICE_OPT = ("name", "hw_version", "mac", "serial_number")
SAFE_DEVICE = ("name", "manufacturer", "model", "sw_version", "hw_version", "mac")


def _num(v) -> bool:
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        try:
            float(v)  # must be float-convertible: later host/entity code calls float()
        except OverflowError:
            return False
        return True
    return isinstance(v, float) and math.isfinite(v)


def _keys_ok(d, required, optional=()) -> bool:
    return isinstance(d, dict) and set(required) <= set(d) <= set(required) | set(optional)


def validate_hello(b) -> str | None:
    if not _keys_ok(b, ("contract", "agent_version", "device", "capabilities")):
        return "bad hello shape"
    if not isinstance(b["agent_version"], str) or len(b["agent_version"]) > MAX_STR:
        return "agent_version"
    d = b["device"]
    if not _keys_ok(d, _DEVICE_REQ, _DEVICE_OPT) or not all(isinstance(v, str) and len(v) <= MAX_STR for v in d.values()):
        return "bad device"
    caps = b["capabilities"]
    if not isinstance(caps, list):
        return "capabilities"
    seen = set()
    for c in caps:
        if not _keys_ok(c, ("id",), ("min", "max")):
            return "bad capability"
        if not isinstance(c["id"], str) or c["id"] not in CATALOG or c["id"] in seen:
            return "unknown or duplicate capability"
        seen.add(c["id"])
        if not all(_num(c[k]) for k in ("min", "max") if k in c):
            return "bad min/max"
        if "min" in c and "max" in c and c["min"] > c["max"]:
            return "min greater than max"
    return None


def validate_state(b) -> str | None:
    if not _keys_ok(b, ("time", "values", "acks")):
        return "bad state shape"
    if isinstance(b["time"], bool) or not isinstance(b["time"], int) or not 0 <= b["time"] <= MAX_TIME:
        return "time"
    if not isinstance(b["values"], dict):
        return "values"
    for k, v in b["values"].items():
        if k not in CATALOG:
            return f"unknown capability {k}"
        if v is not None and not isinstance(v, (bool, str)) and not _num(v):
            return f"bad value for {k}"
    if not isinstance(b["acks"], list):
        return "acks"
    for a in b["acks"]:
        if not _keys_ok(a, ("id", "ok"), ("error",)) or not isinstance(a["id"], str) \
                or not isinstance(a["ok"], bool) or not isinstance(a.get("error", ""), str):
            return "bad ack"
    return None


def clean_caps(items: list) -> list[dict]:
    """Restore helper: keep known, unique ids; keep min/max only if both are finite numbers (or absent) and ordered."""
    out: dict[str, dict] = {}
    for c in items:
        if not isinstance(c, dict) or not isinstance(c.get("id"), str) or c["id"] not in CATALOG \
                or c["id"] in out:
            continue
        b = {k: c[k] for k in ("min", "max") if k in c}
        if not all(_num(v) for v in b.values()) or (len(b) == 2 and b["min"] > b["max"]):
            b = {}
        out[c["id"]] = {"id": c["id"], **b}
    return list(out.values())


def clean_device(dev) -> dict[str, str]:
    return {k: v for k, v in dev.items() if k in SAFE_DEVICE and isinstance(v, str)} \
        if isinstance(dev, dict) else {}
