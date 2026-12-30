"""Coordinator of the Telegram bot of DTEK: outage of the house, the request."""

from __future__ import annotations

import asyncio
import datetime
import logging
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
)
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_utils

from ..api.dtek_bot import (
    QUERY_TEXTS,
    TEXT_MENU,
    TEXT_OUTAGES,
    TEXT_REQUEST_POWER,
    TEXT_REQUEST_STATUS,
    UPDATES_LIMIT,
    BotOutage,
    BotRequest,
    DtekBotChatError,
    DtekBotConflictError,
    DtekBotError,
    DtekBotTokenError,
    TelegramBotApi,
    find_outage,
    is_no_outages,
    is_noise,
    parse_outage,
    parse_request,
)
from ..const import (
    CONF_BOT_ADDRESS,
    CONF_BOT_CHAT_ID,
    CONF_BOT_CONNECTION_ID,
    CONF_BOT_POWER_SENSORS,
    CONF_BOT_TOKEN,
    DOMAIN,
)

LOGGER = logging.getLogger(__name__)

BOT_UPDATE_INTERVAL = datetime.timedelta(minutes=30)
# With electricity the bot never names the house. Telegram lets the own bot write
# only to a chat with a message of the last 24 hours, so it is still asked
POWER_ON_INTERVAL = datetime.timedelta(hours=12)
# The outage is known: only its kind or end may change
OUTAGE_KNOWN_INTERVAL = datetime.timedelta(hours=1)
# DTEK registers an outage later than it starts: one more question soon
RECHECK_INTERVAL = datetime.timedelta(minutes=10)
RECHECK_MARGIN = datetime.timedelta(minutes=1)
# A shorter change of the electricity is not worth a question
POWER_SETTLE = 60
# Without an answer for so long the outage is not shown any more
BOT_STALE = datetime.timedelta(hours=2)
STALE_MARGIN = datetime.timedelta(hours=1)
# The user is in the chat (readings, a request): do not break their dialogue
USER_ACTIVE = datetime.timedelta(minutes=10)

LONG_POLL = 50
RETRY_DELAY = 30
ANSWER_TIMEOUT = 45
STEP_TIMEOUT = 20
# The bot answers with several messages: wait for the last one
ANSWER_QUIET = 8
# After a pause the bot sends one more message before its menu
MENU_DELAY = 3
OWN_ECHO = datetime.timedelta(seconds=60)


class DtekBotStatus(StrEnum):
    """Can the bot of DTEK be asked."""

    OK = "ok"
    NO_ANSWER = "no_answer"
    CHAT_CLOSED = "chat_closed"
    DISCONNECTED = "disconnected"
    TOKEN_REJECTED = "token_rejected"  # noqa: S105
    CONFLICT = "conflict"
    TELEGRAM_ERROR = "telegram_error"


@dataclass(frozen=True)
class BotMessage:
    """Message of the bot of DTEK worth showing."""

    text: str
    date: datetime.datetime


def _status_of(err: DtekBotError) -> DtekBotStatus:
    """Status for an error."""
    if isinstance(err, DtekBotTokenError):
        return DtekBotStatus.TOKEN_REJECTED
    if isinstance(err, DtekBotConflictError):
        return DtekBotStatus.CONFLICT
    if isinstance(err, DtekBotChatError):
        return DtekBotStatus.CHAT_CLOSED
    return DtekBotStatus.TELEGRAM_ERROR


