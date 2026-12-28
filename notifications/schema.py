import graphene
from graphene_django import DjangoObjectType
from graphql import GraphQLError
from django.db.models import Q, Exists, OuterRef, Value
from django.db import models
from django.utils import timezone
from datetime import timedelta

from .models import Notification, NotificationRead, NotificationPreference, NotificationType, FCMDeviceToken
from users.models import User, Account
from graphql_jwt.decorators import login_required
from users.jwt_context import get_jwt_business_context_with_validation
from .fcm_service import register_device_token, unregister_device_token, send_test_push
from .i18n import request_language


class NotificationTypeEnum(graphene.Enum):
    """GraphQL enum for notification types"""
    LOCAL_TRANSFER_UPDATED = 'LOCAL_TRANSFER_UPDATED'
    # Send transactions
    SEND_RECEIVED = 'SEND_RECEIVED'
    SEND_SENT = 'SEND_SENT'
    INVITE_RECEIVED = 'INVITE_RECEIVED'
    SEND_INVITATION_SENT = 'SEND_INVITATION_SENT'
    SEND_INVITATION_CLAIMED = 'SEND_INVITATION_CLAIMED'
    SEND_INVITATION_EXPIRED = 'SEND_INVITATION_EXPIRED'
    SEND_FROM_EXTERNAL = 'SEND_FROM_EXTERNAL'
    
    # Payment transactions
    PAYMENT_RECEIVED = 'PAYMENT_RECEIVED'
    PAYMENT_SENT = 'PAYMENT_SENT'
    INVOICE_PAID = 'INVOICE_PAID'
    
    # Payroll transactions
    PAYROLL_RECEIVED = 'PAYROLL_RECEIVED'
    PAYROLL_SENT = 'PAYROLL_SENT'
    
    # P2P Trade transactions
    P2P_OFFER_RECEIVED = 'P2P_OFFER_RECEIVED'
    P2P_OFFER_ACCEPTED = 'P2P_OFFER_ACCEPTED'
    P2P_OFFER_REJECTED = 'P2P_OFFER_REJECTED'
    P2P_TRADE_STARTED = 'P2P_TRADE_STARTED'
    P2P_PAYMENT_CONFIRMED = 'P2P_PAYMENT_CONFIRMED'
    P2P_CRYPTO_RELEASED = 'P2P_CRYPTO_RELEASED'
    P2P_TRADE_COMPLETED = 'P2P_TRADE_COMPLETED'
    P2P_TRADE_CANCELLED = 'P2P_TRADE_CANCELLED'
    P2P_TRADE_DISPUTED = 'P2P_TRADE_DISPUTED'
    P2P_DISPUTE_RESOLVED = 'P2P_DISPUTE_RESOLVED'
    
    # Conversion transactions
    CONVERSION_COMPLETED = 'CONVERSION_COMPLETED'
    CONVERSION_FAILED = 'CONVERSION_FAILED'
    
    # USDC Deposit/Withdrawal
    USDC_DEPOSIT_PENDING = 'USDC_DEPOSIT_PENDING'
    USDC_DEPOSIT_COMPLETED = 'USDC_DEPOSIT_COMPLETED'
    USDC_DEPOSIT_FAILED = 'USDC_DEPOSIT_FAILED'
    USDC_WITHDRAWAL_PENDING = 'USDC_WITHDRAWAL_PENDING'
    USDC_WITHDRAWAL_COMPLETED = 'USDC_WITHDRAWAL_COMPLETED'
    USDC_WITHDRAWAL_FAILED = 'USDC_WITHDRAWAL_FAILED'
    RAMP_PENDING = 'RAMP_PENDING'
    RAMP_PROCESSING = 'RAMP_PROCESSING'
    RAMP_COMPLETED = 'RAMP_COMPLETED'
    RAMP_FAILED = 'RAMP_FAILED'
    
    # Account related
    ACCOUNT_VERIFIED = 'ACCOUNT_VERIFIED'
    SECURITY_ALERT = 'SECURITY_ALERT'
    NEW_LOGIN = 'NEW_LOGIN'
    
    # Business related
    BUSINESS_EMPLOYEE_ADDED = 'BUSINESS_EMPLOYEE_ADDED'
    BUSINESS_EMPLOYEE_REMOVED = 'BUSINESS_EMPLOYEE_REMOVED'
    BUSINESS_PERMISSION_CHANGED = 'BUSINESS_PERMISSION_CHANGED'
    
    # General
    PROMOTION = 'PROMOTION'
    SYSTEM = 'SYSTEM'
    ANNOUNCEMENT = 'ANNOUNCEMENT'
    
    # Achievements
    ACHIEVEMENT_EARNED = 'ACHIEVEMENT_EARNED'
    
    # Referrals
    REFERRAL_FRIEND_JOINED = 'REFERRAL_FRIEND_JOINED'
    REFERRAL_FIRST_TRANSACTION = 'REFERRAL_FIRST_TRANSACTION'
    REFERRAL_ACTION_REMINDER = 'REFERRAL_ACTION_REMINDER'
    REFERRAL_EVENT_TOP_UP = 'REFERRAL_EVENT_TOP_UP'
    REFERRAL_EVENT_CONVERSION = 'REFERRAL_EVENT_CONVERSION'
    REFERRAL_EVENT_SEND = 'REFERRAL_EVENT_SEND'
    REFERRAL_EVENT_PAYMENT = 'REFERRAL_EVENT_PAYMENT'
    REFERRAL_EVENT_P2P_TRADE = 'REFERRAL_EVENT_P2P_TRADE'
    REFERRAL_REWARD_READY = 'REFERRAL_REWARD_READY'
    REFERRAL_REWARD_CLAIMED = 'REFERRAL_REWARD_CLAIMED'
    REFERRAL_COMMISSION_EARNED = 'REFERRAL_COMMISSION_EARNED'

    # Presale
    PRESALE_PURCHASE_CONFIRMED = 'PRESALE_PURCHASE_CONFIRMED'
    PRESALE_AVAILABLE = 'PRESALE_AVAILABLE'
    COMMUNITY_POST_APPROVED = 'COMMUNITY_POST_APPROVED'
    COMMUNITY_POST_REJECTED = 'COMMUNITY_POST_REJECTED'
    COMMUNITY_COMMENT = 'COMMUNITY_COMMENT'
    COMMUNITY_REPLY = 'COMMUNITY_REPLY'
    COMMUNITY_MENTION = 'COMMUNITY_MENTION'
    COMMUNITY_FOLLOWED_POST = 'COMMUNITY_FOLLOWED_POST'
    COMMUNITY_NEW_FOLLOWER = 'COMMUNITY_NEW_FOLLOWER'
    COMMUNITY_PLAY_COPIED = 'COMMUNITY_PLAY_COPIED'
    COMMUNITY_TEAM_INVITE = 'COMMUNITY_TEAM_INVITE'
    MARKETPLACE_ORDER_UPDATED = 'MARKETPLACE_ORDER_UPDATED'
    PERPS_POSITION_UPDATE = 'PERPS_POSITION_UPDATE'


