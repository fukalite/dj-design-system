import datetime
import functools
import io
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum, IntEnum
from types import MappingProxyType
from typing import Any, Optional
from unittest import mock

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files import File
from django.core.files.images import ImageFile
from django.core.validators import EmailValidator
from django.db import models
from django.utils.functional import Promise, lazy
from django.utils.functional import cached_property as django_cached_property
from django.utils.safestring import SafeString, mark_safe
from django.utils.translation import gettext_lazy as _

from dj_design_system import parameters as parameters_module
from dj_design_system.api.serializers import ComponentListSerializer
from dj_design_system.components import TagComponent
from dj_design_system.data import CanvasSpec, ComponentInfo, ParamSpecData
from dj_design_system.forms import build_component_form
from dj_design_system.gallery import GalleryConfig
from dj_design_system.parameters import (
    BaseParam,
    BoolParam,
    DataclassParam,
    DateParam,
    DateTimeParam,
    DecimalParam,
    DictParam,
    EnumParam,
    FieldParam,
    FileParam,
    FloatParam,
    ImageParam,
    IntegerChoicesParam,
    IntParam,
    IterableParam,
    JSONObjectParam,
    JSONParam,
    ListParam,
    MappingParam,
    ModelParam,
    QuerySetParam,
    SequenceParam,
    StrCSSClassParam,
    StrParam,
    TextChoicesParam,
    TimeParam,
    URLParam,
    UUIDParam,
)
from dj_design_system.parameters.base import (
    generate_bool_css_class,
    generate_str_css_class,
)
from dj_design_system.parameters.dataclass import reconstruct_dataclass
from dj_design_system.services import canvas as canvas_service
from dj_design_system.services.gallery_context import (
    ParamTableRowData,
    generate_signature_usage,
)
from dj_design_system.services.registry import ComponentRegistry
from dj_design_system.services.tag_signature import generate_tag_signature


# ---------------------------------------------------------------------------
# Helpers – a plain Python class used as the "model" for non-Django tests.
# ---------------------------------------------------------------------------


class FakeUser:
    """Minimal stub that looks like a user for parameter tests."""

    class _meta:  # noqa: N801
        @staticmethod
        def get_fields():
            return []

    def __init__(self, **kwargs):
        for k, v in kwargs.items():
            setattr(self, k, v)


class FakeUserParam(ModelParam):
    """Concrete ModelParam backed by the plain FakeUser class."""

    class Meta:
        model = FakeUser
        fields = [
            "first_name",
            "last_name",
            "email",
            "is_active",
            "is_superuser",
            "role",
        ]
        bool_css_classes = [("is_active", "active"), "is_superuser"]
        str_css_classes = [("first_name", "name"), "role"]


# ---------------------------------------------------------------------------
# Meta validation
# ---------------------------------------------------------------------------


class TestModelParamMetaValidation:
    def test_missing_model_raises(self):
        with pytest.raises(ValueError, match="must define a 'model'"):

            class BadParam(ModelParam):
                class Meta:
                    model = None
                    fields = ["x"]

    def test_missing_fields_raises(self):
        with pytest.raises(ValueError, match="must define a 'fields'"):

            class BadParam(ModelParam):
                class Meta:
                    model = FakeUser
                    fields = None

    def test_missing_meta_raises(self):
        with pytest.raises(ValueError, match="must define a Meta class"):

            class BadParam(ModelParam):
                pass

    def test_abstract_meta_skips_validation(self):
        """A subclass with Meta.abstract = True skips model/fields validation."""

        class IntermediateParam(ModelParam):
            class Meta:
                abstract = True

        assert issubclass(IntermediateParam, ModelParam)

    def test_bool_css_class_not_in_fields_raises(self):
        with pytest.raises(ValueError, match="bool_css_classes references 'hidden'"):

            class BadParam(ModelParam):
                class Meta:
                    model = FakeUser
                    fields = ["first_name"]
                    bool_css_classes = ["hidden"]

    def test_str_css_class_not_in_fields_raises(self):
        with pytest.raises(ValueError, match="str_css_classes references 'secret'"):

            class BadParam(ModelParam):
                class Meta:
                    model = FakeUser
                    fields = ["first_name"]
                    str_css_classes = [("secret", "s")]

    def test_css_class_tuple_attr_not_in_fields_raises(self):
        with pytest.raises(ValueError, match="bool_css_classes references 'missing'"):

            class BadParam(ModelParam):
                class Meta:
                    model = FakeUser
                    fields = ["email"]
                    bool_css_classes = [("missing", "gone")]

    def test_css_class_validation_skipped_for_all_fields(self):
        """When fields is '__all__', CSS class field validation is deferred to runtime."""

        class AllFieldsParam(ModelParam):
            class Meta:
                model = FakeUser
                fields = "__all__"
                bool_css_classes = ["anything"]

        assert issubclass(AllFieldsParam, ModelParam)

    def test_bool_data_attr_not_in_fields_raises(self):
        with pytest.raises(ValueError, match="bool_data_attrs references 'hidden'"):

            class BadParam(ModelParam):
                class Meta:
                    model = FakeUser
                    fields = ["first_name"]
                    bool_data_attrs = ["hidden"]

    def test_str_data_attr_not_in_fields_raises(self):
        with pytest.raises(ValueError, match="str_data_attrs references 'secret'"):

            class BadParam(ModelParam):
                class Meta:
                    model = FakeUser
                    fields = ["first_name"]
                    str_data_attrs = [("secret", "role")]

    def test_data_attr_validation_skipped_for_all_fields(self):
        class AllFieldsDataAttrParam(ModelParam):
            class Meta:
                model = FakeUser
                fields = "__all__"
                bool_data_attrs = ["anything"]
                str_data_attrs = [("other", "label")]

        assert issubclass(AllFieldsDataAttrParam, ModelParam)


# ---------------------------------------------------------------------------
# Model resolution
# ---------------------------------------------------------------------------


class TestModelResolution:
    def test_resolve_class_reference(self):
        param = FakeUserParam("A user")
        param.__set_name__(None, "user")
        assert param.resolve_model() is FakeUser

    @pytest.mark.django_db
    def test_resolve_string_reference(self):
        """String references are resolved via Django's app registry."""
        from django.conf import settings

        class StringRefParam(ModelParam):
            class Meta:
                model = settings.AUTH_USER_MODEL
                fields = ["email"]

        param = StringRefParam("A user")
        param.__set_name__(None, "user")
        resolved = param.resolve_model()
        assert resolved.__name__ == "User"

    def test_type_is_resolved_model(self):
        param = FakeUserParam("A user")
        assert param.type is FakeUser

    def test_type_labels_name_the_model(self):
        """Params table and API type labels show the model class, not ``any``."""
        param = FakeUserParam("A user")
        param.__set_name__(None, "user")
        row = ParamTableRowData.from_raw(("user", param))
        assert row.type_name == "FakeUser"
        assert ParamSpecData.from_param(param).type_name == "FakeUser"


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


class TestModelParamValidation:
    def test_valid_instance_accepted(self):
        param = FakeUserParam("A user")
        param.__set_name__(None, "user")
        fake = FakeUser(first_name="Ada")
        param.validate(fake)  # should not raise

    def test_invalid_type_rejected(self):
        param = FakeUserParam("A user")
        param.__set_name__(None, "user")
        with pytest.raises(TypeError, match="Expected FakeUser"):
            param.validate("not a user")

    def test_none_value_accepted_when_optional(self):
        param = FakeUserParam("A user", required=False)
        param.__set_name__(None, "user")
        param.validate(None)  # should not raise

    def test_none_value_rejected_when_required(self):
        param = FakeUserParam("A user", required=True)
        param.__set_name__(None, "user")
        with pytest.raises(TypeError, match="Expected FakeUser"):
            param.validate(None)


# ---------------------------------------------------------------------------
# Extra context (flattened attributes)
# ---------------------------------------------------------------------------


class TestGetExtraContext:
    def test_flattens_fields_into_context(self):
        param = FakeUserParam("A user")
        param.__set_name__(None, "user")
        fake = FakeUser(
            first_name="Ada",
            last_name="Lovelace",
            email="ada@example.com",
            is_active=True,
            is_superuser=False,
            role="staff",
        )
        ctx = param.get_extra_context("user", fake)
        assert ctx == {
            "user_first_name": "Ada",
            "user_last_name": "Lovelace",
            "user_email": "ada@example.com",
            "user_is_active": True,
            "user_is_superuser": False,
            "user_role": "staff",
        }

    def test_none_value_returns_empty(self):
        param = FakeUserParam("A user", required=False)
        param.__set_name__(None, "user")
        assert param.get_extra_context("user", None) == {}

    def test_missing_attribute_returns_none(self):
        param = FakeUserParam("A user")
        param.__set_name__(None, "user")
        fake = FakeUser(first_name="Ada")  # missing last_name, email, is_active
        ctx = param.get_extra_context("user", fake)
        assert ctx["user_last_name"] is None
        assert ctx["user_email"] is None


# ---------------------------------------------------------------------------
# CSS classes
# ---------------------------------------------------------------------------


class TestGetCSSClasses:
    def test_bool_css_tuple(self):
        param = FakeUserParam("A user")
        param.__set_name__(None, "user")
        fake = FakeUser(is_active=True, is_superuser=False, first_name="", role="")
        classes = param.get_css_classes("user", fake)
        assert "user-active" in classes
        assert "user-is-superuser" not in classes

    def test_bool_css_string(self):
        param = FakeUserParam("A user")
        param.__set_name__(None, "user")
        fake = FakeUser(is_active=False, is_superuser=True, first_name="", role="")
        classes = param.get_css_classes("user", fake)
        assert "user-is-superuser" in classes
        assert "user-active" not in classes

    def test_str_css_tuple(self):
        param = FakeUserParam("A user")
        param.__set_name__(None, "user")
        fake = FakeUser(
            is_active=False, is_superuser=False, first_name="Andrew", role=""
        )
        classes = param.get_css_classes("user", fake)
        assert "user-name-Andrew" in classes

    def test_str_css_string(self):
        param = FakeUserParam("A user")
        param.__set_name__(None, "user")
        fake = FakeUser(
            is_active=False, is_superuser=False, first_name="", role="Employee"
        )
        classes = param.get_css_classes("user", fake)
        assert "user-role-Employee" in classes

    def test_str_css_empty_value_skipped(self):
        param = FakeUserParam("A user")
        param.__set_name__(None, "user")
        fake = FakeUser(is_active=False, is_superuser=False, first_name="", role="")
        classes = param.get_css_classes("user", fake)
        assert not any(c.startswith("user-name") for c in classes)
        assert not any(c.startswith("user-role") for c in classes)

    def test_none_value_returns_empty(self):
        param = FakeUserParam("A user", required=False)
        param.__set_name__(None, "user")
        assert param.get_css_classes("user", None) == []

    def test_full_example_from_spec(self):
        """Reproduce the example from the feature spec."""
        param = FakeUserParam("A user")
        param.__set_name__(None, "user")
        fake = FakeUser(
            is_active=True,
            is_superuser=True,
            first_name="Andrew",
            role="Employee",
        )
        classes = param.get_css_classes("user", fake)
        assert classes == [
            "user-active",
            "user-is-superuser",
            "user-name-Andrew",
            "user-role-Employee",
        ]


# ---------------------------------------------------------------------------
# Docstring
# ---------------------------------------------------------------------------


class TestModelParamDocstring:
    def test_required_param_docstring(self):
        param = FakeUserParam("The user")
        param.__set_name__(None, "user")
        doc = param.docstring()
        assert doc == "user: FakeUser - The user"

    def test_optional_param_docstring(self):
        param = FakeUserParam("The user", required=False)
        param.__set_name__(None, "user")
        doc = param.docstring()
        assert doc == "user: Optional[FakeUser] - The user"


# ---------------------------------------------------------------------------
# Base BaseParam hooks (default behaviour)
# ---------------------------------------------------------------------------


class TestBaseParamHooks:
    """The base BaseParam's hooks should return empty structures."""

    def test_get_extra_context_empty(self):
        param = StrParam("Some string")
        param.__set_name__(None, "foo")
        assert param.get_extra_context("foo", "bar") == {}

    def test_get_css_classes_empty(self):
        param = StrParam("Some string")
        param.__set_name__(None, "foo")
        assert param.get_css_classes("foo", "bar") == []


# ---------------------------------------------------------------------------
# has_been_set
# ---------------------------------------------------------------------------


