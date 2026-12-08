import asyncio
import json
from unittest.mock import patch

import pytest

from conftest import CONTRACT, DEV, OTHER, PASS
from panel_control_server.core import handlers


async def test_hello_ok_returns_config(setup):
    status, body, _ = await setup.dev.hello()
    assert status == 200 and body["contract"] == 2
    assert "brightness" in body["config"]["enabled"] and "ssid" not in body["config"]["enabled"]


async def test_wrong_token_401_then_lockout_429(setup):
    bad = setup.other("nope")
    for _ in range(10):
        assert (await bad.hello())[0] == 401
    assert (await bad.hello())[0] == 429


async def test_token_normalization_accepted(setup):
    for tok in (PASS.upper(), PASS.replace("-", " "), f"  {PASS} "):
        assert (await setup.other(tok).hello())[0] == 200


async def test_missing_header_401(setup):
    status, _ = await setup.send("POST", "hello", {}, {}, {})
    assert status == 401


async def test_bad_device_header_400(setup):
    for bad in (None, "", "nope", DEV.upper(), DEV + "0"):
        status, body, _ = await setup.other(device_id=bad).hello()
        assert (status, body["error"]) == (400, "bad_device_id")


async def test_binds_on_first_request(setup):
    assert setup.panel.entries["e1"].device_id is None
    assert (await setup.dev.hello())[0] == 200
    assert setup.panel.entries["e1"].device_id == DEV
    assert (await setup.dev.state({}))[0] == 200


async def test_other_device_409_after_binding(setup):
    await setup.dev.hello()
    status, body, _ = await setup.other(device_id=OTHER).hello()
    assert (status, body["error"]) == (409, "device_mismatch")
    assert (await setup.dev.hello())[0] == 200


async def test_device_bound_elsewhere_409(setup):
    setup.panel.add_entry("e2", "other-pass-word-here", OTHER)
    status, body, _ = await setup.other(device_id=OTHER).hello()
    assert (status, body["error"]) == (409, "device_mismatch")
    assert setup.panel.entries["e1"].device_id is None


async def test_invalid_payload_400(setup):
    h = json.loads((CONTRACT / "fixtures/invalid/hello-lock-capability.json").read_text())
    status, body, _ = await setup.dev.hello(h)
    assert (status, body["error"]) == (400, "invalid_payload")


async def test_unsupported_contract_400(setup):
    status, body, _ = await setup.dev.hello({"contract": 1})
    assert (status, body["error"]) == (400, "unsupported_contract")


async def test_state_before_hello_409(setup):
    status, body, _ = await setup.dev.state({})
    assert (status, body["error"]) == (409, "hello_required")


async def test_commands_before_hello_409(setup):
    assert (await setup.dev.commands())[0] == 409


async def test_config_before_hello_409(setup):
    assert (await setup.dev.config())[0] == 409


async def test_state_updates_and_returns_config_rev(setup):
    _, h, _ = await setup.dev.hello()
    status, body, _ = await setup.dev.state({"battery_level": 80})
    assert status == 200 and body["config_rev"] == h["config"]["config_rev"]


async def test_state_malformed_ack_400(setup):
    await setup.dev.hello()
    for acks in ([{}], [{"ok": True}], [{"id": "c1"}], ["x"], [{"id": 1, "ok": True}]):
        status, body, _ = await setup.dev.state({}, body={"time": 1, "values": {}, "acks": acks})
        assert (status, body["error"]) == (400, "invalid_payload")


async def test_commands_long_poll_returns_queued_command(setup):
    await setup.dev.hello()
    task = asyncio.create_task(setup.dev.commands(wait=5))
    await asyncio.sleep(0.1)
    setup.rt.queue_command("brightness", 40)
    status, body, _ = await task
    assert status == 200 and body["commands"][0]["capability"] == "brightness"
    assert body["commands"][0]["value"] == 40


async def test_commands_wait_clamped(setup):
    await setup.dev.hello()
    loop = asyncio.get_running_loop()
    with patch.object(handlers, "MAX_WAIT_S", 0.4):
        for w, held in (("-5", False), ("0", False), ("abc", False), ("nan", False), ("", False),
                        ("9999", True), ("inf", True)):
            t0 = loop.time()
            status, body, _ = await asyncio.wait_for(setup.dev.commands(wait=w), 3)
            dt = loop.time() - t0
            assert status == 200 and body["commands"] == []
            assert (0.35 <= dt < 1.5) if held else dt < 0.3, (w, dt)


