"""Sensor platform for Kenmore Smart."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import KenmoreSmartConfigEntry
from .api import ApplianceStatus
from .const import DOMAIN
from .coordinator import KenmoreSmartCoordinator


@dataclass(frozen=True, kw_only=True)
class KenmoreSensorDescription(SensorEntityDescription):
    """Description of a Kenmore Smart sensor."""

    value_fn: Callable[[ApplianceStatus], Any]
    attrs_fn: Callable[[ApplianceStatus], dict[str, Any]] | None = None
    supported_fn: Callable[[ApplianceStatus], bool] = lambda _: True


def _main_attrs(status: ApplianceStatus) -> dict[str, Any]:
    attrs: dict[str, Any] = {
        "mtom_id": status.mtom_id,
        "device_type": status.device_type,
        "cloud_name": status.cloud_name,
        "model_number": status.model_number,
        "online": status.online,
        "appliance_state": status.appliance_state,
        "cycle_state": status.cycle_state,
        "cycle_name": status.cycle_name,
        "time_remaining_minutes": status.time_remaining_minutes,
        "time_remaining_formatted": status.time_remaining_formatted,
        "delay_start_time": status.delay_start_time,
        "control_lock": status.control_lock,
        "remote_start": status.remote_start,
        "error_code": status.error_code,
        "temperature": status.temperature,
        "cycle_energy_consumption": status.cycle_energy_consumption,
        "wifi_steady_state": status.wifi_steady_state,
        "rssi_bars": status.rssi_bars,
        "last_updated": status.modified_timestamp,
    }
    if status.kind == "washer":
        attrs["soil_level"] = status.level_setting
        attrs["spin_speed"] = status.extra_setting
        attrs["clean_washer_needed"] = status.clean_washer_needed
    elif status.kind == "dryer":
        attrs["dry_level"] = status.level_setting
        attrs["dry_time"] = status.extra_setting
        attrs["air_flow_status"] = status.air_flow_status
    return attrs


SENSORS: tuple[KenmoreSensorDescription, ...] = (
    KenmoreSensorDescription(
        key="state",
        translation_key="state",
        value_fn=lambda s: s.ha_state,
        attrs_fn=_main_attrs,
    ),
    KenmoreSensorDescription(
        key="cycle_state",
        translation_key="cycle_state",
        value_fn=lambda s: s.cycle_state.lower() if s.cycle_state else "idle",
    ),
    KenmoreSensorDescription(
        key="cycle_name",
        translation_key="cycle_name",
        value_fn=lambda s: s.cycle_name,
    ),
    KenmoreSensorDescription(
        key="time_remaining",
        translation_key="time_remaining",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        value_fn=lambda s: s.time_remaining_minutes,
        attrs_fn=lambda s: {"formatted": s.time_remaining_formatted},
    ),
    KenmoreSensorDescription(
        key="total_cycles",
        translation_key="total_cycles",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.total_cycles_completed,
    ),
    KenmoreSensorDescription(
        key="error_code",
        translation_key="error_code",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.error_code or "NO_ERROR",
    ),
    KenmoreSensorDescription(
        key="air_flow_status",
        translation_key="air_flow_status",
        entity_category=EntityCategory.DIAGNOSTIC,
        supported_fn=lambda s: s.kind == "dryer",
        value_fn=lambda s: s.air_flow_status,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KenmoreSmartConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Kenmore Smart sensors."""
    coordinator = entry.runtime_data
    entities: list[KenmoreSmartSensorEntity] = []
    for mtom_id, status in coordinator.data.items():
        for description in SENSORS:
            if description.supported_fn(status):
                entities.append(KenmoreSmartSensorEntity(coordinator, mtom_id, description))
    async_add_entities(entities)


class KenmoreSmartSensorEntity(CoordinatorEntity[KenmoreSmartCoordinator], SensorEntity):
    """Representation of a Kenmore Smart sensor."""

    _attr_has_entity_name = True
    entity_description: KenmoreSensorDescription

    def __init__(
        self,
        coordinator: KenmoreSmartCoordinator,
        mtom_id: str,
        description: KenmoreSensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self._mtom_id = mtom_id
        self.entity_description = description
        self._attr_unique_id = f"{mtom_id}_{description.key}"

    @property
    def _status(self) -> ApplianceStatus | None:
        return self.coordinator.data.get(self._mtom_id)

    @property
    def device_info(self) -> DeviceInfo:
        status = self._status
        return DeviceInfo(
            identifiers={(DOMAIN, self._mtom_id)},
            name=status.name if status else f"Kenmore {self._mtom_id[-6:]}",
            manufacturer="Kenmore",
            model=status.model_number or status.device_type if status else None,
        )

    @property
    def icon(self) -> str | None:
        status = self._status
        if self.entity_description.key == "time_remaining":
            return "mdi:timer-outline"
        if self.entity_description.key == "state" and status:
            if status.kind == "washer":
                return "mdi:washing-machine"
            if status.kind == "dryer":
                return "mdi:tumble-dryer"
        return None

    @property
    def available(self) -> bool:
        return super().available and self._status is not None

    @property
    def native_value(self) -> Any:
        status = self._status
        if status is None:
            return None
        return self.entity_description.value_fn(status)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        status = self._status
        if status is None or self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(status)
