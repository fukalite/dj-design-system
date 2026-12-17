"""Canvas rendering service — resolves component specifications and renders them."""

from __future__ import annotations

import datetime
import itertools
import logging
import re
from collections import abc
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

import nh3
from django.db.models import Model
from django.template import Context, Template
from django.utils.html import format_html, format_html_join
from django.utils.safestring import SafeData, SafeString, mark_safe

from dj_design_system.components import BaseComponent, BlockComponent
from dj_design_system.constants import BUILTIN_APP_LABEL, BUILTIN_GALLERY_CSS
from dj_design_system.data import (
    BLOCK_CONTENT_PLACEHOLDER,
    CanvasSpec,
    ComponentInfo,
    ComponentMedia,
    GalleryParameter,
)
from dj_design_system.exceptions import (
    ComponentDoesNotExist,
    MultipleComponentsFound,
    VariantNotFoundError,
)
from dj_design_system.gallery import GalleryConfig, Variant
from dj_design_system.parameters.base import (
    BaseParam,
    is_dataclass_instance,
    serialize_json_value,
)
from dj_design_system.parameters.instance import instance_param_names
from dj_design_system.services import canvas_renderer as canvas_renderer_service
from dj_design_system.services import config as config_service
from dj_design_system.services import media as media_service
from dj_design_system.services.control_params import (
    CONTROL_PARAM_NAMES,
    control_param_key,
    declares_param,
    get_control_param,
)
from dj_design_system.services.registry import component_registry
from dj_design_system.slots import SLOT_PARAM_PREFIX
from dj_design_system.types import CanvasBackground, CanvasMode, ColorScheme, Theme


__all__ = [
    "ResolvedParamValue",
    "resolve_from_get_params",
    "resolve_gallery_value",
    "resolve_param_value",
    "resolve_param_values",
    "render_component",
    "merge_variant_params",
    "get_component_media",
    "build_canvas_url",
    "resolve_component",
    "coerce_single",
    "serialize_param_value",
    "canvas_mode_class",
    "canvas_bg_class",
    "resolve_canvas_iframe_theme",
    "resolve_canvas_iframe_color_scheme",
    "build_canvas_asset_tags",
    "VariantNotFoundError",
]


if TYPE_CHECKING:
    from django.http import QueryDict

    from dj_design_system.services.registry import ComponentRegistry


logger = logging.getLogger(__name__)

# Component classes already warned about returning a plain ``str`` from
# ``render()``, so the log isn't flooded on every canvas request.
_warned_unsafe_render: set[type] = set()


class _SanitizedBlockStr(SafeString):
    """Marker subclass for untrusted query-string slot/content values cleaned by nh3."""


def _get_trusted_block_strings(
    component_class: type, config: GalleryConfig | None
) -> set[str]:
    """Collect trusted block content and slot strings declared in Python/side-car configs."""
    trusted: set[str] = set()

    def _add(val: Any) -> None:
        resolved = resolve_param_value(val=val)
        if isinstance(resolved, str):
            trusted.add(resolved)
            trusted.add(resolved.replace("\r\n", "\n"))

    if issubclass(component_class, BlockComponent) and component_class.has_slots():
        for slot in component_class.get_slots().values():
            if slot.default:
                _add(slot.default)

    if config is not None:
        for key, val in config.param_defaults.items():
            if key == "content" or key.startswith(SLOT_PARAM_PREFIX):
                _add(val)
        for variant in config.variants:
            for key, val in variant.kwargs.items():
                if key == "content" or key.startswith(SLOT_PARAM_PREFIX):
                    _add(val)

    return trusted


def _render_trusted_block_value(
    val: str, extra_context: dict[str, Any] | None = None
) -> SafeString:
    """Render trusted block/slot strings, evaluating Django template syntax if present."""
    if "{%" in val or "{{" in val:
        template_str = val
        if not re.search(
            r"{%\n?\s*load\s+[^%]*\bdesign_components\b[^%]*%}", template_str
        ):
            template_str = f"{{% load design_components %}}\n{template_str}"
        template = _compile_canvas_template(template_str)
        return mark_safe(template.render(Context(extra_context or {})))
    return mark_safe(val)


