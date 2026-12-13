"""Tests for the check of a request copied from the browser."""

from unittest.mock import AsyncMock, patch

from custom_components.svitlo_kyiv import config_flow
from custom_components.svitlo_kyiv.api.dtek_address import (
    DtekAddressCaptchaError,
    DtekAddressError,
)

from .test_api_dtek_address import CURL_BASH, STREET

ANSWER = {"result": True, "data": {"10": {}, "2": {}, "1-1": {}}}


async def _validate(side_effect):
    fetch = AsyncMock(side_effect=side_effect)
    with (
        patch.object(config_flow, "fetch_street", fetch),
        patch.object(config_flow.asyncio, "sleep", AsyncMock()),
    ):
        return await config_flow.validate_request(CURL_BASH, STREET), fetch


async def test_captcha_once_then_answer() -> None:
    """One captcha page is retried; the second answer is used."""
    (errors, credentials, _, houses), fetch = await _validate(
        [DtekAddressCaptchaError("<html>"), ANSWER]
    )
    assert errors == {}
    assert houses == ["1-1", "2", "10"]
    assert credentials is not None
    assert fetch.await_count == 2


async def test_captcha_twice_is_not_cannot_connect() -> None:
    """A captcha page is told apart from a website that does not answer."""
    (errors, credentials, _, houses), _ = await _validate(
        [DtekAddressCaptchaError("<html>"), DtekAddressCaptchaError("<html>")]
    )
    assert errors == {"base": "captcha_dtek"}
    assert credentials is not None
    assert houses == []


async def test_no_answer_is_cannot_connect() -> None:
    """A timeout or an error of the website stays cannot_connect_dtek."""
    (errors, _, _, _), fetch = await _validate(DtekAddressError("timeout"))
    assert errors == {"base": "cannot_connect_dtek"}
    assert fetch.await_count == 1


async def test_new_imperva_cookies_are_kept() -> None:
    """Imperva cookies set by the answer are added to the credentials."""

    async def fetch(_street, _credentials, new_cookies):
        new_cookies["incap_ses_1_2"] = "fresh"
        return ANSWER

    with patch.object(config_flow, "fetch_street", fetch):
        errors, credentials, _, _ = await config_flow.validate_request(
            CURL_BASH, STREET
        )
    assert errors == {}
    assert credentials.imperva["incap_ses_1_2"] == "fresh"
