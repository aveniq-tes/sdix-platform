import hmac
import uuid
from datetime import timedelta

from django.utils import timezone
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed

from .models import APIKey

# Refresh ``last_used_at`` at most this often per key, so authenticated traffic
# does not turn every read into a database write.
LAST_USED_REFRESH_INTERVAL = timedelta(seconds=60)


class APIKeyAuthentication(BaseAuthentication):
    keyword = 'Bearer'
    prefix = 'sdix_api_'

    def authenticate(self, request):
        header = request.headers.get('Authorization', '')
        parts = header.split(None, 1)
        if len(parts) != 2 or parts[0].lower() != self.keyword.lower():
            return None
        token = parts[1]
        if not token.startswith(self.prefix):
            return None

        # Anything that is not "<uuid>.<secret>" is rejected before it reaches
        # the database; a malformed identifier must be a 401, never a 500.
        try:
            raw_key_id, secret = token[len(self.prefix):].split('.', 1)
            key_id = uuid.UUID(raw_key_id)
        except ValueError:
            raise AuthenticationFailed('Malformed SDIX API key.') from None

        key = APIKey.objects.select_related('user', 'organization').filter(pk=key_id).first()
        if not key or not hmac.compare_digest(key.secret_hash, APIKey.hash_secret(secret)):
            raise AuthenticationFailed('Invalid SDIX API key.')
        if not key.is_valid:
            raise AuthenticationFailed('API key is expired, revoked, or no longer authorized.')

        now = timezone.now()
        if key.last_used_at is None or now - key.last_used_at >= LAST_USED_REFRESH_INTERVAL:
            APIKey.objects.filter(pk=key.pk).update(last_used_at=now)
        return key.user, key

    def authenticate_header(self, request):
        return 'Bearer'
