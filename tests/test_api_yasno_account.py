"""Tests for the personal account of Yasno."""

import datetime
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.svitlo_kyiv.api import yasno_account
from custom_components.svitlo_kyiv.api.yasno_account import (
    YasnoAccountApi,
    YasnoAccountError,
    YasnoAccountNotFoundError,
    YasnoMeterReadingsError,
    error_detail,
    parse_address,
)

NUMBER = "01234567890"
ACCOUNT_ID = 4242
ADDRESS = {
    "accountId": ACCOUNT_ID,
    "address": {
        "city": {"id": 1, "value": "Київ"},
        "street": {"id": 2, "value": "Прикладна"},
        "houseNumber": "1 А",
        "apartmentNumber": "7",
    },
    "region": "Kyiv",
}
DEBT = {
    "balance": 12.5,
    "lastMeterReadings": {
        "owner": "DistributionSystemOperator",
        "readingMethod": "Автоматичне зчитування",
        "meteringReadings": [
            {"zone": "Day", "value": 1234.0},
            {"zone": "Night", "value": 567.0},
        ],
        "createdOn": "2026-11-30T00:00:00+00:00",
    },
    "electricMeterExists": True,
    "hasInvoiceFile": True,
    "isPaperBillRequired": False,
}
RECOMMENDED = {
    "balance": 12.5,
    "nextAccrual": {
        "start": "2027-01-03T22:00:00+00:00",
        "end": "2027-01-09T22:00:00+00:00",
    },
    "recommendedAmount": 1450,
    "recommendedAmounts": [1450, 2900],
}
NOT_FOUND = {
    "title": "EntryNotFoundException",
    "status": 404,
    "detail": "There is nothing by the URL requested",
}


def _routes(routes):
    """Fake _request: path -> (status, data); records the calls."""
    calls = []

    async def fake(_session, method, path, json_body=None):
        calls.append((method, path, json_body))
        status, data = routes[path]
        return status, data, json.dumps(data)

    return fake, calls


@pytest.fixture
def session():
    """aiohttp.ClientSession as an async context manager."""
    instance = MagicMock()
    instance.__aenter__ = AsyncMock(return_value=instance)
    instance.__aexit__ = AsyncMock(return_value=None)
    instance.close = AsyncMock()
    with patch.object(yasno_account.aiohttp, "ClientSession", return_value=instance):
        yield instance


def _paths(account_id=ACCOUNT_ID):
    return {
        "address": f"public/users/me/accounts/{NUMBER}/address",
        "debt": f"public/users/me/accounts/b2c/{account_id}/debt",
        "recommended": f"public/users/me/accounts/b2c/{account_id}/recommended-amount",
        "readings": f"public/users/me/accounts/b2c/{account_id}/meter-readings",
    }


class TestParse:
    """Answers of the API."""

    def test_address(self):
        """Id of the account and its address."""
        address = parse_address(ADDRESS)
        assert address.account_id == ACCOUNT_ID
        assert address.text == "Київ, Прикладна, 1 А, кв. 7"

    def test_address_without_apartment(self):
        """A house without an apartment."""
        data = {**ADDRESS, "address": {**ADDRESS["address"], "apartmentNumber": None}}
        assert parse_address(data).text == "Київ, Прикладна, 1 А"

    def test_error_detail(self):
        """Validation errors are joined, otherwise detail."""
        data = {
            "detail": "ValidationError",
            "parameters": [{"code": "Id", "details": {"error": "Id is wrong"}}],
        }
        assert error_detail(data) == "Id is wrong"
        assert error_detail(NOT_FOUND) == "There is nothing by the URL requested"
        assert error_detail("text") is None


