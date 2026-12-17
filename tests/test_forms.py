"""Tests for the component parameter form factory."""

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from unittest import mock

import pytest
from django import forms
from django.contrib.auth import get_user_model
from django.core.validators import MinLengthValidator
from django.db import models
from django.utils.functional import lazy
from django.utils.translation import gettext_lazy as _

from dj_design_system.components import TagComponent
from dj_design_system.forms import (
    StructuredParamField,
    build_common_field_kwargs,
    build_component_form,
)
from dj_design_system.parameters import (
    BoolCSSClassParam,
    BoolParam,
    DataclassParam,
    DecimalParam,
    DictParam,
    EnumParam,
    FileParam,
    FloatParam,
    ImageParam,
    IntegerChoicesParam,
    IntParam,
    IterableParam,
    JSONObjectParam,
    ListParam,
    MappingParam,
    QuerySetParam,
    SequenceParam,
    StrCSSClassParam,
    StrParam,
    TextChoicesParam,
    TimeParam,
    URLParam,
)
from example_project.demo_components.components.user_card import UserCardComponent


pytestmark = pytest.mark.django_db


# ---------------------------------------------------------------------------
# Minimal test components — defined inline to keep tests self-contained
# ---------------------------------------------------------------------------


class _StrParamComponent(TagComponent):
    """A component with an optional plain StrParam."""

    template_format_str = "<div>{text}</div>"
    text = StrParam("Some text.", required=False)


class _RequiredStrParamComponent(TagComponent):
    """A component with a required plain StrParam."""

    template_format_str = "<div>{text}</div>"
    text = StrParam("Some text.", required=True)


class _StrParamWithChoicesComponent(TagComponent):
    """A component with an optional StrParam restricted to choices."""

    template_format_str = "<div class='{classes}'></div>"
    size = StrParam("Size variant.", required=False, choices=["sm", "md", "lg"])


class _RequiredStrParamWithChoicesComponent(TagComponent):
    """A component with a required StrParam restricted to choices."""

    template_format_str = "<div class='{classes}'></div>"
    size = StrParam("Size variant.", required=True, choices=["sm", "md", "lg"])


class _BoolParamComponent(TagComponent):
    """A component with a BoolParam."""

    template_format_str = "<div class='{classes}'></div>"
    active = BoolParam("Whether active.", required=False)


class _BoolCSSClassParamComponent(TagComponent):
    """A component with a BoolCSSClassParam."""

    template_format_str = "<div class='{classes}'></div>"
    active = BoolCSSClassParam("Whether active.", required=False)


class _StrCSSClassParamComponent(TagComponent):
    """A component with a StrCSSClassParam (always has choices)."""

    template_format_str = "<div class='{classes}'></div>"
    size = StrCSSClassParam("Size variant.", required=False, choices=["sm", "md", "lg"])


# ---------------------------------------------------------------------------
# Field type mapping
# ---------------------------------------------------------------------------


class TestBuildComponentFormFieldTypes:
    """Test that build_component_form maps each param type to the correct field."""

    def test_str_param_without_choices_creates_char_field(self):
        """Plain StrParam with no choices should produce a CharField."""
        FormClass = build_component_form(_StrParamComponent)
        assert isinstance(FormClass.base_fields["text"], forms.CharField)

    def test_str_param_with_choices_creates_choice_field(self):
        """StrParam with choices should produce a ChoiceField."""
        FormClass = build_component_form(_StrParamWithChoicesComponent)
        assert isinstance(FormClass.base_fields["size"], forms.ChoiceField)

    def test_bool_param_creates_typed_choice_field(self):
        """BoolParam should produce a TypedChoiceField (True/False dropdown)."""
        FormClass = build_component_form(_BoolParamComponent)
        assert isinstance(FormClass.base_fields["active"], forms.TypedChoiceField)

    def test_bool_css_class_param_creates_typed_choice_field(self):
        """BoolCSSClassParam (a BoolParam subclass) should also produce a TypedChoiceField."""
        FormClass = build_component_form(_BoolCSSClassParamComponent)
        assert isinstance(FormClass.base_fields["active"], forms.TypedChoiceField)

    def test_str_css_class_param_creates_choice_field(self):
        """StrCSSClassParam (always has choices) should produce a ChoiceField."""
        FormClass = build_component_form(_StrCSSClassParamComponent)
        assert isinstance(FormClass.base_fields["size"], forms.ChoiceField)

    def test_model_param_creates_model_choice_field(self):
        """ModelParam subclass (UserParam) should produce a ModelChoiceField."""
        FormClass = build_component_form(UserCardComponent)
        assert isinstance(FormClass.base_fields["user"], forms.ModelChoiceField)


