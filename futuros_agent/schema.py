"""The app's side of Futuros for agents (Perfil → Clave de API → Futuros para tu bot, Android only).

The member's bot key is their registered agent API key. Setting up: a Card rule paying ConfioFuturosSpender
(the existing prepareSmartAccountCardRule flow, with Face), then a Grant on their Hyper account that the member
signs with their personal wallet key (EIP-712, typed data from prepareFuturosAgentGrant) and sends with a fresh
Confío Face check; the server deploys the account if needed and carries the Grant. Revoking needs no Face.
Identity is the JWT person in their personal context only.
"""
import json
import logging
from decimal import Decimal, InvalidOperation

import graphene
from django.db import transaction

from agent_api import keys
from agent_api.schema import _person

from . import flow
from .models import FuturosAgentSignature

logger = logging.getLogger(__name__)


class FuturosMarketType(graphene.ObjectType):
    asset = graphene.Int(required=True)
    coin = graphene.String(required=True)
    max_leverage = graphene.Int(required=True)


class FuturosCardRuleType(graphene.ObjectType):
    rule_id = graphene.String()
    cap_usd = graphene.String()
    frequency = graphene.String()


class FuturosGrantType(graphene.ObjectType):
    key = graphene.String()
    max_leverage = graphene.Int()
    max_margin_usd = graphene.String()
    assets = graphene.List(graphene.NonNull(graphene.Int))


class FuturosAgentSetupType(graphene.ObjectType):
    available = graphene.Boolean(required=True)
    refusal_code = graphene.String()
    refusal_message = graphene.String()
    api_key_address = graphene.String()
    owner_address = graphene.String()
    hyper_account = graphene.String()
    spender_address = graphene.String()
    card_rule = graphene.Field(FuturosCardRuleType)
    grant = graphene.Field(FuturosGrantType)
    granted_keys = graphene.List(graphene.NonNull(graphene.String))
    open_round = graphene.JSONString(description='The live round trip, if any (as the API shows it)')
    markets = graphene.List(graphene.NonNull(FuturosMarketType))


class FuturosAgentResultType(graphene.ObjectType):
    success = graphene.Boolean(required=True)
    error = graphene.String()
    message = graphene.String(description='Spanish, for the member')
    next_step = graphene.String()
    hyper_account = graphene.String()
    grant_id = graphene.ID()
    revoke_id = graphene.ID()
    typed_data = graphene.JSONString(description='EIP-712 to sign with the personal wallet key')


def _markets():
    from blockchain.models import PerpMarket
    rows = PerpMarket.objects.filter(listed=True, asset_id__lt=10_000).order_by('asset_id')
    return [FuturosMarketType(asset=r.asset_id, coin=r.coin, max_leverage=int(r.max_leverage or 1)) for r in rows]


def _refusal(user, client) -> str:
    """'' when this person may set up Futuros for their bot now."""
    if not flow.enabled():
        return 'futuros_unavailable'
    code = keys.client_refusal(client) or keys.holder_refusal(user)
    if code:
        return code
    if keys.live_key(user) is None:
        return 'no_key'
    return ''


def _message(code):
    return flow.MESSAGES.get(code) or keys.MESSAGES.get(code) or flow.MESSAGES['futuros_unavailable']


def _live_round(account):
    from .models import FuturosRound
    if account is None:
        return None
    return FuturosRound.objects.select_related('account').filter(account=account,
                                                                 state__in=FuturosRound.LIVE).first()


