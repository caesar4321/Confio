"""
Firebase Cloud Messaging service for push notifications
"""
import os
import json
import logging
from typing import Dict, List, Optional, Any
from django.conf import settings
from django.utils import timezone
from datetime import datetime

import firebase_admin
from firebase_admin import credentials, messaging
from firebase_admin.exceptions import FirebaseError

from .models import FCMDeviceToken, NotificationPreference
from .fio_push import FACES, FACE_ROOT, presentation
from django.db import models, transaction

logger = logging.getLogger(__name__)

# Check Firebase initialization
def check_firebase_initialized():
    """Check if Firebase Admin SDK is already initialized"""
    try:
        # Check if already initialized
        firebase_admin.get_app()
        logger.info("Firebase Admin SDK already initialized")
        return True
    except ValueError:
        # Not initialized
        logger.error("Firebase Admin SDK not initialized. Please check config/settings.py")
        return False


# Check on module load
FIREBASE_INITIALIZED = check_firebase_initialized()


def send_push_notification(
    notification,
    additional_data: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """
    Send push notification for a Notification model instance
    
    Args:
        notification: Notification model instance
        additional_data: Additional data to include in the push
    
    Returns:
        Dict with send results
    """
    logger.info(f"send_push_notification called for notification {notification.id}, FIREBASE_INITIALIZED={FIREBASE_INITIALIZED}")
    
    if not FIREBASE_INITIALIZED:
        logger.error("Firebase not initialized. Skipping push notification.")
        return {'success': False, 'error': 'Firebase not initialized'}
    
    if notification.is_broadcast:
        return send_broadcast_push(notification, additional_data)
    elif notification.business:
        # If notification is for a business, send to all active employees of that business
        return send_business_push(notification, additional_data)
    else:
        return send_user_push(notification, additional_data)


def send_business_push(
    notification,
    additional_data: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """Send push notification to all employees of a business"""
    business = notification.business
    if not business:
        logger.warning(f"No business specified for notification {notification.id}")
        return {'success': False, 'error': 'No business specified'}
    
    logger.info(f"Sending business push notification for business {business.id} ({business.name})")
    
    # 1. Get all users associated with this business via BusinessEmployee model
    # This includes the owner (role='owner') and all employees (role='cashier', 'admin', 'manager')
    from users.models_employee import BusinessEmployee
    
    employee_records = BusinessEmployee.objects.filter(
        business=business,
        is_active=True,
        deleted_at__isnull=True
    ).select_related('user').distinct()
    
    valid_tokens = []
    
    for employee_record in employee_records:
        user = employee_record.user
        
        # Skip inactive users
        if not user.is_active:
            continue
        
        # Check user preferences
        try:
            prefs = user.notification_preferences
            if not prefs.push_enabled:
                continue
            
            # Check category-specific preferences
            if not should_send_push(prefs, notification.notification_type):
                continue
        except NotificationPreference.DoesNotExist:
            # No preferences = send by default
            pass
        
        # Get active tokens for this user
        user_tokens = FCMDeviceToken.objects.filter(
            user=user,
            is_active=True
        ).values_list('token', 'id')
        
        for token_data in user_tokens:
            valid_tokens.append(token_data)
        
    if not valid_tokens:
        logger.info(f"No valid employee tokens found for business {business.id}")
        return {'success': False, 'error': 'No valid employee tokens'}
        
    logger.info(f"Found {len(valid_tokens)} valid tokens for business {business.id}")
    
    # Prepare notification data
    push_data = prepare_push_data(notification, additional_data)
    
    # Send batch (badge count is tricky here since it's per user, 
    # we'll skip badge count for business broadcast for now or perform individual counts if critical. 
    # Given potentially many employees, individual queries might be slow. 
    # Let's send without badge count update for now, or just send 1 to indicate 'something new')
    
    return send_batch_notifications(
        tokens=valid_tokens,
        title=notification.title,
        body=notification.message,
        data=push_data,
        badge_count=None, 
        notification=notification
    )


def fio_push_allowed(prefs, notification):
    if notification.notification_type != 'SYSTEM' or getattr(notification, 'is_broadcast', False):
        return True
    data = getattr(notification, 'data', None)
    if not isinstance(data, dict) or data.get('transaction_id') or data.get('smart_account_event'):
        return True
    if data.get('type') == 'fio_alert':
        key = 'push_fio_daily' if data.get('fio_event') == 'digest' else 'push_fio_updates'
        return getattr(prefs, key, True)
    if data.get('type') == 'assistant_daily':
        return getattr(prefs, 'push_fio_daily', True)
    if data.get('type') in ('assistant_topic', 'fio_price') or (data.get('type') == 'whatsapp_link'
            and data.get('fio_event') in ('discount', 'result', 'negotiation')):
        return getattr(prefs, 'push_fio_updates', True)
    return True


def send_user_push(
    notification,
    additional_data: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """Send push notification to a specific user using batch send"""
    user = notification.user
    if not user:
        logger.warning(f"No user specified for notification {notification.id}")
        return {'success': False, 'error': 'No user specified'}
    
    logger.info(f"Sending push notification to user {user.id} for notification {notification.id}")
    
    # Check user preferences
    try:
        prefs = user.notification_preferences
        if not fio_push_allowed(prefs, notification):
            return {'success': False, 'error': 'Assistant update muted'}
        if not prefs.push_enabled:
            logger.info(f"Push notifications disabled for user {user.id}")
            return {'success': False, 'error': 'Push notifications disabled by user'}
        
        # Check category-specific preferences
        if not should_send_push(prefs, notification.notification_type):
            logger.info(f"Push notifications disabled for type {notification.notification_type} for user {user.id}")
            return {'success': False, 'error': 'Push notifications disabled for this type'}
    
    except NotificationPreference.DoesNotExist:
        # No preferences = send by default
        logger.info(f"No notification preferences found for user {user.id}, sending by default")
    
    # Get active FCM tokens for user with their IDs
    token_data = list(FCMDeviceToken.objects.filter(
        user=user,
        is_active=True
    ).values_list('token', 'id'))
    # A Futuros notice opens a screen only builds with Futuros have: never
    # to a device on an older build (same member, another phone).
    if notification.notification_type in MIN_BUILD_SETTING:
        token_data = _tokens_that_can_open(token_data, notification.notification_type)
    
    logger.info(f"Found {len(token_data)} active FCM tokens for user {user.id}")
    
    if not token_data:
        logger.warning(f"No active FCM tokens for user {user.id}")
        return {'success': False, 'error': 'No active FCM tokens'}
    
    # Prepare notification data
    push_data = prepare_push_data(notification, additional_data)
    
    # Get unread count for badge
    # Use the NotificationRead model to check unread notifications
    from .models import NotificationRead
    read_notification_ids = NotificationRead.objects.filter(
        user=user
    ).values_list('notification_id', flat=True)
    
    unread = user.notifications.exclude(id__in=read_notification_ids)
    unread_count = unread.count()

    # Use batch send for all tokens (even if just 1)
    logger.info(f"Sending push notification to {len(token_data)} tokens for notification {notification.id}")

    send = lambda tokens, badge: send_batch_notifications(  # noqa: E731
        tokens=tokens,
        title=notification.title,
        body=notification.message,
        data=push_data,
        badge_count=badge,
        notification=notification,
        channel_id=android_channel_for(notification.notification_type),
    )
    # An older build lists no notice it can't open (notifications/schema.py),
    # so its badge doesn't count them either.
    hidden = unread.filter(notification_type__in=list(MIN_BUILD_SETTING)).count()
    if not hidden:
        return send(token_data, unread_count)
    supported = set(token_data)
    for kind in MIN_BUILD_SETTING:
        supported &= set(_tokens_that_can_open(token_data, kind))
    older = [pair for pair in token_data if pair not in supported]
    results = [send(group, badge) for group, badge in
               ((list(supported), unread_count), (older, unread_count - hidden)) if group]
    if len(results) == 1:
        return results[0]
    first, second = results
    return {
        'success': first['success'] or second['success'],
        'sent': first['sent'] + second['sent'],
        'failed': first['failed'] + second['failed'],
        'errors': first['errors'] + second['errors'],
        'invalid_tokens': first['invalid_tokens'] + second['invalid_tokens'],
    }


MIN_BUILD_SETTING = {'PERPS_POSITION_UPDATE': 'PERPS_SHARE_MIN_APP_VERSION'}


def platform_can_open(kind: str, meta) -> bool:
    """Futuros notices open a screen the iOS app does not have (App Review
    3.1.5(iii)): the same platform gate the API applies."""
    if kind == 'PERPS_POSITION_UPDATE':
        from cusd_plus import perps_risk

        return perps_risk.platform_allowed(meta)
    return True


def _tokens_that_can_open(token_data, kind: str):
    """Tokens on a build that has the notice's screen, on a platform that offers it."""
    devices = dict(FCMDeviceToken.objects.filter(id__in=[i for _t, i in token_data])
                   .values_list('id', 'device_type'))
    return [(t, i) for t, i in _tokens_on_builds(token_data, MIN_BUILD_SETTING[kind])
            if platform_can_open(kind, {'HTTP_X_CONFIO_PLATFORM': devices.get(i) or ''})]


def _tokens_on_builds(token_data, setting: str):
    """(token, id) pairs whose device last reported a build at or above `setting`."""
    from users.paid_offers import _at_least

    versions = dict(FCMDeviceToken.objects.filter(id__in=[i for _t, i in token_data])
                    .values_list('id', 'app_version'))
    return [(t, i) for t, i in token_data
            if _at_least({'HTTP_X_CONFIO_VERSION': versions.get(i) or ''}, setting)]


def send_broadcast_push(
    notification,
    additional_data: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """Send broadcast push notification to multiple users using batch send"""
    tokens_query = FCMDeviceToken.objects.filter(is_active=True)
    
    # Filter by target audience
    if notification.broadcast_target == 'verified':
        tokens_query = tokens_query.filter(user__is_verified=True)
    elif notification.broadcast_target == 'business':
        tokens_query = tokens_query.filter(
            user__business_accounts__isnull=False
        ).distinct()
    
    # Check preferences for each user
    valid_tokens = []
    for token in tokens_query.select_related('user'):
        try:
            prefs = token.user.notification_preferences
            if prefs.push_enabled and prefs.push_announcements:
                valid_tokens.append((token.token, token.id))
        except NotificationPreference.DoesNotExist:
            # No preferences = send by default
            valid_tokens.append((token.token, token.id))
    
    if not valid_tokens:
        return {'success': False, 'error': 'No valid tokens for broadcast'}
    
    # Prepare notification data
    push_data = prepare_push_data(notification, additional_data)
    
    # Use batch send for all tokens
    return send_batch_notifications(
        tokens=valid_tokens,
        title=notification.title,
        body=notification.message,
        data=push_data,
        badge_count=None,  # No badge for broadcasts
        notification=notification,
        channel_id='announcements'
    )


def android_channel_for(notification_type) -> str:
    """Comunidad gets its own Android channel, so a member can silence it in
    system settings without losing their money notifications. An app version
    without that channel falls back to the default one."""
    return 'community' if str(notification_type or '').startswith('COMMUNITY_') else 'default'


def send_batch_notifications(
    tokens: List[tuple],
    title: str,
    body: str,
    data: Dict[str, str],
    badge_count: Optional[int] = None,
    notification = None,
    channel_id: str = 'default'
) -> Dict[str, Any]:
    """Sends in each phone's app language: Spanish as written, Brazilian
    Portuguese through notifications.i18n for phones registered in 'pt'.
    Pushes on the Comunidad and messages channels carry people's own words
    and always go out as written."""
    from .i18n import VERBATIM_CHANNELS, normalize_language, translate

    try:
        languages = dict(FCMDeviceToken.objects.filter(id__in=[t[1] for t in tokens if t[1] is not None])
                         .values_list('id', 'language'))
    except Exception:  # noqa: BLE001 - unknown language: Spanish, as before
        logger.warning('push: token languages unavailable', exc_info=True)
        languages = {}
    groups: Dict[str, List[tuple]] = {}
    for token in tokens:
        groups.setdefault(normalize_language(languages.get(token[1], '')), []).append(token)

    if 'fio_face' in data:
        data = {k: v for k, v in data.items() if k != 'fio_face'}

    def deliver(group, language):
        push_data = data
        fio = None if channel_id != 'default' or getattr(notification, 'is_broadcast', False) else (
            presentation(data, title, body, language)
        )
        if fio:
            push_data = {**data, 'fio_face': fio.face}
        push_title = fio.title if fio else translate(title, language)
        push_body = translate(fio.body if fio else body, language)
        return _send_batch_notifications_in_language(
            group, push_title, push_body, push_data, badge_count, notification, channel_id,
        )

    if channel_id in VERBATIM_CHANNELS:
        return _send_batch_notifications_in_language(tokens, title, body, data, badge_count, notification, channel_id)
    if len(groups) <= 1 and 'pt' not in groups:
        return deliver(tokens, 'es')

    combined = {'success': False, 'sent': 0, 'failed': 0, 'errors': [], 'invalid_tokens': []}
    for language, group in groups.items():
        result = deliver(group, language)
        combined['sent'] += result.get('sent', 0)
        combined['failed'] += result.get('failed', 0)
        combined['errors'] += result.get('errors', [])
        combined['invalid_tokens'] += result.get('invalid_tokens', [])
        combined['success'] = combined['success'] or bool(result.get('success'))
        for key, value in result.items():
            combined.setdefault(key, value)
    return combined


def _send_batch_notifications_in_language(
    tokens: List[tuple],
    title: str,
    body: str,
    data: Dict[str, str],
    badge_count: Optional[int] = None,
    notification = None,
    channel_id: str = 'default'
) -> Dict[str, Any]:
    """
    Send notifications using FCM batch send (multicast)
    
    Args:
        tokens: List of (token, token_id) tuples
        title: Notification title
        body: Notification body
        data: Notification data payload
        badge_count: Badge count for iOS/Android
        notification: Notification model instance (optional)
        channel_id: Android notification channel
    
    Returns:
        Dict with send results
    """
    results = {
        'success': False,
        'sent': 0,
        'failed': 0,
        'errors': [],
        'invalid_tokens': []
    }
    
    # Split tokens into batches of 500 (FCM limit)
    for i in range(0, len(tokens), 500):
        batch_tokens = tokens[i:i+500]
        tokens_only = [t[0] for t in batch_tokens]
        
        # Only the server-selected, public asset name travels to either device.
        face = data.get('fio_face')
        image = f'{FACE_ROOT}{face}.png' if face in FACES else None
        # Build Android config
        android_notification = messaging.AndroidNotification(
            title=title,
            body=body,
            sound='default',
            channel_id=channel_id,
            image=image,
            # Add tag to prevent duplicate notifications
            tag=f"notification_{notification.id if notification else 'broadcast'}"
        )
        
        if badge_count is not None:
            android_notification.notification_count = badge_count
        
        android_config = messaging.AndroidConfig(
            priority='high',
            notification=android_notification,
            data=data,
            # Collapse key to replace old notifications with same key
            collapse_key=f"notification_{notification.id if notification else 'broadcast'}"
        )
        
        # Build iOS config
        aps = messaging.Aps(
            alert=messaging.ApsAlert(
                title=title,
                body=body
            ),
            sound='default',
            content_available=True,
            mutable_content=True if image else None,
        )
        
        if badge_count is not None:
            aps.badge = badge_count
        
        apns_config = messaging.APNSConfig(
            payload=messaging.APNSPayload(aps=aps),
            headers={
                'apns-priority': '10',
                'apns-push-type': 'alert',
                'apns-topic': 'com.Confio.Confio',  # Your iOS bundle ID
                'apns-expiration': '0'  # Deliver immediately
            }
        )
        
        # Create individual messages for send_each
        messages = []
        logger.info(f"Creating messages for {len(batch_tokens)} tokens in batch")
        
        # Generate a unique message ID for this notification
        import uuid
        message_id = str(uuid.uuid4())
        
        for idx, (token_str, token_id) in enumerate(batch_tokens):
            logger.info(f"Creating message {idx+1} for token ID {token_id}")
            
            # Add message ID to data to help with deduplication
            message_data = data.copy()
            message_data['message_id'] = message_id
            
            # Log the exact message being sent
            logger.info(f"Message data for token {token_id}: {message_data}")
            
            message = messaging.Message(
                notification=messaging.Notification(
                    title=title,
                    body=body
                ),
                data=message_data,
                token=token_str,
                android=android_config,
                apns=apns_config
            )
            messages.append(message)
        
        logger.info(f"Total messages to send: {len(messages)}")
        
        try:
            # Use send_each instead of send_multicast
            batch_response = messaging.send_each(messages)
            results['sent'] += batch_response.success_count
            results['failed'] += batch_response.failure_count
            results['success'] = results['sent'] > 0

            successful_token_ids = [
                batch_tokens[idx][1]
                for idx, response in enumerate(batch_response.responses)
                if response.success
            ]

            if successful_token_ids:
                success_time = timezone.now()
                # Successful delivery means the token is still reachable.
                FCMDeviceToken.objects.filter(id__in=successful_token_ids).update(
                    last_used=success_time,
                    failure_count=0,
                    last_failure=None,
                    last_failure_reason='',
                    is_active=True,
                )
            
            # Handle individual response errors
            for idx, response in enumerate(batch_response.responses):
                if not response.success:
                    token_id = batch_tokens[idx][1]
                    handle_fcm_error(response, token_id, results)
            
            logger.info(f"Batch send completed: {batch_response.success_count} sent, {batch_response.failure_count} failed")
            
        except FirebaseError as e:
            logger.error(f"Firebase error in batch send: {e}")
            results['errors'].append(str(e))
            results['failed'] += len(batch_tokens)
        
        except Exception as e:
            logger.error(f"Unexpected error in batch send: {e}")
            results['errors'].append(str(e))
            results['failed'] += len(batch_tokens)
    
    # Mark notification as sent if any succeeded
    if notification and results['sent'] > 0:
        notification.push_sent = True
        notification.push_sent_at = timezone.now()
        notification.save(update_fields=['push_sent', 'push_sent_at'])
    
    return results


def handle_fcm_error(response, token_id: int, results: Dict[str, Any]):
    """
    Handle FCM send response errors and update token status
    
    Args:
        response: FCM send response
        token_id: Database ID of the FCM token
        results: Results dict to update
    """
    if not response.exception:
        return
    
    error = response.exception
    error_code = getattr(error, 'code', None)
    error_text = str(error)
    error_text_lower = error_text.lower()
    
    # Determine if token should be removed based on error type
    should_remove = False
    reason = error_text

    # Oversized payloads are server-side bugs, not token-health issues.
    if 'message is too big' in error_text_lower or 'payload size limit exceeded' in error_text_lower:
        logger.error(f"Oversized FCM payload for token ID {token_id}: {error}")
        results['errors'].append(error_text)
        return
    
    if isinstance(error, messaging.UnregisteredError):
        # Device token is no longer registered
        should_remove = True
        reason = "Device token unregistered"
        logger.warning(f"Unregistered token ID {token_id}: {error}")
    
    elif isinstance(error, messaging.SenderIdMismatchError):
        # Wrong sender ID - token belongs to different app
        should_remove = True
        reason = "Sender ID mismatch"
        logger.error(f"Sender ID mismatch for token ID {token_id}: {error}")
    
    elif error_code in ['invalid-registration-token', 'registration-token-not-registered']:
        # Invalid token format or not registered
        should_remove = True
        reason = f"Invalid token: {error_code}"
        logger.warning(f"Invalid token ID {token_id}: {error}")
    
    elif error_code == 'invalid-argument':
        # Bad token format
        should_remove = True
        reason = "Invalid token format"
        logger.error(f"Invalid argument for token ID {token_id}: {error}")
    
    elif error_code in ['authentication-error', 'invalid-apns-credentials']:
        # Server configuration issue, not token issue
        logger.error(f"Server configuration error: {error}")
        reason = f"Server error: {error_code}"
    
    elif error_code == 'quota-exceeded':
        # Rate limit hit
        logger.warning(f"Quota exceeded: {error}")
        reason = "Rate limit exceeded"
    
    elif error_code == 'unavailable':
        # Temporary server error
        logger.warning(f"FCM temporarily unavailable: {error}")
        reason = "Service temporarily unavailable"
    
    else:
        # Other errors - increment failure count but don't remove
        logger.error(f"FCM error for token ID {token_id}: {error}")
    
    if should_remove:
        # Immediately deactivate invalid tokens
        FCMDeviceToken.objects.filter(id=token_id).update(
            is_active=False,
            last_failure=timezone.now(),
            last_failure_reason=reason
        )
        results['invalid_tokens'].append(token_id)
        logger.info(f"Deactivated invalid token ID {token_id}: {reason}")
    else:
        # Increment failure count for temporary errors
        token = FCMDeviceToken.objects.get(id=token_id)
        token.mark_failure(reason)
        
        # If token has too many failures, it will be auto-deactivated
        if not token.is_active:
            results['invalid_tokens'].append(token_id)


def prepare_push_data(notification, additional_data: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    """Prepare data payload for push notification"""
    # FCM data payload must have string values
    data = {
        'notification_id': str(notification.id),
        'notification_type': notification.notification_type,
        'created_at': notification.created_at.isoformat(),
    }
    
    # Add account context for proper routing
    if notification.business:
        data['account_context'] = 'business'
        data['business_id'] = str(notification.business.id)
        data['business_name'] = notification.business.name
    elif notification.account:
        data['account_context'] = 'personal'
        data['account_id'] = str(notification.account.id)
        data['account_type'] = notification.account.account_type
        data['account_index'] = str(notification.account.account_index)
    else:
        # Default to personal account for user-level notifications
        data['account_context'] = 'personal'
        data['account_type'] = 'personal'
        data['account_index'] = '0'
    
    # Add notification data if it exists
    if notification.data:
        for key, value in notification.data.items():
            data[f'data_{key}'] = str(value)
    
    # Add related object info
    if notification.related_object_type:
        data['related_type'] = notification.related_object_type
    if notification.related_object_id:
        data['related_id'] = str(notification.related_object_id)
    
    # Add action URL
    if notification.action_url:
        data['action_url'] = notification.action_url
    
    # Add additional data
    if additional_data:
        for key, value in additional_data.items():
            data[f'extra_{key}'] = str(value)
    
    return data


def should_send_push(prefs: NotificationPreference, notification_type: str) -> bool:
    """Check if push should be sent based on preferences and notification type"""
    if not prefs.push_enabled:
        return False
    
    # Map notification types to preference fields
    category_map = {
        'SEND': 'push_transactions',
        'PAYMENT': 'push_transactions',
        'P2P': 'push_p2p',
        'CONVERSION': 'push_transactions',
        'USDC': 'push_transactions',
        'SECURITY': 'push_security',
        'PROMOTION': 'push_promotions',
        'ANNOUNCEMENT': 'push_announcements',
        'BUSINESS': 'push_transactions',
        'MARKETPLACE': 'push_transactions',  # Comprar order updates are money movements
        'PERPS': 'push_transactions',  # Futuros: the member's own positions
        'ACHIEVEMENT': 'push_promotions',  # Achievements under promotions
    }
    
    for prefix, pref_field in category_map.items():
        if notification_type.startswith(prefix):
            return getattr(prefs, pref_field, True)
    
    # Default to True for unknown types
    return True


def register_device_token(
    user,
    token: str,
    device_type: str,
    device_id: str,
    device_name: Optional[str] = None,
    app_version: Optional[str] = None,
    language: str = '',
) -> FCMDeviceToken:
    """
    Register or update an FCM device token
    
    Multiple users can share the same FCM token (e.g., when users switch accounts on the same device).
    The unique constraint is on (user, token) combination.
    
    Args:
        user: User instance
        token: FCM token
        device_type: 'ios', 'android', or 'web'
        device_id: Unique device identifier
        device_name: Device model/name
        app_version: App version
        language: The app's language ('es'/'pt'), from the X-Confio-Language header; '' if not sent
    
    Returns:
        FCMDeviceToken instance
    """
    # Serialize registrations for one user. Older app versions can issue
    # overlapping registration mutations during startup, and update_or_create
    # alone can race when the (user, token) row does not exist yet.
    with transaction.atomic():
        user.__class__.objects.select_for_update().only('pk').get(pk=user.pk)
        registration_time = timezone.now()

        old_tokens = FCMDeviceToken.objects.filter(
            user=user,
            device_id=device_id,
        ).exclude(token=token)
        deactivated_count = old_tokens.update(
            is_active=False,
            updated_at=registration_time,
        )
        if deactivated_count:
            logger.info(
                f"Deactivating {deactivated_count} old tokens for user {user.id}"
            )

        device_token, created = FCMDeviceToken.objects.update_or_create(
            user=user,
            token=token,
            defaults={
                'device_type': device_type,
                'device_id': device_id,
                'device_name': device_name or '',
                'app_version': app_version or '',
                'language': language or '',
                'is_active': True,
                'last_used': registration_time,
                'failure_count': 0,
                'last_failure': None,
                'last_failure_reason': '',
            },
        )
    
    logger.info(f"FCM token {'created' if created else 'updated'} for user {user.id}, token ID {device_token.id}")
    
    # Check if other users are using this token
    other_users_count = FCMDeviceToken.objects.filter(
        token=token,
        is_active=True
    ).exclude(user=user).count()
    
    if other_users_count > 0:
        logger.info(f"Token is shared with {other_users_count} other active user(s)")
    
    return device_token


def unregister_device_token(user, device_id: str) -> bool:
    """
    Unregister an FCM device token
    
    Args:
        user: User instance
        device_id: Device identifier
    
    Returns:
        True if token was found and deactivated
    """
    updated = FCMDeviceToken.objects.filter(
        user=user,
        device_id=device_id
    ).update(
        is_active=False,
        updated_at=timezone.now()
    )
    
    return updated > 0


def send_test_push(user) -> Dict[str, Any]:
    """Send a test push notification to user"""
    from .models import NotificationType as NotificationTypeChoices
    from .utils import create_notification
    
    # Create a test notification
    notification = create_notification(
        user=user,
        notification_type=NotificationTypeChoices.SYSTEM,
        title="Test Notification",
        message="This is a test push notification from Confío",
        data={'test': True, 'timestamp': timezone.now().isoformat()},
        send_push=False  # We'll send it manually
    )
    
    # Send push
    result = send_push_notification(notification)
    
    return result
