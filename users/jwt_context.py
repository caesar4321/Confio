"""
JWT Context Extraction Utilities

This module provides utilities to extract business context from JWT tokens
for GraphQL queries that should automatically use the user's active account context.
"""

import logging
from graphql_jwt.exceptions import PermissionDenied
from graphql import GraphQLError
from django.conf import settings

from .jwt import decode_access_token

logger = logging.getLogger(__name__)


def _should_log_jwt_context_details():
    return settings.DEBUG

# Role-based permission matrix - defines what each role can do
# This is a negative-check system: if not explicitly allowed here, it's denied
# Owners bypass this check and have all permissions
ROLE_PERMISSIONS = {
    'admin': {
        # Admin can do most things except delete business
        'accept_payments', 'view_transactions', 'view_balance', 'send_funds',
        'manage_employees', 'view_business_address', 'view_analytics',
        'edit_business_info', 'manage_bank_accounts', 'manage_p2p',
        'create_invoices', 'manage_invoices', 'export_data'
    },
    'manager': {
        # Manager has operational permissions but can't manage employees or edit business
        'accept_payments', 'view_transactions', 'view_balance', 'send_funds',
        'view_business_address', 'view_analytics', 'manage_bank_accounts',
        'manage_p2p', 'create_invoices', 'manage_invoices', 'export_data'
    },
    'cashier': {
        # Cashier can only handle payments and view necessary information
        'accept_payments', 'view_transactions', 'view_balance', 
        'create_invoices', 'view_business_address'
    }
}

def check_role_permission(role, permission):
    """
    Check if a role has a specific permission.
    Owners always return True, others use negative-check.
    
    Args:
        role: The employee role (owner, admin, manager, cashier)
        permission: The permission to check
        
    Returns:
        bool: True if allowed, False if denied
    """
    if role == 'owner':
        return True
    
    # Negative check - must be explicitly allowed
    allowed_permissions = ROLE_PERMISSIONS.get(role, set())
    return permission in allowed_permissions


def business_permission_is_current(user, business_id, permission):
    """Revalidate a stored business action without trusting an earlier JWT gate.

    Ownership is an Account relationship, not an employee role string.
    Delegates must still be active and their explicit revocations take priority
    over the role matrix, matching the preparation-time authorization rule.
    """
    from .models import Account
    from .models_employee import BusinessEmployee

    from security.service_holds import denied
    if denied(user.pk, business_id):
        return False
    if Account.objects.filter(
            user=user, business_id=business_id, account_type='business',
            deleted_at__isnull=True, business__deleted_at__isnull=True).exists():
        return True
    employee = BusinessEmployee.objects.filter(
        user=user, business_id=business_id, is_active=True,
        deleted_at__isnull=True, business__deleted_at__isnull=True).first()
    if employee is None:
        return False
    overrides = employee.permissions or {}
    if permission in overrides and not overrides[permission]:
        return False
    return check_role_permission(employee.role, permission)

# Actions that move money between the business and a BANK (fiat ramps) are
# the OWNER's alone. No employee role qualifies — `manage_bank_accounts`
# governs which payout methods are on file, not the authority to move funds
# out. Owners carry no BusinessEmployee row (they are authorized through
# Account ownership), so that row's existence is exactly the deny signal.
#
# Lives here, not in a single caller, because the rule has to hold on EVERY
# entry point: the GraphQL ramp mutations and the Guardarian REST proxy both
# create real off-ramp orders.
RAMP_OWNER_ONLY_MESSAGE = (
    'Solo el dueño del negocio puede recargar o retirar. '
    'Pide a quien administra la cuenta que lo haga.'
)


