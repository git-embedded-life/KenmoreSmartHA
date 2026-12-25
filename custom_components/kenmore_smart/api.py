"""Async client for Kenmore Smart (SmartCloud auth + Ayla/Afero device APIs)."""

from __future__ import annotations

import base64
import dataclasses
import datetime as dt
import hashlib
import hmac
import logging
import time
from typing import Any

import aiohttp

from .const import (
    AFERO_BASE_URL,
    APP_PACKAGE,
    AUTH_HEADER_DEFAULT,
    AUTH_HEADER_MULTIPROVIDER,
    AYLA_BASE_URL,
    FINGERPRINT_HMAC_KEY,
    FINGERPRINT_LENGTH,
    SMARTCLOUD_BASE_URL,
)

_LOGGER = logging.getLogger(__name__)

# Verified against live Ayla Washer-1 / Dryer-1 datapoint transitions
AYLA_APPLIANCE_STATES: dict[int, str] = {
    0: "OFF",
    1: "PROGRAMMING",
    2: "RUNNING",
    3: "PAUSED",
    4: "COMPLETE",
}

AYLA_WASHER_CYCLE_STATES: dict[int, str] = {
    0: "IDLE",
    1: "LOAD_SENSING",
    2: "WASH",
    3: "RINSE",
    4: "SPIN",
}

AYLA_DRYER_CYCLE_STATES: dict[int, str] = {
    0: "IDLE",
    1: "DRYING",
    2: "COOLING",
}

# Afero mappings from res/raw/aferomap.json in Kenmore Smart v4.3.4 APK
AFERO_DEVICE_TYPES: dict[str, str] = {
    "ec208554-bb8c-4698-8751-95fb20cd2bd7": "Washer-2",
    "6ae307fa-deb5-477f-88fe-8a659f6f1704": "Dryer-2",
    "c7e7dcc2-a00a-41c8-8033-603601f05c9d": "Washer-3",
    "46bda61a-47ae-4086-8f6f-2330a221ce96": "Dryer-3",
    "fa844ed8-94ae-45e3-afcb-bac129efa52e": "RAC-1",
    "ab74259c-4599-4b1b-aebf-d2af70233457": "RAC-2",
    "db91086b-5f2d-41d5-af5f-e69b01b4c43d": "Refrigerator-2",
    "3b2629b3-53a7-48bc-8b11-921bb1884d45": "Dishwasher-1",
    "0cf47ae9-04fb-4f18-840e-c1a8e5f2a167": "WallOven-1",
}

AFERO_COMMON_ATTRS: dict[int, str] = {
    2: "gControlLock",
    3: "gOperationalBuzzerLevel",
    106: "gErrorCode",
    108: "gTotalCyclesCompleted",
    109: "gCycleEnergyConsumption",
    200: "gApplianceState",
    201: "gCycleName",
    202: "gCycleState",
    203: "gEstimatedTimeRemaining",
    204: "gRemoteStart",
    205: "gSmartGrid",
    206: "gDelayStartTime",
    50036: "gErrText",
    65005: "RSSIBars",
    65006: "wifiSteadyState",
}

AFERO_WASHER_ATTRS: dict[int, str] = {
    **AFERO_COMMON_ATTRS,
    150: "gCleanWasherNeeded",
    250: "gWasherCycleTemperature",
    251: "gSoilLevelSetting",
    252: "gSpinSpeedSetting",
}

AFERO_DRYER_ATTRS: dict[int, str] = {
    **AFERO_COMMON_ATTRS,
    150: "gAirFlowStatus",
    250: "gDryerCycleTemperature",
    251: "gDryLevelSetting",
    252: "gDryTimeSetting",
}


class KenmoreApiError(Exception):
    """Raised when a Kenmore / Ayla / Afero API request fails."""

    def __init__(self, message: str, status_code: int | None = None, body: Any = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.body = body


class KenmoreAuthError(KenmoreApiError):
    """Raised when authentication or token refresh fails."""


def parse_timestamp(value: Any) -> dt.datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        ts = value / 1000.0 if value > 1e12 else float(value)
        return dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc)
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return None
        if s.isdigit():
            return parse_timestamp(int(s))
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        for fmt in (None, "%a %b %d %H:%M:%S %Z %Y", "%Y-%m-%d-%H", "%Y-%m-%d"):
            try:
                parsed = (
                    dt.datetime.fromisoformat(s)
                    if fmt is None
                    else dt.datetime.strptime(s, fmt)
                )
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=dt.timezone.utc)
                return parsed
            except ValueError:
                continue
    return None


