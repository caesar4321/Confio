"""Read-only weekly dashboard comparisons. Never combine provider flows with Movido."""
from datetime import timedelta
from decimal import Decimal

from django.db.models import Count, Q, Sum



def _bounds(end):
    if end.utcoffset() is None:
        raise ValueError("An aware cutoff is required")
    return end - timedelta(days=14), end - timedelta(days=7), end


def _pair(query, date, bounds, measures):
    """Each aggregate gets two disjoint half-open windows in one query."""
    start, mid, end = bounds
    rows = query.order_by().filter(**{date + '__gte': start, date + '__lt': end})
    cuts = (Q(**{date + '__lt': mid}), Q(**{date + '__gte': mid}))
    result = rows.aggregate(**{f'm{i}_{j}': measure(cut)
                               for i, measure in enumerate(measures.values())
                               for j, cut in enumerate(cuts)})
    return {key: [result[f'm{i}_0'], result[f'm{i}_1']] for i, key in enumerate(measures)}


def money(end):
    from conversion.models import CusdFeeEvent
    from payment_accounts.models import CobreJourney, InfiniaJourney
    from ramps import metrics
    from ramps.models import RampTransaction

    bounds = _bounds(end)
    out = {}

    flows = metrics.rail_flows_by_period(list(enumerate(bounds)))
    for key, title in [('movido_in', 'Movido deposits'), ('movido_out', 'Movido withdrawals'),
                       ('deposits', 'Provider deposits'), ('withdrawals', 'Provider payouts')]:
        parts = [flows[key]] if key.startswith('movido') else [r['cells'] for r in flows[key]]
        for field in ('usd', 'count'):
            out[title + ' ' + field.upper()] = [
                sum(row[i][field] - row[i+1][field] for row in parts) for i in (0, 1)]

    ramps = RampTransaction.objects.filter(direction='on_ramp').exclude(pk__in=metrics._journey_mirrors())
    out.update(_pair(ramps, 'created_at', bounds, {
        'Ramp deposit attempts': lambda q: Count('pk', filter=q),
        'Ramp deposit failures': lambda q: Count('pk', filter=q & Q(status='FAILED')),
    }))
    for label, model in (('Infinia', InfiniaJourney), ('Cobre', CobreJourney)):
        out.update(_pair(model.objects.filter(direction='to_wallet'), 'created_at', bounds, {
            label + ' deposits started': lambda q: Count('pk', filter=q),
            label + ' failed or refunded': lambda q: Count('pk', filter=q & Q(stage__in=('failed', 'refunded'))),
        }))
    fees = _pair(CusdFeeEvent.objects.all(), 'block_time', bounds, {
        'gross': lambda q: Sum('fee_wei', filter=q),
        'Dated fee events': lambda q: Count('pk', filter=q),
    })
    out['Dated gross fees USD'] = [v / Decimal(10**18) if v is not None else None for v in fees.pop('gross')]
    out.update(fees)
    return {k: [float(v) if isinstance(v, Decimal) else v for v in pair] for k, pair in out.items()}


def invest(end):
    from blockchain.models import SponsoredBatch
    from cusd_plus.metrics import investment_flows_by_period, SPONSOR_FAILURE_STATUSES

    bounds = _bounds(end)
    swaps = SponsoredBatch.objects.filter(kind__in=('stock_buy', 'stock_sell', 'crypto_buy', 'crypto_sell'))
    failed = Q(status__in=SPONSOR_FAILURE_STATUSES)
    out = _pair(swaps, 'created_at', bounds, {
        'Swap batches': lambda q: Count('pk', filter=q),
        'Failed swap batches': lambda q: Count('pk', filter=q & failed),
    })
    # The dashboard returns cumulative counts and amounts at each inclusive
    # cutoff. Subtract adjacent cells, never distinct-user counts.
    labels = ('Stocks buys', 'Stocks sells', 'Crypto & gold buys', 'Crypto & gold sells',
              'Futures margin in', 'Futures margin added', 'Futures dollars back')
    for row in investment_flows_by_period(list(enumerate(bounds))):
        if row['label'] not in labels:
            continue
        cells = row['cells']
        for key, cast in (('usd', float), ('count', int)):
            out[row['label'] + ' ' + key.upper()] = [
                cast(cells[i][key] - cells[i + 1][key]) for i in (0, 1)]
    return out
