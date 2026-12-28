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
    first_received_at = models.DateTimeField(null=True, blank=True)
    first_sent_at = models.DateTimeField(null=True, blank=True)
    welcome_at = models.DateTimeField(null=True, blank=True)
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
    # A mail Confío IA sent from her address (outbound.py): kept here so her mailbox shows it and the tarea can
    # read its thread. Its sealed fields name who it went to ('to').
    # Defaults in the database too: a worker still on the code before these columns files mail during a deploy, and
    # a refused insert would read as "already kept" (ingest.file).
    sent = models.BooleanField(default=False, db_default=False)
    # The tarea it belongs to (sent by it, or a reply to it), and the other side's address, keyed (errands.party_key):
    # a thread is read without unsealing every mail.
    errand = models.ForeignKey('MailErrand', on_delete=models.SET_NULL, null=True, blank=True, related_name='mails')
    party = models.CharField(max_length=64, blank=True, default='', db_default='', db_index=True)
    # Filed, not yet given to a tarea or told (ingest.take): a worker that stops in between leaves it for the next run.
    pending = models.BooleanField(default=False, db_default=False)
    # A tarea gave it back (errands._tell_as_mail) and her normal notice has not run yet: the sweep queues it again.
    tell_owed = models.BooleanField(default=False, db_default=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['mailbox', 'digest'], name='agent_mail_once')]
        indexes = [models.Index(fields=['mailbox', 'received_at'], name='agent_mail_box_time')]

    def __str__(self):
        return f'Mail {self.pk}'


class Leftover(models.Model):
    """An S3 copy whose row is gone (she deleted it, or the quota pushed it out) but whose delete failed: the sweep
    deletes it again, so a deleted mail never stays in storage. Written before the copy is made or its row goes, so a
    worker that dies in between leaves its name. `filing`: being filed now, the sweep waits (ingest.FILING)."""
    key = models.CharField(max_length=200, unique=True)
    filing = models.BooleanField(default=False, db_default=False)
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


class MailErrand(models.Model):
    """A mail tarea she approved once with a typed yes (errands.py): Confío IA writes to the recipients shown, within
    its limits, until it has what she asked for. Its words are sealed; the rows of its mails are Mail and Outgoing."""

    class Status(models.TextChoices):
        RUNNING = 'running', 'En curso'
        DONE = 'done', 'Terminada'

    mailbox = models.ForeignKey(Mailbox, on_delete=models.CASCADE, related_name='errands')
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.RUNNING, db_index=True)
    reason = models.CharField(max_length=12, blank=True, default='')
    allowance = models.PositiveSmallIntegerField()
    sent_count = models.PositiveSmallIntegerField(default=0)
    # {goal, share, said, lang, subject, attachments: [{mail, index, name, size}], targets: [...], steps}
    sealed = models.TextField()
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    told_at = models.DateTimeField(null=True, blank=True)   # its result is in her conversation (or none is owed)

    class Meta:
        indexes = [models.Index(fields=['mailbox', 'status'], name='agent_mail_errand_box')]

    def __str__(self):
        return f'MailErrand {self.pk} {self.status}'


class Outgoing(models.Model):
    """One mail on its way out, sent at most once (gmail/compose.py's states): QUEUED until its worker claims it,
    PREPARING while its files are read (cancellable), SENDING while SES is asked, then SENT, FAILED (SES refused
    it: nothing left) or UNKNOWN (no answer: it may have left, so it is never sent again)."""

    class Status(models.TextChoices):
        QUEUED = 'queued', 'En cola'
        PREPARING = 'preparing', 'Preparando'
        SENDING = 'sending', 'Enviando'
        SENT = 'sent', 'Enviado'
        FAILED = 'failed', 'Rechazado'
        UNKNOWN = 'unknown', 'Desconocido'
        CANCELLED = 'cancelled', 'Cancelado'

    mailbox = models.ForeignKey(Mailbox, on_delete=models.CASCADE, related_name='outgoing')
    errand = models.ForeignKey(MailErrand, on_delete=models.CASCADE, related_name='outgoing')
    party = models.CharField(max_length=64)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.QUEUED, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    # Ours, set before sending: replies name it in In-Reply-To / References.
    message_id = models.CharField(max_length=250, unique=True)
    ses_id = models.CharField(max_length=120, blank=True, default='', db_index=True)
    # {to, name, subject, body, in_reply_to, references, attachments: [{mail, index, name}]}
    sealed = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    claimed_at = models.DateTimeField(null=True, blank=True)   # handed to SES (its answer can come later: sent_at)
    sent_at = models.DateTimeField(null=True, blank=True)
    recorded = models.BooleanField(default=False)   # its tarea has learned how it went (agent_mail/errands.after_send)
    copied = models.BooleanField(default=False)     # her copy was filed, or could not be (outbound.keep_copy)

    def __str__(self):
        return f'Outgoing {self.pk} {self.status}'


class Suppressed(models.Model):
    """An address that bounced for good or complained: never written to again, by anyone's tarea (keyed only)."""
    party = models.CharField(max_length=64, unique=True)
    kind = models.CharField(max_length=10)   # 'bounce' or 'complaint'
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'Suppressed {self.pk} {self.kind}'
