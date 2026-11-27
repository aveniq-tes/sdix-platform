import hashlib,json
from django.utils import timezone
from django.db.models import Q
from apps.intake.models import Artifact
from apps.inspection.models import InspectionRun,Finding
from apps.evidence.models import Claim,ClaimAssessment,ClaimEvidenceLink
from apps.policy.services import simulate_access
from .profiles import PROFILES,PROFILE_VERSION
from .models import ReadinessAssessment
ENGINE_VERSION="sdix-readiness-engine-0.1"
ACCEPTED={ClaimAssessment.Status.VERIFIED,ClaimAssessment.Status.CORROBORATED}
RESOLVED_FINDING_REVIEW={"resolved","false_positive"}

def _latest_assessment(claim):
 return claim.assessments.order_by("-created_at","-id").first()
def _status(claim):
 assessment=_latest_assessment(claim)
 return assessment.status if assessment else ClaimAssessment.Status.SUBMITTED

def _assess_claims(version,required):
 qs=Claim.objects.filter(dataset=version.dataset).filter(Q(dataset_version__isnull=True)|Q(dataset_version=version)).prefetch_related("assessments","evidence_links__evidence")
 claims=list(qs)
 checks=[];refs=[];missing=[];reviews=[]
 for category in required:
  matching=[c for c in claims if c.category==category]
  if not matching:
   missing.append(category);checks.append({"code":f"claim_{category}","status":"missing","passed":False});continue
  # Version claims are preferred but dataset-level claims remain applicable.
  matching.sort(key=lambda c:(c.dataset_version_id==version.pk,c.created_at),reverse=True)
  any_accepted=False;contradiction=False;accepted_without_support=False;unresolved=False;rejected=False
  for claim in matching:
   status=_status(claim)
   supporting=list(claim.evidence_links.filter(relation=ClaimEvidenceLink.Relation.SUPPORTS).values_list("evidence_id",flat=True))
   contradict_count=claim.evidence_links.filter(relation=ClaimEvidenceLink.Relation.CONTRADICTS).count()
   refs.append({"claim_id":str(claim.pk),"category":category,"status":status,"scope":"version" if claim.dataset_version_id else "dataset","supporting_evidence_ids":[str(i) for i in supporting],"contradicting_evidence_count":contradict_count})
   contradiction|=bool(contradict_count)
   if status in ACCEPTED and supporting:any_accepted=True
   elif status in ACCEPTED and not supporting:accepted_without_support=True
   elif status==ClaimAssessment.Status.REJECTED:rejected=True
   else:unresolved=True
  if contradiction:
   reviews.append(f"{category}_contradictory_evidence");checks.append({"code":f"claim_{category}","passed":False,"status":"contradictory"})
  elif any_accepted:
   checks.append({"code":f"claim_{category}","passed":True,"status":"supported_corroborated_or_verified"})
  elif accepted_without_support:
   missing.append(f"{category}_supporting_evidence");checks.append({"code":f"claim_{category}","passed":False,"status":"assessment_without_support"})
  elif rejected:
   reviews.append(f"{category}_claim_rejected");checks.append({"code":f"claim_{category}","passed":False,"status":"rejected"})
  else:
   reviews.append(f"{category}_claim_unresolved");checks.append({"code":f"claim_{category}","passed":False,"status":"unresolved"})
 return checks,refs,missing,reviews

