"""LAUFEN RGP cloud API client.

The RGP API is the backend used by the official LAUFEN SmartControl app.  It is
documented by a publicly reachable OpenAPI document, but it is not an official
third-party API.  This client implements only the small subset needed for a
Home Assistant integration: authenticate, list products, read telemetry and a
product-type library, and send a cloud-to-device command.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import aiohttp

from .const import (
    API_BASE,
    B2C_CLIENT_ID,
    B2C_DEFAULT_POLICY,
    B2C_REDIRECT_URI,
    B2C_SCOPE,
    B2C_TENANT,
    B2C_TENANT_DOMAIN,
    DEFAULT_CULTURE,
)
from .telemetry import extract_items, unwrap_api_result

_LOGGER = logging.getLogger(__name__)


class LaufenError(Exception):
    """Base class for integration errors."""


class LaufenAuthError(LaufenError):
    """Authentication or token-refresh failure."""


class LaufenApiError(LaufenError):
    """Non-successful API response."""

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        errors: list[str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.errors = errors or []


@dataclass(slots=True)
class TokenSet:
    """OAuth tokens and their calculated expiry."""

    access_token: str = ""
    refresh_token: str | None = None
    expires_at: float = 0.0
    token_type: str = "Bearer"
    id_token: str | None = None

    @property
    def is_expired(self) -> bool:
        return not self.access_token or self.expires_at <= time.time() + 60


def build_authorize_url(
    state: str,
    *,
    policy: str = B2C_DEFAULT_POLICY,
    client_id: str = B2C_CLIENT_ID,
    redirect_uri: str = B2C_REDIRECT_URI,
    scope: str = B2C_SCOPE,
    nonce: str | None = None,
) -> str:
    """Build the B2C authorization-code URL used by the official app."""

    base = (
        f"https://{B2C_TENANT}.b2clogin.com/"
        f"{B2C_TENANT_DOMAIN}/{policy}/oauth2/v2.0/authorize"
    )
    params = {
        "client_id": client_id,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "scope": scope,
        "response_mode": "query",
        "state": state,
    }
    if nonce:
        params["nonce"] = nonce
    return base + "?" + "&".join(
        f"{key}={_url_quote(value)}" for key, value in params.items()
    )


def _url_quote(value: str) -> str:
    from urllib.parse import quote

    return quote(value, safe="")


def token_url(policy: str = B2C_DEFAULT_POLICY) -> str:
    return (
        f"https://{B2C_TENANT}.b2clogin.com/"
        f"{B2C_TENANT_DOMAIN}/{policy}/oauth2/v2.0/token"
    )


class LaufenAuth:
    """Azure AD B2C public-client token handling."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        *,
        refresh_token: str | None = None,
        access_token: str | None = None,
        expires_at: float | None = None,
        policy: str = B2C_DEFAULT_POLICY,
        client_id: str = B2C_CLIENT_ID,
        redirect_uri: str = B2C_REDIRECT_URI,
        scope: str = B2C_SCOPE,
        on_update: Callable[[TokenSet], Awaitable[None]] | None = None,
    ) -> None:
        self.session = session
        self.policy = policy or B2C_DEFAULT_POLICY
        self.client_id = client_id
        self.redirect_uri = redirect_uri
        self.scope = scope
        self._on_update = on_update
        self._refresh_lock = asyncio.Lock()
        self.tokens = TokenSet(
            access_token=access_token or "",
            refresh_token=refresh_token,
            expires_at=float(expires_at or 0),
        )

    def build_authorize_url(self, state: str) -> str:
        return build_authorize_url(
            state,
            policy=self.policy,
            client_id=self.client_id,
            redirect_uri=self.redirect_uri,
            scope=self.scope,
        )

    async def async_exchange_code(self, code: str) -> TokenSet:
        if not code:
            raise LaufenAuthError("No authorization code was provided")
        return await self._async_token_request(
            {
                "grant_type": "authorization_code",
                "client_id": self.client_id,
                "scope": self.scope,
                "redirect_uri": self.redirect_uri,
                "code": code,
            }
        )

    async def async_refresh(self) -> TokenSet:
        async with self._refresh_lock:
            return await self._async_refresh_unlocked()

    async def _async_refresh_unlocked(self) -> TokenSet:
        refresh_token = self.tokens.refresh_token
        if not refresh_token:
            raise LaufenAuthError("No refresh token is available")
        return await self._async_token_request(
            {
                "grant_type": "refresh_token",
                "client_id": self.client_id,
                "scope": self.scope,
                "refresh_token": refresh_token,
            }
        )

    async def async_ensure_valid(self) -> str:
        if self.tokens.access_token and not self.tokens.is_expired:
            return self.tokens.access_token
        async with self._refresh_lock:
            # Another coroutine may have refreshed while we waited.
            if self.tokens.access_token and not self.tokens.is_expired:
                return self.tokens.access_token
            tokens = await self._async_refresh_unlocked()
            if not tokens.access_token:
                raise LaufenAuthError("Token refresh returned no access token")
            return tokens.access_token

    async def _async_token_request(self, data: dict[str, str]) -> TokenSet:
        url = token_url(self.policy)
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        }
        try:
            async with self.session.post(
                url,
                data=data,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=30),
            ) as response:
                text = await response.text()
                status = response.status
        except (aiohttp.ClientError, TimeoutError) as err:
            raise LaufenAuthError(f"Could not reach the sign-in service: {err}") from err

        if status >= 400:
            error, description = _parse_oauth_error(text)
            _LOGGER.debug("B2C token request failed (%s): %s", status, description or error)
            raise LaufenAuthError(description or error or f"HTTP {status}")

        try:
            payload = json.loads(text)
        except ValueError as err:
            raise LaufenAuthError("Sign-in service returned a non-JSON response") from err
        if not isinstance(payload, dict):
            raise LaufenAuthError("Sign-in service returned an unexpected response")

        access_token = payload.get("access_token")
        if not access_token:
            error, description = _parse_oauth_error(text)
            raise LaufenAuthError(description or error or "No access token in response")

        try:
            expires_in = int(payload.get("expires_in", 1800))
            if expires_in <= 0 or expires_in > 86400 * 30:
                expires_in = 1800
            expires_at = time.time() + expires_in
        except (TypeError, ValueError, OverflowError):
            expires_at = time.time() + 1800

        refresh_token = payload.get("refresh_token") or self.tokens.refresh_token
        tokens = TokenSet(
            access_token=access_token,
            refresh_token=refresh_token,
            expires_at=expires_at,
            token_type=payload.get("token_type") or "Bearer",
            id_token=payload.get("id_token"),
        )
        self.tokens = tokens
        if self._on_update is not None:
            await self._on_update(tokens)
        return tokens


