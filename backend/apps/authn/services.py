import secrets
from .models import APIKey

def create_api_key(*,organization,user,name,scopes,expires_at=None):
    secret=secrets.token_urlsafe(32)
    key=APIKey.objects.create(organization=organization,user=user,name=name,prefix=f'sdix_api_{str(APIKey._meta.pk.default())[:8]}',secret_hash=APIKey.hash_secret(secret),scopes=list(scopes),expires_at=expires_at)
    token=f'sdix_api_{key.pk}.{secret}'
    key.prefix=token[:20]
    # Prefix is immutable after creation; store a display prefix only in the response.
    return key,token
