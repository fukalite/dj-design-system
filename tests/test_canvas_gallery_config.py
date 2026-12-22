"""Tests for Smart Hybrid canvas_template and callable parameter resolution in canvas services."""

from unittest.mock import Mock

import pytest
from django.http import QueryDict
from django.template import TemplateSyntaxError

from dj_design_system.components import TagComponent
from dj_design_system.data import CanvasSpec, ComponentInfo, GalleryParameter
from dj_design_system.gallery import GalleryConfig, Variant
from dj_design_system.parameters import StrParam
from dj_design_system.services.canvas import (
    VariantNotFoundError,
    _compile_canvas_template,
    build_canvas_url,
    render_component,
    resolve_from_get_params,
)
from dj_design_system.services.registry import ComponentRegistry


class DummyButton(TagComponent):
    template_format_str = '<button class="btn {theme}">{label}</button>'
    label = StrParam("Button label", default="Default")
    theme = StrParam("Button theme", default="primary")


def create_test_registry(config: GalleryConfig | None = None) -> ComponentRegistry:
    """Create a registry containing a DummyButton with the given GalleryConfig."""
    reg = ComponentRegistry()
    info = ComponentInfo(
        component_class=DummyButton,
        name="dummy_button",
        app_label="test_app",
        relative_path="",
    )
    if config is not None:
        info.__dict__["gallery_config"] = config
    reg._components.append(info)
    return reg


class TestCanvasSmartHybridTemplate:
    """Tests for Smart Hybrid canvas_template wrapping and raw rendering."""

    def test_wrapper_mode_replaces_component_placeholder(self):
        config = GalleryConfig(
            canvas_template='<div class="shell">{{ component }}</div>'
        )
        reg = create_test_registry(config)
        spec = CanvasSpec(
            component_name="dummy_button",
            params={"label": "Click me", "theme": "danger"},
        )

        output = render_component(spec, reg)
        assert '<div class="shell">' in output
        assert '<button class="btn danger">Click me</button>' in output
        assert "</div>" in output
        # Ensure component HTML is not escaped
        assert "&lt;button" not in output

    def test_wrapper_mode_with_extra_context(self):
        config = GalleryConfig(
            canvas_template='<div class="shell"><header>{{ header }}</header>{{ component }}</div>',
            extra_context={"header": "Section Title"},
        )
        reg = create_test_registry(config)
        spec = CanvasSpec(
            component_name="dummy_button",
            params={"label": "Go"},
        )

        output = render_component(spec, reg)
        assert "<header>Section Title</header>" in output
        assert '<button class="btn primary">Go</button>' in output

    def test_wrapper_mode_with_filter_placeholder(self):
        config = GalleryConfig(
            canvas_template='<div class="shell">{{ component|safe }}</div>',
        )
        reg = create_test_registry(config)
        spec = CanvasSpec(
            component_name="dummy_button",
            params={"label": "Filtered"},
        )

        output = render_component(spec, reg)
        assert '<div class="shell">' in output
        assert '<button class="btn primary">Filtered</button>' in output

    def test_raw_template_mode_when_placeholder_absent(self):
        config = GalleryConfig(
            canvas_template='<div class="banner"><span>Static Banner: {{ label }}</span></div>',
        )
        reg = create_test_registry(config)
        spec = CanvasSpec(
            component_name="dummy_button",
            params={"label": "Important Notice"},
        )

        output = render_component(spec, reg)
        assert (
            '<div class="banner"><span>Static Banner: Important Notice</span></div>'
            in output
        )
        # In raw mode without {{ component }}, the default component tag is not automatically rendered
        assert '<button class="btn' not in output

    def test_existing_load_design_components_with_flexible_whitespace(self):
        config = GalleryConfig(
            canvas_template='{%  load   design_components   %}<div class="custom">{{ component }}</div>',
        )
        reg = create_test_registry(config)
        spec = CanvasSpec(
            component_name="dummy_button",
            params={"label": "Hi"},
        )
        output = render_component(spec, reg)
        assert '<div class="custom">' in output
        assert '<button class="btn primary">Hi</button>' in output

    def test_variant_canvas_template_overrides_config_template(self):
        config = GalleryConfig(
            canvas_template='<div class="config-wrap">{{ component }}</div>',
            variants=[
                Variant(
                    name="custom",
                    canvas_template='<div class="variant-wrap">{{ component }}</div>',
                ),
            ],
        )
        reg = create_test_registry(config)
        spec = CanvasSpec(
            component_name="dummy_button",
            params={"label": "Test"},
            variant="custom",
        )

        output = render_component(spec, reg)
        assert '<div class="variant-wrap">' in output
        assert '<div class="config-wrap">' not in output
        assert '<button class="btn primary">Test</button>' in output

    def test_variant_extra_context_merges_with_config(self):
        config = GalleryConfig(
            canvas_template='<div class="wrap">{{ prefix }} {{ suffix }}: {{ component }}</div>',
            extra_context={"prefix": "Hello", "suffix": "World"},
            variants=[
                Variant(
                    name="custom",
                    extra_context={"suffix": "Universe"},
                ),
            ],
        )
        reg = create_test_registry(config)
        spec = CanvasSpec(
            component_name="dummy_button",
            params={"label": "Test"},
            variant="custom",
        )

        output = render_component(spec, reg)
        assert "Hello Universe:" in output

    def test_no_canvas_template_renders_normally(self):
        config = GalleryConfig()
        reg = create_test_registry(config)
        spec = CanvasSpec(
            component_name="dummy_button",
            params={"label": "Plain Button"},
        )

        output = render_component(spec, reg)
        assert output == '<button class="btn primary">Plain Button</button>'


