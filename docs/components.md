# Components

> **See it live:** Browse real component examples in the [demo gallery](https://fukalite.github.io/dj-design-system/demo/).

## Component Types

### TagComponent

Subclass `TagComponent` for components that produce a single HTML fragment without wrapping nested template content. These are registered as Django `simple_tag`s.

```python
from dj_design_system.components import TagComponent
from dj_design_system.parameters import StrParam


class IconComponent(TagComponent):
    """Renders an SVG icon."""

    name = StrParam("The icon name.")

    class Meta:
        positional_args = ["name"]
```

```htmldjango
{# myapp/components/icon/icon.html #}
<svg class="icon icon-{{ name }} {{ classes }}"><use href="#{{ name }}"/></svg>
```

Template usage: `{% icon "check" %}`

### BlockComponent

Subclass `BlockComponent` for components that wrap nested template content. These are registered as Django `simple_block_tag`s.

The block body is automatically available as `content` in the template context — you do NOT need to declare it as a parameter. `content` should NOT appear in `Meta.positional_args`.

```python
from dj_design_system.components import BlockComponent
from dj_design_system.parameters import StrParam


class CalloutComponent(BlockComponent):
    """A callout box."""

    type = StrParam("Callout type.", default="info")
```

```htmldjango
{# myapp/components/callout.html #}
<div class="callout callout-{{ type }} {{ classes }}">
  {{ content }}
</div>
```

Template usage:

```htmldjango
{% callout type="warning" %} Watch out! {% endcallout %}
```

### BlockComponent with Named Slots

For components that need **multiple distinct content areas**, declare `Meta.slots` instead of relying on a single `{content}` placeholder. This is called a _slotted_ component.

```python
from dj_design_system.components import BlockComponent
from dj_design_system.parameters import StrParam
from dj_design_system.slots import Slot


class CardComponent(BlockComponent):
    """A card with optional header and footer slots."""

    title = StrParam("The card title.")

    class Meta:
        positional_args = ["title"]
        slots = {
            "body": Slot(required=True, description="Main card content."),
            "header": Slot(required=False, description="Optional card header."),
            "footer": Slot(
                required=False, description="Optional card footer.", default=""
            ),
        }
```

Template usage:

```html
{% card "My Title" %} {% slot "header" %}Optional header{% endslot %} {% slot
"body" %}Required body content{% endslot %} {% slot "footer" %}Optional footer{%
endslot %} {% endcard %}
```

The binary model is strict:

- If `Meta.slots` is defined, **every content area must be a named slot** — there is no implicit default `{content}`.
- If `Meta.slots` is not defined, the component behaves as a plain `BlockComponent` with a single `{content}`.

#### Slot Options

Each `Slot` accepts:

- `required` (default: `True`): Whether the slot must be provided by the caller.
- `default` (default: `None`): Fallback content when the slot is omitted.
- `description` (default: `None`): Human-readable description shown in the gallery.

#### Template Context

Each slot value is available in the component's template as `{<slot_name>}`. For example, slots named `body`, `header`, `footer` are available as `{body}`, `{header}`, `{footer}`.

```python
class CardComponent(BlockComponent):
    ...
    template_format_str = """
        <div class="card">
            {header}
            <div class="card__body">{body}</div>
            {footer}
        </div>
    """
```

#### Gap Enforcement

Only whitespace and comments are allowed between adjacent `{% slot %}` tags. Any non-whitespace text outside a slot tag raises a `TemplateSyntaxError` at parse time.

Parameters are declared as class attributes using descriptor classes from `dj_design_system.parameters` (see the [Parameters API Reference](api/parameters.md) for the full catalogue).

Parameters validate strictly by default at Python assignment time. Exact-type descriptors reject subtype traps (`bool` in `IntParam`, `datetime` in `DateParam`, `str`/`bytes` in `SequenceParam`) and unparsed wire strings; broader or coercing behaviour is opted into explicitly via the descriptor class (`JSONObjectParam`, `SequenceParam`, `IterableParam`, `TextChoicesParam`, `IntegerChoicesParam`) or explicit keyword arguments (`allow_blank=True`, `allow_empty_attr=True`, `allow_relative=True`).

```python
from dj_design_system.parameters import (
    BoolParam,
    IntParam,
    StrParam,
    URLParam,
)


class MyComponent(TagComponent):
    label = StrParam("Display text.")
    href = URLParam("Link target.", allow_relative=True, required=False, default="")
    size = StrParam(
        "Size.", default="medium", choices=["small", "medium", "large"], css_class=True
    )
    count = IntParam("Item count.", min_value=0, required=False, default=0)
    highlighted = BoolParam(required=False, default=False, css_class=True)
```

### Parameter Options

- `description` (first positional arg): Human-readable description.
- `required` (default `True`): Whether a non-`None` value is required.
- `default` / `default_factory`: Static fallback value (mutable `list`, `dict`, and `set` defaults are shallow-copied per instance) or a zero-argument callable evaluated lazily per instance.
- `choices`: Allowed values; validated at class definition time.
- `validators`: Sequence of callables (including Django validators; `ValidationError` is adapted to `ValueError`).
- `css_class` (default `False`): Emit a CSS class when truthy (`True` derives from the value or parameter name; a string emits a fixed class).
- `attr` / `data_attr` (default `False`): Map the value into `{attrs}` and `{param}_attr` (`True` kebab-cases the parameter name; a string sets the attribute name or `data-` suffix).
- `attr_style` (default `"string"`): Render boolean attributes as `"true"`/`"false"` (`"string"`) or standalone HTML attributes (`"boolean"`, e.g. `disabled`).
- `allow_empty_attr` (default `False`): By default, `None` and blank strings omit the HTML attribute while preserving `0` and `False`. Set `allow_empty_attr=True` when an explicit empty attribute (such as `alt=""`) is required.

`StrParam` trims surrounding whitespace by default (`strip=True`), rejects blank strings when required (`allow_blank` defaults to `not required`), and normalises empty optional strings to `empty_value` (default `""`). It also accepts Django lazy translation strings (`gettext_lazy` / `Promise`); lazy `default` and `empty_value` values resolve in the active locale on access. Because translations are not available at import time, a lazy `default` skips cleaning and validation when the parameter is defined and is checked each time it is read (for example when a component renders or the gallery and API list its parameters). An invalid lazy default (such as a blank string on a required parameter, a value outside `choices`, or a bad URL on a `URLParam`) raises at access time rather than startup, so verify translated values in each locale you ship. Set `strip=False` on whitespace-sensitive content such as source code or HTML snippets.

### Choosing Collection and QuerySet Parameters

Pick the narrowest descriptor that matches what your component needs:

- Use `ListParam(item_type=...)` when callers must pass a concrete `list` (with optional `min_items`, `max_items`, and `item_coercer`).
- Use `SequenceParam(item_type=...)` when any ordered, indexable container (`list`, `tuple`, Wagtail `StreamValue`) is acceptable and you want to keep the caller's container type.
- Use `IterableParam(item_type=...)` when callers may pass generators, sets, `dict.values()`, or model iterables (`QuerySet`, `list[Article]`, `tuple[Article, ...]`). `IterableParam` materialises incoming iterables to a `list` in `clean()` so repeated template iteration never exhausts an iterator.
- Use `QuerySetParam(Model)` (or `QuerySetParam("app_label.Model")`) when the component genuinely depends on a Django `QuerySet` bound to that model (for instance, calling `.count()`, `.order_by()`, `.select_related()`, or rendering a multi-select model picker in the gallery sandbox). If the template only loops over model instances, prefer `IterableParam(item_type=Model)` so callers can pass either a `QuerySet` or a pre-evaluated `list[Model]` in tests and views without hitting the database.
- Use [`InstanceParam(cls)`](#instanceparam) for a single object of any other class, such as a Django `Page` or `Form`. The template gets the object itself. For a model instance whose fields should be flattened into the context, use [`ModelParam`](#modelparam) instead.

### Dataclasses, Enums, and Django Choices

- `DataclassParam(MyDataclass)` requires a `MyDataclass` instance in Python and handles JSON wire serialisation and recursive reconstruction (nested dataclasses, `Optional`, `list`, `tuple`, `dict`, and custom `from_dict()` classmethods) across the gallery canvas, sandbox form, and REST API. Declare `bool_data_attrs`, `str_data_attrs` (field, `@property`, or `@cached_property` names, or `(field, attr_name)` tuples), and an optional `data_attr_prefix` (`str`, `True` for the parameter name, or `None`/`False`) to emit `data-*` attributes without subclassing. `None` values are omitted, `Enum` values unwrap to `.value`, and `attr_style` and `allow_empty_attr` apply as usual. Set `data_attr_prefix` (for example `data_attr_prefix=True`) when multiple parameters on the same component contribute to `{attrs}` so emitted `data-*` names stay distinct.
- `EnumParam(MyEnum)` requires a `MyEnum` member in Python and emits `.value` in HTML attributes, CSS classes, and wire URLs.
- `TextChoicesParam(MyTextChoices)` and `IntegerChoicesParam(MyIntegerChoices)` accept either an enum member or the raw Django model-field primitive (`str` / non-bool `int`), coercing valid primitives into the `Choices` member so `.label` stays available in templates and sandbox dropdowns display human-readable labels.

### Custom Parameters and Multiple Types

Subclass `BaseParam` (or `BaseCollectionParam` / `BaseNumericParam`) to define custom parameter descriptors. Support multiple Python types by setting `type` to a tuple or union (`|`):

```python
from dj_design_system.parameters import BaseParam


class RichTextParam(BaseParam):
    type = str | RichText
```

If all you need is "an instance of one of these classes", [`InstanceParam`](#instanceparam) does it without a subclass: `InstanceParam((str, "myapp.richtext.RichText"))`.

### ModelParam

`ModelParam` accepts a Django model instance and flattens its attributes into the template context. Subclass it with a `Meta` inner class:

```python
from dj_design_system.parameters import ModelParam


class ProfileParam(ModelParam):
    class Meta:
        model = "myapp.Profile"  # or the model class directly
        fields = ["display_name", "email", "is_verified", "role"]
        bool_css_classes = [("is_verified", "verified")]
        str_css_classes = ["role"]
        bool_data_attrs = [("is_verified", "verified")]
        str_data_attrs = ["role"]
```

#### Meta Options

- `model` (required): Django model class or `"app_label.ModelName"` string resolved lazily via the app registry.
- `fields` (required): Explicit list of attribute names to expose, or `"__all__"` for all concrete model fields (see the [security note on `__all__`](#security-fields-all) below).
- `bool_css_classes` / `str_css_classes` (optional): Field names or `(field, class_name)` tuples generating `{param_name}-`-prefixed CSS classes.
- `bool_data_attrs` / `str_data_attrs` (optional): Field names or `(field, attr_name)` tuples emitting unprefixed `data-<attr-name>` attributes formatted with the parameter's `attr_style` and `allow_empty_attr` settings.
- `abstract = True`: Marks an intermediate base class that does not define `model`/`fields`.

#### Template Context

Model attributes are flattened into the context with the parameter name as a prefix, using underscore separation. For example, a parameter named `user` with `fields = ["first_name", "email"]` produces `user_first_name` and `user_email`:

```python
class UserCardComponent(TagComponent):
    user = UserParam("The user to display.")
```

```htmldjango
{# myapp/components/user_card.html #}
<div class="user-card {{ classes }}">
  <h3>{{ user_first_name }} {{ user_last_name }}</h3>
  <p>{{ user_email }}</p>
</div>
```

#### CSS Classes

CSS classes are namespaced with the parameter name to avoid collisions. Given:

```python
class Meta:
    model = "auth.User"
    fields = ["first_name", "is_active", "is_superuser", "role"]
    bool_css_classes = [("is_active", "active"), "is_superuser"]
    str_css_classes = [("first_name", "name"), "role"]
```

A user with `first_name="Andrew"`, `is_active=True`, `is_superuser=True`, `role="Employee"` would produce these classes:

```
user-active user-is_superuser user-name-Andrew user-role-Employee
```

Each entry in `bool_css_classes` and `str_css_classes` can be:

- A **string** — the attribute name is also used as the CSS class name.
- A **tuple** `(attribute, class_name)` — the attribute is read from the model, and `class_name` is used in the generated CSS class.

All CSS class and data-attribute config entries **must reference attributes that are listed in `Meta.fields`**. This is validated at class definition time for explicit field lists, and at runtime for `"__all__"`.

#### Security: `Meta.fields` and `__all__` {#security-fields-all}

> **Prefer explicit field lists over `"__all__"`.** Using `"__all__"` exposes every concrete field on the model — including fields that may contain sensitive data (e.g. password hashes, tokens, internal IDs). If any of these values appear in template context or CSS classes, they could be rendered into HTML visible to end users.
>
> When `"__all__"` is used:
>
> - All concrete model fields are exposed in the template context as `{param_name}_{field_name}`.
> - CSS class and data-attribute field validation is deferred to runtime rather than being caught at class definition time.
> - New fields added to the model in future migrations will be automatically exposed without explicit review.
>
> **Always use an explicit field list** unless you have reviewed all current and likely future fields on the model and are confident none are sensitive.

### UserParam

`UserParam` is a ready-made `ModelParam` for the project's `AUTH_USER_MODEL`. It exposes `first_name`, `last_name`, `email`, and `is_active`, with `is_active` configured as a boolean CSS class (`{param_name}-active` when truthy).

```python
from dj_design_system.parameters import UserParam


class ProfileCardComponent(TagComponent):
    template_format_str = "<div class='profile {classes}'>{user_first_name}</div>"
    user = UserParam("The user.")
```

### InstanceParam

`InstanceParam` accepts an instance of a class you name. Use it for components built on Django objects that are not model instances, such as a `Page`, a `Form` or a `BoundField`. Unlike `ModelParam`, it does not flatten attributes into the context: the template gets the object itself.

To drop in a rendered form field as is, use `FieldParam`. Use `InstanceParam(BoundField)` when the component needs the field's parts, such as its label, errors and help text.

```python
from django.core.paginator import Page

from dj_design_system.components import TagComponent
from dj_design_system.parameters import InstanceParam


class PaginationComponent(TagComponent):
    page = InstanceParam(Page, "The page to paginate.")
    form = InstanceParam("django.forms.BaseForm", required=False)
    amount = InstanceParam((int, "decimal.Decimal"), required=False)
```

- The first argument is a class, a dotted import path (resolved the first time it is needed), or a tuple of either.
- Subclasses are accepted, as with `isinstance`.
- A wrong type raises `TypeError` naming the expected and actual types.
- The usual options work too, such as `validators`, and `default_factory` for an object built per component.
- The object has no string form, so the REST API and canvas URLs cannot build it, and template snippets show it as a context variable (`page=page`).
- The gallery cannot build these objects from a URL or a form field. Give example values in the component's gallery variants (a `GalleryParameter` whose `value` is a callable works well, and `code` sets what the usage snippet shows). Canvases then take the value from the variant, and the sandbox shows the parameter as read-only.

## Meta Options

Components support an inner `Meta` class for configuration:

### `abstract = True`

Marks a component as abstract — it will not be discovered or registered. Use this for base classes that other components inherit from.

```python
class AbstractCard(TagComponent):
    class Meta:
        abstract = True
```

### `name = "custom_name"`

Override the auto-derived component name. By default, names are derived from the class name by stripping a `Component` suffix and converting to snake_case (e.g. `HeroCardComponent` → `hero_card`).

```python
class HeroCardComponent(TagComponent):
    class Meta:
        name = "hero"
```

### `positional_args = ["param1", "param2"]`

Declare parameters that can be passed as positional arguments in the template tag. Arguments are mapped to parameters in order.

```python
class LinkComponent(TagComponent):
    url = StrParam("The URL.")
    label = StrParam("Link text.")

    class Meta:
        positional_args = ["url", "label"]
```

Template usage: `{% link "/about" "About Us" %}` or `{% link url="/about" label="About Us" %}`

For `BlockComponent`, `content` is handled automatically and should NOT appear in `positional_args`.

`positional_args` are NOT inherited from parent classes. Each concrete component must declare its own if needed.

### `mutually_exclusive = [("param_a", "param_b"), ...]`

Declare pairs of parameters that cannot both be set at the same time. A `ValueError` is raised during `__init__()` if both members of any pair are provided.

```python
class IconButtonComponent(TagComponent):
    icon = StrParam("Icon name.", required=False)
    label = StrParam("Button label.", required=False)
    icon_only_label = StrParam(
        "Accessible label when no visible text is shown.", required=False
    )

    class Meta:
        mutually_exclusive = [("label", "icon_only_label")]
```

All param names referenced in `mutually_exclusive` must exist on the component — this is validated at class definition time and raises `ValueError` immediately if a name is wrong.

### `requires = [("dependent", "dependency"), ...]`

Declare that setting one parameter requires another to also be set. A `ValueError` is raised during `__init__()` if `dependent` is set but `dependency` is not.

```python
class IconButtonComponent(TagComponent):
    icon = StrParam("Icon name.", required=False)
    icon_label = StrParam("Accessible label for the icon.", required=False)

    class Meta:
        requires = [("icon", "icon_label")]
```

Setting `dependency` alone (without `dependent`) is always valid — the constraint only applies in one direction.

Both `mutually_exclusive` and `requires` can be combined on the same component, and multiple pairs can be declared in each list. Meta constraints are enforced before the [`validate_params()`](#validate_params) override hook runs.

## Override Hooks

### `validate_params()`

Override to enforce additional parameter constraints beyond what `Meta.mutually_exclusive` and `Meta.requires` can express. Called during `__init__()` after all parameters are set, and after Meta constraints have already been checked.

To check if a parameter was explicitly provided (rather than falling back to its `default`), use `self.param_has_been_set('param_name')`.

```python
def validate_params(self):
    if self.type == "warning" and self.embedded:
        raise ValueError("Embedded callouts cannot be warnings.")
        
    if self.param_has_been_set("icon") and not self.param_has_been_set("icon_label"):
        raise ValueError("Must provide icon_label when explicitly setting an icon.")
```

### `get_context()`

Override to add or modify template context variables beyond the auto-collected parameters and CSS classes.

```python
def get_context(self):
    ctx = super().get_context()
    ctx["icon"] = IconComponent(name=self.icon_name)
    return ctx
```

## Templates

Components can render via a co-located HTML file, an explicit `template_name` attribute, or an inline `template_format_str`. Exactly one of these should be used per component — combining `template_format_str` with any HTML-based template raises `ImproperlyConfigured` at startup.

### Auto-discovery: co-located HTML file

Place a `.html` file next to the component's `.py` file, named after the component (matching the auto-derived name — i.e. snake_case, `Component` suffix stripped). The file is picked up automatically at startup; no extra configuration on the class is needed:

```
myapp/components/button/
    button.py      # defines ButtonComponent (name: "button")
    button.html    # discovered automatically
    button.css     # also discovered automatically (static)
    button.js      # also discovered automatically (static)
```

The template is served through `ComponentsTemplateLoader` under the name `{app_label}/components/{path}/{name}.html`. Django's full template language is available — `{% for %}`, `{% if %}`, `{% load %}`, `{% url %}`, etc.

The template context is the same dict that `get_context()` produces: all declared parameters, their HTML attributes, their CSS classes, and any extra variables you add in a `get_context()` override.

#### Auto-collected template context

In addition to explicitly declared parameters, components automatically receive several context variables for HTML templating:
- `{classes}`: The compiled string of all `css_class` configurations.
- `{attrs}`: The compiled string of all `attr` and `data_attr` HTML attributes securely escaped.
- `{param_name}_attr`: Individual string representation of the HTML attribute mapped from `param_name`.

> **Automatic setup.** `ComponentsTemplateLoader` is registered automatically when using Django's default `TEMPLATES` configuration. If you declare custom template loaders explicitly, see [Manual Template Loader & Static Finder Setup](configuration.md#manual-template-loader-static-finder-setup).

### Explicit `template_name`

Set `template_name` directly on the class to point at any template the Django loader chain can find. This is useful when a component shares a template with another, or when the template lives outside the `components/` directory:

```python
class HeroCardComponent(TagComponent):
    template_name = "myapp/components/card/shared_card.html"
    title = StrParam("Card title.")
```

When both `template_name` and a co-located `.html` file exist, `template_name` wins silently — the explicit declaration takes precedence.

### Inline `template_format_str`

For simple components that don't need the full template engine, set `template_format_str` on the class. Rendering uses Django's `format_html`, so context variables are auto-escaped and positional braces are used:

```python
class BadgeComponent(TagComponent):
    template_format_str = "<span class='badge {classes}'>{label}</span>"
    label = StrParam("Badge text.")
```

Note that `template_format_str` does **not** support Django template tags (`{% if %}`, `{% for %}`, etc.). If you need those, use a co-located HTML file instead.

### Precedence summary

| Source                          | Precedence        | Notes                                            |
| ------------------------------- | ----------------- | ------------------------------------------------ |
| `template_name` class attribute | Highest           | Points at any template the loader chain can find |
| Co-located `{name}.html` file   | Middle            | Auto-discovered at startup                       |
| `template_format_str`           | Lowest / fallback | No template engine; uses `format_html`           |

Mixing `template_format_str` with an HTML-based source (`template_name` or co-located file) raises `ImproperlyConfigured` at startup.

### Custom `render()`

If none of the template options fit, override `render()` and build the HTML yourself. It **must return safe HTML**: use `format_html` (which escapes parameter values) or `mark_safe`, never a plain `str` built with f-strings or concatenation.

```python
from django.utils.html import format_html


class CardComponent(BlockComponent):
    title = StrParam("The card title.")

    class Meta:
        slots = {"body": Slot(required=True)}

    def render(self):
        return format_html(
            "<div class='card {}'><h3>{}</h3>{}</div>",
            self.get_classes_string(),
            self.title,  # escaped
            self.slots["body"],  # slots are already safe, so passed through
        )
```

A plain `str` appears to work inside templates, because Django doesn't escape a template tag's output. The gallery canvas does escape it, so the component shows as literal HTML in its preview, with a warning explaining why. Avoid wrapping an f-string in `mark_safe` if it interpolates parameter values: the gallery sandbox sets parameters from the URL, so unescaped values there are a reflected XSS risk.

### `get_classes_string()`

Override to customise the CSS class string generation.

```python
def get_classes_string(self):
    return f"content-icon {super().get_classes_string()}".strip()
```

## Component Media

Components can declare the CSS and JS files they need to render correctly. This is exposed through `ComponentInfo.media` (from the registry) and `MyComponent.get_media()` (on the class itself), both of which return a `ComponentMedia` object with `css` and `js` attributes — each a list of Django static URL strings.

### Auto-discovery

By default, the registry looks for a CSS file and a JS file **in the same directory as the component's Python file**, named after the component. For example, if the component name is `icon`, it looks for `icon.css` and `icon.js` next to the Python file. Only files that actually exist on disk are included.

```
myapp/components/icon/
    component.py       # defines IconComponent (name: "icon")
    icon.css           # automatically discovered
    icon.js            # automatically discovered
```

The resulting static URL would be `myapp/components/icon/icon.css`.

### Explicit Media class

Add a `Media` inner class to declare additional CSS or JS files beyond those found by auto-discovery. This uses the same convention as Django form widgets. Provide full Django static URL paths, or external URLs starting with `http://`, `https://` or `//`, which are used as-is:

```python
class IconComponent(TagComponent):
    """Renders an SVG icon."""

    name = StrParam("The icon name.")

    class Media:
        css = [
            "myapp/components/icon/icon-extra.css",
            "https://cdn.example.com/icon-font.css",
        ]
        js = "myapp/components/icon/icon.js"  # single string is also accepted
```

Auto-discovery always runs regardless of whether a `Media` class is present. Explicit `Media` entries appear first in the merged result; co-located files found by auto-discovery are appended (duplicates are removed).

### Inheritance

Media definitions are merged across the MRO (method resolution order), with parent media appearing first and child additions appended. Duplicate paths are removed.

```python
class BaseCard(TagComponent):
    class Media:
        css = ["myapp/components/card/base.css"]


class FancyCard(BaseCard):
    class Media:
        css = ["myapp/components/card/fancy.css"]


# FancyCard.get_media().css ==
# ["myapp/components/card/base.css", "myapp/components/card/fancy.css"]
```

### Accessing media in code

```python
from dj_design_system import component_registry

# Via the registry
info = component_registry.get_by_name("icon", app_label="myapp")
print(info.media.css)  # ['myapp/components/icon/icon.css']
print(info.media.js)  # []

# Via the component class directly
from myapp.components.icon import IconComponent

media = IconComponent.get_media()
print(media.css)
```

## Documentation

### Markdown files

Place an `index.md` file in a component's directory to add documentation
that appears below the parameters table on the component's gallery page.
Other `.md` files appear as standalone document nodes in the sidebar.

### Live demos in documentation

Use fenced `canvas` blocks to embed live component previews in any
markdown file. The syntax mirrors the template tag usage:

````markdown
```canvas
{% icon "check" size="large" %}
```
````

Each block renders as a widget with a live preview and a
syntax-highlighted code block. See the
[gallery documentation](gallery.md#live-demos-in-markdown) for full
details.
