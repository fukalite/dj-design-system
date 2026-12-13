from typing import Any

from dj_design_system.parameters.base import BaseParam


class FieldParam(BaseParam):
    """Parameter accepting a pre-rendered Django BoundField or HTML-renderable object.

    The value must expose an ``__html__`` method so it can be embedded safely
    in HTML output.
    """

    type = object

    @property
    def type_name(self) -> str:
        """Return the descriptive type label for HTML-renderable objects."""
        return "HTML-renderable"

    def _validate_type(self, value: Any) -> None:
        if value is None:
            raise TypeError(
                f"Expected {self.type_name} object (with __html__), got NoneType."
            )
        if not hasattr(value, "__html__"):
            param_label = self.name or "field"
            raise TypeError(
                f"'{param_label}' must be an HTML-renderable object (with __html__), "
                f"got {type(value).__name__}."
            )

    def validate(self, value: Any) -> None:
        """Raise TypeError if value is None when required or lacks ``__html__``."""
        if value is None and not self.required:
            return
        self._validate_type(value)
        self._run_validators(value)

    def format_for_template(self, param_name: str, value: Any) -> str:
        """Render HTML-renderable objects as template context variable names."""
        return param_name
