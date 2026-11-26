import uuid
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion

class Migration(migrations.Migration):
    initial = True
    dependencies = [
        ('organizations','0001_initial'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name='AuditEvent',
            fields=[
                ('id',models.UUIDField(default=uuid.uuid4,editable=False,primary_key=True,serialize=False)),
                ('event_type',models.CharField(max_length=100)),
                ('target_type',models.CharField(max_length=80)),
                ('target_id',models.CharField(max_length=80)),
                ('correlation_id',models.CharField(blank=True,max_length=128)),
                ('metadata',models.JSONField(blank=True,default=dict)),
                ('created_at',models.DateTimeField(auto_now_add=True,db_index=True)),
                ('actor',models.ForeignKey(blank=True,null=True,on_delete=django.db.models.deletion.SET_NULL,related_name='sdix_audit_events',to=settings.AUTH_USER_MODEL)),
                ('organization',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='audit_events',to='organizations.organization')),
            ],
            options={'ordering':['-created_at']},
        ),
        migrations.AddIndex(model_name='auditevent',index=models.Index(fields=['organization','created_at'],name='audit_org_created_idx')),
        migrations.AddIndex(model_name='auditevent',index=models.Index(fields=['target_type','target_id'],name='audit_target_idx')),
    ]