def is_business_employee(user, business_id) -> bool:
    """True when `user` acts on `business_id` as an EMPLOYEE rather than its
    owner. False for owners, personal accounts, and unresolvable input."""
    if not user or not business_id:
        return False
    try:
        from .models import Account
        from .models_employee import BusinessEmployee
        # OWNERSHIP FIRST. Every business creates a role='owner' employee row
        # for its owner, so "has an employee row" was true for all 58 owners
        # in production — and the ramp rule reads this as "not the owner" and
        # refused them with "solo el dueño puede recargar o retirar". Owners
        # were locked out of funding their own business, on both the GraphQL
        # ramps and the Guardarian REST path. The Account is the ownership
        # proof; the employee row is delegation.
        if Account.objects.filter(
                user=user, business_id=business_id,
                account_type='business', deleted_at__isnull=True).exists():
            return False
        return BusinessEmployee.objects.filter(
            user=user, business_id=business_id, deleted_at__isnull=True,
        ).exists()
    except Exception:  # noqa: BLE001 — a lookup failure must not grant access
        logger.exception('employee lookup failed for business %s', business_id)
        return True


def get_jwt_business_context_with_validation(info, required_permission=None, *, allow_smart=False):
    """
    A Cuenta inteligente context (account_type == 'smart') is REFUSED (None)
    unless the caller passes allow_smart=True: every flow that was not
    reviewed for it (P2P, payroll, presale, perps, ramps, Comprar, ...)
    denies by default. With allow_smart=True the context is returned only
    when the user owns that smart account row.

    Extract business context from JWT token and validate access through BusinessEmployee.
    This ensures that for business accounts, the user has proper access rights.
    
    Args:
        info: GraphQL info object
        required_permission: Optional permission to check (e.g., 'view_balance', 'accept_payments')
                           Pass None for read-only operations that don't require permission checks
    
    Returns:
        dict: Contains 'business_id', 'account_type', 'account_index', 'user_id', 'employee_record'
        None: If no valid JWT context found, access denied, or permission check fails
    """
    # Extract JWT context
    try:
        # Get the request from GraphQL info
        request = info.context
        if not hasattr(request, 'META'):
            if _should_log_jwt_context_details():
                logger.warning("No request META found in GraphQL context")
            return None
            
        # Get authorization header
        auth_header = request.META.get('HTTP_AUTHORIZATION', '')
        if not auth_header.startswith('JWT '):
            if _should_log_jwt_context_details():
                logger.debug("No JWT token found in Authorization header")
            return None
            
        # Extract token
        token = auth_header[4:]  # Remove 'JWT ' prefix
        
        # Decode JWT payload
        payload = decode_access_token(token)
        
        # Extract context information
        jwt_context = {
            'user_id': payload.get('user_id'),
            'account_type': payload.get('account_type', 'personal'),
            'account_index': payload.get('account_index', 0),
            'business_id': payload.get('business_id'),  # Will be None for personal accounts
        }
        
        if _should_log_jwt_context_details():
            logger.info("Extracted JWT context: %s", jwt_context)
            logger.info(
                "JWT business_id type: %s, value: %s",
                type(payload.get('business_id')),
                payload.get('business_id'),
            )
        
    except Exception as e:
        logger.error(f"Error extracting JWT business context: {str(e)}")
        return None
    
    if not jwt_context:
        return None
    
    # Get the authenticated user
    user = info.context.user
    if not user or not user.is_authenticated:
        return None

    
    from security.service_holds import denied
    if denied(user.pk, jwt_context.get('business_id')):
        return None
    if jwt_context['account_type'] == 'smart':
        if not allow_smart:
            return None
        from .models import Account
        try:
            smart_index = int(jwt_context.get('account_index') or 0)
        except (TypeError, ValueError):
            return None
        if jwt_context.get('business_id') or not Account.objects.filter(
                user=user, account_type='smart', account_index=smart_index,
                deleted_at__isnull=True).exists():
            logger.warning("User %s holds no smart account at index %s - access denied",
                           user.id, jwt_context.get('account_index'))
            return None
        return jwt_context
    if jwt_context['account_type'] not in ('personal', 'business'):
        # An account type this server does not know is never personal.
        return None

    # For business accounts, validate access through BusinessEmployee OR ownership
    if jwt_context['account_type'] == 'business' and jwt_context['business_id']:
        from .models_employee import BusinessEmployee
        from .models import Account
        
        biz_id = jwt_context['business_id']
        if _should_log_jwt_context_details():
            logger.info("Validating business access: user_id=%s, business_id=%s", user.id, biz_id)
        
        # OWNERSHIP FIRST, and proven by the Account — not by a role string.
        # BusinessEmployee.role is client-supplied delegation: an owner can
        # hand 'owner' to someone who owns nothing (making them permanently
        # irrevocable), and can demote their OWN row to cashier (locking
        # themselves out, because the employee row is found before any
        # ownership check ever runs). Both directions were live. The Account
        # is the authoritative proof of who owns this business, so it decides.
        is_account_owner = Account.objects.filter(
            user=user,
            business_id=biz_id,
            account_type='business',
            deleted_at__isnull=True,
        ).exists()

        # Check employee relationship
        # is_active is the deactivation signal — BusinessEmployee.deactivate()
        # sets it and does NOT soft-delete the row, so filtering on deleted_at
        # alone let a fired employee keep full business authority. This gate
        # guards 221 call sites across payments, payroll, send, conversion,
        # ramps and invites, so that was authority over every business money
        # movement, not just one flow.
        employee_record = BusinessEmployee.objects.filter(
            user=user,
            business_id=biz_id,
            is_active=True,
            deleted_at__isnull=True
        ).first()
        
        if employee_record:
            if _should_log_jwt_context_details():
                logger.info(
                    "Found employee record: role=%s, business_name=%s",
                    employee_record.role,
                    employee_record.business.name,
                )
            jwt_context['employee_record'] = employee_record
            # If a specific permission is required, check it
            if required_permission:
                # Account ownership grants unconditionally. Without this the
                # employee row preempts the ownership proof entirely: an owner
                # who set their own row to 'cashier' (UpdateBusinessEmployee
                # permits exactly that — it blocks only self-deactivation) was
                # evaluated as a cashier and denied payments, payroll,
                # transfers, conversions and P2P, while still owning the
                # business.
                allowed = is_account_owner or check_role_permission(
                    employee_record.role, required_permission)
                # Honour an explicit per-employee revocation. Previously only
                # the role matrix was consulted, so revoking send_funds on one
                # manager did nothing — their ROLE still said yes.
                #
                # Deny-only on purpose. This module's ROLE_PERMISSIONS and the
                # model's DEFAULT_PERMISSIONS are two different tables, so
                # deferring wholesale to employee_record.has_permission() would
                # silently change what 221 call sites permit. An explicit False
                # is unambiguous; an explicit True is left to the role matrix.
                # NEVER against the Account owner. check_role_permission
                # grants them everything unconditionally, so a False in their
                # permissions dict was historically inert. Honouring it turned
                # SetBusinessDelegatesByEmployee (payroll/schema.py, gated on
                # send_funds alone and accepting ANY employee row of the
                # business) into a privilege-revocation primitive: one manager
                # could lock the real owner out of every send_funds-gated
                # payment, payroll, transfer, conversion and P2P operation.
                #
                # Keyed on is_account_owner, NOT on role == 'owner'. The role
                # is delegation and the Account is ownership: keying on the
                # string both protected a non-owner delegate permanently and
                # failed to protect a real owner who had demoted their own row.
                overrides = employee_record.permissions or {}
                if (not is_account_owner
                        and required_permission in overrides
                        and not overrides[required_permission]):
                    logger.warning(
                        "User %s has an explicit revocation of '%s' for business %s",
                        user.id, required_permission, biz_id)
                    allowed = False
                if not allowed:
                    logger.warning(f"User {user.id} with role {employee_record.role} lacks permission '{required_permission}'")
                    return None
        else:
            # Allow business owners (have an Account record for this business)
            is_owner = Account.objects.filter(
                user=user,
                business_id=biz_id,
                account_type='business',
                deleted_at__isnull=True
            ).exists()
            if not is_owner:
                logger.warning(f"User {user.id} has no relation to business {biz_id} - access denied")
                return None
            if _should_log_jwt_context_details():
                logger.info("Ownership access granted for user %s to business %s", user.id, biz_id)
            # Owners bypass role permission checks
    
    return jwt_context