class TestHasBeenSet:
    def _make_component_class(self):
        class MyComponent(TagComponent):
            template_format_str = "<div>{title}</div>"
            title = StrParam("A title", required=False)
            subtitle = StrParam("A subtitle", required=False, default="default-sub")

        return MyComponent

    def test_returns_false_before_param_is_set(self):
        MyComponent = self._make_component_class()
        comp = MyComponent()
        assert MyComponent.title.has_been_set(comp) is False

    def test_returns_true_after_param_is_set(self):
        MyComponent = self._make_component_class()
        comp = MyComponent(title="Hello")
        assert MyComponent.title.has_been_set(comp) is True

    def test_default_does_not_count_as_set(self):
        """A param with a default value is not considered explicitly set."""
        MyComponent = self._make_component_class()
        comp = MyComponent()
        assert MyComponent.subtitle.has_been_set(comp) is False

    def test_independent_instances_are_tracked_separately(self):
        """Setting a param on one instance does not affect another."""
        MyComponent = self._make_component_class()
        comp_a = MyComponent(title="Set")
        comp_b = MyComponent()
        assert MyComponent.title.has_been_set(comp_a) is True
        assert MyComponent.title.has_been_set(comp_b) is False

    def test_validate_params_can_detect_mutually_exclusive_params(self):
        """has_been_set enables validate_params to enforce mutual exclusion."""

        class ExclusiveComponent(TagComponent):
            template_format_str = "<div>{foo}{bar}</div>"
            foo = StrParam("Foo param", required=False)
            bar = StrParam("Bar param", required=False)

            def validate_params(self):
                if type(self).foo.has_been_set(self) and type(self).bar.has_been_set(
                    self
                ):
                    raise ValueError("Cannot set both 'foo' and 'bar'.")

        with pytest.raises(ValueError, match="Cannot set both 'foo' and 'bar'."):
            ExclusiveComponent(foo="a", bar="b")

        # Setting only one should not raise
        ExclusiveComponent(foo="a")
        ExclusiveComponent(bar="b")

    def test_component_param_has_been_set(self):
        class MyComponent(TagComponent):
            template_format_str = "<div></div>"
            title = StrParam("A title", required=False)
            subtitle = StrParam("A subtitle", required=False, default="sub")

        comp = MyComponent(title="Hello")
        assert comp.param_has_been_set("title") is True
        assert comp.param_has_been_set("subtitle") is False

    def test_param_with_false_value_does_not_fall_back_to_default(self):
        class MyComponent(TagComponent):
            template_format_str = ""
            is_active = BoolParam("Active?", required=False, default=True)

        comp = MyComponent(is_active=False)
        assert comp.is_active is False


class TestCssClassHelpers:
    def test_generate_bool_css_class_normalizes_underscore_to_hyphen(self):
        assert generate_bool_css_class("is_superuser", True) == ["is-superuser"]

    def test_generate_str_css_class_normalizes_underscore_to_hyphen(self):
        assert generate_str_css_class("hover_dark") == ["hover-dark"]


# ---------------------------------------------------------------------------
# Integration: ModelParam inside a component
# ---------------------------------------------------------------------------


class TestModelParamInComponent:
    def test_component_renders_with_model_context(self):
        class CardComponent(TagComponent):
            template_format_str = "<div class='{classes}'>{person_first_name}</div>"
            person = FakeUserParam("A person")

        fake = FakeUser(
            first_name="Ada",
            last_name="Lovelace",
            email="ada@example.com",
            is_active=True,
            is_superuser=False,
            role="",
        )
        card = CardComponent(person=fake)
        html = card.render()
        assert "Ada" in html
        assert "person-active" in html

    def test_component_classes_include_model_css(self):
        class CardComponent(TagComponent):
            template_format_str = "<div class='{classes}'>hi</div>"
            person = FakeUserParam("A person")

        fake = FakeUser(
            first_name="Bob",
            last_name="Smith",
            email="bob@example.com",
            is_active=True,
            is_superuser=True,
            role="Admin",
        )
        card = CardComponent(person=fake)
        classes = card.get_classes_string()
        assert "person-active" in classes
        assert "person-is-superuser" in classes
        assert "person-name-Bob" in classes
        assert "person-role-Admin" in classes


# ---------------------------------------------------------------------------
# Integration: UserParam + UserCardComponent (requires Django DB)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestUserCardComponent:
    def test_render_active_user(self):
        from django.contrib.auth import get_user_model

        from example_project.demo_components.components.user_card import (
            UserCardComponent,
        )

        User = get_user_model()
        user = User(
            first_name="Ada",
            last_name="Lovelace",
            email="ada@example.com",
            is_active=True,
        )
        card = UserCardComponent(user=user)
        html = card.render()
        assert "Ada" in html
        assert "Lovelace" in html
        assert "ada@example.com" in html
        assert "user-active" in html

    def test_render_inactive_user(self):
        from django.contrib.auth import get_user_model

        from example_project.demo_components.components.user_card import (
            UserCardComponent,
        )

        User = get_user_model()
        user = User(
            first_name="Bob",
            last_name="Smith",
            email="bob@example.com",
            is_active=False,
        )
        card = UserCardComponent(user=user)
        html = card.render()
        assert "Bob" in html
        assert "user-active" not in html

    def test_user_parameter_rejects_non_user(self):
        from dj_design_system.parameters.user import UserParam

        param = UserParam("A user")
        param.__set_name__(None, "user")
        with pytest.raises(TypeError, match="Expected User"):
            param.validate("not a user")


# ---------------------------------------------------------------------------
# FieldParam
# ---------------------------------------------------------------------------


class HTMLRenderable:
    """Minimal stub that exposes __html__ like a Django BoundField."""

    def __init__(self, html: str):
        self._html = html

    def __html__(self) -> str:
        return self._html


class TestFieldParamValidation:
    def _make_param(self, **kwargs):
        param = FieldParam("A bound field", **kwargs)
        param.__set_name__(None, "field")
        return param

    def test_html_renderable_is_accepted(self):
        """An object with __html__ passes validation without raising."""
        param = self._make_param()
        param.validate(HTMLRenderable("<input>"))  # must not raise

    def test_none_is_rejected_when_required(self):
        param = self._make_param(required=True)
        with pytest.raises(TypeError, match="HTML-renderable"):
            param.validate(None)

    def test_none_is_accepted(self):
        param = self._make_param(required=False)
        param.validate(None)

    def test_plain_string_is_rejected(self):
        """A plain string has no __html__ method and must be rejected."""
        param = self._make_param()
        with pytest.raises(TypeError, match="__html__"):
            param.validate("<input>")

    def test_integer_is_rejected(self):
        """An integer has no __html__ and must be rejected."""
        param = self._make_param()
        with pytest.raises(TypeError, match="int"):
            param.validate(42)

    def test_error_message_names_the_bad_type(self):
        """The TypeError message includes the actual type name for debugging."""

        class NotAField:
            pass

        param = self._make_param()
        with pytest.raises(TypeError, match="NotAField"):
            param.validate(NotAField())


class TestFieldParamType:
    def test_type_is_object(self):
        """FieldParam.type is ``object`` (duck-typed, not a specific class)."""
        assert FieldParam.type is object


class TestFieldParamDocstring:
    def test_docstring_with_description(self):
        param = FieldParam("The form field")
        param.__set_name__(None, "field")
        assert param.docstring() == "field: HTML-renderable - The form field"

    def test_docstring_optional_with_description(self):
        param = FieldParam("The form field", required=False)
        param.__set_name__(None, "field")
        assert param.docstring() == "field: Optional[HTML-renderable] - The form field"

    def test_docstring_without_description(self):
        param = FieldParam()
        param.__set_name__(None, "widget")
        assert param.docstring() == "widget: HTML-renderable"

    def test_field_param_exported_from_parameters_package(self):
        assert parameters_module.FieldParam is FieldParam
        assert "FieldParam" in parameters_module.__all__


class TestFieldParamInComponent:
    def test_component_renders_with_html_renderable(self):
        """FieldParam integrates with TagComponent and embeds the HTML output."""

        class FormComponent(TagComponent):
            template_format_str = "<div class='{classes}'>{field}</div>"
            field = FieldParam("A bound field")

        renderable = HTMLRenderable("<input type='text'>")
        comp = FormComponent(field=renderable)
        html = comp.render()
        assert "<input type='text'>" in html

    def test_component_rejects_plain_string_at_construction(self):
        """Passing a plain string to a FieldParam component raises TypeError."""

        class FormComponent(TagComponent):
            template_format_str = "<div>{field}</div>"
            field = FieldParam("A bound field")

        with pytest.raises(TypeError, match="__html__"):
            FormComponent(field="<input>")


# ---------------------------------------------------------------------------
# BaseParam.validate — error branches
# ---------------------------------------------------------------------------


class TestBaseParamValidate:
    def test_wrong_type_raises(self):
        p = StrParam("test")
        p.name = "p"
        with pytest.raises(TypeError, match="Expected.*str"):
            p.validate(123)

    def test_empty_choices_raises(self):
        p = StrParam("test")
        p.name = "p"
        p.choices = []
        with pytest.raises(ValueError, match="Choices must not be empty"):
            p.validate("anything")

    def test_wrong_choice_raises(self):
        p = StrParam("test", choices=["a", "b"])
        p.name = "p"
        with pytest.raises(ValueError, match="Expected one of"):
            p.validate("c")

    def test_union_type_support(self):
        from dj_design_system.parameters.base import BaseParam

        class MyUnionParam(BaseParam):
            type = str | int

        param = MyUnionParam("union param")
        param.name = "my_union"

        # Valid values
        param.validate("hello")
        param.validate(123)

        # Invalid value
        with pytest.raises(TypeError, match=r"Expected str \| int but got float"):
            param.validate(1.5)

        assert "str | int" in param.docstring()
        assert "str | int" in str(param)

    def test_default_is_validated(self):
        with pytest.raises(TypeError, match="Expected str but got int"):
            StrParam("desc", required=False, default=123)

    def test_required_true_with_explicit_none_default_raises(self):
        # When required=True, an explicit default=None should fail validation
        # because None is not a str.
        with pytest.raises(TypeError, match="Expected str but got NoneType"):
            StrParam("desc", required=True, default=None)


# ---------------------------------------------------------------------------
# BaseParam.docstring and __str__
# ---------------------------------------------------------------------------


class TestBaseParamDocstring:
    def test_required_param(self):
        p = StrParam("my description")
        p.name = "my_param"
        result = p.docstring()
        assert "my_param: str" in result
        assert "my description" in result

    def test_optional_with_default(self):
        p = StrParam("my description", required=False, default="hello")
        p.name = "my_param"
        result = p.docstring()
        assert "Optional[str]" in result
        assert "default: hello" in result

    def test_no_description(self):
        p = StrParam(required=False)
        p.name = "my_param"
        result = p.docstring()
        assert "my_param" in result
        assert " - " not in result

    def test_str_representation(self):
        p = StrParam("test")
        p.name = "my_param"
        assert "my_param" in str(p)
        assert "str" in str(p)


# ---------------------------------------------------------------------------
# Standard Params
# ---------------------------------------------------------------------------


class TestStandardParams:
    @pytest.mark.parametrize(
        "param_class, valid_value, invalid_value, expected_type_name",
        [
            (IntParam, 42, "42", "int"),
            (FloatParam, 3.14, "3.14", "float"),
            (DecimalParam, Decimal("3.14"), 3.14, "Decimal"),
            (DateParam, datetime.date(2023, 1, 1), "2023-01-01", "date"),
            (
                DateTimeParam,
                datetime.datetime(2023, 1, 1, 12, 0),
                "2023-01-01T12:00",
                "datetime",
            ),
            (FileParam, File(io.BytesIO(b"test"), name="test.txt"), "test.txt", "File"),
            (
                ImageParam,
                ImageFile(io.BytesIO(b"test"), name="test.png"),
                "test.png",
                "ImageFile",
            ),
            (DictParam, {"a": 1}, '{"a": 1}', "dict"),
            (ListParam, [1, 2, 3], "[1, 2, 3]", "list"),
            (UUIDParam, uuid.uuid4(), "123e4567-e89b-12d3-a456-426614174000", "UUID"),
        ],
    )
    def test_standard_param_validation(
        self, param_class, valid_value, invalid_value, expected_type_name
    ):
        param = param_class("A param")
        param.name = "my_param"

        # Valid value should not raise
        param.validate(valid_value)

        # Invalid value should raise TypeError
        with pytest.raises(TypeError, match=f"Expected {expected_type_name} but got"):
            param.validate(invalid_value)

        # Check __str__ and docstring formatting
        assert expected_type_name in str(param)
        assert expected_type_name in param.docstring()


class TestTupleTypeParams:
    def test_json_param_validation(self):
        param = JSONParam("JSON data")
        param.name = "my_json"

        param.validate({"a": 1})
        param.validate([1, 2, 3])
        param.validate("string")
        param.validate(42)
        param.validate(3.14)
        param.validate(True)

        with pytest.raises(
            TypeError,
            match=r"Expected dict \| list \| str \| int \| float \| bool but got NoneType",
        ):
            param.validate(None)

        with pytest.raises(
            TypeError,
            match=r"Expected dict \| list \| str \| int \| float \| bool but got object",
        ):
            param.validate(object())

    def test_json_param_optional_accepts_none(self):
        param = JSONParam("JSON data", required=False)
        param.name = "my_json"
        param.validate(None)

    def test_json_param_docstring(self):
        param = JSONParam("JSON data")
        param.name = "my_json"
        doc = param.docstring()
        assert "my_json: dict | list | str | int | float | bool - JSON data" in doc

    def test_json_param_str(self):
        param = JSONParam("JSON data")
        param.name = "my_json"
        assert "of type dict | list | str | int | float | bool" in str(param)


