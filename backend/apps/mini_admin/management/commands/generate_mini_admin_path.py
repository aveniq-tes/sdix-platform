import secrets

from django.core.management.base import BaseCommand

from config.admin_path import resolve_admin_path


class Command(BaseCommand):
    help = "Generate a cryptographically secure value for MINI_ADMIN_PATH."

    def handle(self, *args, **options):
        value = f"sdix-mini-{secrets.token_urlsafe(32)}"
        admin_path = resolve_admin_path(
            value,
            debug=False,
            secret_key="",
            setting_name="MINI_ADMIN_PATH",
        )
        self.stdout.write(admin_path)