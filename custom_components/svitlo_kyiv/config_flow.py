"""Config flow for Svitlo Yeah integration (Kyiv only)."""

import asyncio
import logging
import re
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api.dtek_address import (
    DtekAddressAuthError,
    DtekAddressCaptchaError,
    DtekAddressError,
    DtekAddressStreetError,
    DtekCredentials,
    fetch_street,
    parse_credentials,
)
from .api.dtek_bot import (
    DTEK_BOT_USERNAME,
    TEXT_OUTAGES,
    TOKEN_RE,
    DtekBotConflictError,
    DtekBotError,
    DtekBotTokenError,
    TelegramBotApi,
)
from .api.yasno import YasnoApi
from .api.yasno_account import (
    YasnoAccountApi,
    YasnoAccountError,
    YasnoAccountNotFoundError,
)
from .const import (
    ACCOUNT_KEYS,
    ADDRESS_KEYS,
    BOT_KEYS,
    CONF_ACCOUNT_ID,
    CONF_ACCOUNT_NUMBER,
    CONF_BOT_ADDRESS,
    CONF_BOT_CHAT_ID,
    CONF_BOT_CONNECTION_ID,
    CONF_BOT_TOKEN,
    CONF_CSRF_COOKIE,
    CONF_CSRF_TOKEN,
    CONF_GROUP,
    CONF_HOUSE,
    CONF_IMPERVA_COOKIES,
    CONF_MIGRATED_FROM,
    CONF_PROVIDER,
    CONF_PROVIDER_TYPE,
    CONF_REGION,
    CONF_REQUEST,
    CONF_STREET,
    CONF_UPDATE_INTERVAL,
    DEFAULT_UPDATE_INTERVAL,
    DOMAIN,
    KYIV_REGION,
    MAX_UPDATE_INTERVAL,
    MIN_UPDATE_INTERVAL,
    NAME,
    OLD_DOMAIN,
    PROVIDER_TYPE_YASNO,
)

LOGGER = logging.getLogger(__name__)

CAPTCHA_RETRY_DELAY = 3

REQUEST_SELECTOR = TextSelector(TextSelectorConfig(multiline=True))
TOKEN_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


def _house_sort_key(house: str) -> tuple[int, str]:
    """Natural order of houses: by the leading number, then by the name."""
    match = re.match(r"\d+", house)
    return (int(match.group()) if match else 10**6, house)


async def validate_request(  # noqa: PLR0911
    request: str, street: str | None
) -> tuple[dict[str, str], DtekCredentials | None, str | None, list[str]]:
    """
    Check a request copied from the browser against the DTEK website.

    Returns (errors, credentials, street, houses of the street).
    """
    credentials, request_street = parse_credentials(request or "")
    street = (street or "").strip() or request_street
    if credentials is None:
        return {CONF_REQUEST: "invalid_request"}, None, street, []
    if not street:
        return {CONF_STREET: "street_required"}, credentials, None, []
    new_cookies: dict[str, str] = {}
    try:
        try:
            data = await fetch_street(street, credentials, new_cookies)
        except DtekAddressCaptchaError:
            # Imperva sometimes challenges one request and lets the next one in
            await asyncio.sleep(CAPTCHA_RETRY_DELAY)
            data = await fetch_street(street, credentials, new_cookies)
    except DtekAddressAuthError:
        return {CONF_REQUEST: "invalid_auth"}, credentials, street, []
    except DtekAddressStreetError:
        return {CONF_STREET: "street_not_found"}, credentials, street, []
    except DtekAddressCaptchaError:
        LOGGER.warning("The DTEK website answered Home Assistant with a captcha page")
        return {"base": "captcha_dtek"}, credentials, street, []
    except DtekAddressError:
        LOGGER.exception("DTEK website request failed")
        return {"base": "cannot_connect_dtek"}, credentials, street, []
    if new_cookies:
        credentials = replace(
            credentials, imperva={**credentials.imperva, **new_cookies}
        )
    houses = sorted(data["data"], key=_house_sort_key)
    return {}, credentials, street, houses