def assess_dataset_readiness(*,version,subject,purpose,declared_context=None):
 dataset=version.dataset;profile=PROFILES[purpose];action=profile["action"]
 checks=[];refs={"artifact":None,"inspection_run":None,"findings":[],"claims":[],"policy_preview":None}
 blockers=[];reviews=[];missing=[];conditions=[]
 artifact=version.artifacts.order_by("-created_at","-id").first()
 if not artifact:
  missing.append("artifact");checks.append({"code":"artifact_present","passed":False,"status":"missing"})
 else:
  refs["artifact"]={"id":str(artifact.pk),"sha256":artifact.checksum_sha256,"state":artifact.state,"format":artifact.detected_format,"scanner":artifact.scanner_name,"scanner_version":artifact.scanner_version,"scan_result":artifact.scan_details.get("result")}
  checks.append({"code":"artifact_present","passed":True,"status":"present"})
  if artifact.state=="clean" and artifact.scan_details.get("result")=="clean":
   checks.append({"code":"scanner_clean","passed":True,"status":"clean"})
  elif artifact.state in {"rejected","failed"}:
   blockers.append("artifact_scan_rejected_or_failed");checks.append({"code":"scanner_clean","passed":False,"status":artifact.state})
  else:
   blockers.append("artifact_not_scanner_clean");checks.append({"code":"scanner_clean","passed":False,"status":artifact.state})
 run=InspectionRun.objects.filter(dataset_version=version,artifact=artifact).order_by("-created_at","-id").first() if artifact else None
 if not run:
  missing.append("inspection_run_for_current_artifact");checks.append({"code":"inspection_completed","passed":False,"status":"missing"})
 elif run.state!="completed":
  (blockers if run.state=="failed" else missing).append("inspection_failed" if run.state=="failed" else "inspection_not_completed")
  checks.append({"code":"inspection_completed","passed":False,"status":run.state})
 else:
  refs["inspection_run"]={"id":str(run.pk),"inspector":run.inspector_name,"version":run.inspector_version,"summary":run.summary}
  checks.append({"code":"inspection_completed","passed":True,"status":"completed"})
  findings=list(run.findings.all().order_by("severity","code","id"))
  refs["findings"]=[{"id":str(f.pk),"code":f.code,"severity":f.severity,"category":f.category,"title":f.title} for f in findings[:200]]
  if len(findings)>200:conditions.append("finding_reference_list_limited_to_200")
  critical=[];high=[];privacy=[]
  for f in findings:
   rv=f.reviews.order_by("-created_at","-id").first()
   cleared=bool(rv and rv.status in RESOLVED_FINDING_REVIEW)
   if f.severity=="critical" and not cleared:critical.append(f.code)
   elif f.severity=="high" and not cleared:high.append(f.code)
   if f.category=="privacy" and not cleared:privacy.append(f.code)
  if critical:blockers.extend("critical_finding:"+c for c in critical)
  if high:reviews.extend("high_finding:"+c for c in high)
  if privacy:reviews.extend("privacy_signal:"+c for c in privacy)
  checks.append({"code":"critical_findings","passed":not critical,"status":"blocked" if critical else "clear"})
  checks.append({"code":"high_findings","passed":not high,"status":"review_required" if high else "clear"})
  checks.append({"code":"privacy_signals","passed":not privacy,"status":"review_required" if privacy else "clear"})
 claim_checks,claim_refs,claim_missing,claim_reviews=_assess_claims(version,profile["required_claims"])
 checks.extend(claim_checks);refs["claims"]=claim_refs;missing.extend(claim_missing);reviews.extend(claim_reviews)
 policy=simulate_access(actor=subject,dataset=dataset,action=action,purpose=purpose,dataset_version=version)
 refs["policy_preview"]={k:policy.get(k) for k in ["allowed","reason_code","explanation","policy_version","checks"]}
 checks.append({"code":"policy_authorises_purpose","passed":policy["allowed"],"status":"allowed" if policy["allowed"] else "denied","reason_code":policy["reason_code"]})
 if not policy["allowed"]:blockers.append("policy_denied_for_intended_use")
 if blockers:outcome=ReadinessAssessment.Outcome.BLOCKED
 elif reviews:outcome=ReadinessAssessment.Outcome.REVIEW
 elif missing:outcome=ReadinessAssessment.Outcome.INSUFFICIENT
 elif conditions:outcome=ReadinessAssessment.Outcome.CONDITIONAL
 else:outcome=ReadinessAssessment.Outcome.ELIGIBLE
 snapshot={
  "schema_version":"sdix-readiness-0.1","engine_version":ENGINE_VERSION,"profile_version":PROFILE_VERSION,"created_at":timezone.now().isoformat(),
  "dataset":{"id":str(dataset.pk),"name":dataset.name},
  "dataset_version":{"id":str(version.pk),"version_number":version.version_number,"sha256":version.checksum_sha256 or (refs["artifact"]["sha256"] if refs["artifact"] else None)},
  "subject_user_id":str(subject.pk),"purpose":purpose,"action":action,"declared_context":declared_context or {},
  "outcome":outcome,"checks":checks,"blockers":sorted(set(blockers)),"human_review_reasons":sorted(set(reviews)),
  "missing_evidence":sorted(set(missing)),"conditions":sorted(set(conditions)),"source_references":refs,
  "limitations":["Assessment is purpose- and dataset-version-specific.","Declared context is not independently verified.","Policy preview does not grant access; execution must re-check authorization.","Findings are signals, not legal or scientific conclusions.","This is not certification or legal advice."]
 }
 return {"outcome":outcome,"action":action,"snapshot":snapshot}

def create_assessment_record(*,version,actor,subject,purpose,declared_context=None):
 result=assess_dataset_readiness(version=version,subject=subject,purpose=purpose,declared_context=declared_context)
 snapshot=result["snapshot"]
 digest=hashlib.sha256(json.dumps(snapshot,sort_keys=True,separators=(",",":"),ensure_ascii=False,default=str).encode()).hexdigest()
 return ReadinessAssessment.objects.create(organization=version.dataset.organization,dataset_version=version,requested_by=actor,subject_user=subject,purpose=purpose,action=result["action"],declared_context=declared_context or {},outcome=result["outcome"],snapshot=snapshot,checksum_sha256=digest)
