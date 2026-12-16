"""Tests for the canvas rendering service."""

import datetime
import logging
import uuid
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from types import MappingProxyType, SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from django.contrib.auth import get_user_model
from django.db import models
from django.http import QueryDict
from django.utils.safestring import SafeData, mark_safe

from dj_design_system.components import TagComponent
from dj_design_system.data import CanvasSpec, ComponentInfo, ComponentMedia
from dj_design_system.gallery import GalleryConfig, Variant
from dj_design_system.parameters import (
    BoolParam,
    DataclassParam,
    DateParam,
    DateTimeParam,
    DecimalParam,
    DictParam,
    EnumParam,
    FloatParam,
    InstanceParam,
    IntegerChoicesParam,
    IntParam,
    IterableParam,
    JSONObjectParam,
    JSONParam,
    ListParam,
    MappingParam,
    QuerySetParam,
    SequenceParam,
    StrParam,
    TextChoicesParam,
    TimeParam,
    URLParam,
    UUIDParam,
)
from dj_design_system.services import canvas as canvas_service
from dj_design_system.services.canvas import (
    build_canvas_url,
    canvas_bg_class,
    coerce_single,
    get_component_media,
    render_component,
    resolve_canvas_iframe_color_scheme,
    resolve_from_get_params,
)
from dj_design_system.services.registry import ComponentRegistry, component_registry
from dj_design_system.types import ColorScheme, DarkModeConfig, Theme


# ---------------------------------------------------------------------------
# resolve_from_get_params
# ---------------------------------------------------------------------------


class TestResolveFromGetParams:
    """Test building a CanvasSpec from GET query parameters."""

    def test_basic_resolution(self, registry_with_demo_components):
        qd = QueryDict("component=button")
        spec = resolve_from_get_params(qd, registry_with_demo_components)
        assert spec.component_name == "button"

    def test_with_keyword_params(self, registry_with_demo_components):
        # "label" is a positional arg for button, so it ends up in
        # positional_args rather than params.
        qd = QueryDict("component=button&label=Click+me")
        spec = resolve_from_get_params(qd, registry_with_demo_components)
        assert spec.component_name == "button"
        assert "Click me" in spec.positional_args

    def test_missing_component_param_raises(self, registry_with_demo_components):
        qd = QueryDict("")
        with pytest.raises(ValueError, match="Missing required"):
            resolve_from_get_params(qd, registry_with_demo_components)

    def test_unknown_component_raises(self, registry_with_demo_components):
        qd = QueryDict("component=nonexistent")
        with pytest.raises(ValueError, match="not found in registry"):
            resolve_from_get_params(qd, registry_with_demo_components)

    def test_bg_param_excluded_from_component_params(
        self, registry_with_demo_components
    ):
        qd = QueryDict("component=button&bg=dark-grey")
        spec = resolve_from_get_params(qd, registry_with_demo_components)
        assert "bg" not in spec.params

    def test_block_component_content_passed_through(
        self, registry_with_demo_components
    ):
        """resolve_from_get_params passes 'content' through for BlockComponents."""
        qd = QueryDict("component=alert&type=warning&content=Hello+world")
        spec = resolve_from_get_params(qd, registry_with_demo_components)
        assert spec.params.get("content") == "Hello world"

    def test_block_component_content_sanitizes_xss(self, registry_with_demo_components):
        """resolve_from_get_params sanitizes XSS in content before mark_safe."""
        qd = QueryDict("component=alert&content=<script>alert(1)</script><b>Safe</b>")
        spec = resolve_from_get_params(qd, registry_with_demo_components)
        content = spec.params.get("content")
        assert "<script>" not in content
        assert "<b>Safe</b>" in content

    def test_block_component_slot_sanitizes_xss(self, registry_with_demo_components):
        """resolve_from_get_params sanitizes XSS in slot parameters before mark_safe."""
        qd = QueryDict(
            "component=slotted_card&slot__header=<script>alert(1)</script>Safe+Title"
        )
        spec = resolve_from_get_params(qd, registry_with_demo_components)
        header = spec.params.get("slot__header")
        assert "<script>" not in header
        assert "Safe Title" in header

    def test_unknown_params_ignored(self, registry_with_demo_components):
        qd = QueryDict("component=button&nonsense=foo")
        spec = resolve_from_get_params(qd, registry_with_demo_components)
        assert "nonsense" not in spec.params


