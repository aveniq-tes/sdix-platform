from rest_framework.permissions import BasePermission
from .models import APIKey

class APIKeyScopePermission(BasePermission):
    message='API key lacks the required scope.'
    def has_permission(self,request,view):
        if not isinstance(request.auth,APIKey): return True
        if getattr(view,'allow_api_keys',True) is False: return False
        requirements=getattr(view,'required_scopes',None)
        if not requirements: return False
        required=requirements.get(request.method) if isinstance(requirements,dict) else requirements
        if not required: return False
        if isinstance(required,str): required={required}
        else: required=set(required)
        return required.issubset(set(request.auth.scopes or []))
