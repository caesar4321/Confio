from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('agent_tasks', '0007_from_country'),
    ]

    operations = [
        migrations.AddField(
            model_name='agentprofile',
            name='country',
            field=models.CharField(blank=True, default='', db_default='', max_length=2),
        ),
    ]
