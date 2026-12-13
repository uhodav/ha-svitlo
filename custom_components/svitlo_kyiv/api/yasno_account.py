"""
Personal account of Yasno (electricity supplier of Kyiv) by its number.

The public endpoints of the account service of the YasnoMobile app answer
without login, only by the number of the personal account:

- ``GET public/users/me/accounts/{number}/address`` - id of the account and the
  address;
- ``GET public/users/me/accounts/b2c/{id}/debt`` - balance and the last meter
  readings;
- ``GET public/users/me/accounts/b2c/{id}/recommended-amount`` - the amount to
  pay and the period of the next accrual;
- ``POST public/users/me/accounts/b2c/{id}/meter-readings`` - submit the meter
  readings: ``{"meteringReadings": [{"zone": "Day", "value": 1250}, ...]}``.
"""

from __future__ import annotations

import datetime
import json
import logging
from dataclasses import dataclass
from typing import Any

import aiohttp

LOGGER = logging.getLogger(__name__)

ACCOUNT_SERVICE_URL = "https://app.yasno.ua/api/account-service/"
ADDRESS_ENDPOINT = "public/users/me/accounts/{number}/address"
DEBT_ENDPOINT = "public/users/me/accounts/b2c/{account_id}/debt"
RECOMMENDED_AMOUNT_ENDPOINT = (
    "public/users/me/accounts/b2c/{account_id}/recommended-amount"
)
METER_READINGS_ENDPOINT = "public/users/me/accounts/b2c/{account_id}/meter-readings"

USER_AGENT = "okhttp/4.12.0"
TIMEOUT = aiohttp.ClientTimeout(total=30)

# Zones of the meter readings: option of the action -> zone of the API
ZONES: dict[str, str] = {
    "day": "Day",
    "night": "Night",
    "peak": "Peak",
    "half_peak": "HalfPeak",
    "single": "Single",
}


class YasnoAccountError(Exception):
    """Yasno did not answer or answered with an error."""


class YasnoAccountNotFoundError(YasnoAccountError):
    """Yasno does not know the account number."""


class YasnoMeterReadingsError(YasnoAccountError):
    """Yasno did not accept the meter readings."""


@dataclass(frozen=True)
class AccountAddress:
    """Id of the account and its address."""

    account_id: int
    region: str | None
    city: str | None
    street: str | None
    house: str | None
    apartment: str | None

    @property
    def text(self) -> str:
        """Address as one line: «Київ, Прикладна, 1 А, кв. 7»."""
        parts = [self.city, self.street, self.house]
        if self.apartment:
            parts.append(f"кв. {self.apartment}")
        return ", ".join(part for part in parts if part)


def _value(item: Any) -> str | None:
    """``{"id": 1, "value": "Київ"}`` -> "Київ"."""
    if isinstance(item, dict):
        return item.get("value")
    return item if isinstance(item, str) else None


def parse_address(data: dict) -> AccountAddress:
    """Answer of the address endpoint -> AccountAddress."""
    address = data.get("address") or {}
    return AccountAddress(
        account_id=int(data["accountId"]),
        region=data.get("region"),
        city=_value(address.get("city")),
        street=_value(address.get("street")),
        house=address.get("houseNumber"),
        apartment=address.get("apartmentNumber"),
    )


def parse_datetime(value: str | None) -> datetime.datetime | None:
    """ISO date of the API ('2026-11-30T00:00:00+00:00') -> aware datetime."""
    if not value:
        return None
    try:
        result = datetime.datetime.fromisoformat(value)
    except ValueError:
        LOGGER.warning("Failed to parse Yasno date: %s", value)
        return None
    if result.tzinfo is None:
        result = result.replace(tzinfo=datetime.UTC)
    return result


def _error_text(status: int, text: str) -> str:
    """Short description of an error answer."""
    return f"HTTP {status}: {text[:300]}"


async def _request(
    session: aiohttp.ClientSession,
    method: str,
    path: str,
    json_body: dict | None = None,
) -> tuple[int, Any, str]:
    """Request the account service: (status, JSON or None, text)."""
    try:
        async with session.request(
            method,
            ACCOUNT_SERVICE_URL + path,
            json=json_body,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            timeout=TIMEOUT,
        ) as response:
            text = await response.text()
            status = response.status
    except (aiohttp.ClientError, TimeoutError) as err:
        raise YasnoAccountError(str(err)) from err
    try:
        data = json.loads(text) if text else None
    except ValueError:
        data = None
    return status, data, text


