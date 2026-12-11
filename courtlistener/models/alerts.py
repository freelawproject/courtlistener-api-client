from __future__ import annotations

from typing import Annotated, Any, Literal
from urllib.parse import parse_qs, urlencode

from pydantic import BaseModel, BeforeValidator, ConfigDict, model_validator

from courtlistener.utils import (
    flatten_filters,
    search_model_validator,
    unflatten_filters,
)

RateType = Literal["rt", "dly", "wly", "mly", "off"]
AlertsType = Literal["o", "r", "d", "oa"]
RECAP_ALERT_TYPES = ("r", "d")


def normalize_search_query(query: str | dict[str, Any] | None) -> str | None:
    """Normalize and validate a search query, returning a URL query string."""
    if query is None:
        return None
    if isinstance(query, str):
        parsed = parse_qs(query, keep_blank_values=True)
        params = {k: v[0] if len(v) == 1 else v for k, v in parsed.items()}
    else:
        params = dict(query)

    params = unflatten_filters(params)
    params.setdefault("type", "o")
    validated = search_model_validator(params)
    flat = flatten_filters(validated)
    flat = {k: v for k, v in flat.items() if v is not None}

    return urlencode(flat, doseq=True)


def check_alert_type(
    query: str | dict[str, Any] | None, alert_type: str | None
) -> None:
    """Check that alert_type fits the type of a normalized query."""
    if not isinstance(query, str):
        return
    query_type = parse_qs(query).get("type", ["o"])[0]
    if query_type in RECAP_ALERT_TYPES:
        if alert_type not in RECAP_ALERT_TYPES:
            raise ValueError(
                "RECAP queries need alert_type 'r' (cases and filings) "
                "or 'd' (cases only)."
            )
    elif alert_type is not None and alert_type != query_type:
        raise ValueError(
            f"alert_type {alert_type!r} doesn't match the query's type "
            f"{query_type!r}; leave alert_type out for non-RECAP queries."
        )


class AlertsCreate(BaseModel):
    """Validation model for creating a search alert."""

    model_config = ConfigDict(extra="forbid")

    name: str
    query: Annotated[
        str | dict[str, Any] | None,
        BeforeValidator(normalize_search_query),
    ]
    rate: RateType
    alert_type: AlertsType | None = None

    @model_validator(mode="after")
    def _check_alert_type(self) -> AlertsCreate:
        check_alert_type(self.query, self.alert_type)
        return self


class AlertsUpdate(BaseModel):
    """Validation model for updating a search alert."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    query: Annotated[
        str | dict[str, Any] | None,
        BeforeValidator(normalize_search_query),
    ] = None
    rate: RateType | None = None
    alert_type: AlertsType | None = None

    @model_validator(mode="after")
    def _check_alert_type(self) -> AlertsUpdate:
        # Without a query, the stored alert's type is unknown.
        check_alert_type(self.query, self.alert_type)
        return self
