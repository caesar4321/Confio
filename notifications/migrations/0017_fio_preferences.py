from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('notifications', '0016_fcmdevicetoken_language')]
    operations = [
        migrations.AddField('notificationpreference', name, models.BooleanField(default=True, db_default=True))
        for name in ('push_fio_daily', 'push_fio_updates')
    ]
