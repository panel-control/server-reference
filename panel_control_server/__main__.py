"""CLI: `python -m panel_control_server run|pair|devices|state|send|unbind`. Everything but `run` talks to a running server over /_sim/ (loopback)."""
import argparse
import json
import sys
import urllib.error
import urllib.request

from aiohttp import web


def _call(args, method, path, body=None):
    req = urllib.request.Request(f"{args.server}/_sim/{path}", method=method,
                                 data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        sys.exit(f"error: {e.code} {e.read().decode()}")
    except OSError as e:
        sys.exit(f"error: server unreachable at {args.server}: {e}")


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="panel_control_server")
    p.add_argument("--server", default="http://127.0.0.1:8123", help="running server (non-run commands)")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--host", default="0.0.0.0")
    r.add_argument("--port", type=int, default=8123)
    r.add_argument("--state", default="panel-control-state.json")
    r.add_argument("--request-log", help="append every contract request (method, path, auth, body, device header) to FILE")
    pr = sub.add_parser("pair")
    pr.add_argument("--url", help="base URL printed for the client (default: --server)")
    sub.add_parser("devices")
    s = sub.add_parser("state")
    s.add_argument("entry", nargs="?")
    sd = sub.add_parser("send")
    sd.add_argument("entry")
    sd.add_argument("command")
    sd.add_argument("args", nargs="?", help="JSON value, e.g. 40 or true; omit for press commands")
    en = sub.add_parser("enable", help="pin the enabled capabilities of an entry (none given = catalog defaults)")
    en.add_argument("entry")
    en.add_argument("ids", nargs="*")
    fa = sub.add_parser("fault", help="script replies of an endpoint (test hook), see README")
    fa.add_argument("endpoint")
    fa.add_argument("faults", help="JSON object or list; [] clears")
    u = sub.add_parser("unbind")
    u.add_argument("entry")
    a = p.parse_args(argv)

    if a.cmd == "run":
        import logging
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
        from .server import create_app
        web.run_app(create_app(a.state, a.request_log), host=a.host, port=a.port)
    elif a.cmd == "pair":
        d = _call(a, "POST", "pair", {})
        print(f"entry={d['entry']}\nurl={a.url or a.server}\ntoken={d['token']}")
    elif a.cmd == "devices":
        for d in _call(a, "GET", "devices"):
            dev = d["device"]
            summary = f"{dev.get('model', '?')} {dev.get('sw_version', '')}, {len(d['capabilities'])} capabilities" \
                if dev else "no hello yet"
            print(f"{d['entry']}  bound={d['device_id'] or '-'}  last_contact={d['last_contact'] or '-'}  {summary}")
    elif a.cmd == "state":
        print(json.dumps(_call(a, "GET", "state" + (f"?entry={a.entry}" if a.entry else "")), indent=1))
    elif a.cmd == "send":
        try:
            val = json.loads(a.args) if a.args is not None else None
        except ValueError:
            sys.exit("error: args must be JSON")
        print(_call(a, "POST", "send", {"entry": a.entry, "command": a.command, "args": val})["id"])
    elif a.cmd == "enable":
        print(" ".join(_call(a, "POST", "enable", {"entry": a.entry, "enabled": a.ids or None})["enabled"]))
    elif a.cmd == "fault":
        try:
            faults = json.loads(a.faults)
        except ValueError:
            sys.exit("error: faults must be JSON")
        print(_call(a, "POST", "fault", {"endpoint": a.endpoint, "faults": faults})["queued"])
    elif a.cmd == "unbind":
        d = _call(a, "POST", "unbind", {"entry": a.entry})
        print(f"entry={d['entry']}\ntoken={d['token']}")


if __name__ == "__main__":
    main()