def resolve_from_get_params(
    query_dict: QueryDict,
    registry: ComponentRegistry,
) -> CanvasSpec:
    """Build a ``CanvasSpec`` from an HTTP request's GET parameters."""
    component_name = query_dict.get("component", "").strip()
    if not component_name:
        raise ValueError("Missing required 'component' query parameter.")

    info = resolve_component(component_name, registry)
    param_specs = info.component_class.get_params()
    positional_arg_names = info.component_class.get_positional_args()

    # A bare control name is a legacy control unless the component declares it.
    excluded_keys = set(RESERVED_CANVAS_PARAMS)
    excluded_keys.update(
        name
        for name in CONTROL_PARAM_NAMES
        if not declares_param(info.component_class, name)
    )

    variant = (
        get_control_param(
            query_dict, "variant", bare_fallback="variant" in excluded_keys
        )
        or ""
    ).strip() or None

    raw_params = {k: v for k, v in query_dict.items() if k not in excluded_keys}

    positional_args, params = _coerce_params(
        raw_params, param_specs, positional_arg_names
    )

    if issubclass(info.component_class, BlockComponent):
        config = getattr(info, "gallery_config", None)
        trusted_strings = _get_trusted_block_strings(info.component_class, config)
        if info.component_class.has_slots():
            for key, value in raw_params.items():
                if key.startswith(SLOT_PARAM_PREFIX):
                    normalised = value.replace("\r\n", "\n")
                    if normalised in trusted_strings:
                        params[key] = normalised
                    else:
                        params[key] = _SanitizedBlockStr(nh3.clean(value))
        elif "content" in raw_params:
            normalised = raw_params["content"].replace("\r\n", "\n")
            if normalised in trusted_strings:
                params["content"] = normalised
            else:
                params["content"] = _SanitizedBlockStr(nh3.clean(raw_params["content"]))

    return CanvasSpec(
        component_name=component_name,
        params=params,
        positional_args=positional_args,
        variant=variant,
        resolved=True,
    )


@dataclass(frozen=True, slots=True)
class ResolvedParamValue:
    """Resolved gallery parameter value paired with its optional template snippet code."""

    value: Any
    code: str | None = None


def resolve_gallery_value(*, val: Any) -> ResolvedParamValue:
    """Unwrap GalleryParameter and invoke callables once, preserving code overrides."""
    code_override: str | None = None
    if isinstance(val, GalleryParameter):
        code_override = val.code
        val = val.value
    if callable(val):
        val = val()
    if isinstance(val, GalleryParameter):
        if code_override is None:
            code_override = val.code
        val = val.value
    return ResolvedParamValue(value=val, code=code_override)


def resolve_param_value(*, val: Any) -> Any:
    """Unwrap GalleryParameter and evaluate callables dynamically."""
    return resolve_gallery_value(val=val).value


def resolve_param_values(*, params: abc.Mapping[str, Any]) -> dict[str, Any]:
    """Return a dictionary with all GalleryParameter and callable values resolved."""
    return {k: resolve_param_value(val=v) for k, v in params.items()}


def _apply_positional_args(
    *,
    component_class: type[BaseComponent],
    pos_arg_names: list[str],
    positional_args: abc.Sequence[Any],
    target: dict[str, Any],
) -> None:
    """Map positional argument values onto *target* using the component's convention."""
    if hasattr(component_class, "map_positional_args"):
        component_class.map_positional_args(
            pos_arg_names, tuple(positional_args), target
        )
    else:
        for i, val in enumerate(positional_args):
            if i < len(pos_arg_names):
                target[pos_arg_names[i]] = val


