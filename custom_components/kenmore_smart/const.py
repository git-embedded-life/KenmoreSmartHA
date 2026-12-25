"""Constants for the Kenmore Smart integration."""

from __future__ import annotations

DOMAIN = "kenmore_smart"
PLATFORMS: list[str] = ["sensor", "binary_sensor"]

SMARTCLOUD_BASE_URL = "https://smartcloud.kenmoresmart.com/"
AYLA_BASE_URL = "https://ads-field.aylanetworks.com/"
AFERO_BASE_URL = "https://api.afero.io/"
RECAPTCHA_URL = "https://smartcloud.kenmoresmart.com/recaptcha/"
RECAPTCHA_SITE_KEY = "6LeaL1kUAAAAAGLeunb23TfieuR2wGGdg1wgS5yU"

AUTH_HEADER_DEFAULT = "AFCUACMDANDROID"
AUTH_HEADER_MULTIPROVIDER = "AFCUACMDMANDROID"

APP_PACKAGE = "com.searshc.kscontrol"
FINGERPRINT_HMAC_KEY = b"sears123"
FINGERPRINT_LENGTH = 31

DEFAULT_SCAN_INTERVAL = 60
MIN_SCAN_INTERVAL = 15
DEFAULT_AUTH_SOURCE = "SSO"

# Config entry data keys
CONF_EMAIL = "email"
CONF_AUTH_SOURCE = "auth_source"
CONF_ANDROID_ID = "android_id"
CONF_AUTH_TOKEN = "auth_token"
CONF_AUTH_TOKEN_EXPIRATION = "auth_token_expiration"
CONF_REFRESH_TOKEN = "refresh_token"
CONF_REFRESH_TOKEN_EXPIRATION = "refresh_token_expiration"
CONF_AYLA_ACCESS_TOKEN = "ayla_access_token"
CONF_AYLA_TOKEN_EXPIRES_AT = "ayla_token_expires_at"
CONF_AFERO_ACCESS_TOKEN = "afero_access_token"
CONF_AFERO_ACCOUNT_ID = "afero_account_id"
CONF_AFERO_TOKEN_EXPIRES_AT = "afero_token_expires_at"
CONF_SC_TOKEN = "sc_token"
CONF_SC_REFRESH_TOKEN = "sc_refresh_token"
CONF_SC_TOKEN_EXPIRES_AT = "sc_token_expires_at"
CONF_RECAPTCHA_TOKEN = "recaptcha_token"

# Options keys
CONF_SCAN_INTERVAL = "scan_interval"
CONF_INCLUDE_ALL_DEVICES = "include_all_devices"
