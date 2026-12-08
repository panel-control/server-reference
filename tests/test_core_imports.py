import ast
import sys
from pathlib import Path

CORE = Path(__file__).resolve().parents[1] / "panel_control_server" / "core"
ALLOWED = set(sys.stdlib_module_names)


def test_core_has_only_stdlib_and_relative_imports():
    for f in CORE.glob("*.py"):
        for n in ast.walk(ast.parse(f.read_text())):
            if isinstance(n, ast.ImportFrom) and n.level:
                assert n.level == 1, f"{f.name}: only same-package relative imports"
                continue
            mods = [a.name for a in n.names] if isinstance(n, ast.Import) else \
                [n.module] if isinstance(n, ast.ImportFrom) else []
            for m in mods:
                assert m.split(".")[0] in ALLOWED, f"{f.name}: forbidden import {m}"


def test_core_catalog_matches_contract():
    root = CORE.parents[1]
    assert (CORE / "catalog.json").read_bytes() == (root / "contract/catalog.json").read_bytes()
