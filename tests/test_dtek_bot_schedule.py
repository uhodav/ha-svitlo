"""When the bot of DTEK is asked: by the electricity on the inputs."""

import asyncio
import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_utils

from custom_components.svitlo_kyiv.api.dtek_bot import DtekBotError
from custom_components.svitlo_kyiv.coordinator import dtek_bot as module

ONE = "binary_sensor.input_1"
TWO = "binary_sensor.input_2"
SETTLE = 0.05

HALF_HOUR = datetime.timedelta(minutes=30)
HOUR = datetime.timedelta(hours=1)
TEN_MINUTES = datetime.timedelta(minutes=10)
HALF_DAY = datetime.timedelta(hours=12)


def about(value: datetime.timedelta, expected: datetime.timedelta) -> bool:
    """Compare the intervals counted from different moments."""
    return abs(value - expected) < datetime.timedelta(seconds=5)


class Bot:
    """The coordinator with the dialogue replaced by a ready answer."""

    def __init__(self, hass: HomeAssistant, sensors: list[str]) -> None:
        """Create the coordinator."""
        self.hass = hass
        self.unload = []
        entry = MagicMock(
            data={
                "bot_token": "x",
                "bot_connection_id": "c",
                "bot_chat_id": 1,
                "bot_address": "вул. Прикладна, 1А",
                "bot_power_sensors": sensors,
            },
            pref_disable_polling=False,
        )
        # The first one is async_shutdown of the coordinator: awaited apart
        entry.async_on_unload = self.unload.append
        entry.async_create_background_task = lambda _h, coro, _n: coro.close()
        with patch.object(module, "async_get_clientsession"):
            self.c = module.DtekBotCoordinator(hass, entry)
        self.unload.clear()
        self.c._caught_up.set()
        self.c._ask_outages = self._answer
        self.c._ask_request = self._request
        self.asked = 0
        self.named = False
        self.error = None

    async def _request(self) -> None:
        pass

    async def _answer(self) -> None:
        self.asked += 1
        if self.error:
            raise self.error
        self.c.outage = SimpleNamespace(address="x") if self.named else None
        self.c.last_success = dt_utils.utcnow()

    async def set(self, *states: str, wait: float = SETTLE * 3) -> None:
        """Change the inputs and let the pause pass."""
        for entity_id, state in zip((ONE, TWO), states, strict=False):
            self.hass.states.async_set(entity_id, state)
        await asyncio.sleep(wait)


def run(scenario, states=("on", "on"), sensors=(ONE, TWO)) -> None:
    """Run a scenario in a real core of Home Assistant."""

    async def main() -> None:
        hass = HomeAssistant(".")
        try:
            for entity_id, state in zip((ONE, TWO), states, strict=False):
                hass.states.async_set(entity_id, state)
            bot = Bot(hass, list(sensors))
            bot.c.async_start()
            with patch.object(module, "POWER_SETTLE", SETTLE):
                bot.c._debounced_refresh.cooldown = 0
                await bot.c.async_refresh()
                await scenario(bot)
            for cancel in bot.unload:
                cancel()
            await bot.c.async_shutdown()
        finally:
            await hass.async_stop(force=True)

    asyncio.run(main())


@pytest.mark.parametrize(
    ("states", "named", "interval"),
    [
        (("on", "on"), False, HALF_DAY),
        (("on", "on"), True, HALF_HOUR),
        (("off", "off"), False, HALF_HOUR),
        (("on", "off"), False, HALF_HOUR),
        (("off", "off"), True, HOUR),
        (("on", "unavailable"), False, HALF_HOUR),
        (("off", "unavailable"), True, HOUR),
    ],
)
def test_interval_by_power(states, named, interval) -> None:
    """The table of the intervals."""

    async def scenario(bot: Bot) -> None:
        bot.named = named
        await bot.c.async_refresh()
        assert bot.c.update_interval == interval

    run(scenario, states)


def test_without_sensors_as_before() -> None:
    """No sensors: every 30 minutes, whatever the answer."""

    async def scenario(bot: Bot) -> None:
        assert bot.c.update_interval == HALF_HOUR
        bot.named = True
        await bot.c.async_refresh()
        assert bot.c.update_interval == HALF_HOUR

    run(scenario, sensors=())


