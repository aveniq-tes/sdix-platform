from django.urls import path

from .views import (
    ExecutionEnvironmentListCreateView,
    ResearchExecutionDetailView,
    ResearchExecutionListCreateView,
)
from .queue_views import QueueResearchExecutionView

urlpatterns = [
    path("projects/<uuid:project_id>/execution-environments/", ExecutionEnvironmentListCreateView.as_view(), name="execution-environment-list"),
    path("projects/<uuid:project_id>/executions/", ResearchExecutionListCreateView.as_view(), name="research-execution-list"),
    path("projects/<uuid:project_id>/executions/<uuid:pk>/", ResearchExecutionDetailView.as_view(), name="research-execution-detail"),
    path("projects/<uuid:project_id>/executions/<uuid:execution_id>/queue/", QueueResearchExecutionView.as_view(), name="research-execution-queue"),
]
