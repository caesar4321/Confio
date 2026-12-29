"""Confio Assistant: the customer assistant that answers in the support thread.

Conversation text lives in inbox.SupportMessage (one history for typed text,
voice notes, realtime transcripts and staff replies). This app only keeps what
the assistant itself needs: per-user preferences, the AI/human mode of a
thread, and a metered record of every model turn.
"""
import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone

from users.models import SoftDeleteModel


class Mascot(models.TextChoices):
    CONFI = 'CONFI', 'Confi'
    LLAMA = 'LLAMA', 'Llama'
    CAPYBARA = 'CAPYBARA', 'Capibara'
    CAT = 'CAT', 'Gato'
    DOG = 'DOG', 'Perro'
    CUSTOM = 'CUSTOM', 'Personaje creado por el usuario'


class AssistantProfile(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='assistant_profile')
    mascot = models.CharField(max_length=16, choices=Mascot.choices, default=Mascot.CONFI)
    # What the user calls their pet; the assistant still introduces itself as Confio Assistant.
    mascot_name = models.CharField(max_length=24, blank=True, default='')
    mascot_color = models.CharField(max_length=7, blank=True, default='')
    bubble_hidden = models.BooleanField(default=False)
    # Bubble position, remembered per user: 'right' or 'left' edge, and how
    # far up the screen (0 = bottom, 1 = top).
    bubble_side = models.CharField(max_length=5, default='right')
    bubble_height = models.FloatField(default=0.0)
    wake_word_enabled = models.BooleanField(default=False)
    # The pet the user created, when mascot == CUSTOM.
    custom_pet = models.ForeignKey('assistant.CustomPet', on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'{self.user_id}: {self.mascot}'


class AssistantThreadState(models.Model):
    """Who answers a support thread. Since 2026-11-22 the assistant always does
    (CONFIO_ASSISTANT_HUMAN_MODE_HOURS = 0) and nothing writes a new handoff.

    With hours set, human mode is never permanent: it lapses on its own once the team has been
    quiet for CONFIO_ASSISTANT_HUMAN_MODE_HOURS, so a user is never left waiting on a
    flag nobody clears.
    """
    conversation = models.OneToOneField(
        'inbox.SupportConversation', on_delete=models.CASCADE, related_name='assistant_state',
    )
    handoff_at = models.DateTimeField(null=True, blank=True)
    handoff_reason = models.CharField(max_length=280, blank=True, default='')
    returned_to_ai_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)


class TurnModality(models.TextChoices):
    TEXT = 'TEXT', 'Text'
    VOICE_NOTE = 'VOICE_NOTE', 'Voice note'
    REALTIME = 'REALTIME', 'Realtime voice'


