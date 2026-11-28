"""The app's side of agent API keys (Perfil, Android only).

The member's bot makes its own key pair and keeps the private half; the
member registers its public address here (registerAgentApiKey) and can
replace it (replaceAgentApiKey) or revoke it. Confío never generates or
shows anything that can sign.

Identity is the JWT person in their personal context; a business, employee
or Cuenta inteligente context is refused. Registering and replacing each
spend one fresh full Confío Face check of its own purpose: the app runs
startFaceCheck(purpose: "agent_api_key") + completeFaceCheck first and
passes that check's sessionId as faceSessionId (only that check is spent; a
'withdrawal' check is never accepted here); the answer says
next_step='face_check' when it is not usable. Revoking asks for nothing.
"""
import logging

import graphene

from . import keys

logger = logging.getLogger(__name__)

# GET, no key: what the API offers (views.DocsView), on the host that answered.
DOCS_PATH = '/api/agent/v1/'


class AgentApiKeyStatusType(graphene.ObjectType):
    has_key = graphene.Boolean(required=True)
    address = graphene.String(description="The live key: the bot's public address (0x…, lowercase)")
    key_hint = graphene.String(description='The address shortened (0x1234…abcd)')
    created_at = graphene.DateTime()
    last_used_at = graphene.DateTime()
    can_register = graphene.Boolean(required=True, description='Registering (or replacing) a key would pass '
                                                               'every check but Face')
    refusal_code = graphene.String(description='android_only | update_required | kyc_required | '
                                               'subscription_required | account_restricted | face_unavailable | '
                                               'unavailable')
    refusal_message = graphene.String(description='Spanish, for the member')
    docs_url = graphene.String(required=True)


class AgentApiKeyResultType(graphene.ObjectType):
    success = graphene.Boolean(required=True)
    error = graphene.String(description='bad_address | bad_registration | own_wallet_address | address_in_use | '
                                        'same_address | '
                                        'key_exists | no_key | face_required | … (refusal codes)')
    message = graphene.String(description='Spanish, for the member')
    next_step = graphene.String(description="'face_check' when a Confío Face check is needed first")
    address = graphene.String()
    key_hint = graphene.String()
    created_at = graphene.DateTime()


def _docs_url(request) -> str:
    """Always https (a bot copying this base URL must never send its orders
    in clear), on the host that answered (validated by ALLOWED_HOSTS)."""
    try:
        return f'https://{request.get_host()}{DOCS_PATH}'
    except Exception:  # noqa: BLE001 — no request host (tests, scripts)
        return f'https://confio.lat{DOCS_PATH}'


def _person(info):
    """The JWT user in their personal context, or a KeyRefused."""
    from smart_account.context import ContextError, resolve_viewer

    try:
        viewer = resolve_viewer(info, require_wallet=False)
    except ContextError as exc:
        code = {'auth_required': 'auth_required', 'no_wallet': 'no_account'}.get(exc.code, 'personal_only')
        raise keys.KeyRefused(code) from exc
    if viewer.context_type != 'personal':
        raise keys.KeyRefused('personal_only')
    return viewer.user


def _refused(exc: keys.KeyRefused) -> AgentApiKeyResultType:
    return AgentApiKeyResultType(success=False, error=exc.code, message=exc.message,
                                 next_step='face_check' if exc.code == 'face_required' else None)


def _jwt_user(info):
    user = getattr(info.context, 'user', None)
    return user if user is not None and getattr(user, 'is_authenticated', False) else None


def _run(info, name, operation):
    client = None
    try:
        client = keys.ClientInfo.from_request(info.context)
        user = _person(info)
        key = operation(user, client)
    except keys.KeyRefused as exc:
        # Against the JWT person even when the context was refused (a stolen
        # session probing from a business context shows up too; a smart
        # context is stopped earlier, by SmartContextGateMiddleware).
        keys.record_refusal(_jwt_user(info), name, exc.code, client)
        return _refused(exc)
    except Exception:  # noqa: BLE001
        logger.exception('agent api key operation failed')
        keys.record_refusal(_jwt_user(info), name, 'unavailable', client)
        return _refused(keys.KeyRefused('unavailable'))
    return AgentApiKeyResultType(success=True, address=key.address, key_hint=key.hint, created_at=key.created_at)


