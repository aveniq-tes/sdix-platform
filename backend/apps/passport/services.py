import hashlib
import json
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max,Q
from django.utils import timezone
from apps.audit.services import record_event
from apps.datasets.models import DatasetVersion
from apps.evidence.models import Claim
from apps.policy.models import AccessGrant
from apps.inspection.models import InspectionRun,Finding
from apps.intake.models import Artifact
from apps.intake.integrity import verify_artifact_content
from apps.readiness.models import ReadinessAssessment
from apps.lineage.models import LineageDatasetNode
from apps.transformations.models import TransformationExecution
from .models import PassportSnapshot

SCHEMA_VERSION='sdix-passport-0.1'

def canonical_digest(content):
    canonical=json.dumps(content,sort_keys=True,separators=(',',':'),ensure_ascii=False,default=str)
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()

def build_passport(version, *, artifact=None, inspection_run=None):
    dataset=version.dataset
    artifact_was_explicit=artifact is not None
    artifact=artifact or version.artifacts.order_by('-created_at','-id').first()
    if artifact and artifact.dataset_version_id!=version.pk:
        raise ValidationError("Passport artifact must belong to the exact dataset version.")
    if artifact:
        expected_version=version if artifact_was_explicit else None
        verified,status,_,_=verify_artifact_content(artifact,expected_version=expected_version)
        if not verified:
            raise ValidationError(f"Passport artifact integrity check failed: {status}.")
    latest_run=inspection_run if inspection_run is not None else (
        version.inspection_runs.filter(artifact=artifact).order_by('-created_at','-id').first()
        if artifact else None
    )
    if latest_run and artifact is None:
        raise ValidationError("Passport inspection evidence requires its exact artifact.")
    if latest_run and (
        latest_run.dataset_version_id!=version.pk
        or latest_run.artifact_id!=artifact.pk
        or latest_run.artifact_storage_key!=artifact.file.name
        or latest_run.artifact_checksum_sha256!=artifact.checksum_sha256
        or latest_run.artifact_byte_size!=artifact.byte_size
        or latest_run.verified_sha256!=artifact.checksum_sha256
        or latest_run.verified_byte_size!=artifact.byte_size
    ):
        raise ValidationError("Passport inspection evidence is not bound to its artifact and version.")
    if artifact_was_explicit and latest_run and latest_run.summary.get('verified_storage_key')!=artifact.file.name:
        raise ValidationError("Passport inspection storage provenance does not match the artifact.")
    if inspection_run is not None and latest_run.state!='completed':
        raise ValidationError("Passport requires a completed inspection for the exact artifact.")
    if artifact_was_explicit and (
        latest_run is None
        or latest_run.state!='completed'
        or artifact.state!=Artifact.State.CLEAN
        or artifact.scan_details.get('result')!='clean'
    ):
        raise ValidationError("Passport requires a clean artifact and completed inspection.")
    claims=[]
    for claim in Claim.objects.filter(dataset=dataset).select_related('created_by').prefetch_related('evidence_links__evidence','assessments'):
        if claim.dataset_version_id and claim.dataset_version_id!=version.pk:
            continue
        claims.append({
            'id':str(claim.pk),'category':claim.category,'statement':claim.statement,
            'scope':'version' if claim.dataset_version_id else 'dataset',
            'status':claim.current_status,'declared_by':claim.created_by.username,
            'declared_at':claim.created_at.isoformat(),
            'evidence':[{'id':str(link.evidence_id),'title':link.evidence.title,'kind':link.evidence.kind,'relation':link.relation,'source_uri':link.evidence.source_uri or None,'checksum':link.evidence.checksum_sha256 or None} for link in claim.evidence_links.all()],
        })
    grants=[]
    for grant in AccessGrant.objects.filter(dataset=dataset).select_related('dataset_version').prefetch_related('events'):
        if grant.dataset_version_id and grant.dataset_version_id!=version.pk:
            continue
        grants.append({'id':str(grant.pk),'action':grant.action,'purpose':grant.purpose,'scope':'version' if grant.dataset_version_id else 'dataset','status':grant.lifecycle_status,'starts_at':grant.starts_at.isoformat(),'expires_at':grant.expires_at.isoformat() if grant.expires_at else None,'evidence_id':str(grant.evidence_item_id) if grant.evidence_item_id else None})
    inspection=None
    if latest_run:
        findings=latest_run.findings.all()
        counts={}
        for finding in findings:
            counts[finding.severity]=counts.get(finding.severity,0)+1
        inspection={'run_id':str(latest_run.pk),'artifact_id':str(latest_run.artifact_id),'dataset_version_id':str(latest_run.dataset_version_id),'artifact_storage_key':latest_run.artifact_storage_key,'artifact_checksum_sha256':latest_run.artifact_checksum_sha256,'artifact_byte_size':latest_run.artifact_byte_size,'verified_sha256':latest_run.verified_sha256,'verified_byte_size':latest_run.verified_byte_size,'state':latest_run.state,'inspector':latest_run.inspector_name,'inspector_version':latest_run.inspector_version,'summary':latest_run.summary,'finding_counts':counts,'findings':[{'id':str(f.pk),'code':f.code,'category':f.category,'severity':f.severity,'title':f.title,'description':f.description,'recommendation':f.recommendation,'locator':f.locator,'review_status':f.reviews.order_by('-created_at').values_list('status',flat=True).first() or 'open'} for f in findings[:100]]}
    security={'artifact_id':str(artifact.pk) if artifact else None,'storage_key':artifact.file.name if artifact else None,'artifact_state':artifact.state if artifact else 'not_uploaded','format':artifact.detected_format if artifact else None,'sha256':artifact.checksum_sha256 if artifact else version.checksum_sha256 or None,'size_bytes':artifact.byte_size if artifact else version.byte_size,'scanner':artifact.scanner_name if artifact else None,'scanner_version':artifact.scanner_version if artifact else None,'scan_result':artifact.scan_details.get('result') if artifact else None}
    related_targets=[('dataset',str(dataset.pk)),('dataset_version',str(version.pk))]
    related_targets.extend(('artifact',str(item.pk)) for item in version.artifacts.all())
    related_targets.extend(('claim',item['id']) for item in claims)
    related_targets.extend(('access_grant',item['id']) for item in grants)
    if latest_run: related_targets.append(('inspection_run',str(latest_run.pk)))
    target_filter=Q()
    for target_type,target_id in related_targets:
        target_filter|=Q(target_type=target_type,target_id=target_id)
    history=list(dataset.organization.audit_events.filter(target_filter).order_by('-created_at').values('event_type','target_type','target_id','created_at')[:20])
    readiness_records=[]
    for assessment in ReadinessAssessment.objects.filter(dataset_version=version).order_by('-created_at')[:25]:
        if artifact_was_explicit:
            refs=assessment.snapshot.get('source_references',{})
            if (
                refs.get('artifact',{}).get('id')!=str(artifact.pk)
                or not latest_run
                or refs.get('inspection_run',{}).get('id')!=str(latest_run.pk)
            ):
                continue
        readiness_records.append({'id':str(assessment.pk),'purpose':assessment.purpose,'action':assessment.action,'outcome':assessment.outcome,'profile_version':assessment.profile_version,'engine_version':assessment.engine_version,'checksum_sha256':assessment.checksum_sha256,'created_at':assessment.created_at.isoformat(),'requester':assessment.requested_by.username,'subject_user_id':str(assessment.subject_user_id),'snapshot':assessment.snapshot})
    mapped_lineage=[]
    mapped_nodes_qs=LineageDatasetNode.objects.filter(organization=dataset.organization,mapped_dataset=dataset).order_by('namespace','name')
    mapped_nodes_total=mapped_nodes_qs.count()
    for node in mapped_nodes_qs[:100]:
        observations=node.observations.select_related('event').order_by('-event__event_time')
        mapped_lineage.append({'namespace':node.namespace,'name':node.name,'mapped_version_id':str(node.mapped_version_id) if node.mapped_version_id else None,'observation_count':observations.count(),'recent_observations':[{'event_id':str(o.event_id),'run_id':str(o.event.run_id),'job_namespace':o.event.job_namespace,'job_name':o.event.job_name,'event_type':o.event.event_type,'event_time':o.event.event_time.isoformat(),'direction':o.direction} for o in observations[:100]]})
    unmapped_nodes_qs=LineageDatasetNode.objects.filter(organization=dataset.organization,mapped_dataset__isnull=True).order_by('namespace','name')
    unmapped_lineage=list(unmapped_nodes_qs.values('namespace','name')[:100])
    unmapped_nodes_total=unmapped_nodes_qs.count()
    transformation_history=[]
    transformation_executions=TransformationExecution.objects.filter(
        Q(proposal__source_version=version)|Q(output_version=version)
    ).select_related('proposal','proposal__approval','verification').prefetch_related(
        'proposal__findings','proposal__evidence'
    ).order_by('created_at')
    for execution in transformation_executions[:100]:
        proposal=execution.proposal
        transformation_history.append({
            'proposal_id':str(proposal.pk),
            'execution_id':str(execution.pk),
            'operation':proposal.operation,
            'operation_sha256':proposal.operation_sha256,
            'risk':proposal.risk,
            'approval':proposal.approval.decision if hasattr(proposal,'approval') else 'pending',
            'execution_state':execution.state,
            'source_version_id':str(proposal.source_version_id),
            'output_version_id':str(execution.output_version_id) if execution.output_version_id else None,
            'output_artifact_id':str(execution.output_artifact_id) if execution.output_artifact_id else None,
            'output_artifact_sha256':execution.output_artifact.checksum_sha256 if execution.output_artifact_id else None,
            'output_artifact_size':execution.output_artifact.byte_size if execution.output_artifact_id else None,
            'finding_ids':[str(item.pk) for item in proposal.findings.all()],
            'evidence_ids':[str(item.pk) for item in proposal.evidence.all()],
        })
    content={
        'schema_version':SCHEMA_VERSION,'generated_at':timezone.now().isoformat(),'visibility':'organization',
        'dataset':{'id':str(dataset.pk),'name':dataset.name,'description':dataset.description,'status':dataset.status,'tags':dataset.tags,'created_at':dataset.created_at.isoformat()},
        'version':{'id':str(version.pk),'version_number':version.version_number,'label':version.label,'description':version.description,'checksum_sha256':version.checksum_sha256 or None,'byte_size':version.byte_size,'record_count':version.record_count,'schema_snapshot':version.schema_snapshot,'provenance_declaration':version.provenance_declaration,'created_at':version.created_at.isoformat()},
        'security':security,'inspection':inspection,'claims':claims,'rights_grants':grants,'readiness_assessments':readiness_records,'transformations':transformation_history,'lineage':{'mapped_external_datasets':mapped_lineage,'unmapped_external_datasets_in_organization':unmapped_lineage,'unmapped_external_dataset_total':unmapped_nodes_total,'unmapped_list_truncated':unmapped_nodes_total>100,'mapped_external_dataset_total':mapped_nodes_total,'mapped_external_dataset_list_truncated':mapped_nodes_total>100},'recent_history':[{'event':row['event_type'],'target_type':row['target_type'],'target_id':row['target_id'],'occurred_at':row['created_at'].isoformat()} for row in history],
        'limitations':['A clean malware scan is not a guarantee of safety.','Inspection findings are signals, not proof of errors or scientific invalidity.','Claim verification is scoped to the claim and its evidence; it is not blanket dataset certification.','Rights grants are recorded by SDIX; the platform does not adjudicate legal ownership or lawful collection.','This snapshot has no composite trust score.','Readiness records are purpose-specific historical assessments, not blanket approval.','Transformation history records operations and evidence links; verification and readiness outcomes are separate records.','Lineage evidence reflects records received and mapped in SDIX and may be incomplete.'],
    }
    return content

@transaction.atomic
def create_passport_snapshot(*,version,actor,request=None,artifact=None,inspection_run=None):
    version=DatasetVersion.objects.select_for_update().select_related('dataset','dataset__organization').get(pk=version.pk)
    if artifact is not None:
        artifact=Artifact.objects.select_for_update().get(pk=artifact.pk)
    if inspection_run is not None:
        inspection_run=InspectionRun.objects.select_for_update().get(pk=inspection_run.pk)
    content=build_passport(version,artifact=artifact,inspection_run=inspection_run)
    revision=(PassportSnapshot.objects.filter(dataset_version=version).aggregate(maximum=Max('revision'))['maximum'] or 0)+1
    checksum=canonical_digest(content)
    snapshot=PassportSnapshot.objects.create(organization=version.dataset.organization,dataset_version=version,revision=revision,content=content,checksum_sha256=checksum,created_by=actor)
    record_event(organization=version.dataset.organization,actor=actor,event_type='passport.created',target_type='passport_snapshot',target_id=snapshot.pk,request=request,metadata={'status':'created'})
    return snapshot