class TestCanvasCallableResolution:
    """Tests for resolving callable parameters and extra_context at render time."""

    def test_param_defaults_callable_evaluated(self):
        call_count = 0

        def get_dynamic_label():
            nonlocal call_count
            call_count += 1
            return f"Dynamic #{call_count}"

        config = GalleryConfig(
            param_defaults={"label": get_dynamic_label},
        )
        reg = create_test_registry(config)
        # Omit label so param_defaults is used
        spec = CanvasSpec(component_name="dummy_button", params={})

        output1 = render_component(spec, reg)
        assert "Dynamic #1" in output1

        output2 = render_component(spec, reg)
        assert "Dynamic #2" in output2

    def test_spec_params_callable_not_invoked(self):
        label_factory = Mock(return_value="Computed from Param")
        config = GalleryConfig()
        reg = create_test_registry(config)
        spec = CanvasSpec(
            component_name="dummy_button",
            params={"label": label_factory},
        )

        with pytest.raises(TypeError):
            render_component(spec=spec, registry=reg, raise_errors=True)
        assert label_factory.call_count == 0

    def test_variant_kwargs_callable_evaluated(self):
        config = GalleryConfig(
            variants=[
                Variant(
                    name="dyn",
                    kwargs={"label": lambda: "From Variant Callable"},
                ),
            ],
        )
        reg = create_test_registry(config)
        spec = CanvasSpec(
            component_name="dummy_button",
            params={},
            variant="dyn",
        )

        output = render_component(spec, reg)
        assert "From Variant Callable" in output

    def test_gallery_parameter_callable_evaluated(self):
        config = GalleryConfig(
            param_defaults={
                "label": GalleryParameter(value=lambda: "From GalleryParameter"),
            },
        )
        reg = create_test_registry(config)
        spec = CanvasSpec(
            component_name="dummy_button",
            params={},
        )

        output = render_component(spec=spec, registry=reg)
        assert "From GalleryParameter" in output

    def test_extra_context_callable_evaluated(self):
        config = GalleryConfig(
            canvas_template='<div class="shell"><span>{{ now }}</span>{{ component }}</div>',
            extra_context={"now": lambda: "2026-09-27"},
        )
        reg = create_test_registry(config)
        spec = CanvasSpec(component_name="dummy_button", params={"label": "Hi"})

        output = render_component(spec, reg)
        assert "<span>2026-09-27</span>" in output

    def test_canvas_template_error_handling(self):
        config = GalleryConfig(
            canvas_template="<div>{% invalid_tag %}</div>",
        )
        reg = create_test_registry(config)
        spec = CanvasSpec(component_name="dummy_button", params={})

        with pytest.raises(TemplateSyntaxError):
            render_component(spec, reg, raise_errors=True)

        error_html = render_component(spec, reg, raise_errors=False)
        assert 'class="gallery-canvas-error"' in error_html

    def test_canvas_template_compilation_cached(self):
        config = GalleryConfig(
            canvas_template='<div class="cached-shell">{{ component }}</div>',
        )
        reg = create_test_registry(config)
        spec = CanvasSpec(component_name="dummy_button", params={"label": "A"})

        _compile_canvas_template.cache_clear()
        initial_hits = _compile_canvas_template.cache_info().hits

        # First render: cache miss
        render_component(spec, reg)
        # Second render: cache hit
        render_component(spec, reg)

        assert _compile_canvas_template.cache_info().hits > initial_hits


