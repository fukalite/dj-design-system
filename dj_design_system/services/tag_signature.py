"""Generate template tag signature documentation for components."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, NamedTuple, cast

from django.db.models import Model

from dj_design_system.components import BaseComponent, BlockComponent
from dj_design_system.components.base import get_own_meta
from dj_design_system.data import (
    BLOCK_CONTENT_PLACEHOLDER,
    CanvasSpec,
    GalleryParameter,
)
from dj_design_system.exceptions import ComponentDoesNotExist
from dj_design_system.gallery import GalleryConfig, Variant
from dj_design_system.parameters import (
    BoolParam,
    EnumParam,
    QuerySetParam,
    StrParam,
    URLParam,
)
from dj_design_system.parameters.base import BaseParam
from dj_design_system.parameters.model import ModelParam
from dj_design_system.services import canvas as canvas_service
from dj_design_system.services import config as config_service
from dj_design_system.services.component import derive_name, get_meta_name
from dj_design_system.services.registry import component_registry
from dj_design_system.slots import SLOT_PARAM_PREFIX
from dj_design_system.types import DocVariantConfig, DocVariantStrategy


try:
    from pygments import highlight
    from pygments.formatters import HtmlFormatter
    from pygments.lexers import DjangoLexer, HtmlLexer

    HAS_PYGMENTS = True
except ImportError:
    HAS_PYGMENTS = False


QUERYSET_EXAMPLE_MAX_ROWS = 3


class TagSignature(NamedTuple):
    """Container for minimal and maximal tag usage signatures."""

    minimal: str
    maximal: str
    minimal_html: str
    maximal_html: str
    minimal_spec: CanvasSpec
    maximal_spec: CanvasSpec


@dataclass(frozen=True)
class UsageExample:
    """Resolved documentation usage example for a component."""

    name: str
    label: str
    description: str | None
    code: str
    code_html: str
    spec: CanvasSpec
    canvas_id: str = ""
    preview_url: str | None = None

    def __post_init__(self) -> None:
        if not self.canvas_id:
            object.__setattr__(self, "canvas_id", self.name)


def _generate_example_value(
    param_spec: Any,
    param_name: str,
    str_example_index: int = 0,
    *,
    param_factory: Callable[..., Any] | None = None,
) -> Any:
    """Generate a representative example value for a parameter."""
    if param_factory is not None:
        return param_factory(
            param_spec=param_spec,
            param_name=param_name,
            index=str_example_index,
        )

    if param_spec.default is not None and param_spec.default != "":
        return param_spec.default

    if hasattr(param_spec, "choices") and param_spec.choices:
        non_empty = [c for c in param_spec.choices if c != ""]
        if non_empty:
            return non_empty[0]

    if isinstance(param_spec, BoolParam):
        if param_spec.default is not None:
            return param_spec.default
        return True
    if isinstance(param_spec, URLParam):
        return "/example/" if param_spec.allow_relative else "https://example.com"
    if isinstance(param_spec, EnumParam):
        return next(iter(param_spec.enum_type))
    if isinstance(param_spec, StrParam):
        examples = ["foo", "bar", "baz"]
        return examples[str_example_index % len(examples)]

    if isinstance(param_spec, ModelParam):
        model = param_spec.resolve_model()
        return model.objects.order_by("-pk").first()

    if isinstance(param_spec, QuerySetParam):
        model = param_spec.resolve_model()
        pk_list = list(
            model.objects.order_by("-pk").values_list("pk", flat=True)[
                :QUERYSET_EXAMPLE_MAX_ROWS
            ]
        )
        return model.objects.filter(pk__in=pk_list).order_by("-pk")

    return param_spec.default if param_spec.default is not None else None


def _unwrap_gallery_parameter(*, value: Any) -> Any:
    """Unwrap a GalleryParameter wrapper without invoking callables."""
    if isinstance(value, GalleryParameter):
        return value.value
    return value


def _format_resolved_value(
    *,
    param_name: str,
    resolved: canvas_service.ResolvedParamValue,
    param_spec: BaseParam | None = None,
    include_name: bool = False,
) -> str:
    """Format an already-resolved argument value for Django template tag syntax."""
    if resolved.code is not None:
        formatted = resolved.code
    elif param_spec is not None:
        formatted = param_spec.format_for_template(param_name, resolved.value)
    elif isinstance(resolved.value, bool):
        formatted = str(resolved.value)
    elif isinstance(resolved.value, str):
        formatted = f'"{resolved.value}"'
    elif isinstance(resolved.value, Model):
        formatted = param_name
    else:
        formatted = str(resolved.value)
    return f"{param_name}={formatted}" if include_name else formatted


def _resolve_and_format_arg(
    *,
    param_name: str,
    raw_value: Any,
    param_spec: BaseParam | None = None,
    include_name: bool = False,
) -> tuple[canvas_service.ResolvedParamValue, str]:
    """Resolve a raw parameter value once and format it for Django template syntax."""
    resolved = canvas_service.resolve_gallery_value(val=raw_value)
    formatted = _format_resolved_value(
        param_name=param_name,
        resolved=resolved,
        param_spec=param_spec,
        include_name=include_name,
    )
    return resolved, formatted


def _resolve_content_override(*, raw_content: Any) -> tuple[Any, str | None]:
    """Resolve block content once into (spec_value, snippet_text), guarding None."""
    if raw_content is None:
        return None, None
    resolved = canvas_service.resolve_gallery_value(val=raw_content)
    if resolved.code is not None:
        return resolved.value, resolved.code
    if resolved.value is not None:
        return resolved.value, str(resolved.value)
    return None, None


def _resolve_slot_overrides(
    *, slot_overrides: Mapping[str, Any]
) -> tuple[dict[str, str], dict[str, Any]]:
    """Resolve slot override values once into snippet text and spec values."""
    snippet_overrides: dict[str, str] = {}
    spec_overrides: dict[str, Any] = {}
    for key, raw_val in slot_overrides.items():
        resolved = canvas_service.resolve_gallery_value(val=raw_val)
        spec_overrides[key] = resolved.value
        if resolved.code is not None:
            snippet_overrides[key] = resolved.code
        elif resolved.value is not None and resolved.value != "":
            snippet_overrides[key] = str(resolved.value)
        else:
            snippet_overrides[key] = ""
    return snippet_overrides, spec_overrides


def _split_tag_params(params_str: str) -> list[str]:
    """Split a template tag parameter string, respecting quoted values and nested structures."""
    result: list[str] = []
    current = ""
    in_double_quotes = False
    in_single_quotes = False
    nesting_level = 0

    for char in params_str:
        if char == '"' and not in_single_quotes:
            in_double_quotes = not in_double_quotes
        elif char == "'" and not in_double_quotes:
            in_single_quotes = not in_single_quotes
        elif char in "[{(" and not (in_double_quotes or in_single_quotes):
            nesting_level += 1
        elif char in "]})" and not (in_double_quotes or in_single_quotes):
            nesting_level -= 1

        if (
            char == " "
            and not (in_double_quotes or in_single_quotes)
            and nesting_level <= 0
        ):
            if current:
                result.append(current)
            current = ""
        else:
            current += char

    if current:
        result.append(current)
    return result


def _format_multiline_example(
    example_str: str, is_block: bool, component_name: str
) -> str:
    """Format a tag example string into a multi-line, readable format."""
    if not is_block:
        if not example_str.startswith("{%"):
            return example_str

        inner = example_str[2:-2].strip()
        parts = inner.split(None, 1)

        if len(parts) == 1:
            return example_str

        component = parts[0]
        params = parts[1]

        param_list = _split_tag_params(params)

        if len(param_list) <= 2:
            return example_str

        formatted = f"{{% {component}\n"
        for i, param in enumerate(param_list):
            formatted += f"  {param}"
            if i < len(param_list) - 1:
                formatted += "\n"
        formatted += "\n%}"
        return formatted

    else:
        # Split on the tag's closing "%}" rather than the first "}", which
        # may belong to a dict literal in the parameters.
        opening_end = example_str.find("%}")
        if opening_end == -1:
            return example_str
        opening_match = example_str[: opening_end + 2]
        rest = example_str[len(opening_match) :]

        closing_start = rest.rfind("{%")
        if closing_start == -1:
            return example_str

        content = rest[:closing_start].strip()

        inner = opening_match[2:-2].strip()
        parts = inner.split(None, 1)

        if len(parts) == 1:
            if "\n" in content:
                formatted = (
                    f"{{% {component_name} %}}\n{content}\n{{% end{component_name} %}}"
                )
            else:
                formatted = (
                    f"{{% {component_name} %}}{content}{{% end{component_name} %}}"
                )
        else:
            component = parts[0]
            params = parts[1]

            param_list = _split_tag_params(params)

            if len(param_list) <= 1:
                formatted = f"{{% {component} {' '.join(param_list)} %}}\n{content}\n{{% end{component_name} %}}"
            else:
                formatted = f"{{% {component}\n"
                for i, param in enumerate(param_list):
                    formatted += f"  {param}"
                    if i < len(param_list) - 1:
                        formatted += "\n"
                formatted += f"\n%}}\n{content}\n{{% end{component_name} %}}"

        return formatted


def highlight_code(code: str) -> str:
    """Apply syntax highlighting to Django template code using Pygments."""
    if not HAS_PYGMENTS:
        return ""

    try:
        fmt = HtmlFormatter(style="monokai", noclasses=False, nowrap=True)
        highlighted = highlight(code, DjangoLexer(), fmt)
        return highlighted
    except (ValueError, TypeError):
        return ""


def highlight_html(html_str: str) -> str:
    """Apply syntax highlighting to raw HTML using Pygments."""
    if not HAS_PYGMENTS:
        return ""

    try:
        fmt = HtmlFormatter(style="monokai", noclasses=False, nowrap=True)
        highlighted = highlight(html_str, HtmlLexer(), fmt)
        return highlighted
    except (ValueError, TypeError):
        return ""


def _resolve_slot_placeholder(
    *,
    slot_name: str,
    slot: Any,
    slot_factory: Callable[..., Any] | None = None,
) -> str:
    """Resolve placeholder content for a slot in auto-generated examples."""
    if slot_factory is not None:
        return str(slot_factory(slot=slot, slot_name=slot_name))
    return slot.default or f"Sample {slot_name} content"


def _build_slot_lines(
    component_class: type[BlockComponent],
    required_only: bool,
    slot_overrides: Mapping[str, str] | None = None,
    *,
    defaults_only: bool = False,
    slot_factory: Callable[..., Any] | None = None,
) -> str:
    """Build {% slot "name" %}...{% endslot %} lines for a slotted component."""
    slots = component_class.get_slots()
    lines = []
    slot_overrides = slot_overrides or {}
    for name, slot in slots.items():
        override_key = f"{SLOT_PARAM_PREFIX}{name}"
        if override_key in slot_overrides:
            value = slot_overrides[override_key]
            if value:
                lines.append(f'  {{% slot "{name}" %}}{value}{{% endslot %}}')
            continue

        if defaults_only:
            if not slot.required and not slot.default:
                continue
        elif required_only and not slot.required:
            continue

        placeholder = _resolve_slot_placeholder(
            slot_name=name,
            slot=slot,
            slot_factory=slot_factory,
        )
        lines.append(f'  {{% slot "{name}" %}}{placeholder}{{% endslot %}}')
    return "\n".join(lines) + "\n" if lines else ""


def _build_current_slotted_raw(
    component_name: str,
    args_str: str,
    slot_kwargs: dict[str, str],
    block_class: type[BlockComponent],
) -> str:
    opening = f"{{% {component_name}"
    if args_str:
        opening += f" {args_str}"
    opening += " %}"

    slot_lines_parts = []
    for name, value in slot_kwargs.items():
        if value:
            slot_lines_parts.append(f'  {{% slot "{name}" %}}{value}{{% endslot %}}')

    if not slot_lines_parts and not slot_kwargs:
        for name, slot in block_class.get_slots().items():
            if slot.required:
                placeholder = slot.default or f"Sample {name} content"
                slot_lines_parts.append(
                    f'  {{% slot "{name}" %}}{placeholder}{{% endslot %}}'
                )

    slot_content = "\n".join(slot_lines_parts) + "\n" if slot_lines_parts else ""
    return f"{opening}\n{slot_content}{{% end{component_name} %}}"


def _build_current_non_slotted_raw(
    component_name: str,
    args_str: str,
    is_block: bool,
    content_val: str | None,
) -> str:
    opening = f"{{% {component_name}"
    if args_str:
        opening += f" {args_str}"
    opening += " %}"

    if is_block:
        content = content_val or BLOCK_CONTENT_PLACEHOLDER
        raw = f"{opening}{content}{{% end{component_name} %}}"
    else:
        raw = opening
    return _format_multiline_example(raw, is_block, component_name)


@dataclass(frozen=True, slots=True)
class _ResolvedBlockOverrides:
    """Resolved slot and block-content overrides split into snippet and spec values."""

    snippet_slots: dict[str, str]
    spec_slots: dict[str, Any]
    content_value: Any
    content_snippet: str | None


def _extract_block_overrides(
    *,
    source: dict[str, Any],
    is_block: bool,
    is_slotted: bool,
) -> _ResolvedBlockOverrides:
    """Pop and resolve slot and block-content overrides from *source*."""
    raw_slots = {
        k: source.pop(k) for k in list(source.keys()) if k.startswith(SLOT_PARAM_PREFIX)
    }
    snippet_slots, spec_slots = (
        _resolve_slot_overrides(slot_overrides=raw_slots) if is_slotted else ({}, {})
    )
    raw_content = source.pop("content", None) if is_block else None
    content_value, content_snippet = (
        _resolve_content_override(raw_content=raw_content)
        if is_block and not is_slotted
        else (None, None)
    )
    return _ResolvedBlockOverrides(
        snippet_slots=snippet_slots,
        spec_slots=spec_slots,
        content_value=content_value,
        content_snippet=content_snippet,
    )


def _resolve_explicit_args(
    *,
    kwargs: Mapping[str, Any],
    positional_args: Sequence[str],
    params: Mapping[str, BaseParam],
) -> tuple[list[str], list[Any], list[str], dict[str, Any]]:
    """Resolve and format explicit positional and keyword argument mappings once."""
    pos_formatted: list[str] = []
    pos_values: list[Any] = []
    for name in positional_args:
        if name in kwargs:
            resolved, formatted = _resolve_and_format_arg(
                param_name=name,
                raw_value=kwargs[name],
                param_spec=params.get(name),
            )
            pos_formatted.append(formatted)
            pos_values.append(resolved.value)

    kw_formatted: list[str] = []
    kw_values: dict[str, Any] = {}
    for name, raw_val in kwargs.items():
        if name in positional_args:
            continue
        resolved, formatted = _resolve_and_format_arg(
            param_name=name,
            raw_value=raw_val,
            param_spec=params.get(name),
            include_name=True,
        )
        kw_formatted.append(formatted)
        kw_values[name] = resolved.value

    return pos_formatted, pos_values, kw_formatted, kw_values


def generate_current_tag_signature(
    component_class: type[BaseComponent],
    kwargs: dict[str, Any],
    canvas_component_name: str | None = None,
    tag_name: str | None = None,
) -> TagSignature:
    """Generate a tag usage signature reflecting the currently-active parameter values."""
    component_name = (
        tag_name or get_meta_name(component_class) or derive_name(component_class)
    )
    params = component_class.get_params()
    positional_args = component_class.get_positional_args()
    is_block = issubclass(component_class, BlockComponent)
    is_slotted = is_block and cast(type[BlockComponent], component_class).has_slots()
    block_class = cast(type[BlockComponent], component_class) if is_block else None

    working_kwargs = dict(kwargs)
    block_overrides = _extract_block_overrides(
        source=working_kwargs,
        is_block=is_block,
        is_slotted=is_slotted,
    )
    positional, positional_values, keyword, keyword_values = _resolve_explicit_args(
        kwargs=working_kwargs,
        positional_args=positional_args,
        params=params,
    )

    args_str = " ".join(positional + keyword)

    if is_slotted:
        assert block_class is not None
        slot_kwargs = {
            k[len(SLOT_PARAM_PREFIX) :]: text
            for k, text in block_overrides.snippet_slots.items()
        }
        formatted = _build_current_slotted_raw(
            component_name=component_name,
            args_str=args_str,
            slot_kwargs=slot_kwargs,
            block_class=block_class,
        )
    else:
        formatted = _build_current_non_slotted_raw(
            component_name=component_name,
            args_str=args_str,
            is_block=is_block,
            content_val=block_overrides.content_snippet,
        )

    highlighted = highlight_code(formatted)

    spec_params: dict[str, Any] = {**keyword_values, **block_overrides.spec_slots}
    if is_block and not is_slotted and block_overrides.content_value is not None:
        spec_params["content"] = block_overrides.content_value
    spec = CanvasSpec(
        component_name=canvas_component_name or component_name,
        params=spec_params,
        positional_args=tuple(positional_values),
        resolved=True,
    )

    return TagSignature(
        minimal=formatted,
        maximal=formatted,
        minimal_html=highlighted,
        maximal_html=highlighted,
        minimal_spec=spec,
        maximal_spec=spec,
    )


def _build_sig_raw(
    component_name: str,
    positional_formatted: list[str],
    keyword_formatted: list[str],
    is_block: bool,
    is_slotted: bool,
    block_class: type[BlockComponent] | None,
    required_only: bool,
    slot_overrides: Mapping[str, str] | None = None,
    content_override: str | None = None,
    *,
    defaults_only: bool = False,
    slot_factory: Callable[..., Any] | None = None,
) -> str:
    all_args = positional_formatted + keyword_formatted
    args_str = " ".join(all_args)

    if is_slotted:
        assert block_class is not None
        opening = f"{{% {component_name}"
        if args_str:
            opening += f" {args_str}"
        opening += " %}"
        slot_lines = _build_slot_lines(
            block_class,
            required_only=required_only,
            slot_overrides=slot_overrides,
            defaults_only=defaults_only,
            slot_factory=slot_factory,
        )
        return f"{opening}\n{slot_lines}{{% end{component_name} %}}"
    elif is_block:
        opening = f"{{% {component_name}"
        if args_str:
            opening += f" {args_str}"
        opening += " %}"
        body = (
            content_override
            if content_override is not None
            else BLOCK_CONTENT_PLACEHOLDER
        )
        raw = f"{opening}{body}{{% end{component_name} %}}"
        return _format_multiline_example(raw, is_block, component_name)
    else:
        opening = f"{{% {component_name}"
        if args_str:
            opening += f" {args_str}"
        opening += " %}"
        return _format_multiline_example(opening, is_block, component_name)


def _select_generated_value(
    *,
    spec: BaseParam,
    param_name: str,
    str_index: int,
    strategy: DocVariantStrategy,
    param_factory: Callable[..., Any] | None = None,
) -> tuple[Any, int]:
    """Select an auto-generated raw value for *spec* under *strategy*.

    Returns ``(raw_value, next_str_index)``.
    """
    if (
        strategy == DocVariantStrategy.DEFAULTS
        and spec.default is not None
        and spec.default != ""
    ):
        return spec.default, str_index

    if strategy == DocVariantStrategy.MAXIMAL or spec.required:
        raw_val = _generate_example_value(
            param_spec=spec,
            param_name=param_name,
            str_example_index=str_index,
            param_factory=param_factory,
        )
        next_index = str_index + 1 if isinstance(spec, StrParam) else str_index
        return raw_val, next_index

    return None, str_index


def _build_positional_values(
    *,
    positional_args: Sequence[str],
    params: Mapping[str, BaseParam],
    overrides: Mapping[str, Any],
    strategy: DocVariantStrategy,
    param_factory: Callable[..., Any] | None = None,
) -> tuple[list[str], list[Any], int]:
    formatted_args: list[str] = []
    resolved_values: list[Any] = []
    str_index = 0
    for arg_name in positional_args:
        if arg_name in overrides:
            resolved, formatted = _resolve_and_format_arg(
                param_name=arg_name,
                raw_value=overrides[arg_name],
                param_spec=params.get(arg_name),
            )
            formatted_args.append(formatted)
            resolved_values.append(resolved.value)
            continue

        spec = params.get(arg_name)
        if spec is None:
            continue
        raw_val, str_index = _select_generated_value(
            spec=spec,
            param_name=arg_name,
            str_index=str_index,
            strategy=strategy,
            param_factory=param_factory,
        )
        keep_none = (
            strategy not in (DocVariantStrategy.MAXIMAL, DocVariantStrategy.DEFAULTS)
            and spec.required
        )
        if raw_val is None and not keep_none:
            continue
        resolved, formatted = _resolve_and_format_arg(
            param_name=arg_name,
            raw_value=raw_val,
            param_spec=spec,
        )
        if resolved.value is not None or resolved.code is not None or keep_none:
            formatted_args.append(formatted)
            resolved_values.append(resolved.value)
    return formatted_args, resolved_values, str_index


def _build_keyword_values(
    *,
    positional_args: Sequence[str],
    params: Mapping[str, BaseParam],
    overrides: Mapping[str, Any],
    start_str_index: int,
    strategy: DocVariantStrategy,
    mutually_exclusive: Sequence[tuple[str, str]] | None = None,
    param_factory: Callable[..., Any] | None = None,
) -> tuple[list[str], dict[str, Any]]:
    formatted_keywords: list[str] = []
    resolved_values: dict[str, Any] = {}
    str_index = start_str_index

    for param_name, raw_val in overrides.items():
        if param_name in positional_args:
            continue
        resolved, formatted = _resolve_and_format_arg(
            param_name=param_name,
            raw_value=raw_val,
            param_spec=params.get(param_name),
            include_name=True,
        )
        formatted_keywords.append(formatted)
        resolved_values[param_name] = resolved.value

    excluded_params: set[str] = set()
    apply_exclusions = strategy in (
        DocVariantStrategy.MAXIMAL,
        DocVariantStrategy.DEFAULTS,
    )
    if apply_exclusions and mutually_exclusive:
        for a, b in mutually_exclusive:
            if a in resolved_values or a in positional_args:
                excluded_params.add(b)
            elif b in resolved_values or b in positional_args:
                excluded_params.add(a)

    for param_name, spec in params.items():
        if (
            param_name in positional_args
            or param_name in overrides
            or param_name in excluded_params
        ):
            continue

        raw_val, str_index = _select_generated_value(
            spec=spec,
            param_name=param_name,
            str_index=str_index,
            strategy=strategy,
            param_factory=param_factory,
        )
        if raw_val is None:
            continue
        resolved, formatted = _resolve_and_format_arg(
            param_name=param_name,
            raw_value=raw_val,
            param_spec=spec,
            include_name=True,
        )
        if resolved.value is None and resolved.code is None:
            continue
        formatted_keywords.append(formatted)
        resolved_values[param_name] = resolved.value

        if apply_exclusions and mutually_exclusive:
            for a, b in mutually_exclusive:
                if param_name == a:
                    excluded_params.add(b)
                elif param_name == b:
                    excluded_params.add(a)

    return formatted_keywords, resolved_values


def validate_explicit_variant(
    *,
    component_class: type[BaseComponent],
    variant: Variant,
    merged_kwargs: Mapping[str, Any],
    config: GalleryConfig | None = None,
) -> None:
    """Validate that an explicit variant defines all required parameters and slots.

    Expects *merged_kwargs* from ``merge_variant_params(..., resolve_values=False)``
    so callable required slots are checked for presence without being invoked.
    """
    effective_template = (
        variant.canvas_template
        if variant.canvas_template is not None
        else (config.canvas_template if config else None)
    )
    if effective_template and not re.search(
        r"\{\{\s*component\b[^}]*\}\}", effective_template
    ):
        return

    component_name = get_meta_name(component_class) or derive_name(component_class)
    params = component_class.get_params()
    for param_name, spec in params.items():
        if spec.required and spec.default is None and param_name not in merged_kwargs:
            raise ValueError(
                f"Variant '{variant.name}' for component '{component_name}' "
                f"is missing required parameter '{param_name}'."
            )

    if issubclass(component_class, BlockComponent) and component_class.has_slots():
        for slot_name, slot in component_class.get_slots().items():
            slot_key = f"{SLOT_PARAM_PREFIX}{slot_name}"
            val = _unwrap_gallery_parameter(value=merged_kwargs.get(slot_key))
            if slot.required and not slot.default and not val:
                raise ValueError(
                    f"Variant '{variant.name}' for component '{component_name}' "
                    f"is missing required slot '{slot_name}'."
                )


def _build_example_signature(
    *,
    component_class: type[BaseComponent],
    component_name: str,
    canvas_name: str,
    config: GalleryConfig | None = None,
    variant: Variant | None = None,
    doc_variant: DocVariantConfig | None = None,
) -> tuple[str, str, CanvasSpec]:
    """Build raw snippet, highlighted HTML, and CanvasSpec for a documentation example."""
    params = component_class.get_params()
    positional_args = component_class.get_positional_args()
    is_block = issubclass(component_class, BlockComponent)
    is_slotted = is_block and cast(type[BlockComponent], component_class).has_slots()
    block_class = cast(type[BlockComponent], component_class) if is_block else None

    if variant is not None:
        merged_kwargs = canvas_service.merge_variant_params(
            component_class=component_class, config=config, variant=variant
        )
        validate_explicit_variant(
            component_class=component_class,
            variant=variant,
            merged_kwargs=merged_kwargs,
            config=config,
        )
        block_overrides = _extract_block_overrides(
            source=merged_kwargs,
            is_block=is_block,
            is_slotted=is_slotted,
        )
        pos_fmt, pos_vals, kw_fmt, kw_vals = _resolve_explicit_args(
            kwargs=merged_kwargs,
            positional_args=positional_args,
            params=params,
        )

        code = _build_sig_raw(
            component_name,
            pos_fmt,
            kw_fmt,
            is_block,
            is_slotted,
            block_class,
            required_only=True,
            slot_overrides=block_overrides.snippet_slots,
            content_override=block_overrides.content_snippet,
        )
        code_html = highlight_code(code)

        slot_params: dict[str, Any] = {}
        if is_slotted:
            assert block_class is not None
            for slot_name, slot in block_class.get_slots().items():
                override_key = f"{SLOT_PARAM_PREFIX}{slot_name}"
                if override_key in block_overrides.spec_slots:
                    raw_val = block_overrides.spec_slots[override_key]
                    if raw_val is not None and raw_val != "":
                        slot_params[override_key] = raw_val
                    elif slot.default:
                        slot_params[override_key] = ""
                elif slot.required and slot.default:
                    slot_params[override_key] = slot.default
        elif is_block and not is_slotted and block_overrides.content_value is not None:
            slot_params["content"] = block_overrides.content_value

        spec = CanvasSpec(
            component_name=canvas_name,
            params={**kw_vals, **slot_params},
            positional_args=tuple(pos_vals),
            variant=variant.name,
            resolved=True,
        )
        return code, code_html, spec

    strategy = (
        doc_variant.strategy if doc_variant is not None else DocVariantStrategy.MINIMAL
    )
    param_factory = doc_variant.param_factory if doc_variant is not None else None
    slot_factory = doc_variant.slot_factory if doc_variant is not None else None
    base_kwargs = canvas_service.merge_variant_params(
        component_class=component_class, config=config, variant=None
    )
    if doc_variant is not None and doc_variant.kwargs:
        base_kwargs.update(doc_variant.kwargs)

    block_overrides = _extract_block_overrides(
        source=base_kwargs,
        is_block=is_block,
        is_slotted=is_slotted,
    )

    meta = get_own_meta(component_class)
    mutually_exclusive = getattr(meta, "mutually_exclusive", [])

    pos_fmt, pos_vals, str_index = _build_positional_values(
        positional_args=positional_args,
        params=params,
        overrides=base_kwargs,
        strategy=strategy,
        param_factory=param_factory,
    )
    kw_fmt, kw_vals = _build_keyword_values(
        positional_args=positional_args,
        params=params,
        overrides=base_kwargs,
        start_str_index=str_index,
        strategy=strategy,
        mutually_exclusive=mutually_exclusive,
        param_factory=param_factory,
    )
    if strategy == DocVariantStrategy.MAXIMAL:
        required_only_slots = False
        defaults_only_slots = False
    elif strategy == DocVariantStrategy.DEFAULTS:
        required_only_slots = False
        defaults_only_slots = True
    else:
        required_only_slots = strategy != DocVariantStrategy.ALL_SLOTS
        defaults_only_slots = False

    code = _build_sig_raw(
        component_name,
        pos_fmt,
        kw_fmt,
        is_block,
        is_slotted,
        block_class,
        required_only=required_only_slots,
        slot_overrides=block_overrides.snippet_slots,
        content_override=block_overrides.content_snippet,
        defaults_only=defaults_only_slots,
        slot_factory=slot_factory,
    )
    code_html = highlight_code(code)

    slot_params = {}
    if is_slotted:
        assert block_class is not None
        for slot_name, slot in block_class.get_slots().items():
            override_key = f"{SLOT_PARAM_PREFIX}{slot_name}"
            if override_key in block_overrides.spec_slots:
                val = block_overrides.spec_slots[override_key]
                if val is not None and val != "":
                    slot_params[override_key] = val
            elif defaults_only_slots:
                if slot.required or slot.default:
                    slot_params[override_key] = _resolve_slot_placeholder(
                        slot_name=slot_name,
                        slot=slot,
                        slot_factory=slot_factory,
                    )
            elif not required_only_slots or slot.required:
                slot_params[override_key] = _resolve_slot_placeholder(
                    slot_name=slot_name,
                    slot=slot,
                    slot_factory=slot_factory,
                )
    elif is_block and not is_slotted and block_overrides.content_value is not None:
        slot_params["content"] = block_overrides.content_value

    spec = CanvasSpec(
        component_name=canvas_name,
        params={**kw_vals, **slot_params},
        positional_args=tuple(pos_vals),
        resolved=True,
    )
    return code, code_html, spec


def generate_usage_examples(
    *,
    component_class: type[BaseComponent],
    canvas_component_name: str | None = None,
    tag_name: str | None = None,
) -> list[UsageExample]:
    """Generate ordered documentation usage examples for a component."""
    component_name = (
        tag_name or get_meta_name(component_class) or derive_name(component_class)
    )
    canvas_name = canvas_component_name or component_name

    try:
        info = component_registry.get_info(component_class)
        config: GalleryConfig | None = info.gallery_config
    except ComponentDoesNotExist:
        config = None

    if config is not None:
        for variant in config.variants:
            merged = canvas_service.merge_variant_params(
                component_class=component_class, config=config, variant=variant
            )
            validate_explicit_variant(
                component_class=component_class,
                variant=variant,
                merged_kwargs=merged,
                config=config,
            )

    examples: list[UsageExample] = []
    handled_names: set[str] = set()
    doc_variants = (
        config.get_doc_variants()
        if config is not None
        else list(config_service.get_doc_variants())
    )

    for doc_variant in doc_variants:
        handled_names.add(doc_variant.name)
        explicit_variant = (
            config.get_variant(doc_variant.name) if config is not None else None
        )
        if explicit_variant is not None:
            if not explicit_variant.is_shown_in_docs(doc_variants=doc_variants):
                continue
            code, code_html, spec = _build_example_signature(
                component_class=component_class,
                component_name=component_name,
                canvas_name=canvas_name,
                config=config,
                variant=explicit_variant,
                doc_variant=doc_variant,
            )
            if getattr(explicit_variant, "_explicit_label", None) is not None:
                example_label = str(explicit_variant.label)
            elif (
                doc_variant.strategy == DocVariantStrategy.CUSTOM
                and doc_variant.label == doc_variant.name.replace("_", " ").capitalize()
            ):
                example_label = explicit_variant.label or doc_variant.label
            else:
                example_label = doc_variant.label
            examples.append(
                UsageExample(
                    name=doc_variant.name,
                    label=example_label,
                    description=explicit_variant.description,
                    code=code,
                    code_html=code_html,
                    spec=spec,
                    canvas_id=doc_variant.key,
                )
            )
        else:
            if not doc_variant.show_in_docs:
                continue
            code, code_html, spec = _build_example_signature(
                component_class=component_class,
                component_name=component_name,
                canvas_name=canvas_name,
                config=config,
                variant=None,
                doc_variant=doc_variant,
            )
            if any(ex.code == code for ex in examples):
                continue
            examples.append(
                UsageExample(
                    name=doc_variant.name,
                    label=doc_variant.label,
                    description=None,
                    code=code,
                    code_html=code_html,
                    spec=spec,
                    canvas_id=doc_variant.key,
                )
            )

    if config is not None:
        for variant in config.variants:
            if variant.name in handled_names:
                continue
            if not variant.is_shown_in_docs(doc_variants=doc_variants):
                continue
            code, code_html, spec = _build_example_signature(
                component_class=component_class,
                component_name=component_name,
                canvas_name=canvas_name,
                config=config,
                variant=variant,
                doc_variant=None,
            )
            examples.append(
                UsageExample(
                    name=variant.name,
                    label=variant.label or variant.name.title(),
                    description=variant.description,
                    code=code,
                    code_html=code_html,
                    spec=spec,
                    canvas_id=variant.name,
                )
            )

    return examples


def generate_tag_signature(
    component_class: type[BaseComponent],
    canvas_component_name: str | None = None,
    tag_name: str | None = None,
) -> TagSignature:
    """Generate minimal and maximal usage signatures for a component."""
    component_name = (
        tag_name or get_meta_name(component_class) or derive_name(component_class)
    )
    canvas_name = canvas_component_name or component_name

    try:
        info = component_registry.get_info(component_class)
        config: GalleryConfig | None = info.gallery_config
    except ComponentDoesNotExist:
        config = None

    doc_variants = (
        config.get_doc_variants()
        if config is not None
        else list(config_service.get_doc_variants())
    )
    doc_by_key = {dv.key: dv for dv in doc_variants}
    min_doc = doc_by_key.get("minimal") or DocVariantConfig(
        key="minimal",
        name="basic",
        label="Minimal example",
        strategy=DocVariantStrategy.MINIMAL,
    )
    max_doc = doc_by_key.get("maximal") or DocVariantConfig(
        key="maximal",
        name="maximal",
        label="All parameters",
        strategy=DocVariantStrategy.MAXIMAL,
    )

    min_variant = config.get_variant(min_doc.name) if config is not None else None
    max_variant = config.get_variant(max_doc.name) if config is not None else None

    minimal, minimal_html, minimal_spec = _build_example_signature(
        component_class=component_class,
        component_name=component_name,
        canvas_name=canvas_name,
        config=config,
        variant=min_variant,
        doc_variant=min_doc,
    )
    maximal, maximal_html, maximal_spec = _build_example_signature(
        component_class=component_class,
        component_name=component_name,
        canvas_name=canvas_name,
        config=config,
        variant=max_variant,
        doc_variant=max_doc,
    )

    return TagSignature(
        minimal=minimal,
        maximal=maximal,
        minimal_html=minimal_html,
        maximal_html=maximal_html,
        minimal_spec=minimal_spec,
        maximal_spec=maximal_spec,
    )
