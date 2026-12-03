import datetime
import json
import uuid
from dataclasses import dataclass
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.templatetags.static import static
from django.test import RequestFactory, override_settings

from dj_design_system.api.serializers import (
    ComponentListSerializer,
    ComponentRenderRequestSerializer,
)
from dj_design_system.api.views import ComponentRenderView
from dj_design_system.components import TagComponent
from dj_design_system.data import ComponentMedia
from dj_design_system.gallery import GalleryConfig
from dj_design_system.parameters import (
    DataclassParam,
    DateParam,
    DateTimeParam,
    DecimalParam,
    JSONObjectParam,
    ListParam,
    SequenceParam,
    UUIDParam,
)
from dj_design_system.services.registry import component_registry


pytestmark = pytest.mark.django_db


class TestComponentRenderView:
    def test_render_returns_200_ok_and_html(self, registry_with_demo_components):
        factory = RequestFactory()
        payload = {
            "name": "demo_components__alert",
            "positional_args": ["warning"],
            "params": {"content": "Warning message"},
        }
        request = factory.post(
            "/api/render/",
            data=json.dumps(payload),
            content_type="application/json",
        )
        view = ComponentRenderView.as_view(registry=registry_with_demo_components)
        response = view(request)

        assert response.status_code == 200
        data = json.loads(response.content)

        assert "html" in data
        assert "Warning message" in data["html"]
        assert "alert-warning" in data["html"]
        assert "css" in data
        assert "js" in data
        assert "global_css" in data
        assert "global_js" in data
        assert "canvas_url" in data
        assert data["canvas_url"].startswith("http")

    def test_render_400_bad_request_invalid_json(self):
        factory = RequestFactory()
        request = factory.post(
            "/api/render/", data="not json", content_type="application/json"
        )
        view = ComponentRenderView.as_view()
        response = view(request)
        assert response.status_code == 400
        data = json.loads(response.content)
        assert "error" in data

    def test_render_400_bad_request_missing_component(self):
        factory = RequestFactory()
        payload = {"params": {}}
        request = factory.post(
            "/api/render/", data=json.dumps(payload), content_type="application/json"
        )
        view = ComponentRenderView.as_view()
        response = view(request)
        assert response.status_code == 400
        data = json.loads(response.content)
        assert "error" in data
        assert "name" in data["error"].lower()

    def test_render_404_not_found_invalid_component(
        self, registry_with_demo_components
    ):
        factory = RequestFactory()
        payload = {"name": "nonexistent_component", "params": {}}
        request = factory.post(
            "/api/render/",
            data=json.dumps(payload),
            content_type="application/json",
        )
        view = ComponentRenderView.as_view(registry=registry_with_demo_components)
        response = view(request)

        assert response.status_code == 404
        data = json.loads(response.content)
        assert "error" in data

    def test_render_400_bad_request_invalid_method(self):
        factory = RequestFactory()
        request = factory.get("/api/render/")
        view = ComponentRenderView.as_view()
        response = view(request)
        assert response.status_code == 405
        assert "Allow" in response
        assert "POST" in response["Allow"]

    def test_render_400_bad_request_params_not_dict(
        self, registry_with_demo_components
    ):
        factory = RequestFactory()
        payload = {"name": "demo_components__alert", "params": "not-a-dict"}
        request = factory.post(
            "/api/render/",
            data=json.dumps(payload),
            content_type="application/json",
        )
        view = ComponentRenderView.as_view(registry=registry_with_demo_components)
        response = view(request)
        assert response.status_code == 400
        data = json.loads(response.content)
        assert "params" in data["errors"]

    def test_render_400_bad_request_positional_args_not_list(
        self, registry_with_demo_components
    ):
        factory = RequestFactory()
        payload = {"name": "demo_components__alert", "positional_args": "not-a-list"}
        request = factory.post(
            "/api/render/",
            data=json.dumps(payload),
            content_type="application/json",
        )
        view = ComponentRenderView.as_view(registry=registry_with_demo_components)
        response = view(request)
        assert response.status_code == 400
        data = json.loads(response.content)
        assert "positional_args" in data["errors"]

    def test_render_400_on_component_render_error(self, registry_with_demo_components):
        """Test that if the component itself fails to render (e.g. missing args), it returns 400."""
        with patch("dj_design_system.api.views.render_component") as mock_render:
            mock_render.side_effect = TypeError(
                "missing 1 required positional argument: 'content'"
            )

            factory = RequestFactory()
            payload = {"name": "demo_components__alert", "params": {}}
            request = factory.post(
                "/api/render/",
                data=json.dumps(payload),
                content_type="application/json",
            )
            view = ComponentRenderView.as_view(registry=registry_with_demo_components)
            response = view(request)

            assert response.status_code == 400
            data = json.loads(response.content)
            assert "error" in data
            assert (
                "Failed to render component. Please check your parameters and template syntax."
                in data["error"]
            )

    def test_render_external_asset_urls(self, registry_with_demo_components):
        """External asset URLs are returned as-is; local paths become absolute (#166)."""
        media = ComponentMedia(
            css=["https://cdn.example.com/component.css", "myapp/component.css"],
            js=["//cdn.example.com/component.js"],
        )
        factory = RequestFactory()
        payload = {
            "name": "demo_components__alert",
            "positional_args": ["warning"],
            "params": {"content": "Warning message"},
        }
        request = factory.post(
            "/api/render/",
            data=json.dumps(payload),
            content_type="application/json",
        )
        view = ComponentRenderView.as_view(registry=registry_with_demo_components)
        with (
            override_settings(
                DJ_DESIGN_SYSTEM={
                    "GLOBAL_CSS": ["https://fonts.googleapis.com/css2?family=Inter"],
                    "GLOBAL_JS": ["HTTPS://cdn.example.com/vendor.js"],
                }
            ),
            patch("dj_design_system.api.views.get_component_media", return_value=media),
        ):
            response = view(request)

        assert response.status_code == 200
        data = json.loads(response.content)
        assert data["css"] == [
            "https://cdn.example.com/component.css",
            f"http://testserver{static('myapp/component.css')}",
        ]
        # Protocol-relative URLs take the request's scheme.
        assert data["js"] == ["http://cdn.example.com/component.js"]
        assert data["global_css"] == ["https://fonts.googleapis.com/css2?family=Inter"]
        assert data["global_js"] == ["HTTPS://cdn.example.com/vendor.js"]

    def test_render_serializer_deserialises_decimal_date_datetime_and_uuid(
        self, register_gallery_component
    ):
        class TypedApiComponent(TagComponent):
            template_format_str = "<div>{amount}</div>"
            amount = DecimalParam("Amount")
            issued = DateParam("Issued")
            recorded = DateTimeParam("Recorded")
            token = UUIDParam("Token")

        register_gallery_component(
            TypedApiComponent,
            "typed_api",
            GalleryConfig(),
            app_label="demo",
            relative_path="typed_api",
        )
        token = uuid.uuid4()
        serializer = ComponentRenderRequestSerializer(
            data={
                "name": "demo__typed_api",
                "params": {
                    "amount": "19.95",
                    "issued": "2026-12-02",
                    "recorded": "2026-12-02T14:30:00",
                    "token": str(token),
                },
            },
            registry=component_registry,
        )
        assert serializer.is_valid(), serializer.errors
        spec = serializer.to_spec()
        assert spec.params == {
            "amount": Decimal("19.95"),
            "issued": datetime.date(2026, 12, 2),
            "recorded": datetime.datetime(2026, 12, 2, 14, 30, 0),
            "token": token,
        }

    def test_api_serializers_support_dataclass_sequence_and_json_object(
        self, register_gallery_component
    ):
        @dataclass(frozen=True)
        class MenuItem:
            label: str
            url: str = "/"

        class StructuredApiComponent(TagComponent):
            template_format_str = "<div>{lead.label}</div>"
            lead = DataclassParam(
                MenuItem,
                "Lead item",
                default=MenuItem(label="Home"),
            )
            items = SequenceParam("Items", item_type=MenuItem)
            tags = ListParam("Tags", item_type=str, required=False)
            config = JSONObjectParam("Config", required=False)

        info = register_gallery_component(
            StructuredApiComponent,
            "structured_api",
            GalleryConfig(),
            app_label="demo",
            relative_path="structured_api",
        )
        list_payload = ComponentListSerializer([info]).data[0]["parameters"]
        assert list_payload["lead"]["type"] == "MenuItem"
        assert list_payload["lead"]["default"] == {"label": "Home", "url": "/"}
        assert list_payload["items"]["type"] == "Sequence[MenuItem]"
        assert list_payload["tags"]["type"] == "list[str]"

        serializer = ComponentRenderRequestSerializer(
            data={
                "name": "demo__structured_api",
                "params": {
                    "lead": {"label": "About", "url": "/about"},
                    "items": [{"label": "Docs", "url": "/docs"}],
                    "config": '{"theme": "dark"}',
                },
            },
            registry=component_registry,
        )
        assert serializer.is_valid(), serializer.errors
        spec = serializer.to_spec()
        assert spec.params["lead"] == MenuItem(label="About", url="/about")
        assert spec.params["items"] == [MenuItem(label="Docs", url="/docs")]
        assert spec.params["config"] == {"theme": "dark"}
