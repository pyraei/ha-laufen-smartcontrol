"""Helpers for the RGP product-type library (commands, parameters, labels)."""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Iterable

from .telemetry import humanize_key, slugify

ACTION_LABEL_ALLOWLIST = frozenset(
    {
        "RearWashStart",
        "RearWashStop",
        "RearWashSoftStart",
        "RearWashIntenseStart",
        "RearWashMassageStart",
        "FrontWashStart",
        "FrontWashStop",
        "DryingStart",
        "DryingStop",
        "CancelAll",
        "SelfCleaningStart",
        "NozzleSelfCleaningStart",
        "CleaningModeActivation",
        "NozzleRearWashAutoCleanStart",
        "NozzleFrontWashAutoCleanStart",
        "NozzleRearWashDeepAutoCleanStart",
        "NozzleFrontWashDeepAutoCleanStart",
    }
)

SELECT_PARAMETER_ALLOWLIST = frozenset(
    {
        "WaterTemperature",
        "HeatedSeatTemperature",
        "DryerTemperature",
        "RearWashPressure",
        "FrontWashPressure",
        "RearWashPosition",
        "FrontWashPosition",
        "DryerPressure",
    }
)

NUMBER_PARAMETER_ALLOWLIST = frozenset(
    {
        "RearWashTimeout",
        "FrontWashTimeout",
        "DryerTimeout",
    }
)

_ACTION_WORDS = {
    "start",
    "stop",
    "toggle",
    "clean",
    "cleaning",
    "descale",
    "descaling",
    "flush",
    "flushing",
    "dry",
    "dryer",
    "wash",
}

_SKIP_PREFIXES = (
    "read",
    "get",
    "set",
    "write",
    "adapter",
    "version",
    "serial",
    "firmware",
    "debug",
    "test",
    "status",
    "probe",
    "sync",
)

_DENY_SUBSTRINGS = (
    "factory",
    "reset",
    "firmware",
    "update",
    "calibrat",
    "pair",
    "service",
    "debug",
    "test",
    "install",
    "register",
    "unregister",
    "delete",
    "erase",
    "shutdown",
    "poweroff",
    "mode",
)


def normalize_label(value: Any) -> str:
    """Normalize a business label for matching."""

    text = str(value or "").strip().lower()
    return " ".join(text.replace("_", " ").replace("-", " ").split())


def iter_commands(library: Any) -> Iterable[dict[str, Any]]:
    """Yield command dictionaries from a product-type library."""

    if not isinstance(library, dict):
        return
    commands = library.get("commands")
    if isinstance(commands, list):
        for command in commands:
            if isinstance(command, dict):
                yield command


def iter_parameters(library: Any) -> Iterable[dict[str, Any]]:
    """Yield parameter dictionaries from a product-type library."""

    if not isinstance(library, dict):
        return
    parameters = library.get("parameters")
    if isinstance(parameters, list):
        for parameter in parameters:
            if isinstance(parameter, dict):
                yield parameter


def build_label_map(library: Any) -> dict[str, dict[str, Any]]:
    """Build a lookup from normalized labels to library items."""

    result: dict[str, dict[str, Any]] = {}
    for item in list(iter_parameters(library)) + list(iter_commands(library)):
        for key in ("businessLabel", "parameterName", "name", "description"):
            label = item.get(key)
            if not isinstance(label, str) or not label.strip():
                continue
            normalized = normalize_label(label)
            if normalized:
                result.setdefault(normalized, item)
    return result


def friendly_name_for_key(key: str, library: Any) -> str:
    """Use the library's human label when available, else humanize the key."""

    normalized = normalize_label(key)
    item = build_label_map(library).get(normalized)
    if item:
        for field_name in ("description", "businessLabel", "parameterName", "name"):
            value = item.get(field_name)
            if isinstance(value, str) and value.strip() and not _looks_like_translation_key(value):
                if field_name == "description":
                    return _limit(value.strip())
                return humanize_key(value)
    return humanize_key(key)


def friendly_name_for_label(label: str, item: dict[str, Any] | None = None) -> str:
    if item:
        for field_name in ("description", "businessLabel", "parameterName", "name"):
            value = item.get(field_name)
            if isinstance(value, str) and value.strip() and not _looks_like_translation_key(value):
                if field_name == "description":
                    return _limit(value.strip())
                return humanize_key(value)
    return humanize_key(label)


