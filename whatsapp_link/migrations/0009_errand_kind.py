from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('whatsapp_link', '0008_errands'),
    ]

    operations = [
        migrations.AddField(
            model_name='whatsapperrand',
            name='kind',
            field=models.CharField(choices=[('quote', 'Cotizar'), ('case', 'Atención al cliente')], default='quote',
                                   max_length=8),
        ),
    ]
