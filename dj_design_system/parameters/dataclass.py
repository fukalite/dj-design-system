"""Dataclass parameter descriptor and recursive wire reconstruction helpers."""

import dataclasses
import types
import typing
from collections.abc import Mapping, Sequence
from enum import Enum
from typing import Any, ClassVar, Unpack

from dj_design_system.parameters.base import (
    BaseParam,
    BaseParamKwargs,
    parse_json_wire_value,
    serialize_json_value,
    should_omit_attr_value,
)


DataAttrSpec = str | tuple[str, str]


def is_dataclass_type(candidate: Any) -> bool:
    """Return True when candidate is a dataclass class rather than an instance."""
    return isinstance(candidate, type) and dataclasses.is_dataclass(candidate)


def _matches_plain_type(*, value: Any, annotation: Any) -> bool:
    """Return True when value matches a non-generic runtime type annotation."""
    if typing.get_origin(annotation) is not None or not isinstance(annotation, type):
        return False
    if annotation is int and isinstance(value, bool):
        return False
    return isinstance(value, annotation)


def _is_compatible_union_branch(*, annotation: Any, value: Any) -> bool:
    """Return True when a union branch can structurally reconstruct value."""
    origin = typing.get_origin(annotation)
    if isinstance(value, Mapping):
        return is_dataclass_type(annotation) or origin in (dict, Mapping)
    if isinstance(value, (list, tuple)):
        return annotation is tuple or origin in (tuple, list, Sequence)
    return False


def _reconstruct_union_value(*, args: tuple[Any, ...], value: Any) -> Any:
    """Reconstruct a value against a Union or Optional type annotation."""
    non_none_args = [arg for arg in args if arg is not type(None)]
    if len(non_none_args) == 1:
        return _reconstruct_field_value(annotation=non_none_args[0], value=value)

    for arg in non_none_args:
        if _matches_plain_type(value=value, annotation=arg):
            return value

    last_error: Exception | None = None
    for arg in non_none_args:
        if not _is_compatible_union_branch(annotation=arg, value=value):
            continue
        try:
            return _reconstruct_field_value(annotation=arg, value=value)
        except (TypeError, ValueError, KeyError) as exc:
            last_error = exc
    if last_error is not None:
        raise last_error
    return value


def _reconstruct_tuple_value(*, args: tuple[Any, ...], value: Any) -> Any:
    """Reconstruct a JSON-decoded list or tuple into a typed Python tuple."""
    if not isinstance(value, (list, tuple)):
        return value
    if not args:
        return tuple(value)
    if len(args) == 2 and args[1] is Ellipsis:
        return tuple(
            _reconstruct_field_value(annotation=args[0], value=item) for item in value
        )
    if len(value) != len(args):
        raise ValueError(f"Expected tuple of length {len(args)} but got {len(value)}.")
    return tuple(
        _reconstruct_field_value(annotation=arg, value=item)
        for arg, item in zip(args, value, strict=True)
    )


def _reconstruct_field_value(*, annotation: Any, value: Any) -> Any:
    """Recursively reconstruct nested dataclasses, optionals, lists, tuples, and dicts."""
    if value is None:
        return None

    if is_dataclass_type(annotation):
        if isinstance(value, annotation):
            return value
        if isinstance(value, Mapping):
            return reconstruct_dataclass(dataclass_type=annotation, data=value)
        raise ValueError(
            f"Expected {annotation.__name__} or mapping but got {type(value).__name__}."
        )

    if annotation is tuple:
        return tuple(value) if isinstance(value, list) else value

    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)

    if origin in (typing.Union, types.UnionType):
        return _reconstruct_union_value(args=args, value=value)

    if origin is tuple:
        return _reconstruct_tuple_value(args=args, value=value)

    if origin in (list, Sequence) and isinstance(value, (list, tuple)):
        if not args:
            return list(value)
        return [
            _reconstruct_field_value(annotation=args[0], value=item) for item in value
        ]

    if origin in (dict, Mapping) and isinstance(value, Mapping) and len(args) == 2:
        return {
            key: _reconstruct_field_value(annotation=args[1], value=item)
            for key, item in value.items()
        }

    return value


