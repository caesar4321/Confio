"""Her Confío IA mailbox, for builds with the mailbox screen. Personal account only; the account comes from the JWT.
Operation names in the app hold "AssistantMail", so the request logs redact them (assistant/gmail/schema.py)."""
import logging

import graphene
from graphql import GraphQLError
from django.db.models import Q
from django.utils import timezone
from graphql_jwt.decorators import login_required

from inbox.schema import get_context_models

from . import addresses, conf, crypto, ingest, mime, store
from .models import Mail

logger = logging.getLogger(__name__)

PAGE = 30
MAX_PAGE = 100


class AgentMailAttachmentType(graphene.ObjectType):
    index = graphene.Int(required=True)
    name = graphene.String(required=True)
    size = graphene.Int(required=True)
    mime_type = graphene.String(required=True)


class AgentMailType(graphene.ObjectType):
    id = graphene.ID(required=True)
    sender = graphene.String(required=True, description="As text.Mail.sender: the real address always shows")
    subject = graphene.String(required=True)
    preview = graphene.String(required=True)
    received_at = graphene.DateTime(required=True)
    read = graphene.Boolean(required=True)
    size = graphene.Int(required=True)
    attachments = graphene.List(graphene.NonNull(AgentMailAttachmentType), required=True)
    body = graphene.String(description='Plain text; only on agentMail(id)')
    verified_domain = graphene.String(description="The sender's domain when a DKIM signature that Amazon checked covers it")
    task_site = graphene.String(description='The site of the agent task this mail is about, if any')
    code_used = graphene.Boolean(required=True, description='The agent typed this mail\'s code in that site')
    sent = graphene.Boolean(description='Confío IA sent this from her address, in a tarea she approved')
    recipient = graphene.String(description='Who a sent mail went to')
    to_address = graphene.String(description='Which address of hers it was sent to (this one, or one that forwards here); '
                                            'null when unknown')


class AgentMailboxType(graphene.ObjectType):
    available = graphene.Boolean(required=True)
    business = graphene.Boolean(description='A business account is active: the mailbox is in her personal account')
    address = graphene.String()
    used_bytes = graphene.Float(required=True)
    quota_bytes = graphene.Float(required=True)
    total = graphene.Int(required=True, description='Mails in the list asked for (all, unread or tasks)')
    unread = graphene.Int(required=True)
    all_total = graphene.Int(required=True, description='Every mail in the mailbox, whatever list was asked for')
    mails = graphene.List(graphene.NonNull(AgentMailType), required=True)
    needs_address = graphene.Boolean(description='No mailbox yet: she picks her address once, in this build')
    domain = graphene.String(description='What follows the @ (ia.confio.lat)')
    suggestions = graphene.List(graphene.NonNull(graphene.String), description='Free names from her own name')


class AgentMailboxAddressType(graphene.ObjectType):
    ok = graphene.Boolean(required=True)
    address = graphene.String(description='The whole address as it would be (accents off, lower case)')
    reason = graphene.String(description='Why not, in Spanish, for her')


class ClaimAgentMailbox(graphene.Mutation):
    """Her address, picked once: it never changes after this."""

    class Arguments:
        local_part = graphene.String(required=True)

    ok = graphene.Boolean(required=True)
    address = graphene.String()
    reason = graphene.String()

    @login_required
    def mutate(self, info, local_part):
        user = _personal(info)
        if user is None:
            return ClaimAgentMailbox(ok=False, reason='Tu correo de Confío IA está en tu cuenta personal.')
        box, why = addresses.claim(user, local_part)
        if box is None:
            return ClaimAgentMailbox(ok=False, reason=why)
        return ClaimAgentMailbox(ok=True, address=addresses.address(box))


