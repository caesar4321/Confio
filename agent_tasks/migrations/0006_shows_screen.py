from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('agent_tasks', '0005_google_cost'),
    ]

    operations = [
        migrations.AddField(
            model_name='agenttask',
            name='shows_screen',
            field=models.BooleanField(default=False, db_default=False),
        ),
    ]
