"""Compatibility for garminconnect's JWT_WEB token persistence.

garminconnect through 0.3.9 can fall back to a portal/JWT_WEB session when the DI token
exchange is unavailable (notably on garmin.cn), but its token serializer only
writes DI tokens.  Preserve the fallback session as extra JSON fields while
leaving the upstream DI-token format fully compatible.
"""
from __future__ import annotations

import json
from typing import Any


def _cookie_dict(cookie: Any) -> dict[str, Any]:
    return {
        "name": cookie.name,
        "value": cookie.value,
        "domain": cookie.domain,
        "path": cookie.path,
        "secure": bool(cookie.secure),
        "expires": cookie.expires,
    }


def install() -> None:
    """Patch the installed client once, for both gateway and worker processes."""
    from garminconnect.client import Client
    from garminconnect import GarminConnectAuthenticationError, GarminConnectConnectionError

    if getattr(Client, "_missingmcp_jwt_persistence", False):
        return

    original_dumps = Client.dumps
    original_loads = Client.loads

    def dumps(self) -> str:
        data = json.loads(original_dumps(self))
        if self.jwt_web:
            data["jwt_web"] = self.jwt_web
        if self.csrf_token:
            data["csrf_token"] = self.csrf_token
        # requests' RequestsCookieJar is directly iterable, while curl_cffi's
        # Cookies wrapper exposes the underlying CookieJar as `.jar`.  Portal
        # login normally succeeds through curl_cffi, so both shapes matter.
        cookie_jar = getattr(self.cs.cookies, "jar", self.cs.cookies)
        cookies = [_cookie_dict(cookie) for cookie in cookie_jar]
        if cookies:
            data["cookies"] = cookies
        return json.dumps(data)

    def loads(self, tokenstore: str) -> None:
        try:
            data = json.loads(tokenstore)
            if data.get("di_token"):
                original_loads(self, tokenstore)
            else:
                self.di_token = data.get("di_token")
                self.di_refresh_token = data.get("di_refresh_token")
                self.di_client_id = data.get("di_client_id")

            self.jwt_web = data.get("jwt_web") or self.jwt_web
            self.csrf_token = data.get("csrf_token") or self.csrf_token
            for cookie in data.get("cookies") or []:
                if not isinstance(cookie, dict) or not cookie.get("name"):
                    continue
                kwargs = {
                    key: cookie[key]
                    for key in ("domain", "path", "secure", "expires")
                    if cookie.get(key) is not None
                }
                self.cs.cookies.set(cookie["name"], cookie.get("value", ""), **kwargs)

            # The request path reads JWT_WEB directly, but keeping it in the
            # session cookie jar also allows the library's CAS refresh fallback.
            if self.jwt_web and not self.cs.cookies.get_dict().get("JWT_WEB"):
                self.cs.cookies.set("JWT_WEB", self.jwt_web, domain=f"connect.{self.domain}", path="/")
            if not self.is_authenticated:
                raise GarminConnectAuthenticationError("Missing tokens from dict load")
        except Exception as exc:
            if isinstance(exc, GarminConnectConnectionError):
                raise
            raise GarminConnectConnectionError(
                f"Token extraction loads() structurally failed: {exc}"
            ) from exc

    Client.dumps = dumps
    Client.loads = loads
    Client._missingmcp_jwt_persistence = True