class NotificationType(DjangoObjectType):
    """GraphQL type for Notification model"""
    is_read = graphene.Boolean()
    notification_type = NotificationTypeEnum()
    related_send_transaction = graphene.Field('send.schema.SendTransactionType')
    related_p2p_trade = graphene.Field('p2p_exchange.schema.P2PTradeType')
    related_payment_transaction = graphene.Field('payments.schema.PaymentTransactionType')
    
    class Meta:
        model = Notification
        fields = [
            'id', 'user', 'account', 'business', 'is_broadcast', 'broadcast_target',
            'notification_type', 'title', 'message', 'data', 'related_object_type',
            'related_object_id', 'action_url', 'created_at', 'updated_at',
            'push_sent', 'push_sent_at'
        ]
    
    def resolve_data(self, info):
        """Notification data as stored, minus phone numbers. Older rows
        carried both parties' verified numbers; the only number that may
        travel is the sender's own label on their own notification
        (send/tasks.py, flagged recipient_phone_from_sender)."""
        data = self.data
        if not isinstance(data, dict):
            return data
        keep_label = data.get('recipient_phone_from_sender') is True
        clean = {}
        for key, value in data.items():
            lowered = str(key).lower()
            if 'phone' in lowered and not (keep_label and key in ('recipient_phone', 'recipient_phone_from_sender')):
                continue
            clean[key] = value
        return clean

    def resolve_is_read(self, info):
        """Check if notification is read in current account context"""
        if hasattr(info.context, 'user') and info.context.user.is_authenticated:
            user = info.context.user
            
            # Get current account context from JWT
            jwt_context = get_jwt_business_context_with_validation(info, required_permission=None)
            business_id = jwt_context.get('business_id')
            
            if business_id:
                # Business account context
                return NotificationRead.objects.filter(
                    notification=self,
                    user=user,
                    business_id=business_id,
                    account__isnull=True
                ).exists()
            else:
                # Personal account context
                account_id = jwt_context.get('account_id')
                return NotificationRead.objects.filter(
                    notification=self,
                    user=user,
                    account_id=account_id,
                    business__isnull=True
                ).exists()
        return False
    
    def resolve_related_send_transaction(self, info):
        """Fetch related SendTransaction if this notification is about a send transaction"""
        if self.related_object_type == 'SendTransaction' and self.related_object_id:
            try:
                from send.models import SendTransaction
                return SendTransaction.objects.get(id=self.related_object_id)
            except (SendTransaction.DoesNotExist, ImportError):
                return None
        return None
    
    def resolve_related_p2p_trade(self, info):
        """Fetch related P2PTrade if this notification is about a P2P trade"""
        if self.related_object_type == 'P2PTrade' and self.related_object_id:
            try:
                from p2p_exchange.models import P2PTrade
                return P2PTrade.objects.get(id=self.related_object_id)
            except (P2PTrade.DoesNotExist, ImportError):
                return None
        return None
    
    def resolve_related_payment_transaction(self, info):
        """Fetch related PaymentTransaction if this notification is about a payment"""
        if self.related_object_type == 'PaymentTransaction' and self.related_object_id:
            try:
                from payments.models import PaymentTransaction
                # First try lookup by integer ID (new format)
                try:
                    return PaymentTransaction.objects.get(id=int(self.related_object_id))
                except (ValueError, PaymentTransaction.DoesNotExist):
                    # Fallback: try lookup by internal_id (UUID, old format)
                    return PaymentTransaction.objects.get(internal_id=self.related_object_id)
            except (PaymentTransaction.DoesNotExist, ImportError):
                return None
        return None


