"""Structured collection and JSON parameter descriptors."""

from typing import Any, ClassVar

from dj_design_system.parameters.base import (
    BaseParam,
    parse_json_wire_value,
    serialize_json_value,
)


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
            if not value.strip():
                raise ValueError(f"expected valid JSON for {param_type_name}.")
            parsed = parse_json_wire_value(value=value, param_type_name=param_type_name)
            if parsed is None and not self.required:
                return None
            if not isinstance(parsed, dict):
                raise ValueError(f"expected JSON object for {param_type_name}.")
            return parsed
        raise ValueError(f"expected JSON object for {param_type_name}.")


class ListParam(BaseParam):
    """Parameter accepting strict Python list values."""

    type = list
    is_structured: ClassVar[bool] = True

    def serialize(self, value: Any) -> str:
        if value is None and not self.required:
            return ""
        self._validate_type(value)
        return serialize_json_value(value)

    def deserialize(self, value: Any) -> Any:
        if self._is_optional_blank(value):
            return None
        if isinstance(value, list):
            return value
        param_type_name = type(self).__name__
        if isinstance(value, str):
            if not value.strip():
                raise ValueError(f"expected valid JSON for {param_type_name}.")
            parsed = parse_json_wire_value(value=value, param_type_name=param_type_name)
            if parsed is None and not self.required:
                return None
            if not isinstance(parsed, list):
                raise ValueError(f"expected JSON array for {param_type_name}.")
            return parsed
        raise ValueError(f"expected JSON array for {param_type_name}.")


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
            if not value.strip():
                raise ValueError(f"expected valid JSON for {param_type_name}.")
            parsed = parse_json_wire_value(value=value, param_type_name=param_type_name)
            if parsed is None and self.required:
                raise ValueError(f"expected non-null JSON value for {param_type_name}.")
            return parsed
        if isinstance(value, self.type):
            return value
        raise ValueError(f"expected valid JSON for {param_type_name}.")
