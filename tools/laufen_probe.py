#!/usr/bin/env python3
"""Read-only LAUFEN RGP API probe.

Run this locally, outside Home Assistant, to discover the exact JSON shapes your
account/device returns.  It authenticates with the same B2C public client as the
official app and only performs GET requests.

Examples:
    # Browser sign-in:
    python3 tools/laufen_probe.py --product-id 12345 --dump-library

    # Reuse a refresh token from an environment variable (avoid shell history):
    LAUFEN_REFRESH_TOKEN=... python3 tools/laufen_probe.py --dump-library

The script never writes tokens to disk.  Review the output before sharing it;
it can contain device identifiers and telemetry.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
import sys
import types
from pathlib import Path
from typing import Any

try:
    import aiohttp
except ImportError:
    print("This probe needs aiohttp. Run it in the Home Assistant venv or `pip install aiohttp`.")
    raise SystemExit(2)

_INTEGRATION_DIR = Path(__file__).resolve().parents[1] / "custom_components" / "laufen_smartcontrol"
if "laufen_smartcontrol" not in sys.modules:
    package = types.ModuleType("laufen_smartcontrol")
    package.__path__ = [str(_INTEGRATION_DIR)]  # type: ignore[attr-defined]
    sys.modules["laufen_smartcontrol"] = package

from laufen_smartcontrol.api import (  # noqa: E402
    LaufenApi,
    LaufenApiError,
    LaufenAuth,
    LaufenAuthError,
)
from laufen_smartcontrol.const import DEFAULT_CULTURE  # noqa: E402
from laufen_smartcontrol.telemetry import parse_callback_url  # noqa: E402


def _dump(value: Any) -> None:
    print(json.dumps(value, indent=2, ensure_ascii=False, default=str))


async def _authenticate(args: argparse.Namespace, session: aiohttp.ClientSession) -> LaufenAuth:
    auth = LaufenAuth(session, policy=args.policy)
    refresh_token = args.refresh_token or os.environ.get("LAUFEN_REFRESH_TOKEN")
    if refresh_token:
        auth.tokens.refresh_token = refresh_token
        try:
            tokens = await auth.async_refresh()
        except LaufenAuthError as err:
            print(f"Refresh token failed: {err}", file=sys.stderr)
            raise SystemExit(1)
        print(f"Authenticated; access token expires at {tokens.expires_at:.0f}.")
        return auth

    state = secrets.token_urlsafe(24)
    url = auth.build_authorize_url(state)
    print("\nOpen this URL in a browser and sign in with your LAUFEN account:\n")
    print(url)
    print("\nAfter sign-in you will be redirected to a URL containing `code=...`.")
    callback = input("Paste the complete callback URL or just the code: ").strip()
    parsed = parse_callback_url(callback)
    if parsed.error:
        print(f"Sign-in error: {parsed.error_description or parsed.error}", file=sys.stderr)
        raise SystemExit(1)
    if parsed.state and parsed.state != state:
        print("Callback state did not match; refusing to continue.", file=sys.stderr)
        raise SystemExit(1)
    if not parsed.code:
        print("No authorization code found in the callback.", file=sys.stderr)
        raise SystemExit(1)

    try:
        tokens = await auth.async_exchange_code(parsed.code)
    except LaufenAuthError as err:
        print(f"Code exchange failed: {err}", file=sys.stderr)
        raise SystemExit(1)

    if not tokens.refresh_token:
        print("Warning: no refresh_token was returned; this login may expire soon.", file=sys.stderr)
    return auth


async def _run(args: argparse.Namespace) -> int:
    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        auth = await _authenticate(args, session)
        api = LaufenApi(session, auth, culture=args.culture)

        try:
            products = await api.async_get_products()
        except (LaufenApiError, LaufenAuthError) as err:
            print(f"Could not list products: {err}", file=sys.stderr)
            return 1

        print(f"\nProducts ({len(products)}):")
        _dump(products)
        if not products:
            return 0

        product_id = args.product_id
        if product_id is None and len(products) == 1:
            product_id = products[0].get("id")
        if product_id is None:
            print("\nPass --product-id to dump telemetry and the library.")
            return 0

        result: dict[str, Any] = {
            "culture": args.culture,
            "product_id": product_id,
            "products": products,
        }

        try:
            result["product"] = await api.async_get_product(product_id)
        except (LaufenApiError, LaufenAuthError) as err:
            print(f"Product detail failed: {err}", file=sys.stderr)

        try:
            result["telemetry"] = await api.async_get_telemetry(product_id)
        except (LaufenApiError, LaufenAuthError) as err:
            print(f"Telemetry failed: {err}", file=sys.stderr)

        product = result.get("product") or {}
        if not isinstance(product, dict):
            product = {}
        product_type_id = product.get("productTypeId")
        if product_type_id is None and isinstance(product.get("productType"), dict):
            product_type_id = product["productType"].get("id")

        if args.dump_library and product_type_id is not None:
            try:
                result["library"] = await api.async_get_library(product_type_id)
            except (LaufenApiError, LaufenAuthError) as err:
                print(f"Library failed: {err}", file=sys.stderr)

        print("\nSelected product data:")
        _dump({key: value for key, value in result.items() if key != "products"})

        if args.out:
            out_path = Path(args.out)
            out_path.write_text(json.dumps(result, indent=2, ensure_ascii=False, default=str))
            print(f"\nWrote {out_path}")
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--culture", default=DEFAULT_CULTURE, help="API culture path (default: en)")
    parser.add_argument(
        "--policy",
        default="b2c_1a_sisuinvitation_rgp_webapi_laufen_tou",
        help="B2C policy (default: the official app's login policy)",
    )
    parser.add_argument("--refresh-token", help="Refresh token (or set LAUFEN_REFRESH_TOKEN)")
    parser.add_argument("--product-id", type=int, help="Product ID to inspect")
    parser.add_argument(
        "--dump-library",
        action="store_true",
        help="Fetch and print the product-type library (commands/parameters)",
    )
    parser.add_argument("--out", help="Write the collected JSON to this path")
    args = parser.parse_args()
    try:
        return asyncio.run(_run(args))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
