# Device config file (normative)

The plain-text file that tells a device agent where its host is and how to authenticate. Every device uses the same format; where the file lives is device specific (EY21: `/mnt/us/extensions/panel-control/config`). Writers (config UIs) and readers (agent runners) must both follow this page and pass `config-fixtures/`.

## Keys

| Key | Required | Meaning |
|---|---|---|
| `url` | yes | Home Assistant base URL only, no path, e.g. `http://192.168.1.10:8123` (`http://` or `https://`). The client appends `/api/panel_control/<endpoint>` |
| `token` | yes | the passphrase |
| `send_serial` | no | `1` = send the device serial in hello, default off |

`device_name` was removed in contract 2.1.0: clients have no name setting (the device is named in Home Assistant, rename it there). If present in an old file it is an unknown key: ignored by readers, preserved by writers.

Unknown keys are ignored by readers and must be preserved by writers, as must comments and other lines.

## Parsing rules

1. The file is UTF-8. All `CR` characters are ignored. A leading BOM (EF BB BF) is ignored.
2. Process line by line. Trim whitespace (space, tab) around the whole line; skip empty lines, lines starting with `#` and lines without `=`.
3. Split at the first `=`. Trim whitespace around key and value (so `=` inside a token is fine; `#` only starts a comment at the line start).
4. If the value is at least 2 characters and starts and ends with `"`, remove exactly that one pair. No trimming after that.
5. Only the three keys above are read. If a key appears more than once, the last one wins (except `send_serial`, see 7).
6. Remove every trailing `/` from `url`. Then, if `url` ends with `/api/panel_control/<something>` (`<something>` is one or more characters other than `/`; a trailing slash was already removed), strip that suffix (migration of v1 urls; fixtures `url-migrate-*`).
7. `send_serial` is true only for the value exactly `1`; anything else is false. It is sticky: once any occurrence is exactly `1`, a later `send_serial=0` does not reset it (fixture `serial-sticky`).

## Device id (client-owned state)

Every request carries `X-Panel-Device: <device_id>` (see `README.md`). The client generates it automatically on first run as a random UUID (lowercase 8-4-4-4-12 hex) and persists it. It is stored outside this config file, it is not a config key, and it is not user-editable (no settings UI). It must survive restarts and config rewrites; losing it makes the host see a new device (`409 device_mismatch` until the passphrase is regenerated).

## Validity

The config is valid only if, after the rules above (including the suffix strip), `url` starts with `http://` or `https://` followed by at least one character, and `token` is non-empty. Otherwise it is invalid and the agent must not start (it reports the reason). An unreadable or missing file is invalid.

## Golden fixtures

`config-fixtures/<name>.conf` is the input, `<name>.expected` the result: either the single line `invalid`, or exactly three lines `url=`, `token=`, `send_serial=0|1` (in that order, value is everything after the first `=`). Names starting with `invalid-` expect `invalid`. A reader passes if it parses every `.conf` to its `.expected`.
