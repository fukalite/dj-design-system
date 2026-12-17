"""Form factory for generating parameter forms in the design system gallery."""

import ast
import functools
import json
from collections.abc import Mapping, Sequence
from enum import Enum
from typing import Any

from django import forms
from django.core.validators import URLValidator
from django.db import models

from dj_design_system.components import BaseComponent, BlockComponent
from dj_design_system.data import BLOCK_CONTENT_PLACEHOLDER
from dj_design_system.parameters import (
    BoolParam,
    DateParam,
    DateTimeParam,
    DecimalParam,
    EnumParam,
    FileParam,
    FloatParam,
    ImageParam,
    InstanceParam,
    IntegerChoicesParam,
    IntParam,
    ModelParam,
    QuerySetParam,
    StrParam,
    TextChoicesParam,
    TimeParam,
    URLParam,
    UUIDParam,
)
from dj_design_system.parameters.base import (
    is_dataclass_instance,
    resolve_promise,
    serialize_json_value,
)
from dj_design_system.slots import SLOT_PARAM_PREFIX


MODEL_CHOICE_MAX_ROWS = 10
EMPTY_CHOICE_OPTION: tuple[str, str] = ("", "—")
BOOL_DROPDOWN_CHOICES: list[tuple[str, str]] = [
    EMPTY_CHOICE_OPTION,
    ("True", "True"),
    ("False", "False"),
]


def _coerce_bool_choice(value: str) -> bool:
    """Coerce a gallery boolean dropdown value string to a Python bool."""
    return value == "True"


def _recent_model_queryset(model: type[models.Model]) -> models.QuerySet[Any]:
    """Return an unsliced queryset of the most recent rows capped at MODEL_CHOICE_MAX_ROWS."""
    pk_list = list(
        model.objects.order_by("-pk").values_list("pk", flat=True)[
            :MODEL_CHOICE_MAX_ROWS
        ]
    )
    return model.objects.filter(pk__in=pk_list).order_by("-pk")


def build_common_field_kwargs(*, spec: Any, name: str) -> dict[str, Any]:
    """Build standard Django form field keyword arguments for a parameter spec."""
    return {
        "label": name,
        "help_text": spec.description or "",
        "required": False,
        "validators": list(getattr(spec, "validators", ())),
    }


def _numeric_field_kwargs(*, spec: Any, name: str) -> dict[str, Any]:
    """Build Django numeric form field kwargs including optional inclusive bounds."""
    kwargs = build_common_field_kwargs(spec=spec, name=name)
    if spec.min_value is not None:
        kwargs["min_value"] = spec.min_value
    if spec.max_value is not None:
        kwargs["max_value"] = spec.max_value
    return kwargs


class EnumChoiceField(forms.TypedChoiceField):
    """TypedChoiceField that formats Enum initial values via ``.value``."""

    def prepare_value(self, value: Any) -> Any:
        if isinstance(value, Enum):
            return str(value.value)
        return super().prepare_value(value)


class PromiseCharField(forms.CharField):
    """CharField that resolves Django Promise empty_value proxies on clean."""

    def to_python(self, value: Any) -> Any:
        return resolve_promise(value=super().to_python(value))


class SchemeURLField(forms.URLField, PromiseCharField):
    """URLField enforcing a URLParam's configured allowed schemes."""

    default_validators: list[Any] = []

    def __init__(self, *, schemes: Sequence[str], **kwargs: Any) -> None:
        existing_validators = list(kwargs.pop("validators", ()))
        super().__init__(
            validators=[URLValidator(schemes=schemes), *existing_validators],
            **kwargs,
        )


class StructuredParamField(forms.CharField):
    """Field that serialises structured values to JSON and parses submissions back."""

    empty_values = [None, ""]

    def __init__(self, *, param_spec: Any = None, **kwargs: Any) -> None:
        self.param_spec = param_spec
        super().__init__(**kwargs)

    def prepare_value(self, value: Any) -> Any:
        """Render Python structured values as JSON strings for the textarea widget."""
        if value is None or isinstance(value, str):
            return value
        if self.param_spec is not None and hasattr(self.param_spec, "serialize"):
            return self.param_spec.serialize(value)
        return serialize_json_value(value)

    def to_python(self, value: Any) -> Any:
        """Parse JSON or Python literal input and delegate to the parameter's deserialiser."""
        if self.disabled:
            return value
        if value in self.empty_values:
            return None
        if isinstance(value, str) and not value.strip():
            return None
        parsed: Any
        if isinstance(value, (list, dict, tuple, Mapping, int, float, bool)) or (
            is_dataclass_instance(value)
        ):
            parsed = value
        else:
            stripped = str(value).strip()
            try:
                parsed = json.loads(stripped)
            except json.JSONDecodeError:
                try:
                    parsed = ast.literal_eval(stripped)
                except (ValueError, SyntaxError) as exc:
                    raise forms.ValidationError(
                        f"Invalid JSON or Python literal: {exc}"
                    ) from exc

        if self.param_spec is not None and hasattr(self.param_spec, "deserialize"):
            try:
                return self.param_spec.deserialize(parsed)
            except (ValueError, TypeError) as exc:
                raise forms.ValidationError(str(exc)) from exc
        return parsed


