from apps.organizations.models import Membership
from apps.audit.services import record_event
from .models import AccessGrant, PolicyDecision

POLICY_VERSION = 'sdix-policy-0.1'
BASELINE = {
    'dataset.metadata.read': {Membership.Role.OWNER,Membership.Role.ADMIN,Membership.Role.MEMBER,Membership.Role.AUDITOR},
    'dataset.metadata.update': {Membership.Role.OWNER,Membership.Role.ADMIN,Membership.Role.MEMBER},
    'dataset.upload': {Membership.Role.OWNER,Membership.Role.ADMIN,Membership.Role.MEMBER},
    'dataset.inspect': {Membership.Role.OWNER,Membership.Role.ADMIN,Membership.Role.MEMBER},
    'claim.create': {Membership.Role.OWNER,Membership.Role.ADMIN,Membership.Role.MEMBER},
    'evidence.create': {Membership.Role.OWNER,Membership.Role.ADMIN,Membership.Role.MEMBER},
    'claim.review': {Membership.Role.OWNER,Membership.Role.ADMIN,Membership.Role.AUDITOR},
    'audit.read': {Membership.Role.OWNER,Membership.Role.ADMIN,Membership.Role.AUDITOR},
    'inspection.run': {Membership.Role.OWNER,Membership.Role.ADMIN,Membership.Role.MEMBER},
    'finding.review': {Membership.Role.OWNER,Membership.Role.ADMIN,Membership.Role.MEMBER,Membership.Role.AUDITOR},
    'passport.create': {Membership.Role.OWNER,Membership.Role.ADMIN},
    'passport.read': {Membership.Role.OWNER,Membership.Role.ADMIN,Membership.Role.MEMBER,Membership.Role.AUDITOR},
    'inspection.run': {Membership.Role.OWNER,Membership.Role.ADMIN,Membership.Role.MEMBER},
    'finding.review': {Membership.Role.OWNER,Membership.Role.ADMIN,Membership.Role.MEMBER,Membership.Role.AUDITOR},
}
GRANT_REQUIRED = set(AccessGrant.Action.values)

def evaluate_access(*,actor,dataset,action,purpose,dataset_version=None,request=None):
    allowed = False
    reason = 'default_deny'
    grant = None
    org = dataset.organization
    if dataset_version and dataset_version.dataset_id != dataset.pk:
        reason = 'version_scope_mismatch'
    else:
        membership = Membership.objects.filter(organization=org,user=actor,is_active=True).first()
        if action in BASELINE:
            if membership and membership.role in BASELINE[action]:
                allowed = True
                reason = 'tenant_role_allowed'
            else:
                reason = 'tenant_membership_or_role_required'
        elif action in GRANT_REQUIRED:
            candidates = AccessGrant.objects.filter(organization=org,dataset=dataset,action=action,purpose=purpose).select_related('dataset_version','subject_user','subject_organization').prefetch_related('events')
            for candidate in candidates:
                if candidate.dataset_version_id and candidate.dataset_version_id != getattr(dataset_version,'pk',None):
                    continue
                if candidate.subject_user_id and candidate.subject_user_id != actor.pk:
                    continue
                if candidate.subject_organization_id and not Membership.objects.filter(organization_id=candidate.subject_organization_id,user=actor,is_active=True).exists():
                    continue
                if candidate.lifecycle_status != 'active':
                    continue
                grant = candidate
                allowed = True
                reason = 'active_grant'
                break
            if not allowed:
                reason = 'matching_active_grant_required'
        else:
            reason = 'unknown_action'
    request_id = request.headers.get('X-Request-ID','') if request else ''
    import re
    request_id = re.sub(r'[^a-zA-Z0-9._:-]','',request_id)[:128]
    decision = PolicyDecision.objects.create(
        organization=org,subject=actor,dataset=dataset,dataset_version=dataset_version,
        action=action,purpose=purpose,allowed=allowed,reason_code=reason,
        policy_version=POLICY_VERSION,matched_grant=grant,correlation_id=request_id,
    )
    record_event(organization=org,actor=actor,event_type='policy.decision',target_type='policy_decision',target_id=decision.pk,request=request,metadata={'status':'allowed' if allowed else 'denied'})
    return decision