class TestParamHtmlAttributes:
    def test_attr_string(self):
        param = StrParam("Test", attr="data-test")
        attrs = param.get_html_attributes("my_param", "value")
        assert attrs == {"data-test": "value"}

    def test_attr_bool(self):
        param = StrParam("Test", attr=True)
        attrs = param.get_html_attributes("my_long_param", "value")
        assert attrs == {"my-long-param": "value"}

    def test_data_attr_string(self):
        param = StrParam("Test", data_attr="test")
        attrs = param.get_html_attributes("my_param", "value")
        assert attrs == {"data-test": "value"}

    def test_data_attr_bool(self):
        param = StrParam("Test", data_attr=True)
        attrs = param.get_html_attributes("my_long_param", "value")
        assert attrs == {"data-my-long-param": "value"}

    def test_attr_and_data_attr(self):
        param = StrParam("Test", attr="aria-label", data_attr=True)
        attrs = param.get_html_attributes("my_param", "value")
        assert attrs == {"aria-label": "value", "data-my-param": "value"}

    def test_blank_and_none_values_omitted_by_default(self):
        param = StrParam("Test", required=False, attr="title", data_attr="label")
        assert param.get_html_attributes("title", None) == {}
        assert param.get_html_attributes("title", "") == {}
        assert param.get_html_attributes("title", "   ") == {}

    def test_allow_empty_attr_emits_empty_string_but_omits_none(self):
        param = StrParam(
            "Alt text",
            required=False,
            attr="alt",
            allow_empty_attr=True,
        )
        assert param.get_html_attributes("alt", "") == {"alt": ""}
        assert param.get_html_attributes("alt", None) == {}

    def test_zero_and_false_are_not_treated_as_empty_attrs(self):
        int_param = IntParam("Count", data_attr="count", allow_empty_attr=True)
        bool_param = BoolParam("Open", data_attr="open")
        assert int_param.allow_empty_attr is True
        assert int_param.get_html_attributes("count", 0) == {"data-count": 0}
        assert bool_param.get_html_attributes("open", False) == {"data-open": False}

    def test_format_html_attributes_escapes_and_applies_attr_style(self):
        str_param = StrParam("Title", attr="title", required=False)
        assert str_param.format_html_attributes("title", 'A "quote"') == (
            'title="A &quot;quote&quot;"'
        )
        assert str_param.format_html_attributes("title", "") == ""
        assert str_param.format_html_attributes("title", None) == ""

        bool_param = BoolParam("Disabled", attr="disabled", attr_style="boolean")
        assert bool_param.format_html_attributes("disabled", True) == "disabled"
        assert bool_param.format_html_attributes("disabled", False) == ""

        bool_str_param = BoolParam("Open", data_attr="open", attr_style="string")
        assert bool_str_param.format_html_attributes("open", False) == (
            'data-open="false"'
        )


class _RichTextStub:
    def __init__(self, source: str) -> None:
        self.source = source


class _RichTextStrParam(StrParam):
    type = (str, _RichTextStub)


class TestStrParamNormalisation:
    def test_strip_trims_whitespace_on_assignment_default_and_choices(self):
        param = StrParam("Label", default="  hello  ", choices=["  hello  ", "world "])
        assert param.default == "hello"
        assert param.choices == ["hello", "world"]

        class GreetingComponent(TagComponent):
            template_format_str = "<span>{label}</span>"
            label = StrParam("Label")

        comp = GreetingComponent(label="  Ada  ")
        assert comp.label == "Ada"

    def test_strip_false_preserves_leading_and_trailing_whitespace(self):
        class CodeComponent(TagComponent):
            template_format_str = "<pre>{code}</pre>"
            code = StrParam("Code", strip=False)

        comp = CodeComponent(code="  indented\n")
        assert comp.code == "  indented\n"

    def test_strip_preserves_safe_string_instances(self):
        class MarkupComponent(TagComponent):
            template_format_str = "<div>{body}</div>"
            body = StrParam("Body")

        trimmed = MarkupComponent(body=mark_safe("  <strong>Hi</strong>  "))
        assert trimmed.body == "<strong>Hi</strong>"
        assert isinstance(trimmed.body, SafeString)

        untrimmed = MarkupComponent(body=mark_safe("<em>Ok</em>"))
        assert untrimmed.body == "<em>Ok</em>"
        assert isinstance(untrimmed.body, SafeString)

    def test_required_rejects_empty_and_whitespace_strings_by_default(self):
        class LabelComponent(TagComponent):
            template_format_str = "<span>{label}</span>"
            label = StrParam("Label", required=True)

        with pytest.raises(ValueError, match="Value must not be blank"):
            LabelComponent(label="")
        with pytest.raises(ValueError, match="Value must not be blank"):
            LabelComponent(label="   ")
        with pytest.raises(ValueError, match="Value must not be blank"):
            StrParam("Label", required=True, default="")
        with pytest.raises(ValueError, match="Value must not be blank"):
            StrParam("Label", required=True, choices=["", "a"])
        with pytest.raises(TypeError, match="Expected str but got NoneType"):
            LabelComponent(label=None)

    def test_required_with_allow_blank_true_accepts_blank_values(self):
        class OptionalBlankComponent(TagComponent):
            template_format_str = "<span>{label}</span>"
            label = StrParam("Label", required=True, allow_blank=True)
            raw = StrParam(
                "Raw",
                required=True,
                strip=False,
                allow_blank=True,
                default="   ",
            )

        comp = OptionalBlankComponent(label="   ")
        assert comp.label == ""
        assert comp.raw == "   "

    def test_optional_defaults_allow_blank_true_and_empty_string_empty_value(self):
        class NoteComponent(TagComponent):
            template_format_str = "<span>{note}</span>"
            note = StrParam("Note", required=False, default="")

        comp = NoteComponent(note="   ")
        assert comp.note == ""

    def test_optional_empty_value_none_converts_blank_to_none(self):
        param = StrParam("Title", required=False, empty_value=None, default="")
        assert param.default is None

        class TitleComponent(TagComponent):
            template_format_str = "<span>{title}</span>"
            title = StrParam("Title", required=False, empty_value=None)

        assert TitleComponent(title="").title is None
        assert TitleComponent(title="   ").title is None

    def test_optional_strip_false_with_empty_value_none_preserves_spaces(self):
        class RawComponent(TagComponent):
            template_format_str = "<pre>{text}</pre>"
            text = StrParam("Text", required=False, strip=False, empty_value=None)

        assert RawComponent(text="").text is None
        assert RawComponent(text="   ").text == "   "

    def test_optional_allow_blank_false_allows_none_but_rejects_blank(self):
        class StrictOptionalComponent(TagComponent):
            template_format_str = "<span>{code}</span>"
            code = StrParam("Code", required=False, allow_blank=False)

        assert StrictOptionalComponent(code=None).code is None
        with pytest.raises(ValueError, match="Value must not be blank"):
            StrictOptionalComponent(code="")
        with pytest.raises(ValueError, match="Value must not be blank"):
            StrictOptionalComponent(code="   ")

    def test_invalid_empty_value_type_raises_type_error(self):
        with pytest.raises(TypeError, match="Expected str or None for empty_value"):
            StrParam("Title", required=False, empty_value=123)  # type: ignore[arg-type]

    def test_widened_type_subclass_accepts_non_str_without_strip_error(self):
        class ArticleComponent(TagComponent):
            template_format_str = "<div>{body}</div>"
            body = _RichTextStrParam("Body")

        rich = _RichTextStub("<p>Hello</p>")
        comp = ArticleComponent(body=rich)
        assert comp.body is rich
        assert ArticleComponent(body="  plain  ").body == "plain"
        with pytest.raises(ValueError, match="Value must not be blank"):
            ArticleComponent(body="   ")

    def test_str_css_class_param_remains_compatible(self):
        with pytest.warns(DeprecationWarning, match="StrCSSClassParam is deprecated"):
            param = StrCSSClassParam("Size", choices=[" sm ", "lg"])
        assert param.choices == ["sm", "lg"]

    def test_accepts_gettext_lazy_in_str_url_choices_and_serialize(self):
        class BadgeComponent(TagComponent):
            template_format_str = "<span>{label}</span>"
            label = StrParam("Badge text")
            href = URLParam("Link", required=False)
            status = TextChoicesParam(_ArticleStatus, required=False)

        badge = BadgeComponent(
            label=_("  New  "),
            href=_("https://example.com/news"),
            status=_("draft"),
        )
        assert badge.label == "New"
        assert type(badge.label) is str
        assert badge.href == "https://example.com/news"
        assert badge.status is _ArticleStatus.DRAFT

        assert StrParam("Label").serialize(_("  New  ")) == "New"
        assert URLParam("Link").serialize(_("https://example.com")) == (
            "https://example.com"
        )
        assert StrParam("Label").format_for_template("label", _("New")) == '"New"'
        assert (
            StrParam("Note", required=False, empty_value=None).format_for_template(
                "note", _("   ")
            )
            == '"   "'
        )
        nested = lazy(lambda: _("  Nested  "), str)()
        assert BadgeComponent(label=nested).label == "Nested"
        assert TextChoicesParam(_ArticleStatus).deserialize(_("draft")) is (
            _ArticleStatus.DRAFT
        )
        assert (
            TextChoicesParam(_ArticleStatus, required=False).deserialize(_("   "))
            is None
        )

        with pytest.raises(ValueError, match="Value must not be blank"):
            BadgeComponent(label=_("   "))
        with pytest.raises(ValueError, match="Enter a valid URL"):
            BadgeComponent(label=_("New"), href=_("not-a-url"))

    def test_rejects_non_string_promises_across_assignment_default_and_empty_value(
        self,
    ):
        lazy_int = lazy(lambda: 123, int)()
        lazy_none = lazy(lambda: None, type(None))()
        lazy_list = lazy(lambda: [1, 2], list)()

        class StrictBadge(TagComponent):
            template_format_str = "<span>{label}</span>"
            label = StrParam("Label")
            opt_empty = StrParam("Opt", required=False, empty_value=lazy_int)
            bad_default = StrParam("Bad", default=lazy_int)

        with pytest.raises(TypeError, match="Expected str but got int"):
            StrictBadge(label=lazy_int)
        with pytest.raises(TypeError, match="Expected str but got NoneType"):
            StrictBadge(label=lazy_none)
        with pytest.raises(TypeError, match="Expected str but got list"):
            StrictBadge(label=lazy_list)
        with pytest.raises(TypeError, match="Expected str but got int"):
            StrictBadge(label="ok", opt_empty="")
        with pytest.raises(TypeError, match="Expected str but got int"):
            getattr(StrictBadge(label="ok"), "bad_default")

        cycle_ref: list[Any] = []
        self_cycle = lazy(lambda: cycle_ref[0], str)()
        cycle_ref.append(self_cycle)
        with pytest.raises(ValueError, match="Cyclic Promise"):
            StrictBadge(label=self_cycle)

        pair_ref: list[Any] = []
        first_cycle = lazy(lambda: pair_ref[1], str)()
        second_cycle = lazy(lambda: pair_ref[0], str)()
        pair_ref.extend([first_cycle, second_cycle])
        with pytest.raises(ValueError, match="Cyclic Promise"):
            StrictBadge(label=first_cycle)

        class _PlainPromise(Promise):
            def __str__(self) -> str:
                return "plain-promise"

        assert StrictBadge(label=_PlainPromise()).label == "plain-promise"

    def test_lazy_default_and_empty_value_evaluate_in_active_locale_and_cache_per_instance(
        self,
    ):
        locale_state = {"default": "  New  ", "empty": "None"}
        default_resolver = mock.Mock(side_effect=lambda: locale_state["default"])
        empty_resolver = mock.Mock(side_effect=lambda: locale_state["empty"])
        validator = mock.Mock()
        lazy_default = lazy(default_resolver, str)()
        lazy_empty = lazy(empty_resolver, str)()

        class LocalisedBadge(TagComponent):
            template_format_str = "<span class='{classes}' {attrs}>{label}</span>"
            label = StrParam(
                "Label",
                required=False,
                default=lazy_default,
                css_class=True,
                attr="title",
                validators=[validator],
            )
            fallback = StrParam(
                "Fallback",
                required=False,
                default="",
                empty_value=lazy_empty,
            )

        assert default_resolver.call_count == 0
        assert empty_resolver.call_count == 0
        assert isinstance(LocalisedBadge.label.default, Promise)
        assert isinstance(LocalisedBadge.fallback.default, Promise)

        first = LocalisedBadge()
        rendered_first = first.render()
        assert first.label == "New"
        assert first.fallback == "None"
        assert 'title="New"' in rendered_first
        assert default_resolver.call_count == 1
        assert validator.call_count == 1

        locale_state["default"] = "Nouveau"
        locale_state["empty"] = "Aucun"
        second = LocalisedBadge()
        assert second.label == "Nouveau"
        assert second.fallback == "Aucun"
        assert LocalisedBadge(fallback="   ").fallback == "Aucun"
        assert default_resolver.call_count == 2

        padded_empty_resolver = mock.Mock(return_value="  pad  ")
        blank_empty_resolver = mock.Mock(return_value="")

        class EmptyFallbackDefaults(TagComponent):
            template_format_str = "<span>{padded}{blank}</span>"
            padded = StrParam(
                "Padded",
                required=False,
                default="",
                empty_value=lazy(padded_empty_resolver, str)(),
            )
            blank = StrParam(
                "Blank",
                required=False,
                default="",
                empty_value=lazy(blank_empty_resolver, str)(),
            )

        empty_comp = EmptyFallbackDefaults()
        assert empty_comp.padded == "  pad  "
        assert empty_comp.blank == ""
        assert padded_empty_resolver.call_count == 1
        assert blank_empty_resolver.call_count == 1

        class InvalidDefaults(TagComponent):
            template_format_str = "<span>{strict}{href}</span>"
            strict = StrParam("Strict", default=_("   "), allow_blank=False)
            href = URLParam("Href", default=_("not-a-url"))

        with pytest.raises(ValueError, match="Value must not be blank"):
            getattr(InvalidDefaults(), "strict")
        with pytest.raises(ValueError, match="Enter a valid URL"):
            getattr(InvalidDefaults(), "href")
        with pytest.raises(ValueError, match="Cannot specify both"):
            StrParam("Dup", default=_("New"), default_factory=lambda: "x")

    def test_promise_html_attrs_css_classes_and_resolve_default_metadata(self):
        attr_param = StrParam("Title", attr="title", css_class=True, required=False)
        assert attr_param.get_html_attributes("title", _("   ")) == {}
        assert attr_param.format_html_attributes("title", _("   ")) == ""
        assert attr_param.get_html_attributes("title", _("Hello")) == {"title": "Hello"}
        assert type(attr_param.get_html_attributes("title", _("Hello"))["title"]) is str
        assert attr_param.get_css_classes("title", _("hero_card")) == ["hero-card"]
        assert attr_param.get_css_classes("title", _("")) == []
        assert (
            StrParam("Title", css_class="has-title", required=False).get_css_classes(
                "title", _("")
            )
            == []
        )

        trimmed = StrParam("Label", required=False, default=_("  New  "))
        assert trimmed.resolve_default() == "New"
        assert trimmed.docstring() == ": Optional[str] (default: New) - Label"

        blank_none = StrParam(
            "Note", required=False, default=_("   "), empty_value=None
        )
        assert blank_none.resolve_default() is None
        assert "(default:" not in blank_none.docstring()
        row = ParamTableRowData.from_raw(("note", blank_none))
        assert row.has_default is False

        choices_param = TextChoicesParam(
            _ArticleStatus, required=False, default=_("draft")
        )
        assert choices_param.resolve_default() is _ArticleStatus.DRAFT

        class LazyMetaBadge(TagComponent):
            template_format_str = "<span>{label}</span>"
            label = StrParam("Label", required=False, default=_("  New  "))
            note = StrParam("Note", required=False, default=_("   "), empty_value=None)
            status = TextChoicesParam(
                _ArticleStatus, required=False, default=_("draft")
            )

        info = ComponentInfo(
            component_class=LazyMetaBadge,
            name="lazy_meta_badge",
            app_label="test_app",
            relative_path="lazy_meta_badge",
        )
        info.__dict__["gallery_config"] = GalleryConfig(
            canvas_template="<span>{{ label }}|{{ note|default:'empty' }}|{{ status.label }}</span>"
        )
        spec_note = ParamSpecData.from_param(LazyMetaBadge.note)
        assert spec_note.default is None
        assert ParamTableRowData.from_raw(("note", spec_note)).has_default is False
        assert ParamSpecData.from_param(LazyMetaBadge.status).default is (
            _ArticleStatus.DRAFT
        )

        serialized = ComponentListSerializer([info]).data[0]["parameters"]
        assert serialized["label"]["default"] == "New"
        assert serialized["note"]["default"] is None
        assert serialized["status"]["default"] == "draft"

        sig = generate_tag_signature(LazyMetaBadge)
        assert 'label="New"' in sig.maximal
        assert 'note="bar"' in sig.maximal
        assert 'note="   "' not in sig.maximal

        form_cls = build_component_form(LazyMetaBadge)
        bound = form_cls(data={"label": "New"})
        assert bound.is_valid()
        usage = generate_signature_usage(
            bound,
            {"label": "New"},
            LazyMetaBadge.get_params(),
            LazyMetaBadge,
            info,
        )
        assert usage is not None
        assert "label=" not in usage.minimal

        registry = ComponentRegistry()
        registry._components.append(info)
        rendered = canvas_service.render_component(
            CanvasSpec(component_name=info.qualified_name),
            registry,
            raise_errors=True,
        )
        assert rendered.strip() == "<span>New|empty|Draft Article</span>"

    def test_preserves_safe_string_for_lazy_safe_values(self):
        class SafeBadge(TagComponent):
            template_format_str = "<span>{label}</span>"
            label = StrParam("Label")

        marked = mark_safe(_("  <b>New</b>  "))
        comp = SafeBadge(label=marked)
        assert isinstance(comp.label, SafeString)
        assert comp.label == "<b>New</b>"

        lazy_safe = lazy(mark_safe, SafeString)("  <em>Hi</em>  ")
        comp2 = SafeBadge(label=lazy_safe)
        assert isinstance(comp2.label, SafeString)
        assert comp2.label == "<em>Hi</em>"