def merge_variant_params(
    *,
    component_class: type[BaseComponent],
    config: GalleryConfig | None = None,
    variant: Variant | None = None,
    overrides: dict[str, Any] | None = None,
    positional_args: tuple[Any, ...] | list[Any] | None = None,
    resolve_values: bool = False,
    resolve_overrides: bool = True,
) -> dict[str, Any]:
    """Merge component parameters from GalleryConfig defaults, Variant, and explicit overrides.

    Precedence (lowest to highest):
    1. config.param_defaults
    2. variant.kwargs & variant.positional_args
    3. overrides (e.g. spec.params) & positional_args (e.g. spec.positional_args)
    """
    merged: dict[str, Any] = dict(config.param_defaults if config else {})
    pos_arg_names = (
        component_class.get_positional_args()
        if hasattr(component_class, "get_positional_args")
        else []
    )

    if variant:
        merged.update(variant.kwargs)
        if variant.positional_args:
            _apply_positional_args(
                component_class=component_class,
                pos_arg_names=pos_arg_names,
                positional_args=variant.positional_args,
                target=merged,
            )

    override_layer: dict[str, Any] = dict(overrides) if overrides else {}
    if positional_args:
        _apply_positional_args(
            component_class=component_class,
            pos_arg_names=pos_arg_names,
            positional_args=positional_args,
            target=override_layer,
        )

    if resolve_values and not resolve_overrides:
        merged = {
            k: resolve_param_value(val=v)
            for k, v in merged.items()
            if k not in override_layer
        }
        merged.update(override_layer)
        return merged

    merged.update(override_layer)
    if resolve_values:
        return resolve_param_values(params=merged)

    return merged


def _render_block_component(
    component_class: type[BlockComponent],
    kwargs: dict[str, Any],
    extra_context: dict[str, Any] | None = None,
) -> str:
    """Instantiate and render a BlockComponent with slots or default content."""
    kw = dict(kwargs)
    if component_class.has_slots():
        slots = {}
        slot_keys = [k for k in kw if k.startswith(SLOT_PARAM_PREFIX)]
        for key in slot_keys:
            slot_name = key[len(SLOT_PARAM_PREFIX) :]
            val = kw.pop(key)
            if isinstance(val, str) and not isinstance(val, _SanitizedBlockStr):
                val = _render_trusted_block_value(val, extra_context)
            slots[slot_name] = val
        for name, slot in component_class.get_slots().items():
            if name not in slots and slot.required:
                default_val = slot.default or f"Sample {name} content"
                if isinstance(default_val, str) and not isinstance(
                    default_val, _SanitizedBlockStr
                ):
                    default_val = _render_trusted_block_value(
                        default_val, extra_context
                    )
                slots[name] = default_val
        return _render_instance(component_class(slots=slots, **kw))

    content = kw.pop("content", BLOCK_CONTENT_PLACEHOLDER)
    if isinstance(content, str) and not isinstance(content, _SanitizedBlockStr):
        content = _render_trusted_block_value(content, extra_context)
    return _render_instance(component_class(content=content, **kw))


def _render_component_class(
    component_class: type,
    kwargs: dict[str, Any],
    extra_context: dict[str, Any] | None = None,
) -> str:
    """Instantiate and render a component class with given keyword arguments."""
    if issubclass(component_class, BlockComponent):
        return _render_block_component(
            component_class, kwargs, extra_context=extra_context
        )
    return _render_instance(component_class(**kwargs))


@lru_cache(maxsize=128)
def _compile_canvas_template(template_str: str) -> Template:
    """Compile and cache a template string for canvas rendering.

    Raises TemplateSyntaxError if the template string has invalid syntax.
    """
    return Template(template_str)


def _resolve_variant(
    config: GalleryConfig, component_name: str, variant_name: str | None
) -> Variant | None:
    """Retrieve variant from config or raise VariantNotFoundError if specified but missing."""
    if not variant_name:
        return None
    variant_obj = config.get_variant(variant_name)
    if variant_obj is None:
        raise VariantNotFoundError(
            f"Variant '{variant_name}' not found for component '{component_name}'."
        )
    return variant_obj


def _resolve_extra_context(
    config: GalleryConfig, variant: Variant | None = None
) -> dict[str, Any]:
    """Merge and resolve extra_context from GalleryConfig and Variant."""
    merged_extra: dict[str, Any] = dict(config.extra_context)
    if variant and variant.extra_context:
        merged_extra.update(variant.extra_context)
    return resolve_param_values(params=merged_extra)


