from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.stiga import api
from custom_components.stiga.api import CannotConnect, InvalidAuth, StigaAuth
from custom_components.stiga.const import DOMAIN
from custom_components.stiga.coordinator import StigaCoordinator


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


def _auth(login):
    auth = StigaAuth(MagicMock(), "a@b.c", "x")
    auth._async_login_once = AsyncMock(side_effect=login)
    return auth


async def test_refused_password_stops_logins():
    auth = _auth(InvalidAuth("INVALID_PASSWORD"))
    with pytest.raises(InvalidAuth):
        await auth.async_get_token()
    assert auth.rejected and not auth.can_retry


async def test_unreachable_cloud_backs_off_exponentially():
    auth = _auth(CannotConnect("down"))
    with patch.object(api.time, "monotonic", return_value=1000.0):
        for expected in (60, 120, 240, 480, 960, 1920, 3600, 3600):
            with pytest.raises(CannotConnect):
                await auth.async_get_token()
            assert auth._retry_at == 1000.0 + expected
    with patch.object(api.time, "monotonic", return_value=1000.0 + 3599):
        assert not auth.can_retry
    with patch.object(api.time, "monotonic", return_value=1000.0 + 3600):
        assert auth.can_retry

    async def ok():
        auth._token, auth._expires = "t", api.time.monotonic() + 3600

    auth._async_login_once = AsyncMock(side_effect=ok)
    assert await auth.async_get_token() == "t"
    assert auth._failures == 0 and auth.can_retry and not auth.rejected


async def test_tick_starts_reauth_once_for_all_robots(hass):
    entry = MockConfigEntry(domain=DOMAIN, data={"email": "a@b.c", "password": "x"})
    entry.add_to_hass(hass)
    auth = _auth(InvalidAuth("INVALID_PASSWORD"))
    robots = [{"mac_address": f"3C:22:7F:00:00:0{i}"} for i in (1, 2)]
    coordinators = [StigaCoordinator(hass, entry, auth, ("", ""), robot) for robot in robots]
    with patch.object(entry, "async_start_reauth") as reauth:
        for coordinator in coordinators:
            coordinator._mqtt = MagicMock()
            for _ in range(3):
                await coordinator._async_tick(None)
    reauth.assert_called_once_with(hass)
    auth._async_login_once.assert_awaited_once()
    for coordinator in coordinators:
        coordinator._mqtt.update_token.assert_not_called()