class _DataAttrUserParam(ModelParam):
    class Meta:
        model = FakeUser
        fields = [
            "first_name",
            "is_active",
            "is_superuser",
            "role",
            "login_count",
        ]
        bool_data_attrs = [("is_active", "active"), "is_superuser"]
        str_data_attrs = [("first_name", "user_name"), "role", "login_count"]


class TestModelParamHtmlAttributes:
    def test_returns_empty_dict_when_value_is_none(self):
        param = _DataAttrUserParam("User", required=False)
        assert param.get_html_attributes("user", None) == {}

    def test_forwards_base_attr_data_attr_and_attr_style_validation(self):
        class _LabelledUser(FakeUser):
            def __str__(self) -> str:
                return f"{self.first_name}"

        class _LabelledUserParam(ModelParam):
            class Meta:
                model = _LabelledUser
                fields = ["first_name", "is_active"]
                bool_data_attrs = [("is_active", "active")]

        param = _LabelledUserParam(
            "User",
            attr="aria-label",
            data_attr="owner",
            attr_style="boolean",
            allow_empty_attr=True,
        )
        user = _LabelledUser(first_name="Ada", is_active=True)
        assert param.allow_empty_attr is True
        assert param.get_html_attributes("person", user) == {
            "aria-label": user,
            "data-owner": user,
            "data-active": True,
        }

        class OwnerCard(TagComponent):
            template_format_str = "<div {attrs}></div>"
            person = _LabelledUserParam(
                "User",
                attr="aria-label",
                data_attr="owner",
                attr_style="boolean",
            )

        ctx = OwnerCard(person=user).get_context()
        assert ctx["person_attr"] == 'aria-label="Ada" data-owner="Ada" data-active'
        with pytest.raises(ValueError, match="Invalid attr_style"):
            _DataAttrUserParam("User", attr_style="invalid")
        with pytest.raises(TypeError, match="unexpected keyword argument 'choices'"):
            _DataAttrUserParam("User", choices=["a"])  # type: ignore[call-arg]
        with pytest.raises(TypeError, match="unexpected keyword argument 'css_class'"):
            _DataAttrUserParam("User", css_class=True)  # type: ignore[call-arg]

    def test_emits_unprefixed_bool_and_str_data_attrs_skipping_none_and_blank(self):
        param = _DataAttrUserParam("User")
        fake = FakeUser(
            first_name="Ada",
            is_active=1,
            is_superuser=0,
            role="   ",
            login_count=0,
        )
        attrs = param.get_html_attributes("person", fake)
        assert attrs == {
            "data-active": True,
            "data-is-superuser": False,
            "data-user-name": "Ada",
            "data-login-count": 0,
        }

    def test_allow_empty_attr_emits_empty_string_str_data_attr_but_skips_none(self):
        param = _DataAttrUserParam("User", allow_empty_attr=True)
        fake = FakeUser(
            first_name="",
            is_active=True,
            is_superuser=False,
            role=None,
            login_count=None,
        )
        attrs = param.get_html_attributes("person", fake)
        assert attrs == {
            "data-active": True,
            "data-is-superuser": False,
            "data-user-name": "",
        }

    def test_renders_model_data_attrs_in_component_for_string_and_boolean_styles(self):
        class StringStyleCard(TagComponent):
            template_format_str = "<div {attrs}></div>"
            person = _DataAttrUserParam("Person", attr_style="string")

        class BooleanStyleCard(TagComponent):
            template_format_str = "<div {attrs}></div>"
            person = _DataAttrUserParam("Person", attr_style="boolean")

        fake = FakeUser(
            first_name="Ada",
            is_active=True,
            is_superuser=False,
            role="admin",
            login_count=0,
        )
        str_ctx = StringStyleCard(person=fake).get_context()
        assert 'data-active="true"' in str_ctx["person_attr"]
        assert 'data-is-superuser="false"' in str_ctx["person_attr"]
        assert 'data-user-name="Ada"' in str_ctx["person_attr"]
        assert 'data-role="admin"' in str_ctx["person_attr"]
        assert 'data-login-count="0"' in str_ctx["person_attr"]
        assert "person-active" not in str_ctx["person_attr"]

        bool_ctx = BooleanStyleCard(person=fake).get_context()
        assert "data-active" in bool_ctx["person_attr"]
        assert 'data-active="true"' not in bool_ctx["person_attr"]
        assert "data-is-superuser" not in bool_ctx["person_attr"]
        assert 'data-role="admin"' in bool_ctx["person_attr"]


class _UpperStrParam(StrParam):
    def clean(self, value):
        if isinstance(value, str):
            return value.strip().upper()
        return value


def _reject_even_int(value: int) -> None:
    if value % 2 == 0:
        raise ValueError("must be odd")


class TestBaseParamCleanHook:
    def test_clean_runs_before_validate_on_assignment(self):
        class UpperComponent(TagComponent):
            template_format_str = "<span>{code}</span>"
            code = _UpperStrParam("Code", choices=["ALPHA", "BETA"])

        comp = UpperComponent(code="  alpha  ")
        assert comp.code == "ALPHA"

    def test_clean_runs_on_default_and_stores_cleaned_value(self):
        param = _UpperStrParam("Code", default="  beta  ", choices=["ALPHA", "BETA"])
        assert param.default == "BETA"

    def test_clean_runs_on_choices_and_stores_cleaned_choices(self):
        param = _UpperStrParam("Code", choices=["  alpha  ", "beta "])
        assert param.choices == ["ALPHA", "BETA"]

    def test_clean_passing_none_still_enforces_required(self):
        class UpperComponent(TagComponent):
            template_format_str = "<span>{code}</span>"
            code = _UpperStrParam("Code", required=True)

        with pytest.raises(TypeError, match="Expected str but got NoneType"):
            UpperComponent(code=None)

    def test_serialize_runs_clean_before_type_validation(self):
        class _CoercingDateParam(DateParam):
            def clean(self, value: Any) -> Any:
                if isinstance(value, str):
                    return datetime.date.fromisoformat(value.strip())
                return value

        class _NoneNormalisingStrParam(StrParam):
            def clean(self, value: Any) -> Any:
                if value == "EMPTY":
                    return None
                return super().clean(value)

        class _BadCleanStrParam(StrParam):
            def clean(self, value: Any) -> Any:
                return 42

        assert _UpperStrParam("Code").serialize("  alpha  ") == "ALPHA"
        assert _CoercingDateParam("When").serialize(" 2026-12-15 ") == "2026-12-15"
        assert (
            JSONObjectParam("Options", required=False).serialize('  {"speed":2}  ')
            == '{"speed": 2}'
        )
        assert JSONObjectParam("Options", required=False).serialize("   ") == ""
        assert StrParam("Note", required=False, empty_value=None).serialize("   ") == ""
        assert TextChoicesParam(_ArticleStatus).serialize("  draft  ") == "draft"
        assert IntegerChoicesParam(_TaskPriority).serialize(2) == "2"

        with pytest.raises(ValueError, match="expected valid JSON"):
            JSONObjectParam("Options", required=True).serialize("   ")
        with pytest.raises(ValueError, match="expected valid JSON"):
            JSONObjectParam("Options", required=False).serialize("not-json")
        with pytest.raises(ValueError, match="expected JSON object"):
            JSONObjectParam("Options", required=False).serialize("[1, 2]")
        with pytest.raises(TypeError, match="Expected str but got NoneType"):
            _UpperStrParam("Code", required=True).serialize(None)
        with pytest.raises(TypeError, match="Expected str but got NoneType"):
            _NoneNormalisingStrParam("Code", required=True).serialize("EMPTY")
        with pytest.raises(TypeError, match="Expected str but got int"):
            _BadCleanStrParam("Code").serialize("ok")

    def test_custom_serialize_override_remains_compatible(self):
        class _DirectSerializeParam(BaseParam):
            type = str

            def serialize(self, value: Any) -> str:
                return f"custom:{value}"

        assert _DirectSerializeParam("Custom").serialize("ok") == "custom:ok"


class TestBaseParamInitValidation:
    def test_empty_choices_raises_in_init(self):
        with pytest.raises(ValueError, match="Choices must not be empty"):
            StrParam("Variant", choices=[])

    def test_invalid_choice_type_raises_in_init(self):
        with pytest.raises(TypeError, match="Expected str but got int"):
            StrParam("Variant", choices=["a", 123])

    def test_invalid_attr_style_raises_in_init(self):
        with pytest.raises(ValueError, match="Invalid attr_style"):
            StrParam("Flag", attr=True, attr_style="bool")

    def test_default_and_default_factory_mutually_exclusive(self):
        with pytest.raises(ValueError, match="Cannot specify both"):
            ListParam("Items", required=False, default=[], default_factory=list)

    def test_non_callable_default_factory_raises_type_error(self):
        with pytest.raises(TypeError, match="Expected callable for default_factory"):
            ListParam("Items", required=False, default_factory=[])  # type: ignore[arg-type]


