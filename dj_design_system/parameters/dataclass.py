"""Dataclass parameter descriptor and recursive wire reconstruction helpers."""

import dataclasses
import functools
import inspect
import re
import types
import typing
from collections.abc import Mapping, Sequence
from enum import Enum
from typing import Any, ClassVar, TypeAlias, Unpack

from django.utils.functional import cached_property as django_cached_property

from dj_design_system.parameters.base import (
    BaseParam,
    BaseParamKwargs,
    parse_json_wire_value,
    serialize_json_value,
    should_omit_attr_value,
)


DataAttrSpec: TypeAlias = str | tuple[str, str]
_NON_SPEC_SEQUENCE_TYPES: tuple[type, ...] = (str, bytes, bytearray, memoryview)
_PROPERTY_DESCRIPTOR_TYPES: tuple[type, ...] = (
    property,
    functools.cached_property,
    django_cached_property,
)
_VALID_DATA_ATTR_SEGMENT_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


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
    """Return True when attr_name is a dataclass field or a property descriptor."""
    if attr_name in field_names:
        return True
    static_attr = inspect.getattr_static(dataclass_type, attr_name, None)
    return isinstance(static_attr, _PROPERTY_DESCRIPTOR_TYPES)


def _normalise_data_attr_segment(*, raw: str, label: str) -> str:
    """Normalise a data-* attribute segment to lowercase kebab-case and validate HTML5 syntax."""
    cleaned = raw.strip().lower().replace("_", "-")
    if not cleaned:
        raise ValueError(f"{label} must not be blank.")
    if not _VALID_DATA_ATTR_SEGMENT_RE.match(cleaned):
        raise ValueError(
            f"{label} {raw!r} must use ASCII letters, digits, underscores, "
            "or single internal hyphens."
        )
    return cleaned


