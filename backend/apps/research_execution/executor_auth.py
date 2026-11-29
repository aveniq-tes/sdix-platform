import secrets
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed

from .attempt_models import ExecutorCredential


class ExecutorAuthentication(BaseAuthentication):
    keyword = "Bearer"

    def authenticate(self, request):
        header = request.headers.get("Authorization", "")
        if not header:
            return None
        parts = header.split()
        if len(parts) != 2 or parts[0].lower() != self.keyword.lower():
            return None
        token = parts[1]
        if not token.startswith("sdix-exec-") or "." not in token:
            return None
        prefix = token[len("sdix-exec-"):].split(".", 1)[0]
        credential = ExecutorCredential.objects.filter(prefix=prefix).first()
        if not credential or not credential.is_valid:
            raise AuthenticationFailed("Invalid executor credential.")
        digest = ExecutorCredential.hash_secret(token)
        if not secrets.compare_digest(digest, credential.secret_sha256):
            raise AuthenticationFailed("Invalid executor credential.")
        from django.utils import timezone
        ExecutorCredential.objects.filter(pk=credential.pk).update(last_used_at=timezone.now())
        return credential, token

    def authenticate_header(self, request):
        return self.keyword