def _find_connection(
    updates: list[dict], chat_id: int
) -> tuple[str | None, dict[str, str]]:
    """
    Id of the connection of the own bot from its updates.

    Anyone can connect the bot to their account, so only a connection that
    showed a message of the chat with the bot of DTEK counts, and only one.
    """
    found = {
        message["business_connection_id"]
        for update in updates
        if (message := update.get("business_message"))
        and message["chat"]["id"] == chat_id
        and message.get("business_connection_id")
    }
    if not found:
        return None, {"base": "bot_no_messages"}
    if len(found) > 1:
        return None, {"base": "bot_several_connections"}
    return found.pop(), {}


async def validate_bot(
    hass: HomeAssistant, token: str, address: str, current: Mapping[str, Any]
) -> tuple[dict[str, str], dict[str, Any]]:
    """
    Check the own bot and find its connection to the account of the user.

    Returns (errors, entry data). An empty token means the saved one. Nothing
    is sent to the bot of DTEK here.
    """
    if not re.search(r"\d", address) or not re.search(r"[^\W\d_]{3}", address):
        return {CONF_BOT_ADDRESS: "invalid_address"}, {}
    token = token or current.get(CONF_BOT_TOKEN, "")
    if not TOKEN_RE.fullmatch(token):
        return {CONF_BOT_TOKEN: "invalid_token"}, {}

    api = TelegramBotApi(async_get_clientsession(hass), token)
    try:
        await api.get_me()
        chat_id = await api.get_dtek_chat_id()
        if token == current.get(CONF_BOT_TOKEN):
            # The running listener reads the updates: keep its connection
            connection_id = current[CONF_BOT_CONNECTION_ID]
        else:
            connection_id, errors = _find_connection(await api.get_updates(), chat_id)
            if connection_id is None:
                return errors, {}
        connection = await api.get_connection(connection_id)
    except DtekBotTokenError:
        return {CONF_BOT_TOKEN: "invalid_token"}, {}
    except DtekBotConflictError:
        return {"base": "bot_conflict"}, {}
    except DtekBotError as err:
        LOGGER.warning("Telegram bot check failed: %s", err)
        return {"base": "cannot_connect_telegram"}, {}
    if not connection.get("is_enabled"):
        return {"base": "bot_disconnected"}, {}
    if not (connection.get("rights") or {}).get("can_reply"):
        return {"base": "bot_no_reply_right"}, {}
    return {}, {
        CONF_BOT_TOKEN: token,
        CONF_BOT_CONNECTION_ID: connection_id,
        CONF_BOT_CHAT_ID: chat_id,
        CONF_BOT_ADDRESS: address,
    }


class AddressFlowMixin:
    """
    Steps «address» and «house»: the address of the DTEK website (optional).

    The flow sets ``_address_defaults`` and implements ``_address_done``.
    """

    _address_defaults: Mapping[str, Any]
    _credentials: DtekCredentials | None = None
    _street: str | None = None
    _houses: list[str]

    async def _address_done(self, address: dict[str, str] | None) -> ConfigFlowResult:
        """Finish the flow with the address (None: without the address)."""
        raise NotImplementedError

    async def async_step_address(
        self, user_input: dict | None = None
    ) -> ConfigFlowResult:
        """Paste the request of the address form of the DTEK website."""
        errors: dict[str, str] = {}
        if user_input is not None:
            request = user_input.get(CONF_REQUEST, "")
            street = user_input.get(CONF_STREET, "")
            if not request.strip() and not street.strip():
                return await self._address_done(None)
            errors, credentials, street, houses = await validate_request(
                request, street
            )
            if not errors:
                self._credentials, self._street, self._houses = (
                    credentials,
                    street,
                    houses,
                )
                return await self.async_step_house()

        defaults = user_input or {CONF_STREET: self._address_defaults.get(CONF_STREET)}
        # noinspection PyTypeChecker
        return self.async_show_form(
            step_id="address",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_REQUEST): REQUEST_SELECTOR,
                    vol.Optional(
                        CONF_STREET,
                        description={"suggested_value": defaults.get(CONF_STREET)},
                    ): str,
                }
            ),
            errors=errors,
        )

    async def async_step_house(
        self, user_input: dict | None = None
    ) -> ConfigFlowResult:
        """Select the house of the street."""
        if user_input is not None:
            return await self._address_done(
                {
                    CONF_STREET: self._street,
                    CONF_HOUSE: user_input[CONF_HOUSE],
                    CONF_CSRF_COOKIE: self._credentials.cookie,
                    CONF_CSRF_TOKEN: self._credentials.token,
                    CONF_IMPERVA_COOKIES: dict(self._credentials.imperva),
                }
            )

        house = self._address_defaults.get(CONF_HOUSE)
        # noinspection PyTypeChecker
        return self.async_show_form(
            step_id="house",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_HOUSE,
                        default=house if house in self._houses else vol.UNDEFINED,
                    ): SelectSelector(
                        SelectSelectorConfig(options=self._houses, sort=False)
                    ),
                }
            ),
            description_placeholders={"street": self._street},
        )