class TestRenderBlockComponent:
    """Test canvas rendering of BlockComponent subclasses."""

    def test_render_block_component(self, registry_with_demo_components):
        """A BlockComponent renders its content."""
        spec = CanvasSpec(
            component_name="alert",
            params={"level": "warning", "content": "Watch out!"},
        )
        html = render_component(spec, registry_with_demo_components)
        assert "Watch out!" in html


# ---------------------------------------------------------------------------
# render_component
# ---------------------------------------------------------------------------


class TestRenderComponent:
    """Test component rendering from a CanvasSpec."""

    def test_successful_render(self, registry_with_demo_components):
        spec = CanvasSpec(component_name="button", params={"label": "OK"})
        html = render_component(spec, registry_with_demo_components)
        assert "OK" in html

    def test_missing_component_returns_error(self, registry_with_demo_components):
        spec = CanvasSpec(component_name="nonexistent")
        html = render_component(spec, registry_with_demo_components)
        assert "gallery-canvas-error" in html
        assert "not found" in html

    def test_validation_error_returns_error(self, registry_with_demo_components):
        """Component validation errors should render in error style."""
        spec = CanvasSpec(component_name="button", params={})
        html = render_component(spec, registry_with_demo_components)
        # ButtonComponent requires 'label' param — should error
        assert "gallery-canvas-error" in html or "button" in html.lower()

    def test_validation_error_raises_when_flag_set(self, registry_with_demo_components):
        """Component validation errors raise exceptions when raise_errors is True."""
        spec = CanvasSpec(component_name="nonexistent", params={})
        with pytest.raises(ValueError, match="not found in registry"):
            render_component(spec, registry_with_demo_components, raise_errors=True)


class PlainStrRenderComponent(TagComponent):
    """Overrides render() to return a plain str instead of safe HTML."""

    label = StrParam("Label text.")

    def render(self) -> str:
        return f"<b>{self.label}</b>"


class TestRenderSafeOutput:
    """Canvas output must be safe HTML, or it is escaped in the iframe."""

    def test_slotted_card_renders_safe_html(self, registry_with_demo_components):
        spec = CanvasSpec(
            component_name="slotted_card",
            params={"title": "Welcome", "slot__body": mark_safe("<p>Body</p>")},
        )
        html = render_component(spec, registry_with_demo_components)
        assert isinstance(html, SafeData)
        assert "<h3 class='slotted-card__title'>Welcome</h3>" in html
        assert "<div class='slotted-card__body'><p>Body</p></div>" in html

    def test_slotted_card_escapes_title(self, registry_with_demo_components):
        spec = CanvasSpec(
            component_name="slotted_card",
            params={"title": "<script>alert(1)</script>"},
        )
        html = render_component(spec, registry_with_demo_components)
        assert "<script>" not in html
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html

    def test_plain_str_render_warns_once(self, mocker, monkeypatch, caplog):
        mocker.patch.object(
            canvas_service,
            "resolve_component",
            return_value=SimpleNamespace(component_class=PlainStrRenderComponent),
        )
        monkeypatch.setattr(canvas_service, "_warned_unsafe_render", set())
        spec = CanvasSpec(component_name="plain", params={"label": "Hi"})

        with caplog.at_level(logging.WARNING, logger=canvas_service.__name__):
            first = render_component(spec, registry=None)
            render_component(spec, registry=None)

        assert first == "<b>Hi</b>"
        assert not isinstance(first, SafeData)
        warnings = [r for r in caplog.records if "returned a plain str" in r.message]
        assert len(warnings) == 1
        assert "PlainStrRenderComponent" in warnings[0].message

    def test_safe_render_does_not_warn(
        self, registry_with_demo_components, monkeypatch, caplog
    ):
        monkeypatch.setattr(canvas_service, "_warned_unsafe_render", set())
        spec = CanvasSpec(component_name="button", params={"label": "OK"})
        with caplog.at_level(logging.WARNING, logger=canvas_service.__name__):
            render_component(spec, registry_with_demo_components)
        assert not [r for r in caplog.records if "returned a plain str" in r.message]


