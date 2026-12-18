"""Pure helpers for parsing LAUFEN SmartControl API and telemetry payloads.

This module deliberately has no Home Assistant or aiohttp imports so it can be
unit-tested and reused by the standalone probe tool.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from .const import NON_SENSOR_KEYS

_LOGGER = logging.getLogger(__name__)


@dataclass(slots=True)
class CallbackResult:
    """Result of parsing an OAuth callback URL or a pasted authorization code."""

    code: str | None = None
    state: str | None = None
    error: str | None = None
    error_description: str | None = None


def parse_callback_url(value: str) -> CallbackResult:
    """Parse a B2C callback URL, a URL fragment, or a raw authorization code."""

    if not value:
        return CallbackResult(error="empty_callback")

    value = value.strip().replace("&amp;", "&")
    # A user may paste a URL-encoded callback URL.
    if value.lower().startswith("http%3a") or value.lower().startswith("https%3a"):
        value = unquote(value)

    if value.lower().startswith(("http://", "https://")):
        parsed = urlparse(value)
        params: dict[str, list[str]] = {}
        if parsed.query:
            params.update(parse_qs(parsed.query, keep_blank_values=True))
        if parsed.fragment:
            params.update(parse_qs(parsed.fragment, keep_blank_values=True))
        return CallbackResult(
            code=_first(params.get("code")),
            state=_first(params.get("state")),
            error=_first(params.get("error")),
            error_description=_first(params.get("error_description")),
        )

    # Also accept the query/fragment portion without the scheme and host, e.g.
    # "?code=...&state=..." or "code=...&state=...".
    if any(marker in value for marker in ("code=", "state=", "error=")):
        params = parse_qs(value.lstrip("?#"), keep_blank_values=True)
        return CallbackResult(
            code=_first(params.get("code")),
            state=_first(params.get("state")),
            error=_first(params.get("error")),
            error_description=_first(params.get("error_description")),
        )

    # A raw code is the only sensible thing left.  B2C codes are long opaque
    # strings; reject obvious pasted prose.
    if " " in value or "\n" in value:
        return CallbackResult(error="invalid_callback")
    return CallbackResult(code=value)


def _first(values: list[str] | None) -> str | None:
    return values[0] if values else None


def unwrap_api_result(payload: Any) -> Any:
    """Unwrap the RGP API's ``ApiResult<T>`` envelope when present."""

    if not isinstance(payload, dict):
        return payload
    if "content" in payload:
        envelope_keys = {
            "content",
            "errors",
            "pagination",
            "succeeded",
            "messages",
            "status",
            "timestamp",
            "traceId",
            "result",
        }
        # Some endpoints return a bare {"content": ...} without an errors or
        # pagination field (notably product detail and product-type library).
        if set(payload) <= envelope_keys or any(
            key in payload for key in ("errors", "pagination", "succeeded")
        ):
            return payload["content"]
    return payload


def extract_items(payload: Any) -> list[Any]:
    """Return the item list from a product/list response, tolerating wrappers."""

    payload = unwrap_api_result(payload)
    if payload is None:
        return []
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in (
            "items",
            "products",
            "data",
            "results",
            "values",
            "kpis",
            "telemetry",
            "types",
            "libraries",
            "content",
        ):
            if key in payload:
                items = extract_items(payload[key])
                if items:
                    return items
        # A single product object.
        if "id" in payload and any(k in payload for k in ("name", "sku", "puuid")):
            return [payload]
    return []


@dataclass(slots=True)
class TelemetryValue:
    """One normalized telemetry reading."""

    key: str
    name: str
    value: Any
    unit: str | None = None
    timestamp: str | None = None
    raw_key: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


