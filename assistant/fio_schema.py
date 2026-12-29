"""Isolated mobile requests. No public mutation accepts a claim of task success."""
from datetime import timedelta
import uuid

import graphene
from django.db import transaction
from django.utils import timezone
from graphql import GraphQLError
from graphql_jwt.decorators import login_required

from . import conf, fio_work as work
from .models import FioWork, FioShare


def personal(info):
    from inbox.schema import get_context_models
    user, account, business, context = get_context_models(info)
    if (not account or business or context.get('is_employee') or account.account_type != 'personal'
            or account.user_id != user.pk or not conf.get('CONFIO_ASSISTANT_ENABLED')):
        raise GraphQLError('Personal assistant unavailable')
    return user, account


class Item(graphene.ObjectType):
    id = graphene.ID(required=True)
    message_id = graphene.ID()
    kind = graphene.String(required=True)
    created_at = graphene.DateTime(required=True)


class Total(graphene.ObjectType):
    kind = graphene.String(required=True)
    count = graphene.Int(required=True)


class FioJob(graphene.ObjectType):
    key = graphene.String(required=True)
    source = graphene.String(required=True)
    state = graphene.String(required=True)
    updated_at = graphene.DateTime(required=True)
    message_id = graphene.ID()
    site = graphene.String()
    step = graphene.String()
    sent = graphene.Int()
    deadline = graphene.DateTime()
    later = graphene.Boolean()


def pause_key(user, account, job):
    return f'fio-desk:{user.pk}:{account.pk}:{job.key}:{job.updated_at.timestamp()}'


def live_jobs(user, account):
    from django.core.cache import cache
    from django.db.models import F, Q
    from agent_tasks.models import AgentTask
    from whatsapp_link import errands as wa
    from whatsapp_link.models import WhatsAppErrand, WhatsAppLink
    from agent_mail import errands as mail
    from agent_mail.models import MailErrand
    from payment_accounts.models import PaymentIntent
    from inbox.models import SupportMessage
    now = timezone.now()
    jobs, anchors, allowed = [], {}, {}
    def add(source, pk, state, when, prefix='', **details):
        key = f'{source}-{pk}'
        jobs.append(FioJob(key=key, source=source, state=state, updated_at=when, **details))
        if prefix:
            anchors[key] = prefix

    active = dict(status='running', expires_at__gt=now)
    for source, reader, rows in (
        ('whatsapp', wa, WhatsAppErrand.objects.filter(link__user=user, link__state='linked',
            grant=F('link__grant'), **active).exclude(link__reason='unlinking')),
        ('mail', mail, MailErrand.objects.filter(mailbox__user=user, mailbox__status='active', **active)),
    ):
        for row in rows.order_by('-updated_at')[:20]:
            targets = reader._fields(row).get('targets') or []
            waiting = [t for t in targets if t.get('state') == reader.OWNER and
                       (source == 'whatsapp' or t.get('asked'))]
            if waiting:
                allowed[f'{source}-{row.pk}'] = [
                    f'whatsapp-errand:{row.pk}:ask:{t["phone"]}:' if source == 'whatsapp'
                    else mail._ask_tag(row.pk, t['party'], t.get('ask')) for t in waiting]
            tag = 'whatsapp-errand' if source == 'whatsapp' else 'agent-mail-errand'
            add(source, row.pk, 'review' if waiting else 'running', row.updated_at,
                f'{tag}:{row.pk}:ask:' if waiting else '', sent=row.sent if source=='whatsapp' else row.sent_count,
                deadline=row.expires_at, step=getattr(row, 'kind', 'mail'))
    link = WhatsAppLink.objects.filter(user=user, state__in=('gone','failed')).first()
    if link:
        add('whatsapp', link.pk, 'stopped', link.updated_at, step='reconnect')
    tasks = AgentTask.objects.filter(user=user, account=account).filter(
        Q(state__in=AgentTask.ACTIVE) | Q(state='stopped', updated_at__gt=now-timedelta(days=2))
    ).exclude(state='needs_person', wait_until__lte=now).order_by('-updated_at')
    for task in tasks[:20]:
        add(task.kind or 'buy', task.pk, {'needs_person':'review','stopped':'stopped'}.get(task.state,'running'),
            task.updated_at, f'agent_task:{task.internal_id}:', site=task.site,
            step=task.reason if task.state=='stopped' and task.reason in ('captcha','timed_out','not_found','request_unclear') else task.state,
            deadline=task.wait_until if task.state=='needs_person' else None)
    messages = SupportMessage.objects.filter(conversation__user=user, conversation__account=account,
        conversation__business__isnull=True).filter(
            Q(sender_type='AGENT', metadata__ai=True) |
            Q(sender_type='SYSTEM', metadata__system_note=True, metadata__notice__startswith='agent_task:'))
    if anchors:
        match = Q()
        for prefix in anchors.values():
            match |= Q(metadata__notice__startswith=prefix)
        # Read only the notice key. Never copy message contents or third-party identifiers into the board.
        latest = {}
        for mid, tag in messages.filter(match).order_by('-pk').values_list('pk','metadata__notice')[:200]:
            for key, prefix in anchors.items():
                valid = allowed.get(key)
                if valid and not any(tag == ref or (ref.endswith(':') and str(tag).startswith(ref)) for ref in valid):
                    continue
                if str(tag).startswith(prefix):
                    latest.setdefault(key, mid)
        for job in jobs:
            job.message_id = latest.get(job.key)
    signed = PaymentIntent.objects.filter(user=user, confio_account=account, created_by='assistant',
        state__in=('quoted','awaiting_signature'), expires_at__gt=now,
        message_id__in=messages.values('pk')).filter(Q(charge_expires_at=None)|Q(charge_expires_at__gt=now))
    for intent in signed.order_by('-updated_at')[:12]:
        add('payment', intent.pk, 'review', intent.updated_at, message_id=intent.message_id,
            step='confirm', deadline=min(intent.expires_at, intent.charge_expires_at or intent.expires_at))
    if jobs:
        paused = cache.get_many([pause_key(user,account,j) for j in jobs])
        for j in jobs:
            j.later = pause_key(user,account,j) in paused
    return sorted(jobs, key=lambda j: (not j.later, j.source=='payment', j.state=='review',
                                        j.state=='running', j.updated_at), reverse=True)


