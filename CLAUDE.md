# CLAUDE.md

Reference implementation of a Panel Control server: the normative executable reference for the wire contract, a testing simulator, and the source of `panel_control_server/core/`, which ha-control vendors. Part of the panel-control multi-repo ecosystem. Depends only on the contract (vendored in `contract/` at `contract.version`, never edited here, update via `sh sync-contract.sh`, verify with `--check`; `CONTRACT_SRC` overrides the source for a local clone). KISS/YAGNI.

Rules:
- `core/` has no framework imports (stdlib + asyncio only) and only relative imports (`tests/test_core_imports.py` enforces it), so the folder can be copied verbatim into `custom_components/panel_control/core/`.
- core data files (`wordlist.txt`, `catalog.json`) live inside `core/`; `catalog.json` is copied from the contract by `sync-contract.sh`, never edited.
- Protocol behavior changes start in the contract; core mirrors ha-control's algorithms, so change both or neither.
- Logging: `logging.getLogger(__name__)`; debug per request, info lifecycle (bind, hello with new capabilities), warning for auth/validation failures; never log tokens or serial numbers.

See README.md for commands.
