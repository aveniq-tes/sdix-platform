from django.contrib import admin
from unfold.admin import ModelAdmin

from .models import AccessGrant,GrantEvent,PolicyDecision

@admin.register(AccessGrant)
class AccessGrantAdmin(ModelAdmin):
 list_display=('organization','dataset','action','purpose','grantor','created_at')
 list_filter=('action','purpose','created_at')
 readonly_fields=[f.name for f in AccessGrant._meta.fields]
 def has_add_permission(self,request): return False
 def has_change_permission(self,request,obj=None): return False
 def has_delete_permission(self,request,obj=None): return False

@admin.register(GrantEvent)
class GrantEventAdmin(ModelAdmin):
 list_display=('grant','event_type','actor','created_at')
 readonly_fields=[f.name for f in GrantEvent._meta.fields]
 def has_add_permission(self,request): return False
 def has_change_permission(self,request,obj=None): return False
 def has_delete_permission(self,request,obj=None): return False

@admin.register(PolicyDecision)
class PolicyDecisionAdmin(ModelAdmin):
 list_display=('created_at','allowed','reason_code','subject','dataset','action','purpose')
 list_filter=('allowed','action','purpose','created_at')
 readonly_fields=[f.name for f in PolicyDecision._meta.fields]
 def has_add_permission(self,request): return False
 def has_change_permission(self,request,obj=None): return False
 def has_delete_permission(self,request,obj=None): return False
