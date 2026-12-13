import dataclasses
import enum
import json

import pytest
from django.test import RequestFactory

from dj_design_system.api.serializers import ComponentListSerializer
from dj_design_system.api.views import ComponentRegistryView
from dj_design_system.components import TagComponent
from dj_design_system.data import ComponentInfo
from dj_design_system.parameters import BaseParam, FieldParam, ListParam


pytestmark = pytest.mark.django_db


class TestComponentRegistryView:
    def test_registry_returns_200_ok(self, registry_with_demo_components):
        factory = RequestFactory()
        request = factory.get("/api/registry/")
        view = ComponentRegistryView.as_view(registry=registry_with_demo_components)
        response = view(request)

        assert response.status_code == 200

        data = json.loads(response.content)
        # Check structure of the JSON payload
        assert isinstance(data, list)
        assert len(data) > 0

        # Verify the first item has the expected keys
        first_item = data[0]
        assert "name" in first_item
        assert "app_label" in first_item
        assert "relative_path" in first_item

    def test_custom_serializer_can_be_injected(self, registry_with_demo_components):
        """Test that consumers can subclass and provide their own serializer."""

        class CustomSerializer:
            def __init__(self, components):
                self.components = components

            @property
            def data(self):
                return [{"custom_key": c.name} for c in self.components]

        class CustomRegistryView(ComponentRegistryView):
            serializer_class = CustomSerializer

        factory = RequestFactory()
        request = factory.get("/api/registry/")
        view = CustomRegistryView.as_view(registry=registry_with_demo_components)
        response = view(request)

        assert response.status_code == 200

        data = json.loads(response.content)
        assert isinstance(data, list)
        assert len(data) > 0
        assert "custom_key" in data[0]

    def test_component_list_serializer_uses_type_name_and_serialises_dataclass_and_enum(
        self,
    ):
        class Tone(enum.Enum):
            INFO = "info"

        @dataclasses.dataclass(frozen=True)
        class MetaPayload:
            label: str

        class ToneParam(BaseParam):
            type = Tone

        class MetaParam(BaseParam):
            type = MetaPayload

        class RichApiComponent(TagComponent):
            template_format_str = "<div></div>"
            field = FieldParam("Form field", required=False)
            tone = ToneParam("Tone", required=False, default=Tone.INFO)
            meta = MetaParam(
                "Meta", required=False, default=MetaPayload(label="Notice")
            )
            items = ListParam("Items", required=False, default_factory=list)

        info = ComponentInfo(
            component_class=RichApiComponent,
            name="rich_api",
            app_label="demo",
            relative_path="rich_api",
        )
        serialized = ComponentListSerializer([info]).data[0]
        assert serialized["parameters"]["field"]["type"] == "HTML-renderable"
        assert serialized["parameters"]["tone"]["default"] == "info"
        assert serialized["parameters"]["tone"]["default_factory"] is None
        assert serialized["parameters"]["meta"]["default"] == {"label": "Notice"}
        assert serialized["parameters"]["items"]["default"] is None
        assert serialized["parameters"]["items"]["default_factory"] == "list"