class TestBaseParamDefaultFactoryAndMutableIsolation:
    def test_mutable_list_default_is_isolated_per_instance(self):
        class ListComponent(TagComponent):
            template_format_str = "<div></div>"
            items = ListParam("Items", required=False, default=[])

        first = ListComponent()
        second = ListComponent()
        first.items.append("a")

        assert first.items == ["a"]
        assert second.items == []
        assert first.param_has_been_set("items") is False
        assert ListComponent.items.default == []

    def test_mutable_dict_default_is_isolated_per_instance(self):
        class DictComponent(TagComponent):
            template_format_str = "<div></div>"
            config = DictParam("Config", required=False, default={"a": 1})

        first = DictComponent()
        second = DictComponent()
        first.config["b"] = 2

        assert first.config == {"a": 1, "b": 2}
        assert second.config == {"a": 1}
        assert first.param_has_been_set("config") is False

    def test_default_factory_evaluates_lazily_and_caches_per_instance(self):
        class UUIDComponent(TagComponent):
            template_format_str = "<div></div>"
            token = UUIDParam("Token", required=False, default_factory=uuid.uuid4)

        first = UUIDComponent()
        second = UUIDComponent()
        first_token = first.token

        assert isinstance(first_token, uuid.UUID)
        assert first.token == first_token
        assert second.token != first_token
        assert first.param_has_been_set("token") is False

    def test_explicit_assignment_overrides_default_factory(self):
        class ListComponent(TagComponent):
            template_format_str = "<div></div>"
            items = ListParam("Items", required=False, default_factory=list)

        comp = ListComponent(items=["explicit"])
        assert comp.items == ["explicit"]
        assert comp.param_has_been_set("items") is True

    def test_docstring_surfaces_default_factory_name(self):
        param = ListParam("Items", required=False, default_factory=list)
        param.__set_name__(None, "items")
        assert param.docstring() == "items: Optional[list] (default: list()) - Items"


class TestBaseParamValidators:
    def test_custom_validator_raises_value_error(self):
        class OddComponent(TagComponent):
            template_format_str = "<span>{n}</span>"
            n = IntParam("Odd integer", validators=[_reject_even_int])

        assert OddComponent(n=3).n == 3
        with pytest.raises(ValueError, match="must be odd"):
            OddComponent(n=4)

    def test_django_validation_error_adapted_to_value_error(self):
        class EmailComponent(TagComponent):
            template_format_str = "<span>{email}</span>"
            email = StrParam("Email", validators=[EmailValidator()])

        assert EmailComponent(email="ada@example.com").email == "ada@example.com"
        with pytest.raises(ValueError, match="Enter a valid email address"):
            EmailComponent(email="not-an-email")

    def test_validator_runs_on_default_and_choices_at_init(self):
        with pytest.raises(ValueError, match="must be odd"):
            IntParam("Odd", default=2, validators=[_reject_even_int])
        with pytest.raises(ValueError, match="must be odd"):
            IntParam("Odd", choices=[1, 2], validators=[_reject_even_int])


class TestNumericParamBoundsAndBoolRejection:
    def test_int_param_rejects_bool_everywhere(self):
        param = IntParam("Count")
        with pytest.raises(TypeError, match="Expected int but got bool"):
            param.validate(True)
        with pytest.raises(TypeError, match="Expected int but got bool"):
            param.validate(False)
        with pytest.raises(TypeError, match="Expected int but got bool"):
            IntParam("Count", default=True)
        with pytest.raises(TypeError, match="Expected int but got bool"):
            IntParam("Count", choices=[1, False])
        with pytest.raises(ValueError, match="expected int"):
            param.deserialize(True)

    def test_float_param_rejects_bool_and_int_values_but_accepts_int_bounds(self):
        param = FloatParam("Ratio", min_value=0, max_value=1)
        param.validate(0.0)
        param.validate(0.5)
        param.validate(1.0)
        with pytest.raises(TypeError, match="Expected float but got bool"):
            param.validate(True)
        with pytest.raises(TypeError, match="Expected float but got int"):
            param.validate(1)
        with pytest.raises(ValueError, match="Expected value >= 0"):
            param.validate(-0.1)
        with pytest.raises(ValueError, match="Expected value <= 1"):
            param.validate(1.1)
        with pytest.raises(ValueError, match="expected float"):
            param.deserialize(False)

    def test_decimal_param_rejects_bool_and_float_and_normalises_int_bounds(self):
        param = DecimalParam("Price", min_value=0, max_value=Decimal("99.99"))
        assert param.min_value == Decimal(0)
        param.validate(Decimal("0"))
        param.validate(Decimal("99.99"))
        with pytest.raises(TypeError, match="Expected Decimal but got bool"):
            param.validate(True)
        with pytest.raises(TypeError, match="min_value must be Decimal"):
            DecimalParam("Price", min_value=1.5)
        with pytest.raises(ValueError, match="Expected value >= 0"):
            param.validate(Decimal("-0.01"))
        with pytest.raises(ValueError, match="Expected value <= 99.99"):
            param.validate(Decimal("100.00"))
        with pytest.raises(ValueError, match="expected Decimal"):
            param.deserialize(True)

    def test_int_param_bounds_validated_on_values_default_and_choices(self):
        param = IntParam("Delay", min_value=100, max_value=5000, default=500)
        param.validate(100)
        param.validate(5000)
        with pytest.raises(ValueError, match="Expected value >= 100"):
            param.validate(99)
        with pytest.raises(ValueError, match="Expected value <= 5000"):
            param.validate(5001)
        with pytest.raises(ValueError, match="Expected value >= 100"):
            IntParam("Delay", min_value=100, default=50)
        with pytest.raises(ValueError, match="Expected value <= 500"):
            IntParam("Delay", max_value=500, choices=[100, 600])

    def test_inverted_or_invalid_numeric_bounds_raise_in_init(self):
        with pytest.raises(ValueError, match="min_value.*must be <= max_value"):
            IntParam("Range", min_value=10, max_value=5)
        with pytest.raises(TypeError, match="min_value must be int"):
            IntParam("Range", min_value=True)
        with pytest.raises(TypeError, match="max_value must be int"):
            IntParam("Range", max_value=1.5)


class TestDateParamRejectsDateTime:
    def test_date_param_accepts_date_and_rejects_datetime(self):
        param = DateParam("Published")
        param.validate(datetime.date(2026, 12, 2))
        with pytest.raises(TypeError, match="Expected date but got datetime"):
            param.validate(datetime.datetime(2026, 12, 2, 12, 0))
        with pytest.raises(TypeError, match="Expected date but got datetime"):
            DateParam("Published", default=datetime.datetime(2026, 12, 2, 12, 0))
        with pytest.raises(ValueError, match="expected date"):
            param.deserialize(datetime.datetime(2026, 12, 2, 12, 0))


class TestParamWireSerializationAndDeserialization:
    def test_round_trip_wire_serialization_across_standard_params(self):
        sample_uuid = uuid.uuid4()
        sample_date = datetime.date(2026, 12, 2)
        sample_dt = datetime.datetime(2026, 12, 2, 14, 30, 0)
        sample_decimal = Decimal("19.95")

        assert (
            DecimalParam().deserialize(DecimalParam().serialize(sample_decimal))
            == sample_decimal
        )
        assert (
            DateParam().deserialize(DateParam().serialize(sample_date)) == sample_date
        )
        assert (
            DateTimeParam().deserialize(DateTimeParam().serialize(sample_dt))
            == sample_dt
        )
        assert (
            UUIDParam().deserialize(UUIDParam().serialize(sample_uuid)) == sample_uuid
        )
        assert DictParam().deserialize(DictParam().serialize({"k": 1})) == {"k": 1}
        assert ListParam().deserialize(ListParam().serialize([1, 2])) == [1, 2]
        assert JSONParam().deserialize(JSONParam().serialize({"ok": True})) == {
            "ok": True
        }

    def test_optional_blank_strings_deserialize_to_none(self):
        assert BoolParam(required=False).deserialize(" ") is None
        assert IntParam(required=False).deserialize("   ") is None
        assert FloatParam(required=False).deserialize("") is None
        assert DecimalParam(required=False).deserialize(" ") is None
        assert DateParam(required=False).deserialize("") is None
        assert DateTimeParam(required=False).deserialize("  ") is None
        assert UUIDParam(required=False).deserialize("") is None
        assert DictParam(required=False).deserialize(" ") is None
        assert ListParam(required=False).deserialize("") is None
        assert JSONParam(required=False).deserialize("") is None

    def test_json_null_wire_value_respects_required_flag(self):
        assert DictParam(required=False).deserialize("null") is None
        assert ListParam(required=False).deserialize("null") is None
        assert JSONParam(required=False).deserialize("null") is None
        with pytest.raises(ValueError, match="expected JSON object"):
            DictParam(required=True).deserialize("null")
        with pytest.raises(ValueError, match="expected JSON array"):
            ListParam(required=True).deserialize("null")
        with pytest.raises(ValueError, match="expected non-null JSON value"):
            JSONParam(required=True).deserialize("null")

    def test_invalid_wire_values_raise_value_error(self):
        with pytest.raises(ValueError, match="expected Decimal"):
            DecimalParam().deserialize("not-a-decimal")
        with pytest.raises(ValueError, match="expected ISO date"):
            DateParam().deserialize("02/12/2026")
        with pytest.raises(ValueError, match="expected ISO datetime"):
            DateTimeParam().deserialize("not-a-dt")
        with pytest.raises(ValueError, match="expected valid UUID"):
            UUIDParam().deserialize("not-a-uuid")
        with pytest.raises(ValueError, match="expected JSON object"):
            DictParam().deserialize("[1, 2]")
        with pytest.raises(ValueError, match="expected JSON array"):
            ListParam().deserialize('{"a": 1}')
        with pytest.raises(ValueError, match="expected valid JSON"):
            DictParam(required=True).deserialize(" ")
        with pytest.raises(ValueError, match="expected valid JSON"):
            ListParam(required=True).deserialize("")
        with pytest.raises(ValueError, match="expected valid JSON"):
            JSONParam(required=True).deserialize(" ")
        with pytest.raises(ValueError, match="expected valid JSON"):
            JSONParam().deserialize(object())

    def test_serialize_rejects_mismatched_types_strictly(self):
        with pytest.raises(TypeError, match="Expected date but got datetime"):
            DateParam().serialize(datetime.datetime(2026, 12, 2, 14, 30))
        with pytest.raises(TypeError, match="Expected int but got bool"):
            IntParam().serialize(True)
        with pytest.raises(TypeError, match="Expected Decimal but got float"):
            DecimalParam().serialize(3.14)
        with pytest.raises(TypeError, match="Expected dict but got list"):
            DictParam().serialize([1, 2])
        with pytest.raises(TypeError, match="Expected FakeUser instance"):
            FakeUserParam().serialize("not-a-user")


class TestParamTemplateFormatting:
    def test_non_literal_params_format_as_context_variable_names(self):
        assert DecimalParam().format_for_template("price", Decimal("9.99")) == "price"
        assert (
            DateParam().format_for_template("published", datetime.date(2026, 1, 1))
            == "published"
        )
        assert (
            DateTimeParam().format_for_template(
                "created", datetime.datetime(2026, 1, 1, 9, 0)
            )
            == "created"
        )
        assert UUIDParam().format_for_template("item_id", uuid.uuid4()) == "item_id"
        assert (
            FileParam().format_for_template("doc", File(io.BytesIO(b"x"), name="a.txt"))
            == "doc"
        )
        assert (
            ImageParam().format_for_template(
                "photo", ImageFile(io.BytesIO(b"x"), name="a.png")
            )
            == "photo"
        )
        assert (
            FieldParam().format_for_template("field", HTMLRenderable("<input>"))
            == "field"
        )
        assert FakeUserParam().format_for_template("user", FakeUser()) == "user"


class _CustomSequence(Sequence[str]):
    def __init__(self, items: tuple[str, ...]) -> None:
        self._items = items

    def __getitem__(self, index: int | slice) -> Any:
        return self._items[index]

    def __len__(self) -> int:
        return len(self._items)


@dataclass(frozen=True)
class _AddressData:
    city: str
    postcode: str = "SW1A"


@dataclass(frozen=True)
class _CustomFromDictTag:
    label: str

    @classmethod
    def from_dict(cls, data: dict[str, str]) -> "_CustomFromDictTag":
        return cls(label=data["label"].upper())


@dataclass(frozen=True)
class _NavEntryData:
    label: str
    url: str = "/"
    address: _AddressData | None = None
    backup_address: Optional[_AddressData] = None
    children: list[_AddressData] = field(default_factory=list)
    tags: tuple[_CustomFromDictTag, ...] = ()
    coords: tuple[str, _AddressData] | None = None
    raw_pair: tuple = ()
    lookup: dict[str, _AddressData] = field(default_factory=dict)
    computed: str = field(init=False, default="auto")


class _NonDataclassLink:
    def __init__(self, title: str) -> None:
        self.title = title

    @classmethod
    def from_dict(cls, data: dict[str, str]) -> "_NonDataclassLink":
        return cls(title=data["title"])


