"""markWalletMigrated acts on the caller's personal wallet, whichever account is active."""
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from users.models import Account, Business
from users.schema import MarkWalletMigrated, UpdateAccountAlgorandAddress


class MarkWalletMigratedTests(TestCase):
    def test_an_open_business_is_never_marked_in_place_of_the_personal_wallet(self):
        user = get_user_model().objects.create(username='mark_migrated', firebase_uid='mark_migrated')
        personal = Account.objects.create(user=user, account_type='personal', account_index=0)
        business = Account.objects.create(
            user=user, account_type='business', account_index=0,
            business=Business.objects.create(name='Tienda', category='retail'))
        context = SimpleNamespace(
            user=user, account_type='business', account_index=0, business_id=business.business_id,
            active_account_type='business', META={})

        with patch('users.schema.get_algod_client'), \
                patch('users.jwt_context.get_jwt_business_context_with_validation', return_value={
                    'account_type': 'business', 'account_index': 0, 'business_id': business.business_id}), \
                patch('users.schema.inspect_address_migration_risk', return_value={'has_material_risk': False}):
            result = MarkWalletMigrated.mutate.__wrapped__(
                None, SimpleNamespace(context=context), migrated_from_address='V1')

        self.assertTrue(result.success, result.error)
        personal.refresh_from_db()
        business.refresh_from_db()
        self.assertTrue(personal.is_keyless_migrated)
        self.assertFalse(business.is_keyless_migrated)

    def test_refused_while_the_old_address_is_still_the_registered_one(self):
        user = get_user_model().objects.create(username='mark_early', firebase_uid='mark_early')
        personal = Account.objects.create(
            user=user, account_type='personal', account_index=0, algorand_address='V1')
        info = SimpleNamespace(context=SimpleNamespace(user=user, META={}))
        with patch('users.schema.get_algod_client'), \
                patch('users.schema.inspect_address_migration_risk', return_value={'has_material_risk': False}):
            early = MarkWalletMigrated.mutate.__wrapped__(None, info, migrated_from_address='V1')
            personal.refresh_from_db()
            self.assertFalse(early.success)
            self.assertFalse(personal.is_keyless_migrated)

            Account.objects.filter(pk=personal.pk).update(algorand_address='V2')
            done = MarkWalletMigrated.mutate.__wrapped__(None, info, migrated_from_address='V1')
        personal.refresh_from_db()
        self.assertTrue(done.success, done.error)
        self.assertTrue(personal.is_keyless_migrated)

    def test_refused_when_the_address_changes_during_the_chain_check(self):
        user = get_user_model().objects.create(username='mark_race', firebase_uid='mark_race')
        personal = Account.objects.create(
            user=user, account_type='personal', account_index=0, algorand_address='V2')

        def restore_old(*_args):
            Account.objects.filter(pk=personal.pk).update(algorand_address='V1')
            return {'has_material_risk': False}

        info = SimpleNamespace(context=SimpleNamespace(user=user, META={}))
        with patch('users.schema.get_algod_client'), \
                patch('users.schema.inspect_address_migration_risk', side_effect=restore_old):
            result = MarkWalletMigrated.mutate.__wrapped__(None, info, migrated_from_address='V1')
        personal.refresh_from_db()
        self.assertFalse(result.success)
        self.assertFalse(personal.is_keyless_migrated)

    def test_refused_when_another_wallet_is_registered_than_the_app_healed(self):
        user = get_user_model().objects.create(username='mark_other', firebase_uid='mark_other')
        personal = Account.objects.create(
            user=user, account_type='personal', account_index=0, algorand_address='NEWER')
        info = SimpleNamespace(context=SimpleNamespace(user=user, META={}))
        with patch('users.schema.get_algod_client'), \
                patch('users.schema.inspect_address_migration_risk', return_value={'has_material_risk': False}):
            stale = MarkWalletMigrated.mutate.__wrapped__(
                None, info, migrated_from_address='V1', registered_address='V2')
            personal.refresh_from_db()
            self.assertFalse(stale.success)
            self.assertFalse(personal.is_keyless_migrated)
            done = MarkWalletMigrated.mutate.__wrapped__(
                None, info, migrated_from_address='V1', registered_address='NEWER')
        self.assertTrue(done.success, done.error)

    def test_the_served_mutation_is_this_one(self):
        """web3auth_schema mounts another of the same name that follows the active account."""
        from config.schema import schema
        field = schema.graphql_schema.mutation_type.fields['markWalletMigrated']
        self.assertEqual(field.type.graphene_type, MarkWalletMigrated)