def _parse_data_attr_entries(
    *,
    entries: Sequence[DataAttrSpec],
    config_name: str,
) -> tuple[tuple[str, str], ...]:
    """Validate and normalise generic DataAttrSpec sequences to (field_name, attr_slug)."""
    if isinstance(entries, _NON_SPEC_SEQUENCE_TYPES) or not isinstance(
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
        if not field_name or not raw_attr.strip():
            raise ValueError(f"{config_name} entries must not contain blank names.")

        attr_slug = _normalise_data_attr_segment(
            raw=raw_attr,
            label=f"{config_name} attribute name",
        )
        normalised.append((field_name, attr_slug))
    return tuple(normalised)


def _validate_dataclass_attr_entries(
    *,
    entries: Sequence[DataAttrSpec],
    config_name: str,
    dataclass_type: type[Any],
    field_names: frozenset[str],
) -> tuple[tuple[str, str], ...]:
    """Parse data-attribute specs and verify every referenced attribute exists on dataclass_type."""
    parsed = _parse_data_attr_entries(entries=entries, config_name=config_name)
    for field_name, _ in parsed:
        if not _is_allowed_dataclass_attr(
            dataclass_type=dataclass_type,
            attr_name=field_name,
            field_names=field_names,
        ):
            raise ValueError(
                f"DataclassParam {config_name} references '{field_name}', "
                f"which is not a field or property on {dataclass_type.__name__}."
            )
    return parsed


def _validate_data_attr_prefix(*, prefix: str | bool | None) -> str | bool | None:
    """Validate optional data_attr_prefix, canonicalising False to None."""
    if prefix is None or prefix is False:
        return None
    if prefix is True:
        return True
    if isinstance(prefix, str):
        stripped = prefix.strip()
        if not stripped:
            raise ValueError("data_attr_prefix must not be blank.")
        if stripped.lower().startswith(("data-", "data_")):
            raise ValueError(
                "data_attr_prefix must not start with 'data-' (the 'data-' prefix is added automatically)."
            )
        return _normalise_data_attr_segment(raw=stripped, label="data_attr_prefix")
    raise TypeError(
        f"data_attr_prefix must be str, bool, or None, got {type(prefix).__name__}."
    )


class DataclassParam(BaseParam):
    """Parameter accepting strict instances of a declared dataclass type.

    Declarative ``data-*`` HTML attribute mappings can be configured without
    subclassing:

    * ``bool_data_attrs`` – sequence of field/property names or
      ``(field_name, attr_name)`` tuples emitting ``data-*`` attributes
      formatted according to ``attr_style``. ``None`` values are omitted and
      ``Enum`` values are unwrapped via ``.value`` before truthiness checks.
    * ``str_data_attrs`` – sequence of field/property names or
      ``(field_name, attr_name)`` tuples emitting string ``data-*`` attributes
      respecting ``allow_empty_attr``. ``Enum`` values unwrap to ``.value`` and
      ``bool`` values format as ``"true"``/``"false"`` regardless of
      ``attr_style``.
    * ``data_attr_prefix`` – optional prefix applied to emitted ``data-*``
      names: a string emits ``data-<prefix>-<attr>``, ``True`` derives the
      prefix from the parameter name, and ``None``/``False`` emits unprefixed
      ``data-<attr>``. Set ``data_attr_prefix`` (for example ``True``) when
      multiple parameters on the same component contribute to ``{attrs}`` so
      emitted ``data-*`` names stay distinct.

    Referenced attributes must be declared dataclass fields or ``@property`` /
    ``@cached_property`` descriptors on ``dataclass_type``.
    """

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
        normalised_bool = _validate_dataclass_attr_entries(
            entries=bool_data_attrs,
            config_name="bool_data_attrs",
            dataclass_type=dataclass_type,
            field_names=field_names,
        )
        normalised_str = _validate_dataclass_attr_entries(
            entries=str_data_attrs,
            config_name="str_data_attrs",
            dataclass_type=dataclass_type,
            field_names=field_names,
        )
        seen_attrs: set[str] = set()
        for _, attr_slug in (*normalised_bool, *normalised_str):
            if attr_slug in seen_attrs:
                raise ValueError(
                    "DataclassParam maps multiple entries to duplicate "
                    f"data attribute '{attr_slug}'."
                )
            seen_attrs.add(attr_slug)

        self.dataclass_type = dataclass_type
        self.type = dataclass_type
        self.bool_data_attrs = normalised_bool
        self.str_data_attrs = normalised_str
        self.data_attr_prefix = _validate_data_attr_prefix(prefix=data_attr_prefix)
        super().__init__(description=description, **kwargs)
        self._validate_base_attr_collisions(param_name=None)

    def _validate_base_attr_collisions(self, *, param_name: str | None) -> None:
        if not self.bool_data_attrs and not self.str_data_attrs:
            return
        if self.data_attr_prefix is True and param_name is None:
            return

        emitted_keys = {
            self._resolve_data_attr_name(
                param_name=param_name or "",
                attr_slug=attr_slug,
            )
            for _, attr_slug in (*self.bool_data_attrs, *self.str_data_attrs)
        }
        base_keys: set[str] = set()
        if isinstance(self.attr, str):
            base_keys.add(self.attr.strip().lower())
        elif self.attr is True and param_name is not None:
            base_keys.add(param_name.lower().replace("_", "-"))

        if isinstance(self.data_attr, str):
            base_keys.add(f"data-{self.data_attr.strip().lower()}")
        elif self.data_attr is True and param_name is not None:
            base_keys.add(f"data-{param_name.lower().replace('_', '-')}")

        collisions = sorted(emitted_keys & base_keys)
        if collisions:
            raise ValueError(
                f"DataclassParam declarative data attribute '{collisions[0]}' "
                "collides with BaseParam attr/data_attr."
            )

    def __set_name__(self, owner: Any, name: str) -> None:
        super().__set_name__(owner, name)
        self._validate_base_attr_collisions(param_name=name)

    def _resolve_data_attr_name(self, *, param_name: str, attr_slug: str) -> str:
        if self.data_attr_prefix is True:
            prefix = _normalise_data_attr_segment(
                raw=param_name,
                label="data_attr_prefix",
            )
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
            raw = getattr(value, field_name)
            if isinstance(raw, Enum):
                raw = raw.value
            if raw is None:
                continue
            attr_key = self._resolve_data_attr_name(
                param_name=param_name, attr_slug=attr_slug
            )
            attrs[attr_key] = bool(raw)

        for field_name, attr_slug in self.str_data_attrs:
            raw = getattr(value, field_name)
            if isinstance(raw, Enum):
                raw = raw.value
            if should_omit_attr_value(raw, allow_empty_attr=self.allow_empty_attr):
                continue
            if isinstance(raw, bool):
                raw = str(raw).lower()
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
