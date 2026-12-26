from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('assistant', '0021_fio_work_shares')]
    operations = [
        migrations.CreateModel(name='FioEntry', fields=[
            ('id', models.BigAutoField(primary_key=True, auto_created=True, serialize=False, verbose_name='ID')),
            ('day', models.DateField()),
            ('kind', models.CharField(max_length=16)),
            ('slot', models.PositiveBigIntegerField()),
            ('created_at', models.DateTimeField(auto_now_add=True)),
            ('completed_at', models.DateTimeField(null=True)),
            ('user', models.ForeignKey(null=True, to=settings.AUTH_USER_MODEL, on_delete=models.SET_NULL)),
        ], options={'constraints': [
            models.UniqueConstraint(fields=['day', 'kind', 'slot'], name='fio_day_slot'),
            models.UniqueConstraint(fields=['day', 'user'], condition=models.Q(kind='audio'), name='fio_audio_once'),
            models.UniqueConstraint(fields=['user'], condition=models.Q(kind__in=['new','returning']), name='fio_first_seen'),
        ]}),
    ]