def _render_with_canvas_template(
    component_class: type,
    canvas_template: str,
    resolved_kwargs: dict[str, Any],
    extra_context: dict[str, Any],
) -> str:
    """Render a component wrapped in a custom canvas Django template string."""
    has_component_placeholder = bool(
        re.search(r"\{\{\s*component\b[^}]*\}\}", canvas_template)
    )
    param_specs = (
        component_class.get_params() if hasattr(component_class, "get_params") else {}
    )
    param_defaults = {
        name: resolve_param_value(val=getattr(spec, "default", None))
        for name, spec in param_specs.items()
    }
    template_kwargs = {**param_defaults, **resolved_kwargs}

    if has_component_placeholder:
        component_html = _render_component_class(
            component_class, dict(resolved_kwargs), extra_context=extra_context
        )
        context_dict = {
            **template_kwargs,
            **extra_context,
            "component": mark_safe(component_html),
        }
    else:
        context_dict = {
            **template_kwargs,
            **extra_context,
        }

    template_str = canvas_template
    if not re.search(r"{%\n?\s*load\s+[^%]*\bdesign_components\b[^%]*%}", template_str):
        template_str = f"{{% load design_components %}}\n{template_str}"

    template = _compile_canvas_template(template_str)
    return template.render(Context(context_dict))


def render_component(
    spec: CanvasSpec,
    registry: ComponentRegistry,
    raise_errors: bool = False,
) -> str:
    """Instantiate a component from a ``CanvasSpec`` and return rendered HTML."""
    try:
        info = resolve_component(spec.component_name, registry)
        component_class = info.component_class
        config: GalleryConfig = getattr(info, "gallery_config", GalleryConfig())

        variant_obj = _resolve_variant(config, spec.component_name, spec.variant)
        canvas_template = (
            variant_obj.canvas_template
            if variant_obj and variant_obj.canvas_template is not None
            else config.canvas_template
        )
        resolved_extra_context = _resolve_extra_context(config, variant_obj)
        resolved_kwargs = merge_variant_params(
            component_class=component_class,
            config=config,
            variant=variant_obj,
            overrides=spec.params,
            positional_args=spec.positional_args,
            resolve_values=True,
            resolve_overrides=not spec.resolved,
        )

        if canvas_template:
            return _render_with_canvas_template(
                component_class,
                canvas_template,
                resolved_kwargs,
                resolved_extra_context,
            )

        return _render_component_class(
            component_class, resolved_kwargs, extra_context=resolved_extra_context
        )
    except Exception as exc:  # Catch all rendering/template exceptions
        if raise_errors:
            raise
        return format_html(
            '<p class="gallery-canvas-error">Could not render: {}</p>', str(exc)
        )


def _render_instance(component: Any) -> str:
    """Render a component instance, warning once if the output isn't marked safe.

    A custom ``render()`` that returns a plain ``str`` is emitted unescaped by
    template tags but escaped by the canvas, so it shows up as literal HTML in
    the gallery. The output is returned unchanged; callers decide how to show it.
    """
    html = str(component)
    component_class = type(component)
    if not isinstance(html, SafeData) and component_class not in _warned_unsafe_render:
        _warned_unsafe_render.add(component_class)
        logger.warning(
            "%s.render() returned a plain str, so the gallery canvas will escape "
            "its HTML. Return format_html(...) or mark_safe(...) instead.",
            component_class.__qualname__,
        )
    return html


def get_component_media(
    spec: CanvasSpec,
    registry: ComponentRegistry,
) -> ComponentMedia:
    """Return the CSS and JS media for a specific component."""
    try:
        info = resolve_component(spec.component_name, registry)
        return info.media
    except ValueError:
        return ComponentMedia()


# Keys the canvas always owns. Bare control names (``variant`` etc.) are
# deliberately absent: they are component parameters when the component
# declares them, so they must not be dropped from or shadowed in canvas URLs.
RESERVED_CANVAS_PARAMS = frozenset(
    {"component", *(control_param_key(n) for n in CONTROL_PARAM_NAMES)}
)


