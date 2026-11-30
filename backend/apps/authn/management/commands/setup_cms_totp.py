import secrets

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django_otp.plugins.otp_totp.models import TOTPDevice


class Command(BaseCommand):
    help = "Provision an authenticator-app device for a staff user's CMS access."

    def add_arguments(self, parser):
        parser.add_argument("--username", required=True)

    def handle(self, *args, **options):
        username = options["username"]
        User = get_user_model()
        user = User.objects.filter(username=username, is_active=True, is_staff=True).first()
        if user is None:
            raise CommandError("An active staff account with that username was not found.")

        if TOTPDevice.objects.filter(user=user).exists():
            raise CommandError(
                "This account already has a TOTP device. Revoke the existing device "
                "through the approved recovery procedure before provisioning another."
            )

        device = TOTPDevice.objects.create(
            user=user,
            name="SDIX CMS authenticator",
            confirmed=False,
            key=secrets.token_hex(20),
        )
        self.stdout.write(self.style.SUCCESS("TOTP device created but not yet confirmed."))
        self.stdout.write(
            "Add this provisioning URI to an authenticator app, then sign in at the "
            "private CMS path using the generated time-based code:"
        )
        self.stdout.write(device.config_url)
        self.stdout.write(
            self.style.WARNING(
                "Treat this URI as a secret. It grants the ability to generate CMS "
                "verification codes. Deliver it only through a trusted operator session."
            )
        )
