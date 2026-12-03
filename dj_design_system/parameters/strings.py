"""String parameter descriptors."""

import warnings
from collections.abc import Sequence
from typing import Any, Unpack

from django.utils.safestring import SafeString

from dj_design_system.parameters.base import (
    MISSING,
    BaseParam,
    BaseParamKwargs,
    generate_str_css_class,
)


class StrParam(BaseParam):
    """Parameter accepting Python string values with Django CharField-style normalisation."""

    type = str
    strip: bool
    empty_value: str | None
    allow_blank: bool

    def __init__(
        self,
        description: str | None = None,
        *,
        strip: bool = True,
        empty_value: str | None = "",
        allow_blank: bool | None = None,
        **kwargs: Unpack[BaseParamKwargs],
    ) -> None:
        if empty_value is not None and not isinstance(empty_value, self.type):
            raise TypeError(
                f"Expected {self.type_name} or None for empty_value "
                f"but got {type(empty_value).__name__}."
            )
        required = kwargs.get("required", True)
        self.strip = bool(strip)
        self.empty_value = empty_value
        self.allow_blank = (
            (not bool(required)) if allow_blank is None else bool(allow_blank)
        )
        super().__init__(description=description, **kwargs)

    def clean(self, value: Any) -> Any:
        """Trim surrounding whitespace and normalise empty optional strings."""
        if not isinstance(value, str):
            return value
        if self.strip:
            stripped = value.strip()
            if stripped != value:
                value = (
                    SafeString(stripped) if isinstance(value, SafeString) else stripped
                )
        if not self.required and not value:
            return self.empty_value
        return value

    def _validate_value(self, value: Any) -> None:
        if not self.allow_blank and isinstance(value, str) and not value.strip():
            raise ValueError("Value must not be blank.")

    def get_css_classes(self, param_name: str, value: Any) -> list[str]:
        if isinstance(self.css_class, str):
            return [self.css_class] if value else []
        if self.css_class:
            return generate_str_css_class(value)
        return super().get_css_classes(param_name, value)


class StrCSSClassParam(StrParam):
    """Deprecated alias for StrParam(css_class=True) with mandatory choices."""

    def __init__(
        self,
        description: str | None = None,
        *,
        required: bool | None = True,
        default: Any = MISSING,
        choices: Sequence[Any],
    ) -> None:
        warnings.warn(
            "StrCSSClassParam is deprecated. Use StrParam(css_class=True) instead.",
            DeprecationWarning,
            stacklevel=2,
        )
        super().__init__(
            description,
            required=required,
            default=default,
            choices=choices,
            css_class=True,
        )
