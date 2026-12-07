"""Free with an invitation (spec decisions 43 to 45, I1 to I3)."""
from datetime import timedelta

from django.test import override_settings
from django.utils import timezone

from achievements.models import UserReferral
from smart_account import automation, entitlements, invitations, offer, services
from smart_account.models import SmartAccountInvitation, SmartAccountRule

from .base import VAULT, WAD, SmartAccountTestCase

LAUNCH = '2026-12-10T00:00:00Z'


def joined(user, days_from_launch: int):
    from django.utils.dateparse import parse_datetime
    user.date_joined = parse_datetime(LAUNCH) + timedelta(days=days_from_launch)
    user.save(update_fields=['date_joined'])
    return user


def referred(invitee, inviter):
    return UserReferral.objects.create(referred_user=invitee, referrer_user=inviter,
                                       referrer_identifier=inviter.username)


@override_settings(SMART_ACCOUNT_INVITES_LAUNCH_AT=LAUNCH, SMART_ACCOUNT_INVITES_PER_PERSON=2)
class InvitationGateTests(SmartAccountTestCase):
    def setUp(self):
        super().setUp()
        self.chain.fees = {'monthly': 0, 'annual': 0}
        self.old = joined(self.make_user('old'), -5)
        self.new = joined(self.make_user('new'), 3)

    def prepare(self, user):
        return services.prepare_subscribe(self.viewer(user), 'monthly', [], True)

    def send(self, user, status='sent'):
        """Prepare and put the opening batch on the wire, as the relayer does."""
        from blockchain.models import SponsoredBatch
        from smart_account.models import SmartAccountPreparedAction
        batch = self.prepare(user)
        sponsored = SponsoredBatch.objects.create(
            user=user, user_bsc_address=user.wallet, kind='smart_subscribe', num_calls=2,
            calls_json='[]', tx_hash='0x' + 'cd' * 32, gas_limit=1, max_fee_wei='1', status=status)
        SmartAccountPreparedAction.objects.filter(request_id=batch.request_id).update(
            consumed=True, consumed_at=timezone.now(), sponsored_batch=sponsored)
        return sponsored

    def test_an_existing_user_opens_free_on_the_annual_plan_with_no_invitation(self):
        self.assertIsNone(invitations.block(self.old))
        batch = self.prepare(self.old)
        self.assertIn('Gratis', batch.summary[0])
        self.assertTrue(offer.is_free())
        self.assertEqual([p['key'] for p in offer.plans()], ['annual'])
        self.assertEqual(offer.plans()[0]['price_usd'], '0.00')

    def test_a_new_user_without_an_invitation_cannot_open(self):
        self.assertEqual(invitations.block(self.new), 'invitation_needed')
        with self.assertRaises(services.PrepareError) as raised:
            self.prepare(self.new)
        self.assertEqual(raised.exception.code, 'invitation_needed')

    def test_the_referrer_is_the_invitation_and_it_counts_only_when_the_account_opens(self):
        referred(self.new, self.old)
        self.assertIsNone(invitations.block(self.new))
        self.assertEqual(invitations.left(self.old), 2)
        self.prepare(self.new)
        # Reserved while the opening is being prepared.
        self.assertEqual(invitations.left(self.old), 1)
        SmartAccountInvitation.objects.update(reserved_until=timezone.now() - timedelta(minutes=1))
        # An opening that never went out costs nothing.
        self.assertEqual(invitations.left(self.old), 2)
        self.send(self.new)
        invitations.mark_used(self.new)
        self.assertEqual(invitations.left(self.old), 1)
        # The invited person may now invite too.
        self.assertTrue(invitations.can_invite(self.new))
        self.assertEqual(invitations.left(self.new), 2)

    def test_the_last_invitation_is_not_given_twice(self):
        a, b, c = (joined(self.make_user(n), 4) for n in ('a1', 'b1', 'c1'))
        for user in (a, b, c):
            referred(user, self.old)
        self.prepare(a)
        self.prepare(b)
        self.assertEqual(invitations.block(c), 'invitation_full')
        with self.assertRaises(services.PrepareError) as raised:
            self.prepare(c)
        self.assertEqual(raised.exception.code, 'invitation_full')

    def test_an_opening_on_the_wire_keeps_its_invitation_however_late_reconciliation_is(self):
        a, b = (joined(self.make_user(n), 4) for n in ('a2', 'b2'))
        referred(a, self.old)
        referred(b, self.old)
        self.send(a)
        SmartAccountInvitation.objects.update(reserved_until=timezone.now() - timedelta(days=1))
        self.prepare(b)
        c = joined(self.make_user('c2'), 4)
        referred(c, self.old)
        # a's batch went out: its slot stays taken past the reservation.
        self.assertEqual(invitations.block(c), 'invitation_full')

    def test_the_inviter_cannot_be_switched_once_the_opening_went_out(self):
        referred(self.new, self.old)
        self.send(self.new)
        SmartAccountInvitation.objects.update(reserved_until=timezone.now() - timedelta(days=1))
        other = joined(self.make_user('other_old'), -3)
        with self.assertRaises(invitations.InvitationError) as raised:
            invitations.choose(self.new, other.username)
        self.assertEqual(raised.exception.code, 'in_flight')

    def test_the_offer_minimum_stays_above_zero_for_released_builds(self):
        from smart_account import schema
        offer_out = schema.Query.resolve_smart_account_offer(None, self.info(self.old))
        self.assertEqual(offer_out.min_first_deposit_usd, '0.01')

    def test_free_puts_confio_ia_first_in_the_benefits(self):
        from smart_account import schema
        offer_out = schema.Query.resolve_smart_account_offer(None, self.info(self.old))
        self.assertEqual(offer_out.benefits[0].key, 'assistant')
        self.assertEqual(sorted(b.key for b in offer_out.benefits),
                         ['assistant', 'beneficiary', 'investing', 'payments'])

    def test_a_failed_opening_batch_frees_its_invitation(self):
        referred(self.new, self.old)
        self.send(self.new, status='failed')
        SmartAccountInvitation.objects.update(reserved_until=timezone.now() - timedelta(minutes=1))
        self.assertEqual(invitations.left(self.old), 2)

    def test_a_dead_opening_batch_releases_its_reservation_at_once(self):
        referred(self.new, self.old)
        self.send(self.new, status='reverted')
        # The reservation has 60 minutes left, but its batch never opened.
        self.assertEqual(invitations.left(self.old), 2)
        self.assertEqual(invitations.invitees(self.old), [])
        # Retrying reserves again.
        self.prepare(self.new)
        self.assertEqual(invitations.left(self.old), 1)

    def test_a_second_signable_opening_keeps_the_slot_after_the_first_fails(self):
        referred(self.new, self.old)
        self.prepare(self.new)  # a second tap: prepared, not yet signed
        self.send(self.new, status='reverted')
        self.assertEqual(invitations.left(self.old), 1)

    def test_a_reorged_batch_keeps_its_reservation(self):
        referred(self.new, self.old)
        self.send(self.new, status='reorged')
        self.assertEqual(invitations.left(self.old), 1)

    def test_the_inviter_sees_who_holds_each_invitation(self):
        a, b = (joined(self.make_user(n), 4) for n in ('lista', 'listb'))
        referred(a, self.old)
        referred(b, self.old)
        self.send(a)
        invitations.mark_used(a)
        self.prepare(b)
        rows = invitations.invitees(self.old)
        # Openings in progress first, then the accounts already open.
        self.assertEqual(rows, [{'username': b.username, 'state': 'opening'},
                                {'username': a.username, 'state': 'open'}])
        from smart_account import schema
        out = schema.Query.resolve_smart_account_invitations(None, self.info(self.old))
        listed = out.resolve_invitees(self.info(self.old))
        self.assertEqual([(r.username, r.state) for r in listed], [(b.username, 'opening'), (a.username, 'open')])

    def test_paid_before_is_true_only_after_a_charge_that_took_money(self):
        from smart_account import schema
        out = schema.Query.resolve_smart_account_invitations(None, self.info(self.old))
        self.assertFalse(out.resolve_paid_before(self.info(self.old)))

    def test_the_inviter_is_told_when_an_invitation_is_used(self):
        from unittest import mock
        referred(self.new, self.old)
        self.send(self.new)
        from types import SimpleNamespace

        from smart_account import reconcile
        own = self.make_account(self.new)
        event = SimpleNamespace(args={'plan': 2, 'paidUntil': int(timezone.now().timestamp()) + 86400},
                                block_time=timezone.now(), tx_hash='0x' + 'ab' * 32, block_number=1,
                                log_index=0)
        # Nothing is sent inside the reconcile transaction: the inviter's
        # notice is one of the effects run after the mirror commits.
        with mock.patch('smart_account.notifications._send') as sent, \
                mock.patch('smart_account.reconcile._epoch_of', return_value=0), \
                mock.patch('smart_account.reconcile._end_earlier_epoch'):
            effects = reconcile._subscribed(own, event)
            sent.assert_not_called()
            for effect in effects[2:]:
                effect()
        sent.assert_called_once()
        args, kwargs = sent.call_args
        self.assertEqual(args[0], self.old)
        self.assertIn(f'@{self.new.username}', args[2])
        self.assertIn('Te quedan 1', args[2])
        self.assertEqual(kwargs['kind'], 'invitation_used')

    def test_preview_shows_who_it_is_without_saving(self):
        found = invitations.preview(self.new, '@' + self.old.username + ' ')
        self.assertEqual(found['username'], self.old.username)
        # Never paid each other: no name, the @usuario alone.
        self.assertIsNone(found['display_name'])
        self.assertFalse(SmartAccountInvitation.objects.filter(invitee=self.new).exists())
        for name, code in (('no_such_user', 'not_found'), ('x', 'bad_username'), (self.new.username, 'self')):
            with self.assertRaises(invitations.InvitationError) as raised:
                invitations.preview(self.new, name)
            self.assertEqual(raised.exception.code, code)
        with self.assertRaises(invitations.InvitationError) as raised:
            invitations.preview(self.old, self.new.username)
        self.assertEqual(raised.exception.code, 'not_needed')

    def test_preview_names_people_who_moved_money_with_each_other(self):
        from unittest import mock
        with mock.patch('users.name_visibility.paid_each_other', return_value={self.old.pk}), \
                mock.patch('users.name_visibility.short_name', return_value='Ana P.'):
            found = invitations.preview(self.new, self.old.username)
        self.assertEqual(found['display_name'], 'Ana P.')

    def test_preview_reports_a_full_inviter_and_an_opening_in_flight(self):
        a, b = (joined(self.make_user(n), 4) for n in ('pa', 'pb'))
        referred(a, self.old)
        referred(b, self.old)
        self.prepare(a)
        self.prepare(b)
        with self.assertRaises(invitations.InvitationError) as raised:
            invitations.preview(self.new, self.old.username)
        self.assertEqual(raised.exception.code, 'full')
        with self.assertRaises(invitations.InvitationError) as raised:
            invitations.preview(a, joined(self.make_user('other_inv'), -2).username)
        self.assertEqual(raised.exception.code, 'in_flight')

    def test_preview_query_answers_with_a_code(self):
        from smart_account import schema
        out = schema.Query.resolve_smart_account_inviter_preview(None, self.info(self.new), 'no_such_user')
        self.assertFalse(out.ok)
        self.assertEqual(out.error_code, 'not_found')
        out = schema.Query.resolve_smart_account_inviter_preview(None, self.info(self.new), self.old.username)
        self.assertTrue(out.ok)
        self.assertEqual(out.username, self.old.username)

    def test_whoever_first_sent_money_they_claimed_invites_them(self):
        from send.models import PhoneInvite
        PhoneInvite.objects.create(rail='bsc', amount=1, token_type='CUSD', invitation_id='cd' * 32, phone_key='57:3001112233',
                                   inviter_user=self.old, claimed_by=self.new, status='claimed',
                                   claimed_at=timezone.now())
        self.assertIsNone(invitations.block(self.new))
        row = SmartAccountInvitation.objects.get(invitee=self.new)
        self.assertEqual((row.inviter, row.source), (self.old, 'send'))
        self.assertEqual(invitations.state(self.new)['inviter_username'], self.old.username)

    def test_a_referrer_wins_over_a_sender(self):
        from send.models import PhoneInvite
        sender = joined(self.make_user('sender_old'), -2)
        PhoneInvite.objects.create(rail='bsc', amount=1, token_type='CUSD', invitation_id='ce' * 32, phone_key='57:3001112234',
                                   inviter_user=sender, claimed_by=self.new, status='claimed',
                                   claimed_at=timezone.now())
        referred(self.new, self.old)
        invitations.block(self.new)
        self.assertEqual(SmartAccountInvitation.objects.get(invitee=self.new).inviter, self.old)

    def test_an_unclaimed_send_is_no_invitation(self):
        from send.models import PhoneInvite
        PhoneInvite.objects.create(rail='bsc', amount=1, token_type='CUSD', invitation_id='cf' * 32, phone_key='57:3001112235',
                                   inviter_user=self.old, status='pending')
        self.assertEqual(invitations.block(self.new), 'invitation_needed')

    def test_old_builds_are_told_to_update_to_name_an_inviter(self):
        self.assertIn('Actualiza Confío', offer.BLOCKED['invitation_needed'])
        self.assertIn('Actualiza Confío', offer.BLOCKED['invitation_full'])

    def test_the_free_cancel_line_talks_about_the_year_not_a_period(self):
        lines = offer.disclosures()
        self.assertIn(offer.FREE_CANCEL, lines)
        self.assertFalse(any('período' in line for line in lines))

    def test_an_account_opened_directly_on_the_factory_does_not_use_the_invitation(self):
        referred(self.new, self.old)
        invitations.block(self.new)  # the offer read makes the pending row
        invitations.mark_used(self.new)
        self.assertEqual(SmartAccountInvitation.objects.get(invitee=self.new).status, 'pending')
        self.assertFalse(invitations.account_allowed(self.new))
        self.assertFalse(invitations.can_invite(self.new))

    def test_a_refused_preparation_holds_no_invitation(self):
        referred(self.new, self.old)
        self.chain.fees = {'monthly': 0, 'annual': WAD}
        with self.assertRaises(services.PrepareError):
            self.prepare(self.new)
        self.assertEqual(invitations.left(self.old), 2)

    def test_a_referrer_who_cannot_invite_is_replaced_by_a_chosen_inviter(self):
        other_new = joined(self.make_user('other'), 1)
        referred(self.new, other_new)
        self.assertEqual(invitations.block(self.new), 'invitation_needed')
        with self.assertRaises(invitations.InvitationError) as raised:
            invitations.choose(self.new, '@other')
        self.assertEqual(raised.exception.code, 'cannot_invite')
        invitations.choose(self.new, '@old')
        self.assertIsNone(invitations.block(self.new))
        self.assertEqual(invitations.state(self.new)['inviter_username'], 'old')

    def test_choosing_is_refused_for_an_existing_user_and_for_oneself(self):
        with self.assertRaises(invitations.InvitationError) as raised:
            invitations.choose(self.old, 'new')
        self.assertEqual(raised.exception.code, 'not_needed')
        with self.assertRaises(invitations.InvitationError) as raised:
            invitations.choose(self.new, 'new')
        self.assertEqual(raised.exception.code, 'self')

    def test_a_price_above_zero_with_the_gate_on_is_never_signed(self):
        self.chain.fees = {'monthly': 14 * WAD, 'annual': 149 * WAD}
        self.fund(VAULT, self.old.wallet, 500 * WAD)
        with self.assertRaises(services.PrepareError) as raised:
            self.prepare(self.old)
        self.assertEqual(raised.exception.code, 'disabled')

    def test_an_account_opened_without_an_invitation_gets_no_rules_and_no_ia_plus(self):
        own = self.make_account(self.new)
        self.assertFalse(invitations.account_allowed(self.new))
        self.assertFalse(entitlements.sync_account(own))
        SmartAccountRule.objects.create(
            smart_account=own, kind='buy', state='onchain', onchain_id=1, active=True, amount='10',
            frequency='weekly', epoch=own.subscription_epoch, scheduled_for=timezone.now() - timedelta(minutes=1),
            next_run_at=timezone.now() - timedelta(minutes=1))
        self.assertFalse(automation.due_rules().exists())
        mine = self.make_account(self.old, index=1)
        self.assertTrue(entitlements.sync_account(mine))

    def test_an_account_opened_without_an_invitation_gets_no_api_key_and_no_sponsored_service(self):
        from agent_api import keys
        from users import paid_offers
        own = self.make_account(self.new)
        self.assertFalse(keys.subscribed(self.new))
        self.assertFalse(entitlements.account_grants_plus(self.new))
        with self.assertRaises(services.PrepareError) as raised:
            services.prepare_deposit(self.viewer(self.new), [{'asset_key': 'cusd_plus', 'units': '1'}])
        self.assertEqual(raised.exception.code, 'invitation_needed')
        # Cancelling stays open: it is their own account.
        services.prepare_cancel(self.viewer(self.new))
        self.assertIsNone(paid_offers.price(paid_offers.PRODUCT_SMART_ACCOUNT))
        self.assertTrue(own.pk)
        from unittest import mock

        from agent_tasks import service as tasks
        from smart_account import hands_off
        with mock.patch('assistant.billing.has_plus', return_value=True):
            # Store IA+ alone does not bring sponsored trades or purchases.
            self.assertFalse(hands_off.subscribed(self.new))
            self.assertFalse(tasks.subscribed(self.new))
            self.assertTrue(hands_off.subscribed(self.old))

    def test_the_gate_on_while_the_factory_still_charges_alerts(self):
        from unittest import mock
        self.chain.fees = {'monthly': 14 * WAD, 'annual': 0}
        with mock.patch('config.ops_alerts.send_ops_alert') as alert:
            self.assertFalse(automation.check_price_settings())
        self.assertIn('aún cobra', alert.call_args[0][0])
        self.chain.fees = {'monthly': 0, 'annual': 0}
        with mock.patch('config.ops_alerts.send_ops_alert') as alert:
            self.assertTrue(automation.check_price_settings())
        alert.assert_not_called()

    def test_the_disclosures_say_free_and_drop_the_charge_order(self):
        lines = offer.disclosures()
        self.assertEqual(lines[0], offer.FREE_DISCLOSURE)
        self.assertFalse(any('reembolsos' in line or 'vende parte' in line for line in lines))

    def test_plan_change_is_refused_when_free(self):
        self.make_account(self.old)
        for plan in ('monthly', 'annual'):
            with self.assertRaises(services.PrepareError) as raised:
                services.prepare_plan_change(self.viewer(self.old), plan)
            self.assertEqual(raised.exception.code, 'free_no_plans')


