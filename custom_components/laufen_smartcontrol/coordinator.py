"""Runtime and data coordinator for the LAUFEN SmartControl integration."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import LaufenApi, LaufenApiError, LaufenAuth, LaufenAuthError, TokenSet
from .const import (
    B2C_DEFAULT_POLICY,
    CONF_ACCESS_TOKEN,
    CONF_CULTURE,
    CONF_ENABLE_CONTROLS,
    CONF_EXPIRES_AT,
    CONF_POLICY,
    CONF_PRODUCT_ID,
    CONF_PRODUCT_NAME,
    CONF_PRODUCT_TYPE_ID,
    CONF_REFRESH_TOKEN,
    CONF_SCAN_INTERVAL,
    CONF_SMART_COMPONENT_ID,
    DEFAULT_CULTURE,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)
from .library import component_type_id, preferred_component_type, smart_component_type_ids
from .telemetry import normalize_telemetry

_LOGGER = logging.getLogger(__name__)


@dataclass(slots=True)
class LaufenRuntime:
    """Objects shared by the platforms for one config entry."""

    entry: ConfigEntry
    auth: LaufenAuth
    api: LaufenApi
    coordinator: "LaufenCoordinator"
    product: dict[str, Any]
    library: dict[str, Any]
    product_id: int
    smart_component_id: int | None
    product_name: str
    enable_controls: bool
    options_snapshot: dict[str, Any] = field(default_factory=dict)
    component_by_type: dict[str, int] = field(default_factory=dict)

    def component_id_for_type(
        self,
        smart_component_type_id: Any,
        *,
        require_match: bool = False,
    ) -> int | None:
        """Map a library's smartComponentTypeId to the instance component ID.

        When ``require_match`` is true and the library names a component type
        that this product does not expose, return None instead of silently
        falling back to another component.
        """

        if smart_component_type_id is not None:
            mapped = self.component_by_type.get(str(smart_component_type_id))
            if mapped is not None:
                return mapped
            if require_match:
                return None
        return self.smart_component_id


class LaufenCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Poll the product telemetry endpoint."""

    def __init__(
        self,
        hass: HomeAssistant,
        *,
        api: LaufenApi,
        product_id: int,
        scan_interval: int,
        config_entry: ConfigEntry,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=f"{DOMAIN}_{product_id}",
            update_interval=timedelta(seconds=scan_interval),
        )
        self.api = api
        self.product_id = product_id
        self.product: dict[str, Any] = {}
        self.library: dict[str, Any] = {}
        self.smart_component_id: int | None = None

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            telemetry = await self.api.async_get_telemetry(self.product_id)
        except LaufenAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except LaufenApiError as err:
            raise UpdateFailed(str(err)) from err

        normalized = normalize_telemetry(telemetry)
        if telemetry is None:
            raise UpdateFailed("The LAUFEN cloud returned empty telemetry")
        if not normalized and self.data and self.data.get("normalized"):
            raise UpdateFailed("The LAUFEN cloud returned no recognizable telemetry")
        if not normalized:
            _LOGGER.debug(
                "Telemetry for product %s had an unrecognized shape: %r",
                self.product_id,
                telemetry,
            )
        return {
            "telemetry": telemetry,
            "normalized": normalized,
        }