def _build_choice_field(*, spec: Any, common: dict[str, Any]) -> forms.ChoiceField:
    """Build a Django ChoiceField for a parameter declaring explicit choices."""
    field_choices = [
        EMPTY_CHOICE_OPTION if str(choice) == "" else (str(choice), str(choice))
        for choice in spec.choices
    ]
    if not spec.required and not any(value == "" for value, _ in field_choices):
        field_choices = [EMPTY_CHOICE_OPTION, *field_choices]
    return forms.ChoiceField(choices=field_choices, **common)


@functools.singledispatch
def build_field_for_param(spec: Any, name: str) -> forms.Field:
    """Build the gallery Django form field for a parameter descriptor."""
    common = build_common_field_kwargs(spec=spec, name=name)
    if getattr(spec, "is_structured", False):
        return StructuredParamField(
            param_spec=spec,
            widget=forms.Textarea(attrs={"rows": 3}),
            **common,
        )
    if spec.choices:
        return _build_choice_field(spec=spec, common=common)
    return forms.CharField(**common)


@build_field_for_param.register(StrParam)
def _build_str_field(spec: StrParam, name: str) -> forms.Field:
    common = build_common_field_kwargs(spec=spec, name=name)
    if spec.choices:
        return _build_choice_field(spec=spec, common=common)
    return PromiseCharField(
        strip=spec.strip,
        empty_value=spec.empty_value,
        **common,
    )


@build_field_for_param.register(URLParam)
def _build_url_field(spec: URLParam, name: str) -> forms.Field:
    common = build_common_field_kwargs(spec=spec, name=name)
    if spec.choices:
        return _build_choice_field(spec=spec, common=common)
    if spec.allow_relative:
        return PromiseCharField(
            strip=spec.strip,
            empty_value=spec.empty_value,
            **common,
        )
    return SchemeURLField(
        schemes=spec.schemes,
        empty_value=spec.empty_value,
        **common,
    )


def _build_django_choices_field(
    spec: TextChoicesParam | IntegerChoicesParam,
    name: str,
) -> forms.Field:
    allowed = set(spec.choices) if spec.choices is not None else None
    field_choices: list[tuple[str, str]] = [
        (str(val), str(label))
        for val, label in spec.choices_cls.choices
        if allowed is None or val in allowed
    ]
    if not spec.required and not any(value == "" for value, _ in field_choices):
        field_choices = [EMPTY_CHOICE_OPTION, *field_choices]
    return EnumChoiceField(
        choices=field_choices,
        coerce=spec.deserialize,
        empty_value=None,
        **build_common_field_kwargs(spec=spec, name=name),
    )


@build_field_for_param.register(EnumParam)
def _build_enum_field(spec: EnumParam, name: str) -> forms.Field:
    members = spec.choices if spec.choices is not None else list(spec.enum_type)
    field_choices: list[tuple[str, str]] = [
        (str(member.value), str(getattr(member, "label", member.name)))
        for member in members
    ]
    if not spec.required and not any(value == "" for value, _ in field_choices):
        field_choices = [EMPTY_CHOICE_OPTION, *field_choices]
    return EnumChoiceField(
        choices=field_choices,
        coerce=spec.deserialize,
        empty_value=None,
        **build_common_field_kwargs(spec=spec, name=name),
    )


@build_field_for_param.register(TextChoicesParam)
def _build_text_choices_field(spec: TextChoicesParam, name: str) -> forms.Field:
    return _build_django_choices_field(spec, name)


@build_field_for_param.register(IntegerChoicesParam)
def _build_integer_choices_field(spec: IntegerChoicesParam, name: str) -> forms.Field:
    return _build_django_choices_field(spec, name)


@build_field_for_param.register(BoolParam)
def _build_bool_field(spec: BoolParam, name: str) -> forms.Field:
    return forms.TypedChoiceField(
        choices=BOOL_DROPDOWN_CHOICES,
        coerce=_coerce_bool_choice,
        empty_value=None,
        **build_common_field_kwargs(spec=spec, name=name),
    )


