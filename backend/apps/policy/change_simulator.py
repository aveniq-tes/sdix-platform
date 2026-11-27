import hashlib,json
from django.utils import timezone
from apps.organizations.models import Membership
from .models import PolicyChangeSimulation
from .services import simulate_access
MAX_SUBJECTS=100
MAX_VERSIONS=50
MAX_MATRIX=1000

def _impact(before,after):
 if not before and after:return "access_added"
 if before and not after:return "access_removed"
 return "unchanged_allowed" if before else "unchanged_denied"

def _versions(dataset,requested_version=None,grant_version=None):
 if grant_version:return [grant_version],False
 if requested_version:return [requested_version],False
 values=list(dataset.versions.order_by("version_number")[:MAX_VERSIONS])
 truncated=dataset.versions.count()>MAX_VERSIONS
 return values or [None],truncated

def simulate_policy_change(*,organization,actor,values):
 op=values["operation"];dataset=values["dataset"];version=values.get("dataset_version");target=values.get("target_grant")
 subjects=[];subject_truncated=False
 if op==PolicyChangeSimulation.Operation.REVOKE:
  if target.subject_user_id:subjects=[target.subject_user]
  else:
   members=Membership.objects.filter(organization=target.subject_organization,is_active=True).select_related("user").order_by("user_id")
   if values.get("subject_user"):subjects=[values["subject_user"]]
   else:
    subject_truncated=members.count()>MAX_SUBJECTS
    subjects=[m.user for m in members[:MAX_SUBJECTS]]
  action=target.action;purpose=target.purpose
  versions,version_truncated=_versions(dataset,version,target.dataset_version)
 else:
  subjects=[values["subject_user"]];action=values["action"];purpose=values["purpose"]
  versions,version_truncated=_versions(dataset,version)
 matrix=[];matrix_truncated=False
 for subject in subjects:
  for ver in versions:
   if len(matrix)>=MAX_MATRIX:
    matrix_truncated=True;break
   before=simulate_access(actor=subject,dataset=dataset,action=action,purpose=purpose,dataset_version=ver)
   if op==PolicyChangeSimulation.Operation.REVOKE:
    after=simulate_access(actor=subject,dataset=dataset,action=action,purpose=purpose,dataset_version=ver,excluded_grant_ids=[target.pk])
   else:
    proposed={
     "subject_user_id":subject.pk,"action":action,"purpose":purpose,
     "dataset_version_id":version.pk if version else None,
     "starts_at":values["starts_at"],"expires_at":values.get("expires_at")
    }
    after=simulate_access(actor=subject,dataset=dataset,action=action,purpose=purpose,dataset_version=ver,hypothetical_grant=proposed)
   impact=_impact(before["allowed"],after["allowed"])
   matrix.append({
    "subject_user_id":str(subject.pk),"dataset_version_id":str(ver.pk) if ver else None,
    "before":{"allowed":before["allowed"],"reason_code":before["reason_code"],"explanation":before["explanation"]},
    "proposed":{"allowed":after["allowed"],"reason_code":after["reason_code"],"explanation":after["explanation"]},
    "impact":impact,
   })
 summary={key:sum(1 for item in matrix if item["impact"]==key) for key in ["access_added","access_removed","unchanged_allowed","unchanged_denied"]}
 snapshot={
  "schema_version":"sdix-policy-change-simulation-0.1","policy_version":"sdix-policy-0.2",
  "operation":op,"created_at":timezone.now().isoformat(),"organization_id":str(organization.pk),
  "dataset":{"id":str(dataset.pk),"name":dataset.name},
  "action":action,"purpose":purpose,
  "dataset_version_scope_id":str((version or (target.dataset_version if target else None)).pk) if (version or (target.dataset_version if target else None)) else None,
  "target_grant_id":str(target.pk) if target else None,
  "proposed_grant":{"subject_user_id":str(values["subject_user"].pk) if values.get("subject_user") else None,"action":action,"purpose":purpose,"dataset_version_id":str(version.pk) if version else None,"evidence_item_id":str(values["evidence_item"].pk) if values.get("evidence_item") else None,"starts_at":values["starts_at"].isoformat(),"expires_at":values.get("expires_at").isoformat() if values.get("expires_at") else None} if op=="grant" else {},
  "summary":summary,"subjects_evaluated":len(subjects),"versions_evaluated":len(versions),
  "subjects_truncated":subject_truncated,"versions_truncated":version_truncated,"matrix_truncated":matrix_truncated,
  "matrix":matrix,
  "limitations":["Dry-run only: no grant or lifecycle event is created.","Proposed grants authorize only hypothetically if later created, approved, and active.","Simulation is limited to the subjects and dataset versions included in this matrix.","Protected operations must re-check authorization at execution."]
 }
 canonical=json.dumps(snapshot,sort_keys=True,separators=(",",":"),ensure_ascii=False,default=str)
 digest=hashlib.sha256(canonical.encode()).hexdigest()
 resolved_version=version or (target.dataset_version if target else None)
 return PolicyChangeSimulation.objects.create(organization=organization,dataset=dataset,dataset_version=resolved_version,requested_by=actor,subject_user=values.get("subject_user"),operation=op,target_grant=target,action=action,purpose=purpose,proposed_grant=snapshot["proposed_grant"],snapshot=snapshot,checksum_sha256=digest)
