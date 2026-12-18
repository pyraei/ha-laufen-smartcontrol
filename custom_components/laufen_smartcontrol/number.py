"""Opt-in writable numeric parameters for LAUFEN SmartControl."""

from __future__ import annotations

import logging

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import LaufenApiError, LaufenError
from .const import DOMAIN
from .coordinator import LaufenRuntime
from .entity import LaufenEntity
from .library import (
    NUMBER_PARAMETER_ALLOWLIST,
    component_type_id,
    iter_parameters,
    parameter_is_writable,
    parameter_numeric_range,
)
from .telemetry import humanize_key, matching_telemetry_key, slugify

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    runtime: LaufenRuntime = hass.data[DOMAIN][entry.entry_id]
    if not runtime.enable_controls:
        return

    entities: list[LaufenParameterNumber] = []
    seen: set[str] = set()
    for parameter in iter_parameters(runtime.library):
        label = parameter.get("businessLabel")
        if not isinstance(label, str) or label not in NUMBER_PARAMETER_ALLOWLIST:
            continue
        if not parameter_is_writable(parameter):
            continue
        type_id = component_type_id(parameter)
        component_id = runtime.component_id_for_type(
            type_id,
            require_match=type_id is not None,
        )
        if component_id is None:
            _LOGGER.debug("Skipping number %s: component is unresolved", label)
            continue
        slug = slugify(label)
        if slug in seen:
            continue
        seen.add(slug)
        minimum, maximum = parameter_numeric_range(parameter)
        entities.append(
            LaufenParameterNumber(
                runtime.coordinator,
                runtime,
                parameter,
                component_id=component_id,
                minimum=minimum,
                maximum=maximum,
                unique_suffix=f"param_number_{slug}",
            )
        )

    if entities:
        _LOGGER.info(
            "Creating %d opt-in setting numbers for product %s",
            len(entities),
            runtime.product_id,
        )
        async_add_entities(entities)


class LaufenParameterNumber(LaufenEntity, NumberEntity):
    """A writable numeric parameter such as a wash timeout."""

    _attr_mode = NumberMode.BOX
    _attr_native_step = 1

    def __init__(
        self,
        coordinator,
        runtime: LaufenRuntime,
        parameter: dict,
        *,
        component_id: int,
        minimum: float,
        maximum: float,
        unique_suffix: str,
    ) -> None:
        super().__init__(coordinator, runtime, unique_id_suffix=unique_suffix)
        self._parameter = parameter
        self._label = str(parameter.get("businessLabel"))
        self._component_id = component_id
        self._attr_name = humanize_key(self._label)
        self._attr_native_min_value = minimum
        self._attr_native_max_value = maximum
        self._optimistic: float | None = None

    @property
    def native_value(self) -> float | None:
        telemetry_key = matching_telemetry_key(self.normalized, self._label)
        if telemetry_key:
            value = self.normalized.get(telemetry_key)
            raw = getattr(value, "value", None)
            try:
                parsed = float(str(raw))
            except (TypeError, ValueError):
                parsed = None
            if parsed is not None:
                self._optimistic = None
                return parsed
        return self._optimistic

    @property
    def available(self) -> bool:
        return super().available and self.runtime.enable_controls

    @property
    def extra_state_attributes(self):
        return {
            "business_label": self._label,
            "smart_component_type_id": component_type_id(self._parameter),
            "component_id": self._component_id,
        }

    async def async_set_native_value(self, value: float) -> None:
        integer = int(round(value))
        try:
            await self.runtime.api.async_send_command(
                self.runtime.product_id,
                self._component_id,
                self._label,
                str(integer),
            )
        except (LaufenApiError, LaufenError) as err:
            raise HomeAssistantError(
                f"The LAUFEN cloud rejected {self._label}={integer}: {err}"
            ) from err
        self._optimistic = float(integer)
        await self.runtime.coordinator.async_request_refresh()
