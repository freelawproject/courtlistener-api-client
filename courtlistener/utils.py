import difflib
import re
from collections.abc import Iterable
from contextlib import suppress
from datetime import date
from typing import TYPE_CHECKING, Any, get_args

from pydantic import BaseModel, TypeAdapter, ValidationInfo
from pydantic.fields import FieldInfo

from courtlistener.exceptions import InvalidFieldsError, InvalidIDError

if TYPE_CHECKING:
    from courtlistener.models import Endpoint


def did_you_mean(value: Any, choices: Iterable[Any]) -> str:
    """Suggest near-miss matches for value from choices."""
    originals: dict[str, str] = {}
    for choice in choices:
        originals.setdefault(str(choice).casefold(), str(choice))
    matches = difflib.get_close_matches(
        str(value).casefold(), list(originals), n=3, cutoff=0.6
    )
    if not matches:
        return ""
    return f" Did you mean: {', '.join(originals[m] for m in matches)}?"


def flatten_filters(
    filters: dict[str, Any], prefix: str = ""
) -> dict[str, Any]:
    """Flatten nested filter dicts into double-underscore notation."""
    result: dict[str, Any] = {}

    for key, value in filters.items():
        full_key = f"{prefix}__{key}" if prefix else key

        if isinstance(value, dict):
            result.update(flatten_filters(value, full_key))
        elif key == "range" and isinstance(value, (list, tuple)):
            result[full_key] = ",".join(str(v) for v in value)
        else:
            result[full_key] = value

    return result


def unflatten_filters(filters: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}

    for key, value in filters.items():
        if "__" in key:
            parts = key.split("__", 1)
            key = parts[0]
            value = {parts[1]: value}

        if isinstance(value, dict):
            result[key] = result.get(key, {})
            if not isinstance(result[key], dict):
                raise ValueError(f"Incompatible values for {key}")
            for subkey, subvalue in value.items():
                if subkey in result[key]:
                    raise ValueError(
                        f"Incompatible values for {key}__{subkey}"
                    )
                result[key][subkey] = subvalue
        else:
            if key in result:
                raise ValueError(f"Incompatible values for {key}")
            result[key] = value

    for key, value in result.items():
        if isinstance(value, dict):
            result[key] = unflatten_filters(value)
    return result


def validate_model_fields(
    model: type["Endpoint"], fields: str | list[str]
) -> list[str]:
    if isinstance(fields, str):
        fields = fields.split(",")
    # Don't enforce choices if no `fields` field.
    if "fields" in model.model_fields:
        extra = model.model_fields["fields"].json_schema_extra
        if isinstance(extra, dict):
            choices = extra.get("choices")
            if isinstance(choices, list):
                values = []
                for choice in choices:
                    if isinstance(choice, dict):
                        values.append(choice["value"])
                known = [*values, *model.nested_fields]
                invalid_fields = [f for f in fields if f not in known]
                if invalid_fields:
                    suggestions = "".join(
                        did_you_mean(f, known) for f in invalid_fields
                    ) + filter_only_hint(model, invalid_fields)
                    raise InvalidFieldsError(
                        f"Invalid fields: {invalid_fields}.{suggestions}\n"
                        f"Fields must be one of: {values}"
                    )
    return fields


def validate_id(model: type["Endpoint"], id: int | float | str) -> str:
    """Check that an id looks like one of the endpoint's, for use in a path."""
    if isinstance(id, float) and float(id).is_integer():
        id = int(id)
    value = str(id)
    field = model.model_fields.get("id")
    if field is not None and int in get_args(field.annotation):
        pattern, expected = r"[0-9]+", "are integers"
    else:
        pattern = r"[A-Za-z0-9_-]+"
        expected = "have only letters, digits, `_` and `-`"
    if not re.fullmatch(pattern, value):
        raise InvalidIDError(
            f"Invalid id {value!r}: `{model.endpoint_id}` ids {expected}."
        )
    return value


def get_endpoint_model_from_info(info: ValidationInfo) -> type["Endpoint"]:
    from courtlistener.models import ENDPOINTS

    if info.config is not None:
        model_name = info.config["title"]
        for model in ENDPOINTS.values():
            if model.__name__ == model_name:
                return model
    raise ValueError(f"Model for {info.field_name} not found")