async def test_surrogate_token_is_401_and_counts(setup):
    # raw 0xFF header bytes reach the core as lone surrogates (surrogateescape)
    bad = setup.other("\udcff")
    for _ in range(10):
        assert (await bad.hello())[0] == 401
    assert (await bad.hello())[0] == 429


async def _hello_mut(dev, mutate):
    h = json.loads((CONTRACT / "fixtures" / "valid" / "hello-ey21.json").read_text())
    mutate(h)
    return (await dev.hello(h))[0]


async def test_hello_rejects_min_gt_max_and_long_strings(setup):
    dev = setup.dev
    assert await _hello_mut(dev, lambda h: h["capabilities"].__setitem__(
        0, {"id": "brightness", "min": 50, "max": 10})) == 400
    for key in ("name", "manufacturer", "model", "sw_version", "hw_version", "mac"):
        assert await _hello_mut(dev, lambda h, k=key: h["device"].__setitem__(k, "x" * 201)) == 400
    assert await _hello_mut(dev, lambda h: h.__setitem__("agent_version", "x" * 201)) == 400
    assert await _hello_mut(dev, lambda h: h["device"].__setitem__("name", "x" * 200)) == 200


async def test_responses_are_compact_fixed_order(setup):
    dev, rt = setup.dev, setup.rt
    _, h, raw = await dev.hello()
    assert raw == json.dumps(h, separators=(",", ":"))
    assert list(h) == ["contract", "heartbeat_s", "poll_wait_s", "config"]
    assert list(h["config"]) == ["config_rev", "enabled", "interval_s"]
    _, s, raw = await dev.state({"battery_level": 1})
    assert raw == json.dumps(s, separators=(",", ":")) and list(s) == ["config_rev"]
    rt.queue_command("brightness", 40)
    _, c, raw = await dev.commands()
    assert raw == json.dumps(c, separators=(",", ":"))
    assert list(c) == ["config_rev", "commands"]
    assert list(c["commands"][0]) == ["id", "capability", "value", "issued_at"]
    _, cf, raw = await dev.config()
    assert raw == json.dumps(cf, separators=(",", ":"))
    assert list(cf) == ["config_rev", "enabled", "interval_s"]


async def test_concurrent_polls_newer_wins(setup):
    await setup.dev.hello()
    t1 = asyncio.create_task(setup.dev.commands(wait=5))
    await asyncio.sleep(0.1)
    t2 = asyncio.create_task(setup.dev.commands(wait=5))
    await asyncio.sleep(0.1)
    setup.rt.queue_command("brightness", 10)
    assert (await t1)[1]["commands"] == []
    assert (await t2)[1]["commands"][0]["value"] == 10


async def test_config_endpoint(setup):
    _, h, _ = await setup.dev.hello()
    status, cf, _ = await setup.dev.config()
    assert status == 200 and cf == h["config"]


async def test_error_precedence(setup):
    dev = setup.dev
    bad = setup.other("bad", None)
    assert (await bad.hello())[0] == 401  # token before device header
    assert (await setup.other(device_id="x").hello())[0] == 400  # header before binding
    assert (await dev.hello({"contract": 1}))[1]["error"] == "unsupported_contract"
    assert (await setup.other(device_id=OTHER).hello())[0] == 409  # mismatch before contract/schema
    await dev.hello()
    # state before hello on a restored runtime, with an invalid body too
    setup.rt.restore(list(setup.rt.declared.values()))
    status, body, _ = await dev.state({}, body={"junk": 1})
    assert (status, body["error"]) == (409, "hello_required")
    for _ in range(10):
        await bad.hello()
    assert (await dev.hello())[0] == 429  # locked IP, valid token


async def test_command_value_formatting(setup):
    await setup.dev.hello()
    setup.rt.queue_command("brightness", 0.00001)
    _, _, raw = await setup.dev.commands()
    assert '"value":0,' in raw
    setup.rt.queue_command("brightness", 12.345)
    _, _, raw = await setup.dev.commands()
    assert "e" not in raw.split('"value":')[1].split(",")[0].lower()