class AssistantTurn(models.Model):
    """One metered assistant reply: model, tokens, cost, tools and actions."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='assistant_turns')
    conversation = models.ForeignKey(
        'inbox.SupportConversation', on_delete=models.CASCADE, related_name='assistant_turns',
    )
    user_message = models.ForeignKey(
        'inbox.SupportMessage', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    reply_message = models.ForeignKey(
        'inbox.SupportMessage', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    modality = models.CharField(max_length=16, choices=TurnModality.choices, default=TurnModality.TEXT)
    screen = models.CharField(max_length=64, blank=True, default='')
    models_used = models.JSONField(default=list, blank=True)
    input_tokens = models.PositiveIntegerField(default=0)
    cached_input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    audio_seconds = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    cost_usd = models.DecimalField(max_digits=10, decimal_places=6, default=0)
    # The part of cost_usd billed by Google (Gemini, on the Cloud credit); the rest is OpenAI. 0 before 2026-11-26.
    # db_default: rows written by code that predates the column (mid-deploy) still save.
    google_cost_usd = models.DecimalField(max_digits=10, decimal_places=6, default=0, db_default=0)
    tools = models.JSONField(default=list, blank=True)
    actions = models.JSONField(default=list, blank=True)
    latency_ms = models.PositiveIntegerField(default=0)
    error = models.CharField(max_length=280, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=['user', '-created_at'], name='assistant_turn_user_idx'),
            models.Index(fields=['-created_at'], name='assistant_turn_created_idx'),
        ]


class SubscriptionStatus(models.TextChoices):
    ACTIVE = 'ACTIVE', 'Active'
    GRACE = 'GRACE', 'Grace period (billing retry, still entitled)'
    ON_HOLD = 'ON_HOLD', 'On hold (payment failed, not entitled)'
    PENDING = 'PENDING', 'Pending payment'
    EXPIRED = 'EXPIRED', 'Expired'
    REVOKED = 'REVOKED', 'Refunded / revoked'


ENTITLED_STATUSES = (SubscriptionStatus.ACTIVE, SubscriptionStatus.GRACE)


class AssistantSubscription(models.Model):
    """One Assistant+ subscription. Store purchases were dropped on
    2026-10-07 (none was ever sold); Confío now grants and bills these rows
    itself. The store-shaped fields (platform, store_key, product_id,
    latest_transaction_id, acknowledged, last_signed_ms, superseded_by) are
    kept for that internal billing to reuse or replace when it is designed.
    """
    PLATFORMS = [('ios', 'App Store'), ('android', 'Google Play')]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='assistant_subscriptions')
    platform = models.CharField(max_length=8, choices=PLATFORMS)
    store_key = models.CharField(max_length=512)
    product_id = models.CharField(max_length=128)
    status = models.CharField(max_length=10, choices=SubscriptionStatus.choices)
    expires_at = models.DateTimeField(null=True, blank=True)
    # Entitlement continues to this time while the store retries payment.
    grace_until = models.DateTimeField(null=True, blank=True)
    auto_renew = models.BooleanField(default=True)
    environment = models.CharField(max_length=16, blank=True, default='')
    latest_transaction_id = models.CharField(max_length=128, blank=True, default='')
    acknowledged = models.BooleanField(default=False)
    # Store signedDate (ms) of the last applied transaction: older payloads
    # (a replayed purchase, a late notification) must never undo newer state.
    last_signed_ms = models.BigIntegerField(null=True, blank=True)
    superseded_by = models.CharField(max_length=512, blank=True, default='')
    last_payload = models.JSONField(default=dict, blank=True)
    verified_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['platform', 'store_key'], name='assistant_sub_store_key_uniq'),
        ]
        indexes = [models.Index(fields=['user', 'status'], name='assistant_sub_user_idx')]

    def is_entitled(self, now=None):
        now = now or timezone.now()
        if self.superseded_by or self.status not in ENTITLED_STATUSES:
            return False
        until = max(t for t in (self.expires_at, self.grace_until) if t) if (self.expires_at or self.grace_until) else None
        return until is not None and until > now


class VoiceSession(models.Model):
    """One realtime voice call (Assistant+). Duration is measured by the server
    (started_at → last_seen_at), never taken from the client."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='assistant_voice_sessions')
    conversation = models.ForeignKey('inbox.SupportConversation', on_delete=models.CASCADE, related_name='+')
    # The JWT account the call was started from; every tool call must match.
    account_id = models.BigIntegerField(null=True, blank=True)
    business_id = models.BigIntegerField(null=True, blank=True)
    # OpenAI call id (from the SDP answer's Location), so the server can hang up.
    call_id = models.CharField(max_length=128, blank=True, default='')
    # True once OpenAI confirmed the hangup (or the call never connected);
    # the sweeper retries ended calls until then.
    remote_ended = models.BooleanField(default=False)
    model = models.CharField(max_length=64)
    screen = models.CharField(max_length=64, blank=True, default='')
    tz_name = models.CharField(max_length=64, blank=True, default='')
    started_at = models.DateTimeField(default=timezone.now)
    last_seen_at = models.DateTimeField(default=timezone.now)
    ended_at = models.DateTimeField(null=True, blank=True)
    # Usage the client relays from response.done events (for cost reporting
    # only; minutes are enforced from server timestamps).
    usage = models.JSONField(default=dict, blank=True)
    cost_usd = models.DecimalField(max_digits=10, decimal_places=6, default=0)
    tools = models.JSONField(default=list, blank=True)

    class Meta:
        indexes = [models.Index(fields=['user', '-started_at'], name='assistant_voice_user_idx')]

    @property
    def seconds(self):
        end = self.ended_at or self.last_seen_at
        return max((end - self.started_at).total_seconds(), 0)


