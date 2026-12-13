"""String parameter descriptors."""

import warnings
from collections.abc import Sequence
from typing import Any

from dj_design_system.parameters.base import (
    MISSING,
    BaseParam,
    generate_str_css_class,
)


class StrParam(BaseParam):
    """Parameter accepting Python string values."""

    type = str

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
