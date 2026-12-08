from django.contrib import admin
from unfold.admin import ModelAdmin, TabularInline

from .models import Dataset, DatasetVersion

class VersionInline(TabularInline):
    model = DatasetVersion
    extra = 0
    readonly_fields = ('version_number','checksum_sha256','byte_size','record_count','created_by','created_at')
    can_delete = False

@admin.register(Dataset)
class DatasetAdmin(ModelAdmin):
    list_display = ('name','organization','status','created_by','created_at')
    list_filter = ('status',)
    search_fields = ('name','organization__name')
    inlines = [VersionInline]

@admin.register(DatasetVersion)
class DatasetVersionAdmin(ModelAdmin):
    readonly_fields = [f.name for f in DatasetVersion._meta.fields]
    def has_add_permission(self, request): return False
    def has_change_permission(self, request, obj=None): return False
    def has_delete_permission(self, request, obj=None): return False
