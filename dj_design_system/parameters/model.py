from collections.abc import Callable, Sequence
from typing import Any

from django.core.exceptions import ValidationError

from dj_design_system.parameters.base import (
    MISSING,
    BaseParam,
    generate_bool_css_class,
    generate_str_css_class,
)


class ModelParam(BaseParam):
    """A parameter that accepts a Django model instance and exposes its attributes.

    Subclass this and define a ``Meta`` inner class with at least ``model``
    and ``fields``.  ``model`` may be a model class or an ``"app_label.ModelName"``
    string (resolved lazily via Django's app registry).  ``fields`` should be a
    list of attribute names or ``"__all__"`` (all concrete model fields).

    .. warning::

        Prefer explicit field lists over ``"__all__"``.  Using ``"__all__"``
        exposes every concrete model field in the template context, which may
        include sensitive data. It also defers CSS class field validation to
        runtime instead of catching mismatches at class definition time.

    Optional ``Meta`` attributes:

    * ``bool_css_classes`` – list of attribute names (or ``(attr, class_name)``
      tuples) whose truthy values contribute a CSS class.
    * ``str_css_classes`` – list of attribute names (or ``(attr, class_name)``
      tuples) whose string values contribute a CSS class.

    All attributes referenced in ``bool_css_classes`` and ``str_css_classes``
    must be present in ``Meta.fields``.

    CSS classes are namespaced with the parameter's name on the component to
    avoid collisions, e.g. ``user-active``, ``user-name-andrew``.
    """

    def __init_subclass__(cls, **kwargs: Any) -> None:
        """Validate that all subclasses define a Meta class.

        Concrete subclasses must have ``Meta.model`` and ``Meta.fields``.
        Abstract intermediates must set ``Meta.abstract = True``.
        """
        super().__init_subclass__(**kwargs)
        own_meta = cls.__dict__.get("Meta", None)
        if own_meta is None:
            raise ValueError(
                f"{cls.__name__} must define a Meta class. "
                "Set Meta.abstract = True for intermediate base classes."
            )
        if getattr(own_meta, "abstract", False):
            return
        if getattr(own_meta, "model", None) is None:
            raise ValueError(f"{cls.__name__}.Meta must define a 'model' attribute.")
        if getattr(own_meta, "fields", None) is None:
            raise ValueError(f"{cls.__name__}.Meta must define a 'fields' attribute.")
        cls._validate_css_class_fields(own_meta)

    def __init__(
        self,
        description: str | None = None,
        *,
        required: bool | None = True,
        default: Any = MISSING,
        default_factory: Callable[[], Any] | None = None,
        validators: Sequence[Callable[[Any], Any]] = (),
    ) -> None:
        super().__init__(
            description=description,
            required=required,
            default=default,
            default_factory=default_factory,
            validators=validators,
        )

    def _resolve_model(self) -> Any:
        """Return the model class, resolving string or callable references lazily."""
        if not hasattr(self, "_resolved_model"):
            model = self.__class__.Meta.model  # type: ignore[attr-defined]
            if callable(model) and not isinstance(model, type):
                model = model()
            if isinstance(model, str):
                from django.apps import apps

                self._resolved_model = apps.get_model(model)
            else:
                self._resolved_model = model
        return self._resolved_model

    @property
    def type(self) -> type:  # type: ignore[override]
        """Return the resolved model class so type labels name the model."""
        return self._resolve_model()

    def _get_fields(self) -> list[str]:
        """Return the list of attribute names to expose in the template context."""
        fields = self.__class__.Meta.fields  # type: ignore[attr-defined]
        if fields == "__all__":
            model = self._resolve_model()
            return [f.name for f in model._meta.get_fields() if f.concrete]
        return list(fields)

    @staticmethod
    def _normalise_css_entry(item: str | tuple[str, str]) -> tuple[str, str]:
        """Normalise a CSS class config entry to an ``(attr, class_name)`` tuple."""
        if isinstance(item, tuple):
            return item
        return (item, item)

    @classmethod
    def _validate_css_class_fields(cls, meta: Any) -> None:
        """Ensure all attributes referenced in CSS class configs are in Meta.fields."""
        fields = meta.fields
        if fields == "__all__":
            return

        fields_set = set(fields)
        for config_name in ("bool_css_classes", "str_css_classes"):
            for item in getattr(meta, config_name, []):
                attr, _ = cls._normalise_css_entry(item)
                if attr not in fields_set:
                    raise ValueError(
                        f"{cls.__name__}.Meta.{config_name} references "
                        f"'{attr}', which is not in Meta.fields."
                    )

    def _validate_type(self, value: Any) -> None:
        model_class = self._resolve_model()
        if not isinstance(value, model_class):
            raise TypeError(
                f"Expected {model_class.__name__} instance but got {type(value)}."
            )

    def validate(self, value: Any) -> None:
        """Check that value is an instance of the configured model and passes validators."""
        if value is None and not self.required:
            return
        self._validate_type(value)
        self._run_validators(value)

    def serialize(self, value: Any) -> str:
        """Serialise a validated model instance to its primary key string."""
        if value is None and not self.required:
            return ""
        self._validate_type(value)
        return str(value.pk)

    def deserialize(self, value: Any) -> Any:
        """Resolve a primary key or existing instance into the configured model."""
        if self._is_optional_blank(value):
            return None
        model = self._resolve_model()
        if isinstance(value, model):
            return value
        try:
            return model.objects.get(pk=value)
        except (model.DoesNotExist, ValidationError, ValueError, TypeError) as exc:
            raise ValueError(
                f"invalid primary key or no matching {model.__name__} found."
            ) from exc

    def format_for_template(self, param_name: str, value: Any) -> str:
        """Render model instances as template context variable names."""
        return param_name

    def get_extra_context(self, param_name: str, value: Any) -> dict[str, Any]:
        """Flatten configured model attributes into the template context."""
        context: dict[str, Any] = super().get_extra_context(param_name, value)
        if value is None:
            return context
        for field_name in self._get_fields():
            context[f"{param_name}_{field_name}"] = getattr(value, field_name, None)
        return context

    def get_css_classes(self, param_name: str, value: Any) -> list[str]:
        """Generate namespaced CSS classes from model attributes configured in Meta."""
        classes: list[str] = super().get_css_classes(param_name, value)
        if value is None:
            return classes

        for item in getattr(self.__class__.Meta, "bool_css_classes", []):  # type: ignore[attr-defined]
            attr, class_name = self._normalise_css_entry(item)
            attr_value = getattr(value, attr, False)
            for cls_name in generate_bool_css_class(class_name, attr_value):
                classes.append(f"{param_name}-{cls_name}")

        for item in getattr(self.__class__.Meta, "str_css_classes", []):  # type: ignore[attr-defined]
            attr, class_name = self._normalise_css_entry(item)
            attr_value = getattr(value, attr, None)
            for raw_class in generate_str_css_class(attr_value):
                classes.append(f"{param_name}-{class_name}-{raw_class}")

        return classes
