import hmac
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed
from apps.organizations.models import Membership
from .models import APIKey

class APIKeyAuthentication(BaseAuthentication):
    keyword='Bearer'
    prefix='sdix_api_'
    def authenticate(self,request):
        header=request.headers.get('Authorization','')
        parts=header.split(None,1)
        if len(parts)!=2 or parts[0].lower()!=self.keyword.lower(): return None
        token=parts[1]
        if not token.startswith(self.prefix): return None
        try:
            key_id,secret=token[len(self.prefix):].split('.',1)
        except ValueError:
            raise AuthenticationFailed('Malformed SDIX API key.')
        key=APIKey.objects.select_related('user','organization').filter(pk=key_id).first()
        if not key or not hmac.compare_digest(key.secret_hash,APIKey.hash_secret(secret)):
            raise AuthenticationFailed('Invalid SDIX API key.')
        if not key.is_valid:
            raise AuthenticationFailed('API key is expired, revoked, or no longer authorized.')
        APIKey.objects.filter(pk=key.pk).update(last_used_at=__import__('django.utils.timezone',fromlist=['now']).now())
        return key.user,key
    def authenticate_header(self,request):
        return 'Bearer'
