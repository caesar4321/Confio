"""Isolated mobile requests. No public mutation accepts a claim of task success."""
from datetime import timedelta
import uuid

import graphene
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


class Board(graphene.ObjectType):
    entry_path = graphene.String()

    recent = graphene.List(Item, required=True)
    week = graphene.List(Total, required=True)
    suggested = graphene.String()
    pending = graphene.List(graphene.String, required=True)
    username = graphene.String()


class Query(graphene.ObjectType):
    fio_board = graphene.Field(Board)

    @login_required
    def resolve_fio_board(self, info):
        from whatsapp_link.models import WhatsAppErrand
        from agent_mail.models import MailErrand
        user, account = personal(info)
        recent = list(work.works(user, account)[:20])
        invite = work.attribution(user) if not recent and user.date_joined >= timezone.now()-timedelta(days=7) else None
        pending = []
        if WhatsAppErrand.objects.filter(link__user=user, link__state='linked', status='running',
                                         expires_at__gt=timezone.now()).exists():
            pending.append('whatsapp')
        if MailErrand.objects.filter(mailbox__user=user, mailbox__status='active', status='running',
                                     expires_at__gt=timezone.now()).exists():
            pending.append('mail')
        from .fio_intake import path
        return Board(entry_path=path(user), recent=recent, week=[Total(kind=k, count=v) for k,v in work.week(user, account).items()],
                     pending=pending, suggested=invite.kind if invite else None, username=user.username)


class Prepare(graphene.Mutation):
    """Anonymous arithmetic only. A trip is an ordered list of intervals; names never leave the phone."""
    class Arguments:
        nonce = graphene.String(required=True)
        people = graphene.Int(required=True)
        total = graphene.Int(required=True)
        excluded = graphene.Int(default_value=0)
        trip = graphene.Boolean(default_value=False)

    item = graphene.Field(Item)
    parts = graphene.List(graphene.Int)

    @classmethod
    @login_required
    def mutate(cls, root, info, nonce, people, total, excluded=0, trip=False):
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
    ok = graphene.Boolean()

    @classmethod
    @login_required
    def mutate(cls, root, info):
        from .fio_intake import shown
        user, _ = personal(info)
        shown(user)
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


class Mutation(graphene.ObjectType):
    fio_start = Start.Field()
    fio_read_shared = ReadShared.Field()
    fio_prepare = Prepare.Field()
    fio_preview = Preview.Field()
    fio_tap = Tap.Field()