def reconstruct_dataclass(dataclass_type: type[Any], data: Any) -> Any:
    """Reconstruct a dataclass instance from a mapping, supporting nested structures.

    Delegates to ``dataclass_type.from_dict(data)`` when defined; otherwise
    rejects unknown keys, ignores ``init=False`` fields produced by
    ``dataclasses.asdict()``, checks missing required fields, and recursively
    reconstructs nested dataclasses, optionals, lists, tuples, and dicts.
    """
    if not is_dataclass_type(dataclass_type):
        raise TypeError(f"Expected a dataclass type but got {dataclass_type!r}.")
    if isinstance(data, dataclass_type):
        return data
    if not isinstance(data, Mapping):
        raise TypeError(
            f"Expected {dataclass_type.__name__} or mapping "
            f"but got {type(data).__name__}."
        )

    from_dict = getattr(dataclass_type, "from_dict", None)
    if callable(from_dict):
        return from_dict(data)

    all_fields = dataclasses.fields(dataclass_type)
    all_field_names = {f.name for f in all_fields}
    init_fields = {f.name: f for f in all_fields if f.init}
    unexpected = sorted(set(data.keys()) - all_field_names)
    if unexpected:
        unexpected_str = ", ".join(unexpected)
        raise ValueError(
            f"Unexpected fields for {dataclass_type.__name__}: {unexpected_str}."
        )

    missing = sorted(
        name
        for name, field_obj in init_fields.items()
        if name not in data
        and field_obj.default is dataclasses.MISSING
        and field_obj.default_factory is dataclasses.MISSING
    )
    if missing:
        missing_str = ", ".join(missing)
        raise ValueError(
            f"Missing required fields for {dataclass_type.__name__}: {missing_str}."
        )

    try:
        type_hints = typing.get_type_hints(dataclass_type)
    except (NameError, TypeError):
        type_hints = {name: field_obj.type for name, field_obj in init_fields.items()}

    reconstructed_kwargs: dict[str, Any] = {}
    for field_name in init_fields:
        if field_name not in data:
            continue
        annotation = type_hints.get(field_name, init_fields[field_name].type)
        reconstructed_kwargs[field_name] = _reconstruct_field_value(
            annotation=annotation,
            value=data[field_name],
        )
    return dataclass_type(**reconstructed_kwargs)


def _is_allowed_dataclass_attr(
    *,
    dataclass_type: type[Any],
    attr_name: str,
    field_names: frozenset[str],
) -> bool:
    """Return True when attr_name is a dataclass field or a @property on dataclass_type."""
    if attr_name in field_names:
        return True
    return isinstance(getattr(dataclass_type, attr_name, None), property)


def _normalise_data_attr_entries(
    *,
    entries: Sequence[DataAttrSpec],
    config_name: str,
    dataclass_type: type[Any],
    field_names: frozenset[str],
) -> tuple[tuple[str, str], ...]:
    """Validate and normalise declarative data-attribute mappings to (field_name, attr_slug)."""
    if isinstance(entries, (str, bytes, bytearray)) or not isinstance(
        entries, Sequence
    ):
        raise TypeError(
            f"{config_name} must be a sequence of field names or "
            f"(field_name, attr_name) tuples, got {type(entries).__name__}."
        )

    normalised: list[tuple[str, str]] = []
    for item in entries:
        if isinstance(item, str):
            raw_field, raw_attr = item, item
        elif isinstance(item, tuple) and len(item) == 2:
            raw_field, raw_attr = item
            if not isinstance(raw_field, str) or not isinstance(raw_attr, str):
                raise TypeError(
                    f"{config_name} tuple entries must contain two strings, got {item!r}."
                )
        else:
            raise TypeError(
                f"{config_name} entries must be field name strings or "
                f"(field_name, attr_name) tuples, got {item!r}."
            )

        field_name = raw_field.strip()
        attr_name = raw_attr.strip()
        if not field_name or not attr_name:
            raise ValueError(f"{config_name} entries must not contain blank names.")

        if not _is_allowed_dataclass_attr(
            dataclass_type=dataclass_type,
            attr_name=field_name,
            field_names=field_names,
        ):
            raise ValueError(
                f"DataclassParam {config_name} references '{field_name}', "
                f"which is not a field or property on {dataclass_type.__name__}."
            )

        normalised.append((field_name, attr_name.replace("_", "-")))
    return tuple(normalised)


def _validate_data_attr_prefix(*, prefix: str | bool | None) -> str | bool | None:
    """Validate optional data_attr_prefix and normalise underscores to hyphens."""
    if prefix is None or isinstance(prefix, bool):
        return prefix
    if isinstance(prefix, str):
        cleaned = prefix.strip().replace("_", "-")
        if not cleaned:
            raise ValueError("data_attr_prefix must not be blank.")
        return cleaned
    raise TypeError(
        f"data_attr_prefix must be str, bool, or None, got {type(prefix).__name__}."
    )


