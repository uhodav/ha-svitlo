"""Sensor platform for Svitlo Yeah integration."""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.components.sensor.const import SensorDeviceClass, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.const import EntityCategory, UnitOfEnergy
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api.dtek_address import AddressOutageKind
from .api.yasno_account import ZONES
from .bot_entity import BotEntity
from .const import DEVICE_MANUFACTURER, DOMAIN
from .coordinator.account import YasnoAccountCoordinator
from .coordinator.dtek_bot import BotMessage, DtekBotCoordinator, DtekBotStatus
from .coordinator.yasno import YasnoCoordinator
from .entity import IntegrationEntity
from .models import ConnectivityState

from homeassistant.helpers.restore_state import RestoreEntity
import datetime

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, kw_only=True)
class IntegrationSensorDescription(SensorEntityDescription):
    """Yasno Outages entity description."""

    val_func: Callable[[YasnoCoordinator], Any]
    available_func: Callable[[YasnoCoordinator], bool] | None = None
    attr_func: Callable[[YasnoCoordinator], dict[str, Any]] | None = None


SENSOR_TYPES: tuple[IntegrationSensorDescription, ...] = (
    IntegrationSensorDescription(
        key="electricity",
        translation_key="electricity",
        icon="mdi:transmission-tower",
        device_class=SensorDeviceClass.ENUM,
        options=[str(_.value) for _ in ConnectivityState],
        val_func=lambda coordinator: coordinator.current_state,
    ),
    IntegrationSensorDescription(
        key="current_day_status",
        translation_key="current_day_status",
        icon="mdi:calendar-today",
        device_class=SensorDeviceClass.ENUM,
        options=["ScheduleApplies", "EmergencyShutdowns", "NoOutages"],
        val_func=lambda coordinator: coordinator.current_day_status,
    ),
    IntegrationSensorDescription(
        key="next_outage_type",
        translation_key="next_outage_type",
        icon="mdi:alert-circle",
        device_class=SensorDeviceClass.ENUM,
        options=["Definite", "Emergency", "NotPlanned"],
        val_func=lambda coordinator: coordinator.next_outage_type,
    ),
    # Schedule and timing sensors
    IntegrationSensorDescription(
        key="schedule_updated_on",
        translation_key="schedule_updated_on",
        icon="mdi:update",
        device_class=SensorDeviceClass.TIMESTAMP,
        val_func=lambda coordinator: coordinator.schedule_updated_on,
    ),
    IntegrationSensorDescription(
        key="schedule_data_changed_on",
        translation_key="schedule_data_changed_on",
        icon="mdi:calendar-edit",
        device_class=SensorDeviceClass.TIMESTAMP,
        val_func=lambda coordinator: coordinator.schedule_data_changed_on,
    ),
    IntegrationSensorDescription(
        key="next_planned_outage",
        translation_key="next_planned_outage",
        icon="mdi:calendar-remove",
        device_class=SensorDeviceClass.TIMESTAMP,
        val_func=lambda coordinator: coordinator.next_planned_outage,
    ),
    IntegrationSensorDescription(
        key="next_connectivity",
        translation_key="next_connectivity",
        icon="mdi:calendar-check",
        device_class=SensorDeviceClass.TIMESTAMP,
        val_func=lambda coordinator: coordinator.next_connectivity,
    ),
    IntegrationSensorDescription(
        key="next_planned_reconnection",
        translation_key="next_planned_reconnection",
        icon="mdi:calendar-check",
        device_class=SensorDeviceClass.TIMESTAMP,
        val_func=lambda coordinator: coordinator.next_planned_reconnection,
    ),
    # Time detail sensors
    IntegrationSensorDescription(
        key="next_planned_outage_start_time",
        translation_key="next_planned_outage_start_time",
        icon="mdi:clock-start",
        val_func=lambda coordinator: coordinator.next_planned_outage_start_time,
    ),
    IntegrationSensorDescription(
        key="next_planned_outage_end_time",
        translation_key="next_planned_outage_end_time",
        icon="mdi:clock-end",
        val_func=lambda coordinator: coordinator.next_planned_outage_end_time,
    ),
    # Duration and countdown sensors
    IntegrationSensorDescription(
        key="next_planned_outage_duration",
        translation_key="next_planned_outage_duration",
        icon="mdi:timer",
        native_unit_of_measurement="min",
        val_func=lambda coordinator: coordinator.next_planned_outage_duration,
    ),
    IntegrationSensorDescription(
        key="time_until_connectivity",
        translation_key="time_until_connectivity",
        icon="mdi:clock-outline",
        val_func=lambda coordinator: coordinator.time_until_connectivity,
    ),

    IntegrationSensorDescription(
        key="time_until_outage",
        translation_key="time_until_outage",
        icon="mdi:clock-alert-outline",
        val_func=lambda coordinator: coordinator.time_until_outage,
    ),
    IntegrationSensorDescription(
        key="last_schedule_request",
        translation_key="last_schedule_request",
        icon="mdi:clock",
        val_func=lambda coordinator: _format_last_schedule_request(getattr(coordinator, "last_schedule_request_time", None)),
    ),
)


