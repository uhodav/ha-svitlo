"""Constants for the Svitlo Yeah integration."""

from typing import Final

# Do not commit as True
DEBUG: Final = False

DOMAIN: Final = "svitlo_kyiv"
# Domain of this integration before the rename; its entry is migrated
OLD_DOMAIN: Final = "svitlo"
NAME: Final = "Svitlo Kyiv"

# Configuration option
CONF_REGION: Final = "region"
CONF_PROVIDER: Final = "provider"
CONF_GROUP: Final = "group"
CONF_PROVIDER_TYPE: Final = "provider_type"
CONF_UPDATE_INTERVAL: Final = "update_interval"
# Entry id of the old "svitlo" entry whose entities are moved to this entry
CONF_MIGRATED_FROM: Final = "migrated_from"
# Address outage from the DTEK website (optional): street, house and CSRF pair
CONF_STREET: Final = "street"
CONF_HOUSE: Final = "house"
CONF_CSRF_COOKIE: Final = "csrf_cookie"
CONF_CSRF_TOKEN: Final = "csrf_token"  # noqa: S105
# Imperva cookies of the pasted request (visid_incap_*, incap_ses_*, ...)
CONF_IMPERVA_COOKIES: Final = "imperva_cookies"
# Personal account of Yasno (optional): its number and id in the API
CONF_ACCOUNT_NUMBER: Final = "account_number"
CONF_ACCOUNT_ID: Final = "account_id"
ACCOUNT_KEYS: Final = (CONF_ACCOUNT_NUMBER, CONF_ACCOUNT_ID)
# Action: submit the meter readings of the personal account
SERVICE_SUBMIT_METER_READINGS: Final = "submit_meter_readings"
# Form field: the request copied from the browser (Copy as cURL)
CONF_REQUEST: Final = "request"
ADDRESS_KEYS: Final = (
    CONF_STREET,
    CONF_HOUSE,
    CONF_CSRF_COOKIE,
    CONF_CSRF_TOKEN,
    CONF_IMPERVA_COOKIES,
)

# Telegram bot of DTEK (optional), asked through the own bot of the user: its
# token, its connection to the account of the user, the chat and the address
CONF_BOT_TOKEN: Final = "bot_token"  # noqa: S105
CONF_BOT_CONNECTION_ID: Final = "bot_connection_id"
CONF_BOT_CHAT_ID: Final = "bot_chat_id"
CONF_BOT_ADDRESS: Final = "bot_address"
BOT_KEYS: Final = (
    CONF_BOT_TOKEN,
    CONF_BOT_CONNECTION_ID,
    CONF_BOT_CHAT_ID,
    CONF_BOT_ADDRESS,
)

# Provider types
PROVIDER_TYPE_YASNO: Final = "yasno"

# The only supported region (Yasno region name)
KYIV_REGION: Final = "Київ"

# Provider name simplification
PROVIDER_DTEK_FULL: Final = "ДТЕК КИЇВСЬКІ ЕЛЕКТРОМЕРЕЖІ"
PROVIDER_DTEK_SHORT: Final = "ДТЕК"

# Consts
UPDATE_INTERVAL: Final = 15
DEFAULT_UPDATE_INTERVAL: Final = 15
MIN_UPDATE_INTERVAL: Final = 1
MAX_UPDATE_INTERVAL: Final = 30

# API Endpoints
REGIONS_ENDPOINT: Final = (
    "https://app.yasno.ua/api/blackout-service/public/shutdowns/addresses/v2/regions"
)
PLANNED_OUTAGES_ENDPOINT: Final = "https://app.yasno.ua/api/blackout-service/public/shutdowns/regions/{region_id}/dsos/{dso_id}/planned-outages"

# API Block names
BLOCK_KEY_STATUS: Final = "status"

# Keys
TRANSLATION_KEY_EVENT_PLANNED_OUTAGE: Final = (
    "component.svitlo_kyiv.common.event_name_planned_outage"
)
TRANSLATION_KEY_EVENT_EMERGENCY_OUTAGE: Final = (
    "component.svitlo_kyiv.common.event_name_emergency_outage"
)
TRANSLATION_KEY_TIME_LESS_THAN_MINUTE: Final = (
    "component.svitlo_kyiv.common.time_less_than_minute"
)

# Device
DEVICE_NAME_YASNO_TRANSLATION_KEY = "device_name_yasno"

# unique_id of the Update schedule button before it was attached to the device
LEGACY_BUTTON_UNIQUE_ID: Final = "update_schedule_button"
DEVICE_MANUFACTURER = NAME