class GateOffTests(SmartAccountTestCase):
    def test_with_no_launch_time_nothing_changes(self):
        user = self.make_user('x')
        self.assertFalse(invitations.gate_on())
        self.assertIsNone(invitations.block(user))
        self.assertTrue(invitations.account_allowed(user))
        self.assertFalse(offer.is_free())
        self.assertEqual([p['key'] for p in offer.plans()], ['annual', 'monthly'])

    @override_settings(SMART_ACCOUNT_INVITES_LAUNCH_AT='not a date')
    def test_an_unreadable_launch_time_keeps_the_gate_on_with_nobody_existing(self):
        user = self.make_user('y')
        self.assertTrue(invitations.gate_on())
        self.assertEqual(invitations.block(user), 'invitation_needed')

    @override_settings(SMART_ACCOUNT_INVITES_LAUNCH_AT='2026-13-10T00:00:00Z')
    def test_an_impossible_launch_date_also_keeps_the_gate_on(self):
        user = self.make_user('z')
        self.assertTrue(invitations.gate_on())
        self.assertEqual(invitations.block(user), 'invitation_needed')

    def test_a_zero_factory_before_the_gate_shows_no_zero_price_and_opens_nothing(self):
        self.chain.fees = {'monthly': 0, 'annual': 0}
        from django.core.cache import cache
        cache.delete('smart_account_factory_prices_v1')
        self.assertTrue(offer.zero_price_unlaunched())
        self.assertNotIn('0.00', [p['price_usd'] for p in offer.plans()])
        self.assertEqual(offer.subscribe_block(self.make_user('q'), personal_context=True, meta=None), 'disabled')

    @override_settings(SMART_ACCOUNT_INVITES_LAUNCH_AT='2026-13-10T00:00:00Z')
    def test_an_unreadable_launch_time_never_says_free(self):
        self.assertFalse(offer.is_free())
        self.assertEqual([p['key'] for p in offer.plans()], ['annual', 'monthly'])

    @override_settings(SMART_ACCOUNT_INVITES_LAUNCH_AT='2026-13-10T00:00:00Z')
    def test_an_unreadable_launch_time_never_cuts_off_an_account_already_open(self):
        user = self.make_user('w')
        self.make_account(user)
        self.assertTrue(invitations.account_allowed(user))
        self.assertEqual(str(invitations.allowed_owner_q()), str(__import__('django.db.models', fromlist=['Q']).Q()))


