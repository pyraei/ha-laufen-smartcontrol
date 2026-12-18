"""Config and options flow for LAUFEN SmartControl."""

from __future__ import annotations

import logging
import secrets
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntry, OptionsFlow
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import (
    LaufenApi,
    LaufenApiError,
    LaufenAuth,
    LaufenAuthError,
    TokenSet,
)
from .const import (
    AUTH_METHOD_BROWSER,
    AUTH_METHOD_TOKEN,
    B2C_DEFAULT_POLICY,
    CONF_AUTH_METHOD,
    CONF_CALLBACK_URL,
    CONF_CULTURE,
    CONF_ENABLE_CONTROLS,
    CONF_POLICY,
    CONF_PRODUCT_ID,
    CONF_PRODUCT_NAME,
    CONF_PRODUCT_TYPE_ID,
    CONF_PUUID,
    CONF_REFRESH_TOKEN,
    CONF_SCAN_INTERVAL,
    CONF_SKU,
    CONF_SMART_COMPONENT_ID,
    CULTURES,
    DEFAULT_CULTURE,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)
from .coordinator import resolve_smart_component_id
from .telemetry import parse_callback_url

_LOGGER = logging.getLogger(__name__)


class LaufenSmartControlConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle the initial setup and reauthentication."""

    VERSION = 1

    def __init__(self) -> None:
        self._culture = DEFAULT_CULTURE
        self._policy = B2C_DEFAULT_POLICY
        self._state: str | None = None
        self._auth_url: str | None = None
        self._auth: LaufenAuth | None = None
        self._api: LaufenApi | None = None
        self._products: list[dict[str, Any]] = []
        self._reauth_entry: ConfigEntry | None = None
        self._refresh_token: str | None = None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            self._culture = user_input.get(CONF_CULTURE, DEFAULT_CULTURE)
            self._policy = user_input.get(CONF_POLICY) or B2C_DEFAULT_POLICY
            method = user_input.get(CONF_AUTH_METHOD, AUTH_METHOD_BROWSER)
            if method == AUTH_METHOD_TOKEN:
                return await self.async_step_token()
            return await self.async_step_auth()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_CULTURE, default=DEFAULT_CULTURE): vol.In(CULTURES),
                    vol.Optional(CONF_POLICY, default=B2C_DEFAULT_POLICY): str,
                    vol.Required(
                        CONF_AUTH_METHOD, default=AUTH_METHOD_BROWSER
                    ): vol.In(
                        {
                            AUTH_METHOD_BROWSER: "Sign in through the browser (recommended)",
                            AUTH_METHOD_TOKEN: "Paste a refresh token",
                        }
                    ),
                }
            ),
            errors=errors,
        )

    async def async_step_auth(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {}

        if user_input is None:
            self._state = secrets.token_urlsafe(24)
            self._auth_url = self._build_auth_url()
            return self.async_show_form(
                step_id="auth",
                data_schema=vol.Schema(
                    {
                        vol.Required(CONF_CALLBACK_URL): selector.TextSelector(
                            selector.TextSelectorConfig(multiline=True)
                        ),
                    }
                ),
                description_placeholders={"auth_url": self._auth_url},
                errors=errors,
            )

        callback = parse_callback_url(user_input.get(CONF_CALLBACK_URL, ""))
        if callback.error:
            errors["base"] = "oauth_error"
            placeholders["error"] = callback.error_description or callback.error or "unknown"
        elif not callback.code:
            errors["base"] = "invalid_callback"
        elif not callback.state:
            errors["base"] = "invalid_state"
        elif self._state is None or callback.state != self._state:
            errors["base"] = "invalid_state"

        if errors:
            return self.async_show_form(
                step_id="auth",
                data_schema=vol.Schema(
                    {
                        vol.Required(CONF_CALLBACK_URL): selector.TextSelector(
                            selector.TextSelectorConfig(multiline=True)
                        ),
                    }
                ),
                description_placeholders={
                    "auth_url": self._auth_url or self._build_auth_url()
                }
                | placeholders,
                errors=errors,
            )

        session = async_get_clientsession(self.hass)
        auth = LaufenAuth(session, policy=self._policy)
        try:
            tokens = await auth.async_exchange_code(callback.code or "")
        except LaufenAuthError as err:
            _LOGGER.debug("Authorization code exchange failed: %s", err)
            return self.async_show_form(
                step_id="auth",
                data_schema=vol.Schema(
                    {
                        vol.Required(CONF_CALLBACK_URL): selector.TextSelector(
                            selector.TextSelectorConfig(multiline=True)
                        ),
                    }
                ),
                description_placeholders={
                    "auth_url": self._auth_url or self._build_auth_url()
                },
                errors={"base": "invalid_auth"},
            )

        return await self._async_after_tokens(session, auth, tokens)

    async def async_step_token(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is None:
            return self.async_show_form(
                step_id="token",
                data_schema=vol.Schema(
                    {
                        vol.Required(CONF_REFRESH_TOKEN): selector.TextSelector(
                            selector.TextSelectorConfig(
                                type=selector.TextSelectorType.PASSWORD
                            )
                        ),
                    }
                ),
                errors=errors,
            )

        session = async_get_clientsession(self.hass)
        auth = LaufenAuth(
            session,
            refresh_token=user_input.get(CONF_REFRESH_TOKEN, ""),
            policy=self._policy,
        )
        try:
            tokens = await auth.async_refresh()
        except LaufenAuthError as err:
            _LOGGER.debug("Refresh token validation failed: %s", err)
            return self.async_show_form(
                step_id="token",
                data_schema=vol.Schema(
                    {
                        vol.Required(CONF_REFRESH_TOKEN): selector.TextSelector(
                            selector.TextSelectorConfig(
                                type=selector.TextSelectorType.PASSWORD
                            )
                        ),
                    }
                ),
                errors={"base": "invalid_auth"},
            )

        return await self._async_after_tokens(session, auth, tokens)

    async def _async_after_tokens(
        self,
        session,
        auth: LaufenAuth,
        tokens: TokenSet,
    ) -> FlowResult:
        self._auth = auth
        self._api = LaufenApi(session, auth, culture=self._culture)

        try:
            products = await self._api.async_get_products()
        except (LaufenApiError, LaufenAuthError) as err:
            _LOGGER.debug("Product listing failed: %s", err)
            return self.async_abort(
                reason="reauth_failed" if self._reauth_entry is not None else "cannot_connect"
            )

        products = [
            product
            for product in products
            if isinstance(product, dict) and product.get("id") is not None
        ]
        if not products:
            return self.async_abort(
                reason="reauth_failed" if self._reauth_entry is not None else "no_devices"
            )

        self._products = products
        self._refresh_token = tokens.refresh_token or auth.tokens.refresh_token
        if not self._refresh_token:
            return self.async_abort(
                reason=(
                    "reauth_failed"
                    if self._reauth_entry is not None
                    else "no_refresh_token"
                )
            )

        if self._reauth_entry is not None:
            return self.async_update_reload_and_abort(
                self._reauth_entry,
                data={
                    **self._reauth_entry.data,
                    CONF_REFRESH_TOKEN: self._refresh_token,
                    CONF_POLICY: self._policy,
                },
                reason="reauth_successful",
            )

        if len(products) == 1:
            return await self._async_create_entry(products[0])

        return await self.async_step_device()

    async def async_step_device(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            selected = str(user_input.get(CONF_PRODUCT_ID, ""))
            for product in self._products:
                if str(product.get("id")) == selected:
                    return await self._async_create_entry(product)
            errors["base"] = "unknown"

        options = [
            {
                "value": str(product.get("id")),
                "label": _product_label(product),
            }
            for product in self._products
            if product.get("id") is not None
        ]
        return self.async_show_form(
            step_id="device",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PRODUCT_ID): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=options,
                            mode=selector.SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
            errors=errors,
        )

    async def _async_create_entry(self, product: dict[str, Any]) -> FlowResult:
        try:
            product_id = int(product.get("id"))
        except (TypeError, ValueError):
            return self.async_abort(reason="no_devices")

        detail: dict[str, Any] = {}
        if self._api is not None:
            try:
                detail = await self._api.async_get_product(product_id)
            except (LaufenApiError, LaufenAuthError) as err:
                _LOGGER.debug("Could not fetch product detail: %s", err)

        merged = {**product, **detail}
        product_type_id = _product_type_id(merged)
        smart_component_id = resolve_smart_component_id(merged, {}, None)
        title = _product_label(merged)

        await self.async_set_unique_id(str(merged.get("puuid") or product_id))
        self._abort_if_unique_id_configured()

        data = {
            CONF_REFRESH_TOKEN: self._refresh_token,
            CONF_CULTURE: self._culture,
            CONF_POLICY: self._policy,
            CONF_PRODUCT_ID: product_id,
            CONF_PRODUCT_NAME: title,
            CONF_PRODUCT_TYPE_ID: product_type_id,
            CONF_PUUID: merged.get("puuid"),
            CONF_SKU: merged.get("sku"),
            CONF_SMART_COMPONENT_ID: smart_component_id,
        }
        return self.async_create_entry(
            title=title,
            data=data,
            options={
                CONF_SCAN_INTERVAL: DEFAULT_SCAN_INTERVAL,
                CONF_ENABLE_CONTROLS: False,
                CONF_CULTURE: self._culture,
            },
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> FlowResult:
        entry_id = self.context.get("entry_id")
        entry = self.hass.config_entries.async_get_entry(entry_id) if entry_id else None
        if entry is None:
            return self.async_abort(reason="reauth_failed")
        self._reauth_entry = entry
        self._culture = entry.options.get(CONF_CULTURE) or entry.data.get(
            CONF_CULTURE, DEFAULT_CULTURE
        )
        self._policy = entry.data.get(CONF_POLICY, B2C_DEFAULT_POLICY)
        return await self.async_step_auth()

    def _build_auth_url(self) -> str:
        from .api import build_authorize_url

        if self._state is None:
            self._state = secrets.token_urlsafe(24)
        return build_authorize_url(self._state, policy=self._policy)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return LaufenOptionsFlow(config_entry)


class LaufenOptionsFlow(config_entries.OptionsFlow):
    """Options for polling and optional controls."""

    def __init__(self, entry: ConfigEntry) -> None:
        # Kept for our own schema construction; OptionsFlow.config_entry is a
        # read-only property provided by Home Assistant after initialisation.
        self.entry = entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        current = dict(self.entry.options)
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_SCAN_INTERVAL,
                        default=current.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                    ): vol.All(
                        vol.Coerce(int),
                        vol.Range(min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL),
                    ),
                    vol.Optional(
                        CONF_ENABLE_CONTROLS,
                        default=current.get(CONF_ENABLE_CONTROLS, False),
                    ): bool,
                    vol.Optional(
                        CONF_SMART_COMPONENT_ID,
                        default=current.get(
                            CONF_SMART_COMPONENT_ID,
                            self.entry.data.get(CONF_SMART_COMPONENT_ID),
                        ),
                    ): vol.Any(None, vol.Coerce(int)),
                    vol.Optional(
                        CONF_CULTURE,
                        default=current.get(
                            CONF_CULTURE,
                            self.entry.data.get(CONF_CULTURE, DEFAULT_CULTURE),
                        ),
                    ): vol.In(CULTURES),
                }
            ),
        )


def _product_label(product: dict[str, Any]) -> str:
    for key in ("name", "sku", "puuid", "id"):
        value = product.get(key)
        if value not in (None, ""):
            return f"{value}"
    return "LAUFEN device"


def _product_type_id(product: dict[str, Any]) -> int | None:
    candidates = [
        product.get("productTypeId"),
        (product.get("productType") or {}).get("id")
        if isinstance(product.get("productType"), dict)
        else None,
        (product.get("productInformation") or {}).get("id")
        if isinstance(product.get("productInformation"), dict)
        else None,
        (product.get("deviceType") or {}).get("productInformation", {}).get("id")
        if isinstance(product.get("deviceType"), dict)
        else None,
    ]
    for candidate in candidates:
        if candidate in (None, ""):
            continue
        try:
            return int(candidate)
        except (TypeError, ValueError):
            continue
    return None