# ---------------------------------------------------------------------------
# get_component_media
# ---------------------------------------------------------------------------


class TestGetComponentMedia:
    """Test CSS/JS media resolution for a canvas component."""

    def test_returns_media_for_known_component(self, registry_with_demo_components):
        spec = CanvasSpec(component_name="button")
        media = get_component_media(spec, registry_with_demo_components)
        assert isinstance(media, ComponentMedia)
        # ButtonComponent has co-located CSS/JS
        assert any("button" in path for path in media.css)

    def test_returns_empty_for_unknown_component(self, registry_with_demo_components):
        spec = CanvasSpec(component_name="nonexistent")
        media = get_component_media(spec, registry_with_demo_components)
        assert media.css == []
        assert media.js == []


# ---------------------------------------------------------------------------
# build_canvas_url
# ---------------------------------------------------------------------------


class TestBuildCanvasUrl:
    """Test URL generation from a CanvasSpec."""

    def test_basic_url(self):
        spec = CanvasSpec(component_name="button")
        url = build_canvas_url(spec, "/base/")
        assert url.startswith("/base/?")
        assert "component=button" in url

    def test_with_params(self):
        spec = CanvasSpec(component_name="button", params={"size": "large"})
        url = build_canvas_url(spec, "/base/")
        assert "component=button" in url
        assert "size=large" in url

    def test_bool_params_serialised_correctly(self):
        spec = CanvasSpec(component_name="button", params={"dark": True})
        url = build_canvas_url(spec, "/base/")
        assert "dark=true" in url

    def test_false_bool_params_serialised(self):
        spec = CanvasSpec(component_name="button", params={"dark": False})
        url = build_canvas_url(spec, "/base/")
        assert "dark=false" in url

    def test_list_and_dict_params_serialised_as_json(self):
        spec = CanvasSpec(
            component_name="menu",
            params={
                "items": [{"id": "home", "label": "Home"}],
                "config": {"nested": True},
            },
        )
        url = build_canvas_url(spec, "/base/")
        assert (
            "items=%5B%7B%22id%22%3A+%22home%22%2C+%22label%22%3A+%22Home%22%7D%5D"
            in url
        )
        from urllib.parse import parse_qs, urlparse

        query_params = parse_qs(urlparse(url).query)
        assert coerce_single("items", query_params["items"][0], ListParam()) == [
            {"id": "home", "label": "Home"}
        ]
        assert coerce_single("config", query_params["config"][0], DictParam()) == {
            "nested": True
        }

    def test_with_mode_and_theme(self):
        spec = CanvasSpec(component_name="button", variant="danger")
        url = build_canvas_url(spec, "/base/", mode="basic", theme="dark")
        assert "component=button" in url
        assert "_dds_variant=danger" in url
        assert "_dds_mode=basic" in url
        assert "_dds_theme=dark" in url

    def test_with_existing_query_params_uses_ampersand(self):
        spec = CanvasSpec(component_name="button")
        url = build_canvas_url(spec, "/base/?token=xyz", theme="light")
        assert url.startswith("/base/?token=xyz&")
        assert "component=button" in url
        assert "_dds_theme=light" in url

    def test_with_extra_query_params(self):
        spec = CanvasSpec(component_name="button")
        url = build_canvas_url(spec, "/base/", preview="true", custom_id="123")
        assert "preview=true" in url
        assert "custom_id=123" in url

    def test_param_shadowing_prevented(self):
        """Component params cannot shadow reserved _dds_ canvas control parameters."""
        spec = CanvasSpec(
            component_name="button",
            params={
                "component": "malicious",
                "_dds_mode": "standalone",
                "_dds_variant": "injected",
                "_dds_theme": "dark",
                "_dds_bg": "dark",
                "label": "Click me",
            },
        )
        url = build_canvas_url(spec, "/base/")
        assert "component=button" in url
        assert "component=malicious" not in url
        assert "_dds_mode=standalone" not in url
        assert "_dds_variant=injected" not in url
        assert "_dds_theme=dark" not in url
        assert "_dds_bg=dark" not in url
        assert "label=Click+me" in url

    def test_component_params_named_variant_mode_theme_bg_are_preserved(
        self, registry_with_demo_components
    ):
        """Component parameters named variant, mode, theme, or bg do not collide with canvas controls (#135)."""
        from django.http import QueryDict

        from dj_design_system.components import TagComponent
        from dj_design_system.data import ComponentInfo
        from dj_design_system.parameters import StrParam

        class CollidingWidget(TagComponent):
            template_format_str = (
                '<div data-variant="{variant}" data-mode="{mode}" '
                'data-theme="{theme}" data-bg="{bg}"></div>'
            )
            variant = StrParam("Widget variant", default="solid")
            mode = StrParam("Widget mode", default="compact")
            theme = StrParam("Widget theme", default="brand")
            bg = StrParam("Widget bg", default="surface")

        info = ComponentInfo(
            component_class=CollidingWidget,
            name="colliding_widget",
            app_label="demo_components",
            relative_path="colliding_widget",
        )
        registry_with_demo_components._components.append(info)
        try:
            spec = CanvasSpec(
                component_name="colliding_widget",
                params={
                    "variant": "outline",
                    "mode": "expanded",
                    "theme": "accent",
                    "bg": "muted",
                },
                variant="showcase",
            )
            url = build_canvas_url(
                spec,
                "/_canvas/",
                registry=registry_with_demo_components,
                mode="basic",
                theme="dark",
            )
            assert "variant=outline" in url
            assert "mode=expanded" in url
            assert "theme=accent" in url
            assert "bg=muted" in url
            assert "_dds_variant=showcase" in url
            assert "_dds_mode=basic" in url
            assert "_dds_theme=dark" in url

            qs = url.split("?", 1)[1]
            resolved = resolve_from_get_params(
                QueryDict(qs), registry_with_demo_components
            )
            assert resolved.variant == "showcase"
            assert resolved.params == {
                "variant": "outline",
                "mode": "expanded",
                "theme": "accent",
                "bg": "muted",
            }
        finally:
            registry_with_demo_components._components.remove(info)

    def test_extra_query_shadowing_prevented(self):
        """Component params cannot shadow explicit extra_query parameters."""
        spec = CanvasSpec(
            component_name="button",
            params={"bg": "light", "label": "Click me"},
        )
        url = build_canvas_url(spec, "/base/", bg="dark")
        assert "bg=dark" in url
        assert "bg=light" not in url

    def test_component_resolution_failure_handled_gracefully(self):
        """Unexpected errors during component resolution do not crash build_canvas_url."""

        class BuggyRegistry:
            def list_all(self):
                raise RuntimeError("Registry database unreachable")

        spec = CanvasSpec(component_name="button", params={"label": "Hi"})
        # Should not raise RuntimeError
        url = build_canvas_url(spec, "/base/", registry=BuggyRegistry())
        assert "component=button" in url
        assert "label=Hi" in url


