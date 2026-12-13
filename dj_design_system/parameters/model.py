from typing import Any, Unpack

from django.core.exceptions import ValidationError

from dj_design_system.parameters.base import (
    BaseParam,
    BaseParamAttrKwargs,
    generate_bool_css_class,
    generate_str_css_class,
    should_omit_attr_value,
)


ALL_FIELDS_SENTINEL = "__all__"
META_BOOL_CSS_CLASSES = "bool_css_classes"
META_STR_CSS_CLASSES = "str_css_classes"
META_BOOL_DATA_ATTRS = "bool_data_attrs"
META_STR_DATA_ATTRS = "str_data_attrs"
META_FIELD_CONFIG_ATTRS: tuple[str, ...] = (
    META_BOOL_CSS_CLASSES,
    META_STR_CSS_CLASSES,
    META_BOOL_DATA_ATTRS,
    META_STR_DATA_ATTRS,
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
        include sensitive data. It also defers CSS class and data-attribute
        field validation to runtime instead of catching mismatches at class
        definition time.

    Optional ``Meta`` attributes:

    * ``bool_css_classes`` – list of attribute names (or ``(attr, class_name)``
      tuples) whose truthy values contribute a CSS class.
    * ``str_css_classes`` – list of attribute names (or ``(attr, class_name)``
      tuples) whose string values contribute a CSS class.
    * ``bool_data_attrs`` – list of attribute names (or ``(attr, attr_name)``
      tuples) whose boolean values emit unprefixed ``data-<attr-name>``
      attributes formatted according to ``attr_style``.
    * ``str_data_attrs`` – list of attribute names (or ``(attr, attr_name)``
      tuples) whose non-empty values emit unprefixed ``data-<attr-name>``
      attributes.

    All attributes referenced in ``bool_css_classes``, ``str_css_classes``,
    ``bool_data_attrs``, and ``str_data_attrs`` must be present in
    ``Meta.fields``.

    CSS classes are namespaced with the parameter's name on the component to
    avoid collisions, e.g. ``user-active``, ``user-name-andrew``. Data
    attributes are emitted unprefixed, e.g. ``data-active``, ``data-role``.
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
        cls._validate_meta_fields(own_meta)

    def __init__(
        self,
        description: str | None = None,
        **kwargs: Unpack[BaseParamAttrKwargs],
    ) -> None:
        unsupported = set(kwargs) - BaseParamAttrKwargs.__optional_keys__
        if unsupported:
            bad = sorted(unsupported)[0]
            raise TypeError(
                f"{type(self).__name__}() got an unexpected keyword argument '{bad}'"
            )
        super().__init__(description=description, **kwargs)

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
        if fields == ALL_FIELDS_SENTINEL:
            model = self._resolve_model()
            return [f.name for f in model._meta.get_fields() if f.concrete]
        return list(fields)

    @staticmethod
    def _normalise_meta_entry(item: str | tuple[str, str]) -> tuple[str, str]:
        """Normalise a Meta config entry to an ``(attr, target_name)`` tuple."""
        if isinstance(item, tuple):
            return item
        return (item, item)

    @classmethod
    def _validate_meta_fields(cls, meta: Any) -> None:
        """Ensure all attributes referenced in CSS class and data-attr configs are in Meta.fields."""
        fields = meta.fields
        if fields == ALL_FIELDS_SENTINEL:
            return

        fields_set = set(fields)
        for config_name in META_FIELD_CONFIG_ATTRS:
            for item in getattr(meta, config_name, []):
                attr, _ = cls._normalise_meta_entry(item)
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

        for item in getattr(self.__class__.Meta, META_BOOL_CSS_CLASSES, []):  # type: ignore[attr-defined]
            attr, class_name = self._normalise_meta_entry(item)
            attr_value = getattr(value, attr, False)
            for cls_name in generate_bool_css_class(class_name, attr_value):
                classes.append(f"{param_name}-{cls_name}")

        for item in getattr(self.__class__.Meta, META_STR_CSS_CLASSES, []):  # type: ignore[attr-defined]
            attr, class_name = self._normalise_meta_entry(item)
            attr_value = getattr(value, attr, None)
            for raw_class in generate_str_css_class(attr_value):
                classes.append(f"{param_name}-{class_name}-{raw_class}")

        return classes

    def get_html_attributes(self, param_name: str, value: Any) -> dict[str, Any]:
        """Generate HTML attributes from ModelParam kwargs and Meta data-attr configs."""
        if value is None:
            return {}

        attrs: dict[str, Any] = super().get_html_attributes(param_name, value)
        for item in getattr(self.__class__.Meta, META_BOOL_DATA_ATTRS, []):  # type: ignore[attr-defined]
            field_name, attr_name = self._normalise_meta_entry(item)
            attrs[f"data-{attr_name.replace('_', '-')}"] = bool(
                getattr(value, field_name, False)
            )

        for item in getattr(self.__class__.Meta, META_STR_DATA_ATTRS, []):  # type: ignore[attr-defined]
            field_name, attr_name = self._normalise_meta_entry(item)
            raw = getattr(value, field_name, None)
            if should_omit_attr_value(raw, allow_empty_attr=self.allow_empty_attr):
                continue
            attrs[f"data-{attr_name.replace('_', '-')}"] = raw

        return attrs