def _address_attributes(coordinator: YasnoCoordinator) -> dict[str, Any]:
    """Details of the outage of the house."""
    outage = coordinator.address_outage
    api = coordinator.address_api
    return {
        "street": api.street,
        "house": api.house,
        "reason": outage.reason if outage else None,
        "start": outage.start if outage else None,
        "end": outage.end if outage else None,
        "type": outage.type if outage else None,
        "groups": list(outage.groups) if outage else [],
        "dtek_updated_on": api.get_updated_on(),
        "last_success": api.last_success,
        # No answer of the website for a long time: shown as no outage
        "stale": coordinator.address_stale,
        "captcha_since": api.captcha_since,
        "next_request": api.retry_after,
    }


def _address_available(coordinator: YasnoCoordinator) -> bool:
    """Return whether the address has data (and its CSRF pair is accepted)."""
    return coordinator.address_outage is not None


def _address_value(coordinator: YasnoCoordinator, field: str) -> Any:
    """Return a field of the outage of the house."""
    outage = coordinator.address_outage
    return getattr(outage, field) if outage else None


# Created only when the entry has the address of the DTEK website
ADDRESS_SENSOR_TYPES: tuple[IntegrationSensorDescription, ...] = (
    IntegrationSensorDescription(
        key="address_outage",
        translation_key="address_outage",
        icon="mdi:home-lightning-bolt",
        device_class=SensorDeviceClass.ENUM,
        options=[str(_.value) for _ in AddressOutageKind],
        val_func=lambda coordinator: _address_value(coordinator, "kind"),
        available_func=_address_available,
        attr_func=_address_attributes,
    ),
    IntegrationSensorDescription(
        key="address_outage_start",
        translation_key="address_outage_start",
        icon="mdi:home-clock",
        device_class=SensorDeviceClass.TIMESTAMP,
        val_func=lambda coordinator: _address_value(coordinator, "start"),
        available_func=_address_available,
    ),
    IntegrationSensorDescription(
        key="address_outage_end",
        translation_key="address_outage_end",
        icon="mdi:home-clock-outline",
        device_class=SensorDeviceClass.TIMESTAMP,
        val_func=lambda coordinator: _address_value(coordinator, "end"),
        available_func=_address_available,
    ),
)


@dataclass(frozen=True, kw_only=True)
class AccountSensorDescription(SensorEntityDescription):
    """Sensor of the personal account of Yasno."""

    val_func: Callable[[YasnoAccountCoordinator], Any]
    attr_func: Callable[[YasnoAccountCoordinator], dict[str, Any]] | None = None


def _account_attributes(coordinator: YasnoAccountCoordinator) -> dict[str, Any]:
    """Address of the account and its flags."""
    api = coordinator.api
    address = api.address
    return {
        "account_number": api.number,
        "address": address.text if address else None,
        **api.debt_details,
        "last_success": api.last_success,
    }


def _readings_attributes(coordinator: YasnoAccountCoordinator) -> dict[str, Any]:
    """All zones of the last meter readings with their date."""
    names = {zone: option for option, zone in ZONES.items()}
    return {
        **{
            names.get(zone, zone): value
            for zone, value in coordinator.api.last_readings.items()
        },
        **coordinator.api.last_readings_info,
    }