class FioLater(graphene.Mutation):
    class Arguments:
        key = graphene.String(required=True)
        later = graphene.Boolean(required=True)

    ok = graphene.Boolean(required=True)

    @classmethod
    @login_required
    def mutate(cls, root, info, key, later):
        from django.core.cache import cache
        user, account = personal(info)
        job = next((j for j in live_jobs(user, account) if j.key==key), None)
        # Deferring only hides a reminder. Never postpone a signature or time-limited live checkout.
        if not job or job.state != 'review' or job.source not in ('whatsapp', 'mail'):
            raise GraphQLError('FIO_UNAVAILABLE')
        name = pause_key(user, account, job)
        if later:
            cache.set(name, True, 3600)
        else:
            cache.delete(name)
        return cls(ok=True)


class FioEvent(graphene.ObjectType):
    kind = graphene.String(required=True)
    at = graphene.DateTime(required=True)


def recent_events(user, account):
    from whatsapp_link.models import WhatsAppDraft, WhatsAppErrand
    from agent_mail.models import Outgoing, MailErrand
    from payment_accounts.models import PaymentIntent
    events = []
    def read(kind, rows, field):
        for when in rows.order_by('-'+field).values_list(field, flat=True)[:10]:
            events.append(FioEvent(kind=kind, at=when))
    read('whatsapp', WhatsAppDraft.objects.filter(link__user=user,status='sent',errand__isnull=True,
         sending_at__isnull=False), 'sending_at')
    read('whatsapp_auto', WhatsAppDraft.objects.filter(link__user=user,status='sent',errand__isnull=False,
         sending_at__isnull=False), 'sending_at')
    read('mail', Outgoing.objects.filter(errand__mailbox__user=user,sent_at__isnull=False), 'sent_at')
    read('submitted', PaymentIntent.objects.filter(user=user,confio_account=account,created_by='assistant',
         state='submitted'), 'updated_at')
    read('approved_wa', WhatsAppErrand.objects.filter(link__user=user), 'created_at')
    read('approved_mail', MailErrand.objects.filter(mailbox__user=user), 'created_at')
    read('work', work.works(user,account), 'created_at')
    return sorted(events, key=lambda event:event.at, reverse=True)[:20]


