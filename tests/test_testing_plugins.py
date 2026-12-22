import datetime
import warnings
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from django.http import QueryDict

from dj_design_system import components, data, gallery, parameters
from dj_design_system.exceptions import RemovedInDjDS10Warning
from dj_design_system.services import canvas as canvas_service
from dj_design_system.services.registry import ComponentRegistry
from dj_design_system.testing.plugins import (
    AccessibilityPlugin,
    HTMLValidationPlugin,
    StrictHTMLParser,
    VisualRegressionPlugin,
)
from dj_design_system.testing.visual import ImageComparison


class _SampleAssessmentComponent(components.TagComponent):
    title = parameters.StrParam("Title", default="Default")
    is_active = parameters.BoolParam("Active", required=False)
    count = parameters.IntParam("Count", required=False)
    param1 = parameters.StrParam("Param 1", required=False)
    links = parameters.ListParam("Links", required=False)
    metadata = parameters.DictParam("Metadata", required=False)


class _UserCardAssessmentComponent(components.TagComponent):
    person = parameters.UserParam("User")
    title = parameters.StrParam("Title", default="Default")


def _make_component_info(
    *,
    component_class: type[components.BaseComponent] = _SampleAssessmentComponent,
    name: str = "test_component",
    app_label: str = "test_app",
    relative_path: str = "",
    config: gallery.GalleryConfig | None = None,
) -> data.ComponentInfo:
    info = data.ComponentInfo(
        component_class=component_class,
        name=name,
        app_label=app_label,
        relative_path=relative_path,
    )
    info.__dict__["gallery_config"] = config or gallery.GalleryConfig()
    return info


def _write_fake_screenshot(path: str) -> None:
    Path(path).write_bytes(b"fake image data")


def test_visual_regression_plugin_basic(mocker):
    mock_page = mocker.Mock()
    plugin = VisualRegressionPlugin(
        page=mock_page, base_url="http://localhost:8000", enable_diff=False
    )
    info = _make_component_info(
        config=gallery.GalleryConfig(
            variants=[
                gallery.Variant(
                    name="basic",
                    kwargs={
                        "title": "Test Title",
                        "is_active": True,
                        "count": None,
                    },
                )
            ]
        )
    )

    plugin.run_assessment(info, "basic", "light")

    mock_page.goto.assert_called_once()
    url = mock_page.goto.call_args[0][0]
    assert "test_app__test_component" in url
    assert "is_active=true" in url
    assert "count" not in url

    mock_wrapper = mock_page.locator.return_value
    mock_wrapper.screenshot.assert_called_once()
    screenshot_kwargs = mock_wrapper.screenshot.call_args[1]

    path = str(screenshot_kwargs.get("path", ""))
    assert "test_app__test_component" in path
    assert "basic" in path
    assert "light" in path


def test_visual_regression_plugin_maximal(mocker):
    mock_page = mocker.Mock()
    plugin = VisualRegressionPlugin(
        page=mock_page, base_url="http://localhost:8000", enable_diff=False
    )
    info = _make_component_info(
        config=gallery.GalleryConfig(
            variants=[
                gallery.Variant(
                    name="maximal",
                    kwargs={
                        "param1": data.GalleryParameter(value="val1"),
                        "is_active": False,
                    },
                )
            ]
        )
    )

    plugin.run_assessment(info, "maximal", "dark")
    url = mock_page.goto.call_args[0][0]
    assert "param1=val1" in url
    assert "is_active=false" in url


def test_playwright_assessment_plugin_navigates_with_json_params(mocker):
    mock_page = mocker.Mock()
    plugin = VisualRegressionPlugin(
        page=mock_page, base_url="http://localhost:8000", enable_diff=False
    )
    info = _make_component_info(
        config=gallery.GalleryConfig(
            variants=[
                gallery.Variant(
                    name="basic",
                    kwargs={
                        "links": [{"id": "intro", "text": "Introduction"}],
                        "metadata": {"tags": ["ui", "button"]},
                    },
                )
            ]
        )
    )

    plugin.run_assessment(info, "basic", "light")
    url = mock_page.goto.call_args[0][0]
    assert (
        "links=%5B%7B%22id%22%3A+%22intro%22%2C+%22text%22%3A+%22Introduction%22%7D%5D"
        in url
    )
    assert "metadata=%7B%22tags%22%3A+%5B%22ui%22%2C+%22button%22%5D%7D" in url


