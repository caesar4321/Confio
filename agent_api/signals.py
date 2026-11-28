"""A deleted account's key dies with it (revoked, its seal emptied), so a
restored account never gets the old key back without Face."""
from django.conf import settings
from django.db.models.signals import post_save
from django.dispatch import receiver


@receiver(post_save, sender=settings.AUTH_USER_MODEL, dispatch_uid='agent_api_revoke_on_delete')
def revoke_on_account_deletion(sender, instance, **kwargs):
    if kwargs.get('raw'):
        return  # loaddata / a restore: no side effects on half-loaded rows
    if not getattr(instance, 'deleted_at', None):
        return
    from . import keys
    from .models import AgentApiKey

    if not AgentApiKey.objects.filter(user_id=instance.pk, revoked_at__isnull=True).exists():
        return
    # Not swallowed: the caller sees the error. soft_delete() is not atomic,
    # so the deletion may already stand; the key is then refused anyway
    # (keys.account_restriction refuses a deleted owner) until ops revokes it.
    keys.revoke(instance, None, reason='deleted')