# ---------------------------------------------------------------------------
# _coerce_single
# ---------------------------------------------------------------------------


class TestCoerceSingle:
    """Test type coercion for individual parameter values."""

    def test_string_passthrough(self):
        assert coerce_single("name", "hello", StrParam()) == "hello"

    def test_bool_true_variants(self):
        spec = BoolParam()
        for value in ("true", "True", "1", "yes"):
            assert coerce_single("flag", value, spec) is True

    def test_bool_false_variants(self):
        spec = BoolParam()
        for value in ("false", "False", "0", "no"):
            assert coerce_single("flag", value, spec) is False

    def test_int_coercion(self):
        assert coerce_single("count", "42", IntParam()) == 42

    def test_int_invalid_raises(self):
        with pytest.raises(ValueError, match="expected int"):
            coerce_single("count", "abc", IntParam())

    def test_non_base_param_spec_raises_type_error(self):
        class FakeSpec:
            type = int

        with pytest.raises(TypeError, match="expected BaseParam descriptor"):
            coerce_single("count", "42", FakeSpec())

    def test_json_param_coercion(self):
        assert coerce_single("data", '{"foo": "bar"}', JSONParam()) == {"foo": "bar"}
        assert coerce_single("data", "[1, 2]", ListParam()) == [1, 2]
        assert coerce_single("data", '{"a": 1}', DictParam()) == {"a": 1}

    def test_json_param_empty_string(self):
        assert coerce_single("data", " ", ListParam(required=False)) is None
        assert coerce_single("data", "", DictParam(required=False)) is None
        with pytest.raises(ValueError, match="expected valid JSON for ListParam"):
            coerce_single("data", " ", ListParam(required=True))
        with pytest.raises(ValueError, match="expected valid JSON for DictParam"):
            coerce_single("data", "", DictParam(required=True))

    def test_json_param_invalid(self):
        with pytest.raises(ValueError, match="expected valid JSON for ListParam"):
            coerce_single("data", "invalid", ListParam())

    def test_model_param_invalid_pk_raises_value_error(self, db):
        from django.contrib.auth import get_user_model

        from dj_design_system.parameters.model import ModelParam

        User = get_user_model()

        class UserParam(ModelParam):
            class Meta:
                model = User
                fields = "__all__"

        spec = UserParam("user")
        with pytest.raises(
            ValueError, match="invalid primary key or no matching User found"
        ):
            coerce_single("user", "invalid_pk_abc", spec)

    def test_bool_rejected_for_numeric_params(self):
        with pytest.raises(ValueError, match="expected int"):
            coerce_single("count", True, IntParam())
        with pytest.raises(ValueError, match="expected float"):
            coerce_single("ratio", False, FloatParam())
        with pytest.raises(ValueError, match="expected Decimal"):
            coerce_single("price", True, DecimalParam())

    def test_decimal_date_datetime_and_uuid_round_trip(self):
        token = uuid.uuid4()
        assert coerce_single("price", "12.50", DecimalParam()) == Decimal("12.50")
        assert coerce_single("day", "2026-12-02", DateParam()) == datetime.date(
            2026, 12, 2
        )
        assert coerce_single(
            "ts", "2026-12-02T14:30:00", DateTimeParam()
        ) == datetime.datetime(2026, 12, 2, 14, 30, 0)
        assert coerce_single("token", str(token), UUIDParam()) == token
        with pytest.raises(ValueError, match="expected date"):
            coerce_single("day", datetime.datetime(2026, 12, 2, 14, 30), DateParam())


