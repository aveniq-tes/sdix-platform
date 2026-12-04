from django.apps import AppConfig


class TransformationsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.transformations"

    def ready(self):
        from . import signals  # noqa: F401
