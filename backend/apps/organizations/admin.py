from django.contrib import admin
from unfold.admin import ModelAdmin, TabularInline

from .models import Membership, Organization

class MembershipInline(TabularInline):
    model = Membership
    extra = 0

@admin.register(Organization)
class OrganizationAdmin(ModelAdmin):
    list_display = ('name','slug','created_at')
    search_fields = ('name','slug')
    inlines = [MembershipInline]

@admin.register(Membership)
class MembershipAdmin(ModelAdmin):
    list_display = ('organization','user','role','is_active','joined_at')
    list_filter = ('role','is_active')