def test_visual_regression_plugin_unknown_variant(mocker):
    mock_page = mocker.Mock()
    plugin = VisualRegressionPlugin(
        page=mock_page, base_url="http://localhost:8000", enable_diff=False
    )
    info = _make_component_info()

    plugin.run_assessment(info, "unknown", "light")
    url = mock_page.goto.call_args[0][0]
    assert "test_app__test_component" in url
    assert "_dds_variant=unknown" in url


def test_playwright_assessment_plugin_named_gallery_variant(mocker):
    mock_page = mocker.Mock()
    mock_axe = mocker.patch("axe_playwright_python.sync_playwright.Axe")
    mock_axe.return_value.run.return_value.violations_count = 0

    plugin = AccessibilityPlugin(page=mock_page, base_url="http://localhost:8000/dds")
    info = _make_component_info(
        name="badge",
        app_label="dds",
        config=gallery.GalleryConfig(
            variants=[gallery.Variant(name="info", kwargs={})]
        ),
    )

    plugin.run_assessment(info, "info", "dark")
    url = mock_page.goto.call_args[0][0]
    assert "component=dds__badge" in url
    assert "_dds_variant=info" in url
    assert "_dds_theme=dark" in url


def test_visual_regression_missing_baseline(mocker, tmp_path):
    mock_page = mocker.Mock()
    plugin = VisualRegressionPlugin(
        page=mock_page,
        baseline_dir=tmp_path / "baseline",
        actual_dir=tmp_path / "actual",
        diff_dir=tmp_path / "diff",
    )
    info = _make_component_info()

    with pytest.raises(
        AssertionError,
        match="Missing baseline snapshot for test_app__test_component_basic_light.png",
    ):
        plugin.run_assessment(info, "basic", "light")


def test_visual_regression_update_snapshot(mocker, tmp_path):
    mock_page = mocker.Mock()
    plugin = VisualRegressionPlugin(
        page=mock_page,
        baseline_dir=tmp_path / "baseline",
        actual_dir=tmp_path / "actual",
        diff_dir=tmp_path / "diff",
        update_snapshots=True,
    )
    mock_page.locator.return_value.screenshot.side_effect = _write_fake_screenshot
    info = _make_component_info()

    plugin.run_assessment(info, "basic", "light")

    assert (tmp_path / "baseline" / "test_app__test_component_basic_light.png").exists()


def test_visual_regression_diff_mismatch(mocker, tmp_path):
    mock_diff = mocker.Mock()
    mock_compare = mocker.patch(
        "dj_design_system.testing.plugins.compare_images",
        return_value=ImageComparison(
            mismatched_pixels=50, total_pixels=10_000, diff=mock_diff
        ),
    )

    mock_page = mocker.Mock()
    (tmp_path / "baseline").mkdir()
    (tmp_path / "baseline" / "test_app__test_component_basic_light.png").touch()

    plugin = VisualRegressionPlugin(
        page=mock_page,
        baseline_dir=tmp_path / "baseline",
        actual_dir=tmp_path / "actual",
        diff_dir=tmp_path / "diff",
    )
    info = _make_component_info()

    with pytest.raises(AssertionError, match="Visual regression detected"):
        plugin.run_assessment(info, "basic", "light")

    mock_compare.assert_called_once()
    mock_diff.save.assert_called_once_with(
        tmp_path / "diff" / "test_app__test_component_basic_light.png"
    )


def test_accessibility_plugin_passes(mocker):
    mock_page = mocker.Mock()
    mock_axe = mocker.patch("axe_playwright_python.sync_playwright.Axe")
    mock_axe.return_value.run.return_value.violations_count = 0

    plugin = AccessibilityPlugin(page=mock_page)
    info = _make_component_info()

    plugin.run_assessment(info, "basic", "light")
    mock_axe.return_value.run.assert_called_once()


