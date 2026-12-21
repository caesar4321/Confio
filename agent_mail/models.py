"""The agent mailbox. Mail is kept as mail (S3, eu-central-2), not as facts: it stays until the person deletes it,
the quota pushes it out (oldest first) or the account closes. Hard-deleted on purpose."""
from django.conf import settings
from django.db import models


class Mailbox(models.Model):
    class Status(models.TextChoices):
        ACTIVE = 'active', 'Activo'
        PAUSED = 'paused', 'Pausado'      # banned, deactivated or abuse: mail to it is dropped unread, not kept
        RETIRED = 'retired', 'Retirado'   # the account closed: refused for ever, never given to anyone else

    # SET_NULL: a retired address outlives its person and is never assigned again.
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='agent_mailbox')
    local_part = models.CharField(max_length=64, unique=True)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.ACTIVE, db_index=True)
    used_bytes = models.BigIntegerField(default=0)
    # 'account' (banned or deactivated: lifted by the sweep when that ends) or 'abuse' (by hand, lifted by hand).
    pause_reason = models.CharField(max_length=8, blank=True, default='')
    # A build with the mailbox screen showed it: from then on the agent may give the address on forms, because she
    # can read what comes back.
    shown_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    retired_at = models.DateTimeField(null=True, blank=True)
    # Every object under box/<id>/ deleted after retiring: the sweep retries until this is set.
    purged_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f'Mailbox {self.pk} {self.status}'


class Mail(models.Model):
    mailbox = models.ForeignKey(Mailbox, on_delete=models.CASCADE, related_name='mails')
    key = models.CharField(max_length=200, unique=True)   # the S3 object
    digest = models.CharField(max_length=64)              # sha256 of the raw mail: the same mail is kept once
    size = models.BigIntegerField()
    received_at = models.DateTimeField()
    # {from, subject, preview, dkim, attachments: [{name, size}]}: what the list shows, never logged.
    sealed = models.TextField()
    task = models.ForeignKey('agent_tasks.AgentTask', on_delete=models.SET_NULL, null=True, blank=True,
                             related_name='+')
    code_used_at = models.DateTimeField(null=True, blank=True)
    told_at = models.DateTimeField(null=True, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)
    # Delivered here though its own To/Cc name another address: she forwards her Gmail or iCloud (counts only).
    forwarded = models.BooleanField(default=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['mailbox', 'digest'], name='agent_mail_once')]
        indexes = [models.Index(fields=['mailbox', 'received_at'], name='agent_mail_box_time')]

    def __str__(self):
        return f'Mail {self.pk}'


class Leftover(models.Model):
    """An S3 copy whose row is gone (she deleted it, or the quota pushed it out) but whose delete failed: the sweep
    deletes it again, so a deleted mail never stays in storage."""
    key = models.CharField(max_length=200, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'Leftover {self.pk}'


class Deleted(models.Model):
    """A mail she deleted, by its digest only (no content), for DELETED_DAYS: a copy of it still on its way in (an
    intake copy that would not delete, a held copy) is never filed again."""
    mailbox = models.ForeignKey(Mailbox, on_delete=models.CASCADE, related_name='deleted')
    digest = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=['mailbox', 'digest'])]

    def __str__(self):
        return f'Deleted {self.pk}'