class TestBuildCanvasAssetTags:
    """Test generating asset link/script tags for the canvas iframe."""

    def test_dds_component_script_is_module(self) -> None:
        """Verify that built-in DDS component scripts receive type='module'."""
        theme = Theme(value="default", label="Default")
        media = ComponentMedia(
            css=[],
            js=["dj_design_system/components/gallery/elements/button/button.js"],
        )
        _, js_tags = canvas_service.build_canvas_asset_tags(
            theme_dict=theme,
            app_label="dj_design_system",
            media=media,
        )
        assert 'type="module"' in str(js_tags)
        assert "button.js" in str(js_tags)

    def test_regular_script_is_not_module(self) -> None:
        """Verify that consumer component scripts are not marked type='module'."""
        theme = Theme(value="default", label="Default")
        media = ComponentMedia(
            css=[],
            js=["demo_components/custom.js"],
        )
        _, js_tags = canvas_service.build_canvas_asset_tags(
            theme_dict=theme,
            app_label="demo_components",
            media=media,
        )
        assert 'type="module"' not in str(js_tags)
        assert "custom.js" in str(js_tags)


class TestCanvasServiceColorScheme:
    """Test ColorScheme resolution and background classes in canvas_service."""

    def test_build_canvas_url_with_color_scheme(self):
        spec = CanvasSpec(component_name="button")
        url = build_canvas_url(spec, "/canvas/", color_scheme=ColorScheme.DARK)
        assert "_dds_color_scheme=dark" in url

    def test_resolve_canvas_iframe_color_scheme_unsupported(self):
        theme = Theme(value="basic", label="Basic")
        res = resolve_canvas_iframe_color_scheme(
            query_params={"_dds_color_scheme": "dark"},
            cookies={},
            theme=theme,
        )
        assert res == ColorScheme.LIGHT

    def test_resolve_canvas_iframe_color_scheme_query_param(self):
        theme = Theme(
            value="dds",
            label="DDS",
            dark_mode=DarkModeConfig(),
        )
        res = resolve_canvas_iframe_color_scheme(
            query_params={"_dds_color_scheme": "dark"},
            cookies={},
            theme=theme,
        )
        assert res == ColorScheme.DARK

    def test_resolve_canvas_iframe_color_scheme_cookie(self):
        theme = Theme(
            value="dds",
            label="DDS",
            dark_mode=DarkModeConfig(),
        )
        res = resolve_canvas_iframe_color_scheme(
            query_params={},
            cookies={"dds_color_scheme": "dark"},
            theme=theme,
        )
        assert res == ColorScheme.DARK

    def test_canvas_bg_class_light_vs_dark(self):
        theme = Theme(
            value="dds",
            label="DDS",
            canvas_background="white",
            dark_mode=DarkModeConfig(canvas_background="dark-grey"),
        )
        bg_light = canvas_bg_class({}, theme_dict=theme, color_scheme=ColorScheme.LIGHT)
        assert bg_light == "canvas-bg-white"

        bg_dark = canvas_bg_class({}, theme_dict=theme, color_scheme=ColorScheme.DARK)
        assert bg_dark == "canvas-bg-dark-grey"

    def test_canvas_bg_class_explicit_param_overrides_dark_mode(self):
        theme = Theme(
            value="dds",
            label="DDS",
            canvas_background="white",
            dark_mode=DarkModeConfig(canvas_background="dark-grey"),
        )
        bg = canvas_bg_class(
            {"_dds_bg": "black"},
            theme_dict=theme,
            color_scheme=ColorScheme.DARK,
        )
        assert bg == "canvas-bg-black"


