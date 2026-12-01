import hashlib,json,uuid
from django.db import transaction
from django.utils import timezone
from rest_framework import generics,permissions,status,serializers
from rest_framework.exceptions import NotFound,PermissionDenied
from rest_framework.response import Response
from apps.authn.models import APIKey
from apps.authn.permissions import APIKeyScopePermission
from apps.organizations.models import Membership,Organization
from apps.datasets.models import Dataset,DatasetVersion
from apps.audit.services import record_event
from .models import LineageEvent,LineageDatasetNode,LineageEventDataset,LineageMappingHistory
from .serializers import OpenLineageEventSerializer

ADMIN={Membership.Role.OWNER,Membership.Role.ADMIN}
def resolve_org(request,organization_id=None):
 if isinstance(request.auth,APIKey):
  org=request.auth.organization
  if organization_id and str(org.pk)!=str(organization_id):raise NotFound("Organisation not found.")
  return org,request.auth.user
 if not request.user.is_authenticated:raise NotFound("Organisation not found.")
 raw=organization_id or request.headers.get("X-SDIX-Organization-ID")
 if not raw:raise NotFound("Organisation not found.")
 org=Organization.objects.filter(pk=raw).first()
 if not org or not Membership.objects.filter(organization=org,user=request.user,is_active=True).exists():raise NotFound("Organisation not found.")
 return org,request.user

class LineageEventListView(generics.GenericAPIView):
 permission_classes=[permissions.IsAuthenticated,APIKeyScopePermission]
 required_scopes={"GET":["lineage.read"],"POST":["lineage.write"]}
 def get(self,request,organization_id=None):
  org,_=resolve_org(request,organization_id)
  qs=LineageEvent.objects.filter(organization=org).prefetch_related("dataset_observations__node").order_by("-received_at")
  try: limit=max(1,min(int(request.query_params.get("limit",25)),100))
  except (TypeError,ValueError): raise serializers.ValidationError({"limit":"Must be an integer between 1 and 100."})
  records=[]
  for event in qs[:limit]:
   records.append({"id":str(event.pk),"run_id":str(event.run_id),"job":{"namespace":event.job_namespace,"name":event.job_name},"event_type":event.event_type,"event_time":event.event_time.isoformat(),"producer":event.producer,"schema_url":event.schema_url,"facets_summary":event.facets_summary,"datasets":[{"namespace":o.node.namespace,"name":o.node.name,"direction":o.direction,"facets_summary":o.facets_summary,"mapped_dataset_id":str(o.node.mapped_dataset_id) if o.node.mapped_dataset_id else None,"mapped_version_id":str(o.node.mapped_version_id) if o.node.mapped_version_id else None} for o in event.dataset_observations.all()]})
  return Response({"count":len(records),"results":records})
 @transaction.atomic
 def post(self,request,organization_id=None):
  org,actor=resolve_org(request,organization_id)
  if not isinstance(request.auth,APIKey):
   member=Membership.objects.filter(organization=org,user=actor,is_active=True).first()
   if not member or member.role==Membership.Role.AUDITOR:raise PermissionDenied("Read-only membership cannot emit lineage.")
  # Protect the endpoint from oversized facet payloads before serializer work.
  try:size=len(json.dumps(request.data,default=str).encode("utf-8"))
  except Exception:raise serializers.ValidationError("Invalid JSON event.")
  if size>1024*1024:raise serializers.ValidationError("Event payload exceeds 1 MiB.")
  s=OpenLineageEventSerializer(data=request.data);s.is_valid(raise_exception=True)
  payload,digest,facets=s.normalized();d=s.validated_data
  event,created=LineageEvent.objects.get_or_create(organization=org,event_hash=digest,defaults={
   "run_id":d["run"]["runId"],"job_namespace":d["job"]["namespace"],"job_name":d["job"]["name"],
   "event_type":d["eventType"],"event_time":d["eventTime"],"producer":d.get("producer",""),
   "schema_url":d.get("schemaURL",""),"facets_summary":facets,"created_by":actor,
  })
  if created:
   for direction,records in [("input",d.get("inputs",[])),("output",d.get("outputs",[]))]:
    for ordinal,item in enumerate(records):
     node,_=LineageDatasetNode.objects.get_or_create(organization=org,namespace=item["namespace"],name=item["name"])
     LineageEventDataset.objects.get_or_create(event=event,direction=direction,ordinal=ordinal,node=node,defaults={"facets_summary":facets[direction+"s"][ordinal]})
   record_event(organization=org,actor=actor,event_type="lineage.event.received",target_type="lineage_event",target_id=event.pk,request=request,metadata={"status":event.event_type.lower()})
  result={"event_id":str(event.pk),"event_hash":event.event_hash,"duplicate":not created,"event_type":event.event_type,"run_id":str(event.run_id),"dataset_observations":event.dataset_observations.count()}
  return Response(result,status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)

