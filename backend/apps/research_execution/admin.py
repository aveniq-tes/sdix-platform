from django.contrib import admin
from django.utils import timezone

from .attempt_models import ExecutionAttempt, ExecutionEvent, ExecutorCredential


@admin.register(ExecutorCredential)
class ExecutorCredentialAdmin(admin.ModelAdmin):
    list_display = ("name", "prefix", "enabled", "created_at", "last_used_at", "revoked_at")
    search_fields = ("name", "prefix")
    readonly_fields = ("id", "prefix", "secret_sha256", "created_at", "last_used_at")
    actions = ["revoke_selected"]

    @admin.action(description="Revoke selected executor credentials")
    def revoke_selected(self, request, queryset):
        queryset.filter(revoked_at__isnull=True).update(
            revoked_at=timezone.now(), enabled=False,
        )


@admin.register(ExecutionAttempt)
class ExecutionAttemptAdmin(admin.ModelAdmin):
    list_display = ("id", "execution", "attempt_number", "state", "executor_identity", "lease_expires_at")
    readonly_fields = tuple(field.name for field in ExecutionAttempt._meta.fields)
    search_fields = ("id", "executor_identity")


@admin.register(ExecutionEvent)
class ExecutionEventAdmin(admin.ModelAdmin):
    list_display = ("created_at", "event_type", "actor_type", "actor_identity", "execution", "attempt")
    readonly_fields = tuple(field.name for field in ExecutionEvent._meta.fields)
    search_fields = ("event_type", "actor_identity", "execution__id")
