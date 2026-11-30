import os
from functools import cache
from importlib.metadata import PackageNotFoundError, version

DEFAULT_API_BASE_URL = "https://www.courtlistener.com/api/rest/v4"

DISTRIBUTION_NAME = "courtlistener-api-client"


def get_api_base_url() -> str:
    """Return the CourtListener REST API root, without a trailing slash."""
    return (
        os.environ.get("COURTLISTENER_API_BASE_URL") or DEFAULT_API_BASE_URL
    ).rstrip("/")


def get_api_token() -> str | None:
    """Return the CourtListener API token from the environment, if set."""
    return os.environ.get("COURTLISTENER_API_TOKEN") or None


@cache
def get_package_version() -> str:
    """Return the installed SDK version, or ``"unknown"`` outside an install."""
    try:
        return version(DISTRIBUTION_NAME)
    except PackageNotFoundError:
        return "unknown"


def get_user_agent(user_agent: str | None = None) -> str:
    """Return the SDK's ``User-Agent``, with a caller's *user_agent* first."""
    token = f"courtlistener-api-client/{get_package_version()} (API Client; Free Law Project)"
    user_agent = (user_agent or "").strip()
    if not user_agent:
        return token
    if not (user_agent.isascii() and user_agent.isprintable()):
        raise ValueError(
            "user_agent must be printable ASCII, with no control characters."
        )
    return f"{user_agent} {token}"
