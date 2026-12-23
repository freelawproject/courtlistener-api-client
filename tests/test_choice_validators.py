"""Unit tests for choice validation, especially the space-separated
fallback on multiple-choice fields like search's `court`.

Models frequently pass `court="scotus ca1"` (CourtListener's own
search API convention), which used to fail validation because the
whole string was looked up as a single choice. The fallback splits
such strings only when every token is an exact choice VALUE, so
multi-word display names ("Supreme Court of the United States") are
never misread as lists.
"""

import pytest
from pydantic import ValidationError

from courtlistener.models import ENDPOINTS
from courtlistener.models.generated.endpoints.docket_entries import (
    DocketEntriesEndpoint,
)
from courtlistener.models.generated.endpoints.opinion_search import (
    OpinionSearchEndpoint,
)
from courtlistener.utils import multiple_choice_validator


def uses_multiple_choice_validator(field) -> bool:
    return any(
        getattr(meta, "func", None) is multiple_choice_validator
        for meta in field.metadata
    )


def court_of(**kwargs):
    return OpinionSearchEndpoint(type="o", **kwargs).court


class TestCourtChoiceValidation:
    def test_single_value(self):
        assert court_of(court="scotus") == "scotus"

    def test_list_of_values(self):
        assert court_of(court=["scotus", "ca1"]) == "scotus,ca1"

    def test_space_separated_values(self):
        assert court_of(court="scotus ca1") == "scotus,ca1"

    def test_comma_separated_values(self):
        assert court_of(court="scotus,ca1") == "scotus,ca1"

    def test_comma_space_separated_values(self):
        assert court_of(court="scotus, ca1") == "scotus,ca1"

    def test_comma_containing_label_matches_whole(self):
        assert court_of(court="District Court, D. Alaska") == "akd"

    def test_space_separated_many(self):
        assert court_of(court="scotus ca1 ca2 cand") == "scotus,ca1,ca2,cand"

    def test_display_name_matches_whole(self):
        assert court_of(court="Supreme Court of the United States") == "scotus"

    def test_display_name_inside_list(self):
        assert (
            court_of(court=["Supreme Court of the United States", "ca1"])
            == "scotus,ca1"
        )

    def test_trailing_comma_single_value(self):
        assert court_of(court="scotus,") == "scotus"

    def test_leading_and_trailing_space_single_value(self):
        assert court_of(court=" scotus ") == "scotus"

    def test_display_name_with_trailing_comma(self):
        assert (
            court_of(court="Supreme Court of the United States,") == "scotus"
        )

    def test_space_separated_with_invalid_token_fails(self):
        with pytest.raises(ValidationError, match="scotus banana"):
            court_of(court="scotus banana")

    def test_single_invalid_value_fails(self):
        with pytest.raises(ValidationError, match="Invalid value"):
            court_of(court="not-a-court")

    def test_display_names_are_not_split(self):
        # A multi-word string that is neither a display name nor
        # all-valid-values must fail, not partially match.
        with pytest.raises(ValidationError, match="Invalid value"):
            court_of(court="Supreme Court")


def test_no_multiple_choice_value_contains_whitespace():
    """Invariant the fallback relies on: on fields validated by
    `multiple_choice_validator`, choice VALUES never contain
    whitespace, so token-wise value matching can never collide with a
    display name. (Single-choice fields like search's `order_by`
    legitimately have values with spaces -- "score desc" -- and are
    exempt.) If this ever fails, the space-separated fallback in
    `multiple_choice_validator` must be revisited.
    """
    checked = 0
    for endpoint in ENDPOINTS.values():
        for name, field in endpoint.model_fields.items():
            if not uses_multiple_choice_validator(field):
                continue
            checked += 1
            extra = getattr(field, "json_schema_extra", None) or {}
            for choice in extra.get("choices", []):
                value = choice["value"]
                assert not (
                    isinstance(value, str)
                    and any(c.isspace() or c == "," for c in value)
                ), (
                    f"{endpoint.__name__}.{name} has a choice value "
                    f"with whitespace or comma: {value!r}"
                )
    assert checked > 0, "no multiple-choice fields found; detection broken?"


