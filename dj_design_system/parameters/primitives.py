"""Primitive non-numeric parameter descriptors (bool, UUID, file, image)."""

import uuid
import warnings
from typing import Any

from django.core.files import File
from django.core.files.images import ImageFile

from dj_design_system.parameters.base import (
    MISSING,
    TRUTHY_BOOL_STRINGS,
    BaseParam,
    generate_bool_css_class,
)


EXPECTED_UUID_ERROR = "expected UUID."


class BoolParam(BaseParam):
    """Parameter accepting Python boolean values."""

    type = bool

    def serialize(self, value: Any) -> str:
        if value is None and not self.required:
            return ""
        self._validate_type(value)
        return "true" if value else "false"

    def deserialize(self, value: Any) -> Any:
        if self._is_optional_blank(value):
            return None
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.lower() in TRUTHY_BOOL_STRINGS
        return bool(value)

    def get_css_classes(self, param_name: str, value: Any) -> list[str]:
        if isinstance(self.css_class, str):
            return [self.css_class] if value else []
        if self.css_class:
            return generate_bool_css_class(param_name, value)
        return super().get_css_classes(param_name, value)


class BoolCSSClassParam(BoolParam):
    """Deprecated alias for BoolParam(css_class=True)."""

    def __init__(
        self,
        description: str | None = None,
        *,
        required: bool | None = True,
        default: Any = MISSING,
    ) -> None:
        warnings.warn(
            "BoolCSSClassParam is deprecated. Use BoolParam(css_class=True) instead.",
            DeprecationWarning,
            stacklevel=2,
        )
        super().__init__(
            description,
            required=required,
            default=default,
            css_class=True,
        )


class UUIDParam(BaseParam):
    """Parameter accepting uuid.UUID instances."""

    type = uuid.UUID

    def deserialize(self, value: Any) -> Any:
        if self._is_optional_blank(value):
            return None
        if isinstance(value, uuid.UUID):
            return value
        if isinstance(value, str):
            try:
                return uuid.UUID(value.strip())
            except (ValueError, TypeError) as exc:
                raise ValueError("expected valid UUID.") from exc
        raise ValueError(EXPECTED_UUID_ERROR)

    def format_for_template(self, param_name: str, value: Any) -> str:
        return param_name


class FileParam(BaseParam):
    """Parameter accepting Django File instances."""

    type = File

    def format_for_template(self, param_name: str, value: Any) -> str:
        return param_name


class ImageParam(BaseParam):
    """Parameter accepting Django ImageFile instances."""

    type = ImageFile

    def format_for_template(self, param_name: str, value: Any) -> str:
        return param_name
