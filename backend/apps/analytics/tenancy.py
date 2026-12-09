from apps.authn.models import APIKey
from apps.organizations.models import Membership, Organization
from rest_framework.exceptions import NotFound


def resolve_analytics_organization(request, organization_id):
    """Resolve exactly one organization the caller may analyze.

    Foreign organizations and missing memberships return NotFound so callers
    cannot confirm that another tenant exists. API keys are always constrained
    to their own organization, independent of the URL.
    """

    if isinstance(request.auth, APIKey):
        if str(request.auth.organization_id) != str(organization_id):
            raise NotFound("Organisation not found.")
        organization = request.auth.organization
        if not Membership.objects.filter(
            organization=organization,
            user=request.user,
            is_active=True,
        ).exists():
            raise NotFound("Organisation not found.")
        return organization

    if not request.user.is_authenticated:
        raise NotFound("Organisation not found.")

    organization = (
        Organization.objects.filter(
            pk=organization_id,
            memberships__user=request.user,
            memberships__is_active=True,
        )
        .distinct()
        .first()
    )
    if organization is None:
        raise NotFound("Organisation not found.")
    return organization