class DtekBotCoordinator(DataUpdateCoordinator[None]):
    """
    Ask the bot of DTEK and listen to its messages.

    Every message of the chat comes through one listener, so the questions of
    the user and the news about the request update the sensors too.
    """

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, config_entry: ConfigEntry) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            LOGGER,
            name=f"{DOMAIN} DTEK bot",
            update_interval=BOT_UPDATE_INTERVAL,
            config_entry=config_entry,
        )
        data = config_entry.data
        self.api = TelegramBotApi(async_get_clientsession(hass), data[CONF_BOT_TOKEN])
        self.address: str = data[CONF_BOT_ADDRESS]
        self._connection_id: str = data[CONF_BOT_CONNECTION_ID]
        self._chat_id: int = data[CONF_BOT_CHAT_ID]

        # Last known electricity on the inputs; empty - not set up or unknown
        self._power_sensors: list[str] = data.get(CONF_BOT_POWER_SENSORS) or []
        self._power: dict[str, bool] = {}
        self._no_power_data: set[str] = set()
        # The electricity the last question about its change was asked for
        self._asked_power: dict[str, bool] = {}
        self._cancel_power: CALLBACK_TYPE | None = None
        self._recheck = False
        self._recheck_at: datetime.datetime | None = None
        # The status before Telegram stopped giving the updates
        self._status_before: DtekBotStatus | None = None

        self.status = DtekBotStatus.NO_ANSWER
        self.outage: BotOutage | None = None
        # The bot said that no address has an outage
        self.no_outages = False
        self.other_addresses: list[str] = []
        self.last_reply: str | None = None
        self.last_success: datetime.datetime | None = None
        self.request: BotRequest | None = None
        self.request_message: BotMessage | None = None
        self.last_message: BotMessage | None = None

        self._ask_lock = asyncio.Lock()
        self._offset: int | None = None
        # Set when the messages received before the start are processed
        self._caught_up = asyncio.Event()
        # Answers to the last question about outages; None - another section
        self._answers: list[str] | None = None
        self._answers_date: datetime.datetime | None = None
        self._answered = asyncio.Event()
        self._cancel_commit: CALLBACK_TYPE | None = None
        # The step of the dialogue that waits for the next message
        self._step: asyncio.Future[str] | None = None
        self._own_text: tuple[str, datetime.datetime] | None = None
        self._user_active_at: datetime.datetime | None = None

    @property
    def is_stale(self) -> bool:
        """The last answer about outages is too old to be shown."""
        limit = (
            POWER_ON_INTERVAL + STALE_MARGIN
            if self._power_on and self.outage is None
            else BOT_STALE
        )
        return (
            self.last_success is None
            or dt_utils.utcnow() - self.last_success >= limit
        )

    @property
    def is_user_active(self) -> bool:
        """The user has just used the chat."""
        return (
            self._user_active_at is not None
            and dt_utils.utcnow() - self._user_active_at < USER_ACTIVE
        )

    @callback
    def async_start(self) -> None:
        """Listen to the chat until the entry is unloaded."""
        self.config_entry.async_create_background_task(
            self.hass, self._listen(), f"{DOMAIN} DTEK bot listener"
        )
        self.config_entry.async_on_unload(self._drop_commit)
        if self._power_sensors:
            for entity_id in self._power_sensors:
                self._set_power(entity_id, self.hass.states.get(entity_id))
            self.config_entry.async_on_unload(
                async_track_state_change_event(
                    self.hass, self._power_sensors, self._handle_power
                )
            )
            self.config_entry.async_on_unload(self._drop_power)

    @property
    def _power_on(self) -> bool | None:
        """Electricity on all inputs; None when it is not known."""
        known = {k: v for k, v in self._power.items() if k not in self._no_power_data}
        if not all(known.values()):
            return False
        return True if len(known) == len(set(self._power_sensors)) > 0 else None

    @callback
    def _set_power(self, entity_id: str, state: State | None) -> bool:
        """Remember the state of an input; True when it has changed."""
        if state is None or state.state not in (STATE_ON, STATE_OFF):
            # The last state stays only to notice a change later
            self._no_power_data.add(entity_id)
            return False
        self._no_power_data.discard(entity_id)
        is_on = state.state == STATE_ON
        known = entity_id in self._power
        changed = known and self._power[entity_id] != is_on
        self._power[entity_id] = is_on
        if not known:
            self._asked_power[entity_id] = is_on
        return changed

    @callback
    def _handle_power(self, event: Event[EventStateChangedData]) -> None:
        """Ask soon after the electricity goes off or comes back."""
        changed = self._set_power(event.data["entity_id"], event.data["new_state"])
        if self._power_on is None and self.update_interval == POWER_ON_INTERVAL:
            # A sensor may be lost together with the electricity
            self.update_interval = BOT_UPDATE_INTERVAL
            self.async_set_updated_data(None)
        if not changed:
            return
        if self._power == self._asked_power:
            self._drop_power()
        elif self._cancel_power is None:
            self._cancel_power = async_call_later(
                self.hass, POWER_SETTLE, self._ask_about_power
            )

    async def _ask_about_power(self, _now: datetime.datetime) -> None:
        """Ask for the reason of the change."""
        self._cancel_power = None
        asked, self._asked_power = self._asked_power, dict(self._power)
        self._recheck = self._recheck or any(
            was_on and not self._power[entity_id] for entity_id, was_on in asked.items()
        )
        await self.async_request_refresh()

    @callback
    def _drop_power(self) -> None:
        """Do not ask about the last change of the electricity."""
        if self._cancel_power is not None:
            self._cancel_power()
            self._cancel_power = None

    @callback
    def _plan_next(self, *, answered: bool) -> None:
        """Choose when to ask again: seldom while there is nothing to learn."""
        now = dt_utils.utcnow()
        power_on = self._power_on
        named = answered and self.outage is not None
        if named or power_on is not False:
            self._recheck = False
            self._recheck_at = None
        elif self._recheck:
            self._recheck = False
            self._recheck_at = now + RECHECK_INTERVAL

        interval = BOT_UPDATE_INTERVAL
        if self._recheck_at is not None:
            # Other questions in between (of the user, the button) do not move it
            if self._recheck_at - now > RECHECK_MARGIN:
                interval = self._recheck_at - now
            else:
                self._recheck_at = None
        elif named and power_on is False:
            interval = OUTAGE_KNOWN_INTERVAL
        elif answered and not named and power_on:
            # A named outage is asked about until the bot takes it back
            interval = POWER_ON_INTERVAL
        self.update_interval = interval

    async def _listen(self) -> None:
        """Receive the updates of the own bot."""
        listen_status: DtekBotStatus | None = None
        while True:
            try:
                updates = await self.api.get_updates(
                    self._offset, LONG_POLL if self._caught_up.is_set() else 0
                )
            except DtekBotError as err:
                status = listen_status = _status_of(err)
                if status != self.status:
                    LOGGER.warning("Telegram does not give the updates: %s", err)
                    if self._status_before is None:
                        self._status_before = self.status
                    self._set_status(status)
                await asyncio.sleep(RETRY_DELAY)
                continue
            if self._status_before is not None:
                # Do not wait for the next question, it may be 12 hours away
                before, self._status_before = self._status_before, None
                if self.status == listen_status:
                    self._set_status(before)
            for update in updates:
                self._offset = update["update_id"] + 1
                try:
                    self._handle_update(update)
                except (KeyError, TypeError, ValueError):
                    LOGGER.exception("Unexpected update of Telegram")
            if len(updates) < UPDATES_LIMIT:
                self._caught_up.set()

    @callback
    def _set_status(self, status: DtekBotStatus) -> None:
        """Change the status and show it."""
        if status != self.status:
            self.status = status
            self.async_update_listeners()

    @callback
    def _handle_update(self, update: dict[str, Any]) -> None:
        """Process one update; other accounts and chats are ignored."""
        connection = update.get("business_connection")
        if connection is not None:
            if connection["id"] == self._connection_id:
                self._set_status(
                    DtekBotStatus.NO_ANSWER
                    if connection.get("is_enabled")
                    else DtekBotStatus.DISCONNECTED
                )
            return

        message = update.get("business_message")
        if (
            message is None
            or message.get("business_connection_id") != self._connection_id
            or message["chat"]["id"] != self._chat_id
        ):
            return
        text = message.get("text") or message.get("caption") or ""
        date = dt_utils.utc_from_timestamp(message["date"])
        if message["from"]["id"] == self._chat_id:
            self._handle_answer(text, date)
        else:
            self._handle_question(text, date)

    @callback
    def _handle_question(self, text: str, date: datetime.datetime) -> None:
        """Process a message to the bot of DTEK: of the user or the own one."""
        own = self._own_text
        if own is not None and own[0] == text and abs(date - own[1]) < OWN_ECHO:
            self._own_text = None
            return
        if text not in QUERY_TEXTS:
            # A reading section is no dialogue to protect; besides, the own
            # question from before a restart looks like one of the user
            self._user_active_at = date
        if self._answers and self._answers_date and self._answers_date >= date:
            # Telegram gave the question after its answer
            return
        if self._cancel_commit is not None:
            # The next question: the answer to the last one is complete
            self._drop_commit()
            self._commit_answers(date)
        if text == TEXT_OUTAGES:
            self._start_answers()
        else:
            self._answers = None

    @callback
    def _handle_answer(self, text: str, date: datetime.datetime) -> None:
        """Process a message of the bot of DTEK."""
        outage = parse_outage(text)
        request = parse_request(text) if outage is None else None
        if request is not None:
            self.request = request
            self.request_message = BotMessage(text, date)
        if outage is not None or request is not None:
            self.last_message = BotMessage(text, date)

        if self._step is not None and not self._step.done():
            self._step.set_result(text)
        if self._answers is None and outage is not None:
            # An outage is clear even when its question was not seen
            self._start_answers()
        if self._answers is not None and request is None:
            self._answers.append(text)
            self._answers_date = date
            self._drop_commit()
            self._cancel_commit = async_call_later(
                self.hass, ANSWER_QUIET, self._commit_answers
            )
        if request is not None:
            self.async_update_listeners()

    @callback
    def _start_answers(self) -> None:
        """Collect the answers to a new question about outages."""
        self._drop_commit()
        self._answers = []
        self._answered.clear()

    @callback
    def _drop_commit(self) -> None:
        """Do not wait for the last answer any more."""
        if self._cancel_commit is not None:
            self._cancel_commit()
            self._cancel_commit = None

    @callback
    def _commit_answers(self, _now: datetime.datetime) -> None:
        """
        Show the collected answers.

        When only another address is named the outage is unknown, not absent:
        the house was without electricity in a half of such answers.
        """
        self._cancel_commit = None
        answers = [text for text in self._answers or [] if not is_noise(text)]
        if not answers:
            # Only the menu: not an answer to the question
            return
        self._answers = None
        outages = [o for o in map(parse_outage, answers) if o is not None]
        self.outage = find_outage(outages, self.address)
        self.no_outages = not outages and any(map(is_no_outages, answers))
        self.other_addresses = [o.address for o in outages if o is not self.outage]
        self.last_reply = "\n\n".join(answers)
        self.last_success = self._answers_date
        self.status = DtekBotStatus.OK
        self._answered.set()
        if self._ask_lock.locked():
            self.async_update_listeners()
        else:
            # The user has asked: count the time to the next question from now
            self._plan_next(answered=True)
            self.async_set_updated_data(None)

    async def _send(self, text: str) -> None:
        """Send one of the reading questions."""
        self._own_text = (text, dt_utils.utcnow())
        await self.api.send_query(self._connection_id, self._chat_id, text)

    async def _send_step(self, text: str) -> str:
        """Send a question and return the next message of the bot."""
        self._step = self.hass.loop.create_future()
        try:
            await self._send(text)
            async with asyncio.timeout(STEP_TIMEOUT):
                return await self._step
        finally:
            self._step = None

    async def _ask_outages(self) -> None:
        """
        Ask about outages from the main menu.

        Every section of the bot takes only its own buttons, and after a pause
        the first message is lost, so the menu is always opened first.
        """
        self._start_answers()
        await self._send_step(TEXT_MENU)
        await asyncio.sleep(MENU_DELAY)
        self._start_answers()
        await self._send(TEXT_OUTAGES)
        async with asyncio.timeout(ANSWER_TIMEOUT):
            await self._answered.wait()

    async def _ask_request(self) -> None:
        """Ask for the state of the request about no electricity."""
        self._answers = None
        prompt = await self._send_step(TEXT_REQUEST_STATUS)
        if "тип заявки" not in prompt.casefold():
            # The bot is in another section: do not go on blindly
            LOGGER.debug("Unexpected answer about the request")
            return
        text = await self._send_step(TEXT_REQUEST_POWER)
        if self.request is None and not is_noise(text):
            # Unknown wording: show the text, do not guess the state
            self.request_message = BotMessage(text, dt_utils.utcnow())

    async def _async_update_data(self) -> None:
        """Ask about outages and, when it may be open, about the request."""
        async with self._ask_lock:
            try:
                async with asyncio.timeout(ANSWER_TIMEOUT):
                    await self._caught_up.wait()
            except TimeoutError as err:
                msg = "Telegram does not give the updates of the bot"
                raise UpdateFailed(msg) from err
            if self.is_user_active:
                LOGGER.debug("The user is in the chat with the bot of DTEK: skipped")
                self.update_interval = USER_ACTIVE
                return
            answered = False
            try:
                await self._ask_outages()
                answered = True
                # The bot tells about a filed request by itself, so without an
                # open one there is nothing to ask
                if self.request is None or self.request.open:
                    await self._ask_request()
            except DtekBotError as err:
                answered = False
                self._answers = None
                self.status = _status_of(err)
                raise UpdateFailed(str(err)) from err
            except TimeoutError as err:
                ignored, self._answers = self._answers, None
                if not self._answered.is_set():
                    self.status = DtekBotStatus.NO_ANSWER
                    msg = f"The bot of DTEK did not answer; ignored: {ignored or '-'}"
                    raise UpdateFailed(msg) from err
                LOGGER.debug("The bot of DTEK did not answer about the request")
            finally:
                self._plan_next(answered=answered)
                if not answered:
                    # HA tells only about the first failure in a row, but the
                    # last answer may have become stale
                    self.async_update_listeners()
