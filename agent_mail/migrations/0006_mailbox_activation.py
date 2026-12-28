from django.db import migrations, models
from django.db.models import Min


def backfill(apps, schema_editor):
    db = schema_editor.connection.alias
    boxes = apps.get_model('agent_mail', 'Mailbox').objects.using(db)
    mail = apps.get_model('agent_mail', 'Mail').objects.using(db)
    outgoing = apps.get_model('agent_mail', 'Outgoing').objects.using(db)
    for pk in boxes.values_list('pk', flat=True).iterator():
        counts = mail.filter(mailbox_id=pk).aggregate(
            received=Min('received_at', filter=models.Q(sent=False)),
            sent=Min('received_at', filter=models.Q(sent=True)))
        accepted = outgoing.filter(mailbox_id=pk, status='sent').aggregate(first=Min('sent_at'))['first']
        sent = min((at for at in (accepted, counts['sent']) if at), default=None)
        boxes.filter(pk=pk).update(first_received_at=counts['received'], first_sent_at=sent)


class Migration(migrations.Migration):
    dependencies = [('agent_mail', '0005_leftover_filing')]
    operations = [
        migrations.AddField(model_name='mailbox', name=name, field=models.DateTimeField(blank=True, null=True))
        for name in ('first_received_at', 'first_sent_at', 'welcome_at')
    ] + [migrations.RunPython(backfill, migrations.RunPython.noop)]
