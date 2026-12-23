"""Unit tests for `Resource.get` id handling.

JSON clients often send integral floats (5.0) for integer ids; the
filter path already coerces these via the pydantic endpoint models, so
`get` matches that tolerance when building the URL.
"""

from unittest.mock import MagicMock

import pytest

from courtlistener import (
    Alerts,
    DocketAlerts,
    DocketTags,
    InvalidIDError,
    Prayers,
    Tags,
)
from courtlistener.models import ENDPOINTS
from courtlistener.sync_client.resource import Resource

BAD_IDS = [
    "",
    "..",
    "../courts/scotus",
    "%2e%2e%2fcourts",
    "https://example.com/",
    "1?fields=id",
    "1#x",
    "1\n",
    5.5,
]


class TestGetIdNormalization:
    def _requested_path(self, id, endpoint="dockets"):
        client = MagicMock()
        client._request = MagicMock(return_value={})
        Resource(client, ENDPOINTS[endpoint]).get(id)
        return client._request.call_args.args[1]

    def test_integral_float_is_normalized(self):
        assert self._requested_path(5.0).endswith("/5/")

    def test_int_passes_through(self):
        assert self._requested_path(5).endswith("/5/")

    def test_str_passes_through(self):
        assert self._requested_path("scotus", "courts").endswith("/scotus/")

    @pytest.mark.parametrize("endpoint", ["dockets", "courts", "prayers"])
    @pytest.mark.parametrize("id", BAD_IDS)
    def test_malformed_id_is_rejected(self, id, endpoint):
        with pytest.raises(InvalidIDError, match="Invalid id"):
            self._requested_path(id, endpoint)

    def test_word_is_rejected_where_ids_are_integers(self):
        with pytest.raises(InvalidIDError, match="`dockets` ids are integers"):
            self._requested_path("scotus")


@pytest.mark.parametrize(
    "resource,method",
    [
        (Alerts, "update"),
        (Alerts, "delete"),
        (DocketAlerts, "update"),
        (DocketAlerts, "delete"),
        (DocketTags, "delete"),
        (Prayers, "delete"),
        (Tags, "update"),
        (Tags, "delete"),
    ],
)
def test_writes_reject_a_malformed_id(resource, method):
    client = MagicMock()
    with pytest.raises(InvalidIDError):
        getattr(resource(client), method)("../dockets/1")
    client._request.assert_not_called()
