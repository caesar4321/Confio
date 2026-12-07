from django.db import migrations, models


def waiting_kinds(apps, schema_editor):
    # Before 0007 a person's 'reply' or 'urgent' was what waited for her answer.
    apps.get_model('whatsapp_link', 'WhatsAppNotice').objects.filter(kind__in=('reply', 'urgent')).update(waits=True)


class Migration(migrations.Migration):

    dependencies = [
        ('whatsapp_link', '0006_followups'),
    ]

    operations = [
        migrations.AddField(
            model_name='whatsappnotice',
            name='waits',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='whatsappnotice',
            name='business',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='whatsappnotice',
            name='due_at',
            field=models.DateTimeField(blank=True, db_index=True, null=True),
        ),
        migrations.AddField(
            model_name='whatsappnotice',
            name='due_all_day',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='whatsappnotice',
            name='reminded_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='whatsappnotice',
            name='seen_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(waiting_kinds, migrations.RunPython.noop),
    ]