class AgentMailFileLink(graphene.Mutation):
    """A two-minute link to one file of one of her mails (agent_mail/views.py): opened by the phone's browser, so a
    big file never passes through the app's memory."""

    class Arguments:
        mail_id = graphene.ID(required=True)
        index = graphene.Int(required=True)

    url = graphene.String()

    @login_required
    def mutate(self, info, mail_id, index):
        from django.urls import reverse

        from . import views
        user = _personal(info)
        row = _mine(user, mail_id) if user is not None else None
        data = crypto.unseal(row.sealed) if row is not None else {}
        files = (data or {}).get('attachments') or []
        if row is not None and len(files) >= 20 and not any(item.get('index') == int(index) for item in files):
            try:   # past the twenty the index keeps
                files = mime.attachments(store.read(row.key, int(conf.get('AGENT_MAIL_MAX_MAIL_BYTES'))))
            except Exception as exc:  # noqa: BLE001 - by type only
                logger.warning('Agent mail file not listed: %s', type(exc).__name__)
        if row is None or not any(item.get('index') == int(index) for item in files):
            return AgentMailFileLink(url=None)
        path = reverse('agent-mail-file', args=[views.link_token(row, int(index))])
        return AgentMailFileLink(url=info.context.build_absolute_uri(path))


def _personal(info):
    user, account, _business, jwt_context = get_context_models(info)
    if account is None or (jwt_context or {}).get('account_type') != 'personal':
        return None
    return user


def verified_domain(sender, dkim) -> str | None:
    """The From domain when one of the DKIM-passed domains is it or its parent (DMARC-style alignment), else None."""
    address = mime.shown_address(sender)
    domain = address.rpartition('@')[2].strip('.')
    if not domain or '@' not in address:
        return None
    for signed in dkim or []:
        signed = str(signed).lower().strip('.')
        if signed and (domain == signed or domain.endswith('.' + signed)) and '.' in signed:
            return domain
    return None


def _item(row, body=None, files=None):
    """`files`: all of its files; the index keeps the first twenty, for the list."""
    data = crypto.unseal(row.sealed)
    task = row.task if row.task_id else None
    return AgentMailType(
        id=str(row.pk), sender=data.get('from') or '', subject=data.get('subject') or '',
        preview=data.get('preview') or '', received_at=row.received_at, read=row.read_at is not None, size=row.size,
        attachments=[AgentMailAttachmentType(index=item['index'], name=item['name'], size=item['size'],
                                             mime_type=item.get('type') or 'application/octet-stream')
                     for item in (data.get('attachments') or [] if files is None else files)],
        body=body, verified_domain=verified_domain(data.get('from'), data.get('dkim')),
        task_site=(str(task.site or '').removeprefix('www.') or None) if task is not None else None,
        code_used=row.code_used_at is not None, sent=row.sent, recipient=(data.get('to') or None) if row.sent else None,
        to_address=(data.get('to_address') or None) if not row.sent else None)


def _mine(user, mail_id):
    box = addresses.usable(user)
    if box is None:
        return None
    try:
        return Mail.objects.select_related('task').filter(mailbox=box, pk=int(mail_id)).first()
    except (TypeError, ValueError):
        return None