class CustomPet(models.Model):
    """A pet the user created from an idea or a photo of their own pet.

    Private to the user (never shown to anyone else). The image lives in the
    private bucket and is served through short-lived signed URLs.
    """
    SOURCES = [('idea', 'Idea'), ('photo', 'Photo')]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='assistant_pets')
    source = models.CharField(max_length=8, choices=SOURCES)
    idea = models.CharField(max_length=300, blank=True, default='')
    image_key = models.CharField(max_length=512)
    model = models.CharField(max_length=64)
    cost_usd = models.DecimalField(max_digits=10, decimal_places=6, default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    # Why a creation was refused (pets.PetRejected.reason), e.g. 'person' or
    # 'no_animal'; empty for pets that were made.
    rejected_reason = models.CharField(max_length=32, blank=True, default='')

    class Meta:
        indexes = [models.Index(fields=['user', '-created_at'], name='assistant_pet_user_idx')]


class ProbeAnswer(models.Model):
    """One tap answer to a server-defined question the bubble asked once
    ("¿Para qué te gustaría usar Confío?"). Evidence for product decisions;
    never shown to other users."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='assistant_probe_answers')
    probe_id = models.CharField(max_length=64)
    answer = models.CharField(max_length=32)
    # Snapshot at answer time, so later analysis needs no joins or guessing.
    phone_country = models.CharField(max_length=2, blank=True, default='')
    funded = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'probe_id'], name='assistant_probe_once_per_user')]
        indexes = [models.Index(fields=['probe_id', 'answer'], name='assistant_probe_answer_idx')]

    def __str__(self):
        return f'{self.probe_id}: {self.answer}'


class AssistantGuideStep(models.Model):
    """What the first-steps guide offered one person, and how it went."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='assistant_guide_steps')
    step = models.CharField(max_length=32)
    shown_count = models.PositiveSmallIntegerField(default=0)
    shown_at = models.DateTimeField(null=True, blank=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    dismissed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'step'], name='assistant_guide_step_once_per_user')]

    def __str__(self):
        return f'{self.user_id}: {self.step}'


class AssistantGuideEvent(models.Model):
    """One thing that happened in the first-steps guide: the funnel's raw data.
    Which step comes next is never read from here, only from real records."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='assistant_guide_events')
    step = models.CharField(max_length=32)
    stage = models.CharField(max_length=32)
    event = models.CharField(max_length=24)
    # Which option or button, for steps with several: 'perps:asset_confirm'.
    detail = models.CharField(max_length=40, blank=True, default='')
    country = models.CharField(max_length=2, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        indexes = [models.Index(fields=['step', 'event', 'created_at'], name='assistant_guide_event_idx')]

    def __str__(self):
        return f'{self.user_id}: {self.step} {self.event}'


class AssistantMemory(models.Model):
    """What Confío IA keeps for one person in one account context (assistant/memory.py).

    Never text a model wrote, and never a message's text: the summary is ids
    of the person's own messages, resolved when read."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='assistant_memories')
    # Exactly one, as inbox.SupportConversation is keyed.
    account = models.ForeignKey('users.Account', on_delete=models.CASCADE, null=True, blank=True, related_name='+')
    business = models.ForeignKey('users.Business', on_delete=models.CASCADE, null=True, blank=True, related_name='+')
    # Null: never chose (CONFIO_ASSISTANT_MEMORY_DEFAULT_ON, CONFIO_ASSISTANT_SUMMARY_DEFAULT_ON).
    facts_enabled = models.BooleanField(null=True, blank=True)
    recall_enabled = models.BooleanField(null=True, blank=True)
    # Messages up to this id are never shown to the model again nor summarized.
    forget_before_id = models.BigIntegerField(default=0)
    summary_through_id = models.BigIntegerField(null=True, blank=True)
    # The last message seen with the summary on: what was said while off is never summarized.
    summary_seen_id = models.BigIntegerField(null=True, blank=True)
    summary_ids = models.JSONField(default=list, blank=True)
    excluded_ids = models.JSONField(default=list, blank=True)
    version = models.PositiveIntegerField(default=0)
    # The summary job's spend, kept out of AssistantTurn so it never uses up daily turns.
    summary_runs = models.PositiveIntegerField(default=0)
    summary_input_tokens = models.PositiveBigIntegerField(default=0)
    summary_output_tokens = models.PositiveBigIntegerField(default=0)
    summary_cost_usd = models.DecimalField(max_digits=12, decimal_places=6, default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(models.Q(account__isnull=False, business__isnull=True)
                           | models.Q(account__isnull=True, business__isnull=False)),
                name='assistant_memory_one_context'),
            models.UniqueConstraint(fields=['user', 'account'], condition=models.Q(business__isnull=True),
                                    name='assistant_memory_account_uniq'),
            models.UniqueConstraint(fields=['user', 'business'], condition=models.Q(account__isnull=True),
                                    name='assistant_memory_business_uniq'),
        ]

    def __str__(self):
        return f'{self.user_id}: memory {self.pk}'


class AssistantMemoryFact(SoftDeleteModel):
    """One preference from a closed list (assistant/memory_rules.py). Forgetting
    blanks it and keeps the soft-deleted row: when, never what."""
    memory = models.ForeignKey(AssistantMemory, on_delete=models.CASCADE, related_name='facts')
    kind = models.CharField(max_length=24, blank=True, default='')
    value = models.CharField(max_length=24, blank=True, default='')
    # The message that asked. Deleting that message deletes the preference.
    source_message = models.ForeignKey(
        'inbox.SupportMessage', on_delete=models.CASCADE, null=True, blank=True, related_name='+')

    def __str__(self):
        return f'memory fact {self.pk}'


