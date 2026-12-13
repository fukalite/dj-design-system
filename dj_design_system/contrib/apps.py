from django.apps import AppConfig

from dj_design_system.config import AppSettings, FlattenStrategy


class ContribAppConfig(AppConfig):
    """Base AppConfig for the ``dj_design_system.contrib`` apps.

    Subclasses set ``name`` and ``label``. The label doubles as the tag
    prefix, folders are flattened and short names are off, so components
    register only as ``{% <label>__<name> %}``. A project can still override either in
    ``DJ_DESIGN_SYSTEM.apps``.

    ``requires`` lists the app names (as written in ``INSTALLED_APPS``)
    that must also be installed. ``check_contrib_requirements`` reports
    any that are missing.
    """

    default_auto_field = "django.db.models.BigAutoField"
    requires: tuple[str, ...] = ("dj_design_system",)

    @property
    def design_system(self) -> AppSettings:
        return AppSettings(
            prefix=self.label,
            flatten=FlattenStrategy.ALL,
            short_names=False,
        )

    def ready(self) -> None:
        from dj_design_system.contrib import checks  # noqa: F401
