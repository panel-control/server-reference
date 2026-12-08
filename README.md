# panel-control / server-reference

Reference [Panel Control](https://github.com/panel-control/contract) server. Three roles: the executable reference for the wire contract (`/api/panel_control/{hello,state,commands,config}`), a simulator to develop clients against, and the source of `panel_control_server/core/`, the protocol logic that the Home Assistant integration vendors.

## Run

```
uv venv .venv && uv pip install -e '.[dev]'
.venv/bin/python -m panel_control_server run [--host 0.0.0.0] [--port 8123] [--state FILE]   # default state: ./panel-control-state.json (holds passphrases)
```

The other commands talk to a running server over `/_sim/` (accepted from loopback only; `--server URL` before the command, default `http://127.0.0.1:8123`):

```
python -m panel_control_server pair [--url BASE]   # prints entry=, url=, token= (client config)
python -m panel_control_server devices             # entry, bound device id, last contact, hello summary
python -m panel_control_server state [entry]       # latest values
python -m panel_control_server send <entry> <command> [json]   # e.g. send e1 brightness 40 | send e1 sleep
python -m panel_control_server unbind <entry>      # new passphrase = unbind; prints the new token
```

Test hooks (simulator only, never in `core/`):

```
python -m panel_control_server run --request-log FILE   # appends "METHOD path?query auth=... body=..." and "dev=..." per contract request, "CLIENT-ERROR <endpoint> <status>" when a request got 400/404
python -m panel_control_server enable <entry> [id ...]  # pin the enabled capabilities (applied at every hello); no ids = catalog defaults
python -m panel_control_server fault <endpoint> '<json>' # scripted replies, consumed in order; [] clears
```

A fault entry is an object with any of: `status`/`body` (static reply, core not consulted), `patch` (deep-merged into the real 200 reply, e.g. `{"heartbeat_s":2}`), `delay` (seconds), `nowait` (long poll answers at once), `times` (default 1, `null` = forever).

Commands are the contract's writable capabilities: `brightness`, `warmth` (number), `keep_awake` (boolean), `refresh_screen`, `sleep` (no argument).

Tests: `.venv/bin/python -m pytest -q`. Protocol tests run against the core directly and over HTTP against the aiohttp server, with responses validated against `contract/schema` and the fixtures.

## The core seam

`core/` is framework-free (stdlib + asyncio), relative imports only. A host builds a `PanelServer(host: Host)`, registers entries, and feeds it transport-neutral requests:

```python
panel = PanelServer(MyHost())
panel.add_entry(entry_id, passphrase, device_id=None, declared=None, device=None)  # restore from persistence; 409 hello_required until a hello
panel.remove_entry(entry_id)
status, body = await panel.handle(Request(method, endpoint, remote, headers, query, json_body))
wire = dumps(body)  # compact JSON as the contract requires
panel.entries[eid].runtime.queue_command("brightness", 40)  # DeviceRuntime
```

`Host` (all optional, synchronous, must not raise): `compute_enabled(entry_id, runtime) -> set[str]` (after every hello; default = catalog defaults), `entry_bound(entry_id, device_id)`, `hello_received(entry_id, runtime)` (persist `runtime.declared` / `runtime.device`), `state_received(entry_id, values)`.

Auth order, error codes and the 429 lockout (keyed on the socket peer, never `X-Forwarded-For`) are exactly the contract's.

## Vendoring core into a host

Copy `panel_control_server/core/` verbatim to e.g. `custom_components/panel_control/core/` (it contains `wordlist.txt` and `catalog.json`). `sh sync-contract.sh` refreshes `contract/` and `core/catalog.json` from the tag in `contract.version`.
