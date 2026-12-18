"""Opt-in writable select entities for LAUFEN SmartControl parameters."""

from __future__ import annotations

import logging

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import LaufenApiError, LaufenError
from .const import DOMAIN
from .coordinator import LaufenRuntime
from .entity import LaufenEntity
from .library import (
    SELECT_PARAMETER_ALLOWLIST,
    component_type_id,
    iter_parameters,
    parameter_is_writable,
    parameter_options,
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

    entities: list[LaufenParameterSelect] = []
    seen: set[str] = set()
    for parameter in iter_parameters(runtime.library):
        label = parameter.get("businessLabel")
        if not isinstance(label, str) or label not in SELECT_PARAMETER_ALLOWLIST:
            continue
        if not parameter_is_writable(parameter):
            continue
        options = parameter_options(parameter)
        if not options:
            continue
        type_id = component_type_id(parameter)
        component_id = runtime.component_id_for_type(
            type_id,
            require_match=type_id is not None,
        )
        if component_id is None:
            _LOGGER.debug("Skipping select %s: component is unresolved", label)
            continue
        slug = slugify(label)
        if slug in seen:
            continue
        seen.add(slug)
        entities.append(
            LaufenParameterSelect(
                runtime.coordinator,
                runtime,
                parameter,
                options=options,
                component_id=component_id,
                unique_suffix=f"param_select_{slug}",
            )
        )

    if entities:
        _LOGGER.info(
            "Creating %d opt-in setting selects for product %s",
            len(entities),
            runtime.product_id,
        )
        async_add_entities(entities)


class LaufenParameterSelect(LaufenEntity, SelectEntity):
    """A writable enum parameter such as water temperature level."""

    def __init__(
        self,
        coordinator,
        runtime: LaufenRuntime,
        parameter: dict,
        *,
        options: list[dict[str, str]],
        component_id: int,
        unique_suffix: str,
    ) -> None:
        super().__init__(coordinator, runtime, unique_id_suffix=unique_suffix)
        self._parameter = parameter
        self._label = str(parameter.get("businessLabel"))
        self._component_id = component_id
        self._option_value_by_label = {
            option["label"]: option["value"] for option in options
        }
        self._option_label_by_value = {
            option["value"]: option["label"] for option in options
        }
        self._attr_name = humanize_key(self._label)
        self._attr_options = list(self._option_value_by_label)
        self._optimistic: str | None = None

    @property
    def current_option(self) -> str | None:
        telemetry_key = matching_telemetry_key(self.normalized, self._label)
        if telemetry_key:
            value = self.normalized.get(telemetry_key)
            raw = str(getattr(value, "value", "")).strip()
            label = self._option_label_by_value.get(raw)
            if label is not None:
                self._optimistic = None
                return label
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

    async def async_select_option(self, option: str) -> None:
        value = self._option_value_by_label.get(option)
        if value is None:
            raise HomeAssistantError(f"Unknown option {option!r}")
        try:
            await self.runtime.api.async_send_command(
                self.runtime.product_id,
                self._component_id,
                self._label,
                value,
            )
        except (LaufenApiError, LaufenError) as err:
            raise HomeAssistantError(
                f"The LAUFEN cloud rejected {self._label}={value}: {err}"
            ) from err
        self._optimistic = option
        await self.runtime.coordinator.async_request_refresh()
