"""Keys become the bot's public address (every request signed; nothing
secret stored), and API spot orders are recorded (founder, 2026-11-28).

A key made under the earlier bearer scheme cannot sign anything: it is
revoked here (its history stays), before the one-live-key-per-address rule."""
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def revoke_bearer_keys(apps, schema_editor):
    from django.utils import timezone

    AgentApiKey = apps.get_model('agent_api', 'AgentApiKey')
    AgentApiKey.objects.filter(revoked_at__isnull=True).update(revoked_at=timezone.now(), revoked_reason='admin')


class Migration(migrations.Migration):

    dependencies = [
        ('agent_api', '0001_initial'),
        ('smart_account', '0011_relay_trade_source'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RunPython(revoke_bearer_keys, migrations.RunPython.noop),
        migrations.RemoveField(model_name='agentapikey', name='prefix'),
        migrations.RemoveField(model_name='agentapikey', name='sealed_token'),
        migrations.RemoveField(model_name='agentapikey', name='secret_hmac'),
        migrations.RemoveField(model_name='agentapirequest', name='claimed_prefix'),
        migrations.AddField(
            model_name='agentapikey',
            name='address',
            field=models.CharField(db_index=True, default='', max_length=42),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name='agentapirequest',
            name='claimed_address',
            field=models.CharField(blank=True, db_index=True, default='', max_length=42),
        ),
        migrations.AlterField(
            model_name='agentapikeyevent',
            name='action',
            field=models.CharField(choices=[('issued', 'Registered'), ('rotated', 'Replaced'), ('revoked', 'Revoked'),
                                            ('refused', 'Refused')], max_length=10),
        ),
        migrations.AddConstraint(
            model_name='agentapikey',
            constraint=models.UniqueConstraint(condition=models.Q(('revoked_at__isnull', True)), fields=('address',),
                                               name='agent_api_one_live_key_per_address'),
        ),
        migrations.CreateModel(
            name='AgentApiOrder',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('client_order_id', models.CharField(max_length=36)),
                ('request_id', models.CharField(db_index=True, max_length=40)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('key', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='orders',
                                          to='agent_api.agentapikey')),
                ('trade', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='agent_order',
                                               to='smart_account.smartrelaytrade')),
                ('user', models.ForeignKey(db_index=False, on_delete=django.db.models.deletion.PROTECT,
                                           related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'indexes': [models.Index(fields=['user', 'created_at'], name='agent_api_order_user_idx')],
                'constraints': [models.UniqueConstraint(fields=('user', 'client_order_id'),
                                                        name='agent_api_order_client_id_uniq')],
            },
        ),
    ]
