"""Enum and Django Choices parameter descriptors."""

from enum import Enum
from typing import Any, Unpack

from django.db import models

from dj_design_system.parameters.base import (
    BaseParam,
    BaseParamKwargs,
    generate_str_css_class,
)
from dj_design_system.parameters.numeric import IntParam
from dj_design_system.parameters.strings import StrParam


class EnumParam(BaseParam):
    """Parameter accepting strict members of a declared Python Enum."""

    enum_type: type[Enum]

    def __init__(
        self,
        enum_type: type[Enum],
        description: str | None = None,
        **kwargs: Unpack[BaseParamKwargs],
    ) -> None:
        if not (isinstance(enum_type, type) and issubclass(enum_type, Enum)):
            raise TypeError(
                f"Expected an Enum subclass for EnumParam but got {enum_type!r}."
            )
        if not list(enum_type):
            raise ValueError("EnumParam enum_type must define at least one member.")
        self.enum_type = enum_type
        self.type = enum_type
        super().__init__(description=description, **kwargs)

    def get_html_attributes(self, param_name: str, value: Any) -> dict[str, Any]:
        unwrapped = value.value if isinstance(value, Enum) else value
        return super().get_html_attributes(param_name, unwrapped)

    def get_css_classes(self, param_name: str, value: Any) -> list[str]:
        unwrapped = value.value if isinstance(value, Enum) else value
        if isinstance(self.css_class, str):
            return [self.css_class] if unwrapped else []
        if self.css_class:
            return generate_str_css_class(unwrapped)
        return super().get_css_classes(param_name, value)

    def serialize(self, value: Any) -> str:
        """Serialise an Enum member using its underlying ``.value``."""
        if value is None and not self.required:
            return ""
        self._validate_type(value)
        return str(value.value)

    def deserialize(self, value: Any) -> Any:
        """Resolve an existing Enum member, matching ``.value``, or matching ``.name``."""
        if self._is_optional_blank(value):
            return None
        if isinstance(value, self.enum_type):
            return value
        if isinstance(value, bool) and not any(
            isinstance(member.value, bool) for member in self.enum_type
        ):
            raise ValueError(f"expected valid {self.enum_type.__name__} value or name.")
        try:
            return self.enum_type(value)
        except (ValueError, TypeError):
            pass
        if isinstance(value, str):
            stripped = value.strip()
            for member in self.enum_type:
                if str(member.value) == stripped:
                    return member
            if stripped in self.enum_type.__members__:
                return self.enum_type[stripped]
        raise ValueError(f"expected valid {self.enum_type.__name__} value or name.")

    def format_for_template(self, param_name: str, value: Any) -> str:
        """Render Enum members as template context variable names."""
        return param_name


def _validate_choices_cls(
    *,
    choices_cls: Any,
    base_cls: type[Any],
    param_name: str,
) -> list[Any]:
    """Validate that choices_cls is a non-empty subclass of the expected Choices base."""
    if not (
        isinstance(choices_cls, type)
        and issubclass(choices_cls, Enum)
        and issubclass(choices_cls, base_cls)
    ):
        raise TypeError(
            f"Expected a Django {base_cls.__name__} subclass for {param_name} "
            f"but got {choices_cls!r}."
        )
    members = list(choices_cls.__members__.values())
    if not members:
        raise ValueError(f"{param_name} choices_cls must define at least one member.")
    return members


def _validate_choices_member(*, value: Any, choices_cls: Any) -> None:
    """Raise ValueError when value is not a member of choices_cls."""
    if not isinstance(value, choices_cls):
        allowed = [member.value for member in choices_cls.__members__.values()]
        raise ValueError(f"Expected one of {allowed} but got {value}.")


