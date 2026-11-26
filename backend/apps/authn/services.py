import secrets
import uuid
from .models import APIKey

def create_api_key(*,organization,user,name,scopes,expires_at=None):
    key_id=uuid.uuid4()
    secret=secrets.token_urlsafe(32)
    token=f'sdix_api_{key_id}.{secret}'
    prefix=token[:24]
    key=APIKey.objects.create(id=key_id,organization=organization,user=user,name=name,prefix=prefix,secret_hash=APIKey.hash_secret(secret),scopes=list(scopes),expires_at=expires_at)
    return key,token