class TestJSONObjectParam:
    def test_dict_param_remains_strict_in_python(self):
        class StrictDictComponent(TagComponent):
            template_format_str = "<div></div>"
            config = DictParam("Config")

        with pytest.raises(TypeError, match="Expected dict but got str"):
            StrictDictComponent(config='{"a": 1}')

    def test_parses_json_object_strings_accepts_dicts_and_isolates_default(self):
        class ConfigComponent(TagComponent):
            template_format_str = "<div></div>"
            config = JSONObjectParam("Config", required=False, default='{"a": 1}')

        first = ConfigComponent()
        second = ConfigComponent()
        assert first.config == {"a": 1}
        first.config["b"] = 2
        assert second.config == {"a": 1}

        assert ConfigComponent(config='  {"k": "v"}  ').config == {"k": "v"}
        assert ConfigComponent(config={"x": 10}).config == {"x": 10}

    def test_blank_string_returns_none_when_optional_and_raises_when_required(self):
        class OptionalConfigComponent(TagComponent):
            template_format_str = "<div></div>"
            config = JSONObjectParam("Config", required=False)

        class RequiredConfigComponent(TagComponent):
            template_format_str = "<div></div>"
            config = JSONObjectParam("Config", required=True)

        assert OptionalConfigComponent(config="").config is None
        assert OptionalConfigComponent(config="   ").config is None
        with pytest.raises(ValueError, match="expected valid JSON"):
            RequiredConfigComponent(config="")
        with pytest.raises(ValueError, match="expected valid JSON"):
            RequiredConfigComponent(config="   ")

    def test_malformed_or_non_object_json_raises_value_error(self):
        class ConfigComponent(TagComponent):
            template_format_str = "<div></div>"
            config = JSONObjectParam("Config", required=False)

        with pytest.raises(ValueError, match="expected valid JSON"):
            ConfigComponent(config="{not valid")
        with pytest.raises(ValueError, match="expected JSON object"):
            ConfigComponent(config="[1, 2]")
        with pytest.raises(ValueError, match="expected JSON object"):
            ConfigComponent(config="42")
        with pytest.raises(ValueError, match="expected JSON object"):
            ConfigComponent(config="null")

    def test_non_dict_non_str_and_required_none_raise_type_error(self):
        class RequiredConfigComponent(TagComponent):
            template_format_str = "<div></div>"
            config = JSONObjectParam("Config", required=True)

        with pytest.raises(TypeError, match="Expected dict but got list"):
            RequiredConfigComponent(config=[1, 2])
        with pytest.raises(TypeError, match="Expected dict but got int"):
            RequiredConfigComponent(config=99)
        with pytest.raises(TypeError, match="Expected dict but got NoneType"):
            RequiredConfigComponent(config=None)


class TestCollectionParamListAndSequence:
    def test_list_param_remains_strict_list_only_and_rejects_tuple(self):
        class ListComponent(TagComponent):
            template_format_str = "<div></div>"
            items = ListParam("Items")

        assert ListComponent(items=["a", "b"]).items == ["a", "b"]
        with pytest.raises(TypeError, match="Expected list but got tuple"):
            ListComponent(items=("a", "b"))

    def test_sequence_param_accepts_sequences_and_preserves_container_type(self):
        class SequenceComponent(TagComponent):
            template_format_str = "<div></div>"
            items = SequenceParam("Items", item_type=str)

        tuple_comp = SequenceComponent(items=("a", "b"))
        assert isinstance(tuple_comp.items, tuple)
        assert tuple_comp.items == ("a", "b")

        list_comp = SequenceComponent(items=["a", "b"])
        assert isinstance(list_comp.items, list)
        assert list_comp.items == ["a", "b"]

        custom = _CustomSequence(("x", "y"))
        custom_comp = SequenceComponent(items=custom)
        assert custom_comp.items is custom

    @pytest.mark.parametrize(
        "bad_value",
        ["abc", b"abc", bytearray(b"abc"), memoryview(b"abc")],
    )
    def test_sequence_param_rejects_string_and_byte_sequences(self, bad_value):
        param = SequenceParam("Items")
        with pytest.raises(TypeError, match="excluding str/bytes"):
            param.validate(bad_value)
        with pytest.raises(TypeError, match="excluding str/bytes"):
            param.serialize(bad_value)

    def test_item_type_validates_index_rejects_bool_for_int_and_formats_type_name(self):
        int_list = ListParam("Numbers", item_type=int)
        assert int_list.type_name == "list[int]"
        int_list.validate([1, 2, 3])
        with pytest.raises(
            TypeError, match="Item at index 1: expected int but got bool"
        ):
            int_list.validate([1, True])

        int_or_str = ListParam("Mixed", item_type=(int, str))
        assert int_or_str.type_name == "list[int | str]"
        int_or_str.validate([1, "two"])
        with pytest.raises(
            TypeError, match="Item at index 0: expected int | str but got bool"
        ):
            int_or_str.validate([False])

        int_or_bool = ListParam("Flags", item_type=(int, bool))
        int_or_bool.validate([1, True, False])

        seq_param = SequenceParam("Addresses", item_type=_AddressData)
        assert seq_param.type_name == "Sequence[_AddressData]"

    def test_min_items_and_max_items_init_and_runtime_validation(self):
        with pytest.raises(TypeError, match="min_items must be int but got bool"):
            ListParam("Items", min_items=True)
        with pytest.raises(TypeError, match="max_items must be int but got float"):
            ListParam("Items", max_items=2.5)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="min_items must be >= 0"):
            ListParam("Items", min_items=-1)
        with pytest.raises(ValueError, match="min_items .* must be <= max_items"):
            ListParam("Items", min_items=3, max_items=1)
        with pytest.raises(ValueError, match="Expected at least 1 items but got 0"):
            ListParam("Items", min_items=1, default=[])

        bounded = ListParam("Items", min_items=1, max_items=2)
        bounded.validate(["a"])
        bounded.validate(["a", "b"])
        with pytest.raises(ValueError, match="Expected at least 1 items but got 0"):
            bounded.validate([])
        with pytest.raises(ValueError, match="Expected at most 2 items but got 3"):
            bounded.validate(["a", "b", "c"])

    def test_init_validates_item_type_and_item_coercer(self):
        with pytest.raises(ValueError, match="item_type tuple must not be empty"):
            ListParam("Items", item_type=())
        with pytest.raises(TypeError, match="item_type entries must be types"):
            ListParam("Items", item_type=(str, "bad"))  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="item_type must be a type"):
            ListParam("Items", item_type="str")  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="Expected callable for item_coercer"):
            ListParam("Items", item_coercer="not-callable")  # type: ignore[arg-type]

    def test_deserialize_reconstructs_dataclass_from_dict_and_item_coercer(self):
        dc_param = SequenceParam("Addresses", item_type=_AddressData)
        reconstructed = dc_param.deserialize('[{"city": "London"}, {"city": "Leeds"}]')
        assert reconstructed == [
            _AddressData(city="London"),
            _AddressData(city="Leeds"),
        ]
        assert dc_param.deserialize((_AddressData(city="York"),)) == [
            _AddressData(city="York")
        ]

        from_dict_param = ListParam("Links", item_type=_NonDataclassLink)
        links = from_dict_param.deserialize('[{"title": "Docs"}]')
        assert len(links) == 1
        assert isinstance(links[0], _NonDataclassLink)
        assert links[0].title == "Docs"

        union_items_param = ListParam(
            "Mixed",
            item_type=(_AddressData, _NonDataclassLink),
        )
        mixed = union_items_param.deserialize('[{"city": "Bath"}, {"title": "API"}]')
        assert mixed[0] == _AddressData(city="Bath")
        assert isinstance(mixed[1], _NonDataclassLink)
        assert mixed[1].title == "API"

        coerced_param = ListParam("Ints", item_type=int, item_coercer=int)
        assert coerced_param.deserialize(["1", "2", 3]) == [1, 2, 3]
        with pytest.raises(ValueError, match="item at index 1"):
            coerced_param.deserialize(["1", "bad"])

        with pytest.raises(ValueError, match="item at index 0: expected int"):
            ListParam("Ints", item_type=int).deserialize("[true]")
        with pytest.raises(ValueError, match="item at index 0"):
            dc_param.deserialize('[{"wrong": 1}]')

    def test_serialize_and_format_for_template_for_typed_collections(self):
        seq_param = SequenceParam("Addresses", item_type=_AddressData)
        encoded = seq_param.serialize((_AddressData(city="Bristol"),))
        assert encoded == '[{"city": "Bristol", "postcode": "SW1A"}]'
        assert (
            seq_param.format_for_template("addresses", (_AddressData(city="Bristol"),))
            == "addresses"
        )
        with pytest.raises(
            TypeError, match="Item at index 0: expected _AddressData but got str"
        ):
            seq_param.serialize(("bad",))
        with pytest.raises(
            TypeError, match="Item at index 1: expected int but got bool"
        ):
            ListParam("Nums", item_type=int).serialize([1, True])

        str_list = ListParam("Tags", item_type=str)
        assert str_list.format_for_template("tags", ["a", "b"]) == "['a', 'b']"


