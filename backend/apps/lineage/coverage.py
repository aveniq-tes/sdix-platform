from collections import defaultdict
from django.utils import timezone
from rest_framework import generics,permissions
from rest_framework.response import Response
from apps.authn.permissions import APIKeyScopePermission
from apps.lineage.models import LineageDatasetNode,LineageEvent,LineageEventDataset
from .views import resolve_org

class LineageCoverageReportView(generics.GenericAPIView):
 permission_classes=[permissions.IsAuthenticated,APIKeyScopePermission]
 required_scopes={"GET":["lineage.read"]}
 def get(self,request,organization_id):
  org,_=resolve_org(request,organization_id)
  nodes=LineageDatasetNode.objects.filter(organization=org).select_related("mapped_dataset","mapped_version")
  observations=LineageEventDataset.objects.filter(event__organization=org).select_related("event","node")
  events=LineageEvent.objects.filter(organization=org)
  unmapped_qs=nodes.filter(mapped_dataset__isnull=True)
  unmapped_count=unmapped_qs.count()
  unmapped=[{"namespace":n.namespace,"name":n.name,"observation_count":n.observations.count()} for n in unmapped_qs.order_by("namespace","name")[:100]]
  inconsistencies=[]
  for node in nodes.filter(mapped_dataset__isnull=False):
   latest=node.mapped_dataset.versions.order_by("-version_number").first()
   if node.mapped_version and latest and node.mapped_version_id!=latest.pk:
    inconsistencies.append({"external_dataset":{"namespace":node.namespace,"name":node.name},"dataset_id":str(node.mapped_dataset_id),"mapped_version_id":str(node.mapped_version_id),"latest_version_id":str(latest.pk),"issue":"mapping_points_to_non_latest_version"})
  runs=defaultdict(lambda:{"job":None,"events":set(),"inputs":0,"outputs":0})
  for event in events.order_by("received_at"):
   g=runs[str(event.run_id)];g["job"]={"namespace":event.job_namespace,"name":event.job_name};g["events"].add(event.event_type)
  for observation in observations:
   runs[str(observation.event.run_id)][observation.direction+"s"]+=1
  terminal={"COMPLETE","FAIL","ABORT"}
  incomplete=[]
  for run_id,g in runs.items():
   issues=[]
   if "START" not in g["events"]:issues.append("missing_start")
   if not g["events"].intersection(terminal):issues.append("missing_terminal_event")
   if not g["inputs"]:issues.append("no_input_datasets")
   if not g["outputs"]:issues.append("no_output_datasets")
   if issues:incomplete.append({"run_id":run_id,"job":g["job"],"event_types":sorted(g["events"]),"input_count":g["inputs"],"output_count":g["outputs"],"issues":issues})
  total=nodes.count();mapped=nodes.filter(mapped_dataset__isnull=False).count()
  obs_total=observations.count();obs_mapped=observations.filter(node__mapped_dataset__isnull=False).count()
  return Response({"organization_id":str(org.pk),"generated_at":timezone.now().isoformat(),"coverage":{"external_dataset_nodes":total,"mapped_nodes":mapped,"unmapped_nodes":total-mapped,"mapping_percent":round(mapped/total*100,2) if total else None,"observations":obs_total,"mapped_observations":obs_mapped,"unmapped_observations":obs_total-obs_mapped,"observation_mapping_percent":round(obs_mapped/obs_total*100,2) if obs_total else None},"unlinked_datasets":unmapped,"unlinked_dataset_total":unmapped_count,"unlinked_dataset_list_truncated":unmapped_count>100,"incomplete_pipeline_runs":incomplete[:100],"incomplete_pipeline_run_total":len(incomplete),"incomplete_runs_truncated":len(incomplete)>100,"mapping_inconsistencies":inconsistencies[:100],"mapping_inconsistency_total":len(inconsistencies),"mapping_inconsistencies_truncated":len(inconsistencies)>100,"recommendations":[*( [f"Map {unmapped_count} observed external dataset(s)."] if unmapped else []),*( [f"Review {len(incomplete)} pipeline run(s) with incomplete lifecycle or input/output metadata."] if incomplete else []),*( [f"Resolve {len(inconsistencies)} mapping version inconsistency(ies)."] if inconsistencies else [])]})