def require_business_context(info):
    """
    Extract business context and require that it's a business account.
    Also validates access through BusinessEmployee relation.
    
    Raises:
        PermissionDenied: If not a business account, no valid context, or no access
        
    Returns:
        dict: Business context with guaranteed business_id and employee_record
    """
    context = get_jwt_business_context_with_validation(info)
    
    if not context:
        raise PermissionDenied("Invalid or missing JWT token or no access to business")
        
    if context['account_type'] != 'business' or not context['business_id']:
        raise PermissionDenied("This query requires a business account context")
        
    return context

def get_user_business_id(info):
    """
    Get the business_id from JWT context if available.
    
    Returns:
        str: business_id if in business context
        None: if in personal context or no valid JWT
    """
    context = get_jwt_business_context_with_validation(info, required_permission=None)
    return context.get('business_id') if context else None

def validate_business_access(info, business_id):
    """
    Validate that the user has access to the specified business.
    Uses BusinessEmployee relation to verify access rights.
    
    Args:
        info: GraphQL info object
        business_id: Business ID to validate access for
        
    Returns:
        bool: True if user has access, False otherwise
    """
    try:
        user = info.context.user
        if not user.is_authenticated:
            return False
        
        from .models_employee import BusinessEmployee
        
        from security.service_holds import denied
        if denied(user.pk, business_id):
            return False
        # Check user's relationship to this business through BusinessEmployee
        employee_record = BusinessEmployee.objects.filter(
            user=user,
            business_id=business_id, is_active=True,
            deleted_at__isnull=True
        ).exists()
        
        return employee_record
            
    except Exception as e:
        logger.error(f"Error validating business access: {str(e)}")
        return False

