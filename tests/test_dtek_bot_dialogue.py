"""Failures, flickers and the real dialogue of the bot of DTEK."""

import asyncio
import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_utils

from custom_components.svitlo_kyiv import config_flow
from custom_components.svitlo_kyiv.api import dtek_bot as api_module
from custom_components.svitlo_kyiv.api.dtek_bot import DtekBotError, OutageKind
from custom_components.svitlo_kyiv.coordinator import dtek_bot as module
from custom_components.svitlo_kyiv.sensor import BOT_SENSOR_TYPES, BotSensor
from tests.test_dtek_bot_schedule import (
    HALF_DAY,
    HALF_HOUR,
    HOUR,
    ONE,
    SETTLE,
    TEN_MINUTES,
    TWO,
    Bot,
    run,
)

HOUSE = (
    "За адресою м. Київ, вул. Прикладна, 1А зафіксовано відключення.\n"
    "Причина: аварійні роботи.\nЧас початку: 30.12.2026 10:00"
)
OTHER = HOUSE.replace("Прикладна, 1А", "Інша, 7")
NONE = "За Вашими адресами наразі не зафіксовано відключень"
MENU = "Оберіть потрібний розділ"
NO_REQUESTS = "У вас немає відкритих заявок"


def outage_sensor(coordinator) -> BotSensor:
    """Real entity of the outage."""
    return BotSensor(coordinator, next(d for d in BOT_SENSOR_TYPES if d.key == "bot_outage"))


# ---- requirement 3


def test_r3_two_brief_flickers_cause_no_question() -> None:
    """Two flickers, each 1/5 of the pause, the second one across the timer."""

    async def scenario(bot: Bot) -> None:
        with patch.object(module, "POWER_SETTLE", 0.5):
            await bot.set("off", "on", wait=0.1)
            await bot.set("on", "on", wait=0.35)
            await bot.set("off", "on", wait=0.1)
            await bot.set("on", "on", wait=1.2)
        assert bot.asked - 1 == 0, f"{bot.asked - 1} questions for brief flickers"

    run(scenario)


def test_r3_recheck_survives_return_of_another_input() -> None:
    """Loss while the user is in the chat; the other input returns; not named."""

    async def scenario(bot: Bot) -> None:
        bot.c._user_active_at = dt_utils.utcnow()
        await bot.set("off", "off")
        await bot.set("off", "on")
        assert bot.asked == 1
        bot.c._user_active_at = None
        await bot.c.async_refresh()
        assert bot.asked == 2
        assert bot.c.update_interval == TEN_MINUTES

    run(scenario)


def test_r3_recheck_survives_the_button() -> None:
    """The button soon after a loss must not cancel the 10-minute question."""

    async def scenario(bot: Bot) -> None:
        await bot.set("off", "off")
        assert bot.c.update_interval == TEN_MINUTES
        await bot.c.async_request_refresh()
        await asyncio.sleep(0.1)
        assert bot.asked == 3
        assert bot.c.update_interval <= TEN_MINUTES

    run(scenario)


# ---- requirements 2, 5


# ---- requirement 7


def test_r7_sensor_lost_with_the_grid_is_not_12_hours() -> None:
    """The voltage sensors are fed by the inputs: a loss makes them unavailable."""

    async def scenario(bot: Bot) -> None:
        await bot.set("unavailable", "unavailable")
        await bot.c.async_refresh()
        assert bot.c.update_interval == HALF_HOUR

    run(scenario)


def test_r7_wrong_outage_is_dropped_while_questions_fail() -> None:
    """Named, the electricity is back, the bot is silent for 5 hours."""

    async def scenario(bot: Bot) -> None:
        sensor = outage_sensor(bot.c)
        shown = []
        bot.c.async_add_listener(
            lambda: shown.append(
                sensor.native_value if sensor.available else "unavailable"
            )
        )
        bot.c.outage = SimpleNamespace(kind=OutageKind.EMERGENCY)
        bot.error = DtekBotError("x")
        await bot.set("on", "on")
        for _ in range(10):
            bot.c.last_success -= HALF_HOUR
            await bot.c.async_refresh()
        assert bot.c.is_stale
        assert shown[-1] == "unavailable", f"HA still shows {shown[-1]} after 5 h"

    run(scenario, ("off", "off"))