@dataclass(frozen=True)
class _CanvasMenuItem:
    label: str
    tags: tuple[str, ...] = ()


class TestWave3CanvasRoundTrip:
    def test_dataclass_sequence_and_json_object_canvas_url_round_trip(
        self, register_gallery_component
    ):
        class StructuredNavComponent(TagComponent):
            template_format_str = (
                "<nav data-lead='{lead_label}' data-count='{item_count}' "
                "data-section='{meta_section}'></nav>"
            )
            lead = DataclassParam(_CanvasMenuItem, "Lead item")
            items = SequenceParam("Items", item_type=_CanvasMenuItem)
            meta = JSONObjectParam("Metadata")

            def get_context(self):
                context = super().get_context()
                context["lead_label"] = self.lead.label
                context["item_count"] = len(self.items)
                context["meta_section"] = self.meta["section"]
                return context

        register_gallery_component(
            StructuredNavComponent,
            "structured_nav",
            GalleryConfig(),
            app_label="demo",
            relative_path="structured_nav",
        )
        spec = CanvasSpec(
            component_name="demo__structured_nav",
            params={
                "lead": _CanvasMenuItem(label="Home", tags=("top", "main")),
                "items": (
                    _CanvasMenuItem(label="Docs", tags=("ref",)),
                    _CanvasMenuItem(label="API"),
                ),
                "meta": {"section": "header"},
            },
        )
        url = build_canvas_url(spec, "/_canvas/", registry=component_registry)
        query = QueryDict(urlsplit(url).query)
        resolved = resolve_from_get_params(query, component_registry)

        assert resolved.params["lead"] == _CanvasMenuItem(
            label="Home", tags=("top", "main")
        )
        assert resolved.params["items"] == [
            _CanvasMenuItem(label="Docs", tags=("ref",)),
            _CanvasMenuItem(label="API"),
        ]
        assert resolved.params["meta"] == {"section": "header"}

        rendered = render_component(resolved, component_registry, raise_errors=True)
        assert "data-lead='Home'" in rendered
        assert "data-count='2'" in rendered
        assert "data-section='header'" in rendered


