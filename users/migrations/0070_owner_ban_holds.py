from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('users','0069_tracked_referral_account')]
    operations = [
        migrations.AddField(model_name=model,name='owner_ban_suspended_at',
                            field=models.DateTimeField(null=True,blank=True,editable=False))
        for model in ('business','account')
    ]
