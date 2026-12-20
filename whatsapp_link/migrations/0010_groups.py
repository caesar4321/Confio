from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('whatsapp_link', '0009_errand_kind'),
    ]

    operations = [
        migrations.AddField(
            model_name='whatsapplink',
            name='groups_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='whatsappinbox',
            name='is_group',
            field=models.BooleanField(default=False),
        ),
        migrations.AddIndex(
            model_name='whatsappinbox',
            index=models.Index(fields=['link', 'is_group', '-created_at'], name='whatsapp_inbox_group_idx'),
        ),
    ]
