from django.db import transaction
from django.db.models import Q
from rest_framework import generics, permissions
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.response import Response

from apps.authn.models import APIKey
from apps.authn.permissions import APIKeyScopePermission
from apps.organizations.models import Membership, Organization
from apps.datasets.models import Dataset
from apps.audit.services import record_event

from .models import AccessGrant, GrantEvent
from .serializers import (
    AccessGrantSerializer,
    GrantEventSerializer,
    PolicyCheckSerializer,
    PolicyDecisionSerializer,
    PolicySimulationSerializer,
)
from .services import evaluate_access, simulate_access


PRIVILEGED = {
    Membership.Role.OWNER,
    Membership.Role.ADMIN,
    Membership.Role.AUDITOR,
}
ADMIN = {
    Membership.Role.OWNER,
    Membership.Role.ADMIN,
}


def get_org(request, organization_id):
    queryset = Organization.objects.filter(pk=organization_id)

    if isinstance(request.auth, APIKey):
        queryset = queryset.filter(pk=request.auth.organization_id)

    org = queryset.first()

    if not org:
        raise NotFound("Organisation not found.")

    member = Membership.objects.filter(
        organization=org,
        user=request.user,
        is_active=True,
    ).first()

    if not member or member.role not in PRIVILEGED:
        raise NotFound("Organisation not found.")

    return org, member


def get_grant(request, grant_id):
    queryset = AccessGrant.objects.filter(
        pk=grant_id,
        organization__memberships__user=request.user,
        organization__memberships__is_active=True,
    )

    if isinstance(request.auth, APIKey):
        queryset = queryset.filter(
            organization_id=request.auth.organization_id
        )

    grant = queryset.distinct().first()

    if not grant:
        raise NotFound("Grant not found.")

    member = Membership.objects.filter(
        organization=grant.organization,
        user=request.user,
        is_active=True,
    ).first()

    if not member or member.role not in PRIVILEGED:
        raise NotFound("Grant not found.")

    return grant, member


def get_dataset(request, dataset_id):
    queryset = Dataset.objects.filter(
        pk=dataset_id,
    ).select_related("organization")

    if isinstance(request.auth, APIKey):
        queryset = queryset.filter(
            organization_id=request.auth.organization_id
        )

    dataset = queryset.first()

    if not dataset:
        raise NotFound("Dataset not found.")

    return dataset

def authorize_policy_check_request(request, dataset, action):
    """
    Prevent unrelated authenticated users from creating policy decisions
    and audit events against another tenant's dataset.

    Dataset-tenant members may check all supported actions. External users
    may check grant-controlled actions only when they are the named user
    or an active member of an organisation targeted by a grant for that
    dataset/action. API keys remain tenant-bound.
    """
    membership = Membership.objects.filter(
        organization=dataset.organization,
        user=request.user,
        is_active=True,
    ).first()

    if membership:
        return

    if isinstance(request.auth, APIKey):
        # API keys are organization credentials, not external subject credentials.
        raise NotFound("Dataset not found.")

    grant_subject = AccessGrant.objects.filter(
        organization=dataset.organization,
        dataset=dataset,
        action=action,
    ).filter(
        Q(subject_user=request.user)
        | Q(
            subject_organization__memberships__user=request.user,
            subject_organization__memberships__is_active=True,
        )
    ).distinct().exists()

    if not grant_subject:
        raise NotFound("Dataset not found.")


class OrganizationGrantListCreateView(generics.ListCreateAPIView):
    required_scopes = {
        "GET": ["grants.read"],
        "POST": ["grants.manage"],
    }
    serializer_class = AccessGrantSerializer
    permission_classes = [
        permissions.IsAuthenticated,
        APIKeyScopePermission,
    ]

    def get_org(self):
        return get_org(self.request, self.kwargs["organization_id"])

    def get_queryset(self):
        org, _ = self.get_org()
        return AccessGrant.objects.filter(
            organization=org
        ).select_related(
            "dataset",
            "dataset_version",
            "grantor",
            "evidence_item",
        ).prefetch_related("events")

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["organization"] = self.get_org()[0]
        return context

    @transaction.atomic
    def perform_create(self, serializer):
        org, member = self.get_org()

        if member.role not in ADMIN:
            raise PermissionDenied(
                "Only owners and admins may create grants."
            )

        grant = serializer.save()

        record_event(
            organization=org,
            actor=self.request.user,
            event_type="grant.created",
            target_type="access_grant",
            target_id=grant.pk,
            request=self.request,
            metadata={"status": "pending"},
        )