ACCOUNT_SENSOR_TYPES: tuple[AccountSensorDescription, ...] = (
    AccountSensorDescription(
        key="account_balance",
        translation_key="account_balance",
        icon="mdi:cash",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="UAH",
        suggested_display_precision=2,
        val_func=lambda coordinator: coordinator.api.balance,
        attr_func=_account_attributes,
    ),
    AccountSensorDescription(
        key="account_recommended_amount",
        translation_key="account_recommended_amount",
        icon="mdi:cash-check",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="UAH",
        suggested_display_precision=2,
        val_func=lambda coordinator: coordinator.api.recommended_amount,
        attr_func=lambda coordinator: {
            "amounts": coordinator.api.recommended_amounts
        },
    ),
    AccountSensorDescription(
        key="account_next_accrual",
        translation_key="account_next_accrual",
        icon="mdi:calendar-month",
        device_class=SensorDeviceClass.TIMESTAMP,
        val_func=lambda coordinator: coordinator.api.next_accrual[0],
        attr_func=lambda coordinator: {"end": coordinator.api.next_accrual[1]},
    ),
    AccountSensorDescription(
        key="account_readings_date",
        translation_key="account_readings_date",
        icon="mdi:counter",
        device_class=SensorDeviceClass.TIMESTAMP,
        val_func=lambda coordinator: coordinator.api.last_readings_info["date"],
        attr_func=_readings_attributes,
    ),
)


def _meter_description(option: str, zone: str) -> AccountSensorDescription:
    """Sensor of the last meter reading of one zone."""
    return AccountSensorDescription(
        key=f"account_meter_{option}",
        translation_key=f"account_meter_{option}",
        icon="mdi:meter-electric",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=0,
        val_func=lambda coordinator: coordinator.api.last_readings.get(zone),
    )


METER_SENSOR_TYPES: tuple[AccountSensorDescription, ...] = tuple(
    _meter_description(option, zone) for option, zone in ZONES.items()
)