class Board(graphene.ObjectType):
    jobs = graphene.List(FioJob)

    def resolve_jobs(self, info):
        return live_jobs(*personal(info))

    entry_path = graphene.String()
    welcome = graphene.Boolean()

    def resolve_welcome(self, info):
        from .models import FioEntry
        user, _ = personal(info)
        return not FioEntry.objects.filter(user=user, kind='welcome_v2').exists()

    recent = graphene.List(Item, required=True)
    week = graphene.List(Total, required=True)
    suggested = graphene.String()
    pending = graphene.List(graphene.String, required=True)
    username = graphene.String()


class PriceWatch(graphene.ObjectType):
    id = graphene.ID(required=True)
    title = graphene.String(required=True)
    store = graphene.String(required=True)
    price = graphene.String(required=True)
    checked = graphene.DateTime()
    expires = graphene.DateTime(required=True)


class FollowPrice(graphene.Mutation):
    class Arguments:
        offers_id = graphene.UUID(required=True)
        index = graphene.Int(required=True)
        pt = graphene.Boolean(required=True)

    id = graphene.ID(required=True)

    @classmethod
    @login_required
    def mutate(cls, root, info, offers_id, index, pt):
        from .fio_prices import follow
        return cls(id=follow(*personal(info), offers_id, index, pt).pk)


class StopPrice(graphene.Mutation):
    class Arguments:
        id = graphene.ID(required=True)

    ok = graphene.Boolean(required=True)

    @classmethod
    @login_required
    def mutate(cls, root, info, id):
        from .models import FioPriceWatch
        user, account = personal(info)
        if not id.isascii() or not id.isdigit() or len(id) > 18:
            raise GraphQLError('WATCH_INVALID')
        FioPriceWatch.objects.filter(account=account, pk=id).delete()
        return cls(ok=True)


class Preferences(graphene.ObjectType):
    terse = graphene.Boolean()
    transfers = graphene.Boolean()
    rates = graphene.Boolean()
    pnl = graphene.Boolean()
    hour = graphene.Int()
    zone = graphene.String()


class SavePreferences(graphene.Mutation):
    class Arguments:
        terse = graphene.Boolean(required=True)
        transfers = graphene.Boolean(required=True)
        rates = graphene.Boolean(required=True)
        pnl = graphene.Boolean(required=True)
        pt = graphene.Boolean(required=True)
        hour = graphene.Int(required=True)
        zone = graphene.String(required=True)

    Output = Preferences

    @classmethod
    @login_required
    @transaction.atomic
    def mutate(cls, root, info, **values):
        from zoneinfo import ZoneInfo
        from .models import FioPreferences
        user, account = personal(info)
        if account.account_index != 0 or not 0 <= values['hour'] <= 23 or len(values['zone']) > 64:
            raise GraphQLError('INVALID_PREFERENCES')
        try:
            ZoneInfo(values['zone'])
        except (ValueError, KeyError, UnicodeError, OSError):
            raise GraphQLError('INVALID_ZONE')
        row, _ = FioPreferences.objects.select_for_update().get_or_create(account=account)
        if values['transfers'] != row.transfers:
            row.transfers_since = timezone.now() if values['transfers'] else None
        for k, v in values.items():
            setattr(row, k, v)
        row.save()
        return row


