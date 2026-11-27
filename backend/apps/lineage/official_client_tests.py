import uuid
from datetime import datetime,timezone
from django.contrib.auth import get_user_model
from django.test import LiveServerTestCase
from apps.organizations.models import Organization,Membership
from apps.authn.services import create_api_key
from openlineage.client import OpenLineageClient
from openlineage.client.event_v2 import RunEvent,RunState,Run,Job,InputDataset,OutputDataset

class OfficialOpenLineageClientLiveTests(LiveServerTestCase):
 def setUp(self):
  user=get_user_model().objects.create_user(username="ol-client-test",password="Strong-password-123")
  self.org=Organization.objects.create(name="Official Client Test",slug="official-client-test")
  Membership.objects.create(organization=self.org,user=user,role="owner")
  _,self.token=create_api_key(organization=self.org,user=user,name="official-client integration",scopes=["lineage.write","lineage.read"])
 def test_official_python_client_posts_start_and_complete_events(self):
  client=OpenLineageClient(config={"transport":{"type":"http","url":self.live_server_url,"endpoint":"api/v1/lineage","auth":{"type":"api_key","apiKey":self.token},"timeout":5}})
  run_id=str(uuid.uuid4());now=datetime.now(timezone.utc).isoformat()
  inputs=[InputDataset(namespace="test://warehouse",name="source.records")]
  outputs=[OutputDataset(namespace="test://warehouse",name="clean.records")]
  job=Job(namespace="sdix-integration-test",name="official-client-example")
  run=Run(runId=run_id)
  client.emit(RunEvent(eventTime=now,producer="https://github.com/OpenLineage/OpenLineage",run=run,job=job,eventType=RunState.START,inputs=inputs,outputs=outputs))
  client.emit(RunEvent(eventTime=now,producer="https://github.com/OpenLineage/OpenLineage",run=run,job=job,eventType=RunState.COMPLETE,inputs=inputs,outputs=outputs))
  client.close()
  from apps.lineage.models import LineageEvent,LineageDatasetNode
  self.assertEqual(LineageEvent.objects.filter(organization=self.org,run_id=run_id).count(),2)
  self.assertEqual(LineageDatasetNode.objects.filter(organization=self.org).count(),2)
  self.assertTrue(LineageEvent.objects.filter(organization=self.org,run_id=run_id,event_type="START").exists())
  self.assertTrue(LineageEvent.objects.filter(organization=self.org,run_id=run_id,event_type="COMPLETE").exists())
