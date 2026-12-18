"""Common entity behaviour for LAUFEN SmartControl."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import LaufenCoordinator, LaufenRuntime


class LaufenEntity(CoordinatorEntity[LaufenCoordinator]):
    """Base entity with the device registry entry."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: LaufenCoordinator,
        runtime: LaufenRuntime,
        *,
        unique_id_suffix: str,
    ) -> None:
        super().__init__(coordinator)
        self.runtime = runtime
        self._attr_unique_id = f"{runtime.entry.entry_id}_{unique_id_suffix}"

    @property
    def device_info(self) -> DeviceInfo:
        product = self.runtime.product or {}
        identifier = (
            product.get("puuid")
            or product.get("serialNumber")
            or product.get("id")
            or self.runtime.product_id
        )
        info = DeviceInfo(
            identifiers={(DOMAIN, str(identifier))},
            name=self.runtime.product_name,
            manufacturer="LAUFEN",
            model=product.get("model")
            or product.get("name")
            or product.get("sku")
            or "Cleanet SIT",
            serial_number=str(
                product.get("puuid")
                or product.get("serialNumber")
                or product.get("sku")
                or self.runtime.product_id
            ),
        )
        version = _firmware_version(product, self.coordinator)
        if version:
            info["sw_version"] = version
        return info

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data is not None

    @property
    def normalized(self) -> dict[str, Any]:
        data = self.coordinator.data or {}
        normalized = data.get("normalized")
        return normalized if isinstance(normalized, dict) else {}


def _firmware_version(product: dict[str, Any], coordinator: LaufenCoordinator) -> str | None:
    for key in (
        "firmwareVersion",
        "firmware_version",
        "softwareVersion",
        "software_version",
        "fwVersion",
        "version",
    ):
        value = product.get(key)
        if isinstance(value, (str, int, float)) and str(value).strip():
            return str(value)

    normalized = (coordinator.data or {}).get("normalized") or {}
    for key in (
        "firmware_version",
        "firmware",
        "fw_version",
        "software_version",
        "device_firmware_version",
    ):
        telemetry = normalized.get(key)
        value = getattr(telemetry, "value", None)
        if value not in (None, ""):
            return str(value)
    for key, telemetry in normalized.items():
        if "firmware" in key.lower():
            value = getattr(telemetry, "value", None)
            if value not in (None, ""):
                return str(value)
    return None
