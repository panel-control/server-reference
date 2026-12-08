"""Catalog default for which declared capabilities are enabled (hosts may override via Host.compute_enabled)."""
from .runtime import CATALOG


def default_enabled(cap_id: str) -> bool:
    c = CATALOG[cap_id]
    return c["category"] in ("control", "sensor") and not c["sensitive"]