def build_canvas_url(
    spec: CanvasSpec,
    base_url: str,
    registry: ComponentRegistry | None = None,
    mode: str | None = None,
    theme: str | None = None,
    color_scheme: ColorScheme | str | None = None,
    *,
    component_class: type[BaseComponent] | None = None,
    **extra_query: Any,
) -> str:
    """Build a URL for the canvas iframe view from a ``CanvasSpec``.

    ``InstanceParam`` entries are omitted from the query string so the canvas
    loads live Python objects from the variant server-side. Core canvas control
    keys (``RESERVED_CANVAS_PARAMS``) and ``extra_query`` always take priority
    over component parameter names to prevent shadowing.

    Pass ``component_class`` when already resolved (for example, from a
    ``ComponentInfo``) to avoid a registry lookup; cannot be combined with
    ``registry``.
    """
    if component_class is not None:
        if registry is not None:
            raise ValueError("Cannot specify both 'registry' and 'component_class'.")
        if not isinstance(component_class, type):
            raise TypeError(
                f"Expected a component class for component_class but got {type(component_class).__name__}."
            )
        resolved_class: type[Any] | None = component_class
    else:
        resolved_class = None
        try:
            target_registry = registry if registry is not None else component_registry
            info = resolve_component(name=spec.component_name, registry=target_registry)
            resolved_class = info.component_class
        except Exception as exc:
            logger.debug(
                "Could not resolve component '%s': %s",
                spec.component_name,
                exc,
            )

    query: dict[str, Any] = {}
    positional_arg_names: list[str] = []
    param_specs: dict[str, BaseParam] = {}
    skipped: set[str] = set()
    if resolved_class is not None:
        if hasattr(resolved_class, "get_positional_args"):
            positional_arg_names = resolved_class.get_positional_args()
        if hasattr(resolved_class, "get_params"):
            param_specs = resolved_class.get_params()
            skipped = instance_param_names(component_class=resolved_class)

    for key, value in itertools.chain(
        zip(positional_arg_names, spec.positional_args),
        spec.params.items(),
    ):
        if (
            value is not None
            and key not in RESERVED_CANVAS_PARAMS
            and key not in extra_query
            and key not in skipped
        ):
            query[key] = serialize_param_value(
                value=value, param_spec=param_specs.get(key)
            )

    query["component"] = spec.component_name
    if spec.variant:
        query[control_param_key("variant")] = spec.variant
    if mode:
        query[control_param_key("mode")] = mode
    if theme:
        query[control_param_key("theme")] = theme
    if color_scheme:
        color_scheme_str = (
            color_scheme.value
            if isinstance(color_scheme, ColorScheme)
            else str(color_scheme)
        )
        query[control_param_key("color_scheme")] = color_scheme_str
    for k, v in extra_query.items():
        if v is not None:
            query[k] = v

    query_str = urlencode(query)
    sep = "&" if "?" in base_url else "?"
    return f"{base_url}{sep}{query_str}"


def resolve_component(name: str, registry: ComponentRegistry) -> ComponentInfo:
    """Look up a component by name, raising ``ValueError`` on failure."""
    try:
        for info in reversed(registry.list_ordered()):
            if info.qualified_name == name:
                return info

        if "__" in name:
            parts = name.split("__")
            return registry.get_by_name(parts[-1], app_label=parts[0])
        return registry.get_by_name(name)
    except ComponentDoesNotExist:
        raise ValueError(f"Component '{name}' not found in registry.")
    except MultipleComponentsFound:
        raise ValueError(
            f"Component '{name}' is ambiguous — found in multiple apps. "
            f"Use the fully qualified name."
        )


def _coerce_params(
    raw_params: dict[str, str],
    param_specs: dict[str, BaseParam],
    positional_arg_names: list[str],
) -> tuple[tuple[Any, ...], dict[str, Any]]:
    """Coerce string GET values to the types declared by param specs."""
    coerced_by_name: dict[str, Any] = {}
    for key, raw_value in raw_params.items():
        if key not in param_specs:
            continue
        coerced_by_name[key] = coerce_single(
            key=key, raw_value=raw_value, spec=param_specs[key]
        )

    positional_args: list[Any] = []
    for arg_name in positional_arg_names:
        if arg_name not in coerced_by_name:
            break
        positional_args.append(coerced_by_name.pop(arg_name))

    return tuple(positional_args), coerced_by_name


