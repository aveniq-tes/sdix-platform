from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APIClient
from apps.organizations.models import Membership, Organization
from .models import AuditEvent
from .services import record_event
from apps.authn.services import create_api_key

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
 def test_queryset_mutation_is_append_only(self):
  event=record_event(organization=self.org,actor=self.user,event_type='test.created',target_type='test',target_id='x')
  with self.assertRaises(ValidationError):
   AuditEvent.objects.filter(pk=event.pk).update(event_type='changed')
  with self.assertRaises(ValidationError):
   AuditEvent.objects.filter(pk=event.pk).delete()
 def test_base_manager_mutation_is_append_only(self):
  event=record_event(organization=self.org,actor=self.user,event_type='test.created',target_type='test',target_id='base-manager-test')
  with self.assertRaises(ValidationError):
   AuditEvent._base_manager.filter(pk=event.pk).update(event_type='changed')
  with self.assertRaises(ValidationError):
   AuditEvent._base_manager.filter(pk=event.pk).delete()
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




 def test_api_key_cannot_read_another_organizations_audit_events(self):
   beta_user=User.objects.create_user(username='beta-owner',password='Strong-password-123')
   beta_org=Organization.objects.create(name='Beta org',slug='beta-org')

   Membership.objects.create(
    organization=beta_org,
    user=self.user,
    role=Membership.Role.AUDITOR,
   )

   record_event(
    organization=beta_org,
    actor=beta_user,
    event_type='test.foreign',
    target_type='test',
    target_id='beta-123',
   )

   key,token=create_api_key(
    organization=self.org,
    user=self.user,
    name='alpha audit key',
    scopes=['audit.read'],
   )

   response=APIClient().get(
    f'/api/v1/organizations/{beta_org.pk}/audit-events/',
    HTTP_AUTHORIZATION=f'Bearer {token}',
   )

   self.assertEqual(response.status_code,404)