# ---------------------------------------------------------------------------
# Field attributes
# ---------------------------------------------------------------------------


class TestBuildComponentFormFieldAttributes:
    """Test that generated fields carry the correct label, help_text and required."""

    def test_field_label_is_param_name(self):
        """Field label should be the parameter name."""
        FormClass = build_component_form(_StrParamComponent)
        assert FormClass.base_fields["text"].label == "text"

    def test_field_help_text_is_param_description(self):
        """Field help_text should be the parameter description string."""
        FormClass = build_component_form(_StrParamComponent)
        assert FormClass.base_fields["text"].help_text == "Some text."

    def test_char_field_not_required(self):
        """CharField derived from StrParam should never be required on the form."""
        FormClass = build_component_form(_StrParamComponent)
        assert FormClass.base_fields["text"].required is False

    def test_bool_field_not_required(self):
        """TypedChoiceField derived from BoolParam should never be required on the form."""
        FormClass = build_component_form(_BoolParamComponent)
        assert FormClass.base_fields["active"].required is False

    def test_choice_field_not_required(self):
        """ChoiceField derived from StrParam with choices should not be required."""
        FormClass = build_component_form(_StrParamWithChoicesComponent)
        assert FormClass.base_fields["size"].required is False

    def test_model_choice_field_not_required(self):
        """ModelChoiceField should never be required on the form."""
        FormClass = build_component_form(UserCardComponent)
        assert FormClass.base_fields["user"].required is False


# ---------------------------------------------------------------------------
# Choice field options
# ---------------------------------------------------------------------------


class TestChoiceFieldOptions:
    """Test that ChoiceField choices are built correctly."""

    def test_optional_choice_field_has_blank_option(self):
        """Optional StrParam with choices should include a leading blank ('—') option."""
        FormClass = build_component_form(_StrParamWithChoicesComponent)
        choices = FormClass.base_fields["size"].choices
        assert choices[0] == ("", "—")

    def test_required_choice_field_has_no_blank_option(self):
        """Required StrParam with choices should NOT include a leading blank option."""
        FormClass = build_component_form(_RequiredStrParamWithChoicesComponent)
        choices = FormClass.base_fields["size"].choices
        assert choices[0][0] != ""

    def test_choice_values_match_param_choices(self):
        """The non-blank choice values should match the spec's choices list."""
        FormClass = build_component_form(_StrParamWithChoicesComponent)
        choices = FormClass.base_fields["size"].choices
        non_blank_values = [c[0] for c in choices if c[0]]
        assert non_blank_values == ["sm", "md", "lg"]


# ---------------------------------------------------------------------------
# ModelChoiceField queryset
# ---------------------------------------------------------------------------


class TestModelChoiceFieldQueryset:
    """Test that the ModelChoiceField queryset is correctly configured."""

    def test_model_choice_field_has_queryset(self):
        """ModelChoiceField should have a queryset configured."""
        FormClass = build_component_form(UserCardComponent)
        assert FormClass.base_fields["user"].queryset is not None

    @pytest.mark.django_db
    def test_model_choice_field_queryset_limited(self):
        """Queryset should be limited to at most 10 results and remain filterable."""
        from django.contrib.auth import get_user_model

        User = get_user_model()
        # Create 12 users so we can verify the cap.
        for i in range(12):
            User.objects.get_or_create(username=f"formtest_user_{i}")

        FormClass = build_component_form(UserCardComponent)
        field = FormClass.base_fields["user"]
        # Queryset must be unsliced (filterable) but capped at 10 rows.
        assert field.queryset.query.high_mark is None, "Queryset must not be sliced"
        assert field.queryset.count() <= 10

    @pytest.mark.django_db
    def test_model_choice_field_initial_value_when_required(self):
        """When the ModelParam is required, its field should default to the most recent instance."""
        from django.contrib.auth import get_user_model

        from dj_design_system.parameters.model import ModelParam

        User = get_user_model()
        User.objects.create(username="formtest_user_initial_1")
        user2 = User.objects.create(username="formtest_user_initial_2")

        class UserParam(ModelParam):
            class Meta:
                model = "auth.User"
                fields = ["username"]

        class _RequiredUserComponent(TagComponent):
            template_format_str = "<div></div>"
            user = UserParam("A user", required=True)

        FormClass = build_component_form(_RequiredUserComponent)
        field = FormClass.base_fields["user"]

        assert field.initial is not None
        assert field.initial.pk == user2.pk

    @pytest.mark.django_db
    def test_model_choice_field_initial_value_when_optional(self):
        """When the ModelParam is optional, its field should not have an initial default."""
        from django.contrib.auth import get_user_model

        from dj_design_system.parameters.model import ModelParam

        User = get_user_model()
        User.objects.create(username="formtest_user_optional_1")

        class UserParam(ModelParam):
            class Meta:
                model = "auth.User"
                fields = ["username"]

        class _OptionalUserComponent(TagComponent):
            template_format_str = "<div></div>"
            user = UserParam("A user", required=False)

        FormClass = build_component_form(_OptionalUserComponent)
        field = FormClass.base_fields["user"]

        assert field.initial is None