class TestIntChoiceFields:
    """Int-keyed choice fields (e.g. prayers `status`) get the same
    separated-string and stringified-number tolerance."""

    def prayers_status(self, **kwargs):
        from courtlistener.models.generated.endpoints.prayers import (
            PrayersEndpoint,
        )

        return PrayersEndpoint(**kwargs).status

    def test_int_value_unchanged(self):
        assert self.prayers_status(status=1) == 1

    def test_stringified_int(self):
        assert self.prayers_status(status="1") == 1

    def test_space_separated_ints(self):
        # Multi-value REST filters serialize to the `__in` lookup form;
        # the separated string must land identically to a real list.
        assert self.prayers_status(status="1 2") == self.prayers_status(
            status=[1, 2]
        )

    def test_comma_separated_ints(self):
        assert self.prayers_status(status="1,2") == self.prayers_status(
            status=[1, 2]
        )

    def test_invalid_int_fails(self):
        with pytest.raises(ValidationError, match="Invalid value"):
            self.prayers_status(status="99")


class TestRelatedPassthrough:
    """Sentry MCP-1J: related filters whose target has no standalone
    endpoint (clusters.citations -> Citation) crashed with
    AttributeError because FieldInfo.json_schema_extra defaults to None
    (the attribute always exists, so a getattr default never applies).
    Such fields now pass the sub-filter dict through unvalidated; the
    API validates server-side.
    """

    def test_citations_dict_passes_through(self):
        from courtlistener.models.generated.endpoints.clusters import (
            ClustersEndpoint,
        )

        model = ClustersEndpoint(citations={"page": "60", "volume": "662"})
        assert model.citations == {"page": "60", "volume": "662"}

    def test_none_subfilters_dropped(self):
        from courtlistener.models.generated.endpoints.clusters import (
            ClustersEndpoint,
        )

        model = ClustersEndpoint(citations={"volume": "662", "page": None})
        assert model.citations == {"volume": "662"}

    def test_non_dict_still_rejected(self):
        from courtlistener.models.generated.endpoints.clusters import (
            ClustersEndpoint,
        )

        with pytest.raises(ValidationError, match="citations"):
            ClustersEndpoint(citations=[1, 2])

    def test_validated_related_field_still_validates(self):
        from courtlistener.models.generated.endpoints.clusters import (
            ClustersEndpoint,
        )

        # docket resolves to DocketsEndpoint and must keep validating.
        with pytest.raises(ValidationError):
            ClustersEndpoint(docket={"not_a_real_docket_field": 1})


class TestDidYouMeanErrors:
    """Invalid-choice errors suggest near misses instead of dumping the
    full choice dict (court alone is 470 entries / ~10k chars). The bad
    ids here are the most common model hallucinations from Sentry MCP-G.
    """

    def error_for(self, court):
        with pytest.raises(ValidationError) as exc_info:
            court_of(court=court)
        return str(exc_info.value)

    @pytest.mark.parametrize(
        "bad,expected_suggestion",
        [
            ("njsupct", "nysupct"),
            ("texapp2", "texapp"),
            ("fladistctapp1", "fladistctapp"),
            ("ganctapp", "gactapp"),
            ("okno", "oknd"),
        ],
    )
    def test_hallucinated_ids_get_suggestions(self, bad, expected_suggestion):
        msg = self.error_for(bad)
        assert "Did you mean" in msg
        assert expected_suggestion in msg

    def test_choice_dict_not_dumped(self):
        msg = self.error_for("njsupct")
        assert "Supreme Court of the United States" not in msg
        assert len(msg) < 600

    def test_mixed_tokens_suggest_only_invalid(self):
        # 'scotus' is valid; suggestions should target 'texapp2' only.
        msg = self.error_for("scotus texapp2")
        assert "texapp" in msg
        assert "Did you mean" in msg

    def test_points_to_get_choices(self):
        assert "get_choices" in self.error_for("njsupct")

    def test_single_choice_field_also_compact(self):
        from courtlistener.models.generated.endpoints.opinion_search import (
            OpinionSearchEndpoint,
        )

        with pytest.raises(ValidationError) as exc_info:
            OpinionSearchEndpoint(type="o", order_by="relevance desc")
        msg = str(exc_info.value)
        assert "Did you mean" in msg or "get_choices" in msg
        assert len(msg) < 600


