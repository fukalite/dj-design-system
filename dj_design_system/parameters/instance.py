"""Parameter accepting an instance of an arbitrary Python class."""

from __future__ import annotations

import builtins
from typing import Any, TypeAlias, Unpack

from django.utils.module_loading import import_string

from dj_design_system.parameters.base import BaseParam, BaseParamKwargs


TypeSpec: TypeAlias = "type | str | tuple[type | str, ...]"


class InstanceParam(BaseParam):
    """A parameter that accepts an instance of a given Python class.

    Use it for components built on Django objects, such as a ``Page``,
    a ``Form`` or a ``BoundField``::

        from django.core.paginator import Page

        class PaginationComponent(TagComponent):
            page = InstanceParam(Page, "The page to paginate.")

    ``of`` may be a class, a dotted import path (resolved lazily, the first
    time it is needed), or a tuple of either::

        form = InstanceParam("django.forms.BaseForm")
        value = InstanceParam((int, "decimal.Decimal"))

    To drop in a rendered form field as is, use ``FieldParam``. Use
    ``InstanceParam(BoundField)`` when the component needs the field's parts,
    such as its label, errors and help text.

    Subclasses of the given class are accepted, as with ``isinstance``.
    The object is passed to the template as is. It has no string wire form,
    so ``deserialize`` only passes instances through.
    """

    def __init__(
        self,
        of: TypeSpec,
        description: str | None = None,
        **kwargs: Unpack[BaseParamKwargs],
    ) -> None:
        if (
            not isinstance(of, (builtins.type, str, tuple))
            or of == ()
            or (
                isinstance(of, tuple)
                and not all(isinstance(item, (builtins.type, str)) for item in of)
            )
        ):
            raise TypeError(
                "InstanceParam expects a class, a dotted import path, "
                f"or a tuple of them, got {of!r}."
            )
        self._of = of
        super().__init__(description=description, **kwargs)

    @property
    def type(self) -> builtins.type | tuple[builtins.type, ...]:  # type: ignore[override]
        """Return the accepted class, or a tuple of classes, resolving paths."""
        if not hasattr(self, "_resolved_type"):
            resolved: builtins.type | tuple[builtins.type, ...]
            if isinstance(self._of, tuple):
                resolved = tuple(self._resolve(item) for item in self._of)
            else:
                resolved = self._resolve(self._of)
            self._resolved_type = resolved
        return self._resolved_type

    @staticmethod
    def _resolve(item: builtins.type | str) -> builtins.type:
        if isinstance(item, builtins.type):
            return item
        resolved = import_string(item)
        if not isinstance(resolved, builtins.type):
            raise TypeError(f"InstanceParam path {item!r} is not a class.")
        return resolved

    def deserialize(self, value: Any) -> Any:
        """Pass instances through; a wire string cannot build the object."""
        if self._is_optional_blank(value):
            return None
        if isinstance(value, self.type):
            return value
        raise ValueError(
            f"expected a {self.type_name} instance; "
            "InstanceParam values cannot be built from wire strings."
        )

    def format_for_template(self, param_name: str, value: Any) -> str:
        """Render the value as a template context variable name."""
        return param_name


def instance_param_names(component_class: Any) -> set[str]:
    """Return the names of a component's ``InstanceParam`` parameters.

    These values are live Python objects. They cannot travel in a canvas URL
    or a sandbox form, so the gallery takes them from the variant instead.
    """
    return {
        name
        for name, spec in component_class.get_params().items()
        if isinstance(spec, InstanceParam)
    }
