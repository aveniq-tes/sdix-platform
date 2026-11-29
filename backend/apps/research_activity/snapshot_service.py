from django.db.models import Q

from apps.evidence.models import Claim, EvidenceItem
from apps.inspection.models import InspectionRun
from apps.lineage.models import LineageEventDataset
from apps.projects.models import ProjectDataset
from .models import ResearchActivity, ReproducibilitySnapshot


def build_project_manifest(project):
    links = list(
        ProjectDataset.objects.filter(project=project)
        .select_related("dataset_version", "dataset_version__dataset", "added_by")
        .order_by("created_at", "id")
    )
    version_ids = [link.dataset_version_id for link in links]
    dataset_ids = [link.dataset_version.dataset_id for link in links]

    activities = list(
        ResearchActivity.objects.filter(project=project)
        .select_related("recorded_by", "dataset_version", "inspection_run", "supersedes")
        .order_by("occurred_at", "recorded_at", "id")
    )
    runs = list(
        InspectionRun.objects.filter(
            organization=project.organization,
            dataset_version_id__in=version_ids,
            state=InspectionRun.State.COMPLETED,
        ).select_related("artifact").order_by("created_at", "id")
    )
    evidence = list(
        EvidenceItem.objects.filter(organization=project.organization)
        .filter(Q(dataset_version_id__in=version_ids) | Q(dataset_id__in=dataset_ids))
        .select_related("created_by")
        .order_by("created_at", "id")
    )
    claims = list(
        Claim.objects.filter(organization=project.organization)
        .filter(Q(dataset_version_id__in=version_ids) | Q(dataset_id__in=dataset_ids))
        .select_related("created_by")
        .prefetch_related("assessments__reviewer", "evidence_links__evidence", "evidence_links__created_by")
        .order_by("created_at", "id")
    )

    run_rows, finding_rows = [], []
    for run in runs:
        findings = list(run.findings.all().prefetch_related("reviews__reviewer").order_by("created_at", "id"))
        run_rows.append({
            "id": str(run.pk),
            "dataset_version_id": str(run.dataset_version_id),
            "state": run.state,
            "inspector_name": run.inspector_name,
            "inspector_version": run.inspector_version,
            "config": run.config,
            "summary": run.summary,
            "artifact": {
                "id": str(run.artifact_id),
                "checksum_sha256": run.artifact.checksum_sha256,
                "byte_size": run.artifact.byte_size,
                "detected_format": run.artifact.detected_format,
                "scanner_name": run.artifact.scanner_name,
                "scanner_version": run.artifact.scanner_version,
            },
            "created_at": run.created_at.isoformat(),
            "started_at": run.started_at.isoformat() if run.started_at else None,
            "finished_at": run.finished_at.isoformat() if run.finished_at else None,
            "finding_ids": [str(item.pk) for item in findings],
        })
        for finding in findings:
            finding_rows.append({
                "id": str(finding.pk),
                "inspection_run_id": str(run.pk),
                "code": finding.code,
                "category": finding.category,
                "severity": finding.severity,
                "title": finding.title,
                "description": finding.description,
                "recommendation": finding.recommendation,
                "locator": finding.locator,
                "confidence": str(finding.confidence) if finding.confidence is not None else None,
                "created_at": finding.created_at.isoformat(),
                "reviews": [{
                    "id": str(review.pk),
                    "status": review.status,
                    "rationale": review.rationale,
                    "reviewer": review.reviewer.username,
                    "created_at": review.created_at.isoformat(),
                } for review in finding.reviews.all().order_by("created_at", "id")],
            })

    lineage_rows = []
    observations = LineageEventDataset.objects.filter(
        node__mapped_version_id__in=version_ids,
        event__organization=project.organization,
    ).select_related("event", "node").order_by("event__event_time", "id")
    for item in observations:
        lineage_rows.append({
            "event_id": str(item.event_id),
            "run_id": str(item.event.run_id),
            "event_type": item.event.event_type,
            "event_time": item.event.event_time.isoformat(),
            "producer": item.event.producer,
            "schema_url": item.event.schema_url,
            "job_namespace": item.event.job_namespace,
            "job_name": item.event.job_name,
            "dataset_namespace": item.node.namespace,
            "dataset_name": item.node.name,
            "direction": item.direction,
            "ordinal": item.ordinal,
            "facets_summary": item.facets_summary,
        })

    manifest = {
        "schema_version": "sdix.research-manifest.v1",
        "project": {
            "id": str(project.pk),
            "organization_id": str(project.organization_id),
            "title": project.title,
            "abstract": project.abstract,
            "research_question": project.research_question,
            "objectives": project.objectives,
            "status": project.status,
            "created_at": project.created_at.isoformat(),
        },
        "dataset_versions": [{
            "project_link_id": str(link.pk),
            "dataset_id": str(link.dataset_version.dataset_id),
            "dataset_name": link.dataset_version.dataset.name,
            "version_id": str(link.dataset_version_id),
            "version_number": link.dataset_version.version_number,
            "label": link.dataset_version.label,
            "description": link.dataset_version.description,
            "checksum_sha256": link.dataset_version.checksum_sha256,
            "byte_size": link.dataset_version.byte_size,
            "record_count": link.dataset_version.record_count,
            "schema_snapshot": link.dataset_version.schema_snapshot,
            "provenance_declaration": link.dataset_version.provenance_declaration,
            "pinned_at": link.created_at.isoformat(),
            "pinned_by": link.added_by.username,
            "purpose": link.purpose,
        } for link in links],
        "activities": [{
            "id": str(item.pk),
            "type": item.activity_type,
            "title": item.title,
            "content": item.content,
            "details": item.details,
            "occurred_at": item.occurred_at.isoformat(),
            "recorded_at": item.recorded_at.isoformat(),
            "recorded_by": item.recorded_by.username,
            "dataset_version_id": str(item.dataset_version_id) if item.dataset_version_id else None,
            "inspection_run_id": str(item.inspection_run_id) if item.inspection_run_id else None,
            "supersedes_id": str(item.supersedes_id) if item.supersedes_id else None,
        } for item in activities],
        "inspection_runs": run_rows,
        "findings": finding_rows,
        "evidence_items": [{
            "id": str(item.pk),
            "dataset_id": str(item.dataset_id) if item.dataset_id else None,
            "dataset_version_id": str(item.dataset_version_id) if item.dataset_version_id else None,
            "kind": item.kind,
            "title": item.title,
            "description": item.description,
            "source_uri": item.source_uri,
            "checksum_sha256": item.checksum_sha256,
            "metadata": item.metadata,
            "created_by": item.created_by.username,
            "created_at": item.created_at.isoformat(),
        } for item in evidence],
        "claims": [{
            "id": str(claim.pk),
            "dataset_id": str(claim.dataset_id) if claim.dataset_id else None,
            "dataset_version_id": str(claim.dataset_version_id) if claim.dataset_version_id else None,
            "category": claim.category,
            "statement": claim.statement,
            "created_by": claim.created_by.username,
            "created_at": claim.created_at.isoformat(),
            "assessments": [{
                "id": str(assessment.pk),
                "status": assessment.status,
                "method": assessment.method,
                "rationale": assessment.rationale,
                "confidence": str(assessment.confidence) if assessment.confidence is not None else None,
                "reviewer": assessment.reviewer.username,
                "created_at": assessment.created_at.isoformat(),
            } for assessment in claim.assessments.all().order_by("created_at", "id")],
            "evidence_links": [{
                "id": str(link.pk),
                "evidence_id": str(link.evidence_id),
                "relation": link.relation,
                "note": link.note,
                "created_by": link.created_by.username,
                "created_at": link.created_at.isoformat(),
            } for link in claim.evidence_links.all().order_by("created_at", "id")],
        } for claim in claims],
        "lineage_observations": lineage_rows,
        "counts": {
            "dataset_versions": len(links),
            "activities": len(activities),
            "inspection_runs": len(run_rows),
            "findings": len(finding_rows),
            "evidence_items": len(evidence),
            "claims": len(claims),
            "lineage_observations": len(lineage_rows),
        },
    }
    return manifest


def create_reproducibility_snapshot(project, actor):
    manifest = build_project_manifest(project)
    latest = (
        ReproducibilitySnapshot.objects.filter(project=project)
        .order_by("-sequence").values_list("sequence", flat=True).first() or 0
    )
    return ReproducibilitySnapshot.objects.create(
        project=project,
        sequence=latest + 1,
        manifest=manifest,
        manifest_sha256=ReproducibilitySnapshot.digest_manifest(manifest),
        created_by=actor,
    )