def test_loss_then_recheck_then_regular() -> None:
    """A loss is asked about at once, in 10 minutes and then every 30."""

    async def scenario(bot: Bot) -> None:
        await bot.set("off", "off")
        assert bot.asked == 2
        assert about(bot.c.update_interval, TEN_MINUTES)
        bot.c._recheck_at = dt_utils.utcnow()
        await bot.c.async_refresh()
        assert bot.c.update_interval == HALF_HOUR

    run(scenario)


def test_loss_named_at_once() -> None:
    """The reason is known at once: no recheck."""

    async def scenario(bot: Bot) -> None:
        bot.named = True
        await bot.set("off", "off")
        assert bot.c.update_interval == HOUR

    run(scenario)


def test_return_is_asked_once() -> None:
    """The electricity is back: one question and the long interval."""

    async def scenario(bot: Bot) -> None:
        await bot.set("on", "on")
        assert bot.asked == 2
        assert bot.c.update_interval == HALF_DAY

    run(scenario, ("off", "off"))


def test_return_of_one_input_is_asked() -> None:
    """Every input counts, but only a loss is rechecked."""

    async def scenario(bot: Bot) -> None:
        await bot.set("on", "off")
        assert bot.asked == 2
        assert bot.c.update_interval == HALF_HOUR

    run(scenario, ("off", "off"))


def test_flicker_and_unavailable_are_ignored() -> None:
    """A short loss or a lost sensor is no reason to ask."""

    async def scenario(bot: Bot) -> None:
        await bot.set("off", "on", wait=SETTLE / 5)
        await bot.set("on", "on")
        await bot.set("unavailable", "unknown")
        await bot.set("on", "on")
        assert bot.asked == 1

    run(scenario)


def test_loss_hidden_by_unavailable_is_asked() -> None:
    """on -> unavailable -> off is a loss."""

    async def scenario(bot: Bot) -> None:
        await bot.set("unavailable", "on")
        await bot.set("off", "on")
        assert bot.asked == 2

    run(scenario)


def test_failure_is_repeated_soon() -> None:
    """A failed question never waits for 12 hours."""

    async def scenario(bot: Bot) -> None:
        bot.error = DtekBotError("x")
        await bot.c.async_refresh()
        assert bot.c.update_interval == HALF_HOUR
        await bot.set("off", "off")
        assert about(bot.c.update_interval, TEN_MINUTES)

    run(scenario)


def test_user_in_the_chat() -> None:
    """The question of a loss waits until the user leaves the chat."""

    async def scenario(bot: Bot) -> None:
        bot.c._user_active_at = dt_utils.utcnow()
        await bot.set("off", "off")
        assert bot.asked == 1
        assert about(bot.c.update_interval, TEN_MINUTES)
        bot.c._user_active_at = None
        await bot.c.async_refresh()
        assert about(bot.c.update_interval, TEN_MINUTES)

    run(scenario)


def test_answer_to_the_user_moves_the_next_question() -> None:
    """The user has asked and the house is named: the 12 hours do not stay."""

    async def scenario(bot: Bot) -> None:
        assert bot.c.update_interval == HALF_DAY
        bot.c._answers = ["Відповідь"]
        bot.c._answers_date = dt_utils.utcnow()
        with (
            patch.object(module, "parse_outage", return_value=MagicMock()),
            patch.object(module, "is_noise", return_value=False),
            patch.object(module, "find_outage", side_effect=lambda o, _a: o[0]),
        ):
            bot.c._commit_answers(dt_utils.utcnow())
        assert bot.c.update_interval == HALF_HOUR

    run(scenario)


def test_stale_follows_the_interval() -> None:
    """With electricity an answer lives until the next question."""

    async def scenario(bot: Bot) -> None:
        bot.c.last_success = dt_utils.utcnow() - datetime.timedelta(hours=5)
        assert not bot.c.is_stale
        bot.hass.states.async_set(ONE, "off")
        await asyncio.sleep(0)
        assert bot.c.is_stale

    run(scenario)


def test_unload_drops_the_question() -> None:
    """Nothing is asked after the entry is unloaded."""

    async def scenario(bot: Bot) -> None:
        await bot.set("off", "off", wait=SETTLE / 5)
        for cancel in bot.unload:
            cancel()
        bot.unload.clear()
        await asyncio.sleep(SETTLE * 3)
        assert bot.asked == 1

    run(scenario)