def is_token_expiring(expiration: Any, margin_seconds: int = 3600) -> bool:
    parsed = parse_timestamp(expiration)
    if parsed is None:
        return True
    return parsed <= dt.datetime.now(tz=dt.timezone.utc) + dt.timedelta(seconds=margin_seconds)


def calculate_app_fingerprint(android_id: str, email: str, auth_source: str = "SSO") -> str:
    payload = f"{android_id}{email}{APP_PACKAGE}{auth_source}".encode("utf-8")
    digest = hmac.new(FINGERPRINT_HMAC_KEY, payload, hashlib.sha256).digest()
    encoded = base64.b64encode(digest).decode("ascii")
    if len(encoded) > 32:
        return encoded[:FINGERPRINT_LENGTH]
    return encoded


def prop_value(prop_map: dict[str, Any], key: str) -> Any:
    entry = prop_map.get(key)
    if isinstance(entry, dict):
        return entry.get("value")
    return entry


def prop_str(prop_map: dict[str, Any], key: str) -> str | None:
    val = prop_value(prop_map, key)
    if val is None:
        return None
    s = str(val).strip()
    return s if s else None


def prop_int(prop_map: dict[str, Any], key: str) -> int | None:
    val = prop_value(prop_map, key)
    if val is None or isinstance(val, bool):
        return None
    try:
        return int(float(val))
    except (ValueError, TypeError):
        return None


def prop_bool(prop_map: dict[str, Any], key: str) -> bool | None:
    val = prop_value(prop_map, key)
    if val is None:
        return None
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return int(val) != 0
    if isinstance(val, str):
        low = val.strip().lower()
        if low in ("true", "1", "yes", "on"):
            return True
        if low in ("false", "0", "no", "off"):
            return False
    return None


def decode_enum(raw_val: Any, mapping: dict[int, str], fallback_prefix: str) -> str | None:
    if raw_val is None or raw_val == "":
        return None
    if isinstance(raw_val, bool):
        return str(raw_val)
    if isinstance(raw_val, int):
        return mapping.get(raw_val, f"{fallback_prefix}_{raw_val}")
    s = str(raw_val).strip()
    if not s:
        return None
    if s.isdigit():
        num = int(s)
        return mapping.get(num, f"{fallback_prefix}_{num}")
    return s


def format_minutes(minutes: int | None) -> str:
    if minutes is None or minutes < 0:
        return "--:--"
    h, m = divmod(minutes, 60)
    return f"{h}:{m:02d}"


def classify_device(device_type: str | None) -> str:
    if not device_type:
        return "unknown"
    low = device_type.lower()
    if low.startswith("washer"):
        return "washer"
    if low.startswith("dryer"):
        return "dryer"
    return low.split("-", 1)[0]


@dataclasses.dataclass(slots=True)
class ApplianceStatus:
    """Normalized status for a Kenmore Smart appliance."""

    mtom_id: str
    kind: str
    device_type: str
    name: str
    cloud_name: str | None
    model_number: str | None
    online: bool | None
    appliance_state: str | None
    cycle_state: str | None
    cycle_name: str | None
    time_remaining_minutes: int | None
    time_remaining_formatted: str
    delay_start_time: int | None
    control_lock: bool | None
    remote_start: bool | None
    error_code: str | None
    total_cycles_completed: int | None
    cycle_energy_consumption: Any
    temperature: str | None
    level_setting: str | None
    extra_setting: str | None
    clean_washer_needed: bool | None
    air_flow_status: Any
    rssi_bars: int | None
    wifi_steady_state: int | None
    modified_timestamp: str | None

    @property
    def ha_state(self) -> str:
        if self.online is False:
            return "offline"
        if self.appliance_state:
            return self.appliance_state.lower()
        return "unknown"

    @property
    def has_error(self) -> bool:
        return bool(
            self.error_code
            and self.error_code.upper() not in ("NO_ERROR", "NONE", "0", "ERROR_UNAVAILABLE")
        )


