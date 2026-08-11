from __future__ import annotations

import json

import pytest

from missingmcp.garmin_token_compat import install


@pytest.fixture(autouse=True)
def token_compat_installed():
    install()


def test_jwt_web_session_round_trips():
    from garminconnect.client import Client

    source = Client(domain="garmin.cn")
    source.jwt_web = "jwt-secret"
    source.csrf_token = "csrf-secret"
    source.cs.cookies.set(
        "SESSION", "session-secret", domain="connect.garmin.cn", path="/", secure=True
    )

    serialized = source.dumps()
    data = json.loads(serialized)
    assert data["jwt_web"] == "jwt-secret"
    assert data["csrf_token"] == "csrf-secret"
    assert data["cookies"][0]["name"] == "SESSION"

    restored = Client(domain="garmin.cn")
    restored.loads(serialized)
    assert restored.is_authenticated
    assert restored.jwt_web == "jwt-secret"
    assert restored.csrf_token == "csrf-secret"
    assert restored.cs.cookies.get("SESSION", domain="connect.garmin.cn") == "session-secret"


def test_curl_style_cookie_wrapper_is_serialized():
    from garminconnect.client import Client

    source = Client(domain="garmin.cn")
    source.jwt_web = "jwt-secret"
    original_cookies = source.cs.cookies

    class CurlCookies:
        jar = original_cookies

    source.cs.cookies = CurlCookies()
    assert json.loads(source.dumps())["jwt_web"] == "jwt-secret"


def test_di_token_format_remains_loadable():
    from garminconnect.client import Client

    restored = Client()
    restored.loads(json.dumps({
        "di_token": "access",
        "di_refresh_token": "refresh",
        "di_client_id": "client",
    }))
    assert restored.di_token == "access"
    assert restored.di_refresh_token == "refresh"


def test_empty_token_data_is_rejected():
    from garminconnect.client import Client
    from garminconnect import GarminConnectConnectionError

    with pytest.raises(GarminConnectConnectionError, match="Missing tokens"):
        Client().loads("{}")
