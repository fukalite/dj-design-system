"""Tests for Gallery component view, variant views, and sandbox preset integration."""

from urllib.parse import parse_qs, urlsplit

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

from dj_design_system.components import BlockComponent, TagComponent
from dj_design_system.data import ComponentInfo, GalleryParameter
from dj_design_system.gallery import GalleryConfig, Variant
from dj_design_system.parameters import StrParam, UserParam
from dj_design_system.services.registry import component_registry
from dj_design_system.slots import Slot


pytestmark = pytest.mark.django_db


class VariantDemoButton(TagComponent):
    template_format_str = '<button class="btn {theme}">{label}</button>'
    label = StrParam("Button label", default="Default")
    theme = StrParam("Button theme", default="primary")


@pytest.fixture
def custom_variant_component():
    """Register a component with rich variants in the component_registry."""
    config = GalleryConfig(
        variants=[
            Variant(
                name="primary",
                label="Primary Button",
                description="The standard action button.",
                kwargs={"label": "Primary Click", "theme": "primary"},
            ),
            Variant(
                name="danger",
                label="Danger Button",
                description="Destructive action button.",
                kwargs={
                    "label": lambda: "Delete All",
                    "theme": GalleryParameter(value="danger"),
                },
                theme="light",
            ),
        ]
    )
    info = ComponentInfo(
        component_class=VariantDemoButton,
        name="variant_demo_btn",
        app_label="demo_components",
        relative_path="variant_demo_btn",
    )
    info.__dict__["gallery_config"] = config
    component_registry._components.append(info)
    yield info
    component_registry._components.remove(info)