class AssistantNeed(models.Model):
    """What a user's message asked for, tagged nightly (assistant/needs.py).
    Product evidence only: a short redacted paraphrase, never the message."""
    message = models.OneToOneField('inbox.SupportMessage', on_delete=models.CASCADE, related_name='assistant_need')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='assistant_needs')
    category = models.CharField(max_length=32)
    met_by_confio = models.BooleanField()
    paraphrase = models.CharField(max_length=120, blank=True, default='')
    phone_country = models.CharField(max_length=2, blank=True, default='')
    funded = models.BooleanField(default=False)
    message_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=['category', '-message_at'], name='assistant_need_cat_idx')]

    def __str__(self):
        return f'{self.category} ({self.phone_country})'


# Gmail pilot (assistant/gmail/): off unless configured.
class PhoneCalendarUse(models.Model):
    """She connected her phone's calendar: a yes, nothing else (no calendar, title or event; Privacy §8). Reinstalling
    or a new phone wipes the choice kept on the phone without a word (founder 2026-12-11); this row lets the app offer
    it back. Deleted by «Desconectar y borrar» and when the account is deleted (on_owner_saved)."""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                related_name='phone_calendar_use')
    updated_at = models.DateTimeField(auto_now=True)


from .gmail.models import GmailConnection, GmailOAuthState, MailCase, MailDraft, MailNeed  # noqa: E402,F401
from .connections_models import AssistantConnectionRequest  # noqa: E402,F401


class FioWork(models.Model):
    """One verified operation. Never copy a message, query, amount or counterparty."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    account = models.ForeignKey('users.Account', on_delete=models.CASCADE)
    message = models.OneToOneField('inbox.SupportMessage', null=True, on_delete=models.CASCADE)
    kind = models.CharField(max_length=24)
    dedupe = models.CharField(max_length=80)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['account', 'dedupe'], name='fio_one_work')]
        indexes = [models.Index(fields=['user', 'created_at'], name='fio_work_owner_time')]


class FioShare(models.Model):
    """Anonymous campaign handle, not an access token. No public endpoint returns work."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    work = models.ForeignKey(FioWork, null=True, on_delete=models.CASCADE)
    token = models.CharField(max_length=32, unique=True)
    kind = models.CharField(max_length=24)
    created_at = models.DateTimeField(auto_now_add=True)
    tapped_at = models.DateTimeField(null=True)


class FioEntry(models.Model):
    """First exposure and bounded attempts. Never store the shared material."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    day = models.DateField()
    kind = models.CharField(max_length=16)
    slot = models.PositiveBigIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['day', 'kind', 'slot'], name='fio_day_slot'),
            models.UniqueConstraint(fields=['day', 'user'], condition=models.Q(kind='audio'), name='fio_audio_once'),
            models.UniqueConstraint(fields=['user'], condition=models.Q(kind__in=['new','returning']), name='fio_first_seen'),
        ]


class FioPriceWatch(models.Model):
    # No URLs, search terms or product descriptions copied from the private chat.
    account = models.ForeignKey('users.Account', on_delete=models.CASCADE)
    source = models.ForeignKey('inbox.SupportMessage', on_delete=models.CASCADE)
    position = models.PositiveSmallIntegerField()
    product = models.CharField(max_length=64)
    pt = models.BooleanField(default=False)
    next_check = models.DateTimeField(db_index=True)
    expires = models.DateTimeField()
    best = models.DecimalField(max_digits=20, decimal_places=4)
    last_price = models.CharField(max_length=40, blank=True)
    checked = models.DateTimeField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['account', 'product'], name='fio_watch_product')]


class FioPreferences(models.Model):
    account = models.OneToOneField('users.Account', on_delete=models.CASCADE)
    terse = models.BooleanField(default=False)
    transfers = models.BooleanField(default=False)
    rates = models.BooleanField(default=False)
    pnl = models.BooleanField(default=False)
    hour = models.PositiveSmallIntegerField(default=9)
    zone = models.CharField(max_length=64, default='America/La_Paz')
    pt = models.BooleanField(default=False)
    transfers_since = models.DateTimeField(null=True)
    last_digest = models.DateField(null=True)


class FioProject(models.Model):
    account = models.ForeignKey('users.Account', on_delete=models.CASCADE)
    kind = models.CharField(max_length=16)
    title = models.CharField(max_length=80)
    currency = models.CharField(max_length=3, blank=True)
    entries = models.JSONField(default=list)
    nonce = models.UUIDField(unique=True)
    remind_on = models.DateField(null=True)
    updated_at = models.DateTimeField(auto_now=True)