class AccountSensor(CoordinatorEntity[YasnoAccountCoordinator], SensorEntity):
    """Sensor of the personal account of Yasno (its own device)."""

    _attr_has_entity_name = True
    entity_description: AccountSensorDescription

    def __init__(
        self,
        coordinator: YasnoAccountCoordinator,
        entity_description: AccountSensorDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self.entity_description = entity_description
        self._attr_unique_id = (
            f"{coordinator.config_entry.entry_id}-{entity_description.key}"
        )
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{coordinator.config_entry.entry_id}-account")},
            translation_key="account",
            translation_placeholders={"account": coordinator.number},
            manufacturer=DEVICE_MANUFACTURER,
            model="Yasno",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def available(self) -> bool:
        """The last answers are kept: available once there is data."""
        return self.coordinator.api.debt is not None or super().available

    @property
    def native_value(self) -> Any:
        """Return the state of the sensor."""
        return self.entity_description.val_func(self.coordinator)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the attributes of the sensor."""
        if self.entity_description.attr_func is None:
            return None
        return self.entity_description.attr_func(self.coordinator)


def _account_entities(
    hass: HomeAssistant, config_entry: ConfigEntry, coordinator: YasnoCoordinator
) -> list[SensorEntity]:
    """Sensors of the personal account; removes them without the account."""
    account = coordinator.account_coordinator
    descriptions = ACCOUNT_SENSOR_TYPES + METER_SENSOR_TYPES
    registry = er.async_get(hass)
    keep: set[str] = set()
    if account is not None:
        keep = {description.key for description in ACCOUNT_SENSOR_TYPES}
        if account.api.debt is not None:
            # Meter sensors only for the zones of the meter of the account
            zones = set(account.api.last_readings)
            keep |= {
                f"account_meter_{option}"
                for option, zone in ZONES.items()
                if zone in zones
            }
        else:
            # No answer yet: keep the meter sensors created before
            keep |= {
                description.key
                for description in METER_SENSOR_TYPES
                if registry.async_get_entity_id(
                    "sensor", DOMAIN, f"{config_entry.entry_id}-{description.key}"
                )
            }
    for description in descriptions:
        if description.key in keep:
            continue
        unique_id = f"{config_entry.entry_id}-{description.key}"
        if entity_id := registry.async_get_entity_id("sensor", DOMAIN, unique_id):
            registry.async_remove(entity_id)
    if account is None:
        return []
    return [
        AccountSensor(account, description)
        for description in descriptions
        if description.key in keep
    ]


@dataclass(frozen=True, kw_only=True)
class BotSensorDescription(SensorEntityDescription):
    """Sensor of the Telegram bot of DTEK."""

    val_func: Callable[[DtekBotCoordinator], Any]
    attr_func: Callable[[DtekBotCoordinator], dict[str, Any]] | None = None
    # Hidden while the last answer about outages is too old
    needs_fresh: bool = False


def _bot_outage_state(coordinator: DtekBotCoordinator) -> str | None:
    """Kind of the outage of the house; None when the bot did not tell."""
    if coordinator.outage:
        return coordinator.outage.kind.value
    return AddressOutageKind.NORMAL.value if coordinator.no_outages else None


def _bot_request_state(coordinator: DtekBotCoordinator) -> str | None:
    """State of the request: open, done or none."""
    request = coordinator.request
    if request is None:
        return None
    if request.open:
        return "open"
    return "done" if request.number else "none"


def _bot_outage_attributes(coordinator: DtekBotCoordinator) -> dict[str, Any]:
    """Attributes of the outage of the house by the bot."""
    outage = coordinator.outage
    return {
        "address": coordinator.address,
        "reason": outage.reason if outage else None,
        "start": outage.start if outage else None,
        "end": outage.end if outage else None,
        "other_addresses": coordinator.other_addresses,
        "last_reply": coordinator.last_reply,
        "last_success": coordinator.last_success,
    }


def _message_attributes(message: BotMessage | None) -> dict[str, Any]:
    """Text and time of a message of the bot."""
    return {
        "message": message.text if message else None,
        "message_date": message.date if message else None,
    }


BOT_SENSOR_TYPES: tuple[BotSensorDescription, ...] = (
    BotSensorDescription(
        key="bot_outage",
        translation_key="bot_outage",
        icon="mdi:home-lightning-bolt",
        device_class=SensorDeviceClass.ENUM,
        options=[kind.value for kind in AddressOutageKind],
        val_func=_bot_outage_state,
        attr_func=_bot_outage_attributes,
        needs_fresh=True,
    ),
    BotSensorDescription(
        key="bot_outage_start",
        translation_key="bot_outage_start",
        icon="mdi:clock-start",
        device_class=SensorDeviceClass.TIMESTAMP,
        val_func=lambda c: c.outage.start if c.outage else None,
        needs_fresh=True,
    ),
    BotSensorDescription(
        key="bot_outage_end",
        translation_key="bot_outage_end",
        icon="mdi:clock-end",
        device_class=SensorDeviceClass.TIMESTAMP,
        val_func=lambda c: c.outage.end if c.outage else None,
        needs_fresh=True,
    ),
    BotSensorDescription(
        key="bot_request",
        translation_key="bot_request",
        icon="mdi:clipboard-text-clock",
        device_class=SensorDeviceClass.ENUM,
        options=["open", "done", "none"],
        val_func=_bot_request_state,
        attr_func=lambda c: {
            "number": c.request.number if c.request else None,
            "status": c.request.status if c.request else None,
            "address": c.request.address if c.request else None,
            "created": c.request.created if c.request else None,
            **_message_attributes(c.request_message),
        },
    ),
    BotSensorDescription(
        key="bot_last_message",
        translation_key="bot_last_message",
        icon="mdi:message-text-clock",
        device_class=SensorDeviceClass.TIMESTAMP,
        val_func=lambda c: c.last_message.date if c.last_message else None,
        attr_func=lambda c: _message_attributes(c.last_message),
    ),
    BotSensorDescription(
        key="bot_status",
        translation_key="bot_status",
        icon="mdi:robot",
        device_class=SensorDeviceClass.ENUM,
        entity_category=EntityCategory.DIAGNOSTIC,
        options=[status.value for status in DtekBotStatus],
        val_func=lambda c: c.status.value,
        attr_func=lambda c: {"last_success": c.last_success},
    ),
)


class BotSensor(BotEntity, SensorEntity):
    """Sensor of the Telegram bot of DTEK."""

    entity_description: BotSensorDescription

    def __init__(
        self, coordinator: DtekBotCoordinator, description: BotSensorDescription
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def available(self) -> bool:
        """One failed question changes nothing: the last answer is kept."""
        return not (self.entity_description.needs_fresh and self.coordinator.is_stale)

    @property
    def native_value(self) -> Any:
        """Return the state of the sensor."""
        return self.entity_description.val_func(self.coordinator)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the attributes of the sensor."""
        if self.entity_description.attr_func is None:
            return None
        return self.entity_description.attr_func(self.coordinator)


def _bot_entities(
    hass: HomeAssistant, config_entry: ConfigEntry, coordinator: YasnoCoordinator
) -> list[SensorEntity]:
    """Sensors of the bot of DTEK; removes them without the bot."""
    bot = coordinator.bot_coordinator
    if bot is not None:
        return [BotSensor(bot, description) for description in BOT_SENSOR_TYPES]
    registry = er.async_get(hass)
    for description in BOT_SENSOR_TYPES:
        unique_id = f"{config_entry.entry_id}-{description.key}"
        if entity_id := registry.async_get_entity_id("sensor", DOMAIN, unique_id):
            registry.async_remove(entity_id)
    return []


def _format_last_schedule_request(dt_str):
    if not dt_str:
        return None
    try:
        dt = datetime.datetime.fromisoformat(dt_str)
        return dt.strftime("%d.%m.%Y %H:%M")
    except Exception:
        return dt_str

# Sensor for last schedule request time

# Сенсор времени последнего обновления графика
class LastScheduleRequestSensor(SensorEntity, RestoreEntity):
    _attr_name = "Last Schedule Request"
    _attr_icon = "mdi:clock"
    _attr_unique_id = "last_schedule_request"
    _attr_should_poll = False
    _attr_entity_registry_enabled_default = True
    _attr_entity_category = None

    def __init__(self, coordinator: YasnoCoordinator):
        super().__init__()
        self._coordinator = coordinator
        self._attr_native_value = None
        self._unsub = None

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        # Подписка на обновления coordinator
        if hasattr(self._coordinator, "async_add_listener"):
            self._unsub = self._coordinator.async_add_listener(self._handle_refresh)

    async def async_will_remove_from_hass(self):
        if self._unsub:
            self._unsub()
        await super().async_will_remove_from_hass()

    def _handle_refresh(self):
        self._attr_native_value = datetime.datetime.now().isoformat()
        self.async_write_ha_state()

    @property
    def state(self):
        return self._attr_native_value


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the sensor platform."""
    LOGGER.debug("Setup new sensor: %s", config_entry)
    coordinator: YasnoCoordinator = config_entry.runtime_data
    descriptions = SENSOR_TYPES
    if coordinator.address_api is not None:
        descriptions += ADDRESS_SENSOR_TYPES
    else:
        # The address was removed in the options: remove its sensors
        registry = er.async_get(hass)
        for description in ADDRESS_SENSOR_TYPES:
            unique_id = f"{config_entry.entry_id}-{coordinator.group}-{description.key}"
            if entity_id := registry.async_get_entity_id("sensor", DOMAIN, unique_id):
                registry.async_remove(entity_id)
    entities = [
        IntegrationSensor(coordinator, description) for description in descriptions
    ]
    entities.append(LastScheduleRequestSensor(coordinator))
    entities.extend(_account_entities(hass, config_entry, coordinator))
    entities.extend(_bot_entities(hass, config_entry, coordinator))
    async_add_entities(entities)


class IntegrationSensor(IntegrationEntity, SensorEntity):
    """Implementation of sensor entity."""

    entity_description: IntegrationSensorDescription

    def __init__(
        self,
        coordinator: YasnoCoordinator,
        entity_description: IntegrationSensorDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self.entity_description = entity_description
        self._attr_unique_id = (
            f"{coordinator.config_entry.entry_id}-"
            f"{coordinator.group}-"
            f"{self.entity_description.key}"
        )

    @property
    def available(self) -> bool:
        """Address sensors need the data of the address."""
        available_func = self.entity_description.available_func
        if available_func is not None and not available_func(self.coordinator):
            return False
        return super().available

    @property
    def native_value(self) -> str | None:
        """Return the state of the sensor."""
        return self.entity_description.val_func(self.coordinator)

    @property
    def icon(self) -> str | None:
        """Return the icon of the sensor."""
        # Dynamic icons for electricity sensor
        if self.entity_description.key == "electricity":
            state = self.native_value
            if state == ConnectivityState.STATE_NORMAL.value:
                return "mdi:transmission-tower"
            if state == ConnectivityState.STATE_PLANNED_OUTAGE.value:
                return "mdi:transmission-tower-off"
            if state == ConnectivityState.STATE_EMERGENCY.value:
                return "mdi:alert-octagon"

        return self.entity_description.icon

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return additional attributes for the electricity sensor."""
        if self.entity_description.attr_func is not None:
            return self.entity_description.attr_func(self.coordinator)
        if self.entity_description.key != "electricity":
            return None

        # Get the current event to provide additional context
        current_event = self.coordinator.get_current_event()
        return {
            "event_type": current_event.description if current_event else None,
            "event_start": current_event.start if current_event else None,
            "event_end": current_event.end if current_event else None,
            "supported_states": self.options,
            # Source of the schedule of each day: yasno / dtek / known
            "schedule_sources": dict(getattr(self.coordinator.api, "day_sources", {})),
        }
