from django.core.management.base import BaseCommand, CommandError
from apps.research_execution.attempt_models import issue_executor_credential


class Command(BaseCommand):
    help = "Create a machine executor credential (plaintext is shown exactly once)."

    def add_arguments(self, parser):
        parser.add_argument("--name", required=True, help="Human-readable executor name.")

    def handle(self, *args, **options):
        name = options["name"].strip()
        if not name:
            raise CommandError("Credential name cannot be empty.")
        credential, token = issue_executor_credential(name)
        self.stdout.write(self.style.SUCCESS("Executor credential created. Store it securely; it cannot be retrieved again."))
        self.stdout.write(f"Credential ID: {credential.pk}")
        self.stdout.write(f"Prefix: {credential.prefix}")
        self.stdout.write(f"Token: {token}")
