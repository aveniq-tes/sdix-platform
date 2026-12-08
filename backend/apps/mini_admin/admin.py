from django.contrib import admin
from unfold.admin import ModelAdmin

from .models import MiniAdminAuditLog, MiniAdminIdentity


@admin.register(MiniAdminIdentity)
class MiniAdminIdentityAdmin(ModelAdmin):
    list_display = ("email", "user", "created_at", "updated_at")
    search_fields = ("email", "user__username")
    readonly_fields = ("created_at", "updated_at")
    raw_id_fields = ("user",)


@admin.register(MiniAdminAuditLog)
class MiniAdminAuditLogAdmin(ModelAdmin):
    list_display = ("created_at", "event_type", "actor", "target_type", "target_id", "ip_address")
    list_filter = ("event_type", "target_type")
    search_fields = ("actor__username", "target_id")
    readonly_fields = (
        "actor",
        "event_type",
        "target_type",
        "target_id",
        "ip_address",
        "user_agent",
        "metadata",
        "created_at",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
