from django.contrib import admin
from unfold.admin import ModelAdmin

from .models import APIKey

@admin.register(APIKey)
class APIKeyAdmin(ModelAdmin):
 list_display=('name','prefix','organization','user','created_at','expires_at','revoked_at','last_used_at')
 list_filter=('created_at','expires_at','revoked_at')
 search_fields=('name','prefix','organization__name','user__username')
 readonly_fields=[f.name for f in APIKey._meta.fields]
 def has_add_permission(self,request): return False
 def has_change_permission(self,request,obj=None): return False
 def has_delete_permission(self,request,obj=None): return False
