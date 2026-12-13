from dj_design_system.config import AppSettings, FlattenStrategy
from dj_design_system.contrib.apps import ContribAppConfig


class DjangoAdminConfig(ContribAppConfig):
    default = True
    name = "dj_design_system.contrib.django_admin"
    label = "dds_django_admin"
    verbose_name = "Design system: Django admin"
    # The tag prefix is shorter than the label: {% dds_admin__pagination %}.
    design_system = AppSettings(
        prefix="dds_admin",
        flatten=FlattenStrategy.ALL,
        short_names=False,
    )
    requires = (
        "dj_design_system",
        "dj_design_system.contrib.navigation",
        "django.contrib.admin",
    )

    def ready(self) -> None:
        super().ready()
        from dj_design_system.contrib.django_admin import checks  # noqa: F401