def json_schema_extra(field: FieldInfo) -> dict[str, Any]:
    """A model field's ``json_schema_extra``, or an empty dict when it has
    none. The generated models always set it as a dict, never a callable."""
    extra = field.json_schema_extra
    return extra if isinstance(extra, dict) else {}


def related_validator(
    value: Any, info: ValidationInfo
) -> str | int | dict[str, Any] | None:
    from courtlistener.models import ENDPOINTS

    if value is None or isinstance(value, str | int):
        return value

    model = get_endpoint_model_from_info(info)
    field = model.model_fields[str(info.field_name)]
    extra = json_schema_extra(field)
    if not isinstance(value, dict):
        raise ValueError(f"Invalid value '{value}' for {info.field_name}")
    value = {k: v for k, v in value.items() if v is not None}
    related_class_name = extra.get("related_class_name", None)
    if related_class_name is None:
        # Return raw value if there isn't a schema for the related field.
        return value
    related_model = None
    for model in ENDPOINTS.values():
        if model.__name__ == related_class_name:
            related_model = model
            break
    if related_model is None:
        raise ValueError(f"Related model for {info.field_name} not found")
    return related_model.model_validate(value).model_dump(by_alias=True)


def get_choice_dict_from_info(
    info: ValidationInfo,
) -> dict[str, str] | dict[int, str]:
    """Get the choice dictionary for a field."""
    model = get_endpoint_model_from_info(info)
    field = model.model_fields[str(info.field_name)]
    extra = json_schema_extra(field)
    choices = extra.get("choices", [])
    choice_dict = {
        choice["value"]: choice["display_name"] for choice in choices
    }
    if info.field_name == "fields":
        choice_dict |= {name: name for name in model.nested_fields}
    return choice_dict


def get_valid_choice(
    choice: str | int | None, choice_dict: dict[str, str] | dict[int, str]
) -> str | int | None:
    """Get a valid choice from a choice dictionary.

    Falls back to the display name if the choice is not found in values.
    Returns None if choice is not valid.
    """
    if choice in choice_dict:
        return choice
    for value, display_name in choice_dict.items():
        if choice == display_name:
            return value
    # Tolerate string-typed numerics for int-keyed choices
    if isinstance(choice, str) and choice.lstrip("-").isdigit():
        as_int = int(choice)
        if as_int in choice_dict:
            return as_int
    return None


def filter_only_hint(model: type["Endpoint"], names: Iterable[Any]) -> str:
    """Flag names that are filters on *model*, not returnable fields."""
    return "".join(
        f" `{name}` is a filter on this endpoint, not a returnable field."
        for name in names
        if isinstance(name, str)
        and name != "fields"
        and name in model.model_fields
    )


def numbered_suffix_hint(
    part: Any, choice_dict: dict[str, str] | dict[int, str]
) -> str:
    """Explain a value that is a valid choice plus a trailing number."""
    if not isinstance(part, str):
        return ""
    base = part.rstrip("0123456789")
    if not base or base == part:
        return ""
    by_key = {str(k): v for k, v in choice_dict.items()}
    name = by_key.get(base)
    if name is None:
        return ""
    # Only claim there are no numbered IDs when there really are none.
    if any(k != base and k.rstrip("0123456789") == base for k in by_key):
        return ""
    return (
        f" `{part}` is not an ID: CourtListener has no numbered "
        f"subdivisions of `{base}` ({name}); that single ID covers all "
        "of them."
    )


def invalid_choice_error(
    field_name: str | None,
    invalid_parts: list[Any],
    choice_dict: dict[str, str] | dict[int, str],
    *,
    within: str | None = None,
    hint: str = "",
) -> ValueError:
    """Build a compact invalid-choice error with near-miss suggestions."""
    invalid_parts = list(dict.fromkeys(invalid_parts))
    candidates = list(choice_dict) + list(choice_dict.values())
    # Fuzzy matching is O(candidates) per part; bound it for long lists.
    suggestions = "".join(
        did_you_mean(part, candidates)
        + numbered_suffix_hint(part, choice_dict)
        for part in invalid_parts[:5]
    )
    noun = "value" if len(invalid_parts) == 1 else "values"
    named = ", ".join(f"'{part}'" for part in invalid_parts)
    context = f" in '{within}'" if within else ""
    return ValueError(
        f"Invalid {noun} {named}{context} for {field_name}."
        f"{suggestions}{hint} "
        "The field's schema lists the valid values; MCP clients can use "
        "the `get_choices` tool for long lists such as court IDs."
    )


