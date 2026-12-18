"""Unit tests for the B2C/API client helpers.

These tests use a fake aiohttp session and do not contact the network.  They
are skipped in a bare environment where aiohttp is not installed.
"""

from __future__ import annotations

import json
import sys
import types
import unittest
from pathlib import Path

try:
    import aiohttp  # noqa: F401
except ImportError:  # pragma: no cover
    aiohttp = None

_INTEGRATION_DIR = (
    Path(__file__).resolve().parents[1]
    / "custom_components"
    / "laufen_smartcontrol"
)
if "laufen_smartcontrol" not in sys.modules:
    _pkg = types.ModuleType("laufen_smartcontrol")
    _pkg.__path__ = [str(_INTEGRATION_DIR)]  # type: ignore[attr-defined]
    sys.modules["laufen_smartcontrol"] = _pkg


class FakeResponse:
    def __init__(self, status: int, text: str) -> None:
        self.status = status
        self._text = text

    async def text(self) -> str:
        return self._text

    async def __aenter__(self) -> "FakeResponse":
        return self

    async def __aexit__(self, *args) -> None:
        return None


class FakeSession:
    def __init__(
        self,
        responses: list[FakeResponse] | None = None,
        post_responses: list[FakeResponse] | None = None,
    ) -> None:
        self.responses = responses or []
        self.post_responses = post_responses or []
        self.requests: list[dict] = []
        self.posts: list[dict] = []

    def post(self, url, **kwargs):
        self.posts.append({"url": url, **kwargs})
        return self.post_responses.pop(0)

    def request(self, method, url, **kwargs):
        self.requests.append({"method": method, "url": url, **kwargs})
        return self.responses.pop(0)


@unittest.skipIf(aiohttp is None, "aiohttp is not installed")
class AuthTests(unittest.IsolatedAsyncioTestCase):
    async def test_authorize_url_contains_expected_parameters(self) -> None:
        from laufen_smartcontrol.api import build_authorize_url

        url = build_authorize_url("state123")
        self.assertIn("b2c_1a_sisuinvitation_rgp_webapi_laufen_tou", url)
        self.assertIn("client_id=82e27c77-216c-43d2-8662-bab03bc7831c", url)
        self.assertIn("response_type=code", url)
        self.assertIn("state=state123", url)
        self.assertIn("response_mode=query", url)
        self.assertIn("RGP-WebAPI%2Fread", url)

    async def test_code_exchange_parses_tokens(self) -> None:
        from laufen_smartcontrol.api import LaufenAuth

        payload = {
            "access_token": "access",
            "refresh_token": "refresh",
            "expires_in": 3600,
            "token_type": "Bearer",
        }
        session = FakeSession(post_responses=[FakeResponse(200, json.dumps(payload))])
        auth = LaufenAuth(session)
        tokens = await auth.async_exchange_code("code")

        self.assertEqual(tokens.access_token, "access")
        self.assertEqual(tokens.refresh_token, "refresh")
        self.assertTrue(tokens.expires_at > 0)
        form = session.posts[0]["data"]
        self.assertEqual(form["grant_type"], "authorization_code")
        self.assertEqual(form["code"], "code")
        self.assertEqual(form["client_id"], "82e27c77-216c-43d2-8662-bab03bc7831c")

    async def test_token_error_is_raised(self) -> None:
        from laufen_smartcontrol.api import LaufenAuth, LaufenAuthError

        payload = {"error": "invalid_grant", "error_description": "Code expired"}
        session = FakeSession(post_responses=[FakeResponse(400, json.dumps(payload))])
        auth = LaufenAuth(session)
        with self.assertRaises(LaufenAuthError) as ctx:
            await auth.async_exchange_code("bad")
        self.assertIn("Code expired", str(ctx.exception))

    async def test_on_update_callback_receives_rotation(self) -> None:
        from laufen_smartcontrol.api import LaufenAuth

        seen = []

        async def on_update(tokens):
            seen.append(tokens.refresh_token)

        payload = {
            "access_token": "new-access",
            "refresh_token": "new-refresh",
            "expires_in": 3600,
        }
        session = FakeSession(post_responses=[FakeResponse(200, json.dumps(payload))])
        auth = LaufenAuth(session, refresh_token="old-refresh", on_update=on_update)
        await auth.async_refresh()
        self.assertEqual(seen, ["new-refresh"])
        form = session.posts[0]["data"]
        self.assertEqual(form["grant_type"], "refresh_token")
        self.assertEqual(form["refresh_token"], "old-refresh")


@unittest.skipIf(aiohttp is None, "aiohttp is not installed")
class ApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_401_refreshes_and_retries_once(self) -> None:
        from laufen_smartcontrol.api import LaufenApi, LaufenAuth

        token_payload = {
            "access_token": "fresh-access",
            "refresh_token": "fresh-refresh",
            "expires_in": 3600,
        }
        session = FakeSession(
            responses=[
                FakeResponse(401, "{}"),
                FakeResponse(200, json.dumps({"content": [{"id": 1}], "errors": []})),
            ],
            post_responses=[FakeResponse(200, json.dumps(token_payload))],
        )
        auth = LaufenAuth(
            session,
            access_token="expired",
            refresh_token="old-refresh",
            expires_at=2**31,
        )
        api = LaufenApi(session, auth, culture="en")
        payload = await api._request("GET", "products")

        self.assertEqual(payload, {"content": [{"id": 1}], "errors": []})
        self.assertEqual(len(session.posts), 1)  # token refresh
        self.assertEqual(len(session.requests), 2)  # original 401 + retry
        self.assertEqual(
            session.requests[1]["headers"]["Authorization"], "Bearer fresh-access"
        )

    async def test_api_error_envelope_is_raised(self) -> None:
        from laufen_smartcontrol.api import LaufenApi, LaufenApiError, LaufenAuth

        session = FakeSession(
            [
                FakeResponse(
                    200,
                    json.dumps({"content": None, "errors": ["Not authorized"]}),
                )
            ]
        )
        auth = LaufenAuth(session, access_token="a", expires_at=2**31)
        api = LaufenApi(session, auth)
        with self.assertRaises(LaufenApiError) as ctx:
            await api._request("GET", "products")
        self.assertIn("Not authorized", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