@override_settings(SMART_ACCOUNT_INVITES_LAUNCH_AT=LAUNCH, SMART_ACCOUNT_INVITES_PER_PERSON=2)
class OpenedBeforeLaunchTests(SmartAccountTestCase):
    def test_an_account_opened_before_the_launch_keeps_its_service(self):
        from django.utils.dateparse import parse_datetime

        from smart_account.models import SmartAccountEvent
        user = joined(self.make_user('late'), 2)
        own = self.make_account(user)
        self.assertFalse(invitations.account_allowed(user))
        SmartAccountEvent.objects.create(
            smart_account=own, address=own.contract_address, tx_hash='0x' + 'ef' * 32, log_index=0,
            name='Subscribed', args={}, block_number=1, block_time=parse_datetime(LAUNCH) - timedelta(hours=1))
        self.assertTrue(invitations.account_allowed(user))
        SmartAccountRule.objects.create(
            smart_account=own, kind='buy', state='onchain', onchain_id=1, active=True, amount='10',
            frequency='weekly', epoch=own.subscription_epoch, scheduled_for=timezone.now() - timedelta(minutes=1),
            next_run_at=timezone.now() - timedelta(minutes=1))
        self.assertTrue(automation.due_rules().exists())


@override_settings(SMART_ACCOUNT_INVITES_LAUNCH_AT=LAUNCH, SMART_ACCOUNT_INVITES_PER_PERSON=2)
class OneWhoInvitedYouTests(SmartAccountTestCase):
    """One meaning for "¿Quién te invitó?": the referral (SetReferrer) and
    the Cuenta inteligente inviter (`choose`) name the same person."""

    def setUp(self):
        super().setUp()
        self.old = joined(self.make_user('old'), -5)
        self.new = joined(self.make_user('new'), 3)

    def set_referrer(self, user, name):
        from users.referral_mutations import SetReferrer
        return SetReferrer.mutate(None, self.info(user), referrer_identifier=name)

    # SetReferrer -> Cuenta inteligente inviter

    def test_setting_a_referrer_makes_them_the_inviter(self):
        out = self.set_referrer(self.new, '@old')
        self.assertTrue(out.success, out.error)
        row = SmartAccountInvitation.objects.get(invitee=self.new)
        self.assertEqual((row.inviter, row.source, row.status), (self.old, 'referral', 'pending'))
        self.assertIsNone(invitations.block(self.new))

    def test_setting_a_referrer_replaces_a_pending_inviter(self):
        other = joined(self.make_user('other_old'), -3)
        SmartAccountInvitation.objects.create(invitee=self.new, inviter=other, source='send')
        self.assertTrue(self.set_referrer(self.new, 'old').success)
        self.assertEqual(SmartAccountInvitation.objects.get(invitee=self.new).inviter, self.old)

    def test_a_referrer_who_cannot_invite_still_saves_the_referral(self):
        other_new = joined(self.make_user('other_new'), 1)
        out = self.set_referrer(self.new, 'other_new')
        self.assertTrue(out.success, out.error)
        self.assertEqual(UserReferral.objects.get(referred_user=self.new).referrer_user, other_new)
        self.assertFalse(SmartAccountInvitation.objects.filter(invitee=self.new, source='chosen').exists())
        self.assertEqual(invitations.block(self.new), 'invitation_needed')

    def test_a_used_invitation_is_never_changed(self):
        other = joined(self.make_user('other_old'), -3)
        SmartAccountInvitation.objects.create(invitee=self.new, inviter=other, source='chosen', status='used',
                                              used_at=timezone.now())
        self.assertTrue(self.set_referrer(self.new, 'old').success)
        row = SmartAccountInvitation.objects.get(invitee=self.new)
        self.assertEqual((row.inviter, row.status), (other, 'used'))

    def test_an_existing_user_gets_no_invitation_row(self):
        self.make_user('third')
        self.assertTrue(self.set_referrer(self.old, 'third').success)
        self.assertFalse(SmartAccountInvitation.objects.filter(invitee=self.old).exists())

    def test_an_invitations_failure_never_breaks_set_referrer(self):
        from unittest import mock
        with mock.patch.object(invitations, 'choose', side_effect=RuntimeError('boom')):
            out = self.set_referrer(self.new, 'old')
        self.assertTrue(out.success, out.error)
        self.assertTrue(UserReferral.objects.filter(referred_user=self.new, referrer_user=self.old).exists())

    def test_set_referrer_errors_say_who_invited_you(self):
        self.assertEqual(self.set_referrer(self.new, 'nobody_here').error, 'No encontramos ese @usuario.')
        self.assertEqual(self.set_referrer(self.new, 'new').error, 'No puedes invitarte a ti mismo.')
        self.set_referrer(self.new, 'old')
        self.assertEqual(self.set_referrer(self.new, 'old').error, 'Ya registraste quién te invitó: @old.')

    # choose -> referral

    def test_choosing_an_inviter_records_them_as_referrer_after_commit(self):
        with self.captureOnCommitCallbacks(execute=True):
            invitations.choose(self.new, '@old')
            self.assertFalse(UserReferral.objects.filter(referred_user=self.new).exists())
        ref = UserReferral.objects.get(referred_user=self.new, deleted_at__isnull=True)
        self.assertEqual(ref.referrer_user, self.old)
        from notifications.models import Notification
        told = Notification.objects.filter(user=self.old, notification_type='REFERRAL_FRIEND_JOINED').get()
        self.assertEqual((told.action_url, told.message), ('confio://achievements', '@new se unió a Confío con tu invitación.'))

    def test_choosing_leaves_a_different_referrer_alone(self):
        other_new = joined(self.make_user('other_new'), 1)
        referred(self.new, other_new)
        with self.captureOnCommitCallbacks(execute=True):
            invitations.choose(self.new, 'old')
        self.assertEqual([r.referrer_user for r in UserReferral.objects.filter(referred_user=self.new)], [other_new])
        self.assertEqual(SmartAccountInvitation.objects.get(invitee=self.new).inviter, self.old)

    def test_a_referral_failure_never_fails_choose(self):
        from unittest import mock
        with mock.patch('users.referral_mutations.register_referrer', side_effect=RuntimeError('boom')):
            with self.captureOnCommitCallbacks(execute=True):
                row = invitations.choose(self.new, 'old')
        self.assertEqual(row.inviter, self.old)
        self.assertFalse(UserReferral.objects.filter(referred_user=self.new).exists())

    def test_set_referrer_does_not_record_the_referral_twice(self):
        from unittest import mock
        from users import referral_mutations
        with mock.patch('users.referral_mutations.register_referrer',
                        wraps=referral_mutations.register_referrer) as register, \
                mock.patch.object(invitations, '_record_referrer') as record:
            with self.captureOnCommitCallbacks(execute=True):
                self.assertTrue(self.set_referrer(self.new, 'old').success)
        self.assertEqual(register.call_count, 1)
        record.assert_not_called()
        self.assertEqual(UserReferral.objects.filter(referred_user=self.new).count(), 1)

    def test_choosing_from_a_business_account_records_no_referral(self):
        with self.captureOnCommitCallbacks(execute=True):
            row = invitations.choose(self.new, 'old', record_referral=False)
        self.assertEqual(row.inviter, self.old)
        self.assertFalse(UserReferral.objects.filter(referred_user=self.new).exists())

    def test_choosing_on_a_shared_device_records_no_referral(self):
        from unittest import mock
        with mock.patch('users.abuse_prevention.AbusePreventionService.check_suspicious_patterns',
                        return_value=['multiple_accounts_per_device']), \
                mock.patch('users.abuse_prevention.AbusePreventionService.log_suspicious_activity') as logged:
            with self.captureOnCommitCallbacks(execute=True):
                row = invitations.choose(self.new, 'old')
        self.assertEqual(row.inviter, self.old)
        self.assertTrue(logged.called)
        self.assertFalse(UserReferral.objects.filter(referred_user=self.new).exists())

    def test_choosing_sends_no_signup_step(self):
        from unittest import mock
        with mock.patch('users.funnel.emit_referral_signup_step') as step:
            with self.captureOnCommitCallbacks(execute=True):
                invitations.choose(self.new, 'old')
        self.assertTrue(UserReferral.objects.filter(referred_user=self.new).exists())
        self.assertNotIn('signup_completed', [c.args[0] for c in step.call_args_list])


