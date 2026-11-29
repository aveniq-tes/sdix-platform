from django.core.management.base import BaseCommand
from apps.research_execution.lifecycle_services import recover_expired_attempts


class Command(BaseCommand):
    help = "Recover expired executor leases and queue safe retry attempts."

    def add_arguments(self, parser):
        parser.add_argument("--max-attempts", type=int, default=3)

    def handle(self, *args, **options):
        maximum = options["max_attempts"]
        if maximum < 1 or maximum > 10:
            self.stderr.write("max-attempts must be between 1 and 10")
            return
        recovered = recover_expired_attempts(max_attempts=maximum)
        self.stdout.write(self.style.SUCCESS(f"Processed {len(recovered)} expired attempts."))
