"""Optional action buttons derived from the product-type library.

These are opt-in because the RGP command catalog is shared across device
families.  A wrong business label could start a wash, dryer or descaling cycle.
The generic ``laufen_smartcontrol.send_command`` service is the safer escape
hatch for commands that are not confirmed for a specific appliance.
"""

from __future__ import annotations

import logging

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import LaufenApiError, LaufenError
from .const import DOMAIN
from .coordinator import LaufenRuntime
from .entity import LaufenEntity
from .library import (
    ACTION_LABEL_ALLOWLIST,
    command_is_action,
    command_slug,
    command_value,
    iter_commands,
)
from .telemetry import humanize_key

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    runtime: LaufenRuntime = hass.data[DOMAIN][entry.entry_id]
    if not runtime.enable_controls:
        return

    entities: list[LaufenCommandButton] = []
    seen_slugs: set[str] = set()
    for command in iter_commands(runtime.library):
        if not command_is_action(command):
            continue
        label = command.get("businessLabel")
        if not isinstance(label, str) or not label.strip():
            continue
        value = command_value(command)
        if value is None:
            if label in ACTION_LABEL_ALLOWLIST:
                value = ""
            else:
                _LOGGER.debug("Skipping %s: no explicit scalar command value", label)
                continue
        component_type_id = command.get("smartComponentTypeId")
        component_id = runtime.component_id_for_type(
            component_type_id,
            require_match=component_type_id is not None,
        )
        if component_id is None:
            _LOGGER.debug(
                "Skipping %s: no matching smart component for type %s",
                label,
                component_type_id,
            )
            continue
        base_slug = command_slug(command)
        slug = base_slug
        suffix = 2
        while slug in seen_slugs:
            slug = f"{base_slug}_{suffix}"
            suffix += 1
        seen_slugs.add(slug)
        entities.append(
            LaufenCommandButton(
                runtime.coordinator,
                runtime,
                command,
                component_id=component_id,
                value=value,
                unique_suffix=f"command_{slug}",
            )
        )

    if entities:
        _LOGGER.info(
            "Creating %d opt-in action buttons for product %s",
            len(entities),
            runtime.product_id,
        )
        async_add_entities(entities)


class LaufenCommandButton(LaufenEntity, ButtonEntity):
    """One library action exposed as a button."""

    def __init__(
        self,
        coordinator,
        runtime: LaufenRuntime,
        command: dict,
        *,
        component_id: int,
        value: str,
        unique_suffix: str,
    ) -> None:
        super().__init__(coordinator, runtime, unique_id_suffix=unique_suffix)
        self._command = command
        self._label = str(command.get("businessLabel"))
        self._component_id = component_id
        self._value = value
        self._attr_name = humanize_key(self._label)

    @property
    def available(self) -> bool:
        return super().available and self.runtime.enable_controls

    async def async_press(self) -> None:
        try:
            await self.runtime.api.async_send_command(
                self.runtime.product_id,
                self._component_id,
                self._label,
                self._value,
            )
        except (LaufenApiError, LaufenError) as err:
            raise HomeAssistantError(
                f"The LAUFEN cloud rejected command {self._label!r}: {err}"
            ) from err
        await self.runtime.coordinator.async_request_refresh()
