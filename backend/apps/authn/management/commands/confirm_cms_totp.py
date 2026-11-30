from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django_otp.plugins.otp_totp.models import TOTPDevice


class Command(BaseCommand):
    help = "Confirm a staff user's CMS authenticator after verifying its first code."

    def add_arguments(self, parser):
        parser.add_argument("--username", required=True)
        parser.add_argument("--token", required=True)

    def handle(self, *args, **options):
        User = get_user_model()
        user = User.objects.filter(
            username=options["username"],
            is_active=True,
            is_staff=True,
        ).first()
        if user is None:
            raise CommandError("An active staff account with that username was not found.")

        device = TOTPDevice.objects.filter(
            user=user,
            name="SDIX CMS authenticator",
            confirmed=False,
        ).first()
        if device is None:
            raise CommandError("No pending CMS authenticator enrollment was found.")

        token = options["token"].strip()
        if len(token) != 6 or not token.isdigit():
            raise CommandError("The authenticator code must contain exactly six digits.")

        if not device.verify_token(int(token)):
            raise CommandError("Authenticator code was not accepted. The device remains unconfirmed.")

        device.confirmed = True
        device.save(update_fields=["confirmed"])
        self.stdout.write(self.style.SUCCESS("CMS authenticator successfully confirmed."))