def _build_status_from_props(
    mtom_id: str,
    device_type: str,
    cloud_name: str | None,
    prop_map: dict[str, Any],
    online_override: bool | None = None,
    modified_raw: Any = None,
    name_override: str | None = None,
) -> ApplianceStatus:
    kind = classify_device(device_type)
    name = (
        name_override
        or prop_str(prop_map, "scProductName")
        or prop_str(prop_map, "productName")
        or f"Kenmore {kind.title()}"
    )
    model_number = prop_str(prop_map, "scProductModelNumber") or prop_str(
        prop_map, "productModelNumber"
    )
    online = online_override if online_override is not None else prop_bool(prop_map, "online")

    appliance_state = decode_enum(
        prop_value(prop_map, "gApplianceState"), AYLA_APPLIANCE_STATES, "STATE"
    )
    cycle_state_map = (
        AYLA_WASHER_CYCLE_STATES
        if kind == "washer"
        else (AYLA_DRYER_CYCLE_STATES if kind == "dryer" else {})
    )
    cycle_state = decode_enum(
        prop_value(prop_map, "gCycleState"), cycle_state_map, "CYCLE_STATE"
    )
    cycle_name = prop_str(prop_map, "gCycleName") or prop_str(prop_map, "lastCycleName")

    raw_err = prop_value(prop_map, "gErrorCode")
    if raw_err is None or raw_err == "":
        error_code = None
    elif str(raw_err).strip() in ("0", "NO_ERROR"):
        error_code = "NO_ERROR"
    elif str(raw_err).strip().isdigit():
        error_code = f"ERROR_{str(raw_err).strip()}"
    else:
        error_code = str(raw_err).strip()

    time_rem = prop_int(prop_map, "gEstimatedTimeRemaining")
    if appliance_state in ("OFF", "COMPLETE"):
        time_rem = 0

    clean_washer_needed: bool | None = None
    air_flow_status: Any = None
    if kind == "washer":
        temp = prop_str(prop_map, "gWasherCycleTemperature")
        level = prop_str(prop_map, "gSoilLevelSetting")
        extra = prop_str(prop_map, "gSpinSpeedSetting")
        clean_washer_needed = prop_bool(prop_map, "gCleanWasherNeeded")
    elif kind == "dryer":
        temp = prop_str(prop_map, "gDryerCycleTemperature")
        level = prop_str(prop_map, "gDryLevelSetting")
        extra = prop_str(prop_map, "gDryTimeSetting")
        air_flow_status = prop_value(prop_map, "gAirFlowStatus")
    else:
        temp = level = extra = None

    mod_ts_parsed = parse_timestamp(modified_raw)
    mod_ts = (
        mod_ts_parsed.isoformat()
        if mod_ts_parsed
        else (str(modified_raw) if modified_raw else None)
    )

    return ApplianceStatus(
        mtom_id=mtom_id,
        kind=kind,
        device_type=device_type,
        name=name,
        cloud_name=cloud_name,
        model_number=model_number,
        online=online,
        appliance_state=appliance_state,
        cycle_state=cycle_state,
        cycle_name=cycle_name,
        time_remaining_minutes=time_rem,
        time_remaining_formatted=format_minutes(time_rem),
        delay_start_time=prop_int(prop_map, "gDelayStartTime"),
        control_lock=prop_bool(prop_map, "gControlLock"),
        remote_start=prop_bool(prop_map, "gRemoteStart"),
        error_code=error_code,
        total_cycles_completed=prop_int(prop_map, "gTotalCyclesCompleted"),
        cycle_energy_consumption=prop_value(prop_map, "gCycleEnergyConsumption"),
        temperature=temp,
        level_setting=level,
        extra_setting=extra,
        clean_washer_needed=clean_washer_needed,
        air_flow_status=air_flow_status,
        rssi_bars=prop_int(prop_map, "RSSIBars"),
        wifi_steady_state=prop_int(prop_map, "wifiSteadyState"),
        modified_timestamp=mod_ts,
    )


def parse_appliance_status(state: dict[str, Any]) -> ApplianceStatus:
    """Parse a SmartCloud CurrentState payload."""
    prop_map = state.get("propertyValuesMap")
    if not isinstance(prop_map, dict):
        prop_map = {}
    return _build_status_from_props(
        mtom_id=str(state.get("mtoMId") or state.get("mtomId") or ""),
        device_type=str(state.get("deviceType") or "Unknown"),
        cloud_name=state.get("cloudName"),
        prop_map=prop_map,
        modified_raw=state.get("modifiedTimestamp"),
    )