class Query(graphene.ObjectType):
    agent_mailbox = graphene.Field(AgentMailboxType, offset=graphene.Int(), limit=graphene.Int(),
                                   only=graphene.String(description="'unread', 'tasks' or 'sent'; anything else is all"),
                                   after=graphene.ID(description='The last mail she has: the page after it'),
                                   after_at=graphene.DateTime(description="That mail's receivedAt: the page still "
                                                                          'follows it if it was deleted meanwhile'))
    agent_mail = graphene.Field(AgentMailType, id=graphene.ID(required=True))
    agent_mailbox_address = graphene.Field(AgentMailboxAddressType, local_part=graphene.String(required=True),
                                           description='May she pick this name? Checked again when she claims it')

    @login_required
    def resolve_agent_mailbox(self, info, offset=0, limit=PAGE, only=None, after=None, after_at=None):
        empty = AgentMailboxType(available=False, used_bytes=0, quota_bytes=0, total=0, unread=0, all_total=0, mails=[])
        user = _personal(info)
        if user is None:
            _u, _a, _b, jwt_context = get_context_models(info)
            empty.business = (jwt_context or {}).get('account_type') == 'business'
            return empty
        if not conf.configured():
            return empty
        meta = getattr(info.context, 'META', {})
        box = addresses.usable(user)
        if box is None:
            if conf.capable(meta) and addresses.can_claim(user):
                # Nothing is made until she picks her address (ClaimAgentMailbox).
                empty.needs_address, empty.domain = True, conf.domain()
                empty.suggestions = addresses.suggestions(user)
            return empty
        if conf.capable(meta):
            addresses.mark_shown(box)
        offset = max(int(offset or 0), 0)
        limit = max(1, min(int(limit or PAGE), MAX_PAGE))
        everything = Mail.objects.filter(mailbox=box)
        rows = everything
        if only == 'unread':
            rows = rows.filter(read_at__isnull=True)
        elif only == 'tasks':
            rows = rows.filter(task__isnull=False)
        elif only == 'sent':
            rows = rows.filter(sent=True)
        total = rows.count()
        rows = rows.select_related('task').order_by('-received_at', '-pk')
        # The next page after the last one she has (a mail read or deleted meanwhile shifts no offset): her own
        # mail only; one that is gone starts from the top again.
        last = None
        if after and str(after).isdigit():
            last = Mail.objects.filter(mailbox=box, pk=int(after)).values('received_at', 'pk').first()
            if last is None and after_at is not None:
                # Deleted on another phone meanwhile: where it stood still says where the next page starts (only
                # an ordering of her own mail, nothing it could reveal).
                last = {'received_at': after_at, 'pk': int(after)}
        if last is not None:
            rows = rows.filter(Q(received_at__lt=last['received_at'])
                               | Q(received_at=last['received_at'], pk__lt=last['pk']))
            offset = 0
        return AgentMailboxType(available=True, address=addresses.address(box), used_bytes=box.used_bytes,
                                quota_bytes=int(conf.get('AGENT_MAIL_QUOTA_BYTES')), total=total,
                                unread=everything.filter(read_at__isnull=True).count(),
                                all_total=everything.count(),
                                mails=[_item(row) for row in rows[offset:offset + limit]])

    @login_required
    def resolve_agent_mailbox_address(self, info, local_part):
        user = _personal(info)
        if user is None or not addresses.can_claim(user):
            return AgentMailboxAddressType(ok=False, reason='Ya no puedes elegir una dirección aquí.')
        local = addresses.normal(local_part)
        why = addresses.problem(local)
        return AgentMailboxAddressType(ok=not why, address=f'{local}@{conf.domain()}' if local else None,
                                       reason=why or None)

    @login_required
    def resolve_agent_mail(self, info, id):
        user = _personal(info)
        row = _mine(user, id) if user is not None else None
        if row is None:
            return None
        try:
            raw = store.read(row.key, int(conf.get('AGENT_MAIL_MAX_MAIL_BYTES')))
            body, missing = mime.shown_body(raw)
            files = mime.attachments(raw)
            if missing:
                body = f'{body}\n\n[Este correo es muy largo: aquí no se ve completo.]'
        except Exception as exc:  # noqa: BLE001 - by type only
            # Storage failing is not the mail being gone: an error, so the app offers to try again.
            logger.warning('Agent mail not opened: %s', type(exc).__name__)
            raise GraphQLError('No pude abrir este correo ahora.') from None
        if row.read_at is None:
            Mail.objects.filter(pk=row.pk, read_at__isnull=True).update(read_at=timezone.now())
            row.read_at = timezone.now()
        return _item(row, body=body, files=files)


class DeleteAgentMail(graphene.Mutation):
    """Some of her mails (ids), or all of them (all: true)."""

    class Arguments:
        ids = graphene.List(graphene.NonNull(graphene.ID))
        all = graphene.Boolean()

    deleted = graphene.Int(required=True)

    @login_required
    def mutate(self, info, ids=None, all=False):
        user = _personal(info)
        box = addresses.usable(user) if user is not None else None
        if box is None or (not all and not ids):
            return DeleteAgentMail(deleted=0)
        wanted = None
        if not all:
            wanted = [int(value) for value in ids[:MAX_PAGE] if str(value).isdigit()]
        return DeleteAgentMail(deleted=ingest.delete(box, wanted))


class Mutation(graphene.ObjectType):
    claim_agent_mailbox = ClaimAgentMailbox.Field()
    delete_agent_mail = DeleteAgentMail.Field()
    agent_mail_file_link = AgentMailFileLink.Field()