_VALUE_KEYS = (
    "value",
    "lastValue",
    "last_value",
    "currentValue",
    "current_value",
    "reading",
    "val",
)
_KEY_KEYS = (
    "kpiName",
    "kpi_name",
    "kpi",
    "parameterName",
    "parameter_name",
    "parameter",
    "businessLabel",
    "business_label",
    "metric",
    "label",
    "name",
    "key",
    "code",
    "id",
)
_UNIT_KEYS = (
    "unit",
    "unitOfMeasure",
    "unit_of_measure",
    "deviceUnits",
    "device_units",
    "uom",
    "units",
    "unitName",
)
_TIME_KEYS = ("timestamp", "ts", "tsiso", "date", "lastUpdate", "lastUpdated", "updatedAt")
_NAME_KEYS = ("displayName", "display_name", "description", "title", "label")


def normalize_telemetry(payload: Any) -> dict[str, TelemetryValue]:
    """Normalize the telemetry endpoint's several possible shapes.

    The RGP API documents the endpoint but not a concrete KPI schema, so this
    accepts lists of KPI objects, maps, and nested wrappers.  Unknown shapes are
    ignored rather than crashing the coordinator.
    """

    items = _find_telemetry_items(payload)
    result: dict[str, TelemetryValue] = {}
    for index, item in enumerate(items):
        parsed = _parse_item(item, index)
        if parsed is None:
            continue
        key = _unique_key(parsed.key, result, parsed.raw)
        if key is None:
            _LOGGER.debug(
                "Dropping duplicate telemetry key %s without a stable discriminator",
                parsed.key,
            )
            continue
        parsed.key = key
        result[key] = parsed
    return result


def _find_telemetry_items(payload: Any) -> list[Any]:
    payload = unwrap_api_result(payload)
    if payload is None:
        return []
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("items", "values", "data", "kpis", "telemetry", "results", "content"):
            if key in payload and isinstance(payload[key], (list, dict)):
                items = _find_telemetry_items(payload[key])
                if items:
                    return items
        # A single KPI object.
        if any(k in payload for k in _VALUE_KEYS):
            return [payload]
        # A flat map of KPI name -> value.
        flat: list[dict[str, Any]] = []
        for key, value in payload.items():
            if key in NON_SENSOR_KEYS:
                continue
            if isinstance(value, (str, int, float, bool)) or value is None:
                flat.append({"key": key, "value": value})
            elif isinstance(value, dict) and any(k in value for k in _VALUE_KEYS):
                flat.append({"key": key, **value})
        return flat
    return []


def _parse_item(item: Any, index: int) -> TelemetryValue | None:
    if not isinstance(item, dict):
        if isinstance(item, (str, int, float, bool)):
            return TelemetryValue(
                key=f"value_{index}",
                name=f"Value {index + 1}",
                value=item,
                raw_key=f"value_{index}",
            )
        return None

    raw_key = _first_present(item, _KEY_KEYS)
    if raw_key is None:
        raw_key = f"value_{index}"
    raw_key = str(raw_key)

    value = _extract_value(item)
    if isinstance(value, (dict, list)):
        return None

    nested = _nested_value_dict(item)
    if nested is not None and value is None:
        # A structured KPI without a recognized scalar value is not a sensor.
        return None
    unit = _first_present(item, _UNIT_KEYS)
    if unit is None and nested is not None:
        unit = _first_present(nested, _UNIT_KEYS)
    if unit is not None and not isinstance(unit, str):
        unit = None

    timestamp = _first_present(item, _TIME_KEYS)
    if timestamp is None and nested is not None:
        timestamp = _first_present(nested, _TIME_KEYS)
    if timestamp is not None:
        timestamp = str(timestamp)

    base_key = slugify(raw_key)
    discriminator = _discriminator(item)
    if discriminator:
        disc_slug = slugify(discriminator)
        if disc_slug not in base_key:
            base_key = f"{base_key}_{disc_slug}"

    name = _display_name(item, raw_key)
    return TelemetryValue(
        key=base_key,
        name=name,
        value=value,
        unit=unit,
        timestamp=timestamp,
        raw_key=raw_key,
        raw=item,
    )