def command_is_action(command: dict[str, Any]) -> bool:
    """Conservatively decide whether a command is a one-shot action.

    This is intentionally narrow: exposing an arbitrary writable business label
    as a button could start a wash, dryer or descaling cycle.  The generic
    ``send_command`` service remains available for anything not matched here.
    """

    permissions = {
        token
        for token in re.split(r"[^A-Z]+", str(command.get("permissionType") or "").upper())
        if token
    }
    if not permissions & {"W", "RW", "WR", "WRITE", "READWRITE"}:
        return False

    label = command.get("businessLabel")
    if not isinstance(label, str) or not label.strip():
        return False
    if label in ACTION_LABEL_ALLOWLIST:
        return True

    normalized = normalize_label(label)
    if not normalized:
        return False
    if any(normalized.startswith(prefix) for prefix in _SKIP_PREFIXES):
        return False
    if any(blocked in normalized for blocked in _DENY_SUBSTRINGS):
        return False

    tokens = set(normalized.split())
    return bool(tokens & _ACTION_WORDS) or any(
        word in normalized
        for word in ("start", "stop", "toggle", "descale", "flush", "clean", "wash")
    )


def command_value(command: dict[str, Any]) -> str | None:
    """Return the command's explicit scalar value, if it has one.

    Do not synthesize ``"1"``: a command whose library default is false or whose
    value is structured/missing must not silently become an ON/START action.
    """

    value = command.get("value")
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (str, int, float)):
        return str(value)
    return None


def parameter_is_writable(parameter: dict[str, Any]) -> bool:
    permissions = {
        token
        for token in re.split(r"[^A-Z]+", str(parameter.get("permissionType") or "").upper())
        if token
    }
    return bool(permissions & {"W", "RW", "WR", "WRITE", "READWRITE"})


def parameter_options(parameter: dict[str, Any]) -> list[dict[str, str]]:
    values = (parameter.get("parameterType") or {}).get("values")
    if not isinstance(values, list):
        return []
    result = []
    for item in values:
        if not isinstance(item, dict):
            continue
        value = item.get("value")
        label = item.get("label") or value
        if value is None or label is None:
            continue
        result.append({"value": str(value), "label": str(label)})
    return result


def parameter_numeric_range(parameter: dict[str, Any]) -> tuple[float, float]:
    def _number(value: Any, fallback: float) -> float:
        try:
            return float(str(value).strip())
        except (TypeError, ValueError):
            return fallback

    return (
        _number(parameter.get("minValue"), 0.0),
        _number(parameter.get("maxValue"), 255.0),
    )


def command_slug(command: dict[str, Any]) -> str:
    label = command.get("businessLabel") or command.get("id") or command.get("commandKey") or "command"
    parts = [slugify(str(label))]
    for key in ("id", "commandKey"):
        value = command.get(key)
        if value not in (None, ""):
            parts.append(slugify(str(value)))
            break
    return "_".join(part for part in parts if part)


def component_type_id(component: Any) -> Any:
    """Return a smart component's type ID from either API shape."""

    if not isinstance(component, dict):
        return None
    value = component.get("smartComponentTypeId")
    if value is None:
        nested = component.get("smartComponentType")
        if isinstance(nested, dict):
            value = nested.get("id")
    return value


def preferred_component_type(library: Any) -> str | None:
    """Return the component type with the most library commands/parameters."""

    counts: Counter[str] = Counter()
    for item in list(iter_parameters(library)) + list(iter_commands(library)):
        value = item.get("smartComponentTypeId")
        if value is not None:
            counts[str(value)] += 1
    if not counts:
        return None
    return counts.most_common(1)[0][0]


def smart_component_type_ids(library: Any) -> set[str]:
    """Collect the smart-component type IDs referenced by a library."""

    result: set[str] = set()
    for item in list(iter_parameters(library)) + list(iter_commands(library)):
        value = item.get("smartComponentTypeId")
        if value is not None:
            result.add(str(value))
    return result


def _looks_like_translation_key(value: str) -> bool:
    stripped = value.strip()
    return stripped.endswith("_info") or stripped.endswith("_text") or "." in stripped


def _limit(value: str, length: int = 64) -> str:
    return value if len(value) <= length else value[: length - 1].rstrip() + "…"
