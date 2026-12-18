"""Boolean telemetry entities for LAUFEN SmartControl."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import LaufenRuntime
from .entity import LaufenEntity
from .telemetry import TelemetryValue, coerce_bool, is_boolean_key

_BOOL_PREFIXES = ("error", "alarm", "fault", "warning")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    runtime: LaufenRuntime = hass.data[DOMAIN][entry.entry_id]
    coordinator = runtime.coordinator
    known: set[str] = set()

    def _entities_for(keys: list[str]) -> list[LaufenTelemetryBinarySensor]:
        normalized = (coordinator.data or {}).get("normalized") or {}
        result: list[LaufenTelemetryBinarySensor] = []
        for key in keys:
            value = normalized.get(key)
            if value is not None and _should_create_binary_sensor(key, value):
                result.append(LaufenTelemetryBinarySensor(coordinator, runtime, key))
        return result

    initial_keys = list(((coordinator.data or {}).get("normalized") or {}).keys())
    initial = _entities_for(initial_keys)
    for entity in initial:
        known.add(entity.key)
    if initial:
        async_add_entities(initial)

    @callback
    def _async_add_new_sensors() -> None:
        normalized = (coordinator.data or {}).get("normalized") or {}
        new_keys = [key for key in normalized if key not in known]
        if not new_keys:
            return
        new_entities = _entities_for(new_keys)
        if not new_entities:
            return
        for entity in new_entities:
            known.add(entity.key)
        async_add_entities(new_entities)

    entry.async_on_unload(coordinator.async_add_listener(_async_add_new_sensors))


def _should_create_binary_sensor(key: str, value: TelemetryValue) -> bool:
    # Own every boolean-key KPI, even while its current value is null/unknown.
    return is_boolean_key(key)


class LaufenTelemetryBinarySensor(LaufenEntity, BinarySensorEntity):
    """A binary sensor backed by one boolean telemetry KPI."""

    def __init__(
        self,
        coordinator,
        runtime: LaufenRuntime,
        key: str,
    ) -> None:
        super().__init__(
            coordinator,
            runtime,
            unique_id_suffix=f"binary_{key}",
        )
        self.key = key
        value = ((coordinator.data or {}).get("normalized") or {}).get(key)
        assert value is not None
        self._attr_name = value.name
        self._attr_device_class = _device_class(key)
        self._attr_entity_category = _entity_category(key)

    @property
    def is_on(self) -> bool | None:
        value = self.normalized.get(self.key)
        if value is None:
            return None
        return coerce_bool(value.value)

    @property
    def available(self) -> bool:
        return super().available and self.key in self.normalized

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        value = self.normalized.get(self.key)
        if value is None:
            return {}
        attrs: dict[str, Any] = {"raw_key": value.raw_key or self.key}
        if value.timestamp:
            attrs["timestamp"] = value.timestamp
        return attrs


def _device_class(key: str) -> BinarySensorDeviceClass | None:
    low = key.lower()
    if any(
        marker in low
        for marker in ("no_error", "not_error", "error_free", "fault_free", "alarm_silenced", "healthy")
    ):
        return None
    if any(low.startswith(prefix) for prefix in _BOOL_PREFIXES) or any(
        word in low for word in ("error", "alarm", "fault")
    ):
        return BinarySensorDeviceClass.PROBLEM
    if any(word in low for word in ("connected", "online", "available")):
        return BinarySensorDeviceClass.CONNECTIVITY
    if "power" in low:
        return BinarySensorDeviceClass.POWER
    return None


def _entity_category(key: str) -> EntityCategory | None:
    low = key.lower()
    if any(word in low for word in ("error", "alarm", "fault", "status", "diagnostic")):
        return EntityCategory.DIAGNOSTIC
    return None