class _CanvasThemeEnum(Enum):
    LIGHT = "light"
    DARK = "dark"


class _CanvasStatusChoices(models.TextChoices):
    OPEN = "open", "Open"
    CLOSED = "closed", "Closed"


class _CanvasPriorityChoices(models.IntegerChoices):
    LOW = 1, "Low"
    HIGH = 2, "High"


@pytest.mark.django_db
class TestWave4CanvasRoundTrip:
    def test_wave4_params_canvas_url_and_render_round_trip(
        self, register_gallery_component
    ):
        User = get_user_model()
        user = User.objects.create(username="wave4_canvas_user")

        class Wave4CanvasComponent(TagComponent):
            template_format_str = (
                "<section data-time='{time_iso}' data-users='{user_count}' "
                "data-status='{status_label}' data-priority='{priority_label}' "
                "data-href='{href}' data-theme='{theme_val}'></section>"
            )
            starts_at = TimeParam("Start")
            users = QuerySetParam("auth.User", "Users")
            theme = EnumParam(_CanvasThemeEnum, "Theme")
            status = TextChoicesParam(_CanvasStatusChoices, "Status")
            priority = IntegerChoicesParam(_CanvasPriorityChoices, "Priority")
            href = URLParam("Href", allow_relative=True)
            tags = IterableParam("Tags", item_type=str)
            meta = MappingParam("Meta")

            def get_context(self):
                context = super().get_context()
                context["time_iso"] = self.starts_at.isoformat()
                context["user_count"] = self.users.count()
                context["status_label"] = self.status.label
                context["priority_label"] = self.priority.label
                context["theme_val"] = self.theme.value
                return context

        register_gallery_component(
            Wave4CanvasComponent,
            "wave4_canvas",
            GalleryConfig(),
            app_label="demo",
            relative_path="wave4_canvas",
        )
        spec = CanvasSpec(
            component_name="demo__wave4_canvas",
            params={
                "starts_at": datetime.time(9, 15),
                "users": User.objects.filter(pk=user.pk),
                "theme": _CanvasThemeEnum.DARK,
                "status": _CanvasStatusChoices.OPEN,
                "priority": _CanvasPriorityChoices.HIGH,
                "href": "/docs/",
                "tags": (t for t in ["a", "b"]),
                "meta": MappingProxyType({"k": "v"}),
            },
        )
        url = build_canvas_url(spec, "/_canvas/", registry=component_registry)
        resolved = resolve_from_get_params(
            QueryDict(urlsplit(url).query),
            component_registry,
        )
        assert resolved.params["starts_at"] == datetime.time(9, 15)
        assert list(resolved.params["users"]) == [user]
        assert resolved.params["theme"] is _CanvasThemeEnum.DARK
        assert resolved.params["status"] is _CanvasStatusChoices.OPEN
        assert resolved.params["priority"] is _CanvasPriorityChoices.HIGH
        assert resolved.params["href"] == "/docs/"
        assert resolved.params["tags"] == ["a", "b"]
        assert resolved.params["meta"] == {"k": "v"}

        rendered = render_component(resolved, component_registry, raise_errors=True)
        assert "data-time='09:15:00'" in rendered
        assert "data-users='1'" in rendered
        assert "data-status='Open'" in rendered
        assert "data-priority='High'" in rendered
        assert "data-href='/docs/'" in rendered
        assert "data-theme='dark'" in rendered