def _parse_oauth_error(text: str) -> tuple[str | None, str | None]:
    try:
        payload = json.loads(text)
    except ValueError:
        return None, None
    if not isinstance(payload, dict):
        return None, None
    return payload.get("error"), payload.get("error_description")


class LaufenApi:
    """Small async client for the RGP v1 endpoints used by the integration."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        auth: LaufenAuth,
        culture: str = DEFAULT_CULTURE,
    ) -> None:
        self.session = session
        self.auth = auth
        self.culture = culture or DEFAULT_CULTURE

    def _url(self, path: str) -> str:
        return f"{API_BASE}/{self.culture}/{path.lstrip('/')}"

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any | None = None,
        retry: bool = True,
    ) -> Any:
        token = await self.auth.async_ensure_valid()
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        }
        url = self._url(path)
        try:
            async with self.session.request(
                method,
                url,
                params=params,
                json=json_body,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=30),
            ) as response:
                text = await response.text()
                status = response.status
        except (aiohttp.ClientError, TimeoutError) as err:
            raise LaufenApiError(f"Could not reach the LAUFEN cloud: {err}") from err

        if status == 401 and retry:
            # Drop the rejected token before refreshing so a retry cannot
            # silently reuse it and trigger a refresh on every poll.
            self.auth.tokens.access_token = ""
            self.auth.tokens.expires_at = 0
            await self.auth.async_refresh()
            try:
                return await self._request(
                    method,
                    path,
                    params=params,
                    json_body=json_body,
                    retry=False,
                )
            except LaufenApiError as err:
                if err.status == 401:
                    raise LaufenAuthError(
                        "The LAUFEN cloud rejected the refreshed access token"
                    ) from err
                raise

        if status == 401:
            raise LaufenAuthError("The LAUFEN cloud rejected the access token")

        if status >= 400:
            errors = _parse_api_errors(text)
            message = f"LAUFEN cloud returned HTTP {status}"
            if errors:
                message += f": {'; '.join(errors)}"
            raise LaufenApiError(message, status=status, errors=errors)

        if not text:
            return None
        try:
            payload = json.loads(text)
        except ValueError as err:
            raise LaufenApiError("LAUFEN cloud returned a non-JSON response") from err

        if isinstance(payload, dict):
            errors = _parse_api_errors(payload)
            if errors:
                raise LaufenApiError(
                    f"LAUFEN cloud returned errors: {'; '.join(errors)}",
                    errors=errors,
                )
        return payload

    async def async_get_products(self, page_size: int = 100) -> list[dict[str, Any]]:
        payload = await self._request(
            "GET",
            "products",
            params={"offset": 0, "pageSize": page_size},
        )
        items = extract_items(payload)
        return [item for item in items if isinstance(item, dict)]

    async def async_get_product(self, product_id: int | str) -> dict[str, Any]:
        payload = await self._request("GET", f"products/{product_id}")
        content = unwrap_api_result(payload)
        return content if isinstance(content, dict) else {}

    async def async_get_telemetry(self, product_id: int | str) -> Any:
        payload = await self._request("GET", f"products/{product_id}/telemetry")
        return unwrap_api_result(payload)

    async def async_get_last_data_point(
        self, product_id: int | str, kpi_name: str | None = None
    ) -> Any:
        params = {"kpiName": kpi_name} if kpi_name else None
        payload = await self._request(
            "GET",
            f"products/{product_id}/last-data-point",
            params=params,
        )
        return unwrap_api_result(payload)

    async def async_get_library(self, product_type_id: int | str | None) -> dict[str, Any]:
        """Get the product-type library, falling back to the offline bundle."""

        if product_type_id in (None, "", 0, "0"):
            return {}
        try:
            payload = await self._request(
                "GET", f"products/types/{product_type_id}/library"
            )
            library = _library_from_content(unwrap_api_result(payload), product_type_id)
            if library:
                return library
        except LaufenApiError as err:
            if err.status not in (400, 404):
                raise

        _LOGGER.debug("Falling back to the offline product-type library")
        payload = await self._request("GET", "products/types/offline/library")
        return _library_from_content(unwrap_api_result(payload), product_type_id)

    async def async_send_command(
        self,
        product_id: int | str,
        smart_component_id: int | str,
        business_label: str,
        value: Any = "",
    ) -> Any:
        if not business_label:
            raise LaufenApiError("business_label must not be empty")
        try:
            body = {
                "productId": int(product_id),
                "smartComponentId": int(smart_component_id),
                "businessLabel": str(business_label),
                "value": "" if value is None else str(value),
            }
        except (TypeError, ValueError) as err:
            raise LaufenApiError("productId and smartComponentId must be integers") from err
        _LOGGER.debug(
            "Sending C2D command product=%s component=%s label=%s value=%s",
            body["productId"],
            body["smartComponentId"],
            body["businessLabel"],
            body["value"],
        )
        return await self._request(
            "POST",
            "products/cloud-to-device",
            json_body=body,
        )


def _library_from_content(content: Any, product_type_id: Any) -> dict[str, Any]:
    if isinstance(content, dict):
        product_info = content.get("productInformation")
        if isinstance(product_info, dict):
            return content
        if any(key in content for key in ("commands", "parameters", "presentation")):
            return content
    for item in extract_items(content):
        if not isinstance(item, dict):
            continue
        product_info = item.get("productInformation") or {}
        if str(product_info.get("id")) == str(product_type_id):
            return item
        if str(item.get("id")) == str(product_type_id):
            return item
    return {}


def _parse_api_errors(payload: Any) -> list[str]:
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            return []
    if not isinstance(payload, dict):
        return []
    result: list[str] = []
    errors = payload.get("errors")
    if isinstance(errors, list):
        result.extend(str(error) for error in errors if str(error).strip())
    elif isinstance(errors, str) and errors.strip():
        result.append(errors)
    messages = payload.get("messages")
    if isinstance(messages, list):
        result.extend(str(message) for message in messages if str(message).strip())
    elif isinstance(messages, str) and messages.strip():
        result.append(messages)
    if payload.get("succeeded") is False and not result:
        result.append("Request was not successful")
    return result