class TestCanvasVariantIntegration:
    """Tests for variant handling in resolve_from_get_params, build_canvas_url, and render_component."""

    def test_resolve_from_get_params_extracts_variant(self):
        reg = create_test_registry()
        qd = QueryDict("component=dummy_button&variant=danger&label=Delete")
        spec = resolve_from_get_params(qd, reg)

        assert spec.component_name == "dummy_button"
        assert spec.variant == "danger"
        assert spec.params.get("label") == "Delete"
        assert "variant" not in spec.params

    def test_build_canvas_url_includes_variant(self):
        spec = CanvasSpec(
            component_name="dummy_button",
            params={"label": "Click"},
            variant="secondary",
        )
        url = build_canvas_url(spec, "/canvas/")
        assert "component=dummy_button" in url
        assert "_dds_variant=secondary" in url
        assert "label=Click" in url

    def test_unknown_variant_raises_when_requested(self):
        config = GalleryConfig(
            variants=[Variant(name="primary")],
        )
        reg = create_test_registry(config)
        spec = CanvasSpec(
            component_name="dummy_button",
            variant="nonexistent",
        )

        with pytest.raises(
            VariantNotFoundError, match="Variant 'nonexistent' not found"
        ):
            render_component(spec, reg, raise_errors=True)

        error_html = render_component(spec, reg, raise_errors=False)
        assert "gallery-canvas-error" in error_html
        assert (
            "Variant &#x27;nonexistent&#x27; not found" in error_html
            or "Variant 'nonexistent' not found" in error_html
        )

    def test_variant_positional_args_used_when_not_in_spec(self):
        class ButtonWithPositional(TagComponent):
            template_format_str = '<button class="{theme}">{label}</button>'
            label = StrParam("Label")
            theme = StrParam("Theme", default="btn")

            @classmethod
            def get_positional_args(cls) -> list[str]:
                return ["label"]

        reg = ComponentRegistry()
        cfg = GalleryConfig(
            variants=[
                Variant(name="warn", positional_args=("Caution",)),
            ]
        )
        info = ComponentInfo(
            component_class=ButtonWithPositional,
            name="button_pos",
            app_label="test_app",
            relative_path="",
        )
        info.__dict__["gallery_config"] = cfg
        reg._components.append(info)

        spec = CanvasSpec(component_name="button_pos", variant="warn")
        output = render_component(spec, reg)
        assert '<button class="btn">Caution</button>' in output

    def test_raw_canvas_template_seeds_declared_param_defaults(self):
        """_render_with_canvas_template seeds declared *Param.default values in Raw Template Mode (#164)."""

        class ChoiceCard(TagComponent):
            template_format_str = '<div class="card card--{variant}">{title}</div>'
            title = StrParam("Title", default="Card Title")
            variant = StrParam(
                "Variant",
                default="default",
                choices=["default", "outlined", "elevated"],
            )
            badge = StrParam("Optional badge", required=False)

        from dj_design_system.services.registry import component_registry

        cfg = GalleryConfig(
            param_defaults={"title": "Configured Title"},
            canvas_template="{% choice_card title=title variant=variant badge=badge %}",
        )
        info = ComponentInfo(
            component_class=ChoiceCard,
            name="choice_card",
            app_label="test_app",
            relative_path="",
        )
        info.__dict__["gallery_config"] = cfg
        component_registry._components.append(info)
        from dj_design_system.templatetags.design_components import register

        component_registry.register_templatetags(register)
        try:
            spec = CanvasSpec(component_name="choice_card")
            output = render_component(spec, component_registry, raise_errors=True)
            assert '<div class="card card--default">Configured Title</div>' in output
        finally:
            component_registry._components.remove(info)

    def test_sidecar_trusted_html_and_nested_tags_in_slots_and_content(
        self, registry_with_demo_components
    ):
        """Trusted side-car HTML and nested component tags in slot__* / content render unescaped and execute tags (#136, #162)."""
        info = registry_with_demo_components.get_by_name("slotted_card")
        orig_config = info.__dict__.get("gallery_config")
        cfg = GalleryConfig(
            param_defaults={
                "title": "Card",
                "slot__body": '<tr class="row" style="color: red"><td>Cell</td></tr>',
                "slot__footer": '{% button label="Subscribe" %}',
            },
            variants=[
                Variant(
                    name="basic",
                    kwargs={
                        "slot__body": '<tr class="row" style="color: red"><td>Cell</td></tr>',
                    },
                ),
            ],
        )
        info.__dict__["gallery_config"] = cfg
        try:
            # 1. Server-side variant render
            spec = CanvasSpec(component_name="slotted_card", variant="basic")
            html = render_component(
                spec, registry_with_demo_components, raise_errors=True
            )
            assert '<tr class="row" style="color: red"><td>Cell</td></tr>' in html
            assert "<button" in html
            assert "Subscribe" in html

            # 2. Round-trip through build_canvas_url + resolve_from_get_params preserves trusted side-car HTML
            from urllib.parse import urlparse

            url = build_canvas_url(
                CanvasSpec(
                    component_name="slotted_card",
                    params={
                        "title": "Card",
                        "slot__body": '<tr class="row" style="color: red"><td>Cell</td></tr>',
                        "slot__footer": '{% button label="Subscribe" %}',
                    },
                ),
                "/canvas/",
                registry=registry_with_demo_components,
            )
            qd = QueryDict(urlparse(url).query)
            resolved_spec = resolve_from_get_params(qd, registry_with_demo_components)
            roundtrip_html = render_component(
                resolved_spec, registry_with_demo_components, raise_errors=True
            )
            assert (
                '<tr class="row" style="color: red"><td>Cell</td></tr>'
                in roundtrip_html
            )
            assert "<button" in roundtrip_html
            assert "Subscribe" in roundtrip_html

            # 3. Untrusted query string input is still sanitised by nh3 and never compiled as a template
            untrusted_qd = QueryDict(
                'component=slotted_card&title=Card&slot__body=<script>alert(1)</script><tr class="x"><td>Drop</td></tr>&slot__footer={% button label="Hacked" %}'
            )
            untrusted_spec = resolve_from_get_params(
                untrusted_qd, registry_with_demo_components
            )
            untrusted_html = render_component(
                untrusted_spec, registry_with_demo_components, raise_errors=True
            )
            assert "<script>" not in untrusted_html
            assert '<tr class="x">' not in untrusted_html
            assert '<button class="btn' not in untrusted_html
        finally:
            if orig_config is not None:
                info.__dict__["gallery_config"] = orig_config
            else:
                info.__dict__.pop("gallery_config", None)
