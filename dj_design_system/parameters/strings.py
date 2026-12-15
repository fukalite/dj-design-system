"""String and URL parameter descriptors."""

import warnings
from collections.abc import Sequence
from typing import Any, Unpack
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.utils.functional import Promise
from django.utils.safestring import SafeString

from dj_design_system.parameters.base import (
    MISSING,
    BaseParam,
    BaseParamKwargs,
    generate_str_css_class,
    resolve_promise,
)


DEFAULT_URL_SCHEMES: tuple[str, ...] = ("http", "https")
RELATIVE_URL_PREFIXES: tuple[str, ...] = ("/", "./", "../", "?", "#")
DISALLOWED_RELATIVE_PREFIXES: tuple[str, ...] = ("//", "/\\", "\\")


class StrParam(BaseParam):
    """Parameter accepting Python string values with Django CharField-style normalisation."""

    type = str
    strip: bool
    empty_value: str | Promise | None
    allow_blank: bool

    def __init__(
        self,
        description: str | None = None,
        *,
        strip: bool = True,
        empty_value: str | Promise | None = "",
        allow_blank: bool | None = None,
        **kwargs: Unpack[BaseParamKwargs],
    ) -> None:
        if empty_value is not None and not isinstance(
            empty_value, (self.type, Promise)
        ):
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
        self._default_from_empty_value = False
        super().__init__(description=description, **kwargs)

    def _prepare_default(self, default: Any) -> Any:
        if isinstance(default, Promise):
            return default
        if (
            not self.required
            and isinstance(self.empty_value, Promise)
            and isinstance(default, str)
        ):
            normalised = default.strip() if self.strip else default
            if not normalised:
                self._default_from_empty_value = True
                return self.empty_value
        return super()._prepare_default(default)

    def _has_dynamic_default(self) -> bool:
        return isinstance(self.default, Promise)

    def resolve_default(self) -> Any:
        """Evaluate, clean, and validate a lazy default in the active locale."""
        if isinstance(self.default, Promise):
            cleaned = (
                self.clean("")
                if self._default_from_empty_value
                else self.clean(self.default)
            )
            self.validate(cleaned)
            return cleaned
        return self.default

    def clean(self, value: Any) -> Any:
        """Resolve lazy translations, trim whitespace, and normalise empty optional strings."""
        value = resolve_promise(value=value)
        if not isinstance(value, str):
            return value
        if self.strip:
            stripped = value.strip()
            if stripped != value:
                value = (
                    SafeString(stripped) if isinstance(value, SafeString) else stripped
                )
        if not self.required and not value:
            return resolve_promise(value=self.empty_value)
        return value

    def _validate_value(self, value: Any) -> None:
        if not self.allow_blank and isinstance(value, str) and not value.strip():
            raise ValueError("Value must not be blank.")

    def get_css_classes(self, param_name: str, value: Any) -> list[str]:
        value = resolve_promise(value=value)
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


def _normalise_url_schemes(*, schemes: Sequence[str]) -> tuple[str, ...]:
    """Validate and normalise allowed URL scheme names."""
    normalised: list[str] = []
    for scheme in schemes:
        if not isinstance(scheme, str):
            raise TypeError(f"URL schemes must be str but got {type(scheme).__name__}.")
        cleaned = scheme.strip().lower()
        if not cleaned:
            raise ValueError("URL schemes must not contain blank values.")
        normalised.append(cleaned)
    if not normalised:
        raise ValueError("URL schemes must not be empty.")
    return tuple(normalised)


class URLParam(StrParam):
    """String parameter validating absolute URLs and optional relative paths."""

    schemes: tuple[str, ...]
    allow_relative: bool

    def __init__(
        self,
        description: str | None = None,
        *,
        schemes: Sequence[str] = DEFAULT_URL_SCHEMES,
        allow_relative: bool = False,
        strip: bool = True,
        empty_value: str | Promise | None = "",
        allow_blank: bool | None = None,
        **kwargs: Unpack[BaseParamKwargs],
    ) -> None:
        self.schemes = _normalise_url_schemes(schemes=schemes)
        self.allow_relative = bool(allow_relative)
        self._url_validator = URLValidator(schemes=self.schemes)
        super().__init__(
            description=description,
            strip=strip,
            empty_value=empty_value,
            allow_blank=allow_blank,
            **kwargs,
        )

    def _validate_absolute_url(self, value: str) -> None:
        try:
            self._url_validator(value)
        except ValidationError as exc:
            raise ValueError("; ".join(exc.messages)) from exc

    def _validate_value(self, value: Any) -> None:
        super()._validate_value(value)
        if not isinstance(value, str) or not value.strip():
            return

        if not self.allow_relative:
            self._validate_absolute_url(value)
            return

        if any(char.isspace() or ord(char) < 32 for char in value):
            raise ValueError("Enter a valid URL.")
        if value.startswith(DISALLOWED_RELATIVE_PREFIXES):
            raise ValueError("Protocol-relative URLs are not allowed.")

        parsed = urlsplit(value)
        if parsed.scheme:
            if parsed.scheme.lower() not in self.schemes:
                raise ValueError(f"URL scheme '{parsed.scheme}' is not allowed.")
            self._validate_absolute_url(value)
            return

        if parsed.netloc or not value.startswith(RELATIVE_URL_PREFIXES):
            raise ValueError("Enter a valid URL or relative path.")