# ---------------------------------------------------------------------------
# Form class name
# ---------------------------------------------------------------------------


class TestBuildComponentFormClass:
    """Test properties of the generated form class itself."""

    def test_form_class_name(self):
        """The generated class should always be named ComponentParametersForm."""
        FormClass = build_component_form(_StrParamComponent)
        assert FormClass.__name__ == "ComponentParametersForm"

    def test_form_is_subclass_of_forms_form(self):
        """The generated class should be a proper Django Form subclass."""
        FormClass = build_component_form(_StrParamComponent)
        assert issubclass(FormClass, forms.Form)

    def test_parameterless_component_yields_empty_form(self):
        """A component with no params should produce a form with no fields."""

        class _NoParamComponent(TagComponent):
            """A component with no parameters."""

            template_format_str = "<div></div>"

        FormClass = build_component_form(_NoParamComponent)
        assert FormClass.base_fields == {}


# ---------------------------------------------------------------------------
# Block component content field
# ---------------------------------------------------------------------------


class TestBlockComponentContentField:
    """Test that BlockComponent subclasses get a content textarea field."""

    def test_content_field_added_for_block_component(self):
        """build_component_form should prepend a content field for BlockComponents."""
        from dj_design_system.components import BlockComponent

        class _SimpleBlockComponent(BlockComponent):
            """A minimal block component."""

            template_format_str = "<div>{content}</div>"

        FormClass = build_component_form(_SimpleBlockComponent)
        assert "content" in FormClass.base_fields

    def test_content_field_is_char_field_with_textarea(self):
        """The content field should use a Textarea widget."""
        from dj_design_system.components import BlockComponent

        class _SimpleBlockComponent(BlockComponent):
            """A minimal block component."""

            template_format_str = "<div>{content}</div>"

        FormClass = build_component_form(_SimpleBlockComponent)
        field = FormClass.base_fields["content"]
        assert isinstance(field, forms.CharField)
        assert isinstance(field.widget, forms.Textarea)

    def test_content_field_is_first(self):
        """The content field should come before declared param fields."""
        from dj_design_system.components import BlockComponent

        class _BlockWithParam(BlockComponent):
            """A block component with an extra param."""

            template_format_str = "<div class='{variant}'>{content}</div>"
            variant = StrParam("Variant style.", required=False)

        FormClass = build_component_form(_BlockWithParam)
        field_names = list(FormClass.base_fields.keys())
        assert field_names[0] == "content"
        assert "variant" in field_names

    def test_tag_component_has_no_content_field(self):
        """Regular TagComponent forms should not include a content field."""
        FormClass = build_component_form(_StrParamComponent)
        assert "content" not in FormClass.base_fields


class _CustomSliderParam(StrParam):
    def get_form_field(self, name: str) -> forms.Field:
        return forms.SlugField(**build_common_field_kwargs(spec=self, name=name))