async def validate_account(number: str) -> tuple[dict[str, str], dict[str, Any]]:
    """Check the number of the personal account: (errors, data of the entry)."""
    number = re.sub(r"\s+", "", number or "")
    if not number.isdigit():
        return {CONF_ACCOUNT_NUMBER: "invalid_account"}, {}
    api = YasnoAccountApi(number)
    try:
        address = await api.fetch_address()
    except YasnoAccountNotFoundError:
        return {CONF_ACCOUNT_NUMBER: "account_not_found"}, {}
    except YasnoAccountError:
        LOGGER.exception("Yasno account request failed")
        return {"base": "cannot_connect_yasno"}, {}
    return {}, {CONF_ACCOUNT_NUMBER: number, CONF_ACCOUNT_ID: address.account_id}


ACCOUNT_SCHEMA = vol.Schema({vol.Optional(CONF_ACCOUNT_NUMBER): str})


def get_config_value(
    entry: ConfigEntry | None,
    key: str,
    default: Any = None,
) -> Any:
    """Get a value from the config entry or default."""
    if entry is not None:
        return entry.options.get(key, entry.data.get(key, default))
    return default


def build_group_schema(
    groups: list[str],
    config_entry: ConfigEntry | None,
) -> vol.Schema:
    """Build the schema for the group selection step."""
    return vol.Schema(
        {
            vol.Required(
                CONF_GROUP,
                default=get_config_value(config_entry, CONF_GROUP),
            ): SelectSelector(
                SelectSelectorConfig(
                    options=groups,
                    translation_key="group",
                ),
            ),
        },
    )