def _status(info, user):
    from smart_account import purchases
    from smart_account.context import own_account, personal_account
    client = keys.ClientInfo.from_request(info.context)
    code = _refusal(user, client)
    key = keys.live_key(user)
    account = flow.account_of(user) if flow.factory_address() else None
    own = own_account(user)
    rule = purchases.purchase_rule(own, flow.spender_address()) if own is not None and flow.spender_address() else None
    grant = None
    if account is not None and key is not None:
        done = (FuturosAgentSignature.objects.filter(account=account, key=key.address, state='done')
                .order_by('-pk').first())
        if done is not None and done.kind == 'grant':
            grant = FuturosGrantType(key=done.key, max_leverage=done.terms['maxLeverage'],
                                     max_margin_usd=format(Decimal(done.terms['maxMargin']) / 10 ** 6, 'f'),
                                     assets=done.terms['assets'])
    personal = personal_account(user)
    return FuturosAgentSetupType(
        available=not code, refusal_code=code or None, refusal_message=_message(code) if code else None,
        api_key_address=key.address if key else None,
        owner_address=(getattr(personal, 'bsc_address', '') or '').lower() or None,
        hyper_account=account.address if account else None, spender_address=flow.spender_address() or None,
        # rule_id: the id the app's rule mutations take (prepareSmartAccountCardRule ruleId), not the on-chain one.
        card_rule=FuturosCardRuleType(rule_id=str(rule.internal_id), cap_usd=format(rule.amount, 'f'),
                                      frequency=rule.frequency) if rule else None,
        grant=grant, granted_keys=granted_keys(user) if account else [],
        open_round=json.dumps(flow.as_dict(live)) if (live := _live_round(account)) else None,
        markets=_markets() if not code else [])


class Query(graphene.ObjectType):
    futuros_agent_setup = graphene.Field(FuturosAgentSetupType)

    def resolve_futuros_agent_setup(self, info):
        try:
            try:
                user = _person(info)
            except keys.KeyRefused:
                return None
            return _status(info, user)
        except Exception:  # noqa: BLE001 — never fail the shared Perfil query
            logger.exception('futuros agent setup status failed')
            return FuturosAgentSetupType(available=False, refusal_code='futuros_unavailable',
                                         refusal_message=flow.MESSAGES['futuros_unavailable'], markets=[])


def _refused(code, message=None):
    return FuturosAgentResultType(success=False, error=code, message=message or _message(code),
                                  next_step='face_check' if code == 'face_required' else None)


def _guarded(info, operation, fn):
    client = None
    try:
        client = keys.ClientInfo.from_request(info.context)
        user = _person(info)
        return fn(user, client)
    except keys.KeyRefused as exc:
        return _refused(exc.code, exc.message)
    except flow.FuturosRefused as exc:
        return _refused(exc.code, exc.message)
    except Exception:  # noqa: BLE001
        logger.exception('futuros agent %s failed', operation)
        return _refused('futuros_unavailable')


class PrepareFuturosAgentGrant(graphene.Mutation):
    class Arguments:
        max_leverage = graphene.Int(required=True)
        max_margin_usd = graphene.String(required=True)
        assets = graphene.List(graphene.NonNull(graphene.Int), required=True)

    Output = FuturosAgentResultType

    def mutate(self, info, max_leverage, max_margin_usd, assets):
        def run(user, client):
            code = _refusal(user, client)
            if code:
                return _refused(code)
            try:
                margin = Decimal(str(max_margin_usd))
            except InvalidOperation:
                return _refused('bad_instruction')
            row, typed = flow.prepare_grant(user, keys.live_key(user).address, max_leverage, margin, list(assets))
            return FuturosAgentResultType(success=True, grant_id=str(row.internal_id), typed_data=json.dumps(typed),
                                          hyper_account=row.account.address)
        return _guarded(info, 'prepare_grant', run)


class SubmitFuturosAgentGrant(graphene.Mutation):
    class Arguments:
        grant_id = graphene.ID(required=True)
        signature = graphene.String(required=True)
        face_session_id = graphene.String(required=True)

    Output = FuturosAgentResultType

    def mutate(self, info, grant_id, signature, face_session_id):
        def run(user, client):
            code = _refusal(user, client)
            if code:
                return _refused(code)
            row = FuturosAgentSignature.objects.select_related('account').filter(
                internal_id=grant_id, user=user, kind='grant').first()
            if row is None:
                return _refused('bad_instruction')
            key = keys.live_key(user)
            if key is None or key.address != row.key:
                return _refused('no_key')
            with transaction.atomic():
                # The same Face rule as registering the key: it decides what the bot may trade.
                keys._face(user, 'futuros_grant', row.pk, face_session_id)
                flow.submit_signature(row, signature)
            return FuturosAgentResultType(success=True, hyper_account=row.account.address)
        return _guarded(info, 'submit_grant', run)