def test_accessibility_plugin_fails(mocker):
    mock_page = mocker.Mock()
    mock_axe = mocker.patch("axe_playwright_python.sync_playwright.Axe")
    mock_axe.return_value.run.return_value.violations_count = 1
    mock_axe.return_value.run.return_value.generate_report.return_value = (
        "Ensure text has sufficient contrast"
    )

    plugin = AccessibilityPlugin(page=mock_page)
    info = _make_component_info()

    with pytest.raises(AssertionError, match="Accessibility violations found"):
        plugin.run_assessment(info, "basic", "light")


def test_html_validation_plugin_passes(mocker):
    mock_page = mocker.Mock()
    mock_page.goto.return_value.text.return_value = "<div><p>Valid HTML</p></div>"

    plugin = HTMLValidationPlugin(page=mock_page)
    info = _make_component_info()

    plugin.run_assessment(info, "basic", "light")


def test_html_validation_plugin_fails(mocker):
    mock_page = mocker.Mock()
    mock_page.goto.return_value.text.return_value = "<div><p>Invalid HTML"

    plugin = HTMLValidationPlugin(page=mock_page)
    info = _make_component_info()

    with pytest.raises(AssertionError, match="HTML validation failed"):
        plugin.run_assessment(info, "basic", "light")


def test_html_validation_plugin_fails_on_canvas_error(mocker):
    mock_page = mocker.Mock()
    mock_page.goto.return_value.text.return_value = (
        '<p class="gallery-canvas-error">Could not render: Variant not found</p>'
    )

    plugin = HTMLValidationPlugin(page=mock_page)
    info = _make_component_info(name="badge", app_label="dds")

    with pytest.raises(AssertionError, match="Canvas failed to render component"):
        plugin.run_assessment(info, "broken_variant", "light")


def test_strict_html_parser_xhtml_self_closing_void_elements():
    """Verify StrictHTMLParser does not raise errors on XHTML self-closing void elements (#96)."""
    parser = StrictHTMLParser()
    parser.feed(
        '<div><input type="range" /><br /><img src="foo.png" /><source srcset="test.webp" /></div>'
    )
    parser.close()
    assert parser.errors == []


def test_strict_html_parser_detects_real_errors_with_void_elements():
    """Verify StrictHTMLParser still detects real errors when void elements are present."""
    # Mismatched tags around void element
    parser = StrictHTMLParser()
    parser.feed('<div><span><input type="checkbox" /></div></span>')
    parser.close()
    assert any("Mismatched closing tag" in err for err in parser.errors)

    # Unclosed tag with void element
    parser2 = StrictHTMLParser()
    parser2.feed('<div><img src="pic.jpg" />')
    parser2.close()
    assert any("Unclosed tags remaining: div" in err for err in parser2.errors)


def test_strict_html_parser_flags_explicit_closing_void_elements():
    """Verify that explicit closing tags on void elements (e.g. </input>) are flagged as errors."""
    parser = StrictHTMLParser()
    parser.feed('<div><input type="text"></input></div>')
    parser.close()
    assert any("</input>" in err for err in parser.errors)


@pytest.mark.django_db
def test_playwright_assessment_plugin_serialises_model_pk_and_callables(
    mocker, django_user_model
):
    user = django_user_model.objects.create_user(username="playwright_user")

    mock_page = mocker.Mock()
    plugin = VisualRegressionPlugin(
        page=mock_page, base_url="http://localhost:8000", enable_diff=False
    )
    info = _make_component_info(
        component_class=_UserCardAssessmentComponent,
        name="user_card",
        config=gallery.GalleryConfig(
            param_defaults={"title": "From Defaults"},
            variants=[
                gallery.Variant(
                    name="custom_user",
                    kwargs={"person": lambda: user},
                ),
                gallery.Variant(
                    name="basic",
                    kwargs={"person": lambda: user},
                ),
            ],
        ),
    )

    plugin.run_assessment(info, "custom_user", "light")
    url = mock_page.goto.call_args[0][0]
    assert f"person={user.pk}" in url
    assert "title=From+Defaults" in url

    mock_page.goto.reset_mock()
    plugin.run_assessment(info, "basic", "light")
    basic_url = mock_page.goto.call_args[0][0]
    assert f"person={user.pk}" in basic_url