class TestVariantViews:
    """Test component view rendering when variant query parameter is present or absent."""

    def test_main_view_without_variant_param(self, client: Client):
        url = reverse(
            "gallery-node",
            kwargs={"app_label": "demo_components", "path": "badge"},
        )
        response = client.get(url)
        assert response.status_code == 200
        assert response.context.get("active_variant") is None
        assert "gallery_variants" in response.context
        # Shows minimal and maximal example sections
        assert b"Minimal" in response.content
        assert b"All parameters" in response.content

    def test_variant_view_with_valid_variant(self, client: Client):
        url = reverse(
            "gallery-node",
            kwargs={"app_label": "demo_components", "path": "badge"},
        )
        response = client.get(f"{url}?variant=maximal")
        assert response.status_code == 200
        assert response.context.get("active_variant") is not None
        assert response.context["active_variant"].name == "maximal"
        # Focused variant view
        assert b"Maximal" in response.content
        assert b"_dds_variant=maximal" in response.content
        # Breadcrumbs contain parent component link and variant as current crumb
        breadcrumbs = response.context["breadcrumbs"]
        assert breadcrumbs[-2]["url"] == url
        assert breadcrumbs[-2]["label"] == "Badge"
        assert breadcrumbs[-1]["label"] == "Maximal"
        assert "url" not in breadcrumbs[-1]
        assert b"gallery-back-link" not in response.content

    def test_variant_view_prefills_sandbox_form(self, client: Client):
        url = reverse(
            "gallery-node",
            kwargs={"app_label": "demo_components", "path": "badge"},
        )
        response = client.get(f"{url}?variant=maximal")
        assert response.status_code == 200
        form = response.context["form"]
        # In badge_gallery.py, maximal text is "Unread Messages" and theme is "danger"
        assert form.initial.get("text") == "Unread Messages"
        assert form.initial.get("theme") == "danger"

    def test_sandbox_form_contains_variant_hidden_input(self, client: Client):
        url = reverse(
            "gallery-node",
            kwargs={"app_label": "demo_components", "path": "badge"},
        )
        response = client.get(f"{url}?variant=maximal")
        assert response.status_code == 200
        assert b'<input type="hidden" name="_iss" value="1"' in response.content
        assert (
            b'<input type="hidden" name="_dds_variant" value="maximal"'
            in response.content
        )

    def test_sandbox_toolbar_contains_variant_preset_selector(self, client: Client):
        url = reverse(
            "gallery-node",
            kwargs={"app_label": "demo_components", "path": "badge"},
        )
        response = client.get(f"{url}?variant=maximal")
        assert response.status_code == 200
        assert b'data-sandbox-control="variant"' in response.content
        assert (
            b'data-value="maximal"' in response.content
            or b"variant=maximal" in response.content
        )
        assert b"onchange=" not in response.content

    def test_sandbox_toolbar_variant_form_action_targets_sandbox_pane(
        self, client: Client
    ):
        """The sandbox toolbar exposes reset action URL and renders inside #pane-sandbox."""
        url = reverse(
            "gallery-node",
            kwargs={"app_label": "demo_components", "path": "badge"},
        )
        response = client.get(url)
        assert response.status_code == 200
        assert f'href="{url}#pane-sandbox"'.encode() in response.content
        assert b'data-action="reset-params"' in response.content
        assert b'id="pane-sandbox"' in response.content

    def test_unknown_variant_returns_404(self, client: Client):
        url = reverse(
            "gallery-node",
            kwargs={"app_label": "demo_components", "path": "badge"},
        )
        response = client.get(f"{url}?variant=nonexistent")
        assert response.status_code == 404

    def test_custom_variant_with_callable_and_gallery_parameter(
        self, custom_variant_component, client: Client
    ):
        url = reverse(
            "gallery-node",
            kwargs={"app_label": "demo_components", "path": "variant_demo_btn"},
        )
        response = client.get(f"{url}?variant=danger")
        assert response.status_code == 200
        assert response.context["active_variant"].name == "danger"
        form = response.context["form"]
        # Dynamic callable was evaluated
        assert form.initial.get("label") == "Delete All"
        # GalleryParameter was unwrapped
        assert form.initial.get("theme") == "danger"
        # Focused description rendered
        assert b"Destructive action button." in response.content

    def test_component_with_variant_param_renders_and_submits_in_sandbox(
        self, client: Client
    ):
        """A component declaring a 'variant' parameter (like SlottedCardComponent) can view presets and submit sandbox edits without parameter collision (#135)."""
        url = reverse(
            "gallery-node",
            kwargs={"app_label": "demo_components", "path": "card/slotted_card"},
        )
        # 1. Navigating to ?variant=product loads an unbound form without validation errors
        response = client.get(f"{url}?variant=product")
        assert response.status_code == 200
        assert response.context["active_variant"].name == "product"
        form = response.context["form"]
        assert not form.is_bound
        assert form.initial.get("variant") == "elevated"

        # 2. Submitting the sandbox form with both _dds_variant=product and component param variant=outlined
        submit_response = client.get(
            f"{url}?_iss=1&_dds_theme=default&_dds_variant=product&title=Pro&variant=outlined&slot__body=Body"
        )
        assert submit_response.status_code == 200
        assert submit_response.context["active_variant"].name == "product"
        bound_form = submit_response.context["form"]
        assert bound_form.is_bound
        assert bound_form.is_valid()
        iframe_url = submit_response.context["canvas_iframe_url"]
        assert "_dds_variant=product" in iframe_url
        assert "variant=outlined" in iframe_url

        # 3. Submitting the sandbox form on default variant with component param variant=outlined
        submit_default_response = client.get(
            f"{url}?_iss=1&_dds_theme=default&title=Pro&variant=outlined&slot__body=Body"
        )
        assert submit_default_response.status_code == 200
        assert submit_default_response.context["active_variant"] is None
        bound_default_form = submit_default_response.context["form"]
        assert bound_default_form.is_bound
        assert bound_default_form.is_valid()
        iframe_default_url = submit_default_response.context["canvas_iframe_url"]
        assert "variant=outlined" in iframe_default_url

    def test_variant_view_highlights_active_variant_in_sidebar_nav(
        self, client: Client
    ):
        """Full-page variant view marks the active variant link as active in the sidebar nav (#137)."""
        url = reverse(
            "gallery-node",
            kwargs={"app_label": "demo_components", "path": "badge"},
        )
        response = client.get(f"{url}?variant=status")
        assert response.status_code == 200
        html = response.content.decode("utf-8")
        assert (
            f'href="{url}?variant=status" data-nav-link data-depth="2" '
            'data-variant-link="true" aria-current="page" data-active="true"' in html
        )

    def test_unbound_variant_sandbox_spec_omits_redundant_query_params(
        self, custom_variant_component, client: Client
    ):
        """When viewing a variant with an unbound form, canvas_iframe_url resolves kwargs via variant= on the server rather than duplicating kwargs in the URL (#162)."""
        url = reverse(
            "gallery-node",
            kwargs={"app_label": "demo_components", "path": "variant_demo_btn"},
        )
        response = client.get(f"{url}?variant=danger")
        assert response.status_code == 200
        iframe_url = response.context["canvas_iframe_url"]
        assert "variant=danger" in iframe_url
        assert "Delete+All" not in iframe_url

    def test_component_page_code_snippets_and_preview_urls_carry_block_content(
        self, client: Client
    ):
        """Component page's code snippets and preview URLs carry the same configured block content (#154)."""
        from dj_design_system.components import BlockComponent

        class AlertBox(BlockComponent):
            template_format_str = '<div class="alert">{content}</div>'

        cfg = GalleryConfig(
            param_defaults={"content": "Default alert body"},
            variants=[
                Variant(name="maximal", kwargs={"content": "Detailed alert body"}),
            ],
        )
        info = ComponentInfo(
            component_class=AlertBox,
            name="alert_box",
            app_label="demo_components",
            relative_path="alert_box",
        )
        info.__dict__["gallery_config"] = cfg
        component_registry._components.append(info)
        try:
            url = reverse(
                "gallery-node",
                kwargs={"app_label": "demo_components", "path": "alert_box"},
            )
            response = client.get(url)
            assert response.status_code == 200
            sig = response.context["tag_signature"]
            assert "Default alert body" in sig.minimal
            assert "Detailed alert body" in sig.maximal
            assert "Default+alert+body" in response.context["minimal_preview_url"]
            assert "Detailed+alert+body" in response.context["maximal_preview_url"]
        finally:
            component_registry._components.remove(info)


