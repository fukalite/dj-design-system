import copy
import dataclasses
import json
import types
from collections.abc import Callable, Mapping, Sequence
from typing import Any, ClassVar, TypedDict

from django.core.exceptions import ValidationError
from django.utils.functional import Promise
from django.utils.html import escape


MISSING = object()
ATTR_STYLE_STRING = "string"
ATTR_STYLE_BOOLEAN = "boolean"
VALID_ATTR_STYLES: frozenset[str] = frozenset({ATTR_STYLE_STRING, ATTR_STYLE_BOOLEAN})
TRUTHY_BOOL_STRINGS: frozenset[str] = frozenset({"true", "1", "yes"})
MUTABLE_DEFAULT_TYPES: tuple[type, ...] = (list, dict, set)
EMPTY_CHOICES_ERROR = "Choices must not be empty"


class BaseParamAttrKwargs(TypedDict, total=False):
    """Shared keyword-only arguments supported by BaseParam and ModelParam."""

    required: bool | None
    default: Any
    default_factory: Callable[[], Any] | None
    attr: str | bool
    data_attr: str | bool
    attr_style: str
    allow_empty_attr: bool
    validators: Sequence[Callable[[Any], Any]]


class BaseParamKwargs(BaseParamAttrKwargs, total=False):
    """Full keyword-only arguments forwarded to BaseParam.__init__."""

    choices: Sequence[Any] | None
    css_class: str | bool


def format_type_name(param_type: Any) -> str:
    """Return a human-readable label for a parameter type annotation or tuple."""
    if isinstance(param_type, tuple):
        return " | ".join(format_type_name(item) for item in param_type)
    if isinstance(param_type, types.UnionType):
        return " | ".join(format_type_name(item) for item in param_type.__args__)
    return getattr(param_type, "__name__", str(param_type))


def is_dataclass_instance(obj: Any) -> bool:
    """Return True when obj is a dataclass instance rather than a dataclass class."""
    return dataclasses.is_dataclass(obj) and not isinstance(obj, type)


def _json_serialise_default(obj: Any) -> Any:
    """Fallback encoder converting dataclass instances via asdict and other objects via str."""
    if is_dataclass_instance(obj):
        return dataclasses.asdict(obj)
    return str(obj)


def serialize_json_value(value: Any) -> str:
    """Serialise a structured value to JSON, encoding dataclass instances via asdict."""
    return json.dumps(value, default=_json_serialise_default)


def parse_json_wire_value(*, value: str, param_type_name: str) -> Any:
    """Parse a non-empty JSON wire string, raising ValueError on blank or invalid input."""
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"expected valid JSON for {param_type_name}.")
    try:
        return json.loads(stripped)
    except json.JSONDecodeError as exc:
        raise ValueError(f"expected valid JSON for {param_type_name}.") from exc


def generate_bool_css_class(param_name: str, value: Any) -> list[str]:
    """Generate a kebab-case CSS class from a boolean value when truthy."""
    if value:
        return [param_name.lower().replace("_", "-")]
    return []


def generate_str_css_class(value: Any) -> list[str]:
    """Generate a kebab-case CSS class from a string value when truthy."""
    if value:
        return [str(value).replace("_", "-")]
    return []


def resolve_promise(*, value: Any) -> Any:
    """Unwrap Django Promise proxies without coercing non-string lazy values."""
    if not isinstance(value, Promise):
        return value
    seen: dict[int, Promise] = {}
    while isinstance(value, Promise):
        # Call Django's private __cast instead of str(value) so non-string lazy
        # values (e.g. lazy(fn, int)) keep their real type and fail type checks
        # rather than silently coercing to strings.
        cast_fn = getattr(value, "_proxy____cast", None)
        if not callable(cast_fn):
            return str(value)
        obj_id = id(value)
        if obj_id in seen:
            raise ValueError("Cyclic Promise cannot be resolved.")
        seen[obj_id] = value
        value = cast_fn()
    return value


def resolve_param_default(*, spec: Any) -> Any:
    """Resolve a parameter spec's default, supporting BaseParam, mappings, and DTOs."""
    if isinstance(spec, Mapping):
        return spec.get("default")
    resolver = getattr(spec, "resolve_default", None)
    if callable(resolver):
        return resolver()
    return getattr(spec, "default", None)


def should_omit_attr_value(
    value: Any,
    *,
    allow_empty_attr: bool = False,
) -> bool:
    """Return True when an HTML attribute value should be omitted from markup."""
    value = resolve_promise(value=value)
    if value is None:
        return True
    if allow_empty_attr:
        return False
    return isinstance(value, str) and not value.strip()