class NotificationPreferenceType(DjangoObjectType):
    """GraphQL type for NotificationPreference model"""
    class Meta:
        model = NotificationPreference
        fields = [
            'push_enabled', 'push_transactions', 'push_p2p', 'push_security',
            'push_promotions', 'push_announcements', 'push_fio_daily', 'push_fio_updates', 'in_app_enabled',
            'in_app_transactions', 'in_app_p2p', 'in_app_security',
            'in_app_promotions', 'in_app_announcements', 'created_at', 'updated_at'
        ]


class FCMDeviceTokenType(DjangoObjectType):
    """GraphQL type for FCMDeviceToken model"""
    class Meta:
        model = FCMDeviceToken
        fields = [
            'id', 'device_type', 'device_id', 'device_name', 'app_version',
            'is_active', 'last_used', 'created_at', 'updated_at'
        ]


class NotificationConnection(graphene.Connection):
    """Pagination connection for notifications"""
    class Meta:
        node = NotificationType
    
    total_count = graphene.Int()
    unread_count = graphene.Int()
    
    def resolve_total_count(self, info):
        return len(self.edges) if hasattr(self, 'edges') else 0
    
    def resolve_unread_count(self, info):
        if hasattr(info.context, 'user') and info.context.user.is_authenticated:
            user = info.context.user
            
            # Get JWT context to determine current account
            jwt_context = get_jwt_business_context_with_validation(info, required_permission=None)
            if not jwt_context:
                return 0
            
            account_type = jwt_context['account_type']
            business_id = jwt_context.get('business_id')
            
            # Get read notification IDs for this user in this account context
            if business_id:
                # Business account context
                read_notification_ids = NotificationRead.objects.filter(
                    user=user,
                    business_id=business_id,
                    account__isnull=True
                ).values_list('notification_id', flat=True)
            else:
                # Personal account context
                account_id = jwt_context.get('account_id')
                read_notification_ids = NotificationRead.objects.filter(
                    user=user,
                    account_id=account_id,
                    business__isnull=True
                ).values_list('notification_id', flat=True)
            
            # Build query based on account context
            personal_query = Q(user=user, is_broadcast=False)
            
            # Filter by account context from JWT
            if business_id:
                # Count business-specific notifications
                personal_query &= Q(business_id=business_id)
            else:
                # Count personal account notifications
                # Note: We filter by user, which gives us all personal notifications
                personal_query &= Q(business__isnull=True)
            
            # Count unread personal notifications (only from when user joined)
            personal_unread = Notification.objects.filter(
                personal_query,
                created_at__gte=user.date_joined
            ).exclude(
                id__in=read_notification_ids
            ).exclude(
                notification_type__in=_types_this_build_cannot_open(info)
            ).count()
            
            # Count unread broadcast notifications (only from when user joined)
            broadcast_unread = Notification.objects.filter(
                is_broadcast=True,
                created_at__gte=user.date_joined
            ).exclude(
                id__in=read_notification_ids
            ).count()
            
            return personal_unread + broadcast_unread
        return 0


