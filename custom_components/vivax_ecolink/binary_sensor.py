"""Binary sensors exposed by VIVAX EcoLink."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import VivaxCoordinator
from .entity import VivaxEntity
from .models import VivaxTelemetry


@dataclass(frozen=True, kw_only=True)
class VivaxBinarySensorDescription(BinarySensorEntityDescription):
    """Describe one telemetry-backed binary sensor."""

    value_fn: Callable[[VivaxTelemetry], bool | None]


DESCRIPTIONS = (
    VivaxBinarySensorDescription(
        key="fault",
        translation_key="fault",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=lambda data: data.error_code != "none",
    ),
    VivaxBinarySensorDescription(
        key="defrost",
        translation_key="defrost",
        icon="mdi:snowflake-melt",
        value_fn=lambda data: data.defrost_active,
    ),
    VivaxBinarySensorDescription(
        key="water_pump",
        translation_key="water_pump",
        device_class=BinarySensorDeviceClass.RUNNING,
        icon="mdi:pump",
        value_fn=lambda data: data.water_pump_running,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up all verified VIVAX binary sensors."""
    coordinator: VivaxCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        VivaxBinarySensor(coordinator, description) for description in DESCRIPTIONS
    )


class VivaxBinarySensor(VivaxEntity, BinarySensorEntity):
    """One VIVAX telemetry binary sensor."""

    entity_description: VivaxBinarySensorDescription

    def __init__(
        self,
        coordinator: VivaxCoordinator,
        description: VivaxBinarySensorDescription,
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        """Return the latest decoded boolean state."""
        return self.entity_description.value_fn(self.coordinator.data)
