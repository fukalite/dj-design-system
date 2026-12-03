"""Bounded numeric parameter descriptors that explicitly reject booleans."""

from collections.abc import Callable, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any, ClassVar

from dj_design_system.parameters.base import (
    MISSING,
    BaseParam,
    format_type_name,
)


EXPECTED_INT_ERROR = "expected int."
EXPECTED_FLOAT_ERROR = "expected float."
EXPECTED_DECIMAL_ERROR = "expected Decimal."


class _NumericParam(BaseParam):
    """Shared base for bounded numeric parameters that reject booleans."""

    bound_types: ClassVar[tuple[type, ...]]
    min_value: Any
    max_value: Any

    def __init__(
        self,
        description: str | None = None,
        *,
        required: bool | None = True,
        default: Any = MISSING,
        default_factory: Callable[[], Any] | None = None,
        choices: Sequence[Any] | None = None,
        css_class: str | bool = False,
        attr: str | bool = False,
        data_attr: str | bool = False,
        attr_style: str = "string",
        validators: Sequence[Callable[[Any], Any]] = (),
        min_value: Any = None,
        max_value: Any = None,
    ) -> None:
        self.min_value = self._prepare_bound(bound_name="min_value", value=min_value)
        self.max_value = self._prepare_bound(bound_name="max_value", value=max_value)
        if (
            self.min_value is not None
            and self.max_value is not None
            and self.min_value > self.max_value
        ):
            raise ValueError(
                f"min_value ({self.min_value}) must be <= max_value ({self.max_value})."
            )
        super().__init__(
            description,
            required=required,
            default=default,
            default_factory=default_factory,
            choices=choices,
            css_class=css_class,
            attr=attr,
            data_attr=data_attr,
            attr_style=attr_style,
            validators=validators,
        )

    def _prepare_bound(self, *, bound_name: str, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, self.bound_types):
            expected = format_type_name(self.bound_types)
            raise TypeError(
                f"{bound_name} must be {expected} but got {type(value).__name__}."
            )
        return value

    def _validate_type(self, value: Any) -> None:
        if isinstance(value, bool):
            raise TypeError(f"Expected {self.type_name} but got bool.")
        super()._validate_type(value)

    def _validate_bounds(self, value: Any) -> None:
        if self.min_value is not None and value < self.min_value:
            raise ValueError(f"Expected value >= {self.min_value} but got {value}.")
        if self.max_value is not None and value > self.max_value:
            raise ValueError(f"Expected value <= {self.max_value} but got {value}.")

    def validate(self, value: Any) -> None:
        if value is None and not self.required:
            return
        self._validate_type(value)
        self._validate_bounds(value)
        super().validate(value)


class IntParam(_NumericParam):
    """Parameter accepting strict Python integers with optional inclusive bounds."""

    type = int
    bound_types = (int,)

    def deserialize(self, value: Any) -> Any:
        if self._is_optional_blank(value):
            return None
        if isinstance(value, bool):
            raise ValueError(EXPECTED_INT_ERROR)
        if isinstance(value, int):
            return value
        try:
            return int(value)
        except (ValueError, TypeError) as exc:
            raise ValueError(EXPECTED_INT_ERROR) from exc


class FloatParam(_NumericParam):
    """Parameter accepting strict Python floats with optional inclusive bounds."""

    type = float
    bound_types = (int, float)

    def deserialize(self, value: Any) -> Any:
        if self._is_optional_blank(value):
            return None
        if isinstance(value, bool):
            raise ValueError(EXPECTED_FLOAT_ERROR)
        if isinstance(value, (int, float)):
            return float(value)
        try:
            return float(value)
        except (ValueError, TypeError) as exc:
            raise ValueError(EXPECTED_FLOAT_ERROR) from exc


class DecimalParam(_NumericParam):
    """Parameter accepting Decimal values with optional inclusive bounds."""

    type = Decimal
    bound_types = (Decimal, int)

    def _prepare_bound(self, *, bound_name: str, value: Any) -> Any:
        validated = super()._prepare_bound(bound_name=bound_name, value=value)
        if isinstance(validated, int):
            return Decimal(validated)
        return validated

    def deserialize(self, value: Any) -> Any:
        if self._is_optional_blank(value):
            return None
        if isinstance(value, bool):
            raise ValueError(EXPECTED_DECIMAL_ERROR)
        if isinstance(value, Decimal):
            return value
        if isinstance(value, (int, float)):
            value = str(value)
        if isinstance(value, str):
            try:
                return Decimal(value.strip())
            except InvalidOperation as exc:
                raise ValueError(EXPECTED_DECIMAL_ERROR) from exc
        raise ValueError(EXPECTED_DECIMAL_ERROR)

    def format_for_template(self, param_name: str, value: Any) -> str:
        return param_name