class IntegrationConfigFlow(AddressFlowMixin, ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Svitlo Yeah: Kyiv, DTEK Kyiv grids, a group."""

    VERSION = 1  # Config entry version for migration handling

    def __init__(self) -> None:
        """Initialize config flow."""
        self.api_yasno = YasnoApi()
        self.data: dict[str, Any] = {}
        self._address_defaults = {}

    async def _address_done(self, address: dict[str, str] | None) -> ConfigFlowResult:
        """Create the entry, with the address or without it."""
        # noinspection PyTypeChecker
        return self.async_create_entry(
            title=NAME, data={**self.data, **(address or {})}
        )

    async def async_step_account(
        self, user_input: dict | None = None
    ) -> ConfigFlowResult:
        """Number of the personal account of Yasno (optional)."""
        errors: dict[str, str] = {}
        if user_input is not None:
            number = user_input.get(CONF_ACCOUNT_NUMBER, "")
            account: dict[str, Any] = {}
            if number.strip():
                errors, account = await validate_account(number)
            if not errors:
                self.data.update(account)
                return await self.async_step_address()

        # noinspection PyTypeChecker
        return self.async_show_form(
            step_id="account", data_schema=ACCOUNT_SCHEMA, errors=errors
        )

    async def async_step_reauth(
        self,
        entry_data: Mapping[str, Any],  # noqa: ARG002
    ) -> ConfigFlowResult:
        """Ask for a new CSRF pair: the DTEK website rejects the saved one."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict | None = None
    ) -> ConfigFlowResult:
        """Paste a new request of the address form of the DTEK website."""
        entry = self._get_reauth_entry()
        street = entry.data.get(CONF_STREET)
        errors: dict[str, str] = {}
        if user_input is not None:
            errors, credentials, _, houses = await validate_request(
                user_input.get(CONF_REQUEST, ""), street
            )
            if not errors and entry.data.get(CONF_HOUSE) not in houses:
                errors = {"base": "house_not_found"}
            if errors == {"base": "captcha_dtek"} and credentials is not None:
                # The browser passed the check: keep its request, the
                # integration asks the website again later
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={
                        CONF_CSRF_COOKIE: credentials.cookie,
                        CONF_CSRF_TOKEN: credentials.token,
                        CONF_IMPERVA_COOKIES: dict(credentials.imperva),
                    },
                    reason="reauth_saved_captcha",
                )
            if not errors:
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={
                        CONF_CSRF_COOKIE: credentials.cookie,
                        CONF_CSRF_TOKEN: credentials.token,
                        CONF_IMPERVA_COOKIES: dict(credentials.imperva),
                    },
                )

        # noinspection PyTypeChecker
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_REQUEST): REQUEST_SELECTOR}),
            errors=errors,
            description_placeholders={
                "street": str(street),
                "house": str(entry.data.get(CONF_HOUSE)),
            },
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> "IntegrationOptionsFlow":
        """Create the options flow."""
        return IntegrationOptionsFlow(config_entry)

    def _old_entries(self) -> list[ConfigEntry]:
        """Kyiv entries of the integration before the rename (domain "svitlo")."""
        migrated = {
            entry.data.get(CONF_MIGRATED_FROM)
            for entry in self.hass.config_entries.async_entries(DOMAIN)
        }
        return [
            entry
            for entry in self.hass.config_entries.async_entries(OLD_DOMAIN)
            if entry.data.get(CONF_REGION) == KYIV_REGION
            and entry.data.get(CONF_PROVIDER_TYPE, PROVIDER_TYPE_YASNO)
            == PROVIDER_TYPE_YASNO
            and entry.entry_id not in migrated
        ]

    async def async_step_user(self, user_input: dict | None = None) -> ConfigFlowResult:
        """Migrate the old "svitlo" entry or select a group."""
        if self._old_entries():
            # noinspection PyTypeChecker
            return self.async_show_menu(
                step_id="user", menu_options=["migrate", "group"]
            )
        # noinspection PyTypeChecker
        return await self.async_step_group()

    async def async_step_migrate(
        self, user_input: dict | None = None
    ) -> ConfigFlowResult:
        """Take over the old "svitlo" entry: same settings and entity ids."""
        old = self._old_entries()[0]
        if user_input is not None:
            data = {**old.data, CONF_MIGRATED_FROM: old.entry_id}
            # noinspection PyTypeChecker
            return self.async_create_entry(
                title=NAME, data=data, options=dict(old.options)
            )

        # noinspection PyTypeChecker
        return self.async_show_form(
            step_id="migrate",
            description_placeholders={
                "title": old.title,
                "group": str(old.data.get(CONF_GROUP)),
            },
        )

    async def async_step_group(self, user_input: dict | None = None) -> ConfigFlowResult:
        """Select the group of Kyiv."""
        if user_input is not None:
            LOGGER.debug("Group selected: %s", user_input)
            self.data.update(user_input)
            self.data.setdefault(CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL)
            return await self.async_step_account()

        await self.api_yasno.fetch_yasno_regions()
        providers = self.api_yasno.get_yasno_providers_for_region(KYIV_REGION)
        region_data = self.api_yasno.get_region_by_name(KYIV_REGION)
        if not region_data or not providers:
            # noinspection PyTypeChecker
            return self.async_abort(reason="cannot_connect")

        # Kyiv has a single distribution system operator: DTEK Kyiv grids
        self.data = {
            CONF_REGION: KYIV_REGION,
            CONF_PROVIDER: providers[0]["name"],
            CONF_PROVIDER_TYPE: PROVIDER_TYPE_YASNO,
        }
        api = YasnoApi(region_id=region_data["id"], provider_id=providers[0]["id"])
        await api.fetch_planned_outage_data()
        groups = api.get_yasno_groups()
        if not groups:
            # noinspection PyTypeChecker
            return self.async_abort(reason="cannot_connect")

        # noinspection PyTypeChecker
        return self.async_show_form(
            step_id="group",
            data_schema=build_group_schema(groups, None),
        )


