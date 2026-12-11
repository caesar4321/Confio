"""GraphQL for the calendar slice. Its own mutation: older servers reject only this."""
import graphene
from graphql_jwt.decorators import login_required

from inbox.schema import get_context_models

from . import calendar_context


class AnalyzeAssistantCalendar(graphene.Mutation):
    class Arguments:
        titles = graphene.List(graphene.NonNull(graphene.String), required=True,
                               description='Titles the person ticked. Used for this request, never stored.')
        consent_version = graphene.Int(required=True)

    success = graphene.Boolean(required=True)
    error = graphene.String()
    error_code = graphene.String()
    kinds = graphene.List(graphene.NonNull(graphene.String), required=True,
                          description='One per title, same order: payment | ticket | trip | deadline | none')

    @classmethod
    @login_required
    def mutate(cls, root, info, titles, consent_version):
        user, account, _business, jwt_context = get_context_models(info)
        try:
            kinds = calendar_context.classify(user, account, jwt_context, titles, consent_version)
        except calendar_context.CalendarRefused as exc:
            return cls(success=False, error=exc.message, error_code=exc.code, kinds=[])
        return cls(success=True, kinds=kinds)


class AssistantPhoneCalendarType(graphene.ObjectType):
    connected_before = graphene.Boolean(required=True,
                                        description='She connected her phone calendar (on any phone) and never disconnected')
    google_calendar_via_gmail = graphene.Boolean(required=True,
                                                 description='Her connected Gmail already reads her Google Calendar')


class RememberAssistantPhoneCalendar(graphene.Mutation):
    """Its own document: an older server rejects only this, and the phone just doesn't remember."""
    class Arguments:
        connected = graphene.Boolean(required=True, description='true: she connected it; false: forget it')

    success = graphene.Boolean(required=True)

    @classmethod
    @login_required
    def mutate(cls, root, info, connected):
        from .models import PhoneCalendarUse
        user, account, _business, jwt_context = get_context_models(info)
        if not connected:
            # Deleting her own data is never gated by the feature switch: only by who she is.
            if user is None or (jwt_context or {}).get('account_type') != 'personal':
                return cls(success=False)
            PhoneCalendarUse.objects.filter(user=user).delete()
            return cls(success=True)
        if not calendar_context.allowed(user, account, jwt_context):
            return cls(success=False)
        PhoneCalendarUse.objects.update_or_create(user=user)
        return cls(success=True)


class Query(graphene.ObjectType):
    assistant_phone_calendar = graphene.Field(AssistantPhoneCalendarType)

    @login_required
    def resolve_assistant_phone_calendar(self, info):
        from .gmail.models import GmailConnection
        from .models import PhoneCalendarUse
        user, account, _business, jwt_context = get_context_models(info)
        if not calendar_context.allowed(user, account, jwt_context):
            return None
        gmail = GmailConnection.objects.filter(user=user, status=GmailConnection.Status.ACTIVE,
                                               can_calendar=True).exists()
        return AssistantPhoneCalendarType(connected_before=PhoneCalendarUse.objects.filter(user=user).exists(),
                                          google_calendar_via_gmail=gmail)


class Mutation(graphene.ObjectType):
    analyze_assistant_calendar = AnalyzeAssistantCalendar.Field()
    remember_assistant_phone_calendar = RememberAssistantPhoneCalendar.Field()
