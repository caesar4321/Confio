"""The person's WhatsApp, linked as one more device in whatsapp-bridge (whatsmeow), theirs alone.

Hard-deleted on purpose: unlinking logs the device out and deletes its keys in the bridge,
the important messages kept and the drafts. Everything that came from
WhatsApp is sealed (users.encryption); only fixed kinds and times are plain.
"""
import uuid

from django.conf import settings
from django.db import models


class WhatsAppLink(models.Model):
    class State(models.TextChoices):
        PAIRING = 'pairing', 'Esperando el código'
        LINKED = 'linked', 'Vinculado'
        GONE = 'gone', 'Desvinculado desde el teléfono'
        FAILED = 'failed', 'No se pudo vincular'

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='whatsapp_link')
    # Changes on every pairing: work started under an older one writes nothing.
    grant = models.UUIDField(default=uuid.uuid4)
    state = models.CharField(max_length=10, choices=State.choices, default=State.PAIRING, db_index=True)
    reason = models.CharField(max_length=24, blank=True, default='')

    # 'whatsmeow' (the bridge holds the device by this row's id). Rows from before kept a Browserbase profile
    # (context_id) until the sweep deleted it; the session fields are unused since.
    provider = models.CharField(max_length=32)
    context_id = models.CharField(max_length=128, blank=True, default='')
    session_id = models.CharField(max_length=128, blank=True, default='')
    # Controls a browser signed in to the person's WhatsApp: sealed, never logged or shown.
    sealed_connect_url = models.TextField(blank=True, default='')
    session_expires_at = models.DateTimeField(null=True, blank=True)

    sealed_phone = models.TextField(blank=True, default='')
    phone_hint = models.CharField(max_length=4, blank=True, default='')  # last digits, for the screen
    phone_key = models.CharField(max_length=64, blank=True, default='')  # HMAC of the whole number linked
    sealed_code = models.TextField(blank=True, default='')
    code_at = models.DateTimeField(null=True, blank=True)

    # The version of the text the person accepted before linking (service.CONSENT_VERSION).
    consent_version = models.PositiveSmallIntegerField(default=0)
    linked_at = models.DateTimeField(null=True, blank=True)
    # When she said yes, in the conversation, to her groups being read too (service.set_groups); null: groups are
    # dropped by the bridge, as the text she accepted says. Asked again on every pairing.
    groups_at = models.DateTimeField(null=True, blank=True)
    # The last chat history WhatsApp handed the device (service._past): null when none came (linked before the
    # bridge took it, or WhatsApp sent none), so a search can say what it holds.
    history_at = models.DateTimeField(null=True, blank=True)
    last_sync_at = models.DateTimeField(null=True, blank=True)
    next_sync_at = models.DateTimeField(null=True, blank=True, db_index=True)
    lease_until = models.DateTimeField(null=True, blank=True)
    failures = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'WhatsAppLink {self.pk} {self.state}'


class WhatsAppNotice(models.Model):
    """An unread message the classifier found important. Only the chat's
    name, the list's one-line preview and a fixed kind: the chat is never opened to read it."""

    class Kind(models.TextChoices):
        PAYMENT = 'payment', 'Cobro o pago'
        ORDER = 'order', 'Pedido'
        DELIVERY = 'delivery', 'Entrega'
        APPOINTMENT = 'appointment', 'Cita'
        REPLY = 'reply', 'Te escribieron y esperan respuesta'
        URGENT = 'urgent', 'Urgente'

    link = models.ForeignKey(WhatsAppLink, on_delete=models.CASCADE, related_name='notices')
    source_key = models.CharField(max_length=64)  # an HMAC of chat + preview: dedupe without the text
    kind = models.CharField(max_length=12, choices=Kind.choices)
    sealed = models.TextField()  # {chat, preview, summary, time}
    dismissed = models.BooleanField(default=False)
    notified_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    # Follow-ups while it is still open (whatsapp_link.followups): how many were posted, the last, and when it was
    # found answered (or superseded by a newer message of the same chat). Never followed up again once resolved.
    told_at = models.DateTimeField(null=True, blank=True)  # posted in her conversation (chat.tell); else never followed up
    followups = models.PositiveSmallIntegerField(default=0)
    followed_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    # What makes a push worth sending (founder 2026-12-07: "do only what WhatsApp cannot"): whether the contact waits
    # for her answer (one reminder 3 hours later if still unanswered), when what the chat is about happens (a cita, a
    # delivery, a payment: one reminder before it), and when she read the chat on her phone (the bridge's read
    # receipt: "lo leíste y no respondiste").
    waits = models.BooleanField(default=False)
    business = models.BooleanField(default=False)  # the sealed mark, as a column: settled, never reminded of a wait
    due_at = models.DateTimeField(null=True, blank=True, db_index=True)
    due_all_day = models.BooleanField(default=False)  # the day is known, not the hour
    reminded_at = models.DateTimeField(null=True, blank=True)
    seen_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['link', 'source_key'], name='whatsapp_notice_once')]


