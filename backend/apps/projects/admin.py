from django.contrib import admin
from unfold.admin import ModelAdmin, TabularInline

from .models import ProjectDataset, ResearchProject


class ProjectDatasetInline(TabularInline):
    model = ProjectDataset
    extra = 0
    readonly_fields = ("dataset_version", "added_by", "purpose", "created_at")
    can_delete = False


@admin.register(ResearchProject)
class ResearchProjectAdmin(ModelAdmin):
    list_display = ("title", "organization", "status", "created_by", "updated_at")
    list_filter = ("status", "organization")
    search_fields = ("title", "research_question", "organization__name")
    readonly_fields = ("id", "created_by", "created_at", "updated_at")
    inlines = (ProjectDatasetInline,)
