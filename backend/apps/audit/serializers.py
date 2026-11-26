from rest_framework import serializers
from .models import AuditEvent

class AuditEventSerializer(serializers.ModelSerializer):
    actor_username = serializers.CharField(source='actor.username', read_only=True, default=None, allow_null=True)
    class Meta:
        model = AuditEvent
        fields = ['id','event_type','target_type','target_id','actor_username','correlation_id','metadata','created_at']
        read_only_fields = fields