def unsupported_lookup_error(
    field_name: str | None, lookup: dict[str, Any]
) -> ValueError:
    """Reject a lookup such as `court__exact` that a field doesn't take."""
    flat = flatten_filters(lookup, str(field_name))
    noun = "lookups" if len(flat) > 1 else "lookup"
    named = ", ".join(f"'{key}'" for key in flat) or "'{}'"
    return ValueError(
        f"Invalid {noun} {named} for {field_name}: pass the value to "
        f"`{field_name}` directly."
    )


def flatten_choice_values(values: list[Any]) -> list[Any]:
    """Flatten nested lists and `{"in": ...}`: `x__in` means `x`."""
    flat: list[Any] = []
    for value in values:
        if isinstance(value, dict) and value.keys() == {"in"}:
            value = value["in"]
        if isinstance(value, list):
            flat.extend(flatten_choice_values(value))
        else:
            flat.append(value)
    return flat


def takes_lookups(info: ValidationInfo, lookups: dict[str, Any]) -> bool:
    """Whether a field's filter model, if it has one, takes these lookups."""
    field = get_endpoint_model_from_info(info).model_fields[
        str(info.field_name)
    ]
    return bool(lookups) and any(
        isinstance(arg, type)
        and issubclass(arg, BaseModel)
        and lookups.keys() <= arg.model_fields.keys()
        for arg in get_args(field.annotation)
    )


def choice_validator(
    value: Any, info: ValidationInfo
) -> None | int | str | dict[str, Any]:
    if value is None:
        return None
    choice_dict = get_choice_dict_from_info(info)
    if isinstance(value, list):
        values = flatten_choice_values(value)
        if len(values) != 1:
            raise ValueError(f"{info.field_name} takes one value.")
        value = values[0]
    if isinstance(value, dict):
        if takes_lookups(info, value):
            return value
        raise unsupported_lookup_error(info.field_name, value)
    valid_value = get_valid_choice(value, choice_dict)
    if valid_value is not None:
        return valid_value
    raise invalid_choice_error(info.field_name, [value], choice_dict)


def multiple_choice_validator(
    values: Any, info: ValidationInfo
) -> None | int | str | list[int | str]:
    if values is None:
        return None
    choice_dict = get_choice_dict_from_info(info)
    values_list = flatten_choice_values(
        values if isinstance(values, list) else [values]
    )
    for value in values_list:
        if isinstance(value, dict):
            raise unsupported_lookup_error(info.field_name, value)
    if not choice_dict:
        # No known choices to check against: only split the values.
        return [
            token
            for value in values_list
            for token in re.split(r"[,\s]+", str(value))
            if token
        ]
    valid_values: list[int | str] = []
    invalid_parts: list[Any] = []
    within = None
    for value in values_list:
        # Strip stray leading/trailing delimiters
        cleaned = value.strip(" ,\t\r\n") if isinstance(value, str) else value
        valid_value = get_valid_choice(cleaned, choice_dict)
        if valid_value is not None:
            valid_values.append(valid_value)
            continue
        # Fallback for space- or comma-separated values
        tokens = (
            [t for t in re.split(r"[,\s]+", cleaned) if t]
            if isinstance(cleaned, str)
            else []
        )
        token_values = [get_valid_choice(t, choice_dict) for t in tokens]
        if len(tokens) > 1 and all(v is not None for v in token_values):
            valid_values.extend(token_values)  # type: ignore[arg-type]
            continue
        # Name tokens only when some token is independently valid
        if len(tokens) > 1 and any(v is not None for v in token_values):
            invalid_parts.extend(
                t for t, v in zip(tokens, token_values) if v is None
            )
            within = value
        else:
            invalid_parts.append(cleaned)
    if invalid_parts:
        if len(values_list) > 1:
            within = None
        hint = ""
        if info.field_name == "fields":
            model = get_endpoint_model_from_info(info)
            hint = filter_only_hint(model, invalid_parts)
        raise invalid_choice_error(
            info.field_name,
            invalid_parts,
            choice_dict,
            within=within,
            hint=hint,
        )
    return valid_values[0] if len(valid_values) == 1 else valid_values