class TestDataclassParamAndReconstruction:
    def test_reconstruct_dataclass_nested_optional_list_tuple_dict_and_from_dict(self):
        payload = {
            "label": "Home",
            "address": {"city": "London", "postcode": "EC1A"},
            "backup_address": {"city": "Oxford"},
            "children": [{"city": "Bath"}],
            "tags": [{"label": "featured"}, {"label": "new"}],
            "coords": ["primary", {"city": "York"}],
            "raw_pair": ["x", 1],
            "lookup": {"hq": {"city": "Cambridge"}},
        }
        entry = reconstruct_dataclass(_NavEntryData, payload)
        assert isinstance(entry, _NavEntryData)
        assert entry.label == "Home"
        assert entry.url == "/"
        assert entry.address == _AddressData(city="London", postcode="EC1A")
        assert entry.backup_address == _AddressData(city="Oxford")
        assert entry.children == [_AddressData(city="Bath")]
        assert entry.tags == (
            _CustomFromDictTag(label="FEATURED"),
            _CustomFromDictTag(label="NEW"),
        )
        assert entry.coords == ("primary", _AddressData(city="York"))
        assert entry.raw_pair == ("x", 1)
        assert entry.lookup == {"hq": _AddressData(city="Cambridge")}
        assert entry.computed == "auto"
        assert reconstruct_dataclass(_NavEntryData, entry) is entry

    def test_reconstruct_dataclass_union_with_primitive_before_dataclass(self):
        @dataclass(frozen=True)
        class _Destination:
            target: str | _AddressData

        assert reconstruct_dataclass(_Destination, {"target": "/about"}) == (
            _Destination(target="/about")
        )
        assert reconstruct_dataclass(
            _Destination, {"target": {"city": "Edinburgh"}}
        ) == _Destination(target=_AddressData(city="Edinburgh"))

    def test_reconstruct_dataclass_rejects_bad_types_unknown_missing_and_bad_tuple_len(
        self,
    ):
        with pytest.raises(TypeError, match="Expected a dataclass type"):
            reconstruct_dataclass(dict, {})
        with pytest.raises(TypeError, match="Expected _AddressData or mapping"):
            reconstruct_dataclass(_AddressData, "London")
        with pytest.raises(ValueError, match="Unexpected fields for _AddressData: foo"):
            reconstruct_dataclass(_AddressData, {"city": "London", "foo": 1})
        reconstructed_with_init_false = reconstruct_dataclass(
            _NavEntryData, {"label": "Home", "computed": "ignored"}
        )
        assert reconstructed_with_init_false.computed == "auto"
        with pytest.raises(
            ValueError, match="Missing required fields for _AddressData: city"
        ):
            reconstruct_dataclass(_AddressData, {"postcode": "SW1A"})
        with pytest.raises(ValueError, match="Expected tuple of length 2 but got 1"):
            reconstruct_dataclass(
                _NavEntryData,
                {"label": "Home", "coords": ["only_one"]},
            )

    def test_dataclass_param_strict_python_validation_and_metadata(self):
        with pytest.raises(TypeError, match="Expected a dataclass type"):
            DataclassParam(dict)
        with pytest.raises(TypeError, match="Expected a dataclass type"):
            DataclassParam(_AddressData(city="London"))  # type: ignore[arg-type]

        param = DataclassParam(_AddressData, "Mailing address")
        param.__set_name__(None, "address")
        assert param.type is _AddressData
        assert param.type_name == "_AddressData"
        assert param.is_structured is True
        assert "_AddressData" in param.docstring()
        assert "_AddressData" in str(param)
        assert ParamSpecData.from_param(param).type_name == "_AddressData"
        assert (
            param.format_for_template("address", _AddressData(city="London"))
            == "address"
        )

        class AddressComponent(TagComponent):
            template_format_str = "<div></div>"
            address = DataclassParam(_AddressData, "Mailing address")

        comp = AddressComponent(address=_AddressData(city="London"))
        assert comp.address == _AddressData(city="London")
        with pytest.raises(TypeError, match="Expected _AddressData but got dict"):
            AddressComponent(address={"city": "London"})
        with pytest.raises(TypeError, match="Expected _AddressData but got NoneType"):
            AddressComponent(address=None)

    def test_dataclass_param_wire_serialize_and_deserialize_round_trip(self):
        param = DataclassParam(_NavEntryData, required=False)
        original = _NavEntryData(
            label="Docs",
            address=_AddressData(city="London"),
            tags=(_CustomFromDictTag(label="GUIDE"),),
            coords=("main", _AddressData(city="York")),
        )
        wire = param.serialize(original)
        assert param.deserialize(wire) == original
        assert param.deserialize({"label": "Docs"}) == _NavEntryData(label="Docs")
        assert param.deserialize("") is None
        assert param.deserialize("   ") is None
        assert param.deserialize("null") is None
        assert param.serialize(None) == ""

        req_param = DataclassParam(_AddressData, required=True)
        with pytest.raises(ValueError, match="expected valid JSON"):
            req_param.deserialize(" ")
        with pytest.raises(ValueError, match="expected JSON object"):
            req_param.deserialize("null")
        with pytest.raises(ValueError, match="expected JSON object"):
            req_param.deserialize("[1, 2]")
        with pytest.raises(ValueError, match="invalid data for _AddressData"):
            req_param.deserialize('{"unknown": 1}')
        with pytest.raises(TypeError, match="Expected _AddressData but got dict"):
            req_param.serialize({"city": "London"})

    def test_dataclass_param_declarative_data_attrs_prefix_and_none_omission(self):
        class _Density(Enum):
            COMPACT = "compact"
            COMFORTABLE = "comfortable"

        @dataclass(frozen=True)
        class _DisplayOptions:
            compact: bool | None = None
            is_elevated: bool | None = None
            density: _Density | str | None = None
            columns: int | None = None

            @property
            def has_density(self) -> bool:
                return self.density is not None

        class _CardWithOptions(TagComponent):
            template_format_str = "<div {attrs}></div>"
            display_opts = DataclassParam(
                _DisplayOptions,
                "Display options",
                required=False,
                bool_data_attrs=(
                    "compact",
                    ("is_elevated", "elevated"),
                    "has_density",
                ),
                str_data_attrs=("density", ("columns", "col_count")),
                data_attr_prefix="display",
                attr_style="string",
            )

        assert (
            _CardWithOptions.display_opts.get_html_attributes("display_opts", None)
            == {}
        )
        none_ctx = _CardWithOptions(display_opts=None).get_context()
        assert none_ctx["attrs"] == ""
        assert "display_opts_attr" not in none_ctx

        partial = _DisplayOptions(
            compact=True,
            is_elevated=None,
            density=_Density.COMPACT,
            columns=0,
        )
        attrs = _CardWithOptions.display_opts.get_html_attributes(
            "display_opts", partial
        )
        assert attrs == {
            "data-display-compact": True,
            "data-display-has-density": True,
            "data-display-density": "compact",
            "data-display-col-count": 0,
        }
        ctx = _CardWithOptions(display_opts=partial).get_context()
        assert 'data-display-compact="true"' in ctx["display_opts_attr"]
        assert "data-display-elevated" not in ctx["display_opts_attr"]
        assert 'data-display-density="compact"' in ctx["display_opts_attr"]
        assert 'data-display-col-count="0"' in ctx["display_opts_attr"]

    def test_dataclass_param_data_attr_prefix_modes_attr_style_and_allow_empty(self):
        @dataclass(frozen=True)
        class _PanelOptions:
            compact: bool | None = None
            note: str | None = None

            def __str__(self) -> str:
                return "panel"

        class _BoolStylePanel(TagComponent):
            template_format_str = "<section {attrs}></section>"
            panel_cfg = DataclassParam(
                _PanelOptions,
                bool_data_attrs=("compact",),
                str_data_attrs=("note",),
                data_attr_prefix=True,
                attr="aria-label",
                attr_style="boolean",
                allow_empty_attr=True,
            )

        enabled = _PanelOptions(compact=True, note="")
        enabled_ctx = _BoolStylePanel(panel_cfg=enabled).get_context()
        assert (
            enabled_ctx["panel_cfg_attr"]
            == 'aria-label="panel" data-panel-cfg-compact data-panel-cfg-note=""'
        )

        disabled = _PanelOptions(compact=False, note=None)
        disabled_ctx = _BoolStylePanel(panel_cfg=disabled).get_context()
        assert disabled_ctx["panel_cfg_attr"] == 'aria-label="panel"'

        unprefixed = DataclassParam(
            _PanelOptions,
            bool_data_attrs=("compact",),
            str_data_attrs=("note",),
            data_attr_prefix=False,
        )
        assert unprefixed.data_attr_prefix is None
        assert unprefixed.get_html_attributes(
            "panel_cfg", _PanelOptions(compact=False, note="  ")
        ) == {"data-compact": False}

        underscored_prefix = DataclassParam(
            _PanelOptions,
            bool_data_attrs=("compact",),
            data_attr_prefix="card_ui",
        )
        assert underscored_prefix.get_html_attributes(
            "panel_cfg", _PanelOptions(compact=True)
        ) == {"data-card-ui-compact": True}

    def test_dataclass_param_data_attrs_init_validation(self):
        @dataclass(frozen=True)
        class _Opts:
            CLASS_FLAG = True
            compact: bool | None = None
            density: str | None = None

            def helper_method(self) -> bool:
                return True

        with pytest.raises(TypeError, match="bool_data_attrs must be a sequence"):
            DataclassParam(_Opts, bool_data_attrs="compact")
        with pytest.raises(TypeError, match="bool_data_attrs must be a sequence"):
            DataclassParam(_Opts, bool_data_attrs=memoryview(b""))  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="str_data_attrs entries must be"):
            DataclassParam(_Opts, str_data_attrs=[("density", "a", "b")])  # type: ignore[list-item]
        with pytest.raises(TypeError, match="tuple entries must contain two strings"):
            DataclassParam(_Opts, bool_data_attrs=[("compact", 1)])  # type: ignore[list-item]
        with pytest.raises(ValueError, match="must not contain blank names"):
            DataclassParam(_Opts, bool_data_attrs=[("compact", "   ")])
        with pytest.raises(ValueError, match="must use ASCII letters"):
            DataclassParam(_Opts, bool_data_attrs=[("compact", "-compact")])
        with pytest.raises(ValueError, match="must use ASCII letters"):
            DataclassParam(_Opts, str_data_attrs=[("density", "a b=c")])
        with pytest.raises(
            ValueError, match="references 'missing', which is not a field or property"
        ):
            DataclassParam(_Opts, bool_data_attrs=("missing",))
        with pytest.raises(
            ValueError,
            match="references 'helper_method', which is not a field or property",
        ):
            DataclassParam(_Opts, bool_data_attrs=("helper_method",))
        with pytest.raises(
            ValueError,
            match="references 'CLASS_FLAG', which is not a field or property",
        ):
            DataclassParam(_Opts, bool_data_attrs=("CLASS_FLAG",))
        with pytest.raises(ValueError, match="data_attr_prefix must not be blank"):
            DataclassParam(_Opts, data_attr_prefix="   ")
        with pytest.raises(ValueError, match="must not start with 'data-'"):
            DataclassParam(_Opts, data_attr_prefix="data-display")
        with pytest.raises(ValueError, match="must not start with 'data-'"):
            DataclassParam(_Opts, data_attr_prefix="data_display")
        with pytest.raises(ValueError, match="must use ASCII letters"):
            DataclassParam(_Opts, data_attr_prefix="display-")
        with pytest.raises(
            TypeError, match="data_attr_prefix must be str, bool, or None"
        ):
            DataclassParam(_Opts, data_attr_prefix=123)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="duplicate data attribute 'mode'"):
            DataclassParam(
                _Opts,
                bool_data_attrs=(("compact", "Mode"),),
                str_data_attrs=(("density", "mode"),),
            )
        with pytest.raises(ValueError, match="collides with BaseParam attr/data_attr"):
            DataclassParam(_Opts, bool_data_attrs=("compact",), data_attr="compact")
        with pytest.raises(ValueError, match="collides with BaseParam attr/data_attr"):
            DataclassParam(
                _Opts,
                bool_data_attrs=("compact",),
                data_attr_prefix="display",
                attr="data-display-compact",
            )
        with pytest.raises(ValueError, match="collides with BaseParam attr/data_attr"):
            type(
                "_CollidingComponent",
                (TagComponent,),
                {
                    "template_format_str": "<div {attrs}></div>",
                    "compact": DataclassParam(
                        _Opts,
                        bool_data_attrs=("compact",),
                        data_attr=True,
                    ),
                },
            )

    def test_dataclass_param_cached_properties_enums_bool_in_str_and_errors(self):
        class _TriFlag(Enum):
            ON = True
            OFF = False
            UNSET = None

        class _Level(IntEnum):
            HIGH = 3

        @dataclass(frozen=True)
        class _RichOpts:
            flag: _TriFlag = _TriFlag.ON
            toggle: bool = False
            level: _Level = _Level.HIGH
            status: _ArticleStatus = _ArticleStatus.DRAFT

            @functools.cached_property
            def is_std_cached(self) -> bool:
                return True

            @django_cached_property
            def is_django_cached(self) -> bool:
                return True

            @property
            def broken(self) -> bool:
                return getattr(self, "nonexistent_internal_attr")

        class _RichComponent(TagComponent):
            template_format_str = "<div {attrs}></div>"
            opts = DataclassParam(
                _RichOpts,
                bool_data_attrs=("flag", "is_std_cached", "is_django_cached"),
                str_data_attrs=("toggle", "level", "status"),
                attr_style="boolean",
            )

        assert _RichComponent.opts.data_attr_prefix is None
        ctx = _RichComponent(
            opts=_RichOpts(flag=_TriFlag.OFF, toggle=False)
        ).get_context()
        assert "data-flag" not in ctx["opts_attr"]
        assert "data-is-std-cached" in ctx["opts_attr"]
        assert "data-is-django-cached" in ctx["opts_attr"]
        assert 'data-toggle="false"' in ctx["opts_attr"]
        assert 'data-level="3"' in ctx["opts_attr"]
        assert 'data-status="draft"' in ctx["opts_attr"]

        unset_attrs = _RichComponent.opts.get_html_attributes(
            "opts", _RichOpts(flag=_TriFlag.UNSET, toggle=True)
        )
        assert "data-flag" not in unset_attrs
        assert unset_attrs["data-toggle"] == "true"

        broken_param = DataclassParam(_RichOpts, bool_data_attrs=("broken",))
        with pytest.raises(AttributeError, match="nonexistent_internal_attr"):
            broken_param.get_html_attributes("opts", _RichOpts())


class _ColorEnum(Enum):
    RED = 1
    BLUE = 2


class _ToneEnum(Enum):
    NEUTRAL = "neutral"
    HIGH_CONTRAST = "high_contrast"


class _EmptyEnum(Enum):
    pass


class _EmptyTextChoices(models.TextChoices):
    pass


class _EmptyIntegerChoices(models.IntegerChoices):
    pass


class _ArticleStatus(models.TextChoices):
    DRAFT = "draft", "Draft Article"
    PUBLISHED = "published", "Published Article"


class _NullableIconChoice(models.TextChoices):
    NONE = "", "No Icon"
    ARROW = "arrow", "Arrow"


class _TaskPriority(models.IntegerChoices):
    LOW = 1, "Low Priority"
    HIGH = 2, "High Priority"


class TestIterableParam:
    def test_materialises_generators_sets_and_dict_values_for_repeated_iteration(self):
        class FeedComponent(TagComponent):
            template_format_str = "<div></div>"
            items = IterableParam("Items", item_type=int, min_items=1, max_items=4)

        comp_gen = FeedComponent(items=(n * 2 for n in range(1, 4)))
        assert comp_gen.items == [2, 4, 6]
        assert list(comp_gen.items) == [2, 4, 6]
        assert list(comp_gen.items) == [2, 4, 6]

        comp_set = FeedComponent(items={1, 2})
        assert isinstance(comp_set.items, list)
        assert set(comp_set.items) == {1, 2}

        comp_vals = FeedComponent(items={"a": 10, "b": 20}.values())
        assert comp_vals.items == [10, 20]

    @pytest.mark.django_db
    def test_materialises_django_queryset_with_item_type_validation(self):
        User = get_user_model()
        user = User.objects.create(username="iterable_qs_user")

        class UsersComponent(TagComponent):
            template_format_str = "<div></div>"
            users = IterableParam("Users", item_type=User)

        comp = UsersComponent(users=User.objects.filter(pk=user.pk))
        assert comp.users == [user]

    @pytest.mark.parametrize(
        "bad_value",
        [
            "abc",
            b"abc",
            bytearray(b"abc"),
            memoryview(b"abc"),
            {"a": 1},
            MappingProxyType({"a": 1}),
            123,
        ],
    )
    def test_rejects_strings_bytes_mappings_and_non_iterables(self, bad_value):
        class FeedComponent(TagComponent):
            template_format_str = "<div></div>"
            items = IterableParam("Items")

        with pytest.raises(TypeError):
            FeedComponent(items=bad_value)

    def test_type_name_serialize_generator_and_deserialize(self):
        param = IterableParam("Addresses", item_type=_AddressData)
        assert param.type_name == "Iterable[_AddressData]"
        assert (
            param.serialize((a for a in [_AddressData(city="Leeds")]))
            == '[{"city": "Leeds", "postcode": "SW1A"}]'
        )
        assert param.deserialize('[{"city": "York"}]') == [_AddressData(city="York")]
        assert param.deserialize({_AddressData(city="York")}) == [
            _AddressData(city="York")
        ]

        optional_param = IterableParam("Optional", required=False)
        assert optional_param.serialize(None) == ""
        assert optional_param.format_for_template("items", (1, 2)) == "(1, 2)"
        assert (
            optional_param.format_for_template("items", [_AddressData(city="York")])
            == "items"
        )
        with pytest.raises(ValueError, match="expected JSON array for IterableParam"):
            optional_param.deserialize(123)