class TestSuggestionQuality:
    """Review nits on PR 228: case-only mismatches must still get
    suggestions, and multi-word typos must be matched whole rather
    than split into per-word suggestion noise.
    """

    def error_for(self, court):
        with pytest.raises(ValidationError) as exc_info:
            court_of(court=court)
        return str(exc_info.value)

    def test_case_only_mismatch_gets_suggestion(self):
        msg = self.error_for("SCOTUS")
        assert "scotus" in msg

    def test_multiword_typo_matched_whole(self):
        msg = self.error_for("Supreme Court")
        # Whole-string matches, not per-word fragments.
        assert "Supreme Court" in msg.split("Did you mean")[1]
        assert "prsupreme" not in msg
        assert "ortc" not in msg

    def test_comma_containing_typo_matched_whole(self):
        msg = self.error_for("District Court, D. Nonexistent")
        assert "District Court, D." in msg.split("Did you mean")[1]

    def test_genuine_list_still_suggests_per_token(self):
        msg = self.error_for("scotus texapp2")
        assert "texapp" in msg


class TestInvalidChoiceNaming:
    """Errors name the bad entries, not the whole input (Sentry MCP-76)."""

    def recap_documents_error(self, fields):
        with pytest.raises(ValidationError) as exc_info:
            ENDPOINTS["recap_documents"](fields=fields)
        return str(exc_info.value)

    def test_comma_string_names_only_the_bad_entry(self):
        msg = self.recap_documents_error("id,document_number,not_a_field")
        assert "Invalid value 'not_a_field' in " in msg

    def test_list_names_every_bad_entry(self):
        msg = self.recap_documents_error(["id", "bogus_one", "bogus_two"])
        assert "Invalid values 'bogus_one', 'bogus_two' for fields" in msg

    def test_filter_name_requested_as_field_gets_hint(self):
        msg = self.recap_documents_error(["page_count", "docket_entry"])
        assert "`docket_entry` is a filter on this endpoint" in msg

    def test_no_filter_hint_for_other_choice_fields(self):
        with pytest.raises(ValidationError) as exc_info:
            court_of(court="scotus banana")
        assert "is a filter" not in str(exc_info.value)

    def test_duplicates_named_once(self):
        msg = self.recap_documents_error(["bogus", "bogus", "id"])
        assert "Invalid value 'bogus' for fields" in msg

    def test_suggestions_bounded_for_long_lists(self):
        with pytest.raises(ValidationError) as exc_info:
            court_of(court=[f"scotus{i}" for i in range(500)])
        assert str(exc_info.value).count("Did you mean") <= 5