def require_business_permission(info, permission):
    """
    Extract business context, validate access, and check specific permission.
    This is the main function to use in resolvers/mutations that need permission checking.
    
    Args:
        info: GraphQL info object
        permission: The permission required (e.g., 'accept_payments', 'manage_employees')
        
    Raises:
        PermissionDenied: If access denied or permission not granted
        
    Returns:
        dict: Business context with employee_record and verified permission
    """
    context = get_jwt_business_context_with_validation(info)
    
    if not context:
        raise PermissionDenied("Invalid JWT token or no access to business")
    
    if context['account_type'] != 'business':
        raise PermissionDenied("This operation requires a business account")
    
    employee_record = context.get('employee_record')
    if not employee_record:
        raise PermissionDenied("No employee record found")
    
    # Check permission using role-based negative check
    if not check_role_permission(employee_record.role, permission):
        raise PermissionDenied(f"Your role ({employee_record.role}) does not have permission to {permission}")
    
    return context


def resolve_account_for_write(info, *, account_id, expected_type=None):
    """Resolve an Account row for write operations with strict ownership checks.

    - If personal: must belong to the authenticated user.
    - If business: user must be owner or an employee with access via JWT context.
    - If expected_type is provided, enforce exact match.
    """
    try:
        from users.models import Account
        user = info.context.user
        if not user or not user.is_authenticated:
            raise GraphQLError("Not authenticated")

        acc = Account.objects.filter(id=account_id, deleted_at__isnull=True).first()
        if not acc:
            raise GraphQLError("Account not found")

        if expected_type and acc.account_type != expected_type:
            raise GraphQLError("Account type mismatch for operation")

        if acc.account_type == 'personal':
            if acc.user_id != user.id:
                raise GraphQLError("Unauthorized: personal account does not belong to user")
        elif acc.account_type == 'business':
            # Validate via JWT context (owner or employee)
            ctx = get_jwt_business_context_with_validation(info, required_permission=None)
            if not ctx or str(ctx.get('business_id') or '') != str(acc.business_id or ''):
                # Allow owners without employee record
                from users.models import Account as Acc
                is_owner = Acc.objects.filter(
                    user_id=user.id,
                    business_id=acc.business_id,
                    account_type='business',
                    deleted_at__isnull=True,
                ).exists()
                if not is_owner:
                    raise GraphQLError("Unauthorized: no access to business account")
        else:
            raise GraphQLError("Unsupported account type")

        return acc
    except GraphQLError:
        raise
    except Exception:
        logger.exception("Failed to resolve account for write")
        raise GraphQLError("Failed to resolve account for write")
