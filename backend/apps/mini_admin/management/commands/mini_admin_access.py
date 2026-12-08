from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from apps.mini_admin.constants import (
    FULL_DJANGO_ADMIN_GROUP,
    MINI_ADMIN_ACCESS_GROUP,
    MINI_ADMIN_MANAGER_GROUP,
)
from apps.mini_admin.services import set_mini_admin_groups_from_command

User = get_user_model()


class Command(BaseCommand):
    help = (
        "Explicitly grant or revoke mini admin group membership for an existing "
        "user. Mini admin access is never granted automatically."
    )

    def add_arguments(self, parser):
        parser.add_argument("username")
        parser.add_argument(
            "--manager",
            action="store_true",
            help="Also add the Mini Admin Manager group.",
        )
        parser.add_argument(
            "--full-admin",
            action="store_true",
            help="Also add the Full Django Admin Access marker group.",
        )
        parser.add_argument(
            "--revoke",
            action="store_true",
            help="Revoke mini admin groups instead of granting them.",
        )

    def handle(self, *args, **options):
        username = options["username"]
        try:
            user = User.objects.get(username=username)
        except User.DoesNotExist:
            raise CommandError(f"No user named {username!r} exists.") from None

        groups = [MINI_ADMIN_ACCESS_GROUP]
        if options["manager"]:
            groups.append(MINI_ADMIN_MANAGER_GROUP)
        if options["full_admin"]:
            groups.append(FULL_DJANGO_ADMIN_GROUP)

        set_mini_admin_groups_from_command(
            target=user,
            group_names=groups,
            revoke=options["revoke"],
        )
        if options["revoke"]:
            self.stdout.write(
                self.style.SUCCESS(f"Revoked mini admin groups from {username}.")
            )
            return

        self.stdout.write(
            self.style.SUCCESS(f"Granted mini admin groups to {username}.")
        )
