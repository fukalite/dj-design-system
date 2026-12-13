"""Structured collection and JSON parameter descriptors."""

from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any, ClassVar, Unpack

from dj_design_system.parameters.base import (
    BaseParam,
    BaseParamKwargs,
    format_type_name,
    parse_json_wire_value,
    serialize_json_value,
)
from dj_design_system.parameters.dataclass import (
    is_dataclass_type,
    reconstruct_dataclass,
)


EXCLUDED_SEQUENCE_TYPES: tuple[type, ...] = (str, bytes, bytearray, memoryview)
EXCLUDED_ITERABLE_TYPES: tuple[type, ...] = (*EXCLUDED_SEQUENCE_TYPES, Mapping)
TEMPLATE_LITERAL_TYPES: tuple[type, ...] = (str, int, float, bool)


def _validate_item_type_spec(
    *,
    item_type: type[Any] | tuple[type[Any], ...] | None,
) -> type[Any] | tuple[type[Any], ...] | None:
    """Validate that item_type is None, a type, or a non-empty tuple of types."""
    if item_type is None:
        return None
    if isinstance(item_type, type):
        return item_type
    if isinstance(item_type, tuple):
        if not item_type:
            raise ValueError("item_type tuple must not be empty.")
        for entry in item_type:
            if not isinstance(entry, type):
                raise TypeError(
                    f"item_type entries must be types but got {type(entry).__name__}."
                )
        return item_type
    raise TypeError(
        f"item_type must be a type or tuple of types but got {type(item_type).__name__}."
    )


