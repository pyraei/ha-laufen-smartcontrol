"""Telemetry sensors for LAUFEN SmartControl."""

from __future__ import annotations

import logging
import re
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTemperature,
    UnitOfTime,
    UnitOfVolume,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, NON_SENSOR_KEYS
from .coordinator import LaufenRuntime
from .entity import LaufenEntity
from .library import friendly_name_for_key
from .telemetry import TelemetryValue, is_boolean_key

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    runtime: LaufenRuntime = hass.data[DOMAIN][entry.entry_id]
    coordinator = runtime.coordinator
    known: set[str] = set()

    def _entities_for(keys: list[str]) -> list[LaufenTelemetrySensor]:
        normalized = (coordinator.data or {}).get("normalized") or {}
        result: list[LaufenTelemetrySensor] = []
        for key in keys:
            value = normalized.get(key)
            if _should_create_sensor(key, value):
                result.append(LaufenTelemetrySensor(coordinator, runtime, key))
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


def _should_create_sensor(key: str, value: TelemetryValue | None) -> bool:
    if key in NON_SENSOR_KEYS:
        return False
    if value is None:
        return True
    raw_value = value.value
    if isinstance(raw_value, (dict, list)):
        return False
    # Boolean-key telemetry is owned by the binary_sensor platform.  Ownership
    # is based on the key, not the current value, so a null first reading cannot
    # create a sensor that later duplicates the binary sensor.
    if is_boolean_key(key):
        return False
    return True


class LaufenTelemetrySensor(LaufenEntity, SensorEntity):
    """A sensor backed by one telemetry KPI."""

    def __init__(
        self,
        coordinator,
        runtime: LaufenRuntime,
        key: str,
    ) -> None:
        super().__init__(
            coordinator,
            runtime,
            unique_id_suffix=f"telemetry_{key}",
        )
        self.key = key
        value = ((coordinator.data or {}).get("normalized") or {}).get(key)
        assert value is not None
        self._attr_name = friendly_name_for_key(key, runtime.library)
        self._attr_native_unit_of_measurement = _normalize_unit(value.unit)
        self._attr_device_class = _device_class(key, value)
        self._attr_state_class = _state_class(key, value)
        self._attr_entity_category = _entity_category(key)

    @property
    def native_value(self) -> Any:
        value = self.normalized.get(self.key)
        if value is None:
            return None
        raw = value.value
        if isinstance(raw, (dict, list)):
            return None
        return raw

    @property
    def available(self) -> bool:
        return super().available and self.key in self.normalized

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        value = self.normalized.get(self.key)
        if value is None:
            return {}
        attrs: dict[str, Any] = {
            "raw_key": value.raw_key or self.key,
        }
        if value.unit:
            attrs["raw_unit"] = value.unit
        if value.timestamp:
            attrs["timestamp"] = value.timestamp
        return attrs


def _normalize_unit(unit: str | None) -> str | None:
    if not unit:
        return None
    cleaned = str(unit).strip()
    if not cleaned or len(cleaned) > 24:
        return None
    low = cleaned.lower().replace("°", "").strip()
    mapping = {
        "c": UnitOfTemperature.CELSIUS,
        "celsius": UnitOfTemperature.CELSIUS,
        "f": UnitOfTemperature.FAHRENHEIT,
        "fahrenheit": UnitOfTemperature.FAHRENHEIT,
        "%": PERCENTAGE,
        "percent": PERCENTAGE,
        "l": UnitOfVolume.LITERS,
        "liter": UnitOfVolume.LITERS,
        "litre": UnitOfVolume.LITERS,
        "liters": UnitOfVolume.LITERS,
        "ml": UnitOfVolume.MILLILITERS,
        "s": UnitOfTime.SECONDS,
        "sec": UnitOfTime.SECONDS,
        "seconds": UnitOfTime.SECONDS,
        "min": UnitOfTime.MINUTES,
        "minutes": UnitOfTime.MINUTES,
        "h": UnitOfTime.HOURS,
        "hours": UnitOfTime.HOURS,
        "w": UnitOfPower.WATT,
        "watt": UnitOfPower.WATT,
        "kw": UnitOfPower.KILO_WATT,
        "kwh": UnitOfEnergy.KILO_WATT_HOUR,
        "dbm": SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    }
    if low in mapping:
        return mapping[low]
    if low in {"bar", "mpa", "v", "a", "hz", "ppm", "lux", "db"}:
        return cleaned
    if "/" in low and len(cleaned) <= 12:
        return cleaned
    return None


def _tokens(key: str, unit: str | None) -> set[str]:
    return {
        token
        for token in re.split(r"[^a-z0-9]+", f"{key} {unit or ''}".lower())
        if token
    }


def _device_class(key: str, value: TelemetryValue) -> SensorDeviceClass | None:
    tokens = _tokens(key, value.unit)
    unit = (value.unit or "").lower().replace("°", "").strip()
    if "temperature" in tokens or "temp" in tokens:
        if not unit or unit in {"c", "f", "celsius", "fahrenheit"}:
            return SensorDeviceClass.TEMPERATURE
    if "battery" in tokens:
        if not unit or unit in {"%", "percent"}:
            return SensorDeviceClass.BATTERY
    if "humidity" in tokens or "moisture" in tokens:
        return SensorDeviceClass.HUMIDITY
    if "rssi" in tokens or "signal" in tokens:
        if not unit or unit == "dbm":
            return SensorDeviceClass.SIGNAL_STRENGTH
    if "energy" in tokens and unit in {"kwh", "wh"}:
        return SensorDeviceClass.ENERGY
    if "power" in tokens and unit in {"w", "kw"}:
        return SensorDeviceClass.POWER
    return None


def _state_class(key: str, value: TelemetryValue) -> SensorStateClass | None:
    raw = value.value
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    tokens = _tokens(key, None)
    if tokens & {"rate", "per", "minute", "hour", "second", "remaining", "left", "average", "avg"}:
        return SensorStateClass.MEASUREMENT
    if tokens & {"total", "consumption", "count", "cycles"}:
        return SensorStateClass.TOTAL_INCREASING
    return SensorStateClass.MEASUREMENT


def _entity_category(key: str) -> EntityCategory | None:
    low = key.lower()
    if any(
        word in low
        for word in (
            "firmware",
            "version",
            "serial",
            "signal",
            "rssi",
            "error",
            "alarm",
            "fault",
            "status",
            "uptime",
            "ip_address",
            "wifi",
            "wlan",
            "bluetooth",
        )
    ):
        return EntityCategory.DIAGNOSTIC
    return None
