"""Binary sensor platform for Kenmore Smart."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import KenmoreSmartConfigEntry
from .api import ApplianceStatus
from .const import DOMAIN
from .coordinator import KenmoreSmartCoordinator


@dataclass(frozen=True, kw_only=True)
class KenmoreBinarySensorDescription(BinarySensorEntityDescription):
    """Description of a Kenmore Smart binary sensor."""

    value_fn: Callable[[ApplianceStatus], bool | None]
    supported_fn: Callable[[ApplianceStatus], bool] = lambda _: True


BINARY_SENSORS: tuple[KenmoreBinarySensorDescription, ...] = (
    KenmoreBinarySensorDescription(
        key="online",
        translation_key="online",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.online,
    ),
    KenmoreBinarySensorDescription(
        key="error",
        translation_key="error",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=lambda s: s.has_error,
    ),
    KenmoreBinarySensorDescription(
        key="control_lock",
        translation_key="control_lock",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.control_lock,
    ),
    KenmoreBinarySensorDescription(
        key="remote_start",
        translation_key="remote_start",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.remote_start,
    ),
    KenmoreBinarySensorDescription(
        key="clean_washer_needed",
        translation_key="clean_washer_needed",
        device_class=BinarySensorDeviceClass.PROBLEM,
        supported_fn=lambda s: s.kind == "washer",
        value_fn=lambda s: s.clean_washer_needed,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KenmoreSmartConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Kenmore Smart binary sensors."""
    coordinator = entry.runtime_data
    entities: list[KenmoreSmartBinarySensorEntity] = []
    for mtom_id, status in coordinator.data.items():
        for description in BINARY_SENSORS:
            if description.supported_fn(status):
                entities.append(KenmoreSmartBinarySensorEntity(coordinator, mtom_id, description))
    async_add_entities(entities)


class KenmoreSmartBinarySensorEntity(
    CoordinatorEntity[KenmoreSmartCoordinator], BinarySensorEntity
):
    """Representation of a Kenmore Smart binary sensor."""

    _attr_has_entity_name = True
    entity_description: KenmoreBinarySensorDescription

    def __init__(
        self,
        coordinator: KenmoreSmartCoordinator,
        mtom_id: str,
        description: KenmoreBinarySensorDescription,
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
    def available(self) -> bool:
        return super().available and self._status is not None

    @property
    def is_on(self) -> bool | None:
        status = self._status
        if status is None:
            return None
        return self.entity_description.value_fn(status)