class YasnoAccountApi:
    """Data of one personal account; keeps the last answers when a request fails."""

    def __init__(self, number: str, account_id: int | None = None) -> None:
        """Initialize the source."""
        self.number = number.strip()
        self.account_id = account_id
        self.address: AccountAddress | None = None
        self.debt: dict | None = None
        self.recommended: dict | None = None
        self.last_success: datetime.datetime | None = None

    async def fetch_address(
        self, session: aiohttp.ClientSession | None = None
    ) -> AccountAddress:
        """Id of the account and its address; raises YasnoAccountNotFoundError."""
        async with _session(session) as current:
            status, data, text = await _request(
                current, "GET", ADDRESS_ENDPOINT.format(number=self.number)
            )
        if status in (400, 404) or (status == 200 and not data):  # noqa: PLR2004
            raise YasnoAccountNotFoundError(self.number)
        if status != 200 or not isinstance(data, dict) or "accountId" not in data:  # noqa: PLR2004
            raise YasnoAccountError(_error_text(status, text))
        self.address = parse_address(data)
        self.account_id = self.address.account_id
        return self.address

    async def fetch_data(self) -> None:
        """
        Request the address, the balance and the amount to pay.

        Raises YasnoAccountError when nothing was received; a failed part keeps
        its last answer.
        """
        async with aiohttp.ClientSession() as session:
            if self.account_id is None or self.address is None:
                await self.fetch_address(session)
            failed = []
            for attribute, endpoint in (
                ("debt", DEBT_ENDPOINT),
                ("recommended", RECOMMENDED_AMOUNT_ENDPOINT),
            ):
                status, data, text = await _request(
                    session, "GET", endpoint.format(account_id=self.account_id)
                )
                if status == 200 and isinstance(data, dict):  # noqa: PLR2004
                    setattr(self, attribute, data)
                else:
                    failed.append(f"{endpoint}: {_error_text(status, text)}")
        if len(failed) == 2:  # noqa: PLR2004
            raise YasnoAccountError("; ".join(failed))
        for error in failed:
            LOGGER.warning("Failed to fetch the Yasno account: %s", error)
        self.last_success = datetime.datetime.now(tz=datetime.UTC)

    async def submit_meter_readings(self, readings: dict[str, int]) -> dict:
        """
        Submit the meter readings: {"Day": 1250, "Night": 640}.

        Returns the answer of Yasno ({"feeId", "balance", "isEnrolledLater"});
        raises YasnoMeterReadingsError when they are not accepted.
        """
        if self.account_id is None:
            await self.fetch_address()
        body = {
            "meteringReadings": [
                {"zone": zone, "value": int(value)} for zone, value in readings.items()
            ]
        }
        async with aiohttp.ClientSession() as session:
            status, data, text = await _request(
                session,
                "POST",
                METER_READINGS_ENDPOINT.format(account_id=self.account_id),
                body,
            )
        if status not in (200, 201):
            raise YasnoMeterReadingsError(
                error_detail(data) or _error_text(status, text)
            )
        return data if isinstance(data, dict) else {}

    # Values of the last answers

    @property
    def balance(self) -> float | None:
        """Balance of the account, UAH."""
        return _float((self.debt or {}).get("balance"))

    @property
    def last_readings(self) -> dict[str, float]:
        """Last meter readings by zone: {"Day": 1234.0, "Night": 567.0}."""
        readings = (self.debt or {}).get("lastMeterReadings") or {}
        return {
            item["zone"]: float(item["value"])
            for item in readings.get("meteringReadings") or ()
            if item.get("zone") and item.get("value") is not None
        }

    @property
    def last_readings_info(self) -> dict[str, Any]:
        """Date, method and owner of the last meter readings."""
        readings = (self.debt or {}).get("lastMeterReadings") or {}
        return {
            "date": parse_datetime(readings.get("createdOn")),
            "reading_method": readings.get("readingMethod"),
            "owner": readings.get("owner"),
        }

    @property
    def recommended_amount(self) -> float | None:
        """Amount to pay recommended by Yasno, UAH."""
        return _float((self.recommended or {}).get("recommendedAmount"))

    @property
    def recommended_amounts(self) -> list[float]:
        """Amounts offered for the payment, UAH."""
        return [
            value
            for value in (
                _float(item)
                for item in (self.recommended or {}).get("recommendedAmounts") or ()
            )
            if value is not None
        ]

    @property
    def next_accrual(self) -> tuple[datetime.datetime | None, datetime.datetime | None]:
        """Start and end of the period of the next accrual."""
        accrual = (self.recommended or {}).get("nextAccrual") or {}
        return parse_datetime(accrual.get("start")), parse_datetime(accrual.get("end"))

    @property
    def debt_details(self) -> dict[str, Any]:
        """Flags of the account from the debt answer."""
        debt = self.debt or {}
        return {
            "electric_meter_exists": debt.get("electricMeterExists"),
            "has_invoice_file": debt.get("hasInvoiceFile"),
            "is_paper_bill_required": debt.get("isPaperBillRequired"),
        }


def error_detail(data: Any) -> str | None:
    """Readable text of an error answer (ProblemDetails of ASP.NET)."""
    if not isinstance(data, dict):
        return None
    messages = [
        str((parameter.get("details") or {}).get("error"))
        for parameter in data.get("parameters") or ()
        if isinstance(parameter, dict) and (parameter.get("details") or {}).get("error")
    ]
    if messages:
        return "; ".join(messages)
    return data.get("detail") or data.get("title")


def _float(value: Any) -> float | None:
    """Number of the API or None."""
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


class _session:  # noqa: N801
    """Use the given session or a new one (closed at the end)."""

    def __init__(self, session: aiohttp.ClientSession | None) -> None:
        self._given = session
        self._own: aiohttp.ClientSession | None = None

    async def __aenter__(self) -> aiohttp.ClientSession:
        if self._given is not None:
            return self._given
        self._own = aiohttp.ClientSession()
        return self._own

    async def __aexit__(self, *args: object) -> None:
        if self._own is not None:
            await self._own.close()
