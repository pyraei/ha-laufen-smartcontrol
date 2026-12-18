"""Unit tests for the pure parsing helpers.

The integration package's __init__ imports Home Assistant, so these tests load
the submodules through a synthetic package that points at the integration
directory.  This keeps the tests runnable in a bare Python environment.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

_INTEGRATION_DIR = (
    Path(__file__).resolve().parents[1]
    / "custom_components"
    / "laufen_smartcontrol"
)
if "laufen_smartcontrol" not in sys.modules:
    _pkg = types.ModuleType("laufen_smartcontrol")
    _pkg.__path__ = [str(_INTEGRATION_DIR)]  # type: ignore[attr-defined]
    sys.modules["laufen_smartcontrol"] = _pkg

from laufen_smartcontrol.library import (  # noqa: E402
    command_is_action,
    command_value,
    component_type_id,
    friendly_name_for_key,
    parameter_is_writable,
    parameter_numeric_range,
    parameter_options,
    preferred_component_type,
)
from laufen_smartcontrol.telemetry import (  # noqa: E402
    coerce_bool,
    extract_items,
    humanize_key,
    is_boolean_key,
    is_diagnostic_key,
    matching_telemetry_key,
    normalize_telemetry,
    parse_callback_url,
    slugify,
    unwrap_api_result,
)


class CallbackTests(unittest.TestCase):
    def test_query_callback(self) -> None:
        result = parse_callback_url(
            "https://rgpb2c.b2clogin.com/oauth2/nativeclient?code=abc123&state=xyz"
        )
        self.assertEqual(result.code, "abc123")
        self.assertEqual(result.state, "xyz")
        self.assertIsNone(result.error)

    def test_fragment_callback(self) -> None:
        result = parse_callback_url(
            "https://rgpb2c.b2clogin.com/oauth2/nativeclient#code=abc123&state=xyz"
        )
        self.assertEqual(result.code, "abc123")
        self.assertEqual(result.state, "xyz")

    def test_html_escaped_ampersand(self) -> None:
        result = parse_callback_url(
            "https://rgpb2c.b2clogin.com/oauth2/nativeclient?code=abc123&amp;state=xyz"
        )
        self.assertEqual(result.code, "abc123")
        self.assertEqual(result.state, "xyz")

    def test_query_snippet(self) -> None:
        result = parse_callback_url("code=abc123&state=xyz")
        self.assertEqual(result.code, "abc123")
        self.assertEqual(result.state, "xyz")

    def test_raw_code(self) -> None:
        result = parse_callback_url("eyJhbGciOiJIUzI1NiJ9.abc.def")
        self.assertEqual(result.code, "eyJhbGciOiJIUzI1NiJ9.abc.def")

    def test_error_callback(self) -> None:
        result = parse_callback_url(
            "https://example.invalid/?error=access_denied&error_description=Nope"
        )
        self.assertEqual(result.error, "access_denied")
        self.assertEqual(result.error_description, "Nope")


class ApiWrapperTests(unittest.TestCase):
    def test_unwrap_content(self) -> None:
        payload = {"content": {"id": 1, "name": "SIT"}, "errors": []}
        self.assertEqual(unwrap_api_result(payload), {"id": 1, "name": "SIT"})

    def test_unwrap_bare_content_envelope(self) -> None:
        payload = {"content": {"id": 1, "name": "SIT"}}
        self.assertEqual(unwrap_api_result(payload), {"id": 1, "name": "SIT"})

    def test_leave_plain_dict_alone(self) -> None:
        payload = {"id": 1, "name": "SIT"}
        self.assertEqual(unwrap_api_result(payload), payload)

    def test_extract_from_items(self) -> None:
        payload = {"content": {"items": [{"id": 1}, {"id": 2}], "pagination": {}}}
        self.assertEqual(len(extract_items(payload)), 2)

    def test_extract_single_product(self) -> None:
        payload = {"id": 7, "name": "CLEANET SIT", "sku": "H891891"}
        self.assertEqual(len(extract_items(payload)), 1)


class TelemetryTests(unittest.TestCase):
    def test_list_of_kpis(self) -> None:
        payload = {
            "content": [
                {
                    "kpiName": "WATER_TEMPERATURE",
                    "value": 38,
                    "unit": "°C",
                    "timestamp": "2026-12-18T09:00:00Z",
                },
                {"name": "heated_seat_on", "value": True},
            ]
        }
        result = normalize_telemetry(payload)
        self.assertIn("water_temperature", result)
        self.assertEqual(result["water_temperature"].value, 38)
        self.assertEqual(result["water_temperature"].unit, "°C")
        self.assertIn("heated_seat_on", result)
        self.assertTrue(result["heated_seat_on"].value)

    def test_flat_map(self) -> None:
        result = normalize_telemetry({"water_temp": 37, "dryer_on": 0})
        self.assertEqual(result["water_temp"].value, 37)
        self.assertEqual(result["dryer_on"].value, 0)

    def test_nested_last_value(self) -> None:
        result = normalize_telemetry(
            [
                {
                    "kpiName": "TOTAL_LITERS",
                    "lastValue": {"value": 12.5, "unit": "l"},
                }
            ]
        )
        self.assertEqual(result["total_liters"].value, 12.5)
        self.assertEqual(result["total_liters"].unit, "l")

    def test_unknown_shape_does_not_raise(self) -> None:
        self.assertEqual(normalize_telemetry(None), {})
        self.assertEqual(normalize_telemetry({"content": {"weird": object()}}), {})

    def test_duplicate_keys_without_discriminator_are_dropped(self) -> None:
        result = normalize_telemetry(
            [{"name": "temp", "value": 1}, {"name": "temp", "value": 2}]
        )
        self.assertIn("temp", result)
        self.assertNotIn("temp_2", result)

    def test_duplicate_keys_use_stable_discriminator(self) -> None:
        result = normalize_telemetry(
            [
                {"name": "temp", "value": 1, "id": 10},
                {"name": "temp", "value": 2, "id": 20},
            ]
        )
        self.assertIn("temp_kpi_10", result)
        self.assertIn("temp_kpi_20", result)


class LabelTests(unittest.TestCase):
    def test_humanize(self) -> None:
        self.assertEqual(humanize_key("REAR_WASH_ON"), "Rear Wash On")
        self.assertEqual(humanize_key("waterTemperature"), "Water Temperature")
        self.assertEqual(humanize_key("UV_LED"), "UV LED")

    def test_slugify(self) -> None:
        self.assertEqual(slugify("REAR WASH ON"), "rear_wash_on")
        self.assertEqual(slugify("123"), "kpi_123")

    def test_boolean_helpers(self) -> None:
        self.assertTrue(is_boolean_key("dryer_on"))
        self.assertTrue(is_boolean_key("UV_ERROR"))
        self.assertTrue(is_boolean_key("PRESENCE"))
        self.assertTrue(is_boolean_key("child_lock"))
        self.assertFalse(is_boolean_key("water_temperature"))
        self.assertFalse(is_boolean_key("error_code"))
        self.assertFalse(is_boolean_key("no_error"))
        self.assertFalse(is_boolean_key("mode"))
        self.assertTrue(is_boolean_key("WaterInputAlarm"))
        self.assertTrue(is_boolean_key("SilentModeEnable"))
        self.assertFalse(is_boolean_key("Error0ActivationSinceInstallation"))
        self.assertTrue(coerce_bool("true"))
        self.assertFalse(coerce_bool("off"))
        self.assertIsNone(coerce_bool("38"))

    def test_device_units_are_extracted(self) -> None:
        result = normalize_telemetry(
            [{"key": "PowerOnSinceInstallationNumber", "value": 0, "deviceUnits": "Number"}]
        )
        self.assertEqual(result["poweronsinceinstallationnumber"].unit, "Number")

    def test_diagnostic_classification(self) -> None:
        self.assertTrue(is_diagnostic_key("ComponentOperatingSinceInstallationDays"))
        self.assertTrue(is_diagnostic_key("PumpAlarm"))
        self.assertFalse(is_diagnostic_key("WaterTemperature"))
        self.assertFalse(is_diagnostic_key("HeatedSeatTemperature"))

    def test_structured_and_non_string_units_are_safe(self) -> None:
        structured = normalize_telemetry(
            [{"name": "opaque", "value": {"foo": "bar"}}]
        )
        self.assertEqual(structured, {})
        result = normalize_telemetry(
            [{"name": "temp", "value": 1, "unit": {"symbol": "°C"}}]
        )
        self.assertIsNone(result["temp"].unit)

    def test_library_friendly_name(self) -> None:
        library = {
            "parameters": [
                {"businessLabel": "WATER_TEMPERATURE", "description": "Water temperature"}
            ]
        }
        self.assertEqual(
            friendly_name_for_key("water_temperature", library),
            "Water temperature",
        )


class LibraryTests(unittest.TestCase):
    def test_component_type_id_shapes(self) -> None:
        self.assertEqual(component_type_id({"smartComponentTypeId": 18}), 18)
        self.assertEqual(
            component_type_id({"smartComponentType": {"id": 39}}),
            39,
        )
        self.assertIsNone(component_type_id({}))

    def test_action_detection(self) -> None:
        self.assertTrue(
            command_is_action(
                {"permissionType": "W", "businessLabel": "RearWashStart"}
            )
        )
        self.assertTrue(
            command_is_action(
                {"permissionType": "RW", "businessLabel": "RearWashStart"}
            )
        )
        self.assertFalse(
            command_is_action(
                {"permissionType": "VIEW", "businessLabel": "RearWashStart"}
            )
        )
        self.assertFalse(
            command_is_action(
                {"permissionType": "W", "businessLabel": "FACTORY_RESET"}
            )
        )
        self.assertFalse(
            command_is_action(
                {"permissionType": "W", "businessLabel": "OPERATING_MODE_ON"}
            )
        )
        self.assertFalse(
            command_is_action(
                {"permissionType": "R", "businessLabel": "RearWashStart"}
            )
        )
        self.assertFalse(
            command_is_action(
                {"permissionType": "W", "businessLabel": "ReadAdapterVersion"}
            )
        )

    def test_command_values_are_not_synthesized(self) -> None:
        self.assertEqual(command_value({"value": True}), "1")
        self.assertEqual(command_value({"value": False}), "0")
        self.assertEqual(command_value({"value": 3}), "3")
        self.assertIsNone(command_value({}))
        self.assertIsNone(command_value({"value": {"nested": 1}}))
        self.assertTrue(
            command_is_action(
                {"permissionType": "W", "businessLabel": "CleaningModeActivation"}
            )
        )
        self.assertTrue(
            command_is_action({"permissionType": "W", "businessLabel": "CancelAll"})
        )
        self.assertFalse(
            command_is_action(
                {"permissionType": "W", "businessLabel": "FirmwareUpdateStart"}
            )
        )

    def test_preferred_component_type(self) -> None:
        library = {
            "commands": [
                {"smartComponentTypeId": 39},
                {"smartComponentTypeId": 39},
                {"smartComponentTypeId": 18},
            ],
            "parameters": [{"smartComponentTypeId": 39}],
        }
        self.assertEqual(preferred_component_type(library), "39")

    def test_parameter_helpers(self) -> None:
        parameter = {
            "permissionType": "RW",
            "minValue": "30",
            "maxValue": "120",
            "parameterType": {
                "values": [
                    {"value": "1", "label": "Level 1"},
                    {"value": "2", "label": "Level 2"},
                ]
            },
        }
        self.assertTrue(parameter_is_writable(parameter))
        self.assertEqual(
            parameter_options(parameter),
            [{"value": "1", "label": "Level 1"}, {"value": "2", "label": "Level 2"}],
        )
        self.assertEqual(parameter_numeric_range(parameter), (30.0, 120.0))

    def test_matching_telemetry_key(self) -> None:
        normalized = {"rear_wash_timeout": object(), "watertemperature": object()}
        self.assertEqual(
            matching_telemetry_key(normalized, "RearWashTimeout"),
            "rear_wash_timeout",
        )
        self.assertEqual(
            matching_telemetry_key(normalized, "WaterTemperature"),
            "watertemperature",
        )


if __name__ == "__main__":
    unittest.main()