class Query(graphene.ObjectType):
    fio_recent_payout = graphene.String()

    @login_required
    def resolve_fio_recent_payout(self, info):
        import re
        from .fio_retention import transfers
        user, account = personal(info)
        if account.account_index != 0:
            return None
        from .fio_retention import transfer_stage
        sources = transfers()
        rows, _, _ = next(sources)
        row = rows.filter(actor_user=user, direction='off_ramp', status='COMPLETED',
            completed_at__isnull=False, fiat_amount__gt=0).order_by('-completed_at').first()
        latest = row.completed_at if row else None
        amount, currency = (row.fiat_amount, row.fiat_currency) if row else (None, '')
        for journeys, _, _ in sources:
            candidates = journeys.filter(confio_account=account, direction='to_bank',
                stage__in=('completed','returning_remainder')).order_by('-updated_at')
            if latest:
                candidates = candidates.filter(updated_at__gt=latest)
            for candidate in candidates:
                if (candidate.destination_snapshot or {}).get('pix_charge') or transfer_stage(candidate) != 'completed':
                    continue
                latest = candidate.updated_at
                amount, currency = candidate.money_flow.target_amount, candidate.money_flow.target_asset
                break
        if amount and amount > 0 and re.fullmatch('[A-Z]{3}', currency or ''):
            return f'{amount.normalize():f} {currency}'
        return None

    fio_preferences = graphene.Field(Preferences)

    @login_required
    def resolve_fio_preferences(self, info):
        from .models import FioPreferences
        user, account = personal(info)
        if account.account_index == 0:
            return FioPreferences.objects.filter(account=account).first() or FioPreferences(zone='')

    fio_price_watches = graphene.List(graphene.NonNull(PriceWatch), required=True)

    @login_required
    def resolve_fio_price_watches(self, info):
        from .fio_prices import Watch, original
        user, account = personal(info)
        rows = Watch.objects.filter(account=account, source__conversation__user=user, source__conversation__account=account,
                                    expires__gt=timezone.now()).select_related('source').order_by('pk')
        for row in rows:
            _, item = original(row)
            if not item:
                item = {'title': '—', 'store': '—'}  # Keep the stop action available.
            yield PriceWatch(id=row.pk, title=item['title'], store=item['store'], price=row.last_price,
                             checked=row.checked, expires=row.expires)


    fio_events = graphene.List(FioEvent)

    @login_required
    def resolve_fio_events(self, info):
        return recent_events(*personal(info))

    fio_board = graphene.Field(Board, projects=graphene.Boolean(default_value=False), comparisons=graphene.Boolean(default_value=False))
    fio_result = graphene.String(work_id=graphene.ID(required=True))

    @login_required
    def resolve_fio_result(self, info, work_id):
        user, account = personal(info)
        if not str(work_id).isdigit() or len(str(work_id)) > 18:
            return None
        # Read on demand, only while the underlying private assistant message exists.
        return work.works(user, account).filter(pk=work_id, message__conversation__user=user,
            message__sender_type='AGENT', message__metadata__ai=True).values_list('message__body', flat=True).first()


    @login_required
    def resolve_fio_board(self, info, comparisons=False, projects=False):
        from django.db.models import F
        from whatsapp_link.models import WhatsAppErrand
        from agent_mail.models import MailErrand
        user, account = personal(info)
        rows = work.works(user, account)
        private_kinds = ('project','document','ledger')
        if not projects:
            rows = rows.exclude(kind__in=private_kinds)
        if not comparisons:
            rows = rows.exclude(kind='comparison')
        recent = list(rows[:20])
        invite = work.attribution(user) if not recent and user.date_joined >= timezone.now()-timedelta(days=7) else None
        pending = []
        if WhatsAppErrand.objects.filter(link__user=user, link__state='linked', status='running',
                                         grant=F('link__grant'), expires_at__gt=timezone.now()
                                         ).exclude(link__reason='unlinking').exists():
            pending.append('whatsapp')
        if MailErrand.objects.filter(mailbox__user=user, mailbox__status='active', status='running',
                                     expires_at__gt=timezone.now()).exists():
            pending.append('mail')
        from .fio_intake import path
        return Board(entry_path=path(user), recent=recent, week=[Total(kind=k, count=v) for k,v in work.week(user, account).items() if (comparisons or k != "comparison") and (projects or k not in private_kinds)],
                     pending=pending, suggested=invite.kind if invite and (projects or invite.kind not in private_kinds) else None, username=user.username)


