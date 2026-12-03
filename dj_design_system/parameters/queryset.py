"""Django QuerySet parameter descriptor."""

from typing import Any, Unpack

from django.apps import apps
from django.core.exceptions import ValidationError
from django.db.models import Model, QuerySet

from dj_design_system.parameters.base import BaseParam, BaseParamKwargs


ModelRef = type[Model] | str


class QuerySetParam(BaseParam):
    """Parameter accepting a Django QuerySet bound to a declared model."""

    type = QuerySet

    def __init__(
        self,
        model: ModelRef,
        description: str | None = None,
        **kwargs: Unpack[BaseParamKwargs],
    ) -> None:
        if isinstance(model, str):
            if not model.strip():
                raise ValueError("QuerySetParam model string must not be blank.")
        elif not (isinstance(model, type) and issubclass(model, Model)):
            raise TypeError(
                "Expected a Django Model subclass or 'app_label.ModelName' string "
                f"for QuerySetParam but got {model!r}."
            )
        self._model_ref: ModelRef = model
        super().__init__(description=description, **kwargs)

    def resolve_model(self) -> Any:
        """Return the model class, resolving a string reference lazily."""
        if not hasattr(self, "_resolved_model"):
            if isinstance(self._model_ref, str):
                self._resolved_model = apps.get_model(self._model_ref)
            else:
                self._resolved_model = self._model_ref
        return self._resolved_model

    @property
    def type_name(self) -> str:
        """Return ``QuerySet[ModelName]`` for docs, errors, and API payloads."""
        if isinstance(self._model_ref, str) and not hasattr(self, "_resolved_model"):
            model_name = self._model_ref.rsplit(".", 1)[-1]
        else:
            model_name = self.resolve_model().__name__
        return f"QuerySet[{model_name}]"

    def _validate_type(self, value: Any) -> None:
        if not isinstance(value, QuerySet):
            raise TypeError(
                f"Expected {self.type_name} but got {type(value).__name__}."
            )
        expected_model = self.resolve_model()
        if value.model is not expected_model:
            raise TypeError(
                f"Expected QuerySet[{expected_model.__name__}] "
                f"but got QuerySet[{value.model.__name__}]."
            )

    def serialize(self, value: Any) -> str:
        """Serialise a QuerySet to a comma-separated primary key string."""
        if value is None and not self.required:
            return ""
        self._validate_type(value)
        return ",".join(str(pk) for pk in value.values_list("pk", flat=True))

    def deserialize(self, value: Any) -> Any:
        """Resolve a QuerySet, PK sequence, or comma-separated PK string into a QuerySet."""
        if self._is_optional_blank(value):
            return None

        model = self.resolve_model()
        if isinstance(value, QuerySet):
            if value.model is not model:
                raise ValueError(
                    f"expected QuerySet[{model.__name__}] "
                    f"but got QuerySet[{value.model.__name__}]."
                )
            return value

        raw_pks: list[Any]
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return model.objects.none()
            raw_pks = [part.strip() for part in stripped.split(",") if part.strip()]
        elif isinstance(value, (list, tuple)):
            raw_pks = [item.pk if isinstance(item, model) else item for item in value]
        else:
            raise ValueError(
                "expected QuerySet, primary key list, or comma-separated primary keys "
                f"for {self.type_name}."
            )

        if not raw_pks:
            return model.objects.none()

        pk_field = model._meta.pk
        if pk_field is None:
            raise ValueError(f"{model.__name__} does not define a primary key field.")
        try:
            converted_pks = []
            for pk in raw_pks:
                if isinstance(pk, bool):
                    raise TypeError("bool is not a valid primary key")
                converted_pks.append(pk_field.to_python(pk))
        except (ValidationError, ValueError, TypeError) as exc:
            raise ValueError(
                f"invalid primary key value for {self.type_name}."
            ) from exc

        return model.objects.filter(pk__in=converted_pks)

    def format_for_template(self, param_name: str, value: Any) -> str:
        """Render QuerySet values as template context variable names."""
        return param_name