class GrantEventListCreateView(generics.ListCreateAPIView):
    required_scopes = {
        "GET": ["grants.read"],
        "POST": ["grants.manage"],
    }
    serializer_class = GrantEventSerializer
    permission_classes = [
        permissions.IsAuthenticated,
        APIKeyScopePermission,
    ]

    def get_grant(self):
        return get_grant(
            self.request,
            self.kwargs["grant_id"],
        )[0]

    def get_queryset(self):
        return GrantEvent.objects.filter(
            grant=self.get_grant()
        ).select_related("actor")

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["grant"] = self.get_grant()
        return context

    @transaction.atomic
    def perform_create(self, serializer):
        grant, member = get_grant(
            self.request,
            self.kwargs["grant_id"],
        )
        grant = AccessGrant.objects.select_for_update().get(
            pk=grant.pk
        )

        if member.role not in ADMIN:
            raise PermissionDenied(
                "Only owners and admins may change grant lifecycle."
            )

        event = serializer.save()

        record_event(
            organization=grant.organization,
            actor=self.request.user,
            event_type=f"grant.{event.event_type}",
            target_type="grant_event",
            target_id=event.pk,
            request=self.request,
            metadata={"status": event.event_type},
        )


class DatasetPolicyCheckView(generics.GenericAPIView):
    required_scopes = {"POST": ["policy.check"]}
    serializer_class = PolicyCheckSerializer
    permission_classes = [
        permissions.IsAuthenticated,
        APIKeyScopePermission,
    ]

    def post(self, request, dataset_id):
        dataset = get_dataset(request, dataset_id)

        serializer = self.get_serializer(
            data=request.data,
            context={"dataset": dataset},
        )
        serializer.is_valid(raise_exception=True)

        authorize_policy_check_request(
            request,
            dataset,
            serializer.validated_data["action"],
        )

        decision = evaluate_access(
            actor=request.user,
            dataset=dataset,
            action=serializer.validated_data["action"],
            purpose=serializer.validated_data["purpose"],
            dataset_version=serializer.validated_data.get(
                "dataset_version"
            ),
            request=request,
        )

        return Response(
            PolicyDecisionSerializer(decision).data
        )


class DatasetPolicySimulationView(generics.GenericAPIView):
    """
    Administrator-only policy preview. It logs the simulation event
    but does not create a PolicyDecision or grant access.
    """

    required_scopes = {"POST": ["policy.simulate"]}
    serializer_class = PolicySimulationSerializer
    permission_classes = [
        permissions.IsAuthenticated,
        APIKeyScopePermission,
    ]

    def post(self, request, dataset_id):
        dataset = get_dataset(request, dataset_id)

        membership = Membership.objects.filter(
            organization=dataset.organization,
            user=request.user,
            is_active=True,
            role__in=ADMIN,
        ).first()

        if not membership:
            raise NotFound("Dataset not found.")

        serializer = self.get_serializer(
            data=request.data,
            context={"dataset": dataset},
        )
        serializer.is_valid(raise_exception=True)

        values = serializer.validated_data

        result = simulate_access(
            actor=values["subject_user"],
            dataset=dataset,
            action=values["action"],
            purpose=values["purpose"],
            dataset_version=values.get("dataset_version"),
        )
        result.pop("_matched_grant", None)

        record_event(
            organization=dataset.organization,
            actor=request.user,
            event_type="policy.simulation",
            target_type="dataset",
            target_id=dataset.pk,
            request=request,
            metadata={
                "action": values["action"],
                "purpose": values["purpose"],
                "outcome": (
                    "allow" if result["allowed"] else "deny"
                ),
            },
        )

        return Response(result)