class WhatsAppDraft(models.Model):
    """A message the person may send from their WhatsApp. Sent only when they
    tap Enviar on exactly this text; deleted when sent or after 24 hours."""

    class Status(models.TextChoices):
        DRAFT = 'draft', 'Borrador'
        SENDING = 'sending', 'Enviando'
        SENT = 'sent', 'Enviado'
        UNKNOWN = 'unknown', 'Resultado desconocido'
        FAILED = 'failed', 'No se envió'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    link = models.ForeignKey(WhatsAppLink, on_delete=models.CASCADE, related_name='drafts')
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    reason = models.CharField(max_length=24, blank=True, default='')
    sealed = models.TextField()  # {chat, phone, body}
    expires_at = models.DateTimeField(db_index=True)
    sending_at = models.DateTimeField(null=True, blank=True)  # the tap: a send silent past minutes is unknown
    created_at = models.DateTimeField(auto_now_add=True)
    # Sent by an errand she approved once (errands.py), never from a card: no tap can send it.
    errand = models.ForeignKey('WhatsAppErrand', null=True, blank=True, on_delete=models.CASCADE,
                               related_name='drafts')


class WhatsAppErrand(models.Model):
    """An errand she approved once, with a typed yes to code's question (errands.py): write to a few businesses
    and talk with them for her, up to `allowance` messages, then bring her the offers to confirm. Never books,
    pays or shares anything beyond what the question showed."""

    class Status(models.TextChoices):
        RUNNING = 'running', 'En curso'
        DONE = 'done', 'Terminado'

    link = models.ForeignKey(WhatsAppLink, on_delete=models.CASCADE, related_name='errands')
    grant = models.UUIDField()  # the pairing it was approved on: a later one never continues it
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.RUNNING, db_index=True)
    class Kind(models.TextChoices):
        QUOTE = 'quote', 'Cotizar'          # a few businesses, their prices
        CASE = 'case', 'Atención al cliente'  # one company's customer service, until it gives a result

    kind = models.CharField(max_length=8, choices=Kind.choices, default=Kind.QUOTE)
    reason = models.CharField(max_length=16, blank=True, default='')  # why it ended
    sealed = models.TextField()  # {goal, share, said, lang, targets: [{name, phone, jid, state, summary}]}
    allowance = models.PositiveSmallIntegerField(default=10)
    sent = models.PositiveSmallIntegerField(default=0)
    expires_at = models.DateTimeField(db_index=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class WhatsAppLinkRecord(models.Model):
    """Each WhatsApp number that was linked, by whom and until when: the trail for support and fraud cases.

    Kept after an unlink (that is its point), gone only with the person's account. The number is kept
    plain (founder, 2026-11-24): support and fraud work need to read and search it."""

    class EndedBy(models.TextChoices):
        CONFIO = 'confio', 'Desvinculado en Confío'
        PHONE = 'phone', 'Desvinculado desde el teléfono'
        ACCOUNT = 'account', 'Cuenta bloqueada o eliminada'
        NOTE = 'note', 'Desvinculado: no se pudo avisar al dueño del número'

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='whatsapp_link_records')
    phone = models.CharField(max_length=16, db_index=True)  # +digits, as WhatsApp signed in
    phone_key = models.CharField(max_length=64, db_index=True)
    phone_hint = models.CharField(max_length=4)
    consent_version = models.PositiveSmallIntegerField()
    linked_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)
    ended_by = models.CharField(max_length=10, choices=EndedBy.choices, blank=True, default='')

    class Meta:
        indexes = [models.Index(fields=['user', 'linked_at'], name='whatsapp_record_user_idx')]

    def __str__(self):
        return f'WhatsAppLinkRecord {self.pk} ••{self.phone_hint}'


class WhatsAppInbox(models.Model):
    """A message of a one-to-one chat or, once she asked for them (WhatsAppLink.groups_at), of a group, sealed:
    from someone to the person, or hers (from_me, written on her phone). A group's message also keeps who wrote it
    (sender) and whether it was said to her (to_me); it is never looked at (no notice, no push): only asked about.
    The chat's last CONTEXT_HOURS (48) are the context every look reads (service.sync). Messages are kept
    HISTORY_DAYS (30), so she can ask about them (service.history), never past that, and erased with the link.
    A message from someone waits for its look (looked_at null)."""

    link = models.ForeignKey(WhatsAppLink, on_delete=models.CASCADE, related_name='inbox')
    source_key = models.CharField(max_length=64)  # an HMAC of WhatsApp's message id: delivered twice, kept once
    chat_key = models.CharField(max_length=64, blank=True, default='', db_index=True)  # an HMAC of the chat
    from_me = models.BooleanField(default=False)
    is_group = models.BooleanField(default=False)
    looked_at = models.DateTimeField(null=True, blank=True)
    sealed = models.TextField()  # {chat, name, phone, text, at}; a group's: {chat, name, group, sender, to_me, text, at}
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['link', 'source_key'], name='whatsapp_inbox_once')]
        indexes = [models.Index(fields=['link', 'is_group', '-created_at'], name='whatsapp_inbox_group_idx')]
