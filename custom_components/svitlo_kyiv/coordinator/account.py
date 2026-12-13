"""Coordinator of the personal account of Yasno (balance, meter readings)."""

from __future__ import annotations

import asyncio
import datetime
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from ..api.yasno_account import YasnoAccountApi, YasnoAccountError
from ..const import CONF_ACCOUNT_ID, CONF_ACCOUNT_NUMBER, DOMAIN

LOGGER = logging.getLogger(__name__)

# Balance and readings change once a month: no need to ask often
ACCOUNT_UPDATE_INTERVAL = datetime.timedelta(hours=1)


class YasnoAccountCoordinator(DataUpdateCoordinator[None]):
    """Fetch the data of the personal account by its number."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, config_entry: ConfigEntry) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            LOGGER,
            name=f"{DOMAIN} account",
            update_interval=ACCOUNT_UPDATE_INTERVAL,
            config_entry=config_entry,
        )
        self.api = YasnoAccountApi(
            config_entry.data[CONF_ACCOUNT_NUMBER],
            config_entry.data.get(CONF_ACCOUNT_ID),
        )
        # One submission of the meter readings at a time
        self.submit_lock = asyncio.Lock()

    @property
    def number(self) -> str:
        """Number of the personal account."""
        return self.api.number

    async def _async_update_data(self) -> None:
        """Fetch the address, the balance and the amount to pay."""
        try:
            await self.api.fetch_data()
        except YasnoAccountError as err:
            raise UpdateFailed(f"Yasno account {self.number}: {err}") from err

    async def async_submit_meter_readings(self, readings: dict[str, int]) -> dict:
        """Submit the meter readings and refresh the account."""
        async with self.submit_lock:
            result = await self.api.submit_meter_readings(readings)
        await self.async_request_refresh()
        return result
