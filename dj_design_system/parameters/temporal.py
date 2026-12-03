"""Temporal parameter descriptors (date, datetime, and time)."""

import datetime
from typing import Any

from dj_design_system.parameters.base import BaseParam


EXPECTED_DATE_ERROR = "expected date."
EXPECTED_DATETIME_ERROR = "expected datetime."
EXPECTED_TIME_ERROR = "expected time."


class DateParam(BaseParam):
    """Parameter accepting strict datetime.date instances (excluding datetime.datetime)."""

    type = datetime.date

    def _validate_type(self, value: Any) -> None:
        if isinstance(value, datetime.datetime):
            raise TypeError(f"Expected {self.type_name} but got datetime.")
        super()._validate_type(value)

    def serialize(self, value: Any) -> str:
        if value is None and not self.required:
            return ""
        self._validate_type(value)
        return value.isoformat()

    def deserialize(self, value: Any) -> Any:
        if self._is_optional_blank(value):
            return None
        if isinstance(value, datetime.datetime):
            raise ValueError(EXPECTED_DATE_ERROR)
        if isinstance(value, datetime.date):
            return value
        if isinstance(value, str):
            try:
                return datetime.date.fromisoformat(value.strip())
            except ValueError as exc:
                raise ValueError("expected ISO date (YYYY-MM-DD).") from exc
        raise ValueError(EXPECTED_DATE_ERROR)

    def format_for_template(self, param_name: str, value: Any) -> str:
        return param_name


class DateTimeParam(BaseParam):
    """Parameter accepting datetime.datetime instances."""

    type = datetime.datetime

    def serialize(self, value: Any) -> str:
        if value is None and not self.required:
            return ""
        self._validate_type(value)
        return value.isoformat()

    def deserialize(self, value: Any) -> Any:
        if self._is_optional_blank(value):
            return None
        if isinstance(value, datetime.datetime):
            return value
        if isinstance(value, str):
            try:
                return datetime.datetime.fromisoformat(value.strip())
            except ValueError as exc:
                raise ValueError("expected ISO datetime.") from exc
        raise ValueError(EXPECTED_DATETIME_ERROR)

    def format_for_template(self, param_name: str, value: Any) -> str:
        return param_name


class TimeParam(BaseParam):
    """Parameter accepting strict datetime.time instances."""

    type = datetime.time

    def serialize(self, value: Any) -> str:
        """Serialise a datetime.time value to its ISO-8601 string."""
        if value is None and not self.required:
            return ""
        self._validate_type(value)
        return value.isoformat()

    def deserialize(self, value: Any) -> Any:
        """Parse an ISO-8601 time string or return an existing datetime.time."""
        if self._is_optional_blank(value):
            return None
        if isinstance(value, datetime.time):
            return value
        if isinstance(value, str):
            try:
                return datetime.time.fromisoformat(value.strip())
            except ValueError as exc:
                raise ValueError("expected ISO time (HH:MM[:SS]).") from exc
        raise ValueError(EXPECTED_TIME_ERROR)

    def format_for_template(self, param_name: str, value: Any) -> str:
        return param_name