def _validate_item_count_bound(*, bound_name: str, value: int | None) -> int | None:
    """Validate that an optional collection size bound is a non-negative non-bool int."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{bound_name} must be int but got {type(value).__name__}.")
    if value < 0:
        raise ValueError(f"{bound_name} must be >= 0 but got {value}.")
    return value


def _item_matches_type(
    *,
    item: Any,
    item_type: type[Any] | tuple[type[Any], ...],
) -> bool:
    """Return True when item matches item_type, rejecting bool for int unless bool is allowed."""
    allowed_types = item_type if isinstance(item_type, tuple) else (item_type,)
    if isinstance(item, bool) and bool not in allowed_types and int in allowed_types:
        return False
    return isinstance(item, allowed_types)


def _reconstruct_mapping_item(
    *,
    item: Mapping[Any, Any],
    item_type: type[Any] | tuple[type[Any], ...],
) -> Any:
    """Reconstruct a mapping into a target item_type via dataclass or from_dict helpers."""
    candidates = item_type if isinstance(item_type, tuple) else (item_type,)
    last_error: Exception | None = None
    for candidate in candidates:
        try:
            if is_dataclass_type(candidate):
                return reconstruct_dataclass(dataclass_type=candidate, data=item)
            from_dict = getattr(candidate, "from_dict", None)
            if callable(from_dict):
                return from_dict(item)
        except (TypeError, ValueError, KeyError) as exc:
            last_error = exc
    if last_error is not None:
        raise last_error
    return item


class DictParam(BaseParam):
    """Parameter accepting strict Python dict values."""

    type = dict
    is_structured: ClassVar[bool] = True

    def serialize(self, value: Any) -> str:
        if value is None and not self.required:
            return ""
        self._validate_type(value)
        return serialize_json_value(value)

    def deserialize(self, value: Any) -> Any:
        if self._is_optional_blank(value):
            return None
        if isinstance(value, dict):
            return value
        param_type_name = type(self).__name__
        if isinstance(value, str):
            parsed = parse_json_wire_value(value=value, param_type_name=param_type_name)
            if parsed is None and not self.required:
                return None
            if not isinstance(parsed, dict):
                raise ValueError(f"expected JSON object for {param_type_name}.")
            return parsed
        raise ValueError(f"expected JSON object for {param_type_name}.")


class JSONObjectParam(DictParam):
    """DictParam subclass that also parses JSON object strings in Python assignment."""

    def clean(self, value: Any) -> Any:
        """Parse JSON object strings into dicts; pass non-strings through to validate."""
        if not isinstance(value, str):
            return value
        if self._is_optional_blank(value):
            return None
        param_type_name = type(self).__name__
        parsed = parse_json_wire_value(value=value, param_type_name=param_type_name)
        if not isinstance(parsed, dict):
            raise ValueError(f"expected JSON object for {param_type_name}.")
        return parsed


class MappingParam(BaseParam):
    """Parameter accepting strict collections.abc.Mapping values."""

    type = Mapping
    is_structured: ClassVar[bool] = True

    def serialize(self, value: Any) -> str:
        """Serialise a validated mapping to a JSON object string."""
        if value is None and not self.required:
            return ""
        self._validate_type(value)
        return serialize_json_value(dict(value))

    def deserialize(self, value: Any) -> Any:
        """Parse a JSON object string or accept an existing mapping."""
        if self._is_optional_blank(value):
            return None
        if isinstance(value, Mapping):
            return value
        param_type_name = type(self).__name__
        if isinstance(value, str):
            parsed = parse_json_wire_value(value=value, param_type_name=param_type_name)
            if parsed is None and not self.required:
                return None
            if not isinstance(parsed, dict):
                raise ValueError(f"expected JSON object for {param_type_name}.")
            return parsed
        raise ValueError(f"expected JSON object for {param_type_name}.")


class BaseCollectionParam(BaseParam):
    """Abstract base for typed, bounded collection parameters."""

    is_structured: ClassVar[bool] = True
    item_type: type[Any] | tuple[type[Any], ...] | None
    item_coercer: Callable[[Any], Any] | None
    min_items: int | None
    max_items: int | None

    def __init__(
        self,
        description: str | None = None,
        *,
        item_type: type[Any] | tuple[type[Any], ...] | None = None,
        item_coercer: Callable[[Any], Any] | None = None,
        min_items: int | None = None,
        max_items: int | None = None,
        **kwargs: Unpack[BaseParamKwargs],
    ) -> None:
        self.item_type = _validate_item_type_spec(item_type=item_type)
        if item_coercer is not None and not callable(item_coercer):
            raise TypeError(
                f"Expected callable for item_coercer but got {type(item_coercer).__name__}."
            )
        self.item_coercer = item_coercer
        self.min_items = _validate_item_count_bound(
            bound_name="min_items",
            value=min_items,
        )
        self.max_items = _validate_item_count_bound(
            bound_name="max_items",
            value=max_items,
        )
        if (
            self.min_items is not None
            and self.max_items is not None
            and self.min_items > self.max_items
        ):
            raise ValueError(
                f"min_items ({self.min_items}) must be <= max_items ({self.max_items})."
            )
        super().__init__(description=description, **kwargs)

    @property
    def type_name(self) -> str:
        """Return parameter type label including ``[item_type]`` when configured."""
        base_name = format_type_name(self.type)
        if self.item_type is not None:
            return f"{base_name}[{format_type_name(self.item_type)}]"
        return base_name

    def _validate_item_types(self, value: Sequence[Any]) -> None:
        if self.item_type is None:
            return
        expected = format_type_name(self.item_type)
        for index, item in enumerate(value):
            if not _item_matches_type(item=item, item_type=self.item_type):
                raise TypeError(
                    f"Item at index {index}: expected {expected} "
                    f"but got {type(item).__name__}."
                )

    def _validate_value(self, value: Any) -> None:
        count = len(value)
        if self.min_items is not None and count < self.min_items:
            raise ValueError(
                f"Expected at least {self.min_items} items but got {count}."
            )
        if self.max_items is not None and count > self.max_items:
            raise ValueError(
                f"Expected at most {self.max_items} items but got {count}."
            )
        self._validate_item_types(value)

    def _deserialize_item(self, *, item: Any, index: int) -> Any:
        if self.item_type is not None and _item_matches_type(
            item=item,
            item_type=self.item_type,
        ):
            return item

        reconstructed = item
        if self.item_coercer is not None:
            try:
                reconstructed = self.item_coercer(item)
            except (TypeError, ValueError, KeyError) as exc:
                raise ValueError(f"item at index {index}: {exc}") from exc
        elif self.item_type is not None and isinstance(item, Mapping):
            try:
                reconstructed = _reconstruct_mapping_item(
                    item=item,
                    item_type=self.item_type,
                )
            except (TypeError, ValueError, KeyError) as exc:
                raise ValueError(f"item at index {index}: {exc}") from exc

        if self.item_type is not None and not _item_matches_type(
            item=reconstructed,
            item_type=self.item_type,
        ):
            expected = format_type_name(self.item_type)
            raise ValueError(
                f"item at index {index}: expected {expected} "
                f"but got {type(reconstructed).__name__}."
            )
        return reconstructed

    def _is_wire_collection(self, value: Any) -> bool:
        """Return True when value is an accepted non-string wire collection."""
        return isinstance(value, Sequence) and not isinstance(
            value, EXCLUDED_SEQUENCE_TYPES
        )

    def serialize(self, value: Any) -> str:
        """Serialise a validated collection to a JSON array string."""
        if value is None and not self.required:
            return ""
        self._validate_type(value)
        items = list(value)
        self._validate_item_types(items)
        return serialize_json_value(items)

    def deserialize(self, value: Any) -> Any:
        """Parse a JSON array string or collection and reconstruct typed elements."""
        if self._is_optional_blank(value):
            return None
        param_type_name = type(self).__name__
        raw_items: Iterable[Any]
        if isinstance(value, str):
            parsed = parse_json_wire_value(value=value, param_type_name=param_type_name)
            if parsed is None and not self.required:
                return None
            if not isinstance(parsed, list):
                raise ValueError(f"expected JSON array for {param_type_name}.")
            raw_items = parsed
        elif self._is_wire_collection(value):
            raw_items = value
        else:
            raise ValueError(f"expected JSON array for {param_type_name}.")

        return [
            self._deserialize_item(item=item, index=index)
            for index, item in enumerate(raw_items)
        ]

    def format_for_template(self, param_name: str, value: Any) -> str:
        """Render collections containing non-literal objects as context variable names."""
        if isinstance(value, Sequence) and not isinstance(
            value, EXCLUDED_SEQUENCE_TYPES
        ):
            if any(not isinstance(item, TEMPLATE_LITERAL_TYPES) for item in value):
                return param_name
        return super().format_for_template(param_name, value)


class ListParam(BaseCollectionParam):
    """Parameter accepting strict Python list values with optional element typing."""

    type = list


class SequenceParam(BaseCollectionParam):
    """Parameter accepting Sequence values (excluding str/bytes) and preserving container type."""

    type = Sequence

    def _validate_type(self, value: Any) -> None:
        if isinstance(value, EXCLUDED_SEQUENCE_TYPES):
            raise TypeError(
                f"Expected {self.type_name} (excluding str/bytes) "
                f"but got {type(value).__name__}."
            )
        super()._validate_type(value)


class IterableParam(BaseCollectionParam):
    """Permissive collection parameter materialising iterables (excluding str/bytes/Mapping) to list."""

    type = Iterable

    def clean(self, value: Any) -> Any:
        """Materialise non-string/non-mapping iterables into a list for safe repeated iteration."""
        if value is None or isinstance(value, EXCLUDED_ITERABLE_TYPES):
            return value
        if isinstance(value, Iterable):
            return list(value)
        return value

    def _validate_type(self, value: Any) -> None:
        if isinstance(value, EXCLUDED_ITERABLE_TYPES):
            raise TypeError(
                f"Expected {self.type_name} (excluding str/bytes/Mapping) "
                f"but got {type(value).__name__}."
            )
        super()._validate_type(value)

    def _is_wire_collection(self, value: Any) -> bool:
        return isinstance(value, Iterable) and not isinstance(
            value, EXCLUDED_ITERABLE_TYPES
        )


class JSONParam(BaseParam):
    """Parameter accepting any JSON-compatible value."""

    type = (dict, list, str, int, float, bool)
    is_structured: ClassVar[bool] = True

    def serialize(self, value: Any) -> str:
        if value is None and not self.required:
            return ""
        self._validate_type(value)
        return serialize_json_value(value)

    def deserialize(self, value: Any) -> Any:
        if self._is_optional_blank(value):
            return None
        param_type_name = type(self).__name__
        if isinstance(value, str):
            parsed = parse_json_wire_value(value=value, param_type_name=param_type_name)
            if parsed is None and self.required:
                raise ValueError(f"expected non-null JSON value for {param_type_name}.")
            return parsed
        if isinstance(value, self.type):
            return value
        raise ValueError(f"expected valid JSON for {param_type_name}.")
