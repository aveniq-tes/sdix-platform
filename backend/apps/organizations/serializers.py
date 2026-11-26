from django.db import transaction
from django.utils.text import slugify
from rest_framework import serializers
from .models import Membership, Organization
from apps.audit.services import record_event

class OrganizationSerializer(serializers.ModelSerializer):
    current_user_role = serializers.SerializerMethodField()
    class Meta:
        model = Organization
        fields = ['id','name','slug','created_at','current_user_role']
        read_only_fields = ['id','slug','created_at','current_user_role']
    def get_current_user_role(self, obj):
        request = self.context.get('request')
        if not request or not request.user.is_authenticated: return None
        m = obj.memberships.filter(user=request.user, is_active=True).first()
        return m.role if m else None
    def create(self, validated_data):
        request = self.context['request']
        base = slugify(validated_data['name']) or 'organization'
        slug, suffix = base, 2
        while Organization.objects.filter(slug=slug).exists():
            slug = f'{base}-{suffix}'; suffix += 1
        with transaction.atomic():
            org = Organization.objects.create(slug=slug, **validated_data)
            Membership.objects.create(organization=org, user=request.user, role=Membership.Role.OWNER)
            record_event(organization=org, actor=request.user, event_type='organization.created', target_type='organization', target_id=org.pk, request=request, metadata={'member_role':'owner'})
        return org

class MembershipSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source='user.username', read_only=True)
    email = serializers.EmailField(source='user.email', read_only=True)
    class Meta:
        model = Membership
        fields = ['id','username','email','role','is_active','joined_at']
        read_only_fields = fields
