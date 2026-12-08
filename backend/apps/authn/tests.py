from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient
from apps.organizations.models import Membership,Organization
from apps.datasets.models import Dataset
from .models import APIKey
from .services import create_api_key

User=get_user_model()
class APIKeyAuthenticationTests(TestCase):
 def setUp(self):
  self.user=User.objects.create_user(username='key-owner',password='Strong-password-123')
  self.org=Organization.objects.create(name='Key org',slug='key-org')
  Membership.objects.create(organization=self.org,user=self.user,role='owner')
  self.dataset=Dataset.objects.create(organization=self.org,name='Key dataset',created_by=self.user)
  self.client=APIClient()

 def test_key_creation_endpoint_returns_secret_once(self):
  self.client.force_authenticate(self.user)
  response=self.client.post(f'/api/v1/organizations/{self.org.pk}/api-keys/',{'name':'integration key','scopes':['datasets.read']},format='json')
  self.assertEqual(response.status_code,201)
  self.assertIn('token',response.data)
  token=response.data['token']
  self.assertEqual(response.data['scopes'],['datasets.read'])
  self.client.force_authenticate(None)
  listing=self.client.get(f'/api/v1/organizations/{self.org.pk}/api-keys/',HTTP_AUTHORIZATION=f'Bearer {token}')
  self.assertEqual(listing.status_code,403)

 def test_key_authenticates_and_scoped_read_works(self):
  key,token=create_api_key(organization=self.org,user=self.user,name='read key',scopes=['organizations.read','datasets.read'])
  response=self.client.get(f'/api/v1/organizations/{self.org.pk}/datasets/',HTTP_AUTHORIZATION=f'Bearer {token}')
  self.assertEqual(response.status_code,200)
  self.assertEqual(key.secret_hash,APIKey.hash_secret(token.split('.',1)[1]))

 def test_api_key_without_audit_scope_cannot_read_audit_events(self):
  key,token=create_api_key(organization=self.org,user=self.user,name='dataset-only',scopes=['datasets.read'])
  response=self.client.get(f'/api/v1/organizations/{self.org.pk}/audit-events/',HTTP_AUTHORIZATION=f'Bearer {token}')
  self.assertEqual(response.status_code,403)

 def test_read_scope_cannot_write_dataset(self):
  key,token=create_api_key(organization=self.org,user=self.user,name='read only',scopes=['datasets.read'])
  response=self.client.post(f'/api/v1/organizations/{self.org.pk}/datasets/',{'name':'Unauthorized'},format='json',HTTP_AUTHORIZATION=f'Bearer {token}')
  self.assertEqual(response.status_code,403)

 def test_revoked_key_is_rejected(self):
  key,token=create_api_key(organization=self.org,user=self.user,name='revocable',scopes=['datasets.read'])
  key.revoked_at=__import__('django.utils.timezone',fromlist=['now']).now();key.save(update_fields=['revoked_at'])
  response=self.client.get(f'/api/v1/organizations/{self.org.pk}/datasets/',HTTP_AUTHORIZATION=f'Bearer {token}')
  self.assertEqual(response.status_code,401)
 def test_expired_key_is_rejected(self):
  from django.utils import timezone
  from datetime import timedelta
  key,token=create_api_key(organization=self.org,user=self.user,name='expired',scopes=['datasets.read'],expires_at=timezone.now()-timedelta(days=1))
  response=self.client.get(f'/api/v1/organizations/{self.org.pk}/datasets/',HTTP_AUTHORIZATION=f'Bearer {token}')
  self.assertEqual(response.status_code,401)
 def test_inactive_membership_invalidates_key(self):
  key,token=create_api_key(organization=self.org,user=self.user,name='membership',scopes=['datasets.read'])
  Membership.objects.filter(organization=self.org,user=self.user).update(is_active=False)
  response=self.client.get(f'/api/v1/organizations/{self.org.pk}/datasets/',HTTP_AUTHORIZATION=f'Bearer {token}')
  self.assertEqual(response.status_code,401)

 def test_api_key_serializer_accepts_all_required_scopes(self):
  from .serializers import APIKeyCreateSerializer, VALID_SCOPES

  required_scopes = {
   "lineage.read",
   "lineage.write",
   "lineage.map",
   "policy.change.read",
   "policy.change.simulate",
   "readiness.read",
   "readiness.create",
  }

  self.assertTrue(required_scopes.issubset(VALID_SCOPES))

  serializer = APIKeyCreateSerializer(data={
   "name": "scope validation test",
   "scopes": sorted(required_scopes),
  })

  self.assertTrue(serializer.is_valid(), serializer.errors)


 def test_role_demotion_invalidates_api_key(self):
  key,token=create_api_key(
   organization=self.org,
   user=self.user,
   name='demotion test',
   scopes=['datasets.read'],
  )

  Membership.objects.filter(
   organization=self.org,
   user=self.user,
  ).update(role=Membership.Role.MEMBER)

  response=self.client.get(
   f'/api/v1/organizations/{self.org.pk}/datasets/',
   HTTP_AUTHORIZATION=f'Bearer {token}',
  )

  self.assertEqual(response.status_code,401)



    def test_malformed_key_identifiers_return_401_not_500(self):
        tokens = (
            "sdix_api_not-a-uuid.secret",
            "sdix_api_.secret",
            f"sdix_api_{'a' * 5000}.secret",
            "sdix_api_missing-separator",
        )
        for token in tokens:
            with self.subTest(token=token[:40]):
                response = self.client.get(
                    f"/api/v1/organizations/{self.org.pk}/datasets/",
                    HTTP_AUTHORIZATION=f"Bearer {token}",
                )
                self.assertEqual(response.status_code, 401)

    def test_api_key_last_used_writes_are_rate_limited(self):
        from datetime import timedelta
        from django.utils import timezone

        key, token = create_api_key(
            organization=self.org,
            user=self.user,
            name="usage tracking",
            scopes=["datasets.read"],
        )
        url = f"/api/v1/organizations/{self.org.pk}/datasets/"

        first_response = self.client.get(
            url,
            HTTP_AUTHORIZATION=f"Bearer {token}",
        )
        self.assertEqual(first_response.status_code, 200)
        key.refresh_from_db()
        first_used_at = key.last_used_at
        self.assertIsNotNone(first_used_at)

        second_response = self.client.get(
            url,
            HTTP_AUTHORIZATION=f"Bearer {token}",
        )
        self.assertEqual(second_response.status_code, 200)
        key.refresh_from_db()
        self.assertEqual(key.last_used_at, first_used_at)

        APIKey.objects.filter(pk=key.pk).update(
            last_used_at=timezone.now() - timedelta(minutes=5)
        )
        third_response = self.client.get(
            url,
            HTTP_AUTHORIZATION=f"Bearer {token}",
        )
        self.assertEqual(third_response.status_code, 200)
        key.refresh_from_db()
        self.assertGreater(
            key.last_used_at,
            timezone.now() - timedelta(minutes=1),
        )


class APIKeyThrottleTests(TestCase):
 def setUp(self):
  self.user=User.objects.create_user(username='throttle-owner',password='Strong-password-123')
  self.org=Organization.objects.create(name='Throttle org',slug='throttle-org')
  Membership.objects.create(organization=self.org,user=self.user,role='owner')
 def test_api_key_throttle_uses_key_identity_and_skips_session_auth(self):
  from rest_framework.test import APIRequestFactory
  from .throttling import APIKeyRateThrottle
  key, token = create_api_key(organization=self.org,user=self.user,name='throttle key',scopes=['datasets.read'])
  request = APIRequestFactory().get('/api/v1/')
  throttle = APIKeyRateThrottle()
  request.auth = key
  self.assertEqual(throttle.get_cache_key(request, None), throttle.cache_format % {'scope':'api_key','ident':str(key.pk)})
  request.auth = None
  self.assertIsNone(throttle.get_cache_key(request, None))
