from apps.datasets.models import DatasetVersion
from apps.evidence.models import Claim, EvidenceItem
from apps.inspection.models import InspectionRun
from apps.lineage.models import LineageEventDataset
from apps.projects.models import ProjectDataset
from .models import ResearchActivity, ReproducibilitySnapshot


def build_project_manifest(project):
    links = list(ProjectDataset.objects.filter(project=project).select_related(
        "dataset_version", "dataset_version__dataset", "added_by"
    ).order_by("created_at", "id"))
    version_ids = [link.dataset_version_id for link in links]
    activities = ResearchActivity.objects.filter(project=project).select_related(
        "recorded_by", "dataset_version", "inspection_run", "supersedes"
    ).order_by("occurred_at", "recorded_at", "id")
    runs = InspectionRun.objects.filter(
        organization=project.organization, dataset_version_id__in=version_ids,
        state=InspectionRun.State.COMPLETED,
    ).order_by("created_at", "id")
    evidence = EvidenceItem.objects.filter(
        organization=project.organization, dataset_version_id__in=version_ids
    ).select_related("created_by").order_by("created_at", "id")
    claims = Claim.objects.filter(
        organization=project.organization, dataset_version_id__in=version_ids
    ).select_related("created_by").prefetch_related("assessments", "evidence_links").order_by("created_at", "id")

    run_rows, finding_rows = [], []
    for run in runs:
        findings = list(run.findings.all().order_by("created_at", "id"))
        run_rows.append({
            "id": str(run.pk), "dataset_version_id": str(run.dataset_version_id),
            "state": run.state, "inspector_name": run.inspector_name,
            "inspector_version": run.inspector_version, "config": run.config,
            "summary": run.summary, "created_at": run.created_at.isoformat(),
            "finished_at": run.finished_at.isoformat() if run.finished_at else None,
            "finding_ids": [str(f.pk) for f in findings],
        })
        for f in findings:
            finding_rows.append({
                "id": str(f.pk), "inspection_run_id": str(run.pk), "code": f.code,
                "category": f.category, "severity": f.severity, "title": f.title,
                "description": f.description, "recommendation": f.recommendation,
                "locator": f.locator, "confidence": str(f.confidence) if f.confidence is not None else None,
                "created_at": f.created_at.isoformat(),
            })

    lineage_rows = []
    observations = LineageEventDataset.objects.filter(
        node__mapped_version_id__in=version_ids, event__organization=project.organization
    ).select_related("event", "node").order_by("event__event_time", "id")
    for item in observations:
        lineage_rows.append({
            "event_id": str(item.event_id), "run_id": str(item.event.run_id),
            "event_type": item.event.event_type, "event_time": item.event.event_time.isoformat(),
            "job_namespace": item.event.job_namespace, "job_name": item.event.job_name,
            "dataset_namespace": item.node.namespace, "dataset_name": item.node.name,
            "direction": item.direction, "facets_summary": item.facets_summary,
        })

    manifest = {
        "schema_version": "sdix.research-manifest.v1",
        "project": {
            "id": str(project.pk), "organization_id": str(project.organization_id),
            "title": project.title, "abstract": project.abstract,
            "research_question": project.research_question, "objectives": project.objectives,
            "status": project.status, "created_at": project.created_at.isoformat(),
        },
        "dataset_versions": [{
            "project_link_id": str(link.pk), "dataset_id": str(link.dataset_version.dataset_id),
            "dataset_name": link.dataset_version.dataset.name, "version_id": str(link.dataset_version_id),
            "version_number": link.dataset_version.version_number, "label": link.dataset_version.label,
            "description": link.dataset_version.description,
            "checksum_sha256": link.dataset_version.checksum_sha256,
            "byte_size": link.dataset_version.byte_size, "record_count": link.dataset_version.record_count,
            "schema_snapshot": link.dataset_version.schema_snapshot,
            "provenance_declaration": link.dataset_version.provenance_declaration,
            "pinned_at": link.created_at.isoformat(), "pinned_by": link.added_by.username,
            "purpose": link.purpose,
        } for link in links],
        "activities": [{
            "id": str(a.pk), "type": a.activity_type, "title": a.title, "content": a.content,
            "details": a.details, "occurred_at": a.occurred_at.isoformat(),
            "recorded_at": a.recorded_at.isoformat(), "recorded_by": a.recorded_by.username,
            "dataset_version_id": str(a.dataset_version_id) if a.dataset_version_id else None,
            "inspection_run_id": str(a.inspection_run_id) if a.inspection_run_id else None,
            "supersedes_id": str(a.supersedes_id) if a.supersedes_id else None,
        } for a in activities],
        "inspection_runs": run_rows,
        "findings": finding_rows,
        "evidence_items": [{
            "id": str(e.pk), "dataset_version_id": str(e.dataset_version_id),
            "kind": e.kind, "title": e.title, "description": e.description,
            "source_uri": e.source_uri, "checksum_sha256": e.checksum_sha256,
            "metadata": e.metadata, "created_by": e.created_by.username,
            "created_at": e.created_at.isoformat(),
        } for e in evidence],
        "claims": [{
            "id": str(c.pk), "dataset_version_id": str(c.dataset_version_id),
            "category": c.category, "statement": c.statement,
            "created_by": c.created_by.username, "created_at": c.created_at.isoformat(),
            "assessments": [{
                "status": a.status, "method": a.method, "rationale": a.rationale,
                "confidence": str(a.confidence) if a.confidence is not None else None,
                "reviewer": a.reviewer.username, "created_at": a.created_at.isoformat(),
            } for a in c.assessments.all().order_by("created_at", "id")],
            "evidence_ids": [str(link.evidence_id) for link in c.evidence_links.all().order_by("created_at", "id")],
        } for c in claims],
        "lineage_observations": lineage_rows,
        "counts": {
            "dataset_versions": len(links), "activities": activities.count(),
            "inspection_runs": len(run_rows), "findings": len(finding_rows),
            "evidence_items": len(evidence), "claims": len(claims),
            "lineage_observations": len(lineage_rows),
        },
    }
    return manifest


def create_reproducibility_snapshot(project, actor):
    manifest = build_project_manifest(project)
    latest = ReproducibilitySnapshot.objects.filter(project=project).order_by("-sequence").values_list("sequence", flat=True).first() or 0
    return ReproducibilitySnapshot.objects.create(
        project=project, sequence=latest + 1, manifest=manifest,
        manifest_sha256=ReproducibilitySnapshot.digest_manifest(manifest), created_by=actor,
    )