def _types_this_build_cannot_open(info) -> list:
    """Notification types whose screen the requesting build lacks (a member
    with Futuros on a newer phone still opens Confío on an older one)."""
    from users.paid_offers import _at_least

    from .fcm_service import MIN_BUILD_SETTING, platform_can_open

    meta = getattr(info.context, 'META', {}) or {}
    return [kind for kind, setting in MIN_BUILD_SETTING.items()
            if not _at_least(meta, setting) or not platform_can_open(kind, meta)]


class Query(graphene.ObjectType):
    """Notification queries"""
    
    notifications = graphene.relay.ConnectionField(
        NotificationConnection,
        desk_filter=graphene.String(required=False),
        notification_type=NotificationTypeEnum(required=False),
        is_read=graphene.Boolean(required=False),
        account_id=graphene.String(required=False),
        business_id=graphene.String(required=False)
    )
    
    notification = graphene.Field(
        NotificationType,
        id=graphene.ID(required=True)
    )
    
    notification_preferences = graphene.Field(NotificationPreferenceType)
    
    unread_notification_count = graphene.Int(context_key=graphene.String(required=False))
    
    fcm_device_tokens = graphene.List(FCMDeviceTokenType)
    
    @login_required
    def resolve_notifications(self, info, **kwargs):
        """Get user's notifications with filters"""
        user = info.context.user
        
        # Get JWT context to determine current account
        jwt_context = get_jwt_business_context_with_validation(info, required_permission=None)
        if not jwt_context:
            # No valid JWT context, return empty
            return Notification.objects.none()
        
        account_type = jwt_context['account_type']
        account_index = jwt_context['account_index']
        business_id = jwt_context.get('business_id')
        
        # Build the query based on account context
        personal_notifications = Q(user=user, is_broadcast=False)
        
        # Include broadcast notifications (defined here to be available in both branches)
        broadcast_notifications = Q(is_broadcast=True)
        
        # Filter by account context from JWT
        if account_type == 'business' and business_id:
            # Show business-specific notifications
            # For business context, we want ALL notifications for the business,
            # regardless of which user they were originally assigned to (e.g. the creatore/owner).
            # This allows employees to see business activities.
            personal_notifications &= Q(business_id=business_id)
            # Remove the user filter for business notifications so employees can see them
            # We still filter by personal_notifications logic but we need to reconstruct the Q object
            # to NOT filter by user for business hits, but keeping the base structure.
            
            # Re-building the query for business context:
            # 1. Notifications explicitly for this business
            # 2. Broadcasts (already handled below)
            # We explicitly DO NOT filter by user=user here for the business part.
            qs = Notification.objects.filter(
                Q(business_id=business_id) | broadcast_notifications
            )
        else:
            # Show personal account notifications
            # For personal accounts, just filter by user and exclude business notifications
            personal_notifications &= Q(business__isnull=True)
            
            # Combine with broadcasts
            qs = Notification.objects.filter(
                personal_notifications | broadcast_notifications
            )
        
        # Only show notifications created after the user joined
        qs = qs.filter(created_at__gte=user.date_joined).exclude(
            notification_type__in=_types_this_build_cannot_open(info))
        
        # Apply additional filters if provided
        if 'notification_type' in kwargs:
            qs = qs.filter(notification_type=kwargs['notification_type'])
        
        # Get read notification IDs based on account context
        if business_id:
            # Business account context
            read_notification_ids = NotificationRead.objects.filter(
                user=user,
                business_id=business_id,
                account__isnull=True
            ).values_list('notification_id', flat=True)
        else:
            # Personal account context
            # Find the user's account for context
            try:
                account = Account.objects.get(
                    user=user,
                    account_type=account_type,
                    account_index=account_index
                )
                read_notification_ids = NotificationRead.objects.filter(
                    user=user,
                    account_id=account.id,
                    business__isnull=True
                ).values_list('notification_id', flat=True)
            except Account.DoesNotExist:
                # Fallback to empty if account not found
                read_notification_ids = []
        
        # Filter the complete authorized set before Relay takes a page.
        if kwargs.get('desk_filter') == 'review':
            qs = qs.exclude(id__in=read_notification_ids).filter(
                Q(data__fio_event__in=('review', 'person', 'check')) |
                Q(notification_type__regex='SECURITY|APPROVAL|ACTION_REQUIRED'))
        elif kwargs.get('desk_filter') == 'fio':
            qs = qs.filter(notification_type='SYSTEM', data__type__in=(
                'agent_task', 'agent_mail', 'assistant_daily', 'assistant_mail',
                'assistant_connections', 'assistant_topic', 'fio_alert', 'fio_price', 'whatsapp_link'))

        # Handle is_read filter
        if 'is_read' in kwargs:
            if kwargs['is_read']:
                # Show read notifications
                qs = qs.filter(id__in=read_notification_ids)
            else:
                # Show unread notifications
                qs = qs.exclude(id__in=read_notification_ids)
        
        # Annotate with is_read status for the current user and account context
        if business_id:
            qs = qs.annotate(
                is_read=Exists(
                    NotificationRead.objects.filter(
                        notification_id=OuterRef('id'),
                        user=user,
                        business_id=business_id,
                        account__isnull=True
                    )
                )
            )
        else:
            # For personal accounts
            try:
                account = Account.objects.get(
                    user=user,
                    account_type=account_type,
                    account_index=account_index
                )
                qs = qs.annotate(
                    is_read=Exists(
                        NotificationRead.objects.filter(
                            notification_id=OuterRef('id'),
                            user=user,
                            account_id=account.id,
                            business__isnull=True
                        )
                    )
                )
            except Account.DoesNotExist:
                # If no account found, nothing is read
                qs = qs.annotate(is_read=models.Value(False))
        
        return qs.order_by('-created_at')
    
    @login_required
    def resolve_notification(self, info, id):
        """Get a specific notification"""
        user = info.context.user
        
        try:
            notification = Notification.objects.get(id=id)
            
            # Check access:
            # 1. Broadcast notification (public to targets)
            # 2. User owns the notification (personal context)
            # 3. Notification belongs to the current business context (business context)
            
            # Get JWT context to determine current account
            jwt_context = get_jwt_business_context_with_validation(info, required_permission=None)
            business_id = jwt_context.get('business_id')
            
            has_access = False
            if notification.is_broadcast:
                has_access = True
            elif notification.user == user:
                has_access = True
            elif business_id and notification.business_id == business_id:
                # Allow access if we are in the context of the business that owns this notification
                has_access = True

            if has_access:
                # Check read status based on account context
                if business_id:
                    is_read = NotificationRead.objects.filter(
                        notification=notification,
                        user=user,
                        business_id=business_id,
                        account__isnull=True
                    ).exists()
                else:
                    account_id = jwt_context.get('account_id')
                    is_read = NotificationRead.objects.filter(
                        notification=notification,
                        user=user,
                        account_id=account_id,
                        business__isnull=True
                    ).exists()
                
                notification.is_read = is_read
                return notification
            else:
                raise GraphQLError("You don't have permission to view this notification")
                
        except Notification.DoesNotExist:
            raise GraphQLError("Notification not found")
    
    @login_required
    def resolve_notification_preferences(self, info):
        """Get user's notification preferences"""
        user = info.context.user
        
        # Get or create preferences
        preferences, created = NotificationPreference.objects.get_or_create(
            user=user,
            defaults={
                'push_enabled': True,
                'in_app_enabled': True
            }
        )
        
        return preferences
    
    @login_required
    def resolve_unread_notification_count(self, info, context_key=None):
        """Get count of unread notifications based on JWT context"""
        user = info.context.user
        
        # Get JWT context to determine current account
        jwt_context = get_jwt_business_context_with_validation(info, required_permission=None)
        if not jwt_context:
            # No valid JWT context, return 0
            return 0
        
        account_type = jwt_context['account_type']
        account_index = jwt_context['account_index']
        business_id = jwt_context.get('business_id')
        
        # Build query based on account context
        personal_query = Q(user=user, is_broadcast=False)
        
        # Filter by account context from JWT
        if account_type == 'business' and business_id:
            # Count business-specific notifications
            # Relaxed constraint: count ALL notifications for this business
            personal_query = Q(business_id=business_id)
        else:
            # Count personal account notifications
            # For personal accounts, include both account-specific and user-level notifications
            try:
                account = Account.objects.get(
                    user=user,
                    account_type=account_type,
                    account_index=account_index
                )
                # Include notifications for this specific account OR general user notifications
                personal_query &= (Q(account=account) | Q(account__isnull=True, business__isnull=True))
            except Account.DoesNotExist:
                # If account not found, count general notifications
                personal_query &= Q(account__isnull=True, business__isnull=True)
        
        # Get read notification IDs for this user in this account context
        if business_id:
            # Business account context
            read_notification_ids = NotificationRead.objects.filter(
                user=user,
                business_id=business_id,
                account__isnull=True
            ).values_list('notification_id', flat=True)
        else:
            # Personal account context
            account_id = jwt_context.get('account_id')
            read_notification_ids = NotificationRead.objects.filter(
                user=user,
                account_id=account_id,
                business__isnull=True
            ).values_list('notification_id', flat=True)
        
        # Count unread personal notifications (only from when user joined)
        personal_unread = Notification.objects.filter(
            personal_query,
            created_at__gte=user.date_joined
        ).exclude(
            id__in=read_notification_ids
        ).exclude(
            notification_type__in=_types_this_build_cannot_open(info)
        ).count()
        
        # Count unread broadcast notifications (only from when user joined)
        broadcast_unread = Notification.objects.filter(
            is_broadcast=True,
            created_at__gte=user.date_joined
        ).exclude(
            id__in=read_notification_ids
        ).count()
        
        return personal_unread + broadcast_unread
    
    @login_required
    def resolve_fcm_device_tokens(self, info):
        """Get user's FCM device tokens"""
        user = info.context.user
        return FCMDeviceToken.objects.filter(user=user, is_active=True)


