import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('assistant', '0019_phone_calendar_use'),
    ]

    operations = [
        migrations.CreateModel(
            name='MailCase',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('status', models.CharField(choices=[('pending', 'Primer correo sin enviar'), ('running', 'En curso'),
                                                     ('done', 'Terminado')], db_index=True, default='pending',
                                            max_length=10)),
                ('reason', models.CharField(blank=True, default='', max_length=16)),
                ('sealed', models.TextField()),
                ('next_check_at', models.DateTimeField(db_index=True)),
                ('last_activity_at', models.DateTimeField()),
                ('expires_at', models.DateTimeField()),
                ('finished_at', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('connection', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='cases',
                                                 to='assistant.gmailconnection')),
            ],
        ),
    ]
