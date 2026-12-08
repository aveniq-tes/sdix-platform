from django.contrib import admin
from unfold.admin import ModelAdmin

from .models import Finding,FindingReview,InspectionRun

@admin.register(InspectionRun)
class InspectionRunAdmin(ModelAdmin):
 list_display=('created_at','state','organization','dataset_version','requested_by')
 list_filter=('state','created_at')
 readonly_fields=[f.name for f in InspectionRun._meta.fields]
 def has_add_permission(self,request): return False
 def has_change_permission(self,request,obj=None): return False
 def has_delete_permission(self,request,obj=None): return False

@admin.register(Finding)
class FindingAdmin(ModelAdmin):
 list_display=('code','severity','category','run','created_at')
 list_filter=('severity','category','created_at')
 readonly_fields=[f.name for f in Finding._meta.fields]
 def has_add_permission(self,request): return False
 def has_change_permission(self,request,obj=None): return False
 def has_delete_permission(self,request,obj=None): return False

@admin.register(FindingReview)
class FindingReviewAdmin(ModelAdmin):
 list_display=('finding','status','reviewer','created_at')
 readonly_fields=[f.name for f in FindingReview._meta.fields]
 def has_add_permission(self,request): return False
 def has_change_permission(self,request,obj=None): return False
 def has_delete_permission(self,request,obj=None): return False