def test_r7_one_failed_question_keeps_the_answer_for_13_hours() -> None:
    """README: 13 hours while the electricity is on."""

    async def scenario(bot: Bot) -> None:
        bot.c.last_success = dt_utils.utcnow() - HALF_DAY
        assert not bot.c.is_stale
        bot.error = DtekBotError("x")
        await bot.c.async_refresh()
        assert not bot.c.is_stale

    run(scenario)


# ---- the real dialogue with a fake Telegram


class FakeApi:
    """Telegram and the bot of DTEK."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue = asyncio.Queue()
        self.sent, self.n = [], 0
        self.outages = [NONE]
        self.fail_on = None
        self.silent = False
        self.break_updates = False

    def push(self, text: str, sender: int = 1) -> None:
        self.n += 1
        self.queue.put_nowait(
            {
                "update_id": self.n,
                "business_message": {
                    "business_connection_id": "c",
                    "chat": {"id": 1},
                    "from": {"id": sender},
                    "date": dt_utils.utcnow().timestamp(),
                    "text": text,
                },
            }
        )

    async def get_updates(self, _offset, wait):
        if not wait:
            return []
        item = await self.queue.get()
        if item is None:
            msg = "getUpdates: ClientError"
            raise DtekBotError(msg)
        return [item]

    async def send_query(self, _connection, _chat, text) -> None:
        if text == self.fail_on:
            msg = "sendMessage: TimeoutError"
            raise DtekBotError(msg)
        self.sent.append(text)
        self.push(text, sender=99)
        if self.silent:
            return
        for answer in {
            api_module.TEXT_MENU: [MENU],
            api_module.TEXT_OUTAGES: self.outages,
            api_module.TEXT_REQUEST_STATUS: ["Оберіть тип заявки"],
            api_module.TEXT_REQUEST_POWER: [NO_REQUESTS],
        }[text]:
            self.push(answer)


def run_real(scenario, states=("on", "on")) -> None:
    """Run with the real dialogue, only the delays are short."""

    async def main() -> None:
        hass = HomeAssistant(".")
        tasks, unload = [], []
        try:
            for entity_id, state in zip((ONE, TWO), states, strict=True):
                hass.states.async_set(entity_id, state)
            entry = MagicMock(
                data={
                    "bot_token": "x",
                    "bot_connection_id": "c",
                    "bot_chat_id": 1,
                    "bot_address": "вул. Прикладна, 1А",
                    "bot_power_sensors": [ONE, TWO],
                },
                pref_disable_polling=False,
            )
            entry.async_on_unload = unload.append
            entry.async_create_background_task = lambda _h, coro, _n: tasks.append(
                asyncio.ensure_future(coro)
            )
            with (
                patch.object(module, "async_get_clientsession"),
                patch.object(module, "POWER_SETTLE", SETTLE),
                patch.object(module, "ANSWER_QUIET", 0.03),
                patch.object(module, "MENU_DELAY", 0),
                patch.object(module, "STEP_TIMEOUT", 0.3),
                patch.object(module, "ANSWER_TIMEOUT", 0.3),
                patch.object(module, "RETRY_DELAY", 0.05),
            ):
                c = module.DtekBotCoordinator(hass, entry)
                unload.clear()
                c.api = api = FakeApi()
                c._debounced_refresh.cooldown = 0
                c.async_start()
                await scenario(hass, c, api)
            for cancel in unload:
                cancel()
            await c.async_shutdown()
        finally:
            for task in tasks:
                task.cancel()
            await hass.async_stop(force=True)

    asyncio.run(main())


def test_control_real_dialogue() -> None:
    """The fake works: normal, a loss, named, back."""

    async def scenario(hass, c, api) -> None:
        await c.async_refresh()
        assert (c.status, c.no_outages) == (module.DtekBotStatus.OK, True)
        assert c.update_interval == HALF_DAY
        api.outages = [OTHER, HOUSE]
        hass.states.async_set(ONE, "off")
        await asyncio.sleep(0.4)
        assert c.outage is not None
        assert c.update_interval == HOUR
        api.outages = [NONE]
        hass.states.async_set(ONE, "on")
        await asyncio.sleep(0.4)
        assert c.outage is None
        assert c.update_interval == HALF_DAY
        assert api.sent.count(api_module.TEXT_OUTAGES) == 3
        assert not c.is_user_active

    run_real(scenario)


def test_control_silent_bot_is_asked_again_soon() -> None:
    """No answer at all."""

    async def scenario(_hass, c, api) -> None:
        await c.async_refresh()
        api.silent = True
        await c.async_refresh()
        assert c.update_interval == HALF_HOUR
        assert c.status == module.DtekBotStatus.NO_ANSWER

    run_real(scenario)


def test_r7_failed_request_question_is_not_12_hours() -> None:
    """Outages are answered, then sendMessage about the request fails."""

    async def scenario(_hass, c, api) -> None:
        api.fail_on = api_module.TEXT_REQUEST_STATUS
        await c.async_refresh()
        assert not c.last_update_success
        assert c.update_interval == HALF_HOUR, (
            f"failed question, status {c.status}, next in {c.update_interval}"
        )

    run_real(scenario)


def test_r7_status_recovers_after_a_blip_of_get_updates() -> None:
    """One failed long poll, then Telegram works again."""

    async def scenario(_hass, c, api) -> None:
        await c.async_refresh()
        api.queue.put_nowait(None)
        await asyncio.sleep(0.2)
        api.push("Реклама")
        await asyncio.sleep(0.2)
        assert api.queue.empty()
        assert c.status == module.DtekBotStatus.OK, (
            f"status {c.status} until the next question in {c.update_interval}"
        )

    run_real(scenario)


# ---- requirement 8 (controls)

TOKEN = "1234567:" + "a" * 35
SAVED = {
    "group": "1.1",
    "bot_token": TOKEN,
    "bot_connection_id": "c",
    "bot_chat_id": 1,
    "bot_address": "вул. Прикладна, 1А",
    "bot_power_sensors": [ONE],
}


@pytest.mark.parametrize(
    ("form", "expected"),
    [
        ({"bot_power_sensors": [ONE]}, {"group": "1.1"}),
        ({"bot_address": " "}, {"group": "1.1"}),
        (
            {"bot_address": "вул. Прикладна, 1А", "bot_power_sensors": [ONE, TWO]},
            {**SAVED, "bot_power_sensors": [ONE, TWO]},
        ),
        ({"bot_address": "вул. Прикладна, 1А"}, {**SAVED, "bot_power_sensors": []}),
    ],
)
def test_r8_options(form, expected) -> None:
    """Removal and an empty token."""

    class Api:
        def __init__(self, *_a) -> None: ...
        async def get_me(self): ...
        async def get_dtek_chat_id(self):
            return 1

        async def get_connection(self, _i):
            return {"is_enabled": True, "rights": {"can_reply": True}}

    flow = config_flow.IntegrationOptionsFlow.__new__(config_flow.IntegrationOptionsFlow)
    flow._config_entry = SimpleNamespace(data=SAVED, options={})
    flow.hass = MagicMock()
    saved = []
    flow._save_data = lambda data: saved.append(data)
    with (
        patch.object(config_flow, "TelegramBotApi", Api),
        patch.object(config_flow, "async_get_clientsession"),
    ):
        asyncio.run(flow.async_step_bot(form))
    assert saved == [expected]