class MarkNotificationRead(graphene.Mutation):
    """Mark a notification as read"""
    class Arguments:
        notification_id = graphene.ID(required=True)
    
    success = graphene.Boolean()
    notification = graphene.Field(NotificationType)
    
    @login_required
    def mutate(self, info, notification_id):
        user = info.context.user
        
        try:
            notification = Notification.objects.get(id=notification_id)
            
            # Check access
            if not (notification.is_broadcast or notification.user == user):
                raise GraphQLError("You don't have permission to mark this notification as read")
            
            # Get current account context from JWT
            jwt_context = get_jwt_business_context_with_validation(info, required_permission=None)
            business_id = jwt_context.get('business_id')
            
            if business_id:
                # Business account context
                NotificationRead.objects.get_or_create(
                    notification=notification,
                    user=user,
                    business_id=business_id,
                    defaults={'account': None}
                )
            else:
                # Personal account context
                account_id = jwt_context.get('account_id')
                NotificationRead.objects.get_or_create(
                    notification=notification,
                    user=user,
                    account_id=account_id,
                    defaults={'business': None}
                )
            
            # Set is_read for response
            notification.is_read = True
            
            return MarkNotificationRead(success=True, notification=notification)
            
        except Notification.DoesNotExist:
            raise GraphQLError("Notification not found")