class TestNumberedSuffixHint:
    """A valid court ID plus a trailing number stays an error, and the
    message says the bare ID has no numbered subdivisions (#266)."""

    def error_for(self, court):
        with pytest.raises(ValidationError) as exc_info:
            court_of(court=court)
        return str(exc_info.value)

    @pytest.mark.parametrize(
        "bad,base,name",
        [
            ("texapp1", "texapp", "Court of Appeals of Texas"),
            ("texapp14", "texapp", "Court of Appeals of Texas"),
            ("fladistctapp3", "fladistctapp", "District Court of Appeal"),
            ("lactapp5", "lactapp", "Louisiana Court of Appeal"),
        ],
    )
    def test_names_the_statewide_id(self, bad, base, name):
        msg = self.error_for(bad)
        assert f"`{bad}` is not an ID" in msg
        assert f"no numbered subdivisions of `{base}` ({name}" in msg

    def test_value_is_still_rejected(self):
        with pytest.raises(ValidationError):
            court_of(court="texapp1")

    @pytest.mark.parametrize("real", ["ca1", "ca11", "bap10"])
    def test_real_digit_suffixed_ids_validate(self, real):
        assert court_of(court=real) == real

    def test_list_with_one_bad_token(self):
        msg = self.error_for("tex texapp1")
        assert "'texapp1'" in msg and "'tex'" not in msg
        assert "no numbered subdivisions of `texapp`" in msg

    def test_no_hint_when_bare_form_is_not_a_court(self):
        msg = self.error_for("ca12")
        assert "numbered subdivisions" not in msg

    def test_no_hint_without_a_trailing_number(self):
        msg = self.error_for("calsupct")
        assert "numbered subdivisions" not in msg
        assert "Did you mean" in msg

    def test_bare_digits_get_no_hint(self):
        msg = self.error_for("123")
        assert "numbered subdivisions" not in msg

    def test_no_claim_when_the_court_has_numbered_ids(self):
        from courtlistener.utils import numbered_suffix_hint

        choices = {"ca": "Circuit", "ca1": "First", "ca2": "Second"}
        assert numbered_suffix_hint("ca9", choices) == ""
        assert "no numbered subdivisions" in numbered_suffix_hint(
            "texapp1", {"texapp": "Court of Appeals of Texas"}
        )


class TestLookupOnChoiceField:
    """`x__in` on a multiple-choice field means `x`; other lookups are
    validation errors, not TypeErrors."""

    def error_for(self, endpoint, **kwargs):
        with pytest.raises(ValidationError) as exc_info:
            ENDPOINTS[endpoint](**kwargs)
        return str(exc_info.value)

    def test_in_lookup_is_accepted(self):
        courts = ENDPOINTS["courts"](jurisdiction__in="F,FS")
        assert courts.jurisdiction == ["F", "FS"]

    def test_nested_in_with_a_list(self):
        courts = ENDPOINTS["courts"](jurisdiction={"in": ["F", "FS"]})
        assert courts.jurisdiction == ["F", "FS"]

    def test_in_inside_a_list(self):
        courts = ENDPOINTS["courts"](jurisdiction=["F", {"in": "FS"}])
        assert courts.jurisdiction == ["F", "FS"]

    def test_in_lookup_on_fields(self):
        courts = ENDPOINTS["courts"](fields__in="id,jurisdiction")
        plain = ENDPOINTS["courts"](fields="id,jurisdiction")
        assert courts.fields == plain.fields

    def test_nested_lists_are_flattened(self):
        courts = ENDPOINTS["courts"](jurisdiction=[["F"], ["FS"]])
        assert courts.jurisdiction == ["F", "FS"]

    def test_in_lookup_values_still_validated(self):
        msg = self.error_for("courts", jurisdiction__in="bogus")
        assert "Invalid value 'bogus' for jurisdiction" in msg

    def test_other_lookup_is_an_error(self):
        msg = self.error_for("courts", jurisdiction__exact="FS")
        assert (
            "Invalid lookup 'jurisdiction__exact' for jurisdiction: pass "
            "the value to `jurisdiction` directly." in msg
        )

    def test_several_lookups_named(self):
        msg = self.error_for(
            "courts", jurisdiction__exact="F", jurisdiction__gt="FS"
        )
        assert (
            "Invalid lookups 'jurisdiction__exact', 'jurisdiction__gt'" in msg
        )

    def test_single_choice_in_lookup(self):
        msg = self.error_for("debts", value_code__in="J,K")
        assert "Invalid lookup 'value_code__in' for value_code" in msg

    def test_single_choice_one_item_list(self):
        assert ENDPOINTS["debts"](value_code=["J"]).value_code == "J"

    def test_single_choice_several_values(self):
        msg = self.error_for("debts", value_code=["J", "K"])
        assert "value_code takes one value." in msg

    @pytest.mark.parametrize(
        "endpoint,lookup,value,expected",
        [
            ("scotus_documents", "ocr_status__gte", 3, {"gte": 3}),
            (
                "scotus_documents",
                "ocr_status__range",
                [1, 2],
                {"range": (1, 2)},
            ),
            ("audio", "stt_status__lt", "2", {"lt": 2}),
            ("people", "dob_state__startswith", "N", {"startswith": "N"}),
        ],
    )
    def test_single_choice_supported_lookup(
        self, endpoint, lookup, value, expected
    ):
        model = ENDPOINTS[endpoint](**{lookup: value})
        field = getattr(model, lookup.split("__")[0])
        assert field.model_dump(exclude_none=True) == expected

    def test_single_choice_unsupported_lookup(self):
        msg = self.error_for("scotus_documents", ocr_status__exact=3)
        assert "Invalid lookup 'ocr_status__exact' for ocr_status" in msg

    def test_supported_in_lookup_still_works(self):
        # prayers `status` has an `in` filter, handled by in_pre_validator.
        assert ENDPOINTS["prayers"](status__in="1,2").status == {"in": "1,2"}

    def test_unsupported_lookup_on_in_field(self):
        msg = self.error_for("prayers", status__exact=1)
        assert "Invalid lookup 'status__exact' for status" in msg

    def test_plain_values_still_work(self):
        courts = ENDPOINTS["courts"](jurisdiction="F,FS")
        assert courts.jurisdiction == ["F", "FS"]


