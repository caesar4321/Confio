"""Who may have signed a wallet's trades, for reads that find them by address.

An address alone is not proof of ownership: the account that holds it today
may not be the one that traded from it (an address registered again after
its account closed, say). Address-keyed ledgers keep only the batches signed
by the people of the keyed account that holds the address now, or last held
it (its retired row), the same rule the trade export applies
(trade_export._signer_ids).
"""


def address_signer_ids(address: str) -> frozenset:
    """Return the holder and, for a business, current and former employees.

    Prefer the live keyed account. A retirement record then takes precedence
    over older closed accounts, even when the recorded owner has been purged
    and no signers remain. Only use the last closed keyed account when no
    retirement record exists.
    """
    from django.db.models.functions import Lower

    from users.models import Account, RetiredWalletAddress

    from .trade_export import _signer_ids

    address = (address or '').strip().lower()
    if not address:
        return frozenset()
    # Lower() and the partial index's own conditions (Account.objects adds
    # deleted_at IS NULL): matches uniq_account_bsc_address_ci.
    account = (Account.objects.annotate(_bsc=Lower('bsc_address'))
               .filter(_bsc=address, bsc_address__isnull=False, account_type__in=('personal', 'business'))
               .exclude(bsc_address='').select_related('user').first())
    if account is None:
        retired = (RetiredWalletAddress.objects.filter(chain=RetiredWalletAddress.CHAIN_BSC, address=address)
                   .select_related('account__user').first())
        if retired is not None:
            account = retired.account
            if account is None:
                # A purged holder is still the last holder. An older closed
                # account cannot supply signers for a missing person.
                return frozenset({retired.user_id}) if retired.user_id is not None else frozenset()
    if account is None:
        # Closed without retiring (a queryset update, an admin edit): the
        # latest closed keyed row still reads its own history.
        account = (Account.all_objects.annotate(_bsc=Lower('bsc_address'))
                   .filter(_bsc=address, deleted_at__isnull=False, account_type__in=('personal', 'business'))
                   .select_related('user').order_by('-deleted_at', '-pk').first())
    if account is None or account.account_type not in ('personal', 'business'):
        return frozenset()
    return frozenset(_signer_ids(account.user, account))
