"""
Telegram chat bot of DTEK Kyiv grids, asked through the user's own bot.

The user connects their bot to their Telegram account (Chat Automation) for one
chat only: the chat with the bot of DTEK. The own bot writes there on behalf of
the user and receives the answers. No access to other chats is needed.

Only the texts of QUERY_TEXTS are ever sent: they read information. The section
that files a request about no electricity must never be used from here, a
request goes to a dispatcher of DTEK.
"""

from __future__ import annotations

import datetime
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any

import aiohttp

from .outage_data_ua import KYIV_TZ

if TYPE_CHECKING:
    from collections.abc import Iterable

API_URL = "https://api.telegram.org/bot{token}/{method}"
DTEK_BOT_USERNAME = "DTEKKyivskielectromerezhibot"
ALLOWED_UPDATES = ["business_connection", "business_message"]
# Telegram gives at most so many updates at once
UPDATES_LIMIT = 100

# Buttons of the bot of DTEK (their exact texts)
TEXT_MENU = "\N{TRIGRAM FOR HEAVEN} Меню"
TEXT_OUTAGES = "\N{ELECTRIC LIGHT BULB}Можливі відключення"
TEXT_REQUEST_STATUS = (
    "Перевірити статус заявки\N{RIGHT-POINTING MAGNIFYING GLASS}"
)
TEXT_REQUEST_POWER = "Відсутність електроенергії"
QUERY_TEXTS = frozenset(
    {TEXT_MENU, TEXT_OUTAGES, TEXT_REQUEST_STATUS, TEXT_REQUEST_POWER}
)

TOKEN_RE = re.compile(r"\d{6,}:[A-Za-z0-9_-]{30,}")
_OUTAGE_RE = re.compile(
    r"за адресою\s+(?P<address>.+?)\s+зафіксовано відключення",
    re.IGNORECASE | re.DOTALL,
)
_REASON_RE = re.compile(r"причина:\s*(.+)", re.IGNORECASE)
_START_RE = re.compile(r"час початку:\s*([\d.]+\s+[\d:]+)", re.IGNORECASE)
_END_RE = re.compile(
    r"час відновлення[^:]*:\s*([\d.]+\s+[\d:]+)",
    re.IGNORECASE,
)
_REQUEST_NUMBER_RE = re.compile(r"заявк\w*\D{0,10}(\d{6,})", re.IGNORECASE)
# «За Вашими адресами наразі не зафіксовано відключень»: all addresses at once
_NO_OUTAGES_RE = re.compile(r"не зафіксовано\s+відключен", re.IGNORECASE)
_REQUEST_DONE_RE = re.compile(r"виконан", re.IGNORECASE)
_REQUEST_STATUS_RE = re.compile(r"^статус:\s*(.+)", re.IGNORECASE | re.MULTILINE)
_REQUEST_ADDRESS_RE = re.compile(r"^адреса:\s*(.+)", re.IGNORECASE | re.MULTILINE)
_REQUEST_CREATED_RE = re.compile(
    r"^дата створення:\s*([\d.]+\s+[\d:]+)", re.IGNORECASE | re.MULTILINE
)
_NO_REQUESTS_RE = re.compile(r"немає відкритих заявок", re.IGNORECASE)
# Service messages of the bot: they say nothing about outages or requests
_NOISE_RE = re.compile(
    r"час очікування вичерпано|оберіть потрібний розділ|оберіть тип заявки"
    r"|якщо бажаєте подати заявку|пройти невелике опитування",
    re.IGNORECASE,
)


# House at the end of an address: 8, 8Г, 8 г, 12/3, 12/3А
_HOUSE_RE = re.compile(r"\d+(?:\s*/\s*\d+)?(?:[\s-]*[^\W\d_])?\s*$")


class OutageKind(StrEnum):
    """Kind of the outage of the house."""

    NORMAL = "normal"
    EMERGENCY = "emergency"
    PLANNED = "planned"
    STABILIZATION = "stabilization"
    OTHER = "other"


def outage_kind(reason: str) -> OutageKind:
    """Kind of the outage by its reason text."""
    text = reason.lower()
    if "авар" in text or "екстр" in text:
        return OutageKind.EMERGENCY
    if "стабіл" in text:
        return OutageKind.STABILIZATION
    if "план" in text:
        return OutageKind.PLANNED
    return OutageKind.OTHER


class DtekBotError(Exception):
    """Telegram or the bot of DTEK did not do what was asked."""

    def __init__(self, message: str, code: int | None = None) -> None:
        """Remember the error code of Telegram."""
        super().__init__(message)
        self.code = code


class DtekBotTokenError(DtekBotError):
    """The token of the own bot is wrong or revoked."""


class DtekBotConflictError(DtekBotError):
    """Another program reads the updates of the own bot."""


class DtekBotChatError(DtekBotError):
    """The own bot may not write to the chat with the bot of DTEK now."""


@dataclass(frozen=True)
class BotOutage:
    """Outage of one address from an answer of the bot."""

    address: str
    kind: OutageKind
    reason: str | None
    start: datetime.datetime | None
    end: datetime.datetime | None


@dataclass(frozen=True)
class BotRequest:
    """Request about no electricity filed by the user; `open` - not done yet."""

    open: bool
    number: str | None = None
    # Only the section «Перевірити статус заявки» tells these
    status: str | None = None
    address: str | None = None
    created: datetime.datetime | None = None


def _parse_time(match: re.Match | None) -> datetime.datetime | None:
    """'23.12.2026 17:53' (Kyiv time) -> aware datetime."""
    if match is None:
        return None
    value = " ".join(match.group(1).split())
    try:
        naive = datetime.datetime.strptime(value, "%d.%m.%Y %H:%M")  # noqa: DTZ007
    except ValueError:
        return None
    return naive.replace(tzinfo=KYIV_TZ)