@override_settings(SMART_ACCOUNT_INVITES_LAUNCH_AT=LAUNCH, SMART_ACCOUNT_INVITES_PER_PERSON=2)
class PaywallLineTests(SmartAccountTestCase):
    def setUp(self):
        super().setUp()
        self.old = joined(self.make_user('old'), -5)
        self.new = joined(self.make_user('new'), 3)

    def test_each_case_says_one_line(self):
        self.assertEqual(invitations.paywall_line(self.old), 'Es gratis para ti.')
        self.assertEqual(invitations.paywall_line(self.new),
                         'Es gratis, solo por invitación: pídele su @usuario a alguien que ya la tenga y escríbelo '
                         'en «¿Quién te invitó?», o dímelo aquí.')
        referred(self.new, self.old)
        self.assertEqual(invitations.paywall_line(self.new), 'Es gratis para ti: @old te invitó.')
        self.assertEqual(invitations.paywall_line(self.new, 'en'), "It's free for you: @old invited you.")
        with override_settings(SMART_ACCOUNT_INVITES_PER_PERSON=0):
            self.assertTrue(invitations.paywall_line(self.new).startswith(
                'Es gratis, solo por invitación, y quien te invitó ya usó las suyas'))
        for case in invitations.PAYWALL_LINES.values():
            self.assertEqual(set(case), {'es', 'pt', 'en'})
            self.assertFalse(any(ch.isdigit() for text in case.values() for ch in text))

    def test_no_chat_promise_once_a_referral_exists(self):
        from achievements.models import UserReferral
        UserReferral.objects.create(referred_user=self.new, referrer_identifier='gone', status='pending')
        self.assertFalse(invitations.paywall_line(self.new).endswith('o dímelo aquí.'))

    def test_the_chat_warns_when_the_named_person_cannot_invite(self):
        from assistant.here import _referrer_can_invite
        other_new = joined(self.make_user('other_new'), 1)
        self.assertFalse(_referrer_can_invite(self.new, 'other_new'))
        self.assertTrue(_referrer_can_invite(self.new, 'old'))
        self.assertTrue(_referrer_can_invite(self.old, 'other_new'))   # needs no invitation

    def test_gate_off_unreadable_or_failing_says_nothing(self):
        with override_settings(SMART_ACCOUNT_INVITES_LAUNCH_AT=''):
            self.assertEqual(invitations.paywall_line(self.new), '')
        with override_settings(SMART_ACCOUNT_INVITES_LAUNCH_AT='not a date'):
            self.assertEqual(invitations.paywall_line(self.new), '')
        from unittest import mock
        with mock.patch('smart_account.invitations.block', side_effect=RuntimeError):
            self.assertEqual(invitations.paywall_line(self.new), '')
