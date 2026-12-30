"""Read-only admin aggregates. Cohort statuses reflect query time, not historical snapshots."""
from datetime import timedelta, timezone

from django.db.models import Count, Q, Sum
from django.utils.timezone import is_naive, now


def _weeks(end, rows, fields, stamp='created_at'):
    """Two adjacent half-open 168h windows. Never select individual rows."""
    if is_naive(end):
        raise ValueError('Expected aware cutoff')
    end = end.astimezone(timezone.utc)
    result = {key: [] for key in fields}
    week = timedelta(days=7)
    for stop in (end - week, end):
        subset = rows.filter(**{stamp + '__gte': stop - week, stamp + '__lt': stop})
        totals = subset.order_by().aggregate(**{f'm{i}': v for i, v in enumerate(fields.values())})
        for i, key in enumerate(fields):
            value = totals[f'm{i}']
            result[key].append(float(value) if value is not None and not isinstance(value, int) else value)
    return result


def community(end):
    from inbox.models import CommunityActivityShare, CommunityComment, CommunityFollow, DirectMessage, Tip
    from teams.models import TeamMembership

    result = {}
    for model, label, users, actor, stamp in (
        (CommunityActivityShare, 'Activity shares', 'Sharers', 'user_id', 'created_at'),
        (CommunityComment, 'Comments', 'Commenters', 'author_id', 'created_at'),
        (CommunityFollow, 'Follows', 'Followers', 'follower_id', 'created_at'),
        (DirectMessage, 'Direct messages', 'Message senders', 'sender_id', 'created_at'),
        (TeamMembership, 'Team joins', 'Team joiners', 'user_id', 'joined_at'),
    ):
        result.update(_weeks(end, model.objects, {label: Count('pk'), users: Count(actor, distinct=True)}, stamp))
    result.update(_weeks(end, Tip.objects.filter(status='confirmed'), {
        'Tips created now confirmed': Count('pk'), 'Confirmed tip senders': Count('sender_id', distinct=True),
    }))
    return result


def comprar(end):
    from marketplace.models import MarketplaceFeeLedger, MarketplaceInterest, Order, Product

    result = _weeks(end, MarketplaceInterest.objects, {
        'New interest records': Count('pk'), 'Interested users': Count('user_id', distinct=True),
        'New interest now seller or both': Count('pk', filter=Q(role__in=('seller', 'both'))),
    })
    result.update(_weeks(end, Order.objects, {
        'Orders created incl drafts': Count('pk'),
        'Created now draft': Count('pk', filter=Q(status='draft')),
        'Created now cancelled': Count('pk', filter=Q(status='cancelled')),
        'Created now refunded': Count('pk', filter=Q(status='refunded')),
    }))
    result.update(_weeks(end, MarketplaceFeeLedger.objects, {
        'Ledger releases': Count('pk'), 'Released gross USD': Sum('gross_usd', default=0),
        'Released fees USD': Sum('fee_usd', default=0),
    }, 'released_at'))
    visible = Product.objects.filter(deleted_at=None, status='active', stock__gt=0,
                                     store__deleted_at=None, store__status='active')
    result['Visible products now'] = [None, visible.count()]
    result['Stores with stock now'] = [None, visible.order_by().values('store_id').distinct().count()]
    result['Disputed orders now'] = [None, Order.objects.filter(status='disputed').count()]
    return result


def ops(end):
    from blockchain.models import SponsoredBatch
    from cusd_plus.metrics import SPONSOR_FAILURE_STATUSES
    from notifications.models import Notification
    from presale.models import PresalePurchase
    from security.models import IdentityVerification

    unresolved = Q(status__in=('signed', 'sent'))
    result = _weeks(end, SponsoredBatch.objects, {
        'Sponsored batches created': Count('pk'),
        'Created batches now failed': Count('pk', filter=Q(status__in=SPONSOR_FAILURE_STATUSES)),
        'Created batches now unresolved': Count('pk', filter=unresolved),
        'Created batches now confirmed': Count('pk', filter=Q(status='confirmed')),
    })
    result['Unresolved batches now'] = [None, SponsoredBatch.objects.filter(unresolved).count()]
    docs = IdentityVerification.all_documents
    result.update(_weeks(end, docs, {'Verification records created': Count('pk')}))
    review = docs.filter(status='pending', risk_factors__didit__raw_status__iexact='in review')
    result['Verifications in review now'] = [None, review.count()]
    result.update(_weeks(end, Notification.objects, {
        'Notifications created': Count('pk'),
        'Created with push marked sent': Count('pk', filter=Q(push_sent=True)),
    }))
    result.update(_weeks(end, PresalePurchase.objects.filter(status='completed'), {
        'Presale completions': Count('pk'), 'Presale buyers': Count('user_id', distinct=True),
    }, 'completed_at'))
    return result


def archive(end):
    from achievements.models import ReferralWithdrawalLog
    from blockchain.models import Balance
    from conversion.models import Conversion
    from p2p_exchange.models import P2PDispute

    result = _weeks(end, P2PDispute.objects, {'P2P disputes opened': Count('pk')}, 'opened_at')
    open_cases = P2PDispute.objects.filter(status__in=('OPEN', 'UNDER_REVIEW', 'ESCALATED'))
    result['P2P open incl escalated now'] = [None, open_cases.count()]
    result.update(_weeks(end, ReferralWithdrawalLog.objects, {'Reward withdrawal logs': Count('pk')}))
    result.update(_weeks(end, Conversion.objects.filter(status='COMPLETED'), {
        'USDC to cUSD completions': Count('pk', filter=Q(conversion_type='usdc_to_cusd')),
        'cUSD to USDC completions': Count('pk', filter=Q(conversion_type='cusd_to_usdc')),
    }, 'completed_at'))
    stale = Q(is_stale=True) | Q(last_synced__lt=now() - timedelta(days=1))
    result['Cached balances now'] = [None, Balance.objects.count()]
    result['Stale balances now'] = [None, Balance.objects.filter(stale).count()]
    return result