def parse_outage(text: str) -> BotOutage | None:
    """Outage of an address; None when the text is not about an outage."""
    match = _OUTAGE_RE.search(text)
    if match is None:
        return None
    reason_match = _REASON_RE.search(text)
    reason = reason_match.group(1).strip().rstrip(".") if reason_match else ""
    return BotOutage(
        address=" ".join(match.group("address").split()),
        kind=outage_kind(reason),
        reason=reason or None,
        start=_parse_time(_START_RE.search(text)),
        end=_parse_time(_END_RE.search(text)),
    )


def parse_request(text: str) -> BotRequest | None:
    """State of the request; None when the text is not about a request."""
    if _NO_REQUESTS_RE.search(text):
        return BotRequest(open=False)
    match = _REQUEST_NUMBER_RE.search(text)
    if match is None:
        return None
    status = _REQUEST_STATUS_RE.search(text)
    # The bot keeps showing a done request: «Статус: Виконана. ...»
    done = status is not None and _REQUEST_DONE_RE.match(status.group(1))
    address = _REQUEST_ADDRESS_RE.search(text)
    return BotRequest(
        open=not done,
        number=match.group(1),
        status=status.group(1).strip() if status else None,
        address=address.group(1).strip() if address else None,
        created=_parse_time(_REQUEST_CREATED_RE.search(text)),
    )


def is_no_outages(text: str) -> bool:
    """Return whether the bot says that no address of the user has an outage."""
    return bool(_NO_OUTAGES_RE.search(text))


def is_noise(text: str) -> bool:
    """
    Return whether the text is only a service message (menu, time-out).

    News about a request and the answer «no outages» are never noise: the bot
    adds its prompts to them.
    """
    return (
        bool(_NOISE_RE.search(text))
        and not is_no_outages(text)
        and parse_request(text) is None
    )


def _split_address(address: str) -> tuple[set[str], str] | None:
    """'м. Київ, вул. Прикладна, 1 А' -> ({'м', 'київ', 'вул', 'прикладна'}, '1а')."""
    match = _HOUSE_RE.search(address.casefold())
    if match is None:
        return None
    words = set(re.findall(r"\w+", address.casefold()[: match.start()]))
    return words, re.sub(r"[\s-]+", "", match.group())


def is_same_address(answer: str, address: str) -> bool:
    """
    Return whether the answer names the address (street and house).

    The bot adds the city and changes the order of the words of a street from
    answer to answer. The house must match completely, so 8 is not 8Г.
    """
    named, wanted = _split_address(answer), _split_address(address)
    if named is None or wanted is None:
        return False
    return bool(wanted[0]) and wanted[0] <= named[0] and wanted[1] == named[1]


def find_outage(outages: Iterable[BotOutage], address: str) -> BotOutage | None:
    """Outage of the address among the answers."""
    return next((o for o in outages if is_same_address(o.address, address)), None)


class TelegramBotApi:
    """The few methods of the Telegram Bot API that are needed."""

    def __init__(self, session: aiohttp.ClientSession, token: str) -> None:
        """Initialize with the token of the own bot."""
        self._session = session
        self._token = token

    async def _call(
        self, method: str, params: dict[str, Any] | None = None, total: int = 30
    ) -> Any:
        """Call a method. The URL holds the token: never put it in an error."""
        try:
            async with self._session.post(
                API_URL.format(token=self._token, method=method),
                json=params or {},
                timeout=aiohttp.ClientTimeout(total=total),
            ) as response:
                answer = await response.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise DtekBotError(f"{method}: {type(err).__name__}") from None
        if isinstance(answer, dict) and answer.get("ok"):
            return answer.get("result")

        answer = answer if isinstance(answer, dict) else {}
        code = answer.get("error_code")
        message = f"{method}: {answer.get('description') or 'no answer'}"
        if code in (401, 404):
            raise DtekBotTokenError(message, code)
        if code == 409:  # noqa: PLR2004
            raise DtekBotConflictError(message, code)
        if "BUSINESS_" in message or "BOT_TO_BOT" in message:
            raise DtekBotChatError(message, code)
        raise DtekBotError(message, code)

    async def get_me(self) -> dict:
        """Return the own bot."""
        return await self._call("getMe")

    async def get_connection(self, connection_id: str) -> dict:
        """Return the connection of the own bot to the account of the user."""
        return await self._call(
            "getBusinessConnection", {"business_connection_id": connection_id}
        )

    async def get_dtek_chat_id(self) -> int:
        """Return the id of the chat with the bot of DTEK."""
        chat = await self._call("getChat", {"chat_id": f"@{DTEK_BOT_USERNAME}"})
        return chat["id"]

    async def get_updates(self, offset: int | None = None, wait: int = 0) -> list[dict]:
        """Return new updates; waits for them up to `wait` seconds."""
        params: dict[str, Any] = {"timeout": wait, "allowed_updates": ALLOWED_UPDATES}
        if offset is not None:
            params["offset"] = offset
        return await self._call("getUpdates", params, total=wait + 20)

    async def send_query(self, connection_id: str, chat_id: int, text: str) -> None:
        """Press a button of the bot of DTEK that only reads information."""
        if text not in QUERY_TEXTS:
            msg = "Only the reading sections of the bot may be used"
            raise ValueError(msg)
        await self._call(
            "sendMessage",
            {
                "business_connection_id": connection_id,
                "chat_id": chat_id,
                "text": text,
            },
        )