def coerce_single(key: str, raw_value: Any, spec: Any) -> object:
    """Deserialise a single parameter value via its BaseParam descriptor."""
    if not isinstance(spec, BaseParam):
        raise TypeError(
            f"Parameter '{key}': expected BaseParam descriptor, got {type(spec).__name__}."
        )
    try:
        return spec.deserialize(raw_value)
    except ValueError as exc:
        logger.warning(
            "Failed to deserialise parameter '%s' (%s): %s",
            key,
            type(spec).__name__,
            exc,
        )
        raise ValueError(f"Parameter '{key}': {exc}") from exc


def serialize_param_value(*, value: object, param_spec: Any = None) -> str:
    """Convert a parameter value to its string wire representation for URLs."""
    if param_spec is not None and hasattr(param_spec, "serialize"):
        return param_spec.serialize(value)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Model):
        return str(value.pk)
    if isinstance(value, (datetime.date, datetime.datetime, datetime.time)):
        return value.isoformat()
    if is_dataclass_instance(value) or isinstance(value, (list, dict)):
        return serialize_json_value(value)
    return str(value)


def canvas_mode_class(
    query_or_request: Any, component_class: type | None = None
) -> str:
    """Return the CSS class for the canvas mode from query params."""
    query_params = getattr(query_or_request, "GET", query_or_request)
    mode_param = get_control_param(
        query_params, "mode", bare_fallback=not declares_param(component_class, "mode")
    )
    if mode_param:
        try:
            mode = CanvasMode(mode_param)
        except ValueError:
            mode = CanvasMode.EXTENDED
    else:
        mode = CanvasMode.EXTENDED
    return f"canvas-wrapper--{mode.value}"


def canvas_bg_class(
    query_or_request: Any,
    theme_dict: Theme | None = None,
    component_class: type | None = None,
    color_scheme: ColorScheme = ColorScheme.LIGHT,
) -> str:
    """Return the CSS class for the canvas background from query params, theme, or settings."""
    query_params = getattr(query_or_request, "GET", query_or_request)
    bg_param = get_control_param(
        query_params, "bg", bare_fallback=not declares_param(component_class, "bg")
    )
    if bg_param:
        if bg_param in config_service.get_backgrounds():
            return f"canvas-bg-{bg_param}"
        if theme_dict and isinstance(
            theme_dict.canvas_background, (CanvasBackground, dict)
        ):
            if bg_param == f"theme-{theme_dict.value}":
                return f"canvas-bg-theme-{theme_dict.value}"
        if (
            theme_dict
            and theme_dict.supports_dark_mode
            and theme_dict.dark_mode
            and isinstance(
                theme_dict.dark_mode.canvas_background, (CanvasBackground, dict)
            )
        ):
            if bg_param == f"theme-{theme_dict.value}-dark":
                return f"canvas-bg-theme-{theme_dict.value}-dark"

    if (
        color_scheme == ColorScheme.DARK
        and theme_dict
        and theme_dict.supports_dark_mode
        and theme_dict.dark_mode
        and theme_dict.dark_mode.canvas_background
    ):
        if isinstance(theme_dict.dark_mode.canvas_background, str):
            return f"canvas-bg-{theme_dict.dark_mode.canvas_background}"
        if isinstance(theme_dict.dark_mode.canvas_background, (CanvasBackground, dict)):
            return f"canvas-bg-theme-{theme_dict.value}-dark"

    if theme_dict and theme_dict.canvas_background:
        if isinstance(theme_dict.canvas_background, str):
            return f"canvas-bg-{theme_dict.canvas_background}"
        if isinstance(theme_dict.canvas_background, (CanvasBackground, dict)):
            return f"canvas-bg-theme-{theme_dict.value}"

    return f"canvas-bg-{config_service.get_default_background_slug()}"


def resolve_canvas_iframe_color_scheme(
    *,
    query_params: Any,
    cookies: Any,
    theme: Theme,
) -> ColorScheme:
    """Resolve the active ``ColorScheme`` for a canvas iframe render."""
    if not theme.supports_dark_mode:
        return ColorScheme.LIGHT

    val = get_control_param(
        query_params,
        "color_scheme",
        bare_fallback=True,
    )
    if not val:
        val = cookies.get("dds_color_scheme")

    if val == ColorScheme.DARK.value:
        return ColorScheme.DARK
    return ColorScheme.LIGHT


