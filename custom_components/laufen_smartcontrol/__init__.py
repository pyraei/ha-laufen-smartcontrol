"""Set up the LAUFEN SmartControl integration."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .api import LaufenApiError, LaufenError
from .const import (
    ATTR_BUSINESS_LABEL,
    ATTR_ENTRY_ID,
    ATTR_PRODUCT_ID,
    ATTR_REFRESH,
    ATTR_SMART_COMPONENT_ID,
    ATTR_VALUE,
    DOMAIN,
    EVENT_COMMAND_SENT,
    PLATFORMS,
)
from .coordinator import LaufenRuntime, async_setup_runtime

_LOGGER = logging.getLogger(__name__)

SEND_COMMAND_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY_ID): cv.string,
        vol.Optional(ATTR_PRODUCT_ID): vol.All(vol.Coerce(int), vol.Range(min=0)),
        vol.Optional(ATTR_SMART_COMPONENT_ID): vol.All(
            vol.Coerce(int), vol.Range(min=0)
        ),
        vol.Required(ATTR_BUSINESS_LABEL): vol.All(cv.string, vol.Length(min=1)),
        vol.Optional(ATTR_VALUE, default=""): vol.Any(bool, int, float, cv.string),
        vol.Optional(ATTR_REFRESH, default=True): cv.boolean,
    }
)

REFRESH_SCHEMA = vol.Schema({vol.Optional(ATTR_ENTRY_ID): cv.string})


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register integration-level services once."""

    hass.data.setdefault(DOMAIN, {})

    async def _async_send_command(call: ServiceCall) -> None:
        runtime = _resolve_runtime(hass, call.data.get(ATTR_ENTRY_ID))
        business_label = call.data.get(ATTR_BUSINESS_LABEL)
        if not isinstance(business_label, str) or not business_label.strip():
            raise ServiceValidationError("business_label is required")
        business_label = business_label.strip()

        value = call.data.get(ATTR_VALUE, "")
        if isinstance(value, (dict, list)):
            raise ServiceValidationError("value must be a string, number or boolean")
        if isinstance(value, bool):
            value = "1" if value else "0"
        elif isinstance(value, (int, float)):
            value = str(value)

        requested_product_id = call.data.get(ATTR_PRODUCT_ID)
        if (
            requested_product_id is not None
            and int(requested_product_id) != runtime.product_id
        ):
            raise ServiceValidationError(
                "product_id does not match the device configured for this entry"
            )
        product_id = runtime.product_id

        requested_component_id = call.data.get(ATTR_SMART_COMPONENT_ID)
        if requested_component_id is not None:
            allowed_components = set(runtime.component_by_type.values())
            if allowed_components and int(requested_component_id) not in allowed_components:
                raise ServiceValidationError(
                    "smart_component_id does not belong to this product"
                )
            component_id = int(requested_component_id)
        else:
            component_id = runtime.smart_component_id
        if component_id is None:
            raise ServiceValidationError(
                "smart_component_id is not known for this device; set it in the "
                "integration options or pass it explicitly"
            )

        try:
            await runtime.api.async_send_command(
                product_id,
                component_id,
                business_label,
                value,
            )
        except (LaufenApiError, LaufenError) as err:
            raise HomeAssistantError(
                f"The LAUFEN cloud rejected command {business_label!r}: {err}"
            ) from err

        hass.bus.async_fire(
            EVENT_COMMAND_SENT,
            {
                ATTR_ENTRY_ID: runtime.entry.entry_id,
                ATTR_PRODUCT_ID: product_id,
                ATTR_SMART_COMPONENT_ID: component_id,
                ATTR_BUSINESS_LABEL: business_label,
                ATTR_VALUE: value,
            },
        )

        if call.data.get(ATTR_REFRESH, True):
            await runtime.coordinator.async_request_refresh()

    async def _async_refresh(call: ServiceCall) -> None:
        runtime = _resolve_runtime(hass, call.data.get(ATTR_ENTRY_ID))
        await runtime.coordinator.async_request_refresh()

    hass.services.async_register(
        DOMAIN, "send_command", _async_send_command, schema=SEND_COMMAND_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, "refresh", _async_refresh, schema=REFRESH_SCHEMA
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up one LAUFEN device."""

    runtime = await async_setup_runtime(hass, entry)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = runtime

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_entry_updated))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""

    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    return unload_ok


async def _async_entry_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload only when user-facing options changed.

    Token rotation updates the entry data, not the options.  Reloading for a
    token update would re-run a refresh and can create a token-rotation loop.
    """

    runtime: LaufenRuntime | None = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if runtime is not None and dict(entry.options) == runtime.options_snapshot:
        return
    await hass.config_entries.async_reload(entry.entry_id)


def _resolve_runtime(hass: HomeAssistant, entry_id: Any) -> LaufenRuntime:
    runtimes: dict[str, LaufenRuntime] = hass.data.get(DOMAIN, {})
    if entry_id:
        runtime = runtimes.get(str(entry_id))
        if runtime is None:
            raise ServiceValidationError(f"Unknown LAUFEN config entry: {entry_id}")
        return runtime
    if len(runtimes) == 1:
        return next(iter(runtimes.values()))
    raise ServiceValidationError(
        "entry_id is required when more than one LAUFEN device is configured"
    )
