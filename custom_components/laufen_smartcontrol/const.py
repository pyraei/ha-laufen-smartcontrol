"""Constants for the LAUFEN SmartControl integration."""

from __future__ import annotations

DOMAIN = "laufen_smartcontrol"
NAME = "LAUFEN SmartControl"
VERSION = "0.1.3"

# The production backend used by the official LAUFEN SmartControl mobile app.
# These values are not an official third-party API contract.  They were taken
# from the publicly accessible OpenAPI document and the official Android app.
API_HOST = "https://azapp-rgpiotcore-webapi-pro.azurewebsites.net"
API_BASE = f"{API_HOST}/api/v1"

# Azure AD B2C public client used by the official app.
B2C_TENANT = "rgpb2c"
B2C_TENANT_DOMAIN = f"{B2C_TENANT}.onmicrosoft.com"
B2C_CLIENT_ID = "82e27c77-216c-43d2-8662-bab03bc7831c"
B2C_DEFAULT_POLICY = "b2c_1a_sisuinvitation_rgp_webapi_laufen_tou"
B2C_REDIRECT_URI = "https://rgpb2c.b2clogin.com/oauth2/nativeclient"
B2C_SCOPE = "openid offline_access https://rgpb2c.onmicrosoft.com/RGP-WebAPI/read"

DEFAULT_CULTURE = "en"
CULTURES = ["en", "de", "it", "fr", "es"]

CONF_CULTURE = "culture"
CONF_AUTH_METHOD = "auth_method"
CONF_CALLBACK_URL = "callback_url"
CONF_REFRESH_TOKEN = "refresh_token"
CONF_ACCESS_TOKEN = "access_token"
CONF_EXPIRES_AT = "expires_at"
CONF_POLICY = "policy"
CONF_PRODUCT_ID = "product_id"
CONF_PRODUCT_NAME = "product_name"
CONF_PRODUCT_TYPE_ID = "product_type_id"
CONF_PUUID = "puuid"
CONF_SKU = "sku"
CONF_SMART_COMPONENT_ID = "smart_component_id"
CONF_ENABLE_CONTROLS = "enable_controls"
CONF_SCAN_INTERVAL = "scan_interval"

AUTH_METHOD_BROWSER = "browser"
AUTH_METHOD_TOKEN = "token"

DEFAULT_SCAN_INTERVAL = 60
MIN_SCAN_INTERVAL = 15
MAX_SCAN_INTERVAL = 3600

PLATFORMS = ["sensor", "binary_sensor", "button", "select", "number"]

ATTR_ENTRY_ID = "entry_id"
ATTR_PRODUCT_ID = "product_id"
ATTR_SMART_COMPONENT_ID = "smart_component_id"
ATTR_BUSINESS_LABEL = "business_label"
ATTR_VALUE = "value"
ATTR_REFRESH = "refresh"

EVENT_COMMAND_SENT = f"{DOMAIN}_command_sent"

# Telemetry keys that are useful for the Home Assistant device registry but
# should not be turned into regular state sensors.
NON_SENSOR_KEYS = {
    "errors",
    "pagination",
    "content",
    "succeeded",
    "messages",
    "timestamp",
    "lastUpdate",
    "lastUpdated",
    "productId",
    "deviceId",
    "puuid",
    "source",
    "chan",
    "gatewayId",
}