def test_playwright_assessment_plugin_delegates_to_param_serialize(mocker):
    class _TypedAssessmentComponent(components.TagComponent):
        published = parameters.DateParam("Published")
        price = parameters.DecimalParam("Price")

    mock_page = mocker.Mock()
    plugin = VisualRegressionPlugin(
        page=mock_page, base_url="http://localhost:8000", enable_diff=False
    )
    info = _make_component_info(
        component_class=_TypedAssessmentComponent,
        name="typed",
        config=gallery.GalleryConfig(
            variants=[
                gallery.Variant(
                    name="basic",
                    kwargs={
                        "published": datetime.date(2026, 12, 2),
                        "price": Decimal("19.95"),
                    },
                )
            ]
        ),
    )

    plugin.run_assessment(info, "basic", "light")
    url = mock_page.goto.call_args[0][0]
    assert "published=2026-12-02" in url
    assert "price=19.95" in url


def test_playwright_assessment_plugin_serialises_dataclass_and_sequence_params(mocker):
    @dataclass(frozen=True)
    class _LinkItem:
        label: str
        url: str

    class _StructuredAssessmentComponent(components.TagComponent):
        lead = parameters.DataclassParam(_LinkItem, "Lead")
        items = parameters.SequenceParam("Items", item_type=_LinkItem)

    mock_page = mocker.Mock()
    plugin = VisualRegressionPlugin(
        page=mock_page, base_url="http://localhost:8000", enable_diff=False
    )
    info = _make_component_info(
        component_class=_StructuredAssessmentComponent,
        name="structured",
        config=gallery.GalleryConfig(
            variants=[
                gallery.Variant(
                    name="basic",
                    kwargs={
                        "lead": _LinkItem(label="Home", url="/"),
                        "items": (_LinkItem(label="Docs", url="/docs"),),
                    },
                )
            ]
        ),
    )

    plugin.run_assessment(info, "basic", "light")
    url = mock_page.goto.call_args[0][0]
    query = parse_qs(urlsplit(url).query)
    assert query["lead"] == ['{"label": "Home", "url": "/"}']
    assert query["items"] == ['[{"label": "Docs", "url": "/docs"}]']


