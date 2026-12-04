"""The ``User-Agent`` the SDK sends to CourtListener."""

from importlib.metadata import PackageNotFoundError
from unittest.mock import patch

import pytest

from courtlistener import AsyncCourtListener, CourtListener
from courtlistener.settings import get_package_version, get_user_agent


@pytest.fixture(autouse=True)
def fresh_version():
    get_package_version.cache_clear()
    yield
    get_package_version.cache_clear()


class TestGetUserAgent:
    def test_default_names_the_sdk_and_its_version(self):
        with patch("courtlistener.settings.version", return_value="9.8.7"):
            assert get_user_agent() == (
                "courtlistener-api-client/9.8.7 (API Client; Free Law Project)"
            )

    def test_caller_token_goes_first(self):
        with patch("courtlistener.settings.version", return_value="9.8.7"):
            assert get_user_agent("MyApp/1.0 (+https://example.com)") == (
                "MyApp/1.0 (+https://example.com) "
                "courtlistener-api-client/9.8.7 (API Client; Free Law Project)"
            )

    @pytest.mark.parametrize("blank", ["", " ", "\t"])
    def test_blank_caller_token_is_ignored(self, blank):
        assert get_user_agent(blank) == get_user_agent()

    def test_caller_token_is_stripped(self):
        assert get_user_agent(" MyApp/1.0\n") == (
            f"MyApp/1.0 {get_user_agent()}"
        )

    @pytest.mark.parametrize("bad", ["My\nApp/1.0", "Caf\u00e9/1.0", "a\x00b"])
    def test_invalid_caller_token_is_rejected(self, bad):
        with pytest.raises(ValueError, match="user_agent"):
            get_user_agent(bad)

    def test_version_is_unknown_outside_an_install(self):
        with patch(
            "courtlistener.settings.version",
            side_effect=PackageNotFoundError,
        ):
            assert get_package_version() == "unknown"

    def test_version_comes_from_the_installed_package(self):
        assert get_package_version() != "unknown"


@pytest.mark.parametrize("client_cls", [CourtListener, AsyncCourtListener])
class TestClientUserAgent:
    def test_default_header(self, client_cls):
        cl = client_cls(api_token="t")
        assert cl.client.headers["User-Agent"] == get_user_agent()

    def test_caller_user_agent_is_prepended(self, client_cls):
        cl = client_cls(api_token="t", user_agent="MyApp/1.0")
        assert cl.client.headers["User-Agent"] == (
            f"MyApp/1.0 {get_user_agent()}"
        )

    def test_invalid_user_agent_fails_at_construction(self, client_cls):
        with pytest.raises(ValueError, match="user_agent"):
            client_cls(api_token="t", user_agent="My\nApp/1.0")