class TestOmittedOptionalSlotsInSandbox:
    """Optional slots a variant leaves empty start empty in the sandbox form."""

    @staticmethod
    def _url() -> str:
        return reverse(
            "gallery-node",
            kwargs={"app_label": "demo_components", "path": "callout"},
        )

    def test_maximal_variant_without_slot_leaves_textarea_empty(self, client: Client):
        response = client.get(self._url())
        assert response.status_code == 200
        form = response.context["form"]
        assert form.initial.get("slot__actions") == ""
        assert b"Sample actions content" not in response.content

    def test_variant_without_slot_leaves_textarea_empty(self, client: Client):
        response = client.get(f"{self._url()}?variant=basic")
        assert response.status_code == 200
        assert response.context["form"].initial.get("slot__actions") == ""

    def test_variant_with_slot_prefills_textarea(self, client: Client):
        response = client.get(f"{self._url()}?variant=with_actions")
        assert response.status_code == 200
        assert "Upgrade now" in response.context["form"].initial.get("slot__actions")


def _get_latest_active_user():
    return get_user_model().objects.filter(is_active=True).last()


class TestConfigurableDocVariantsInViews:
    """Tests for rendering usage examples in component documentation pane."""

    def test_show_in_docs_custom_variant_renders_in_usage_pane(
        self, client: Client, register_gallery_component
    ):
        cfg = GalleryConfig(
            doc_variants={"maximal": False},
            variants=[
                Variant(
                    name="danger_doc",
                    label="Danger Example",
                    description="Use for **destructive** actions.",
                    kwargs={"label": "Destroy", "theme": "danger"},
                    show_in_docs=True,
                ),
            ],
        )
        register_gallery_component(
            VariantDemoButton,
            "doc_btn_demo",
            cfg,
            app_label="demo_components",
            relative_path="doc_btn_demo",
        )
        url = reverse(
            "gallery-node",
            kwargs={"app_label": "demo_components", "path": "doc_btn_demo"},
        )
        response = client.get(url)
        assert response.status_code == 200
        examples = response.context["usage_examples"]
        assert [ex.name for ex in examples] == ["basic", "danger_doc"]
        assert b"Minimal example" in response.content
        assert b"All parameters" not in response.content
        assert b"Danger Example" in response.content
        assert b"<strong>destructive</strong>" in response.content

    def test_callable_doc_variant_renders_on_docs_and_variant_pages(
        self, client: Client, register_gallery_component
    ):
        User = get_user_model()
        active_user = User.objects.create_user(
            username="callable_view_user", is_active=True
        )

        class CallableUserCard(TagComponent):
            template_format_str = "<div class='card'>{user}</div>"
            user = UserParam("User")

            class Meta:
                positional_args = ["user"]

        cfg = GalleryConfig(
            doc_variants=["active_user"],
            variants=[
                Variant(
                    name="active_user",
                    label="Active User",
                    kwargs={"user": _get_latest_active_user},
                ),
            ],
        )
        register_gallery_component(
            CallableUserCard,
            "callable_user_card",
            cfg,
            app_label="demo_components",
            relative_path="callable_user_card",
        )

        docs_url = reverse(
            "gallery-node",
            kwargs={"app_label": "demo_components", "path": "callable_user_card"},
        )
        docs_response = client.get(docs_url)
        assert docs_response.status_code == 200
        examples = docs_response.context["usage_examples"]
        assert len(examples) == 1
        example = examples[0]
        assert example.code == "{% callable_user_card user %}"
        assert "<function" not in example.code
        assert example.preview_url is not None
        preview_query = parse_qs(urlsplit(example.preview_url).query)
        assert preview_query["user"] == [str(active_user.pk)]
        assert preview_query["_dds_variant"] == ["active_user"]

        canvas_response = client.get(example.preview_url)
        assert canvas_response.status_code == 200
        assert b"gallery-canvas-error" not in canvas_response.content
        assert b"callable_view_user" in canvas_response.content

        variant_response = client.get(f"{docs_url}?variant=active_user")
        assert variant_response.status_code == 200
        variant_sig = variant_response.context["variant_signature"]
        assert variant_sig.minimal == "{% callable_user_card user %}"

    def test_callable_returning_none_for_required_model_does_not_crash_docs_page(
        self, client: Client, register_gallery_component
    ):
        class MissingUserCard(TagComponent):
            template_format_str = "<div class='card'>{user}</div>"
            user = UserParam("User")

            class Meta:
                positional_args = ["user"]

        cfg = GalleryConfig(
            doc_variants=["empty_user"],
            variants=[
                Variant(
                    name="empty_user",
                    label="Empty User",
                    kwargs={"user": lambda: None},
                ),
            ],
        )
        register_gallery_component(
            MissingUserCard,
            "missing_user_card",
            cfg,
            app_label="demo_components",
            relative_path="missing_user_card",
        )

        docs_url = reverse(
            "gallery-node",
            kwargs={"app_label": "demo_components", "path": "missing_user_card"},
        )
        docs_response = client.get(docs_url)
        assert docs_response.status_code == 200
        example = docs_response.context["usage_examples"][0]
        assert example.preview_url is not None
        preview_query = parse_qs(urlsplit(example.preview_url).query)
        assert "user" not in preview_query
        assert preview_query["_dds_variant"] == ["empty_user"]

        canvas_response = client.get(example.preview_url)
        assert canvas_response.status_code == 200
        assert b"gallery-canvas-error" in canvas_response.content

    def test_callable_required_slot_returning_empty_is_consistent_across_docs_and_variant(
        self, client: Client, register_gallery_component
    ):
        class CallableSlotPanel(BlockComponent):
            template_format_str = "<section>{slot_body}</section>"

            class Meta:
                slots = {"body": Slot(required=True)}

        cfg = GalleryConfig(
            doc_variants=["empty_slot"],
            variants=[
                Variant(
                    name="empty_slot",
                    label="Empty Slot",
                    kwargs={"slot__body": lambda: ""},
                ),
            ],
        )
        register_gallery_component(
            CallableSlotPanel,
            "callable_slot_panel",
            cfg,
            app_label="demo_components",
            relative_path="callable_slot_panel",
        )

        docs_url = reverse(
            "gallery-node",
            kwargs={"app_label": "demo_components", "path": "callable_slot_panel"},
        )
        docs_response = client.get(docs_url)
        assert docs_response.status_code == 200
        assert len(docs_response.context["usage_examples"]) == 1

        variant_response = client.get(f"{docs_url}?variant=empty_slot")
        assert variant_response.status_code == 200
        assert variant_response.context["active_variant"].name == "empty_slot"
        assert variant_response.context["form"].initial.get("slot__body") == ""