class DatasetMappingSerializer(serializers.Serializer):
 namespace=serializers.CharField(max_length=255)
 name=serializers.CharField(max_length=512)
 dataset=serializers.PrimaryKeyRelatedField(queryset=Dataset.objects.all())
 dataset_version=serializers.PrimaryKeyRelatedField(queryset=DatasetVersion.objects.all(),required=False,allow_null=True)
 def validate(self,data):
  org=self.context["organization"]
  if data["dataset"].organization_id!=org.pk:raise serializers.ValidationError({"dataset":"Dataset must belong to this organisation."})
  version=data.get("dataset_version")
  if version and version.dataset_id!=data["dataset"].pk:raise serializers.ValidationError({"dataset_version":"Version must belong to the selected dataset."})
  return data

class OrganizationDatasetMappingView(generics.GenericAPIView):
 permission_classes=[permissions.IsAuthenticated,APIKeyScopePermission]
 required_scopes={"GET":["lineage.read"],"POST":["lineage.map"]}
 def get_org(self):
  org,_=resolve_org(self.request,self.kwargs["organization_id"])
  member=Membership.objects.filter(organization=org,user=self.request.user,is_active=True).first()
  if not member or member.role not in ADMIN:raise NotFound("Organisation not found.")
  return org
 def get(self,request,organization_id):
  org=self.get_org()
  nodes=LineageDatasetNode.objects.filter(organization=org,mapped_dataset__isnull=False).select_related("mapped_dataset","mapped_version","mapped_by")
  return Response([{"namespace":n.namespace,"name":n.name,"dataset_id":str(n.mapped_dataset_id),"version_id":str(n.mapped_version_id) if n.mapped_version_id else None,"mapped_by":n.mapped_by.username if n.mapped_by else None,"mapped_at":n.mapped_at} for n in nodes])
 @transaction.atomic
 def post(self,request,organization_id):
  org=self.get_org()
  s=DatasetMappingSerializer(data=request.data,context={"organization":org});s.is_valid(raise_exception=True)
  node=LineageDatasetNode.objects.select_for_update().filter(organization=org,namespace=s.validated_data["namespace"],name=s.validated_data["name"]).first()
  if not node:raise NotFound("External lineage dataset has not been observed yet.")
  values=s.validated_data;old_dataset=node.mapped_dataset;old_version=node.mapped_version
  LineageMappingHistory.objects.create(node=node,prior_dataset=old_dataset,prior_version=old_version,new_dataset=values["dataset"],new_version=values.get("dataset_version"),actor=request.user)
  node.mapped_dataset=values["dataset"];node.mapped_version=values.get("dataset_version");node.mapped_by=request.user;node.mapped_at=timezone.now();node.save()
  record_event(organization=org,actor=request.user,event_type="lineage.dataset.mapped",target_type="lineage_dataset",target_id=node.pk,request=request,metadata={"status":"mapped"})
  return Response({"namespace":node.namespace,"name":node.name,"dataset_id":str(node.mapped_dataset_id),"version_id":str(node.mapped_version_id) if node.mapped_version_id else None,"mapped_at":node.mapped_at},status=201)

class DatasetLineageView(generics.GenericAPIView):
 permission_classes=[permissions.IsAuthenticated,APIKeyScopePermission]
 required_scopes={"GET":["lineage.read"]}
 def get(self,request,dataset_id):
  ds=Dataset.objects.filter(pk=dataset_id,organization__memberships__user=request.user,organization__memberships__is_active=True).distinct().first()
  if isinstance(request.auth,APIKey) and ds and ds.organization_id!=request.auth.organization_id:ds=None
  if not ds:raise NotFound("Dataset not found.")
  nodes=LineageDatasetNode.objects.filter(organization=ds.organization,mapped_dataset=ds).select_related("mapped_version")
  version_id=request.query_params.get("version_id")
  if version_id:
   try:version_id=uuid.UUID(version_id)
   except ValueError:raise serializers.ValidationError({"version_id":"Must be a valid UUID."}) from None
   nodes=nodes.filter(mapped_version_id=version_id)
  results=[]
  for node in nodes:
   observations=node.observations.select_related("event").order_by("-event__event_time")[:100]
   results.append({"external_dataset":{"namespace":node.namespace,"name":node.name},"mapped_version_id":str(node.mapped_version_id) if node.mapped_version_id else None,"observations":[{"event_id":str(o.event_id),"run_id":str(o.event.run_id),"job_namespace":o.event.job_namespace,"job_name":o.event.job_name,"event_type":o.event.event_type,"event_time":o.event.event_time,"direction":o.direction} for o in observations]})
  return Response({"dataset_id":str(ds.pk),"nodes":results})