def parse_ayla_device(device: dict[str, Any], properties: list[dict[str, Any]]) -> ApplianceStatus:
    """Parse an Ayla device and its properties.json payload."""
    prop_map: dict[str, Any] = {}
    latest_ts: dt.datetime | None = parse_timestamp(device.get("connected_at"))
    for item in properties:
        p = item.get("property") if isinstance(item, dict) else None
        if not isinstance(p, dict) or not p.get("name"):
            continue
        pname = str(p["name"])
        updated = p.get("data_updated_at")
        prop_map[pname] = {"name": pname, "value": p.get("value"), "timestamp": updated}
        if pname in ("gApplianceState", "gCycleState", "gErrorCode"):
            ts = parse_timestamp(updated)
            if ts and (latest_ts is None or ts > latest_ts):
                latest_ts = ts

    dsn = str(device.get("dsn") or "")
    device_type = str(device.get("oem_model") or device.get("model") or "Unknown")
    conn_status = str(device.get("connection_status") or "").strip().lower()
    online = True if conn_status == "online" else (False if conn_status == "offline" else None)

    return _build_status_from_props(
        mtom_id=dsn,
        device_type=device_type,
        cloud_name="Ayla",
        prop_map=prop_map,
        online_override=online,
        modified_raw=latest_ts.isoformat() if latest_ts else device.get("connected_at"),
    )


def parse_afero_device(device: dict[str, Any]) -> ApplianceStatus:
    """Parse an Afero device from /v1/accounts/{accountId}/devices."""
    profile_id = str(device.get("profileId") or "")
    profile = device.get("profile") or {}
    device_type = AFERO_DEVICE_TYPES.get(profile_id) or str(profile.get("deviceType") or "Unknown")
    kind = classify_device(device_type)
    attr_map = (
        AFERO_WASHER_ATTRS
        if kind == "washer"
        else (AFERO_DRYER_ATTRS if kind == "dryer" else AFERO_COMMON_ATTRS)
    )

    prop_map: dict[str, Any] = {}
    for attr in device.get("attributes") or []:
        if not isinstance(attr, dict):
            continue
        aid = attr.get("id")
        if aid in attr_map:
            name = attr_map[aid]
            prop_map[name] = {
                "name": name,
                "value": attr.get("value"),
                "timestamp": attr.get("updatedTimestamp"),
            }

    state = device.get("deviceState") or {}
    online = state.get("available") if isinstance(state.get("available"), bool) else state.get("connected")
    friendly = str(device.get("friendlyName") or "").strip() or None

    return _build_status_from_props(
        mtom_id=str(device.get("deviceId") or ""),
        device_type=device_type,
        cloud_name="Afero",
        prop_map=prop_map,
        online_override=bool(online) if online is not None else None,
        modified_raw=state.get("updatedTimestamp"),
        name_override=friendly,
    )