class MarkAllNotificationsRead(graphene.Mutation):
    """Mark all notifications as read for the user in current account context"""
    success = graphene.Boolean()
    marked_count = graphene.Int()
    
    @login_required
    def mutate(self, info):
        user = info.context.user
        
        # Get current account context from JWT
        jwt_context = get_jwt_business_context_with_validation(info, required_permission=None)
        business_id = jwt_context.get('business_id')
        account_type = jwt_context['account_type']
        
        # Get all read notification IDs for this user in this account context
        if business_id:
            # Business account context
            read_notification_ids = NotificationRead.objects.filter(
                user=user,
                business_id=business_id,
                account__isnull=True
            ).values_list('notification_id', flat=True)
        else:
            # Personal account context
            account_id = jwt_context.get('account_id')
            read_notification_ids = NotificationRead.objects.filter(
                user=user,
                account_id=account_id,
                business__isnull=True
            ).values_list('notification_id', flat=True)
        
        # Build query for personal notifications based on account context
        personal_query = Q(user=user, is_broadcast=False)
        
        if business_id:
            # Get business-specific notifications
            personal_query &= Q(business_id=business_id)
        else:
            # Get personal account notifications
            # Note: We only need to filter by user for personal accounts
            # The account field in Notification is used for specific account targeting
            personal_query &= Q(business__isnull=True)
        
        # Get personal unread notifications for this account context
        personal_unread = Notification.objects.filter(
            personal_query
        ).exclude(id__in=read_notification_ids)
        
        # Get broadcast unread notifications
        broadcast_unread = Notification.objects.filter(
            is_broadcast=True
        ).exclude(id__in=read_notification_ids)
        
        # Create read records for all unread notifications
        marked_count = 0
        
        for notification in personal_unread:
            if business_id:
                NotificationRead.objects.get_or_create(
                    notification=notification,
                    user=user,
                    business_id=business_id,
                    defaults={'account': None}
                )
            else:
                account_id = jwt_context.get('account_id')
                NotificationRead.objects.get_or_create(
                    notification=notification,
                    user=user,
                    account_id=account_id,
                    defaults={'business': None}
                )
            marked_count += 1
        
        for notification in broadcast_unread:
            if business_id:
                NotificationRead.objects.get_or_create(
                    notification=notification,
                    user=user,
                    business_id=business_id,
                    defaults={'account': None}
                )
            else:
                account_id = jwt_context.get('account_id')
                NotificationRead.objects.get_or_create(
                    notification=notification,
                    user=user,
                    account_id=account_id,
                    defaults={'business': None}
                )
            marked_count += 1
        
        return MarkAllNotificationsRead(success=True, marked_count=marked_count)