class TestMappingParam:
    def test_accepts_mappings_preserving_type_and_rejects_non_mappings(self):
        class MetaComponent(TagComponent):
            template_format_str = "<div></div>"
            data = MappingParam("Metadata")

        proxy = MappingProxyType({"k": "v"})
        comp = MetaComponent(data=proxy)
        assert comp.data is proxy
        assert MetaComponent(data={"a": 1}).data == {"a": 1}

        with pytest.raises(TypeError, match="Expected Mapping but got list"):
            MetaComponent(data=[("a", 1)])
        with pytest.raises(TypeError, match="Expected Mapping but got str"):
            MetaComponent(data='{"a": 1}')

    def test_metadata_serialize_and_deserialize_round_trip(self):
        param = MappingParam("Metadata", required=False)
        assert param.type_name == "Mapping"
        assert param.is_structured is True
        wire = param.serialize(MappingProxyType({"k": 1}))
        assert wire == '{"k": 1}'
        assert param.deserialize(wire) == {"k": 1}
        assert param.deserialize("") is None
        assert param.deserialize("null") is None
        assert param.serialize(None) == ""
        with pytest.raises(ValueError, match="expected JSON object for MappingParam"):
            MappingParam("Metadata", required=True).deserialize("[1, 2]")


class TestTimeParam:
    def test_strict_time_validation_and_wire_round_trip(self):
        param = TimeParam("Start time", required=False)
        sample = datetime.time(14, 30, 15)
        param.validate(sample)
        assert param.deserialize(param.serialize(sample)) == sample
        assert param.deserialize(sample) == sample
        assert param.deserialize("") is None
        assert param.serialize(None) == ""
        assert param.format_for_template("starts_at", sample) == "starts_at"

        with pytest.raises(TypeError, match="Expected time but got datetime"):
            param.validate(datetime.datetime(2026, 12, 3, 14, 30))
        with pytest.raises(TypeError, match="Expected time but got date"):
            param.validate(datetime.date(2026, 12, 3))
        with pytest.raises(TypeError, match="Expected time but got str"):
            param.validate("14:30")
        with pytest.raises(ValueError, match="expected ISO time"):
            param.deserialize("25:99")
        with pytest.raises(ValueError, match="expected time"):
            param.deserialize(123)


@pytest.mark.django_db
class TestQuerySetParam:
    def test_init_validation_and_lazy_type_name(self):
        with pytest.raises(ValueError, match="must not be blank"):
            QuerySetParam("   ")
        with pytest.raises(TypeError, match="Expected a Django Model subclass"):
            QuerySetParam(dict)  # type: ignore[arg-type]

        lazy_param = QuerySetParam("auth.User", "Users")
        assert lazy_param.type_name == "QuerySet[User]"
        User = get_user_model()
        assert lazy_param.resolve_model() is User
        assert lazy_param.type_name == "QuerySet[User]"

    def test_strict_queryset_and_model_validation(self):
        User = get_user_model()
        user = User.objects.create(username="qs_strict_user")
        param = QuerySetParam(User, "Users")

        param.validate(User.objects.filter(pk=user.pk))
        with pytest.raises(TypeError, match="Expected QuerySet\\[User\\] but got list"):
            param.validate([user])
        with pytest.raises(
            TypeError, match="Expected QuerySet\\[User\\] but got QuerySet\\[Group\\]"
        ):
            param.validate(Group.objects.all())

    def test_wire_serialize_deserialize_and_template_formatting(self):
        User = get_user_model()
        u1 = User.objects.create(username="qs_wire_1")
        u2 = User.objects.create(username="qs_wire_2")
        param = QuerySetParam("auth.User", "Users", required=False)

        qs = User.objects.filter(pk__in=[u1.pk, u2.pk]).order_by("pk")
        wire = param.serialize(qs)
        assert wire == f"{u1.pk},{u2.pk}"
        assert set(param.deserialize(wire).values_list("pk", flat=True)) == {
            u1.pk,
            u2.pk,
        }
        assert set(param.deserialize([u1.pk, u2.pk]).values_list("pk", flat=True)) == {
            u1.pk,
            u2.pk,
        }
        assert set(param.deserialize([u1]).values_list("pk", flat=True)) == {u1.pk}
        assert param.deserialize(qs) is qs
        assert param.deserialize("") is None
        assert param.serialize(None) == ""
        assert param.format_for_template("users", qs) == "users"

        req_param = QuerySetParam(User, "Users", required=True)
        assert list(req_param.deserialize("")) == []
        assert list(req_param.deserialize([])) == []
        with pytest.raises(ValueError, match="expected QuerySet\\[User\\]"):
            req_param.deserialize(Group.objects.all())
        with pytest.raises(ValueError, match="invalid primary key value"):
            req_param.deserialize("not-an-int")
        with pytest.raises(ValueError, match="invalid primary key value"):
            req_param.deserialize([True])
        with pytest.raises(ValueError, match="expected QuerySet, primary key list"):
            req_param.deserialize(123)


class TestEnumAndDjangoChoicesParams:
    def test_enum_param_strict_python_attrs_classes_and_wire_round_trip(self):
        with pytest.raises(TypeError, match="Expected an Enum subclass"):
            EnumParam(str)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="at least one member"):
            EnumParam(_EmptyEnum)

        tone_param = EnumParam(_ToneEnum, "Tone", data_attr=True, css_class=True)
        assert tone_param.type_name == "_ToneEnum"
        tone_param.validate(_ToneEnum.HIGH_CONTRAST)
        with pytest.raises(TypeError, match="Expected _ToneEnum but got str"):
            tone_param.validate("high_contrast")

        assert tone_param.get_html_attributes("tone", _ToneEnum.HIGH_CONTRAST) == {
            "data-tone": "high_contrast"
        }
        assert tone_param.get_css_classes("tone", _ToneEnum.HIGH_CONTRAST) == [
            "high-contrast"
        ]
        assert tone_param.serialize(_ToneEnum.HIGH_CONTRAST) == "high_contrast"
        assert tone_param.deserialize("high_contrast") is _ToneEnum.HIGH_CONTRAST
        assert tone_param.deserialize("HIGH_CONTRAST") is _ToneEnum.HIGH_CONTRAST
        assert tone_param.format_for_template("tone", _ToneEnum.NEUTRAL) == "tone"

        color_param = EnumParam(
            _ColorEnum, "Colour", required=False, css_class="has-colour"
        )
        assert color_param.get_css_classes("colour", _ColorEnum.RED) == ["has-colour"]
        assert color_param.get_css_classes("colour", None) == []
        assert color_param.serialize(None) == ""
        assert color_param.serialize(_ColorEnum.RED) == "1"
        assert color_param.deserialize(_ColorEnum.RED) is _ColorEnum.RED
        assert color_param.deserialize("1") is _ColorEnum.RED
        assert color_param.deserialize(2) is _ColorEnum.BLUE
        assert color_param.deserialize("BLUE") is _ColorEnum.BLUE
        assert color_param.deserialize("") is None
        with pytest.raises(ValueError, match="expected valid _ColorEnum"):
            color_param.deserialize(True)
        with pytest.raises(ValueError, match="expected valid _ColorEnum"):
            color_param.deserialize("GREEN")
        with pytest.raises(ValueError, match="expected valid _ColorEnum"):
            color_param.deserialize(object())

    def test_text_choices_param_coerces_primitives_preserving_label(self):
        with pytest.raises(TypeError, match="Expected a Django TextChoices subclass"):
            TextChoicesParam(_ToneEnum)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="at least one member"):
            TextChoicesParam(_EmptyTextChoices)
        with pytest.raises(ValueError, match="Expected one of"):
            TextChoicesParam(_ArticleStatus, choices=["bogus"])

        class ArticleComponent(TagComponent):
            template_format_str = "<span>{status}</span>"
            status = TextChoicesParam(_ArticleStatus, "Status", data_attr=True)

        from_raw = ArticleComponent(status="  draft  ")
        assert isinstance(from_raw.status, _ArticleStatus)
        assert from_raw.status is _ArticleStatus.DRAFT
        assert from_raw.status == "draft"
        assert from_raw.status.label == "Draft Article"
        assert ArticleComponent(status=_ArticleStatus.PUBLISHED).status.label == (
            "Published Article"
        )

        param = ArticleComponent.get_params()["status"]
        assert param.type_name == "_ArticleStatus"
        assert param.serialize(_ArticleStatus.DRAFT) == "draft"
        assert param.deserialize("draft") is _ArticleStatus.DRAFT
        assert param.deserialize("PUBLISHED") is _ArticleStatus.PUBLISHED
        assert param.format_for_template("status", _ArticleStatus.DRAFT) == '"draft"'

        with pytest.raises(ValueError, match="Expected one of"):
            ArticleComponent(status="archived")
        with pytest.raises(TypeError, match="Expected _ArticleStatus but got int"):
            ArticleComponent(status=1)

        nullable_param = TextChoicesParam(_NullableIconChoice, "Icon")
        assert nullable_param.clean("") is _NullableIconChoice.NONE

        optional_param = TextChoicesParam(_ArticleStatus, "Status", required=False)
        assert optional_param.serialize(None) == ""
        assert optional_param.deserialize(_ArticleStatus.DRAFT) is _ArticleStatus.DRAFT
        assert optional_param.deserialize("") is None
        with pytest.raises(ValueError, match="expected valid _ArticleStatus"):
            optional_param.deserialize("unknown")
        with pytest.raises(ValueError, match="expected valid _ArticleStatus"):
            optional_param.deserialize(123)

    def test_integer_choices_param_coerces_ints_rejects_bool_and_preserves_label(self):
        with pytest.raises(
            TypeError, match="Expected a Django IntegerChoices subclass"
        ):
            IntegerChoicesParam(_ColorEnum)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="at least one member"):
            IntegerChoicesParam(_EmptyIntegerChoices)
        with pytest.raises(ValueError, match="Expected one of"):
            IntegerChoicesParam(_TaskPriority, choices=[99])

        class TaskComponent(TagComponent):
            template_format_str = "<span>{priority}</span>"
            priority = IntegerChoicesParam(_TaskPriority, "Priority")

        from_int = TaskComponent(priority=1)
        assert isinstance(from_int.priority, _TaskPriority)
        assert from_int.priority is _TaskPriority.LOW
        assert from_int.priority == 1
        assert from_int.priority.label == "Low Priority"

        with pytest.raises(TypeError, match="Expected _TaskPriority but got bool"):
            TaskComponent(priority=True)
        with pytest.raises(ValueError, match="Expected one of"):
            TaskComponent(priority=99)

        param = TaskComponent.get_params()["priority"]
        assert param.type_name == "_TaskPriority"
        assert param.serialize(_TaskPriority.HIGH) == "2"
        assert param.deserialize("2") is _TaskPriority.HIGH
        assert param.deserialize(1) is _TaskPriority.LOW
        assert param.deserialize("HIGH") is _TaskPriority.HIGH
        assert param.format_for_template("priority", _TaskPriority.LOW) == "1"
        with pytest.raises(ValueError, match="expected valid _TaskPriority"):
            param.deserialize(True)
        with pytest.raises(ValueError, match="expected valid _TaskPriority"):
            param.deserialize("99")
        with pytest.raises(ValueError, match="expected valid _TaskPriority"):
            param.deserialize(99)
        with pytest.raises(ValueError, match="expected valid _TaskPriority"):
            param.deserialize(1.5)

        optional_param = IntegerChoicesParam(_TaskPriority, "Priority", required=False)
        assert optional_param.serialize(None) == ""
        assert optional_param.deserialize("") is None
        assert optional_param.deserialize(_TaskPriority.LOW) is _TaskPriority.LOW


class TestURLParam:
    def test_strict_absolute_defaults_and_custom_schemes(self):
        with pytest.raises(ValueError, match="URL schemes must not be empty"):
            URLParam("Link", schemes=())
        with pytest.raises(ValueError, match="must not contain blank values"):
            URLParam("Link", schemes=(" ",))
        with pytest.raises(TypeError, match="URL schemes must be str"):
            URLParam("Link", schemes=(123,))  # type: ignore[arg-type]

        param = URLParam("Link")
        param.validate("https://example.com/path?a=1#frag")
        param.validate("http://localhost:8000/")

        for bad in (
            "/about/",
            "//evil.com/phish",
            "javascript:alert(1)",
            "ftp://files.example.com",
            "not-a-url",
            "",
        ):
            with pytest.raises(ValueError):
                param.validate(bad)

        ftp_param = URLParam("FTP", schemes=("http", "https", "ftp"))
        ftp_param.validate("ftp://files.example.com/archive.zip")

    def test_allow_relative_permits_relative_paths_and_rejects_protocol_relative_and_bad_schemes(
        self,
    ):
        param = URLParam("Href", allow_relative=True)
        for valid in (
            "/about/",
            "/",
            "./foo",
            "../bar",
            "?q=1",
            "#section",
            "https://example.com/docs/",
        ):
            param.validate(valid)

        for rejected in (
            "//evil.com/phish",
            "/\\evil.com/phish",
            "\\evil.com",
            "javascript:alert(1)",
            "data:text/html,<script>alert(1)</script>",
            "vbscript:msgbox(1)",
            "ftp://files.example.com",
            "not-a-url",
            "example.com/no-scheme",
            "/has space",
        ):
            with pytest.raises(ValueError):
                param.validate(rejected)

    def test_optional_url_param_allows_empty_default_and_strips(self):
        class LinkComponent(TagComponent):
            template_format_str = "<a href='{href}'></a>"
            href = URLParam("Href", allow_relative=True, required=False, default="")

        assert LinkComponent().href == ""
        assert LinkComponent(href="  /docs/  ").href == "/docs/"
