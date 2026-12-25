"""Config flow for Kenmore Smart integration."""

from __future__ import annotations

import logging
import secrets
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_PASSWORD
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import SelectSelector, SelectSelectorConfig, SelectSelectorMode

from .api import KenmoreApiError, KenmoreAuthError, KenmoreSmartClient
from .const import (
    CONF_ANDROID_ID,
    CONF_AUTH_SOURCE,
    CONF_AUTH_TOKEN,
    CONF_AUTH_TOKEN_EXPIRATION,
    CONF_AYLA_ACCESS_TOKEN,
    CONF_EMAIL,
    CONF_INCLUDE_ALL_DEVICES,
    CONF_RECAPTCHA_TOKEN,
    CONF_REFRESH_TOKEN,
    CONF_REFRESH_TOKEN_EXPIRATION,
    CONF_SCAN_INTERVAL,
    DEFAULT_AUTH_SOURCE,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MIN_SCAN_INTERVAL,
    RECAPTCHA_SITE_KEY,
    RECAPTCHA_URL,
)

_LOGGER = logging.getLogger(__name__)


def _clean_recaptcha_token(raw: str | None) -> str | None:
    """Trim whitespace and strip accidentally pasted DevTools console prefixes."""
    if not raw:
        return None
    cleaned = raw.strip()
    for marker in ("KENMORE_RECAPTCHA_TOKEN=", "RECAPTCHA_TOKEN="):
        if marker in cleaned:
            cleaned = cleaned.split(marker, 1)[1].strip()
    return cleaned or None

_AUTH_SOURCE_SELECTOR = SelectSelector(
    SelectSelectorConfig(
        options=["SSO", "LWA"],
        mode=SelectSelectorMode.DROPDOWN,
    )
)


class KenmoreSmartConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Kenmore Smart."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_show_menu(
            step_id="user",
            menu_options=["credentials", "tokens"],
        )

    async def async_step_credentials(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            email = user_input[CONF_EMAIL].strip()
            password = user_input[CONF_PASSWORD]
            auth_source = user_input.get(CONF_AUTH_SOURCE, DEFAULT_AUTH_SOURCE)
            recaptcha_token = _clean_recaptcha_token(user_input.get(CONF_RECAPTCHA_TOKEN))
            android_id = secrets.token_hex(8)

            client = KenmoreSmartClient(async_get_clientsession(self.hass))
            try:
                auth_resp = await client.authenticate(email, password, recaptcha_token)
                provider_info = await client.multi_provider_signin(
                    auth_token=auth_resp["authToken"],
                    email=email,
                    android_id=android_id,
                    auth_source=auth_source,
                )
                if provider_info.get(CONF_AYLA_ACCESS_TOKEN):
                    await client.get_ayla_devices(provider_info[CONF_AYLA_ACCESS_TOKEN])
            except KenmoreAuthError as err:
                _LOGGER.warning("Kenmore Smart auth failed: %s", err)
                errors["base"] = (
                    "recaptcha_required" if "captcha" in str(err).lower() else "invalid_auth"
                )
            except KenmoreApiError as err:
                _LOGGER.warning("Kenmore Smart connection failed: %s", err)
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected error during Kenmore Smart login")
                errors["base"] = "unknown"
            else:
                await self.async_set_unique_id(email.lower())
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"Kenmore Smart ({email})",
                    data={
                        CONF_EMAIL: email,
                        CONF_AUTH_SOURCE: auth_source,
                        CONF_ANDROID_ID: android_id,
                        CONF_AUTH_TOKEN: auth_resp.get("authToken"),
                        CONF_AUTH_TOKEN_EXPIRATION: auth_resp.get("authTokenExpiration"),
                        CONF_REFRESH_TOKEN: auth_resp.get("refreshToken"),
                        CONF_REFRESH_TOKEN_EXPIRATION: (
                            auth_resp.get("refreshTokenExpiration")
                            or auth_resp.get("refreshExpiration")
                        ),
                        **provider_info,
                    },
                    options={
                        CONF_SCAN_INTERVAL: user_input.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                        CONF_INCLUDE_ALL_DEVICES: user_input.get(CONF_INCLUDE_ALL_DEVICES, False),
                    },
                )

        schema = vol.Schema(
            {
                vol.Required(CONF_EMAIL): str,
                vol.Required(CONF_PASSWORD): str,
                vol.Optional(CONF_AUTH_SOURCE, default=DEFAULT_AUTH_SOURCE): _AUTH_SOURCE_SELECTOR,
                vol.Optional(CONF_RECAPTCHA_TOKEN, default=""): str,
                vol.Optional(CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL): vol.All(
                    vol.Coerce(int), vol.Range(min=MIN_SCAN_INTERVAL)
                ),
                vol.Optional(CONF_INCLUDE_ALL_DEVICES, default=False): bool,
            }
        )
        return self.async_show_form(
            step_id="credentials",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "recaptcha_url": RECAPTCHA_URL,
                "recaptcha_site_key": RECAPTCHA_SITE_KEY,
            },
        )

    async def async_step_tokens(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            email = user_input[CONF_EMAIL].strip()
            auth_source = user_input.get(CONF_AUTH_SOURCE, DEFAULT_AUTH_SOURCE)
            refresh_token = (user_input.get(CONF_REFRESH_TOKEN) or "").strip() or None
            auth_token = (user_input.get(CONF_AUTH_TOKEN) or "").strip() or None
            android_id = secrets.token_hex(8)

            if not refresh_token and not auth_token:
                errors["base"] = "missing_token"
            else:
                client = KenmoreSmartClient(async_get_clientsession(self.hass))
                entry_data: dict[str, Any] = {
                    CONF_EMAIL: email,
                    CONF_AUTH_SOURCE: auth_source,
                    CONF_ANDROID_ID: android_id,
                }
                try:
                    if refresh_token and not auth_token:
                        refreshed = await client.refresh_auth_token(refresh_token)
                        auth_token = refreshed["authToken"]
                        entry_data[CONF_AUTH_TOKEN] = auth_token
                        entry_data[CONF_AUTH_TOKEN_EXPIRATION] = refreshed.get("authTokenExpiration")
                        entry_data[CONF_REFRESH_TOKEN] = refreshed.get("refreshToken") or refresh_token
                        entry_data[CONF_REFRESH_TOKEN_EXPIRATION] = refreshed.get("refreshTokenExpiration")
                    else:
                        entry_data[CONF_AUTH_TOKEN] = auth_token
                        if refresh_token:
                            entry_data[CONF_REFRESH_TOKEN] = refresh_token

                    provider_info = await client.multi_provider_signin(
                        auth_token=auth_token,
                        email=email,
                        android_id=android_id,
                        auth_source=auth_source,
                    )
                    entry_data.update(provider_info)
                    if provider_info.get(CONF_AYLA_ACCESS_TOKEN):
                        await client.get_ayla_devices(provider_info[CONF_AYLA_ACCESS_TOKEN])
                except KenmoreAuthError as err:
                    _LOGGER.warning("Kenmore Smart token validation failed: %s", err)
                    errors["base"] = "invalid_auth"
                except KenmoreApiError as err:
                    _LOGGER.warning("Kenmore Smart connection failed: %s", err)
                    errors["base"] = "cannot_connect"
                except Exception:
                    _LOGGER.exception("Unexpected error validating Kenmore Smart tokens")
                    errors["base"] = "unknown"
                else:
                    await self.async_set_unique_id(email.lower())
                    self._abort_if_unique_id_configured()
                    return self.async_create_entry(
                        title=f"Kenmore Smart ({email})",
                        data=entry_data,
                        options={
                            CONF_SCAN_INTERVAL: user_input.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                            CONF_INCLUDE_ALL_DEVICES: user_input.get(CONF_INCLUDE_ALL_DEVICES, False),
                        },
                    )

        schema = vol.Schema(
            {
                vol.Required(CONF_EMAIL): str,
                vol.Optional(CONF_AUTH_SOURCE, default=DEFAULT_AUTH_SOURCE): _AUTH_SOURCE_SELECTOR,
                vol.Optional(CONF_REFRESH_TOKEN, default=""): str,
                vol.Optional(CONF_AUTH_TOKEN, default=""): str,
                vol.Optional(CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL): vol.All(
                    vol.Coerce(int), vol.Range(min=MIN_SCAN_INTERVAL)
                ),
                vol.Optional(CONF_INCLUDE_ALL_DEVICES, default=False): bool,
            }
        )
        return self.async_show_form(
            step_id="tokens",
            data_schema=schema,
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: dict[str, Any]
    ) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        reauth_entry = self._get_reauth_entry()
        email = reauth_entry.data.get(CONF_EMAIL, "")
        android_id = reauth_entry.data.get(CONF_ANDROID_ID) or secrets.token_hex(8)
        auth_source = reauth_entry.data.get(CONF_AUTH_SOURCE, DEFAULT_AUTH_SOURCE)

        if user_input is not None:
            password = user_input[CONF_PASSWORD]
            recaptcha_token = _clean_recaptcha_token(user_input.get(CONF_RECAPTCHA_TOKEN))
            client = KenmoreSmartClient(async_get_clientsession(self.hass))
            try:
                auth_resp = await client.authenticate(email, password, recaptcha_token)
                provider_info = await client.multi_provider_signin(
                    auth_token=auth_resp["authToken"],
                    email=email,
                    android_id=android_id,
                    auth_source=auth_source,
                )
            except KenmoreAuthError as err:
                errors["base"] = (
                    "recaptcha_required" if "captcha" in str(err).lower() else "invalid_auth"
                )
            except KenmoreApiError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(
                    reauth_entry,
                    data_updates={
                        CONF_ANDROID_ID: android_id,
                        CONF_AUTH_TOKEN: auth_resp.get("authToken"),
                        CONF_AUTH_TOKEN_EXPIRATION: auth_resp.get("authTokenExpiration"),
                        CONF_REFRESH_TOKEN: auth_resp.get("refreshToken"),
                        CONF_REFRESH_TOKEN_EXPIRATION: (
                            auth_resp.get("refreshTokenExpiration")
                            or auth_resp.get("refreshExpiration")
                        ),
                        **provider_info,
                    },
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PASSWORD): str,
                    vol.Optional(CONF_RECAPTCHA_TOKEN, default=""): str,
                }
            ),
            errors=errors,
            description_placeholders={
                "email": email,
                "recaptcha_url": RECAPTCHA_URL,
                "recaptcha_site_key": RECAPTCHA_SITE_KEY,
            },
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return KenmoreSmartOptionsFlow()


class KenmoreSmartOptionsFlow(OptionsFlow):
    """Handle Kenmore Smart options."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_SCAN_INTERVAL,
                    default=self.config_entry.options.get(
                        CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=MIN_SCAN_INTERVAL)),
                vol.Optional(
                    CONF_INCLUDE_ALL_DEVICES,
                    default=self.config_entry.options.get(CONF_INCLUDE_ALL_DEVICES, False),
                ): bool,
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