def _nested_value_dict(item: dict[str, Any]) -> dict[str, Any] | None:
    for key in _VALUE_KEYS:
        value = item.get(key)
        if isinstance(value, dict):
            return value
    return None


def _extract_value(item: dict[str, Any]) -> Any:
    for key in _VALUE_KEYS:
        if key in item:
            value = item[key]
            if isinstance(value, dict):
                for nested_key in _VALUE_KEYS:
                    if nested_key in value:
                        return value[nested_key]
                return None
            return value
    return None


def _first_present(item: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if key in item and item[key] not in (None, ""):
            return item[key]
    return None


def _display_name(item: dict[str, Any], raw_key: str) -> str:
    for key in _NAME_KEYS:
        value = item.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        if _looks_like_translation_key(value):
            continue
        return _limit(value.strip())
    return humanize_key(raw_key)


def _looks_like_translation_key(value: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9_.]+\.(?:info|text|title|label)", value)) or value.endswith("_info")


def _unique_key(
    key: str,
    existing: dict[str, TelemetryValue],
    raw: dict[str, Any],
) -> str | None:
    if key not in existing:
        return key
    discriminator = _discriminator(raw)
    if discriminator:
        candidate = f"{key}_{slugify(discriminator)}"
        if candidate not in existing:
            return candidate
    return None


def _discriminator(item: dict[str, Any]) -> str | None:
    for key in (
        "smartComponentTypeId",
        "smartComponentId",
        "componentId",
        "component_id",
        "kpiId",
        "id",
        "code",
    ):
        value = item.get(key)
        if isinstance(value, (str, int)) and str(value).strip():
            return str(value)
    return None


_ACRONYMS = {
    "uv",
    "led",
    "ip",
    "bt",
    "fw",
    "kpi",
    "rssi",
    "ssid",
    "mac",
    "wifi",
    "wlan",
    "tds",
    "ph",
    "ec",
}


def humanize_key(key: str) -> str:
    """Turn an API key such as ``REAR_WASH_ON`` into ``Rear Wash On``."""

    text = str(key).strip()
    if not text:
        return "KPI"
    low_text = text.lower()
    if low_text.startswith("hs_"):
        text = "heating schedule " + text[3:]
    text = text.replace("inuse", "in use").replace("componentype", "component type")
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    text = re.sub(r"[_\-./]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return "KPI"
    if re.fullmatch(r"[0-9a-fA-F]{8,}", text):
        return f"KPI {text[-8:]}"
    words = []
    for word in text.split():
        lower = word.lower()
        if lower in _ACRONYMS:
            words.append(word.upper())
        elif word.isupper() and len(word) > 1:
            words.append(word[:1].upper() + word[1:].lower())
        else:
            words.append(word[:1].upper() + word[1:])
    return _limit(" ".join(words))


def _limit(value: str, length: int = 64) -> str:
    return value if len(value) <= length else value[: length - 1].rstrip() + "…"


def normalized_key(value: str) -> str:
    """Compare keys regardless of CamelCase/underscore differences."""

    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def matching_telemetry_key(normalized: dict[str, Any], label: str) -> str | None:
    target = normalized_key(label)
    if not target:
        return None
    for key in normalized:
        if normalized_key(key) == target:
            return key
    return None


def slugify(value: str) -> str:
    """Create a stable, HA-safe key from an arbitrary API label."""

    text = str(value).strip().lower()
    text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    if not text:
        text = "kpi"
    if text[0].isdigit():
        text = f"kpi_{text}"
    return text[:60].strip("_") or "kpi"


_BOOLEAN_KEY_SUFFIXES = (
    "_on",
    "_off",
    "_enabled",
    "_disabled",
    "_active",
    "_inactive",
    "_present",
    "_connected",
    "_available",
    "_alarm",
    "_error",
    "_fault",
    "_open",
    "_closed",
    "_locked",
    "_unlocked",
    "_detected",
    "_scheduled",
    "scheduled",
)

_BOOLEAN_KEY_PREFIXES = (
    "error",
    "alarm",
    "fault",
    "warning",
    "presence",
    "occupied",
    "detected",
    "child_lock",
    "lock",
)

_BOOLEAN_KEY_EXCLUDE_SUFFIXES = (
    "_code",
    "_count",
    "_id",
    "_status",
    "_state",
    "_level",
    "_type",
    "_mode",
    "_value",
    "_time",
    "_timestamp",
    "_temperature",
    "_pressure",
    "_position",
    "_register",
    "_timeout",
)

_BOOLEAN_KEY_EXCLUDE_MARKERS = (
    "sinceinstallation",
    "activationtime",
    "activationcount",
)

_BOOLEAN_KEY_NEGATIVE_MARKERS = (
    "no_error",
    "not_error",
    "error_free",
    "fault_free",
    "alarm_silenced",
    "healthy",
)


def is_boolean_key(key: str) -> bool:
    """Whether a telemetry key semantically represents a boolean.

    This is intentionally conservative about numeric-looking identifiers and
    negative/polarity-bearing names; those are better left as regular sensors.
    """

    low = key.lower()
    if any(marker in low for marker in _BOOLEAN_KEY_NEGATIVE_MARKERS):
        return False
    if any(low.endswith(suffix) for suffix in _BOOLEAN_KEY_EXCLUDE_SUFFIXES):
        return False
    if any(marker in low for marker in _BOOLEAN_KEY_EXCLUDE_MARKERS):
        return False
    if any(low.endswith(suffix) for suffix in _BOOLEAN_KEY_SUFFIXES):
        return True
    if low.endswith(
        (
            "alarm",
            "error",
            "fault",
            "warning",
            "on",
            "off",
            "enabled",
            "disabled",
            "enable",
            "active",
            "present",
            "connected",
            "available",
            "open",
            "closed",
            "locked",
            "unlocked",
            "detected",
            "seated",
            "standing",
        )
    ):
        return True
    return any(low.startswith(prefix) for prefix in _BOOLEAN_KEY_PREFIXES)


_DIAGNOSTIC_MARKERS = (
    "component",
    "poweron",
    "sinceinstallation",
    "activationtime",
    "page",
    "notification",
    "localization",
    "timestamp",
    "address",
    "register",
    "bootloader",
    "productreference",
    "remotecontrol",
    "scheduled",
    "hs_",
    "lights_",
    "timeout",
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
    "warranty",
    "manufacturing",
    "installationdatetime",
    "size",
    "uuid",
    "raw",
    "frame",
    "bus",
    "node",
    "debug",
    "parameter",
)

_DIAGNOSTIC_EXCLUDE = (
    "watertemperature",
    "water_temperature",
    "heatedseattemperature",
    "heated_seat_temperature",
    "dryertemperature",
    "dryer_temperature",
    "inuse_air_temperature",
)


def is_diagnostic_key(key: str) -> bool:
    """Whether a telemetry key is technical/diagnostic rather than a main state."""

    low = key.lower()
    if any(marker in low for marker in _DIAGNOSTIC_EXCLUDE):
        return False
    return any(marker in low for marker in _DIAGNOSTIC_MARKERS)


def coerce_bool(value: Any) -> bool | None:
    """Coerce common API boolean representations; return None if unknown."""

    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        low = value.strip().lower()
        if low in {"true", "on", "yes", "enabled", "active", "1"}:
            return True
        if low in {"false", "off", "no", "disabled", "inactive", "0"}:
            return False
    return None


def is_boolean_value(value: Any) -> bool:
    """Whether a value is an unambiguous boolean, used to choose a platform."""

    return isinstance(value, bool) or (
        isinstance(value, str) and value.strip().lower() in {"true", "false", "on", "off"}
    )
