"""Init file for Svitlo Yeah integration."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from homeassistant.const import ATTR_RESTORED, STATE_UNKNOWN, Platform
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er

from .const import (
    CONF_ACCOUNT_ID,
    CONF_ACCOUNT_NUMBER,
    CONF_BOT_TOKEN,
    CONF_GROUP,
    CONF_MIGRATED_FROM,
    CONF_PROVIDER_TYPE,
    DOMAIN,
    LEGACY_BUTTON_UNIQUE_ID,
    LEGACY_WEBSITE_KEYS,
    LEGACY_WEBSITE_SENSORS,
    OLD_DOMAIN,
    PROVIDER_TYPE_YASNO,
)
from .coordinator.account import YasnoAccountCoordinator
from .coordinator.dtek_bot import DtekBotCoordinator
from .coordinator.yasno import YasnoCoordinator
from .services import async_setup_services

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.typing import ConfigType

LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.CALENDAR, Platform.SENSOR, Platform.BUTTON]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:  # noqa: ARG001
    """Register the actions of the integration."""
    async_setup_services(hass)
    return True


async def async_migrate_entry(hass: HomeAssistant, config_entry: ConfigEntry) -> bool:
    """Migrate old entry."""
    LOGGER.info("Migrating config entry from version %s", config_entry.version)

    if config_entry.version == 1:
        # No migration needed for version 1
        return True

    # If we get here, it means the config entry is from a newer version
    # than we know how to handle, which shouldn't happen in normal operation
    LOGGER.warning("Unknown config entry version %s", config_entry.version)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up a new entry."""
    LOGGER.info("Setup entry: %s", entry)

    provider_type = entry.options.get(
        CONF_PROVIDER_TYPE,
        entry.data.get(CONF_PROVIDER_TYPE, PROVIDER_TYPE_YASNO),
    )

    # Only Kyiv (Yasno + DTEK website copy) is supported
    if provider_type != PROVIDER_TYPE_YASNO:
        LOGGER.error(
            "Provider %s is not supported anymore, only Kyiv. "
            "Delete the entry and add it again",
            provider_type,
        )
        return False

    if entry.data.get(CONF_MIGRATED_FROM):
        await _async_migrate_from_old_domain(hass, entry)

    _remove_website_leftovers(hass, entry)

    coordinator = YasnoCoordinator(hass, entry)

    await coordinator.async_config_entry_first_refresh()

    # Personal account of Yasno (optional): its failure does not stop the entry
    if entry.data.get(CONF_ACCOUNT_NUMBER):
        account = YasnoAccountCoordinator(hass, entry)
        await account.async_refresh()
        coordinator.account_coordinator = account
        if account.api.account_id and not entry.data.get(CONF_ACCOUNT_ID):
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_ACCOUNT_ID: account.api.account_id}
            )

    # Telegram bot of DTEK (optional): the first question is asked in the
    # background, its answer takes up to a minute
    if entry.data.get(CONF_BOT_TOKEN):
        coordinator.bot_coordinator = DtekBotCoordinator(hass, entry)

    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    if coordinator.bot_coordinator is not None:
        coordinator.bot_coordinator.async_start()
        entry.async_create_background_task(
            hass,
            coordinator.bot_coordinator.async_refresh(),
            f"{DOMAIN} DTEK bot first question",
        )
    entry.async_on_unload(entry.add_update_listener(async_reload_entry))
    return True


def _remove_website_leftovers(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete the cookies and the sensors of the DTEK website (before 0.11.0)."""
    if any(key in entry.data for key in LEGACY_WEBSITE_KEYS):
        hass.config_entries.async_update_entry(
            entry,
            data={k: v for k, v in entry.data.items() if k not in LEGACY_WEBSITE_KEYS},
        )
    registry = er.async_get(hass)
    group = entry.options.get(CONF_GROUP, entry.data.get(CONF_GROUP))
    for key in LEGACY_WEBSITE_SENSORS:
        unique_id = f"{entry.entry_id}-{group}-{key}"
        if entity_id := registry.async_get_entity_id("sensor", DOMAIN, unique_id):
            registry.async_remove(entity_id)


def _new_unique_id(unique_id: str, old_entry_id: str, entry: ConfigEntry) -> str:
    """unique_id of a moved entity in this entry."""
    if unique_id.startswith(f"{old_entry_id}-"):
        return entry.entry_id + unique_id[len(old_entry_id) :]
    if unique_id == LEGACY_BUTTON_UNIQUE_ID:
        return f"{entry.entry_id}-{entry.data.get(CONF_GROUP)}-update_schedule"
    return unique_id


async def _async_migrate_from_old_domain(
    hass: HomeAssistant, entry: ConfigEntry
) -> None:
    """
    Move the entities of the old "svitlo" entry to this entry.

    The entity ids (and so history, automations and dashboards) stay. Entities
    can be moved only while the old integration does not run them: its code is
    removed or its entry is disabled.
    """
    old_entry_id = entry.data[CONF_MIGRATED_FROM]
    registry = er.async_get(hass)
    blocked = []
    for old in er.async_entries_for_config_entry(registry, old_entry_id):
        state = hass.states.get(old.entity_id)
        if state is not None and state.state != STATE_UNKNOWN:
            if not state.attributes.get(ATTR_RESTORED):
                blocked.append(old.entity_id)
                continue
            # Placeholder state of an entity whose integration is not loaded
            hass.states.async_remove(old.entity_id)

        new_unique_id = _new_unique_id(old.unique_id, old_entry_id, entry)
        if registry.async_get_entity_id(old.domain, DOMAIN, new_unique_id):
            continue
        # An unchanged unique_id must not be passed: HA would see it as taken
        unique_id = (
            {"new_unique_id": new_unique_id}
            if new_unique_id != old.unique_id
            else {}
        )
        registry.async_update_entity_platform(
            old.entity_id,
            DOMAIN,
            new_config_entry_id=entry.entry_id,
            new_device_id=None,
            **unique_id,
        )
        LOGGER.info("Moved %s from %s to %s", old.entity_id, OLD_DOMAIN, DOMAIN)

    if blocked:
        LOGGER.error(
            "The old integration %s still runs %s. Remove custom_components/%s "
            "or disable its entry and restart Home Assistant to move them",
            OLD_DOMAIN,
            ", ".join(blocked),
            OLD_DOMAIN,
        )
        return

    # Done: forget the old entry (its device goes with it, the entities stay here)
    hass.config_entries.async_update_entry(
        entry,
        data={k: v for k, v in entry.data.items() if k != CONF_MIGRATED_FROM},
    )
    if hass.config_entries.async_get_entry(old_entry_id):
        hass.async_create_task(hass.config_entries.async_remove(old_entry_id))


async def async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload config entry."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
) -> bool:
    """Handle removal of an entry."""
    LOGGER.info("Unload entry: %s", entry)
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
