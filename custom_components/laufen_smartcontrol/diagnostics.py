"""Diagnostics support for LAUFEN SmartControl."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_ACCESS_TOKEN, CONF_REFRESH_TOKEN, DOMAIN


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return redacted diagnostics for a config entry."""

    data = dict(entry.data)
    for key in (CONF_REFRESH_TOKEN, CONF_ACCESS_TOKEN):
        if key in data:
            data[key] = "**REDACTED**"

    result: dict[str, Any] = {
        "entry": {
            "title": entry.title,
            "data": data,
            "options": dict(entry.options),
        },
        "runtime": None,
    }

    runtime = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if runtime is None:
        return result

    coordinator_data = runtime.coordinator.data or {}
    normalized = coordinator_data.get("normalized") or {}
    result["runtime"] = {
        "product": runtime.product,
        "library": runtime.library,
        "product_id": runtime.product_id,
        "smart_component_id": runtime.smart_component_id,
        "component_by_type": runtime.component_by_type,
        "coordinator": {
            "last_update_success": runtime.coordinator.last_update_success,
            "last_update_success_time": str(
                getattr(runtime.coordinator, "last_update_success_time", "")
            ),
            "telemetry": coordinator_data.get("telemetry"),
            "normalized": {
                key: {
                    "name": value.name,
                    "value": value.value,
                    "unit": value.unit,
                    "timestamp": value.timestamp,
                    "raw_key": value.raw_key,
                }
                for key, value in normalized.items()
            },
        },
    }
    return result
