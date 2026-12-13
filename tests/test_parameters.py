import datetime
import io
import uuid
from decimal import Decimal

import pytest
from django.core.files import File
from django.core.files.images import ImageFile
from django.core.validators import EmailValidator
from django.utils.safestring import SafeString, mark_safe

from dj_design_system import parameters as parameters_module
from dj_design_system.components import TagComponent
from dj_design_system.data import ParamSpecData
from dj_design_system.parameters import (
    BoolParam,
    DateParam,
    DateTimeParam,
    DecimalParam,
    DictParam,
    FieldParam,
    FileParam,
    FloatParam,
    ImageParam,
    IntParam,
    JSONParam,
    ListParam,
    ModelParam,
    StrCSSClassParam,
    StrParam,
    UUIDParam,
)
from dj_design_system.parameters.base import (
    generate_bool_css_class,
    generate_str_css_class,
)
from dj_design_system.services.gallery_context import ParamTableRowData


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
        assert param._resolve_model() is FakeUser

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
        resolved = param._resolve_model()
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