class KenmoreSmartClient:
    """Async client for SmartCloud auth plus Ayla and Afero device APIs."""

    def __init__(self, session: aiohttp.ClientSession, timeout: int = 30) -> None:
        self._session = session
        self._timeout = aiohttp.ClientTimeout(total=timeout)

    async def _http_json(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any] | None = None,
    ) -> Any:
        try:
            async with self._session.request(
                method, url, json=payload, headers=headers, timeout=self._timeout
            ) as resp:
                raw_text = await resp.text()
                try:
                    body: Any = await resp.json(content_type=None) if raw_text.strip() else {}
                except ValueError:
                    body = raw_text
                if resp.status >= 400:
                    err_cls = KenmoreAuthError if resp.status in (401, 403) else KenmoreApiError
                    raise err_cls(f"HTTP {resp.status} on {url}: {body}", status_code=resp.status, body=body)
                return body
        except aiohttp.ClientError as err:
            raise KenmoreApiError(f"Network error on {url}: {err}") from err

    async def _sc_request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        auth_header: str | None = None,
    ) -> Any:
        if auth_header is None:
            auth_header = (
                AUTH_HEADER_MULTIPROVIDER
                if "multiprovidersignin" in path
                else AUTH_HEADER_DEFAULT
            )
        return await self._http_json(
            method,
            SMARTCLOUD_BASE_URL + path.lstrip("/"),
            {
                "Content-Type": "application/json",
                "Authorization": auth_header,
                "Cache-Control": "no-cache",
                "Accept": "application/json",
            },
            payload,
        )

    async def authenticate(
        self,
        email: str,
        password: str,
        recaptcha_token: str | None = None,
    ) -> dict[str, Any]:
        try:
            resp = await self._sc_request(
                "POST",
                "account/v2/usermgt/authenticate",
                {
                    "email": email,
                    "password": password,
                    "recaptchaToken": recaptcha_token or None,
                },
            )
        except KenmoreApiError as err:
            if err.status_code in (400, 401, 403):
                raise KenmoreAuthError(str(err), err.status_code, err.body) from err
            raise
        if not isinstance(resp, dict) or not resp.get("authToken"):
            raise KenmoreAuthError(f"Authentication failed: {resp}")
        return resp

    async def refresh_auth_token(self, refresh_token: str) -> dict[str, Any]:
        try:
            resp = await self._sc_request(
                "POST",
                "account/v1/usermgt/refreshauthenticationtoken",
                {"refreshToken": refresh_token},
            )
        except KenmoreApiError as err:
            if err.status_code in (400, 401, 403):
                raise KenmoreAuthError(str(err), err.status_code, err.body) from err
            raise
        if not isinstance(resp, dict) or not resp.get("authToken"):
            raise KenmoreAuthError(f"Token refresh failed: {resp}")
        return resp

    async def multi_provider_signin(
        self,
        auth_token: str,
        email: str,
        android_id: str,
        auth_source: str = "SSO",
    ) -> dict[str, Any]:
        fingerprint = calculate_app_fingerprint(android_id, email, auth_source)
        resp = await self._sc_request(
            "POST",
            "account/v2/usermgt/multiprovidersignin",
            {"token": auth_token, "appFingerprint": fingerprint},
            auth_header=AUTH_HEADER_MULTIPROVIDER,
        )
        result: dict[str, Any] = {}
        now_ms = int(time.time() * 1000)
        for entry in (resp.get("providerSignIns") or []) if isinstance(resp, dict) else []:
            cloud = entry.get("cloudName")
            expires_in = entry.get("expires_in")
            exp_ms = None
            if isinstance(expires_in, (int, float)):
                delta_ms = int(expires_in) if expires_in > 1_000_000 else int(expires_in * 1000)
                exp_ms = now_ms + delta_ms
            if cloud == "Ayla":
                result["ayla_access_token"] = entry.get("access_token")
                result["ayla_token_expires_at"] = exp_ms
            elif cloud == "Afero":
                result["afero_access_token"] = entry.get("access_token")
                result["afero_account_id"] = entry.get("accountId")
                result["afero_token_expires_at"] = exp_ms
            elif cloud == "SmartCloud":
                result["sc_token"] = entry.get("access_token")
                result["sc_refresh_token"] = entry.get("refresh_token")
                result["sc_token_expires_at"] = exp_ms
        if not any(
            result.get(k) for k in ("ayla_access_token", "afero_access_token", "sc_token")
        ):
            raise KenmoreAuthError(f"No provider tokens returned by multiprovidersignin: {resp}")
        return result

    async def get_ayla_devices(self, ayla_token: str) -> list[dict[str, Any]]:
        data = await self._http_json(
            "GET",
            AYLA_BASE_URL + "apiv1/devices.json",
            {"Authorization": f"auth_token {ayla_token}", "Accept": "application/json"},
        )
        return data if isinstance(data, list) else []

    async def get_ayla_properties(self, dsn: str, ayla_token: str) -> list[dict[str, Any]]:
        data = await self._http_json(
            "GET",
            f"{AYLA_BASE_URL}apiv1/dsns/{dsn}/properties.json",
            {"Authorization": f"auth_token {ayla_token}", "Accept": "application/json"},
        )
        return data if isinstance(data, list) else []

    async def get_afero_devices(self, afero_token: str, account_id: str) -> list[dict[str, Any]]:
        data = await self._http_json(
            "GET",
            f"{AFERO_BASE_URL}v1/accounts/{account_id}/devices?expansions=state%2Cprofile%2Cattributes",
            {"Authorization": f"Bearer {afero_token}", "Accept": "application/json"},
        )
        return data if isinstance(data, list) else []