class ExpectedCurrentAddressTests(TestCase):
    """The app's repair replaces the address it inspected, never a newer one."""

    def setUp(self):
        self.user = get_user_model().objects.create(username='expected_addr', firebase_uid='expected_addr')
        self.account = Account.objects.create(
            user=self.user, account_type='personal', account_index=0, algorand_address='NEWER')

    def register(self, blocker=lambda *a, **k: None, **kwargs):
        info = SimpleNamespace(context=SimpleNamespace(user=self.user, META={}))
        with patch('users.jwt_context.get_jwt_business_context_with_validation', return_value={
                'account_type': 'personal', 'account_index': 0, 'business_id': None}), \
                patch('users.schema.get_algod_client'), \
                patch('blockchain.algorand_account_manager.algorand_onboarding_enabled', return_value=False), \
                patch('users.schema.get_address_reassignment_blocker', side_effect=blocker):
            result = UpdateAccountAlgorandAddress.mutate(None, info, 'V2', **kwargs)
        self.account.refresh_from_db()
        return result

    def test_refused_when_another_phone_registered_a_newer_wallet(self):
        self.assertFalse(self.register(expected_current_address='V1').success)
        self.assertEqual(self.account.algorand_address, 'NEWER')

    def test_never_lands_on_an_open_business_with_the_same_address(self):
        business = Business.objects.create(name='Mismo')
        shop = Account.objects.create(
            user=self.user, account_type='business', account_index=0, business=business, algorand_address='V1')
        info = SimpleNamespace(context=SimpleNamespace(user=self.user, META={}))
        with patch('users.jwt_context.get_jwt_business_context_with_validation', return_value={
                'account_type': 'business', 'account_index': 0, 'business_id': business.id}), \
                patch('users.schema.get_algod_client'), \
                patch('users.schema.get_address_reassignment_blocker', return_value=None):
            result = UpdateAccountAlgorandAddress.mutate(None, info, 'V2', expected_current_address='V1')
        shop.refresh_from_db()
        self.assertFalse(result.success)
        self.assertEqual(shop.algorand_address, 'V1')

    def test_an_empty_expectation_is_one_too(self):
        self.assertFalse(self.register(expected_current_address='').success)
        self.assertEqual(self.account.algorand_address, 'NEWER')
        info = SimpleNamespace(context=SimpleNamespace(user=self.user, META={}))
        with patch('users.schema.get_algod_client'), \
                patch('users.schema.inspect_address_migration_risk', return_value={'has_material_risk': False}):
            self.assertFalse(MarkWalletMigrated.mutate.__wrapped__(None, info, registered_address='').success)

    def test_never_creates_the_account_it_expected_to_find(self):
        Account.objects.filter(user=self.user).delete()
        info = SimpleNamespace(context=SimpleNamespace(user=self.user, META={}))
        with patch('users.jwt_context.get_jwt_business_context_with_validation', return_value={
                'account_type': 'personal', 'account_index': 0, 'business_id': None}):
            result = UpdateAccountAlgorandAddress.mutate(None, info, 'V2', expected_current_address='V1')
        self.assertFalse(result.success)
        self.assertFalse(Account.objects.filter(user=self.user).exists())

    def test_refused_when_that_happens_during_the_chain_check(self):
        Account.objects.filter(pk=self.account.pk).update(algorand_address='V1')

        def other_phone(*_args, **_kwargs):
            Account.objects.filter(pk=self.account.pk).update(algorand_address='NEWER')

        result = self.register(other_phone, expected_current_address='V1')
        self.assertFalse(result.success)
        # The app ends its sign-in on these words.
        self.assertTrue(result.error.startswith('La billetera cambió'), result.error)
        self.assertEqual(self.account.algorand_address, 'NEWER')

    def test_a_sign_in_confirming_its_own_address_never_restores_it_over_a_newer_one(self):
        result = self.register(expected_current_address='V2')
        self.assertFalse(result.success)
        self.assertTrue(result.error.startswith('La billetera cambió'), result.error)
        self.assertEqual(self.account.algorand_address, 'NEWER')
        Account.objects.filter(pk=self.account.pk).update(algorand_address='V2')
        self.assertTrue(self.register(expected_current_address='V2').success)

    def test_a_wallet_retired_after_the_comparison_is_a_changed_one(self):
        Account.objects.filter(pk=self.account.pk).update(algorand_address='V2')
        with patch('users.models.RetiredWalletAddress.is_retired', return_value=True):
            confirmed = self.register(expected_current_address='V2')
            released_app = self.register()
        self.assertTrue(confirmed.error.startswith('La billetera cambió'), confirmed.error)
        self.assertEqual(released_app.error, 'Esta billetera anterior ya no está activa.')

    def test_never_joins_another_keys_bsc_address(self):
        own, other = '0x' + 'ab' * 20, '0x' + 'cd' * 20
        Account.objects.filter(pk=self.account.pk).update(algorand_address='V1', bsc_address=other)
        for expected in ('', own):  # none when the app looked, or its own
            self.assertFalse(self.register(
                expected_current_address='V1', expected_current_bsc_address=expected).success)
            self.assertEqual(self.account.algorand_address, 'V1')
        self.assertTrue(self.register(
            expected_current_address='V1', expected_current_bsc_address=other.upper().replace('0X', '0x')).success)
        Account.objects.filter(pk=self.account.pk).update(algorand_address='V1', bsc_address=None)
        self.assertTrue(self.register(
            expected_current_address='V1', expected_current_bsc_address='').success)

    def test_a_bsc_expectation_counts_on_its_own(self):
        own, other = '0x' + 'ab' * 20, '0x' + 'cd' * 20
        Account.objects.filter(pk=self.account.pk).update(algorand_address='V1', bsc_address=other)
        result = self.register(expected_current_bsc_address=own)
        self.assertTrue(result.error.startswith('La billetera cambió'), result.error)
        self.assertEqual(self.account.algorand_address, 'V1')
        self.assertTrue(self.register(expected_current_bsc_address=other).success)
        self.assertEqual(self.account.algorand_address, 'V2')

    def test_replaces_the_expected_address_and_released_apps_send_none(self):
        self.assertTrue(self.register(expected_current_address='NEWER').success)
        self.assertEqual(self.account.algorand_address, 'V2')
        Account.objects.filter(pk=self.account.pk).update(algorand_address='V1')
        self.assertTrue(self.register().success)
        self.assertEqual(self.account.algorand_address, 'V2')

    def test_the_apps_mutations_are_valid_for_the_served_schema(self):
        import re
        from pathlib import Path
        from django.conf import settings
        from graphql import parse, validate
        from config.schema import schema
        for path, name in (('apps/src/apollo/queries.ts', 'REPLACE_ACCOUNT_ALGORAND_ADDRESS'),
                           ('apps/src/services/migrationService.ts', 'MARK_WALLET_MIGRATED')):
            source = (Path(settings.BASE_DIR) / path).read_text(encoding='utf-8')
            document = re.search(name + r' = gql`(.*?)`', source, re.S).group(1)
            self.assertEqual(validate(schema.graphql_schema, parse(document)), [])