class IntegrationOptionsFlow(AddressFlowMixin, OptionsFlow):
    """Handle options flow for Svitlo Yeah."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        """Initialize options flow."""
        self._config_entry = config_entry
        self._address_defaults = config_entry.data

    async def async_step_init(
        self,
        user_input: dict[str, Any] | None = None,  # noqa: ARG002
    ) -> ConfigFlowResult:
        """Show the menu of the settings."""
        data = self._config_entry.data
        house = (
            f"{data.get(CONF_STREET)}, {data.get(CONF_HOUSE)}"
            if data.get(CONF_HOUSE)
            else "—"
        )
        # noinspection PyTypeChecker
        return self.async_show_menu(
            step_id="init",
            menu_options=["settings", "account", "bot", "address"],
            description_placeholders={
                "account": str(data.get(CONF_ACCOUNT_NUMBER) or "—"),
                "bot": str(data.get(CONF_BOT_ADDRESS) or "—"),
                "house": house,
            },
        )

    def _save_data(self, data: dict[str, Any]) -> ConfigFlowResult:
        """Save the entry data (reloads the entry) and close the options."""
        self.hass.config_entries.async_update_entry(self._config_entry, data=data)
        return self.async_create_entry(title="", data=dict(self._config_entry.options))

    async def _address_done(self, address: dict[str, str] | None) -> ConfigFlowResult:
        """Save the address; empty fields stop tracking the house."""
        data = {
            k: v for k, v in self._config_entry.data.items() if k not in ADDRESS_KEYS
        }
        return self._save_data({**data, **(address or {})})

    async def async_step_account(
        self, user_input: dict | None = None
    ) -> ConfigFlowResult:
        """Set the number of the personal account of Yasno; empty removes it."""
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {
                k: v
                for k, v in self._config_entry.data.items()
                if k not in ACCOUNT_KEYS
            }
            number = user_input.get(CONF_ACCOUNT_NUMBER, "")
            if not number.strip():
                return self._save_data(data)
            errors, account = await validate_account(number)
            if not errors:
                return self._save_data({**data, **account})

        # noinspection PyTypeChecker
        return self.async_show_form(
            step_id="account",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_ACCOUNT_NUMBER,
                        description={
                            "suggested_value": self._config_entry.data.get(
                                CONF_ACCOUNT_NUMBER
                            )
                        },
                    ): str
                }
            ),
            errors=errors,
        )

    async def async_step_bot(self, user_input: dict | None = None) -> ConfigFlowResult:
        """Set the own Telegram bot that asks the bot of DTEK; empty removes it."""
        errors: dict[str, str] = {}
        current = self._config_entry.data
        address = current.get(CONF_BOT_ADDRESS) or ", ".join(
            filter(None, (current.get(CONF_STREET), current.get(CONF_HOUSE)))
        )
        if user_input is not None:
            data = {k: v for k, v in current.items() if k not in BOT_KEYS}
            token = user_input.get(CONF_BOT_TOKEN, "").strip()
            address = user_input.get(CONF_BOT_ADDRESS, "").strip()
            if not token and not address:
                return self._save_data(data)
            errors, bot = await validate_bot(self.hass, token, address, current)
            if not errors:
                return self._save_data({**data, **bot})

        # noinspection PyTypeChecker
        return self.async_show_form(
            step_id="bot",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_BOT_TOKEN): TOKEN_SELECTOR,
                    vol.Optional(
                        CONF_BOT_ADDRESS, description={"suggested_value": address}
                    ): str,
                }
            ),
            errors=errors,
            description_placeholders={
                "dtek_bot": f"@{DTEK_BOT_USERNAME}",
                "button": TEXT_OUTAGES,
            },
        )

    async def async_step_settings(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Manage the options."""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        return self.async_show_form(
            step_id="settings",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_UPDATE_INTERVAL,
                        default=get_config_value(
                            self._config_entry,
                            CONF_UPDATE_INTERVAL,
                            DEFAULT_UPDATE_INTERVAL,
                        ),
                    ): NumberSelector(
                        NumberSelectorConfig(
                            mode=NumberSelectorMode.SLIDER,
                            min=MIN_UPDATE_INTERVAL,
                            max=MAX_UPDATE_INTERVAL,
                            step=1,
                        )
                    ),
                }
            ),
        )
