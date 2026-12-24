"""Common entity of the Telegram bot of DTEK (its own device)."""

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DEVICE_MANUFACTURER, DOMAIN
from .coordinator.dtek_bot import DtekBotCoordinator


class BotEntity(CoordinatorEntity[DtekBotCoordinator]):
    """Entity with the data of the bot of DTEK."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: DtekBotCoordinator, key: str) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        entry_id = coordinator.config_entry.entry_id
        self._attr_unique_id = f"{entry_id}-{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry_id}-dtek_bot")},
            translation_key="dtek_bot",
            manufacturer=DEVICE_MANUFACTURER,
            model="Telegram",
            entry_type=DeviceEntryType.SERVICE,
        )
