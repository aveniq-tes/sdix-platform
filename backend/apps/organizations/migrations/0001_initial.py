import uuid
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion

class Migration(migrations.Migration):
    initial = True
    dependencies = [migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.CreateModel(name='Organization', fields=[('id',models.UUIDField(default=uuid.uuid4,editable=False,primary_key=True,serialize=False)),('name',models.CharField(max_length=160)),('slug',models.SlugField(max_length=180,unique=True)),('created_at',models.DateTimeField(auto_now_add=True)),('updated_at',models.DateTimeField(auto_now=True))], options={'ordering':['name','created_at']}),
        migrations.CreateModel(name='Membership', fields=[('id',models.UUIDField(default=uuid.uuid4,editable=False,primary_key=True,serialize=False)),('role',models.CharField(choices=[('owner','Owner'),('admin','Administrator'),('member','Member'),('auditor','Auditor')],default='member',max_length=16)),('joined_at',models.DateTimeField(auto_now_add=True)),('is_active',models.BooleanField(default=True)),('organization',models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,related_name='memberships',to='organizations.organization')),('user',models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,related_name='sdix_memberships',to=settings.AUTH_USER_MODEL))]),
        migrations.AddConstraint(model_name='membership',constraint=models.UniqueConstraint(fields=('organization','user'),name='unique_org_user_membership')),
        migrations.AddIndex(model_name='membership',index=models.Index(fields=['user','is_active'],name='organizations_user_active_idx')),
        migrations.AddIndex(model_name='membership',index=models.Index(fields=['organization','is_active'],name='organizations_org_active_idx')),
    ]