@transaction.atomic
def calculate_in_chat(user, account, nonce, total, people, excluded, pt):
    """Only server-computed amounts enter history. Names and the receipt stay out."""
    from inbox.schema import get_or_create_support_conversation
    from inbox.models import SupportMessage
    from .service import lock_user, is_human_mode
    lock_user(user)
    conversation = get_or_create_support_conversation(user, account, None)
    if is_human_mode(conversation):
        raise GraphQLError('FIO_TEAM')
    item, parts = work.create_split(user, account, nonce, total, people, excluded)
    def price(n):
        return f'{n//100},{n%100:02d}'
    title = 'Conta dividida' if pt else 'Cuenta dividida'
    label = 'Pessoa' if pt else 'Persona'
    lines = [f'{title} · {price(total)}']
    lines.extend(f'{label} {i}: {price(part)}' for i, part in enumerate(parts, 1))
    lines.append('Nenhum dinheiro foi enviado.' if pt else 'No se ha enviado dinero.')
    body = '\n'.join(lines)
    if item.message_id:
        if item.message.body != body:
            raise GraphQLError('FIO_CONFLICT')
        return item, parts
    item.message = SupportMessage.objects.create(conversation=conversation, sender_type='AGENT',
        message_type='TEXT', body=body, metadata={'ai': True, 'fio_split': True})
    item.save(update_fields=['message'])
    conversation.last_message_at = item.message.created_at
    conversation.save(update_fields=['last_message_at', 'updated_at'])
    return item, parts


class Prepare(graphene.Mutation):
    """Anonymous arithmetic only. A trip is an ordered list of intervals; names never leave the phone."""
    class Arguments:
        nonce = graphene.String(required=True)
        people = graphene.Int(required=True)
        total = graphene.Int(required=True)
        excluded = graphene.Int(default_value=0)
        trip = graphene.Boolean(default_value=False)
        in_chat = graphene.Boolean(default_value=False)
        pt = graphene.Boolean(default_value=False)

    item = graphene.Field(Item)
    parts = graphene.List(graphene.Int)

    @classmethod
    @login_required
    def mutate(cls, root, info, nonce, people, total, excluded=0, trip=False, in_chat=False, pt=False):
        user, account = personal(info)
        limit(user, FioWork)
        try:
            if trip:
                if not (2 <= people <= 12 and 0 <= total < 1440 and 5 <= excluded <= 360
                        and total + (people-1)*excluded < 1440):
                    raise ValueError()
                parts = [total + n*excluded for n in range(people)]
                item, _ = FioWork.objects.get_or_create(user=user, account=account,
                    dedupe='trip:' + uuid.UUID(nonce).hex, defaults={'kind': 'trip'})
            elif in_chat:
                item, parts = calculate_in_chat(user, account, nonce, total, people, excluded, pt)
            else:
                item, parts = work.create_split(user, account, nonce, total, people, excluded)
        except (ValueError, TypeError, AttributeError):
            raise GraphQLError('Invalid calculation')
        return cls(item=item, parts=parts)


def limit(user, model):
    if model.objects.filter(user=user, created_at__gte=timezone.now()-timedelta(minutes=5)).count() >= 30:
        raise GraphQLError('Try again later')


class Preview(graphene.Mutation):
    class Arguments:
        work_id = graphene.ID(required=True)

    token = graphene.String(required=True)
    kind = graphene.String(required=True)
    username = graphene.String(required=True)

    @classmethod
    @login_required
    def mutate(cls, root, info, work_id):
        user, account = personal(info)
        limit(user, FioShare)
        try:
            row = work.issue(user, account, work_id)
        except (ValueError, OverflowError, FioWork.DoesNotExist):
            raise GraphQLError('Unavailable')
        return cls(token=row.token, kind=row.kind, username=user.username)


class Tap(graphene.Mutation):
    class Arguments:
        token = graphene.String(required=True)

    ok = graphene.Boolean(required=True)

    @classmethod
    @login_required
    def mutate(cls, root, info, token):
        user, account = personal(info)
        row = FioShare.objects.filter(token=token, user=user,
            created_at__gte=timezone.now()-timedelta(hours=1)).first()
        if not row or (row.work_id and not work.works(user, account).filter(pk=row.work_id).exists()):
            return cls(ok=False)
        if not row.tapped_at:
            FioShare.objects.filter(pk=row.pk, tapped_at=None).update(tapped_at=timezone.now())
        return cls(ok=True)


