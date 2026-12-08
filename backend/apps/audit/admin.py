from django.contrib import admin
from unfold.admin import ModelAdmin

from .models import AuditEvent

@admin.register(AuditEvent)
class AuditEventAdmin(ModelAdmin):
    list_display = ('created_at','event_type','organization','actor','target_type','target_id')
    list_filter = ('event_type','created_at')
    search_fields = ('target_id','actor__username','organization__name','correlation_id')
    readonly_fields = [field.name for field in AuditEvent._meta.fields]
    def has_add_permission(self, request): return False
    def has_change_permission(self, request, obj=None): return False
    def has_delete_permission(self, request, obj=None): return False