@build_field_for_param.register(InstanceParam)
def _build_instance_field(spec: InstanceParam, name: str) -> forms.Field:
    common = build_common_field_kwargs(spec=spec, name=name)
    common["help_text"] = f"{common['help_text']} Set by the gallery variant.".strip()
    common["validators"] = []
    return forms.CharField(disabled=True, **common)


@build_field_for_param.register(ModelParam)
def _build_model_field(spec: ModelParam, name: str) -> forms.Field:
    queryset = _recent_model_queryset(spec.resolve_model())
    initial = queryset.first() if (spec.required and queryset.exists()) else None
    return forms.ModelChoiceField(
        queryset=queryset,
        initial=initial,
        **build_common_field_kwargs(spec=spec, name=name),
    )


@build_field_for_param.register(QuerySetParam)
def _build_queryset_field(spec: QuerySetParam, name: str) -> forms.Field:
    queryset = _recent_model_queryset(spec.resolve_model())
    initial = list(queryset[:2]) if (spec.required and queryset.exists()) else None
    return forms.ModelMultipleChoiceField(
        queryset=queryset,
        initial=initial,
        **build_common_field_kwargs(spec=spec, name=name),
    )


@build_field_for_param.register(IntParam)
def _build_int_field(spec: IntParam, name: str) -> forms.Field:
    return forms.IntegerField(**_numeric_field_kwargs(spec=spec, name=name))


@build_field_for_param.register(FloatParam)
def _build_float_field(spec: FloatParam, name: str) -> forms.Field:
    return forms.FloatField(**_numeric_field_kwargs(spec=spec, name=name))


@build_field_for_param.register(DecimalParam)
def _build_decimal_field(spec: DecimalParam, name: str) -> forms.Field:
    return forms.DecimalField(**_numeric_field_kwargs(spec=spec, name=name))


@build_field_for_param.register(DateParam)
def _build_date_field(spec: DateParam, name: str) -> forms.Field:
    return forms.DateField(
        widget=forms.DateInput(attrs={"type": "date"}),
        **build_common_field_kwargs(spec=spec, name=name),
    )


@build_field_for_param.register(DateTimeParam)
def _build_datetime_field(spec: DateTimeParam, name: str) -> forms.Field:
    return forms.DateTimeField(
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
        **build_common_field_kwargs(spec=spec, name=name),
    )


@build_field_for_param.register(TimeParam)
def _build_time_field(spec: TimeParam, name: str) -> forms.Field:
    return forms.TimeField(
        widget=forms.TimeInput(attrs={"type": "time"}),
        **build_common_field_kwargs(spec=spec, name=name),
    )


@build_field_for_param.register(UUIDParam)
def _build_uuid_field(spec: UUIDParam, name: str) -> forms.Field:
    return forms.UUIDField(**build_common_field_kwargs(spec=spec, name=name))


@build_field_for_param.register(FileParam)
def _build_file_field(spec: FileParam, name: str) -> forms.Field:
    return forms.FileField(**build_common_field_kwargs(spec=spec, name=name))


@build_field_for_param.register(ImageParam)
def _build_image_field(spec: ImageParam, name: str) -> forms.Field:
    return forms.ImageField(**build_common_field_kwargs(spec=spec, name=name))


def build_component_form(component_class: type[BaseComponent]) -> type[forms.Form]:
    """Build a Django Form class from a component's parameter descriptors.

    Uses ``build_field_for_param`` singledispatch for built-in parameter types
    and honours an optional ``get_form_field(name)`` hook on custom subclasses.
    """
    params = component_class.get_params()
    fields: dict[str, forms.Field] = {}

    if issubclass(component_class, BlockComponent):
        if component_class.has_slots():
            for slot_name, slot in component_class.get_slots().items():
                initial = slot.default or (
                    f"Sample {slot_name} content" if slot.required else ""
                )
                fields[f"{SLOT_PARAM_PREFIX}{slot_name}"] = forms.CharField(
                    label=slot_name,
                    help_text=slot.description or f"Slot: {slot_name}",
                    required=False,
                    initial=initial,
                    widget=forms.Textarea(attrs={"rows": 2}),
                )
        else:
            fields["content"] = forms.CharField(
                label="content",
                help_text="Inner block content.",
                required=False,
                initial=BLOCK_CONTENT_PLACEHOLDER,
                widget=forms.Textarea(attrs={"rows": 1}),
            )

    fields.update({name: _build_field(name, spec) for name, spec in params.items()})
    return type("ComponentParametersForm", (forms.Form,), fields)


def _build_field(name: str, spec: Any) -> forms.Field:
    """Resolve the form field for a single parameter, honouring custom hooks first."""
    custom_builder = getattr(spec, "get_form_field", None)
    if callable(custom_builder):
        return custom_builder(name)
    return build_field_for_param(spec, name)