async def async_setup_runtime(hass: HomeAssistant, entry: ConfigEntry) -> LaufenRuntime:
    """Create the auth/API/coordinator objects for a config entry."""

    session = async_get_clientsession(hass)
    data = entry.data
    options = entry.options
    culture = options.get(CONF_CULTURE) or data.get(CONF_CULTURE) or DEFAULT_CULTURE
    scan_interval = _scan_interval(options.get(CONF_SCAN_INTERVAL))
    enable_controls = bool(options.get(CONF_ENABLE_CONTROLS, False))
    policy = data.get(CONF_POLICY) or B2C_DEFAULT_POLICY
    product_id = int(data[CONF_PRODUCT_ID])

    async def _persist_refresh_token(tokens: TokenSet) -> None:
        refresh_token = tokens.refresh_token
        if not refresh_token or refresh_token == data.get(CONF_REFRESH_TOKEN):
            return
        hass.config_entries.async_update_entry(
            entry,
            data={**entry.data, CONF_REFRESH_TOKEN: refresh_token},
        )

    auth = LaufenAuth(
        session,
        refresh_token=data.get(CONF_REFRESH_TOKEN),
        access_token=data.get(CONF_ACCESS_TOKEN),
        expires_at=data.get(CONF_EXPIRES_AT),
        policy=policy,
        on_update=_persist_refresh_token,
    )
    api = LaufenApi(session, auth, culture=culture)

    product: dict[str, Any] = {}
    try:
        product = await api.async_get_product(product_id)
    except LaufenAuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except LaufenApiError as err:
        _LOGGER.warning("Could not fetch product %s details: %s", product_id, err)

    if not product:
        product = {
            "id": product_id,
            "name": data.get(CONF_PRODUCT_NAME) or f"LAUFEN product {product_id}",
            "productTypeId": data.get(CONF_PRODUCT_TYPE_ID),
        }

    product_type_id = _product_type_id(product, data)
    library: dict[str, Any] = {}
    try:
        library = await api.async_get_library(product_type_id)
    except LaufenAuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except LaufenApiError as err:
        _LOGGER.warning(
            "Could not fetch the product-type library for product %s: %s",
            product_id,
            err,
        )

    smart_component_id = resolve_smart_component_id(
        product,
        library,
        options.get(CONF_SMART_COMPONENT_ID, data.get(CONF_SMART_COMPONENT_ID)),
    )
    component_by_type = build_component_map(product)

    coordinator = LaufenCoordinator(
        hass,
        api=api,
        product_id=product_id,
        scan_interval=scan_interval,
        config_entry=entry,
    )
    coordinator.product = product
    coordinator.library = library
    coordinator.smart_component_id = smart_component_id

    try:
        await coordinator.async_config_entry_first_refresh()
    except UpdateFailed as err:
        raise ConfigEntryNotReady(
            f"Could not read telemetry for product {product_id}: {err}"
        ) from err

    return LaufenRuntime(
        entry=entry,
        auth=auth,
        api=api,
        coordinator=coordinator,
        product=product,
        library=library,
        product_id=product_id,
        smart_component_id=smart_component_id,
        product_name=product.get("name") or data.get(CONF_PRODUCT_NAME) or "LAUFEN device",
        enable_controls=enable_controls,
        options_snapshot=dict(entry.options),
        component_by_type=component_by_type,
    )


def resolve_smart_component_id(
    product: dict[str, Any],
    library: dict[str, Any],
    override: Any = None,
) -> int | None:
    """Resolve the instance smart-component ID used by the C2D endpoint."""

    if override not in (None, ""):
        try:
            return int(override)
        except (TypeError, ValueError):
            _LOGGER.warning("Ignoring invalid smart_component_id override: %r", override)

    components = product.get("smartComponents") or product.get("smart_components") or []
    if not isinstance(components, list) or not components:
        return None

    def _component_id(component: Any) -> int | None:
        if not isinstance(component, dict):
            return None
        value = component.get("id")
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    valid = [component for component in components if _component_id(component) is not None]
    if len(valid) == 1:
        return _component_id(valid[0])

    preferred = preferred_component_type(library)
    if preferred is not None:
        for component in valid:
            if str(component_type_id(component)) == preferred:
                return _component_id(component)

    type_ids = smart_component_type_ids(library)
    for component in valid:
        if str(component_type_id(component)) in type_ids:
            return _component_id(component)

    _LOGGER.warning(
        "Multiple smart components found for product %s and none matched the "
        "product-type library. Set smart_component_id in the integration options "
        "before using commands.",
        product.get("id"),
    )
    return None


def build_component_map(product: dict[str, Any]) -> dict[str, int]:
    """Map library smartComponentTypeId values to instance component IDs."""

    result: dict[str, int] = {}
    components = product.get("smartComponents") or product.get("smart_components") or []
    if not isinstance(components, list):
        return result
    for component in components:
        if not isinstance(component, dict):
            continue
        type_id = component_type_id(component)
        component_id = component.get("id")
        if type_id is None or component_id is None:
            continue
        try:
            result[str(type_id)] = int(component_id)
        except (TypeError, ValueError):
            continue
    return result


def _product_type_id(product: dict[str, Any], data: Any) -> int | None:
    candidates = [
        product.get("productTypeId"),
        (product.get("productType") or {}).get("id") if isinstance(product.get("productType"), dict) else None,
        (product.get("productInformation") or {}).get("id")
        if isinstance(product.get("productInformation"), dict)
        else None,
        (product.get("deviceType") or {}).get("productInformation", {}).get("id")
        if isinstance(product.get("deviceType"), dict)
        else None,
        data.get(CONF_PRODUCT_TYPE_ID),
    ]
    for candidate in candidates:
        if candidate in (None, ""):
            continue
        try:
            return int(candidate)
        except (TypeError, ValueError):
            continue
    return None


def _scan_interval(value: Any) -> int:
    try:
        interval = int(value)
    except (TypeError, ValueError):
        return DEFAULT_SCAN_INTERVAL
    return max(MIN_SCAN_INTERVAL, min(MAX_SCAN_INTERVAL, interval))
