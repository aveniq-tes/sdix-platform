from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APIClient
from apps.organizations.models import Membership, Organization
from .models import AuditEvent
from .services import record_event

User=get_user_model()
class AuditEventTests(TestCase):
 def setUp(self):
  self.user=User.objects.create_user(username='auditor-test',password='Strong-password-123')
  self.org=Organization.objects.create(name='Audit org',slug='audit-org')
  Membership.objects.create(organization=self.org,user=self.user,role='owner')
 def test_event_is_append_only(self):
  event=record_event(organization=self.org,actor=self.user,event_type='test.created',target_type='test',target_id='x',metadata={'version_number':2,'private_note':'should not be retained'})
  self.assertEqual(event.metadata,{'version_number':2})
  event.event_type='changed'
  with self.assertRaises(ValidationError): event.save()
  with self.assertRaises(ValidationError): event.delete()
 def test_org_audit_api_requires_privileged_membership(self):
  client=APIClient(); client.force_authenticate(self.user)
  record_event(organization=self.org,actor=self.user,event_type='test.event',target_type='test',target_id='123')
  response=client.get(f'/api/v1/organizations/{self.org.pk}/audit-events/')
  self.assertEqual(response.status_code,200)
  member=User.objects.create_user(username='regular',password='Strong-password-123')
  Membership.objects.create(organization=self.org,user=member,role='member')
  client.force_authenticate(member)
  denied=client.get(f'/api/v1/organizations/{self.org.pk}/audit-events/')
  self.assertEqual(denied.status_code,404)