def test_playwright_assessment_plugin_skips_instance_params_and_passes_explicit_variants(
    mocker,
):
    class _CallablePayload:
        def __init__(self, label: str) -> None:
            self.label = label

        def __call__(self) -> None:
            raise AssertionError("Callable InstanceParam value must not be invoked")

    class _InstanceAssessmentComponent(components.TagComponent):
        template_format_str = "<span>{heading}: {payload}</span>"
        payload = parameters.InstanceParam(_CallablePayload, "Live payload")
        heading = parameters.StrParam("Heading", default="Default")

        class Meta:
            positional_args = ["payload", "heading"]

    instance_factory = mocker.Mock(side_effect=lambda: _CallablePayload("factory"))
    heading_factory = mocker.Mock(return_value="From Factory")

    info = data.ComponentInfo(
        component_class=_InstanceAssessmentComponent,
        name="instance_widget",
        app_label="test_app",
        relative_path="instance_widget",
    )
    info.__dict__["gallery_config"] = gallery.GalleryConfig(
        param_defaults={"payload": instance_factory},
        variants=[
            gallery.Variant(
                name="basic",
                kwargs={"payload": instance_factory, "heading": heading_factory},
            ),
            gallery.Variant(
                name="maximal",
                kwargs={"payload": _CallablePayload("max"), "heading": "Max Heading"},
            ),
            gallery.Variant(
                name="custom",
                kwargs={"payload": _CallablePayload("custom"), "heading": "Custom"},
            ),
        ],
    )

    mock_page = mocker.Mock()
    plugin = VisualRegressionPlugin(
        page=mock_page, base_url="http://localhost:8000", enable_diff=False
    )

    plugin.run_assessment(info, "custom", "light")
    custom_query = parse_qs(urlsplit(mock_page.goto.call_args[0][0]).query)
    assert "payload" not in custom_query
    assert custom_query["heading"] == ["Custom"]
    assert custom_query["_dds_variant"] == ["custom"]
    assert custom_query["_dds_theme"] == ["light"]

    mock_page.goto.reset_mock()
    plugin.run_assessment(info, "basic", "dark")
    basic_query = parse_qs(urlsplit(mock_page.goto.call_args[0][0]).query)
    assert "payload" not in basic_query
    assert basic_query["heading"] == ["From Factory"]
    assert basic_query["_dds_variant"] == ["basic"]
    assert basic_query["_dds_theme"] == ["dark"]
    assert instance_factory.call_count == 0
    assert heading_factory.call_count == 1

    mock_page.goto.reset_mock()
    plugin.run_assessment(info, "maximal", "light")
    maximal_query = parse_qs(urlsplit(mock_page.goto.call_args[0][0]).query)
    assert "payload" not in maximal_query
    assert maximal_query["heading"] == ["Max Heading"]
    assert maximal_query["_dds_variant"] == ["maximal"]

    mock_page.goto.reset_mock()
    plugin.run_assessment(info, "defaults", "light")
    defaults_query = parse_qs(urlsplit(mock_page.goto.call_args[0][0]).query)
    assert "payload" not in defaults_query
    assert "_dds_variant" not in defaults_query


def test_playwright_assessment_plugin_instance_param_url_renders_on_canvas(mocker):
    class _LivePayload:
        def __init__(self, label: str) -> None:
            self.label = label

        def __str__(self) -> str:
            return self.label

    class _InstanceRenderComponent(components.TagComponent):
        template_format_str = "<span>{heading}: {payload}</span>"
        payload = parameters.InstanceParam(_LivePayload, "Live payload")
        heading = parameters.StrParam("Heading", default="Default")

        class Meta:
            positional_args = ["payload", "heading"]

    cfg = gallery.GalleryConfig(
        param_defaults={"payload": lambda: _LivePayload("default-live")},
        variants=[
            gallery.Variant(
                name="basic",
                kwargs={"payload": lambda: _LivePayload("live"), "heading": "Ready"},
            ),
        ],
    )
    info = data.ComponentInfo(
        component_class=_InstanceRenderComponent,
        name="instance_render",
        app_label="test_app",
        relative_path="instance_render",
    )
    info.__dict__["gallery_config"] = cfg
    registry = ComponentRegistry()
    registry._components.append(info)

    mock_page = mocker.Mock()
    plugin = VisualRegressionPlugin(
        page=mock_page, base_url="http://localhost:8000", enable_diff=False
    )
    plugin.run_assessment(info, "basic", "light")

    url = mock_page.goto.call_args[0][0]
    spec = canvas_service.resolve_from_get_params(
        QueryDict(urlsplit(url).query),
        registry,
    )
    rendered = canvas_service.render_component(spec, registry, raise_errors=True)
    assert rendered == "<span>Ready: live</span>"

    mock_page.goto.reset_mock()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", RemovedInDjDS10Warning)
        plugin.run_assessment(info, "maximal", "light")
    assert not [w for w in caught if issubclass(w.category, RemovedInDjDS10Warning)]
    maximal_url = mock_page.goto.call_args[0][0]
    assert "_dds_variant" not in maximal_url
    maximal_spec = canvas_service.resolve_from_get_params(
        QueryDict(urlsplit(maximal_url).query),
        registry,
    )
    maximal_rendered = canvas_service.render_component(
        maximal_spec, registry, raise_errors=True
    )
    assert maximal_rendered == "<span>Default: default-live</span>"