def in_pre_validator(
    value: Any, info: ValidationInfo
) -> list[int | str] | None:
    if value is None:
        return None
    if isinstance(value, dict):
        if value.keys() != {"in"}:
            raise unsupported_lookup_error(info.field_name, value)
        value = value["in"]
        if isinstance(value, str):
            value = value.split(",")
    if isinstance(value, int | str):
        return [value]
    if isinstance(value, list):
        valid_values = []
        for v in value:
            if not isinstance(v, int | str):
                raise ValueError(f"Invalid value '{v}' for {info.field_name}")
            valid_values.append(v)
        return valid_values
    raise ValueError(f"Invalid value '{value}' for {info.field_name}")


def try_coerce_ints(
    value: list[int | str] | int | str, info: ValidationInfo
) -> list[int | str] | int | str:
    if isinstance(value, int | str):
        try:
            return int(value)
        except ValueError:
            return value
    valid_values = []
    for v in value:
        if isinstance(v, str):
            try:
                v = int(v)
            except ValueError:
                pass
        valid_values.append(v)
    return valid_values


def in_post_validator(
    value: int | str | list[int | str], info: ValidationInfo
) -> int | str | dict[str, str]:
    if isinstance(value, list):
        return {"in": ",".join([str(v) for v in value])}
    return value


def comma_separated_post_validator(
    value: str | list[str], info: ValidationInfo
) -> str:
    if isinstance(value, list):
        return ",".join([str(v) for v in value])
    return value


def is_relative_date_string(value: str) -> bool:
    units = r"(d|days?|m|months?|y|years?)"

    formats = [
        rf"(\d+\s*{units}\s*ago)",
        rf"(-\d+\s*{units})",
        rf"(past\s*\d+\s*{units})",
    ]

    relative_date_pattern = re.compile(
        rf"^({'|'.join(formats)})$", re.IGNORECASE
    )
    return relative_date_pattern.match(value) is not None


def relative_date_validator(
    value: Any, info: ValidationInfo
) -> None | str | date:
    if value is None:
        return None
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        if is_relative_date_string(value):
            return value
        date_adapter = TypeAdapter(date)
        with suppress(Exception):
            return date_adapter.validate_python(value)
    raise ValueError(
        f"'{value}' is not a valid value for {info.field_name}. "
        f"Expected a date or a pattern like '3 days ago', '-2m', 'past 1 year'."
    )


def search_model_validator(data):
    from courtlistener.models import ENDPOINTS

    endpoint_types = {
        "o": "opinion_search",
        "r": "recap_search",
        "d": "recap_docket_search",
        "rd": "recap_document_search",
        "p": "judge_search",
        "oa": "oral_argument_search",
    }

    endpoint_type = data.pop("type") or "o"

    endpoint_model = ENDPOINTS[endpoint_types[endpoint_type]]
    data = {k: v for k, v in data.items() if v is not None}
    return endpoint_model(**data).model_dump(by_alias=True)


def inline_refs(node, defs, seen=None):
    """Recursively replace JSON-Schema ``$ref`` pointers with their definitions."""
    if isinstance(node, list):
        return [inline_refs(item, defs, seen) for item in node]
    if not isinstance(node, dict):
        return node

    ref = node.get("$ref")
    if ref is not None:
        name = ref.rsplit("/", 1)[-1]
        nodes_seen = seen or frozenset()
        if name in nodes_seen:
            return {"type": "object"}
        target = defs.get(name, {})
        resolved = inline_refs(target, defs, nodes_seen | {name})
        siblings = {
            key: inline_refs(value, defs, seen)
            for key, value in node.items()
            if key != "$ref"
        }
        return {**resolved, **siblings}

    return {key: inline_refs(value, defs, seen) for key, value in node.items()}
