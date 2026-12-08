from django.contrib import admin
from unfold.admin import ModelAdmin

from .models import ResearchActivity


@admin.register(ResearchActivity)
class ResearchActivityAdmin(ModelAdmin):
    list_display = (
        "title",
        "activity_type",
        "project",
        "recorded_by",
        "occurred_at",
        "recorded_at",
    )
    list_filter = ("activity_type", "recorded_at")
    search_fields = ("title", "content", "project__title", "recorded_by__username")
    readonly_fields = (
        "id",
        "project",
        "activity_type",
        "title",
        "content",
        "details",
        "occurred_at",
        "recorded_by",
        "dataset_version",
        "inspection_run",
        "supersedes",
        "recorded_at",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