class TestWave1FormFieldProtocol:
    def test_numeric_bounds_forwarded_to_form_fields(self):
        class BoundedComponent(TagComponent):
            template_format_str = "<div></div>"
            count = IntParam("Count", min_value=0, max_value=10, required=False)
            ratio = FloatParam("Ratio", min_value=0, max_value=1.0, required=False)
            price = DecimalParam(
                "Price", min_value=0, max_value=Decimal("99.99"), required=False
            )

        form_cls = build_component_form(BoundedComponent)
        assert form_cls.base_fields["count"].min_value == 0
        assert form_cls.base_fields["count"].max_value == 10
        assert form_cls.base_fields["ratio"].min_value == 0
        assert form_cls.base_fields["ratio"].max_value == 1.0
        assert form_cls.base_fields["price"].min_value == Decimal(0)
        assert form_cls.base_fields["price"].max_value == Decimal("99.99")

    def test_file_and_image_params_map_to_upload_fields(self):
        class UploadComponent(TagComponent):
            template_format_str = "<div></div>"
            document = FileParam("Document", required=False)
            avatar = ImageParam("Avatar", required=False)

        form_cls = build_component_form(UploadComponent)
        assert isinstance(form_cls.base_fields["document"], forms.FileField)
        assert isinstance(form_cls.base_fields["avatar"], forms.ImageField)

    def test_validators_forwarded_to_form_field(self):
        validator = MinLengthValidator(3)

        class ValidatedComponent(TagComponent):
            template_format_str = "<div></div>"
            code = StrParam("Code", required=False, validators=[validator])

        form_cls = build_component_form(ValidatedComponent)
        assert validator in form_cls.base_fields["code"].validators

    def test_custom_param_get_form_field_override_is_used(self):
        class CustomFieldComponent(TagComponent):
            template_format_str = "<div></div>"
            slug = _CustomSliderParam("Slug", required=False)

        form_cls = build_component_form(CustomFieldComponent)
        assert isinstance(form_cls.base_fields["slug"], forms.SlugField)

    def test_structured_param_field_prepare_value_and_deserialize(self):
        @dataclass(frozen=True)
        class Entry:
            title: str

        class StructuredComponent(TagComponent):
            template_format_str = "<div></div>"
            config = DictParam("Config", required=False)
            entries = ListParam("Entries", required=False)

        form_cls = build_component_form(StructuredComponent)
        entries_field = form_cls.base_fields["entries"]
        prepared = entries_field.prepare_value([Entry(title="Alpha")])
        assert prepared == '[{"title": "Alpha"}]'

        config_field = form_cls.base_fields["config"]
        assert config_field.to_python('{"k": 1}') == {"k": 1}
        with pytest.raises(forms.ValidationError, match="expected JSON object"):
            config_field.to_python("[1, 2]")

    def test_str_param_forwards_strip_and_empty_value_to_char_field(self):
        class StrOptionsComponent(TagComponent):
            template_format_str = "<div></div>"
            raw = StrParam("Raw", required=False, strip=False)
            nullable = StrParam("Nullable", required=False, empty_value=None)
            choice = StrParam("Choice", required=False, choices=["a", "b"])

        form_cls = build_component_form(StrOptionsComponent)
        raw_field = form_cls.base_fields["raw"]
        nullable_field = form_cls.base_fields["nullable"]
        choice_field = form_cls.base_fields["choice"]

        assert isinstance(raw_field, forms.CharField)
        assert raw_field.strip is False
        assert raw_field.clean("  padded  ") == "  padded  "

        assert isinstance(nullable_field, forms.CharField)
        assert nullable_field.strip is True
        assert nullable_field.empty_value is None
        assert nullable_field.clean("   ") is None

        assert isinstance(choice_field, forms.ChoiceField)

    def test_optional_choice_field_deduplicates_explicit_blank_choice(self):
        class BlankChoiceComponent(TagComponent):
            template_format_str = "<div></div>"
            icon = StrParam("Icon", required=False, default="", choices=["", "copy"])

        form_cls = build_component_form(BlankChoiceComponent)
        field = form_cls.base_fields["icon"]
        assert isinstance(field, forms.ChoiceField)
        assert list(field.choices) == [("", "—"), ("copy", "copy")]

    def test_dataclass_sequence_and_json_object_form_round_trip(self):
        @dataclass(frozen=True)
        class MenuItem:
            label: str
            url: str = "/"

        class NavComponent(TagComponent):
            template_format_str = "<div></div>"
            lead = DataclassParam(MenuItem, "Lead item", required=False)
            items = SequenceParam(
                "Nav items",
                item_type=MenuItem,
                required=False,
            )
            metadata = JSONObjectParam("Metadata", required=False)

        form_cls = build_component_form(NavComponent)
        lead_field = form_cls.base_fields["lead"]
        items_field = form_cls.base_fields["items"]
        meta_field = form_cls.base_fields["metadata"]

        lead_json = lead_field.prepare_value(MenuItem(label="Home", url="/home"))
        items_json = items_field.prepare_value((MenuItem(label="Docs", url="/docs"),))
        meta_json = meta_field.prepare_value({"theme": "dark"})

        form = form_cls(
            data={
                "lead": lead_json,
                "items": items_json,
                "metadata": meta_json,
            }
        )
        assert form.is_valid(), form.errors
        assert form.cleaned_data["lead"] == MenuItem(label="Home", url="/home")
        assert form.cleaned_data["items"] == [MenuItem(label="Docs", url="/docs")]
        assert form.cleaned_data["metadata"] == {"theme": "dark"}

        bad_form = form_cls(data={"lead": '{"unknown": 1}'})
        assert not bad_form.is_valid()
        assert "lead" in bad_form.errors

    def test_structured_param_field_preserves_explicit_empty_containers_and_default_dataclasses(
        self,
    ):
        @dataclass(frozen=True)
        class DefaultsConfig:
            theme: str = "light"

        class EmptyStructuredComponent(TagComponent):
            template_format_str = "<div></div>"
            tags = ListParam("Tags", required=False, default=["a"])
            meta = DictParam("Meta", required=False, default={"k": "v"})
            cfg = DataclassParam(DefaultsConfig, "Config", required=False)

        form_cls = build_component_form(EmptyStructuredComponent)
        explicit_empty = form_cls(data={"tags": "[]", "meta": "{}", "cfg": "{}"})
        assert explicit_empty.is_valid(), explicit_empty.errors
        assert explicit_empty.cleaned_data["tags"] == []
        assert explicit_empty.cleaned_data["meta"] == {}
        assert explicit_empty.cleaned_data["cfg"] == DefaultsConfig(theme="light")

        blank_form = form_cls(data={"tags": "", "meta": "   ", "cfg": ""})
        assert blank_form.is_valid(), blank_form.errors
        assert blank_form.cleaned_data["tags"] is None
        assert blank_form.cleaned_data["meta"] is None
        assert blank_form.cleaned_data["cfg"] is None

    def test_wave4_form_field_builders_for_all_new_param_types(self):
        class _Mode(Enum):
            LIGHT = "light"
            DARK = "dark"

        class _Role(models.TextChoices):
            EDITOR = "editor", "Content Editor"
            ADMIN = "admin", "Site Admin"

        class _Level(models.IntegerChoices):
            LOW = 1, "Low Level"
            HIGH = 2, "High Level"

        User = get_user_model()
        User.objects.create(username="wave4_qs_form_user")

        class Wave4Component(TagComponent):
            template_format_str = "<div></div>"
            items = IterableParam("Items", required=False)
            meta = MappingParam("Meta", required=False)
            starts_at = TimeParam("Start", required=False)
            users = QuerySetParam("auth.User", "Users", required=True)
            optional_users = QuerySetParam("auth.User", "Opt users", required=False)
            mode = EnumParam(_Mode, "Mode", required=False)
            role = TextChoicesParam(_Role, "Role", required=False)
            level = IntegerChoicesParam(_Level, "Level", required=False)
            abs_url = URLParam("Absolute", required=False)
            rel_url = URLParam("Relative", allow_relative=True, required=False)

        form_cls = build_component_form(Wave4Component)
        fields = form_cls.base_fields

        assert isinstance(fields["items"], StructuredParamField)
        assert isinstance(fields["meta"], StructuredParamField)
        assert isinstance(fields["starts_at"], forms.TimeField)
        assert fields["starts_at"].widget.input_type == "time"

        assert isinstance(fields["users"], forms.ModelMultipleChoiceField)
        assert fields["users"].queryset.query.high_mark is None
        assert fields["users"].initial is not None
        assert fields["optional_users"].initial is None

        assert isinstance(fields["mode"], forms.TypedChoiceField)
        assert list(fields["mode"].choices) == [
            ("", "—"),
            ("light", "LIGHT"),
            ("dark", "DARK"),
        ]
        assert fields["mode"].prepare_value(_Mode.DARK) == "dark"

        assert isinstance(fields["role"], forms.TypedChoiceField)
        assert list(fields["role"].choices) == [
            ("", "—"),
            ("editor", "Content Editor"),
            ("admin", "Site Admin"),
        ]

        assert isinstance(fields["level"], forms.TypedChoiceField)
        assert list(fields["level"].choices) == [
            ("", "—"),
            ("1", "Low Level"),
            ("2", "High Level"),
        ]
        bound_choices = form_cls(data={"mode": "dark", "role": "editor", "level": "2"})
        assert bound_choices.is_valid(), bound_choices.errors
        assert bound_choices.cleaned_data["mode"] is _Mode.DARK
        assert bound_choices.cleaned_data["role"] is _Role.EDITOR
        assert bound_choices.cleaned_data["role"].label == "Content Editor"
        assert bound_choices.cleaned_data["level"] is _Level.HIGH
        assert bound_choices.cleaned_data["level"].label == "High Level"

        assert isinstance(fields["abs_url"], forms.URLField)
        assert isinstance(fields["rel_url"], forms.CharField)
        assert not isinstance(fields["rel_url"], forms.URLField)

        rejected_ftp = form_cls(data={"abs_url": "ftp://files.example.com"})
        assert not rejected_ftp.is_valid()
        assert "abs_url" in rejected_ftp.errors

        class CustomSchemeComponent(TagComponent):
            template_format_str = "<div></div>"
            endpoint = URLParam("Endpoint", schemes=("https", "sftp"), required=False)
            preset_url = URLParam(
                "Preset",
                choices=["https://a.example", "https://b.example"],
                required=True,
            )
            req_mode = EnumParam(_Mode, "Required mode", required=True)
            req_role = TextChoicesParam(_Role, "Required role", required=True)

        custom_form_cls = build_component_form(CustomSchemeComponent)
        custom_fields = custom_form_cls.base_fields
        assert isinstance(custom_fields["preset_url"], forms.ChoiceField)
        assert list(custom_fields["req_mode"].choices) == [
            ("light", "LIGHT"),
            ("dark", "DARK"),
        ]
        assert list(custom_fields["req_role"].choices) == [
            ("editor", "Content Editor"),
            ("admin", "Site Admin"),
        ]
        assert custom_fields["req_mode"].prepare_value("dark") == "dark"
        assert custom_fields["req_mode"].prepare_value(None) is None

        custom_url_form = custom_form_cls(
            data={"endpoint": "sftp://files.example.com/archive"}
        )
        assert custom_url_form.is_valid(), custom_url_form.errors

    def test_str_and_url_fields_resolve_lazy_empty_value_dynamically(self):
        locale_state = {"fallback": "Fallback", "url": "https://example.com/en"}
        url_resolver = mock.Mock(side_effect=lambda: locale_state["url"])
        lazy_fallback = lazy(lambda: locale_state["fallback"], str)()
        lazy_url = lazy(url_resolver, str)()

        class LazyEmptyComponent(TagComponent):
            template_format_str = "<div></div>"
            label = StrParam(
                "Label",
                required=False,
                empty_value=lazy_fallback,
                validators=[MinLengthValidator(3)],
            )
            href = URLParam(
                "Link",
                required=False,
                empty_value=lazy_url,
            )
            rel = URLParam(
                "Relative",
                required=False,
                allow_relative=True,
                empty_value=_("/fallback/"),
            )

        form_cls = build_component_form(LazyEmptyComponent)
        first = form_cls(data={"label": "", "href": "", "rel": ""})
        assert first.is_valid(), first.errors
        assert first.cleaned_data["label"] == "Fallback"
        assert type(first.cleaned_data["label"]) is str
        assert first.cleaned_data["href"] == "https://example.com/en"
        assert type(first.cleaned_data["href"]) is str
        assert first.cleaned_data["rel"] == "/fallback/"
        assert url_resolver.call_count == 1

        locale_state["fallback"] = "Secours"
        locale_state["url"] = "https://example.com/fr"
        second = form_cls(data={"label": "", "href": "", "rel": ""})
        assert second.is_valid(), second.errors
        assert second.cleaned_data["label"] == "Secours"
        assert second.cleaned_data["href"] == "https://example.com/fr"
        assert url_resolver.call_count == 2
