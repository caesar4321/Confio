"""API keys of the agent API (docs/designs/futuros-agent-account.md §9).

A key lets a request in; it moves no money. It is shown again in the app's
Perfil, so the token is kept sealed (Fernet, a key of its own) next to an
HMAC used to check it. One live key per person; rotating revokes the old
one in the same transaction. Key operations and API calls are
recorded (traceability, §9), floods bounded (views._worth_recording).
Request rows and refusal events are purged after
AGENT_API_REQUEST_RETENTION_DAYS (never under 30 days); request rows that
name no key only 30 days, unless they claim a real key's prefix (tasks.py)."""
from django.conf import settings
from django.contrib.postgres.indexes import BrinIndex
from django.db import models
from django.db.models import Q


class AgentApiKey(models.Model):
    REVOKED_REASONS = [('rotated', 'Rotated'), ('revoked', 'Revoked by the owner'), ('admin', 'Revoked by ops'),
                       ('deleted', 'Account deleted')]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='agent_api_keys')
    # The public half of the token (cfa_<prefix>_<secret>): the lookup id.
    prefix = models.CharField(max_length=24, unique=True)
    secret_hmac = models.CharField(max_length=64)
    # Fernet token of the whole API key, so Perfil can show it again.
    # Emptied when the key is revoked: a dead key is never shown.
    sealed_token = models.TextField(blank=True, default='')
    replaces = models.OneToOneField('self', on_delete=models.PROTECT, null=True, blank=True,
                                    related_name='replaced_by')
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    last_used_ip = models.GenericIPAddressField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_reason = models.CharField(max_length=10, choices=REVOKED_REASONS, blank=True, default='')

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['user'], condition=Q(revoked_at__isnull=True),
                                    name='agent_api_one_live_key_per_user'),
        ]

    def __str__(self):
        return f'cfa_{self.prefix}_… ({"revoked" if self.revoked_at else "live"})'

    @property
    def hint(self) -> str:
        return f'cfa_{self.prefix}_…'


class AgentApiKeyEvent(models.Model):
    ACTIONS = [('issued', 'Issued'), ('revealed', 'Shown again'), ('rotated', 'Rotated'),
               ('revoked', 'Revoked'), ('refused', 'Refused')]

    # Null for a refusal of someone holding no live key.
    key = models.ForeignKey(AgentApiKey, on_delete=models.PROTECT, null=True, blank=True, related_name='events')
    # Covered by the (user, created_at) index: no index of its own.
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+', db_index=False)
    action = models.CharField(max_length=10, choices=ACTIONS)
    # A refusal: what was asked (create | reveal | rotate | revoke) and why (keys.MESSAGES code).
    operation = models.CharField(max_length=10, blank=True, default='')
    code = models.CharField(max_length=40, blank=True, default='')
    # The staff member who revoked a key from admin.
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                              related_name='+')
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=200, blank=True, default='')
    # As the client asserts them (X-Confio-* headers), not attested.
    platform = models.CharField(max_length=16, blank=True, default='')
    app_version = models.CharField(max_length=32, blank=True, default='')
    # The Confío Face check this operation spent ('' when none was asked).
    face_action_key = models.CharField(max_length=68, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=['user', 'created_at'], name='agent_api_event_user_idx'),
                   models.Index(fields=['action', 'created_at'], name='agent_api_event_action_idx'),
                   # The admin's fixed code filter.
                   models.Index(fields=['code', 'created_at'], name='agent_api_event_code_idx')]


class AgentApiRequest(models.Model):
    """One API call. key/user are null when the token named no key. Kept
    AGENT_API_REQUEST_RETENTION_DAYS, at least 30; rows naming no key only 30
    days unless they claim a real key's prefix (agent_api.tasks.purge_requests)."""
    # Covered by the (key, created_at) and (user, created_at) indexes.
    key = models.ForeignKey(AgentApiKey, on_delete=models.PROTECT, null=True, blank=True, related_name='requests',
                            db_index=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, db_index=False,
                             related_name='+')
    request_id = models.CharField(max_length=40, unique=True)
    # The prefix the token named (cfa_<prefix>_…), whether or not its secret
    # matched: a guess at someone's key is findable without being put on them.
    claimed_prefix = models.CharField(max_length=24, blank=True, default='', db_index=True)
    method = models.CharField(max_length=8)
    path = models.CharField(max_length=200)
    query = models.CharField(max_length=500, blank=True, default='')
    status_code = models.PositiveSmallIntegerField()
    error_code = models.CharField(max_length=40, blank=True, default='')
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=200, blank=True, default='')
    duration_ms = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=['key', 'created_at'], name='agent_api_req_key_idx'),
            models.Index(fields=['user', 'created_at'], name='agent_api_req_user_idx'),
            # The admin's fixed status and error filters.
            models.Index(fields=['status_code', 'created_at'], name='agent_api_req_status_idx'),
            models.Index(fields=['error_code', 'created_at'], name='agent_api_req_error_idx'),
            # The retention purge (append-only, time-ordered rows).
            BrinIndex(fields=['created_at'], name='agent_api_req_created_brin'),
        ]
