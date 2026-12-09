import hashlib,json
from urllib.parse import urlparse
from rest_framework import serializers
from config.fields import BoundedJSONField
from .models import LineageEvent
EVENTS=[(x,x) for x in LineageEvent.EventType.values]
def facet_digest(value):
 canonical=json.dumps(value or {},sort_keys=True,separators=(",",":"),ensure_ascii=False,default=str)
 return {"names":sorted((value or {}).keys())[:100],"sha256":hashlib.sha256(canonical.encode()).hexdigest()}
class EntitySerializer(serializers.Serializer):
 namespace=serializers.CharField(max_length=255)
 name=serializers.CharField(max_length=512)
 facets=BoundedJSONField(required=False,default=dict,require_object=True,max_bytes=32*1024,max_nodes=2048,max_depth=10,max_container_items=256,max_string_length=8192)
 def validate_namespace(self,value):
  parsed=urlparse(value)
  if parsed.username or parsed.password:raise serializers.ValidationError("Namespace must not contain embedded credentials.")
  if parsed.query or parsed.fragment:raise serializers.ValidationError("Namespace must not contain query strings or fragments.")
  return value
 def validate_facets(self,value):
  if not isinstance(value,dict):raise serializers.ValidationError("Facets must be a JSON object.")
  if len(value)>100:raise serializers.ValidationError("Maximum 100 facet keys.")
  return value
class JobSerializer(serializers.Serializer):
 namespace=serializers.CharField(max_length=255)
 name=serializers.CharField(max_length=255)
 facets=BoundedJSONField(required=False,default=dict,require_object=True,max_bytes=32*1024,max_nodes=2048,max_depth=10,max_container_items=256,max_string_length=8192)
 def validate_facets(self,value):
  if not isinstance(value,dict):raise serializers.ValidationError("Facets must be a JSON object.")
  if len(value)>100:raise serializers.ValidationError("Maximum 100 facet keys.")
  return value
class RunSerializer(serializers.Serializer):
 runId=serializers.UUIDField()
 facets=BoundedJSONField(required=False,default=dict,require_object=True,max_bytes=32*1024,max_nodes=2048,max_depth=10,max_container_items=256,max_string_length=8192)
 def validate_facets(self,value):
  if not isinstance(value,dict):raise serializers.ValidationError("Facets must be a JSON object.")
  if len(value)>100:raise serializers.ValidationError("Maximum 100 facet keys.")
  return value
class OpenLineageEventSerializer(serializers.Serializer):
 eventType=serializers.ChoiceField(choices=EVENTS)
 eventTime=serializers.DateTimeField()
 run=RunSerializer()
 job=JobSerializer()
 inputs=EntitySerializer(many=True,required=False,default=list)
 outputs=EntitySerializer(many=True,required=False,default=list)
 producer=serializers.URLField(max_length=1000,required=False,allow_blank=True)
 schemaURL=serializers.URLField(max_length=1000,required=False,allow_blank=True)
 def validate(self,data):
  if len(data.get("inputs",[]))>500 or len(data.get("outputs",[]))>500:raise serializers.ValidationError("Maximum 500 input or output datasets per event.")
  if not data["eventTime"].tzinfo:raise serializers.ValidationError({"eventTime":"Timezone-aware timestamp required."})
  return data
 def normalized(self):
  d=self.validated_data
  facets={"job":facet_digest(d["job"].get("facets")),"run":facet_digest(d["run"].get("facets")),"inputs":[facet_digest(x.get("facets")) for x in d.get("inputs",[])],"outputs":[facet_digest(x.get("facets")) for x in d.get("outputs",[])]}
  payload={
   "eventType":d["eventType"],"eventTime":d["eventTime"].isoformat(),"run":{"runId":str(d["run"]["runId"])},
   "job":{"namespace":d["job"]["namespace"],"name":d["job"]["name"]},
   "inputs":[{"namespace":x["namespace"],"name":x["name"]} for x in d.get("inputs",[])],
   "outputs":[{"namespace":x["namespace"],"name":x["name"]} for x in d.get("outputs",[])],
   "producer":d.get("producer",""),"schemaURL":d.get("schemaURL",""),"facets_summary":facets
  }
  digest=hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(",",":"),ensure_ascii=False,default=str).encode()).hexdigest()
  return payload,digest,facets