def granted_keys(user) -> list[str]:
    """Every key a Grant gave access to and no later Revoke took away (newest first)."""
    out, revoked = [], set()
    for row in FuturosAgentSignature.objects.filter(user=user, state='done').order_by('-pk'):
        if row.kind == 'revoke':
            revoked.add(row.key)
        elif row.key not in revoked and row.key not in out:
            out.append(row.key)
    return out


class PrepareFuturosAgentRevoke(graphene.Mutation):
    class Arguments:
        key = graphene.String(description='A granted key (futurosAgentSetup.grantedKeys); default the newest')

    Output = FuturosAgentResultType

    def mutate(self, info, key=None):
        def run(user, client):
            granted = granted_keys(user)
            address = (key or '').lower() if key else (granted[0] if granted else '')
            if not address or address not in granted:
                return _refused('no_key')
            row, typed = flow.prepare_revoke(user, address)
            return FuturosAgentResultType(success=True, revoke_id=str(row.internal_id), typed_data=json.dumps(typed),
                                          hyper_account=row.account.address)
        return _guarded(info, 'prepare_revoke', run)


class SubmitFuturosAgentRevoke(graphene.Mutation):
    class Arguments:
        revoke_id = graphene.ID(required=True)
        signature = graphene.String(required=True)

    Output = FuturosAgentResultType

    def mutate(self, info, revoke_id, signature):
        def run(user, client):
            row = FuturosAgentSignature.objects.select_related('account').filter(
                internal_id=revoke_id, user=user, kind='revoke').first()
            if row is None:
                return _refused('bad_instruction')
            # Revoking only takes access away: no Face, any platform.
            flow.submit_signature(row, signature)
            return FuturosAgentResultType(success=True, hyper_account=row.account.address)
        return _guarded(info, 'submit_revoke', run)


class PrepareFuturosAgentOwnerAction(graphene.Mutation):
    """The owner's own way out, without the bot: a reduce-only Close of the whole position at the market (IOC, 1%
    through the mark), or the Sweeps that send the money home. Typed data to sign with the personal wallet key."""
    class Arguments:
        action = graphene.String(required=True, description='close | sweep')

    Output = FuturosAgentResultType

    def mutate(self, info, action):
        def run(user, client):
            if action not in ('close', 'sweep'):
                return _refused('bad_instruction')
            account, row = flow._round_for_actions(user)
            typed = flow.owner_action_typed(account, row, action)
            return FuturosAgentResultType(success=True, typed_data=json.dumps(typed), hyper_account=account.address)
        return _guarded(info, 'prepare_owner_action', run)


class SubmitFuturosAgentOwnerAction(graphene.Mutation):
    class Arguments:
        action = graphene.String(required=True)
        messages = graphene.JSONString(required=True, description='The message(s) of the typed data, as signed')
        signatures = graphene.List(graphene.NonNull(graphene.String), required=True)

    Output = FuturosAgentResultType

    def mutate(self, info, action, messages, signatures):
        def run(user, client):
            items = json.loads(messages) if isinstance(messages, str) else messages
            if action == 'close':
                if not isinstance(items, dict) or len(signatures) != 1:
                    return _refused('bad_instruction')
                row = flow.owner_close(user, {'instruction': items, 'signature': signatures[0]})
            elif action == 'sweep':
                if not isinstance(items, list) or len(items) != len(signatures):
                    return _refused('bad_instruction')
                row = flow.owner_sweep(user, {'sweeps': [{'instruction': m, 'signature': s}
                                                         for m, s in zip(items, signatures)]})
            else:
                return _refused('bad_instruction')
            return FuturosAgentResultType(success=True, hyper_account=row.account.address)
        return _guarded(info, 'submit_owner_action', run)


class Mutation(graphene.ObjectType):
    prepare_futuros_agent_owner_action = PrepareFuturosAgentOwnerAction.Field()
    submit_futuros_agent_owner_action = SubmitFuturosAgentOwnerAction.Field()
    prepare_futuros_agent_grant = PrepareFuturosAgentGrant.Field()
    submit_futuros_agent_grant = SubmitFuturosAgentGrant.Field()
    prepare_futuros_agent_revoke = PrepareFuturosAgentRevoke.Field()
    submit_futuros_agent_revoke = SubmitFuturosAgentRevoke.Field()