class TestFields:
    """Every endpoint but search takes `fields` and checks its values."""

    @pytest.mark.parametrize(
        "fields",
        [["id", "url"], "id,url", "id, url", "id url", {"in": "id,url"}],
    )
    def test_fields_are_split(self, fields):
        model = ENDPOINTS["scotus_documents"](fields=fields)
        assert model.fields == "id,url"

    def test_other_lookups_are_still_errors(self):
        with pytest.raises(ValidationError, match="Invalid lookup"):
            ENDPOINTS["scotus_documents"](fields__exact="id")

    def test_every_endpoint_but_search_takes_fields(self):
        without = {
            name
            for name, model in ENDPOINTS.items()
            if "fields" not in model.model_fields
        }
        assert without == {
            name
            for name, model in ENDPOINTS.items()
            if model.endpoint == "/search/"
        }

    def test_field_names_are_known_for_every_endpoint(self):
        for name, model in ENDPOINTS.items():
            if model.endpoint != "/search/":
                extra = model.model_fields["fields"].json_schema_extra
                assert extra and extra["choices"], name


class TestMultipleOrderings:
    """`order_by` takes several fields, except on search (#460)."""

    @pytest.mark.parametrize(
        "value,expected",
        [
            ("-date_filed", "-date_filed"),
            ("-date_filed,-entry_number", "-date_filed,-entry_number"),
            ("-date_filed, -entry_number", "-date_filed,-entry_number"),
            (["-date_filed", "-entry_number"], "-date_filed,-entry_number"),
            (["entry_number", "-date_filed"], "entry_number,-date_filed"),
        ],
    )
    def test_fields_are_sent_comma_separated_in_order(self, value, expected):
        assert DocketEntriesEndpoint(order_by=value).order_by == expected

    def test_each_field_is_checked(self):
        with pytest.raises(ValidationError, match="Invalid value '-bogus'"):
            DocketEntriesEndpoint(order_by="-date_filed,-bogus")

    def test_search_takes_one(self):
        with pytest.raises(ValidationError, match="Invalid value"):
            OpinionSearchEndpoint(
                type="o", order_by="dateFiled desc,citeCount desc"
            )
        with pytest.raises(ValidationError, match="takes one value"):
            OpinionSearchEndpoint(
                type="o", order_by=["dateFiled desc", "citeCount desc"]
            )