FACE_SESSION_HELP = ('The sessionId startFaceCheck(purpose: "agent_api_key") returned, once completeFaceCheck '
                     'passed: only that check is spent')
ADDRESS_HELP = "The bot's public address (0x + 40 hex; mixed case must be a correct EIP-55 checksum)"
SIGNATURE_HELP = ("The bot's EIP-712 signature of RegisterAgentKey{owner: the person's personal Confío wallet, "
                  "signedAt}: proof the person holds the address's key")
SIGNED_AT_HELP = 'signedAt of that signature, unix seconds (within 10 minutes)'


class RegisterAgentApiKey(graphene.Mutation):
    class Arguments:
        address = graphene.String(required=True, description=ADDRESS_HELP)
        signature = graphene.String(required=True, description=SIGNATURE_HELP)
        signed_at = graphene.String(required=True, description=SIGNED_AT_HELP)
        face_session_id = graphene.String(required=True, description=FACE_SESSION_HELP)

    Output = AgentApiKeyResultType

    def mutate(self, info, address, signature, signed_at, face_session_id):
        return _run(info, 'register', lambda user, client: keys.register(
            user, client, address, signature, signed_at, face_session_id))


class ReplaceAgentApiKey(graphene.Mutation):
    class Arguments:
        address = graphene.String(required=True, description=ADDRESS_HELP)
        signature = graphene.String(required=True, description=SIGNATURE_HELP)
        signed_at = graphene.String(required=True, description=SIGNED_AT_HELP)
        face_session_id = graphene.String(required=True, description=FACE_SESSION_HELP)

    Output = AgentApiKeyResultType

    def mutate(self, info, address, signature, signed_at, face_session_id):
        return _run(info, 'replace', lambda user, client: keys.replace(
            user, client, address, signature, signed_at, face_session_id))


class RevokeAgentApiKey(graphene.Mutation):
    Output = AgentApiKeyResultType

    def mutate(self, info):
        def revoke(user, client):
            key = keys.revoke(user, client)
            if key is None:
                raise keys.KeyRefused('no_key')
            return key
        return _run(info, 'revoke', revoke)


class Query(graphene.ObjectType):
    agent_api_key = graphene.Field(AgentApiKeyStatusType, description="The JWT person's API key, without the key")

    def resolve_agent_api_key(self, info):
        try:
            try:
                user = _person(info)
            except keys.KeyRefused:
                return None
            return _status(info, user)
        except Exception:  # noqa: BLE001 — never fail the shared Perfil query
            logger.exception('agent api key status failed')
            return AgentApiKeyStatusType(has_key=False, can_register=False,
                                         refusal_code='unavailable', refusal_message=keys.MESSAGES['unavailable'],
                                         docs_url=_docs_url(info.context))


def _status(info, user):
    """The status fields (resolve_agent_api_key guards it)."""
    key = keys.live_key(user)
    client = keys.ClientInfo.from_request(info.context)
    code = keys.client_refusal(client) or keys.holder_refusal(user)
    message = keys.MESSAGES.get(code)
    if not code:
        # What _face would refuse after the person paid for a check.
        code, face_message = keys.face_refusal(user)
        message = face_message or keys.MESSAGES.get(code)
    return AgentApiKeyStatusType(
        has_key=key is not None, address=key.address if key else None, key_hint=key.hint if key else None,
        created_at=key.created_at if key else None, last_used_at=key.last_used_at if key else None,
        can_register=not code, refusal_code=code or None, refusal_message=message if code else None,
        docs_url=_docs_url(info.context))


class Mutation(graphene.ObjectType):
    register_agent_api_key = RegisterAgentApiKey.Field()
    replace_agent_api_key = ReplaceAgentApiKey.Field()
    revoke_agent_api_key = RevokeAgentApiKey.Field()
