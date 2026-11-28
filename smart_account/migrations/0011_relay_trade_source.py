from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('smart_account', '0010_relay_purchases'),
    ]

    operations = [
        migrations.AddField(
            model_name='smartrelaytrade',
            name='source',
            field=models.CharField(default='chat', max_length=4),
        ),
    ]