class BaseParam:
    """Descriptor defining a typed, validated component parameter.

    Parameters own their lifecycle (``clean`` -> ``validate`` / ``serialize``),
    type label (``type_name``), wire serialisation (``serialize`` /
    ``_serialize_value`` / ``deserialize``), and template snippet formatting
    (``format_for_template``). Custom subclasses may override ``_serialize_value``
    to customise wire encoding while preserving ``clean`` and type checks, and
    may optionally define ``get_form_field(self, name: str)`` to override
    sandbox form field construction.
    """

    type: type | tuple[type, ...] | types.UnionType
    is_structured: ClassVar[bool] = False
    required: bool
    description: str | None
    default: Any
    default_factory: Callable[[], Any] | None
    choices: list[Any] | None
    allow_empty_attr: bool
    validators: tuple[Callable[[Any], Any], ...]
    name: str = ""
    private_name: str = ""
    _default_cache_name: str = ""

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
        attr_style: str = ATTR_STYLE_STRING,
        allow_empty_attr: bool = False,
        validators: Sequence[Callable[[Any], Any]] = (),
    ) -> None:
        if attr_style not in VALID_ATTR_STYLES:
            valid_styles = ", ".join(sorted(VALID_ATTR_STYLES))
            raise ValueError(
                f"Invalid attr_style {attr_style!r}; expected one of: {valid_styles}."
            )
        if default is not MISSING and default_factory is not None:
            raise ValueError("Cannot specify both 'default' and 'default_factory'.")
        if default_factory is not None and not callable(default_factory):
            raise TypeError(
                f"Expected callable for default_factory but got {type(default_factory).__name__}."
            )

        self.description = description
        self.required = bool(required)
        self.css_class = css_class
        self.attr = attr
        self.data_attr = data_attr
        self.attr_style = attr_style
        self.allow_empty_attr = bool(allow_empty_attr)
        self.validators = tuple(validators)
        self.default_factory = default_factory
        self.choices = None

        if choices is not None:
            raw_choices = list(choices)
            if not raw_choices:
                raise ValueError(EMPTY_CHOICES_ERROR)
            cleaned_choices: list[Any] = []
            for choice in raw_choices:
                cleaned_choice = self.clean(choice)
                self.validate(cleaned_choice)
                cleaned_choices.append(cleaned_choice)
            self.choices = cleaned_choices

        if default is not MISSING:
            self.default = self._prepare_default(default)
        else:
            self.default = None

    def _prepare_default(self, default: Any) -> Any:
        """Clean and validate a declared default value at parameter definition time."""
        cleaned_default = self.clean(default)
        self.validate(cleaned_default)
        return cleaned_default

    def resolve_default(self) -> Any:
        """Return the normalised default value for runtime inspection and access."""
        return self.default

    @property
    def type_name(self) -> str:
        """Return the human-readable type name for docs, errors, and API payloads."""
        return format_type_name(self.type)

    def clean(self, value: Any) -> Any:
        """Normalise an incoming value prior to validation and serialisation.

        Subclasses overriding ``clean`` should pass ``None`` through unchanged
        (or raise explicitly) so ``validate`` and ``serialize`` enforce
        ``required=True``.
        """
        return value

    def _validate_type(self, value: Any) -> None:
        """Raise TypeError when value does not match this parameter's declared type."""
        if not isinstance(value, self.type):
            raise TypeError(
                f"Expected {self.type_name} but got {type(value).__name__}."
            )

    def _run_validators(self, value: Any) -> None:
        """Run configured validators, adapting Django ValidationError to ValueError."""
        for validator in self.validators:
            try:
                validator(value)
            except ValidationError as exc:
                raise ValueError("; ".join(exc.messages)) from exc

    def _validate_value(self, value: Any) -> None:
        """Hook for subclass-specific invariants checked after type validation."""

    def validate(self, value: Any) -> None:
        """Validate value type, domain invariants, allowed choices, and validators."""
        if value is None and not self.required:
            return

        self._validate_type(value)
        self._validate_value(value)
        if self.choices is not None and not self.choices:
            raise ValueError(EMPTY_CHOICES_ERROR)
        if self.choices and value not in self.choices:
            raise ValueError(f"Expected one of {self.choices} but got {value}.")
        self._run_validators(value)

    def _is_optional_blank(self, value: Any) -> bool:
        """Return True when value is None or blank text on an optional parameter."""
        if self.required:
            return False
        value = resolve_promise(value=value)
        return value is None or (isinstance(value, str) and not value.strip())

    def _serialize_value(self, value: Any) -> str:
        """Encode a cleaned, type-validated Python value to its wire string."""
        return str(value)

    def serialize(self, value: Any) -> str:
        """Serialise a Python value to its external string wire representation.

        Runs ``clean(value)``, returns ``""`` when the cleaned value is ``None``
        on an optional parameter, enforces ``_validate_type(cleaned)`` (without
        running domain bounds, choices, or custom validators from
        ``validate()``), and delegates encoding to ``_serialize_value(cleaned)``.
        Subclasses customising wire encoding should override
        ``_serialize_value()`` so cleaning and type checks remain intact.

        Raises:
            TypeError: When the cleaned value does not match ``type`` (including
                ``None`` on a required parameter).
            ValueError: When ``clean()`` rejects a malformed input value.
        """
        cleaned = self.clean(value)
        if cleaned is None and not self.required:
            return ""
        self._validate_type(cleaned)
        return self._serialize_value(cleaned)

    def deserialize(self, value: Any) -> Any:
        """Deserialise a wire string or JSON primitive into a Python value."""
        return value

    def format_for_template(self, param_name: str, value: Any) -> str:
        """Format a parameter value for Django template tag documentation snippets."""
        value = resolve_promise(value=value)
        if isinstance(value, bool):
            return str(value)
        if isinstance(value, str):
            return f'"{value}"'
        return str(value)

    def docstring(self) -> str:
        """Build a concise single-line parameter API description."""
        docstr = self.name
        if self.required:
            docstr += f": {self.type_name}"
        else:
            docstr += f": Optional[{self.type_name}]"
        resolved_default = self.resolve_default()
        if resolved_default is not None:
            docstr += f" (default: {resolved_default})"
        elif self.default_factory is not None:
            factory_name = getattr(
                self.default_factory, "__name__", str(self.default_factory)
            )
            docstr += f" (default: {factory_name}())"
        if self.description:
            docstr += f" - {self.description}"
        return docstr

    def get_extra_context(self, param_name: str, value: Any) -> dict[str, Any]:
        """Return additional context variables derived from the parameter value."""
        return {}

    def get_css_classes(self, param_name: str, value: Any) -> list[str]:
        """Return CSS classes derived from the parameter value."""
        return []

    def get_html_attributes(self, param_name: str, value: Any) -> dict[str, Any]:
        """Return HTML attributes derived from the parameter value."""
        value = resolve_promise(value=value)
        if should_omit_attr_value(value, allow_empty_attr=self.allow_empty_attr):
            return {}
        attrs: dict[str, Any] = {}
        if self.attr:
            attr_name = (
                self.attr
                if isinstance(self.attr, str)
                else param_name.replace("_", "-")
            )
            attrs[attr_name] = value
        if self.data_attr:
            attr_name = (
                self.data_attr
                if isinstance(self.data_attr, str)
                else param_name.replace("_", "-")
            )
            attrs[f"data-{attr_name}"] = value
        return attrs

    def format_html_attributes(self, param_name: str, value: Any) -> str:
        """Format derived HTML attributes as an escaped attribute string."""
        if value is None:
            return ""
        attr_dict = self.get_html_attributes(param_name, value)
        if not attr_dict:
            return ""
        attr_strs: list[str] = []
        for attr_name, attr_value in attr_dict.items():
            if should_omit_attr_value(
                attr_value,
                allow_empty_attr=self.allow_empty_attr,
            ):
                continue
            if isinstance(attr_value, bool):
                if self.attr_style == ATTR_STYLE_BOOLEAN:
                    if attr_value:
                        attr_strs.append(escape(attr_name))
                else:
                    attr_strs.append(f'{escape(attr_name)}="{str(attr_value).lower()}"')
            else:
                attr_strs.append(f'{escape(attr_name)}="{escape(str(attr_value))}"')
        return " ".join(attr_strs)

    def has_been_set(self, obj: Any) -> bool:
        """Return True if the parameter has been explicitly set on the component instance."""
        return hasattr(obj, self.private_name)

    def __set_name__(self, owner: Any, name: str) -> None:
        self.name = name
        self.private_name = f"_{name}"
        self._default_cache_name = f"_default_{name}"

    def _has_dynamic_default(self) -> bool:
        """Return True when ``self.default`` requires per-instance evaluation."""
        return False

    def _get_or_cache_default(
        self,
        obj: Any,
        *,
        resolver: Callable[[], Any],
    ) -> Any:
        if not self._default_cache_name:
            return resolver()
        if not hasattr(obj, self._default_cache_name):
            setattr(obj, self._default_cache_name, resolver())
        return getattr(obj, self._default_cache_name)

    def _resolve_factory_default(self) -> Any:
        assert self.default_factory is not None
        factory_value = self.clean(self.default_factory())
        self.validate(factory_value)
        return factory_value

    def __get__(self, obj: Any, objtype: Any = None) -> Any:
        if obj is None:
            return self
        if hasattr(obj, self.private_name):
            return getattr(obj, self.private_name)
        if self.default_factory is not None:
            return self._get_or_cache_default(
                obj, resolver=self._resolve_factory_default
            )
        if self._has_dynamic_default():
            return self._get_or_cache_default(obj, resolver=self.resolve_default)
        if isinstance(self.default, MUTABLE_DEFAULT_TYPES):
            return self._get_or_cache_default(
                obj, resolver=lambda: copy.copy(self.default)
            )
        return self.default

    def __set__(self, obj: Any, value: Any) -> None:
        cleaned = self.clean(value)
        self.validate(cleaned)
        setattr(obj, self.private_name, cleaned)

    def __str__(self) -> str:
        return f"<{type(self).__name__} {self.name} of type {self.type_name}>"
