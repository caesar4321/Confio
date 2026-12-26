from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('assistant', '0022_fioentry'), ('inbox', '0031_activity_share_account_trade')]
    operations = [
        migrations.CreateModel(name='FioPriceWatch', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('position', models.PositiveSmallIntegerField()),
            ('product', models.CharField(max_length=64)),
            ('pt', models.BooleanField(default=False)),
            ('next_check', models.DateTimeField(db_index=True)),
            ('expires', models.DateTimeField()),
            ('best', models.DecimalField(max_digits=20, decimal_places=4)),
            ('last_price', models.CharField(blank=True, max_length=40)),
            ('checked', models.DateTimeField(null=True)),
            ('account', models.ForeignKey(on_delete=models.CASCADE, to='users.account')),
            ('source', models.ForeignKey(on_delete=models.CASCADE, to='inbox.supportmessage')),
        ], options={'constraints': [models.UniqueConstraint(fields=['account', 'product'], name='fio_watch_product')]}),
    ]
