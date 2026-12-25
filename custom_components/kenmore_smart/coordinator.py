"""DataUpdateCoordinator for Kenmore Smart."""

from __future__ import annotations

from datetime import timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    ApplianceStatus,
    KenmoreApiError,
    KenmoreAuthError,
    KenmoreSmartClient,
    classify_device,
    is_token_expiring,
    parse_afero_device,
    parse_ayla_device,
)
from .const import (
    CONF_AFERO_ACCESS_TOKEN,
    CONF_AFERO_ACCOUNT_ID,
    CONF_AFERO_TOKEN_EXPIRES_AT,
    CONF_ANDROID_ID,
    CONF_AUTH_SOURCE,
    CONF_AUTH_TOKEN,
    CONF_AUTH_TOKEN_EXPIRATION,
    CONF_AYLA_ACCESS_TOKEN,
    CONF_AYLA_TOKEN_EXPIRES_AT,
    CONF_EMAIL,
    CONF_INCLUDE_ALL_DEVICES,
    CONF_REFRESH_TOKEN,
    CONF_REFRESH_TOKEN_EXPIRATION,
    CONF_SCAN_INTERVAL,
    DEFAULT_AUTH_SOURCE,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)


class KenmoreSmartCoordinator(DataUpdateCoordinator[dict[str, ApplianceStatus]]):
    """Coordinates polling and token refresh for Kenmore Smart appliances."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.client = KenmoreSmartClient(async_get_clientsession(hass))
        self._warned_providers: set[str] = set()
        scan_interval = entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_{entry.entry_id}",
            update_interval=timedelta(seconds=max(15, int(scan_interval))),
        )

    def _update_entry_tokens(self, updates: dict[str, Any]) -> None:
        new_data = {**self.config_entry.data, **updates}
        if new_data != self.config_entry.data:
            self.hass.config_entries.async_update_entry(self.config_entry, data=new_data)

    async def _ensure_provider_tokens(self, force_refresh: bool = False) -> dict[str, Any]:
        data = dict(self.config_entry.data)
        email = data.get(CONF_EMAIL, "")
        android_id = data.get(CONF_ANDROID_ID, "")
        auth_source = data.get(CONF_AUTH_SOURCE, DEFAULT_AUTH_SOURCE)

        has_ayla = bool(
            data.get(CONF_AYLA_ACCESS_TOKEN)
            and not is_token_expiring(data.get(CONF_AYLA_TOKEN_EXPIRES_AT))
        )
        has_afero = bool(
            data.get(CONF_AFERO_ACCESS_TOKEN)
            and not is_token_expiring(data.get(CONF_AFERO_TOKEN_EXPIRES_AT))
        )
        if not force_refresh and (has_ayla or has_afero):
            return data

        auth_token = data.get(CONF_AUTH_TOKEN)
        auth_exp = data.get(CONF_AUTH_TOKEN_EXPIRATION)
        if auth_token and not force_refresh and not is_token_expiring(auth_exp):
            try:
                provider_info = await self.client.multi_provider_signin(
                    auth_token=auth_token,
                    email=email,
                    android_id=android_id,
                    auth_source=auth_source,
                )
                self._update_entry_tokens(provider_info)
                data.update(provider_info)
                return data
            except KenmoreAuthError:
                _LOGGER.debug("Cached authToken rejected; attempting refreshToken")

        refresh_token = data.get(CONF_REFRESH_TOKEN)
        if refresh_token:
            refreshed = await self.client.refresh_auth_token(refresh_token)
            token_updates: dict[str, Any] = {
                CONF_AUTH_TOKEN: refreshed.get("authToken"),
                CONF_AUTH_TOKEN_EXPIRATION: refreshed.get("authTokenExpiration"),
            }
            if refreshed.get("refreshToken"):
                token_updates[CONF_REFRESH_TOKEN] = refreshed["refreshToken"]
            if refreshed.get("refreshTokenExpiration"):
                token_updates[CONF_REFRESH_TOKEN_EXPIRATION] = refreshed["refreshTokenExpiration"]
            provider_info = await self.client.multi_provider_signin(
                auth_token=refreshed["authToken"],
                email=email,
                android_id=android_id,
                auth_source=auth_source,
            )
            token_updates.update(provider_info)
            self._update_entry_tokens(token_updates)
            data.update(token_updates)
            return data

        raise KenmoreAuthError("No valid Kenmore Smart tokens available; reauthentication required.")

    async def _poll_all(self, data: dict[str, Any], include_all: bool) -> dict[str, ApplianceStatus]:
        appliances: dict[str, ApplianceStatus] = {}
        attempted = 0
        succeeded = 0
        last_error: KenmoreApiError | None = None

        ayla_token = data.get(CONF_AYLA_ACCESS_TOKEN)
        if ayla_token:
            attempted += 1
            try:
                for item in await self.client.get_ayla_devices(ayla_token):
                    dev = item.get("device") if isinstance(item, dict) else None
                    if not isinstance(dev, dict):
                        continue
                    dtype = str(dev.get("oem_model") or dev.get("model") or "")
                    kind = classify_device(dtype)
                    if not include_all and kind not in ("washer", "dryer"):
                        continue
                    dsn = str(dev.get("dsn") or "")
                    if not dsn:
                        continue
                    props = await self.client.get_ayla_properties(dsn, ayla_token)
                    appliances[dsn] = parse_ayla_device(dev, props)
                succeeded += 1
                self._warned_providers.discard("Ayla")
            except KenmoreAuthError:
                raise
            except KenmoreApiError as err:
                last_error = err
                if "Ayla" not in self._warned_providers:
                    _LOGGER.warning("Unable to poll Ayla devices: %s", err)
                    self._warned_providers.add("Ayla")
                else:
                    _LOGGER.debug("Ayla polling still failing: %s", err)

        afero_token = data.get(CONF_AFERO_ACCESS_TOKEN)
        afero_acct = data.get(CONF_AFERO_ACCOUNT_ID)
        if afero_token and afero_acct:
            attempted += 1
            try:
                for dev in await self.client.get_afero_devices(afero_token, afero_acct):
                    if not isinstance(dev, dict):
                        continue
                    parsed = parse_afero_device(dev)
                    if not include_all and parsed.kind not in ("washer", "dryer"):
                        continue
                    if parsed.mtom_id:
                        appliances[parsed.mtom_id] = parsed
                succeeded += 1
                self._warned_providers.discard("Afero")
            except KenmoreAuthError:
                raise
            except KenmoreApiError as err:
                last_error = err
                if "Afero" not in self._warned_providers:
                    _LOGGER.warning("Unable to poll Afero devices: %s", err)
                    self._warned_providers.add("Afero")
                else:
                    _LOGGER.debug("Afero polling still failing: %s", err)

        if attempted > 0 and succeeded == 0 and last_error is not None:
            raise last_error

        return appliances

    async def _async_update_data(self) -> dict[str, ApplianceStatus]:
        include_all = bool(self.config_entry.options.get(CONF_INCLUDE_ALL_DEVICES, False))
        try:
            data = await self._ensure_provider_tokens()
            try:
                return await self._poll_all(data, include_all)
            except KenmoreAuthError:
                data = await self._ensure_provider_tokens(force_refresh=True)
                return await self._poll_all(data, include_all)
        except KenmoreAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except KenmoreApiError as err:
            raise UpdateFailed(str(err)) from err