class TestFetch:
    """Requests of the account data."""

    async def test_fetch_data(self, session):  # noqa: ARG002
        """Address, balance, readings and the amount to pay."""
        paths = _paths()
        fake, calls = _routes(
            {
                paths["address"]: (200, ADDRESS),
                paths["debt"]: (200, DEBT),
                paths["recommended"]: (200, RECOMMENDED),
            }
        )
        api = YasnoAccountApi(f" {NUMBER} ")
        with patch.object(yasno_account, "_request", fake):
            await api.fetch_data()
            # The address is asked once
            await api.fetch_data()

        assert [path for _, path, _ in calls].count(paths["address"]) == 1
        assert api.account_id == ACCOUNT_ID
        assert api.balance == 12.5
        assert api.last_readings == {"Day": 1234.0, "Night": 567.0}
        assert api.last_readings_info == {
            "date": datetime.datetime(2026, 11, 30, tzinfo=datetime.UTC),
            "reading_method": "Автоматичне зчитування",
            "owner": "DistributionSystemOperator",
        }
        assert api.recommended_amount == 1450
        assert api.recommended_amounts == [1450, 2900]
        start, end = api.next_accrual
        assert start == datetime.datetime(2027, 1, 3, 22, tzinfo=datetime.UTC)
        assert end == datetime.datetime(2027, 1, 9, 22, tzinfo=datetime.UTC)
        assert api.debt_details["electric_meter_exists"] is True
        assert api.last_success is not None

    async def test_unknown_account(self, session):  # noqa: ARG002
        """404 of the address: the account is not known."""
        fake, _ = _routes({_paths()["address"]: (404, NOT_FOUND)})
        with (
            patch.object(yasno_account, "_request", fake),
            pytest.raises(YasnoAccountNotFoundError),
        ):
            await YasnoAccountApi(NUMBER).fetch_address()

    async def test_server_error(self, session):  # noqa: ARG002
        """500 of the address is not "unknown account"."""
        fake, _ = _routes({_paths()["address"]: (500, {"title": "boom"})})
        with (
            patch.object(yasno_account, "_request", fake),
            pytest.raises(YasnoAccountError) as err,
        ):
            await YasnoAccountApi(NUMBER).fetch_address()
        assert not isinstance(err.value, YasnoAccountNotFoundError)

    async def test_one_part_failed_keeps_last(self, session):  # noqa: ARG002
        """A failed part keeps its last answer; both failed - an error."""
        paths = _paths()
        api = YasnoAccountApi(NUMBER, ACCOUNT_ID)
        api.address = parse_address(ADDRESS)
        api.recommended = RECOMMENDED
        fake, _ = _routes({paths["debt"]: (200, DEBT), paths["recommended"]: (503, {})})
        with patch.object(yasno_account, "_request", fake):
            await api.fetch_data()
        assert api.debt == DEBT
        assert api.recommended == RECOMMENDED

        fake, _ = _routes({paths["debt"]: (503, {}), paths["recommended"]: (503, {})})
        with (
            patch.object(yasno_account, "_request", fake),
            pytest.raises(YasnoAccountError),
        ):
            await api.fetch_data()
        assert api.debt == DEBT


class TestSubmit:
    """Submitting the meter readings."""

    async def test_submit(self, session):  # noqa: ARG002
        """The body of the app; the answer is returned."""
        paths = _paths()
        result = {"feeId": 5, "balance": 100.0, "isEnrolledLater": False}
        fake, calls = _routes({paths["readings"]: (200, result)})
        api = YasnoAccountApi(NUMBER, ACCOUNT_ID)
        with patch.object(yasno_account, "_request", fake):
            assert (
                await api.submit_meter_readings({"Day": 1250, "Night": 640}) == result
            )
        assert calls == [
            (
                "POST",
                paths["readings"],
                {
                    "meteringReadings": [
                        {"zone": "Day", "value": 1250},
                        {"zone": "Night", "value": 640},
                    ]
                },
            )
        ]

    async def test_submit_resolves_account_id(self, session):  # noqa: ARG002
        """Without the id the address is asked first."""
        paths = _paths()
        fake, calls = _routes(
            {paths["address"]: (200, ADDRESS), paths["readings"]: (200, {})}
        )
        with patch.object(yasno_account, "_request", fake):
            await YasnoAccountApi(NUMBER).submit_meter_readings({"Single": 1})
        assert [path for _, path, _ in calls] == [paths["address"], paths["readings"]]

    async def test_rejected(self, session):  # noqa: ARG002
        """The validation message of Yasno is the error."""
        paths = _paths()
        answer = {
            "detail": "ValidationError",
            "parameters": [
                {"code": "Value", "details": {"error": "Readings are too low"}}
            ],
        }
        fake, _ = _routes({paths["readings"]: (400, answer)})
        with (
            patch.object(yasno_account, "_request", fake),
            pytest.raises(YasnoMeterReadingsError, match="Readings are too low"),
        ):
            await YasnoAccountApi(NUMBER, ACCOUNT_ID).submit_meter_readings({"Day": 1})
