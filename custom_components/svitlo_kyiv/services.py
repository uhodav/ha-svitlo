"""Actions of Svitlo Kyiv: submit the meter readings of the personal account."""

from __future__ import annotations

from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .api.yasno_account import ZONES, YasnoAccountError
from .const import DOMAIN, SERVICE_SUBMIT_METER_READINGS

if TYPE_CHECKING:
    from .coordinator.account import YasnoAccountCoordinator

ATTR_CONFIG_ENTRY_ID = "config_entry_id"

SUBMIT_METER_READINGS_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        **{
            vol.Optional(option): vol.All(vol.Coerce(int), vol.Range(min=0))
            for option in ZONES
        },
    }
)


def _account_coordinator(
    hass: HomeAssistant, entry_id: str | None
) -> YasnoAccountCoordinator:
    """Coordinator of the personal account of the entry (or the only one)."""
    coordinators = {
        entry.entry_id: entry.runtime_data.account_coordinator
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.state is ConfigEntryState.LOADED
        and entry.runtime_data.account_coordinator is not None
    }
    if entry_id is not None:
        if entry_id not in coordinators:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="account_entry_not_found",
            )
        return coordinators[entry_id]
    if len(coordinators) != 1:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="account_entry_required",
        )
    return next(iter(coordinators.values()))


async def _async_submit_meter_readings(call: ServiceCall) -> ServiceResponse:
    """Submit the meter readings of the personal account to Yasno."""
    coordinator = _account_coordinator(call.hass, call.data.get(ATTR_CONFIG_ENTRY_ID))
    readings = {
        zone: call.data[option] for option, zone in ZONES.items() if option in call.data
    }
    if not readings:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="meter_readings_required",
        )

    last = coordinator.api.last_readings
    if last:
        # The meter of the account has these zones: send all of them
        missing = sorted(set(last) - set(readings))
        unknown = sorted(set(readings) - set(last))
        if missing or unknown:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="meter_readings_zones",
                translation_placeholders={
                    "zones": ", ".join(_options(sorted(last))),
                },
            )
        lower = {zone: last[zone] for zone in readings if readings[zone] < last[zone]}
        if lower:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="meter_readings_lower",
                translation_placeholders={
                    "readings": ", ".join(
                        f"{option} {readings[zone]} < {last[zone]:g}"
                        for option, zone in ZONES.items()
                        if zone in lower
                    ),
                },
            )

    try:
        result = await coordinator.async_submit_meter_readings(readings)
    except YasnoAccountError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="meter_readings_rejected",
            translation_placeholders={"error": str(err)},
        ) from err

    return {
        "account_number": coordinator.number,
        "readings": {
            option: readings[zone] for option, zone in ZONES.items() if zone in readings
        },
        "fee_id": result.get("feeId"),
        "balance": result.get("balance"),
        "is_enrolled_later": result.get("isEnrolledLater"),
    }


def _options(zones: list[str]) -> list[str]:
    """Zones of the API -> options of the action."""
    names = {zone: option for option, zone in ZONES.items()}
    return [names.get(zone, zone) for zone in zones]


def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions of the integration."""
    hass.services.async_register(
        DOMAIN,
        SERVICE_SUBMIT_METER_READINGS,
        _async_submit_meter_readings,
        schema=SUBMIT_METER_READINGS_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
