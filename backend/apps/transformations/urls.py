from django.urls import path

from .views import (
    DatasetVersionTransformationListCreateView,
    TransformationDecisionView,
    TransformationExecutionCreateView,
    TransformationExecutionDetailView,
    TransformationOutboxRedriveView,
    TransformationProposalDetailView,
    TransformationVerificationView,
)

urlpatterns = [
    path(
        "datasets/<uuid:dataset_id>/versions/<uuid:version_id>/transformations/",
        DatasetVersionTransformationListCreateView.as_view(),
        name="dataset-version-transformations",
    ),
    path(
        "transformations/<uuid:proposal_id>/",
        TransformationProposalDetailView.as_view(),
        name="transformation-proposal-detail",
    ),
    path(
        "transformations/<uuid:proposal_id>/decision/",
        TransformationDecisionView.as_view(),
        name="transformation-proposal-decision",
    ),
    path(
        "transformations/<uuid:proposal_id>/executions/",
        TransformationExecutionCreateView.as_view(),
        name="transformation-execution-create",
    ),
    path(
        "transformation-executions/<uuid:execution_id>/",
        TransformationExecutionDetailView.as_view(),
        name="transformation-execution-detail",
    ),
    path(
        "transformation-executions/<uuid:execution_id>/verify/",
        TransformationVerificationView.as_view(),
        name="transformation-execution-verify",
    ),
    path(
        "transformation-outbox-events/<uuid:event_id>/redrive/",
        TransformationOutboxRedriveView.as_view(),
        name="transformation-outbox-redrive",
    ),
]