class Start(graphene.Mutation):
    class Arguments:
        welcome = graphene.Boolean(default_value=False)

    ok = graphene.Boolean()

    @classmethod
    @login_required
    def mutate(cls, root, info, welcome=False):
        from .fio_intake import shown
        from .models import FioEntry
        user, _ = personal(info)
        shown(user)
        if welcome:
            from datetime import date
            FioEntry.objects.get_or_create(user=user, slot=user.pk, day=date(1970, 1, 1), kind='welcome_v2')
        return cls(ok=True)


class ReadShared(graphene.Mutation):
    class Arguments:
        kind = graphene.String(required=True)
        value = graphene.String(required=True)
        pt = graphene.Boolean(default_value=False)

    result = graphene.String()
    item = graphene.Field(Item)

    @classmethod
    @login_required
    def mutate(cls, root, info, kind, value, pt=False):
        from .fio_intake import run
        user, account = personal(info)
        try:
            result, item = run(user, account, kind, value, pt)
            return cls(result=result, item=item)
        except GraphQLError:
            raise
        except Exception:
            raise GraphQLError('FIO_INPUT') from None


class MailReplyPreview(graphene.Mutation):
    class Arguments:
        mail_id = graphene.ID(required=True)
        pt = graphene.Boolean(default_value=False)

    sender = graphene.String()
    draft = graphene.String()

    @classmethod
    @login_required
    def mutate(cls, root, info, mail_id, pt=False):
        from agent_mail import errands, mime, store, conf as mail_config
        from agent_mail.schema import _mine, _personal
        from .fio_intake import run
        user, account = personal(info)
        if _personal(info) != user or not str(mail_id).isdigit() or len(str(mail_id)) > 18:
            raise GraphQLError('FIO_INPUT')
        row = _mine(user, mail_id)
        if not row or row.sent or row.code_used_at:
            raise GraphQLError('FIO_INPUT')
        # Outbound replies can only thread to the newest authenticated mail from that sender.
        try:
            index = errands.crypto.unseal(row.sealed)
            sender = mime.shown_address(index.get('from'))
            latest = errands._signed_from(row.mailbox, sender) if sender and errands._ADDRESS.fullmatch(sender) else None
            if not latest or latest[0].pk != row.pk:
                raise ValueError()
            raw = store.read(row.key, int(mail_config.get('AGENT_MAIL_MAX_MAIL_BYTES')))
            parsed = mime.parse(raw, row.received_at)
            if parsed.claims_confio or errands._private(raw, parsed) or not mime.thread_ids(raw)['message_id']:
                raise ValueError()
            body, truncated = mime.shown_body(raw)
            if truncated or not body.strip() or len(body) > 4000:
                raise ValueError()
        except Exception:
            raise GraphQLError('FIO_UNAVAILABLE') from None
        # Untrusted content goes only to the isolated reader. No tool calls, no recipients from the body.
        draft, _ = run(user, account, 'reply', body, pt)
        return cls(sender=sender, draft=draft)


class ProjectAction(graphene.Mutation):
    class Arguments:
        op = graphene.String(required=True)
        data = graphene.JSONString(required=True)
        pt = graphene.Boolean(default_value=False)

    result = graphene.JSONString()

    @classmethod
    @login_required
    def mutate(cls, root, info, op, data, pt=False):
        from .projects import apply
        user, account = personal(info)
        try:
            return cls(result=apply(user,account,op,data,pt))
        except GraphQLError:
            raise
        except Exception:
            raise GraphQLError('FIO_PROJECT_UNAVAILABLE') from None


class Mutation(graphene.ObjectType):
    fio_project = ProjectAction.Field()
    fio_save_preferences = SavePreferences.Field()
    fio_follow_price = FollowPrice.Field()
    fio_stop_price = StopPrice.Field()
    fio_later = FioLater.Field()
    fio_mail_reply_preview = MailReplyPreview.Field()
    fio_start = Start.Field()
    fio_read_shared = ReadShared.Field()
    fio_prepare = Prepare.Field()
    fio_preview = Preview.Field()
    fio_tap = Tap.Field()