class UpdateNotificationPreferences(graphene.Mutation):
    """Update user's notification preferences"""
    class Arguments:
        push_enabled = graphene.Boolean(required=False)
        push_transactions = graphene.Boolean(required=False)
        push_p2p = graphene.Boolean(required=False)
        push_security = graphene.Boolean(required=False)
        push_promotions = graphene.Boolean(required=False)
        push_announcements = graphene.Boolean(required=False)
        push_fio_daily = graphene.Boolean(required=False)
        push_fio_updates = graphene.Boolean(required=False)
        in_app_enabled = graphene.Boolean(required=False)
        in_app_transactions = graphene.Boolean(required=False)
        in_app_p2p = graphene.Boolean(required=False)
        in_app_security = graphene.Boolean(required=False)
        in_app_promotions = graphene.Boolean(required=False)
        in_app_announcements = graphene.Boolean(required=False)
    
    success = graphene.Boolean()
    preferences = graphene.Field(NotificationPreferenceType)
    
    @login_required
    def mutate(self, info, **kwargs):
        user = info.context.user
        
        # Get or create preferences
        preferences, created = NotificationPreference.objects.get_or_create(
            user=user
        )
        
        # Update only provided fields
        for field, value in kwargs.items():
            if hasattr(preferences, field):
                setattr(preferences, field, value)
        
        preferences.save()
        
        return UpdateNotificationPreferences(
            success=True,
            preferences=preferences
        )