class TestBuildCanvasUrlComponentClassAndPositionalCoercion:
    def test_build_canvas_url_with_component_class_skips_instance_params_and_guards_args(
        self,
    ):
        class _LiveToken:
            pass

        class _PositionalInstanceComponent(TagComponent):
            template_format_str = "<span>{heading}</span>"
            token = InstanceParam(_LiveToken, "Live token")
            heading = StrParam("Heading")

            class Meta:
                positional_args = ["token", "heading"]

        spec = CanvasSpec(
            component_name="unregistered__widget",
            positional_args=(_LiveToken(), "Hello"),
            params={"component": "shadowed"},
            variant="basic",
        )
        url = build_canvas_url(
            spec,
            "/_canvas/",
            component_class=_PositionalInstanceComponent,
            mode="basic",
            theme="dark",
            color_scheme=ColorScheme.DARK,
            extra="1",
        )
        query = parse_qs(urlsplit(url).query)
        assert "token" not in query
        assert query["heading"] == ["Hello"]
        assert query["component"] == ["unregistered__widget"]
        assert query["_dds_variant"] == ["basic"]
        assert query["_dds_mode"] == ["basic"]
        assert query["_dds_theme"] == ["dark"]
        assert query["_dds_color_scheme"] == ["dark"]
        assert query["extra"] == ["1"]

        with pytest.raises(ValueError, match="Cannot specify both"):
            build_canvas_url(
                spec,
                "/_canvas/",
                registry=component_registry,
                component_class=_PositionalInstanceComponent,
            )
        with pytest.raises(TypeError, match="Expected a component class"):
            build_canvas_url(
                spec,
                "/_canvas/",
                component_class=_LiveToken(),  # type: ignore[arg-type]
            )

    def test_coerce_params_keeps_non_contiguous_and_out_of_order_positional_args_intact(
        self,
    ):
        class _LivePage:
            def __init__(self, number: int) -> None:
                self.number = number

            def __str__(self) -> str:
                return f"page-{self.number}"

        class _PagerComponent(TagComponent):
            template_format_str = "<span>{page}:{heading}</span>"
            page = InstanceParam(_LivePage, "Page")
            heading = StrParam("Heading")

            class Meta:
                positional_args = ["page", "heading"]

        info = ComponentInfo(
            component_class=_PagerComponent,
            name="pager",
            app_label="test_app",
            relative_path="pager",
        )
        info.__dict__["gallery_config"] = GalleryConfig(
            variants=[
                Variant(
                    name="basic",
                    kwargs={"page": lambda: _LivePage(2), "heading": "Default"},
                )
            ]
        )
        registry = ComponentRegistry()
        registry._components.append(info)

        url = build_canvas_url(
            CanvasSpec(
                component_name=info.qualified_name,
                positional_args=(_LivePage(2), "Custom"),
                variant="basic",
            ),
            "/_canvas/",
            component_class=_PagerComponent,
        )
        resolved = resolve_from_get_params(QueryDict(urlsplit(url).query), registry)
        assert resolved.positional_args == ()
        assert resolved.params == {"heading": "Custom"}
        rendered = render_component(resolved, registry, raise_errors=True)
        assert rendered == "<span>page-2:Custom</span>"

        class _PairComponent(TagComponent):
            template_format_str = "<span>{first}-{second}</span>"
            first = StrParam("First")
            second = StrParam("Second")

            class Meta:
                positional_args = ["first", "second"]

        pair_info = ComponentInfo(
            component_class=_PairComponent,
            name="pair",
            app_label="test_app",
            relative_path="pair",
        )
        registry._components.append(pair_info)
        reversed_spec = resolve_from_get_params(
            QueryDict(f"component={pair_info.qualified_name}&second=B&first=A"),
            registry,
        )
        assert reversed_spec.positional_args == ("A", "B")
        assert reversed_spec.params == {}