async def test_x_forwarded_for_ignored(setup):
    # failures from "different" forwarded IPs still count against the socket peer
    for i in range(10):
        bad = setup.other("wrong")
        h = {**bad.headers(), "X-Forwarded-For": f"9.9.9.{i}"}
        assert (await setup.send("POST", "hello", h, {}, {}))[0] == 401
    assert (await setup.dev.hello())[0] == 429


HUGE = 10**400


async def test_huge_ints_rejected_cleanly(setup):
    for k in ("min", "max"):
        h = {"contract": 2, "agent_version": "1", "capabilities": [{"id": "brightness", k: HUGE}],
             "device": {"name": "a", "manufacturer": "b", "model": "c", "sw_version": "d"}}
        assert (await setup.dev.hello(h))[0] == 400
    await setup.dev.hello()
    assert (await setup.dev.state({"brightness": HUGE}))[0] == 400
    assert (await setup.dev.state({"brightness": 5}))[0] == 200


@pytest.mark.parametrize("t,status", [(-1, 400), (4102444801, 400), (HUGE, 400),
                                      (0, 200), (4102444800, 200)])
async def test_state_time_bounds(setup, t, status):
    await setup.dev.hello()
    assert (await setup.dev.state({}, time=t))[0] == status


def _hello_with(**cap):
    return {"contract": 2, "agent_version": "1", "capabilities": [{"id": "brightness", **cap}],
            "device": {"name": "a", "manufacturer": "b", "model": "c", "sw_version": "d"}}


@pytest.mark.parametrize("n,status", [(2**1024 - 1, 400), (2**1024 - 2**970, 400), (2**1023, 200)])
async def test_float_boundary_ints(setup, n, status):
    for k in ("min", "max"):
        assert (await setup.dev.hello(_hello_with(**{k: n})))[0] == status
    await setup.dev.hello()
    assert (await setup.dev.state({"brightness": n}))[0] == status
    assert (await setup.dev.state({"brightness": 5}))[0] == 200


async def test_bad_token_logs_warning_without_secret(setup, caplog):
    caplog.set_level("DEBUG", logger="panel_control_server")
    assert (await setup.other("secret-bad-token").hello())[0] == 401
    assert "Unauthorized request" in caplog.text
    assert "secret-bad-token" not in caplog.text and PASS not in caplog.text


async def test_first_contact_logs_bind_info(setup, caplog):
    caplog.set_level("INFO", logger="panel_control_server")
    assert (await setup.dev.hello())[0] == 200
    assert any(r.levelname == "INFO" and "bound to device" in r.getMessage() for r in caplog.records)
    assert PASS not in caplog.text


async def test_unknown_endpoint_404(setup):
    assert (await setup.send("GET", "nope", setup.dev.headers(), {}, None))[0] == 404


async def test_host_hooks(setup):
    from panel_control_server.core import Host
    calls = []

    class H(Host):
        def entry_bound(self, eid, did): calls.append(("bound", eid, did))
        def hello_received(self, eid, rt): calls.append(("hello", eid, "enabled=" + ",".join(sorted(rt.enabled))))
        def state_received(self, eid, values): calls.append(("state", eid, values))
        def compute_enabled(self, eid, rt): return {"battery_level"}

    setup.panel.host = H()
    _, h, _ = await setup.dev.hello()
    await setup.dev.state({"battery_level": 7, "brightness": 1})
    assert calls[:2] == [("bound", "e1", DEV), ("hello", "e1", "enabled=battery_level")]
    assert h["config"]["enabled"] == ["battery_level"]
    assert calls[-1] == ("state", "e1", {"battery_level": 7})


async def test_hello_without_device_name_ok(setup):
    # contract 2.1.0: device.name is optional; hosts fall back to model
    for fixture in ("hello-ey21", "hello-empty-capabilities"):
        h = json.loads((CONTRACT / "fixtures" / "valid" / f"{fixture}.json").read_text())
        h["device"].pop("name", None)
        assert (await setup.dev.hello(h))[0] == 200
    assert (await setup.dev.hello(_hello_with()))[0] == 200
    bad = _hello_with()
    bad["device"]["name"] = 5
    assert (await setup.dev.hello(bad))[0] == 400
