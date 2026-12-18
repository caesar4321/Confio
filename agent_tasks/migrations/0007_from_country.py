from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('agent_tasks', '0006_shows_screen'),
    ]

    operations = [
        migrations.AddField(
            model_name='agenttask',
            name='from_country',
            field=models.CharField(blank=True, default='', db_default='', max_length=2),
        ),
    ]
