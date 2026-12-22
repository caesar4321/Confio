from graphql_jwt.utils import jwt_encode, jwt_decode
from graphql_jwt.exceptions import PermissionDenied
from graphql_jwt.shortcuts import create_refresh_token
from datetime import datetime, timedelta
import logging
from django.contrib.auth import get_user_model

logger = logging.getLogger(__name__)

def loggable(value):
    """A client-chosen value for a log line; long ones (a token sent in the wrong field) are withheld."""
    return value if len(str(value)) <= 64 else '[long value]'


def jwt_decode_handler_with_version_check(token, context=None):
    """Custom JWT decode handler that validates token version"""
    # First decode the token normally
    payload = jwt_decode(token)

    # Verify the auth_token_version
    user_id = payload.get('user_id')
    token_version = payload.get('auth_token_version')

    if not user_id:
        logger.error("No user_id in token payload")
        raise PermissionDenied('Invalid token payload: missing user_id')

    if token_version is None:
        logger.error("No auth_token_version in token payload")
        raise PermissionDenied('Invalid token payload: missing auth_token_version')

    User = get_user_model()
    try:
        user = User.objects.get(id=user_id)
        logger.info(f"Token decode - User: id={user.id}, token_version={token_version}, db_version={user.auth_token_version}")
    except User.DoesNotExist:
        logger.error(f"User not found: id={user_id}")
        raise PermissionDenied('User not found')

    if not user.is_active or user.deleted_at is not None:
        logger.error(f"User is inactive or deleted: id={user_id}")
        raise PermissionDenied('User account is inactive')

    if user.auth_token_version != token_version:
        logger.error(f"Token version mismatch: token={token_version}, user={user.auth_token_version}")
        raise PermissionDenied('Token has been invalidated')

    logger.info("Token version verification successful")
    return payload

def jwt_payload_handler(*args, **kwargs):
    """Add auth_token_version and account context to the JWT payload
    
    This function supports both old and new versions of django-graphql-jwt:
    - Old version: only passes user as argument
    - New version: passes user and context as arguments
    """
    # Handle both calling conventions
    if len(args) == 1:
        user = args[0]
        context = kwargs.get('context', None)
    elif len(args) == 2:
        user = args[0]
        context = args[1]
    else:
        raise ValueError("jwt_payload_handler expects 1 or 2 positional arguments")
    logger.info(f"jwt_payload_handler called with user: id={user.id}, auth_token_version={getattr(user, 'auth_token_version', None)}")
    
    # Ensure user has auth_token_version
    if not hasattr(user, 'auth_token_version'):
        user.auth_token_version = 1
        user.save()
        logger.info(f"Set initial auth_token_version for user: {user.id}")
    
    # Get user ID and username
    user_id = user.id
    username = user.get_username()
    auth_token_version = user.auth_token_version
    
    # Get active account context from request if available
    account_type = 'personal'
    account_index = 0
    business_id = None
    
    if context and hasattr(context, 'active_account_type'):
        account_type = context.active_account_type
        account_index = context.active_account_index
        
        # Check if business_id is directly provided in context (for employee access)
        if hasattr(context, 'active_business_id') and context.active_business_id:
            business_id = str(context.active_business_id)
            logger.info(f"Using business_id from context: {loggable(business_id)}")
        # If it's a business account and no business_id provided, get it from the account
        elif account_type == 'business':
            try:
                from users.models import Account
                account = Account.objects.get(
                    user=user,
                    account_type='business',
                    account_index=account_index
                )
                if account.business:
                    business_id = str(account.business.id)
            except Account.DoesNotExist:
                logger.warning(f"Business account not found for user {user_id} with index {account_index}")
    
    if account_type == 'smart':
        # Cuenta inteligente: issued only for an account this user owns. A
        # refresh after the account passed to someone else (or a client that
        # merely asks) falls back to the personal context, never to a smart
        # context the user does not hold.
        business_id = None
        from smart_account.context import owned_smart_account
        try:
            owned = owned_smart_account(user, int(account_index or 0))
        except (TypeError, ValueError):
            owned = None
        if owned is None:
            account_type, account_index = 'personal', 0

    logger.info(f"Account context - type: {loggable(account_type)}, index: {account_index}, business_id: {loggable(business_id)}")
    
    # Get current timestamp
    now = datetime.utcnow()
    
    # Create the payload with all required fields
    payload = {
        'user_id': user_id,
        'username': username,
        'origIat': int(now.timestamp()),  # Convert to timestamp
        'auth_token_version': auth_token_version,
        'exp': int((now + timedelta(hours=1)).timestamp()),  # 1 hour for access token
        'type': 'access',  # Indicate this is an access token
        # Account context fields
        'account_type': account_type,
        'account_index': account_index,
        'business_id': business_id  # Will be None for personal accounts
    }
    return payload


# Wrapper function for backward compatibility with older django-graphql-jwt versions
def jwt_payload_handler_legacy(user):
    """Legacy version that only accepts user argument"""
    return jwt_payload_handler(user, context=None)

def refresh_token_payload_handler(user, account_type='personal', account_index=0, business_id=None):
    """Generate a refresh token payload with longer expiration and account context"""
    now = datetime.utcnow()
    payload = {
        'user_id': user.id,
        'username': user.get_username(),
        'origIat': int(now.timestamp()),
        'auth_token_version': user.auth_token_version,
        'exp': int((now + timedelta(days=365)).timestamp()),  # 1 year for refresh token
        'type': 'refresh',  # Indicate this is a refresh token
        # Account context fields
        'account_type': account_type,
        'account_index': account_index,
        'business_id': business_id
    }
    return payload

def verify_auth_token_version(token):
    """Verify that the token's auth_token_version matches the user's current version"""
    try:
        payload = jwt_decode(token)
        
        user_id = payload.get('user_id')
        token_version = payload.get('auth_token_version')
        
        if not user_id:
            logger.error("No user_id in token payload")
            raise PermissionDenied('Invalid token payload: missing user_id')
            
        if not token_version:
            logger.error("No auth_token_version in token payload")
            raise PermissionDenied('Invalid token payload: missing auth_token_version')
            
        User = get_user_model()
        try:
            user = User.objects.get(id=user_id)
        except User.DoesNotExist:
            logger.error(f"User not found: id={user_id}")
            raise PermissionDenied('User not found')

        if not user.is_active or user.deleted_at is not None:
            logger.error(f"User is inactive or deleted: id={user_id}")
            raise PermissionDenied('User account is inactive')
            
        if user.auth_token_version != token_version:
            logger.error(f"Token version mismatch: token={token_version}, user={user.auth_token_version}")
            raise PermissionDenied('Token version mismatch')
            
        return payload
        
    except Exception as e:
        logger.error(f"Token verification failed: {str(e)}")
        raise PermissionDenied(str(e)) 