def resolve_canvas_iframe_theme(
    *,
    query_params: Any,
    cookies: Any,
    info: ComponentInfo,
    spec: CanvasSpec,
) -> Theme:
    """Resolve the active ``Theme`` object for a canvas iframe render."""
    component_class = info.component_class
    theme_val = get_control_param(
        query_params,
        "theme",
        bare_fallback=not declares_param(component_class, "theme"),
    )
    if not theme_val:
        theme_val = cookies.get("dds_theme")

    available_theme_values = component_class.get_available_themes()

    if not theme_val:
        config = getattr(info, "gallery_config", None)
        if config:
            variant_obj = config.get_variant(spec.variant) if spec.variant else None
            if variant_obj and variant_obj.theme:
                theme_val = variant_obj.theme
            elif config.theme:
                theme_val = config.theme

    if theme_val not in available_theme_values:
        if available_theme_values:
            default_theme_val = config_service.get_default_theme().value
            theme_val = (
                default_theme_val
                if default_theme_val in available_theme_values
                else available_theme_values[0]
            )
        else:
            theme_val = config_service.get_default_theme().value

    return (
        config_service.get_theme(identifier=theme_val)
        or config_service.get_default_theme()
    )


def build_canvas_asset_tags(
    *,
    theme_dict: Theme,
    app_label: str,
    media: ComponentMedia,
    registry: ComponentRegistry = component_registry,
    color_scheme: ColorScheme = ColorScheme.LIGHT,
) -> tuple[str, str]:
    """Build deduplicated ``(component_css, component_js)`` HTML tag strings for a canvas iframe."""
    theme_css = list(theme_dict.css)
    theme_js = list(theme_dict.js)
    theme_css_bundles = media_service.get_bundle_urls(theme_dict.css_bundles, "css")
    theme_js_bundles = media_service.get_bundle_urls(theme_dict.js_bundles, "js")

    if (
        color_scheme == ColorScheme.DARK
        and theme_dict.supports_dark_mode
        and theme_dict.dark_mode
    ):
        theme_css.extend(theme_dict.dark_mode.css)
        theme_js.extend(theme_dict.dark_mode.js)
        theme_css_bundles.extend(
            media_service.get_bundle_urls(theme_dict.dark_mode.css_bundles, "css")
        )
        theme_js_bundles.extend(
            media_service.get_bundle_urls(theme_dict.dark_mode.js_bundles, "js")
        )

    app_cfg = config_service.get_app_settings(app_label=app_label)
    app_css = list(app_cfg.css)
    app_js = list(app_cfg.js)
    app_css_bundles = media_service.get_bundle_urls(app_cfg.css_bundles, "css")
    app_js_bundles = media_service.get_bundle_urls(app_cfg.js_bundles, "js")

    extra_css: list[str] = []
    extra_js: list[str] = []
    if app_label == BUILTIN_APP_LABEL:
        builtin_media = registry.get_builtin_media()
        extra_css = [BUILTIN_GALLERY_CSS, *builtin_media.css]
        extra_js = list(builtin_media.js)

    all_css_urls = list(
        dict.fromkeys(
            theme_css_bundles
            + [media_service.resolve_asset_url(path=p) for p in theme_css]
            + app_css_bundles
            + [media_service.resolve_asset_url(path=p) for p in app_css]
            + [media_service.resolve_asset_url(path=p) for p in extra_css]
            + [media_service.resolve_asset_url(path=p) for p in media.css]
        )
    )
    all_js_urls = list(
        dict.fromkeys(
            canvas_renderer_service.global_js_urls()
            + theme_js_bundles
            + [media_service.resolve_asset_url(path=p) for p in theme_js]
            + app_js_bundles
            + [media_service.resolve_asset_url(path=p) for p in app_js]
            + [media_service.resolve_asset_url(path=p) for p in extra_js]
            + [media_service.resolve_asset_url(path=p) for p in media.js]
        )
    )

    component_css = format_html_join(
        "", '<link rel="stylesheet" href="{}">', ((u,) for u in all_css_urls)
    )
    component_js = format_html_join(
        "",
        '<script{} src="{}"></script>',
        (
            (
                mark_safe(' type="module"')
                if "dj_design_system/components/" in u
                else "",
                u,
            )
            for u in all_js_urls
        ),
    )
    return component_css, component_js