class DataclassParam(BaseParam):
    """Parameter accepting strict instances of a declared dataclass type."""

    is_structured: ClassVar[bool] = True
    dataclass_type: type[Any]
    bool_data_attrs: tuple[tuple[str, str], ...]
    str_data_attrs: tuple[tuple[str, str], ...]
    data_attr_prefix: str | bool | None

    def __init__(
        self,
        dataclass_type: type[Any],
        description: str | None = None,
        *,
        bool_data_attrs: Sequence[DataAttrSpec] = (),
        str_data_attrs: Sequence[DataAttrSpec] = (),
        data_attr_prefix: str | bool | None = None,
        **kwargs: Unpack[BaseParamKwargs],
    ) -> None:
        if not is_dataclass_type(dataclass_type):
            raise TypeError(
                "Expected a dataclass type for DataclassParam "
                f"but got {dataclass_type!r}."
            )
        field_names = frozenset(f.name for f in dataclasses.fields(dataclass_type))
        normalised_bool = _normalise_data_attr_entries(
            entries=bool_data_attrs,
            config_name="bool_data_attrs",
            dataclass_type=dataclass_type,
            field_names=field_names,
        )
        normalised_str = _normalise_data_attr_entries(
            entries=str_data_attrs,
            config_name="str_data_attrs",
            dataclass_type=dataclass_type,
            field_names=field_names,
        )
        seen_attrs: set[str] = set()
        for _, attr_slug in (*normalised_bool, *normalised_str):
            if attr_slug in seen_attrs:
                raise ValueError(
                    "DataclassParam maps multiple fields to duplicate "
                    f"data attribute '{attr_slug}'."
                )
            seen_attrs.add(attr_slug)

        self.dataclass_type = dataclass_type
        self.type = dataclass_type
        self.bool_data_attrs = normalised_bool
        self.str_data_attrs = normalised_str
        self.data_attr_prefix = _validate_data_attr_prefix(prefix=data_attr_prefix)
        super().__init__(description=description, **kwargs)

    def _resolve_data_attr_name(self, *, param_name: str, attr_slug: str) -> str:
        if self.data_attr_prefix is True:
            prefix = param_name.replace("_", "-")
            return f"data-{prefix}-{attr_slug}"
        if isinstance(self.data_attr_prefix, str):
            return f"data-{self.data_attr_prefix}-{attr_slug}"
        return f"data-{attr_slug}"

    def get_html_attributes(self, param_name: str, value: Any) -> dict[str, Any]:
        """Generate HTML attributes from base kwargs and declarative dataclass field mappings."""
        if value is None:
            return {}

        attrs: dict[str, Any] = super().get_html_attributes(param_name, value)
        for field_name, attr_slug in self.bool_data_attrs:
            raw = getattr(value, field_name, None)
            if raw is None:
                continue
            attr_key = self._resolve_data_attr_name(
                param_name=param_name, attr_slug=attr_slug
            )
            attrs[attr_key] = bool(raw)

        for field_name, attr_slug in self.str_data_attrs:
            raw = getattr(value, field_name, None)
            if isinstance(raw, Enum):
                raw = raw.value
            if should_omit_attr_value(raw, allow_empty_attr=self.allow_empty_attr):
                continue
            attr_key = self._resolve_data_attr_name(
                param_name=param_name, attr_slug=attr_slug
            )
            attrs[attr_key] = raw

        return attrs

    def _serialize_value(self, value: Any) -> str:
        """Encode a dataclass instance to a JSON object string."""
        return serialize_json_value(dataclasses.asdict(value))

    def deserialize(self, value: Any) -> Any:
        """Reconstruct a dataclass instance from a JSON object string or mapping."""
        if self._is_optional_blank(value):
            return None
        if isinstance(value, self.dataclass_type):
            return value
        param_type_name = self.type_name
        data: Any = value
        if isinstance(value, str):
            data = parse_json_wire_value(
                value=value,
                param_type_name=param_type_name,
            )
            if data is None and not self.required:
                return None
        if not isinstance(data, Mapping):
            raise ValueError(f"expected JSON object for {param_type_name}.")
        try:
            return reconstruct_dataclass(dataclass_type=self.dataclass_type, data=data)
        except (TypeError, ValueError, KeyError) as exc:
            raise ValueError(f"invalid data for {param_type_name}: {exc}") from exc

    def format_for_template(self, param_name: str, value: Any) -> str:
        """Render dataclass instances as template context variable names."""
        return param_name