class CreateTestNotification(graphene.Mutation):
    """Create a test notification (for development/testing)"""
    class Arguments:
        notification_type = NotificationTypeEnum(required=True)
        title = graphene.String(required=True)
        message = graphene.String(required=True)
        is_broadcast = graphene.Boolean(required=False)
        broadcast_target = graphene.String(required=False)
    
    success = graphene.Boolean()
    notification = graphene.Field(NotificationType)
    
    @login_required
    def mutate(self, info, notification_type, title, message, is_broadcast=False, broadcast_target=None):
        user = info.context.user
        
        # Create notification
        notification_data = {
            'notification_type': notification_type,
            'title': title,
            'message': message,
            'is_broadcast': is_broadcast,
        }
        
        if is_broadcast:
            notification_data['broadcast_target'] = broadcast_target or 'all'
        else:
            notification_data['user'] = user
        
        notification = Notification.objects.create(**notification_data)
        
        return CreateTestNotification(
            success=True,
            notification=notification
        )


class RegisterFCMToken(graphene.Mutation):
    """Register an FCM device token for push notifications"""
    class Arguments:
        token = graphene.String(required=True)
        device_type = graphene.String(required=True)  # 'ios', 'android', 'web'
        device_id = graphene.String(required=True)
        device_name = graphene.String(required=False)
        app_version = graphene.String(required=False)
    
    success = graphene.Boolean()
    device_token = graphene.Field(FCMDeviceTokenType)
    
    @login_required
    def mutate(self, info, token, device_type, device_id, device_name=None, app_version=None):
        user = info.context.user
        
        # Validate device type
        if device_type not in ['ios', 'android', 'web']:
            raise GraphQLError("Invalid device_type. Must be 'ios', 'android', or 'web'")
        
        try:
            device_token = register_device_token(
                user=user,
                token=token,
                device_type=device_type,
                device_id=device_id,
                device_name=device_name,
                app_version=app_version,
                language=request_language(getattr(info.context, 'META', None)),
            )
            
            return RegisterFCMToken(success=True, device_token=device_token)
            
        except Exception as e:
            raise GraphQLError(f"Failed to register FCM token: {str(e)}")


class UnregisterFCMToken(graphene.Mutation):
    """Unregister an FCM device token"""
    class Arguments:
        device_id = graphene.String(required=True)
    
    success = graphene.Boolean()
    
    @login_required
    def mutate(self, info, device_id):
        user = info.context.user
        
        success = unregister_device_token(user, device_id)
        
        if not success:
            raise GraphQLError("Device token not found")
        
        return UnregisterFCMToken(success=True)


class SendTestPushNotification(graphene.Mutation):
    """Send a test push notification to the current user"""
    success = graphene.Boolean()
    sent_count = graphene.Int()
    failed_count = graphene.Int()
    
    @login_required
    def mutate(self, info):
        user = info.context.user
        
        result = send_test_push(user)
        
        return SendTestPushNotification(
            success=result.get('success', False),
            sent_count=result.get('sent', 0),
            failed_count=result.get('failed', 0)
        )


class Mutation(graphene.ObjectType):
    """Notification mutations"""
    mark_notification_read = MarkNotificationRead.Field()
    mark_all_notifications_read = MarkAllNotificationsRead.Field()
    update_notification_preferences = UpdateNotificationPreferences.Field()
    create_test_notification = CreateTestNotification.Field()
    register_fcm_token = RegisterFCMToken.Field()
    unregister_fcm_token = UnregisterFCMToken.Field()
    send_test_push_notification = SendTestPushNotification.Field()


# Schema to be included in main schema
schema = graphene.Schema(query=Query, mutation=Mutation)
