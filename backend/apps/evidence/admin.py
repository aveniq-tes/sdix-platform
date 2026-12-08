from django.contrib import admin
from unfold.admin import ModelAdmin

from .models import Claim,ClaimAssessment,ClaimEvidenceLink,EvidenceItem

@admin.register(Claim)
class ClaimAdmin(ModelAdmin):
    list_display=('category','organization','dataset','created_by','created_at')
    list_filter=('category','created_at')
    search_fields=('statement','organization__name')
    readonly_fields=[f.name for f in Claim._meta.fields]
    def has_add_permission(self,request): return False
    def has_change_permission(self,request,obj=None): return False
    def has_delete_permission(self,request,obj=None): return False

@admin.register(EvidenceItem)
class EvidenceItemAdmin(ModelAdmin):
    list_display=('kind','title','organization','created_by','created_at')
    list_filter=('kind','created_at')
    search_fields=('title','description','organization__name')
    readonly_fields=[f.name for f in EvidenceItem._meta.fields]
    def has_add_permission(self,request): return False
    def has_change_permission(self,request,obj=None): return False
    def has_delete_permission(self,request,obj=None): return False

@admin.register(ClaimEvidenceLink)
class ClaimEvidenceLinkAdmin(ModelAdmin):
    list_display=('claim','evidence','relation','created_by','created_at')
    readonly_fields=[f.name for f in ClaimEvidenceLink._meta.fields]
    def has_add_permission(self,request): return False
    def has_change_permission(self,request,obj=None): return False
    def has_delete_permission(self,request,obj=None): return False

@admin.register(ClaimAssessment)
class ClaimAssessmentAdmin(ModelAdmin):
    list_display=('claim','status','method','reviewer','created_at')
    list_filter=('status','method','created_at')
    readonly_fields=[f.name for f in ClaimAssessment._meta.fields]
    def has_add_permission(self,request): return False
    def has_change_permission(self,request,obj=None): return False
    def has_delete_permission(self,request,obj=None): return False