class TextChoicesParam(StrParam):
    """StrParam coercing raw values and members into a Django TextChoices enum."""

    choices_cls: type[models.TextChoices]

    def __init__(
        self,
        choices_cls: type[models.TextChoices],
        description: str | None = None,
        *,
        strip: bool = True,
        empty_value: str | None = "",
        allow_blank: bool | None = None,
        **kwargs: Unpack[BaseParamKwargs],
    ) -> None:
        members = _validate_choices_cls(
            choices_cls=choices_cls,
            base_cls=models.TextChoices,
            param_name="TextChoicesParam",
        )
        self.choices_cls = choices_cls
        if kwargs.get("choices") is None:
            kwargs["choices"] = members
        if allow_blank is None and any(
            not str(member.value).strip() for member in members
        ):
            allow_blank = True
        super().__init__(
            description=description,
            strip=strip,
            empty_value=empty_value,
            allow_blank=allow_blank,
            **kwargs,
        )

    @property
    def type_name(self) -> str:
        """Return the TextChoices class name for docs, errors, and API payloads."""
        return self.choices_cls.__name__

    def clean(self, value: Any) -> Any:
        """Normalise strings and coerce valid raw values to TextChoices members."""
        cleaned = super().clean(value)
        if cleaned is None or isinstance(cleaned, self.choices_cls):
            return cleaned
        if isinstance(cleaned, str):
            try:
                return self.choices_cls(cleaned)
            except ValueError:
                return cleaned
        return cleaned

    def _validate_value(self, value: Any) -> None:
        super()._validate_value(value)
        _validate_choices_member(value=value, choices_cls=self.choices_cls)

    def serialize(self, value: Any) -> str:
        if value is None and not self.required:
            return ""
        self._validate_type(value)
        return str(value.value) if isinstance(value, Enum) else str(value)

    def deserialize(self, value: Any) -> Any:
        """Resolve a TextChoices member from its raw value or member name."""
        if isinstance(value, self.choices_cls):
            return value
        if self._is_optional_blank(value):
            return None
        if isinstance(value, str):
            stripped = value.strip() if self.strip else value
            try:
                return self.choices_cls(stripped)
            except ValueError:
                pass
            if stripped in self.choices_cls.__members__:
                return self.choices_cls[stripped]
        raise ValueError(f"expected valid {self.choices_cls.__name__} value.")

    def format_for_template(self, param_name: str, value: Any) -> str:
        raw = value.value if isinstance(value, Enum) else value
        return super().format_for_template(param_name, raw)


class IntegerChoicesParam(IntParam):
    """IntParam coercing raw ints and members into a Django IntegerChoices enum."""

    choices_cls: type[models.IntegerChoices]

    def __init__(
        self,
        choices_cls: type[models.IntegerChoices],
        description: str | None = None,
        **kwargs: Unpack[BaseParamKwargs],
    ) -> None:
        members = _validate_choices_cls(
            choices_cls=choices_cls,
            base_cls=models.IntegerChoices,
            param_name="IntegerChoicesParam",
        )
        self.choices_cls = choices_cls
        if kwargs.get("choices") is None:
            kwargs["choices"] = members
        super().__init__(description=description, **kwargs)

    @property
    def type_name(self) -> str:
        """Return the IntegerChoices class name for docs, errors, and API payloads."""
        return self.choices_cls.__name__

    def clean(self, value: Any) -> Any:
        """Coerce non-bool integers into IntegerChoices members preserving ``.label``."""
        if value is None or isinstance(value, self.choices_cls):
            return value
        if isinstance(value, int) and not isinstance(value, bool):
            try:
                return self.choices_cls(value)
            except ValueError:
                return value
        return value

    def _validate_value(self, value: Any) -> None:
        super()._validate_value(value)
        _validate_choices_member(value=value, choices_cls=self.choices_cls)

    def serialize(self, value: Any) -> str:
        if value is None and not self.required:
            return ""
        self._validate_type(value)
        return str(value.value) if isinstance(value, Enum) else str(value)

    def deserialize(self, value: Any) -> Any:
        """Resolve an IntegerChoices member from an int, numeric string, or member name."""
        if self._is_optional_blank(value):
            return None
        if isinstance(value, bool):
            raise ValueError(f"expected valid {self.choices_cls.__name__} value.")
        if isinstance(value, self.choices_cls):
            return value
        if isinstance(value, int):
            try:
                return self.choices_cls(value)
            except ValueError as exc:
                raise ValueError(
                    f"expected valid {self.choices_cls.__name__} value."
                ) from exc
        if isinstance(value, str):
            stripped = value.strip()
            try:
                return self.choices_cls(int(stripped))
            except ValueError:
                pass
            if stripped in self.choices_cls.__members__:
                return self.choices_cls[stripped]
        raise ValueError(f"expected valid {self.choices_cls.__name__} value.")

    def format_for_template(self, param_name: str, value: Any) -> str:
        raw = value.value if isinstance(value, Enum) else value
        return str(raw)
