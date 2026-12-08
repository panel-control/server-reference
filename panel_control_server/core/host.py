"""The seam between the protocol core and its host (Home Assistant, the reference server, ...).

All hooks are synchronous and called from the event loop; the defaults do nothing, so a host overrides
only what it needs. Hooks must not raise.
"""
from __future__ import annotations

from typing import Any

from .enablement import default_enabled
from .runtime import DeviceRuntime


class Host:
    def compute_enabled(self, entry_id: str, runtime: DeviceRuntime) -> set[str]:
        """Enabled capabilities among runtime.declared; called after every hello. Default: catalog defaults."""
        return {c for c in runtime.declared if default_enabled(c)}

    def entry_bound(self, entry_id: str, device_id: str) -> None:
        """First request bound the entry to device_id: persist it."""

    def hello_received(self, entry_id: str, runtime: DeviceRuntime) -> None:
        """Hello applied (runtime.declared / .device / .enabled are current): persist declared + device."""

    def state_received(self, entry_id: str, values: dict[str, Any]) -> None:
        """State applied; values are the accepted, coerced values (enabled, declared, readable only)."""
