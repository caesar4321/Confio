from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase

from users.funnel_schema import CLIENT_EMITTABLE_EVENTS, TrackFunnelEvent
from users.models_analytics import FunnelEvent


class TrackFunnelEventTests(TestCase):
    """A client funnel event also keeps the country of the request IP, so demand
    for a rail someone is blocked from can be counted by estimated location
    (Venezuelans asking for Colombia's rail from Colombia, say)."""

    def track(self, event_name='local_rail_blocked_interest', meta=None, user=None, **kwargs):
        info = SimpleNamespace(context=SimpleNamespace(
            META=meta if meta is not None else {'HTTP_CF_IPCOUNTRY': 'CO'}, user=user))
        with self.captureOnCommitCallbacks(execute=True):
            return TrackFunnelEvent.mutate(None, info, event_name=event_name, **kwargs)

    def test_a_blocked_rail_interest_keeps_both_countries(self):
        result = self.track(
            country='VE', platform='ios', source_type='rail_interest', channel='receive',
            properties={'rail': 'co_breb_receive', 'country': 'CO', 'stage': 'confirmed'})
        self.assertTrue(result.recorded)
        row = FunnelEvent.objects.get(event_name='local_rail_blocked_interest')
        # country = declared country; ip_country = estimated request country.
        self.assertEqual((row.country, row.ip_country), ('VE', 'CO'))
        self.assertEqual(row.properties['stage'], 'confirmed')

    def test_the_blocked_rail_event_is_client_emittable(self):
        self.assertIn('local_rail_blocked_interest', CLIENT_EMITTABLE_EVENTS)

    def test_community_actions(self):
        self.assertTrue(self.track(event_name='fio_community', properties={'action':'stories','body':'private'}).recorded)
        self.assertFalse(self.track(event_name='fio_community', properties={'action':'custom'}).recorded)
        self.assertEqual(FunnelEvent.objects.get(event_name='fio_community').properties, {'action':'stories'})

    def test_community_report_uses_unique_visitors(self):
        from io import StringIO
        from django.core.management import call_command
        from django.utils import timezone
        from users.models import User
        for name in ('reader', 'julianmoonluna'):
            user = User.objects.create_user(username=name, email=name+'@example.org', firebase_uid=name,
                                            onboarded_at=timezone.now())
            for action in ['visit','stories','stories']:
                self.track(event_name='fio_community', user=user, properties={'action':action})
        out = StringIO()
        call_command('fio_community', stdout=out)
        self.assertIn('visitors=1', out.getvalue())
        self.assertIn('stats 0 0.0%', out.getvalue())
        self.assertIn('stories 1 100.0%', out.getvalue())

    def test_home_nav_taps_keep_only_their_three_slugs(self):
        """Which doors of Inicio people use, five tabs vs the conversation
        home: the row keeps surface, target and home, and nothing else a
        client sends."""
        result = self.track(event_name='home_nav_tapped', meta={'HTTP_X_CONFIO_VERSION': '5.4.0'}, properties={
            'surface': 'drawer', 'target': 'invest', 'home': 'conversation', 'note': 'anything', 'amount': 12})
        self.assertTrue(result.recorded)
        row = FunnelEvent.objects.get(event_name='home_nav_tapped')
        self.assertEqual(row.properties, {'surface': 'drawer', 'target': 'invest', 'home': 'conversation',
                                          'app_version': '5.4.0'})
        # Anything but the conversation home reads as the five tabs.
        self.assertTrue(self.track(event_name='home_nav_tapped',
                                   properties={'surface': 'tabs', 'target': 'pay', 'home': 'x'}).recorded)
        self.assertEqual(FunnelEvent.objects.filter(event_name='home_nav_tapped', properties__home='tabs').count(), 1)

    def test_home_nav_taps_with_an_unknown_surface_or_a_free_text_target_are_dropped(self):
        for properties in ({'surface': 'elsewhere', 'target': 'invest'},
                           {'surface': 'tabs', 'target': 'Ana Pérez <ana@example.com>'},
                           {'surface': 'tabs', 'target': 'x' * 25},
                           {'surface': 'tabs', 'target': 7},
                           {'surface': 'tabs'}, {}, None):
            with self.subTest(properties=properties):
                self.assertFalse(self.track(event_name='home_nav_tapped', properties=properties).recorded)
        self.assertEqual(FunnelEvent.objects.count(), 0)

    def test_an_unknown_event_is_never_recorded(self):
        result = self.track(event_name='not_whitelisted')
        self.assertFalse(result.recorded)
        self.assertEqual(FunnelEvent.objects.count(), 0)

    def test_an_unresolvable_ip_leaves_the_country_empty(self):
        result = self.track(meta={'REMOTE_ADDR': '192.168.1.10'})
        self.assertTrue(result.recorded)
        self.assertEqual(FunnelEvent.objects.get().ip_country, '')

    def test_app_uses_authenticated_phone_country_without_a_client_country(self):
        from users.models import User
        user = User.objects.create_user(username='funnel-demand', phone_country='VE')
        result = self.track(user=user, properties={
            'country': 'CO', 'rail': 'co_breb', 'direction': 'send',
            'reason': 'infinia_nationality_not_supported', 'stage': 'tap',
        })
        self.assertTrue(result.recorded)
        row = FunnelEvent.objects.get()
        self.assertEqual(row.user_id, user.pk)
        self.assertEqual((row.country, row.ip_country, row.properties['country']), ('VE', 'CO', 'CO'))

    def test_ip_country_survives_the_deduplicated_insert(self):
        for _ in range(2):
            self.assertTrue(self.track(properties={'dedupe_key': 'one-interest'}).recorded)
        row = FunnelEvent.objects.get()
        self.assertEqual(row.ip_country, 'CO')

    def test_geo_failure_does_not_drop_the_interest(self):
        with patch('users.funnel_schema._cached_ip_country', side_effect=RuntimeError('unavailable')):
            result = self.track()
        self.assertTrue(result.recorded)
        self.assertEqual(FunnelEvent.objects.get().ip_country, '')

    def test_ip_country_uses_existing_cache_without_an_external_lookup(self):
        from security.models import IPAddress
        IPAddress.objects.create(ip_address='8.8.8.8', country_code='CO')
        with patch('requests.get') as lookup:
            result = self.track(meta={'REMOTE_ADDR': '8.8.8.8'})
        self.assertTrue(result.recorded)
        lookup.assert_not_called()
        self.assertEqual(FunnelEvent.objects.get().ip_country, 'CO')

    def test_uncached_public_ip_does_not_trigger_an_external_lookup(self):
        with patch('requests.get') as lookup:
            result = self.track(meta={'REMOTE_ADDR': '8.8.4.4'})
        self.assertTrue(result.recorded)
        lookup.assert_not_called()
        self.assertEqual(FunnelEvent.objects.get().ip_country, '')

    def test_unknown_edge_country_falls_back_to_cached_country(self):
        from security.models import IPAddress
        IPAddress.objects.create(ip_address='8.8.8.8', country_code='CO')
        result = self.track(meta={
            'REMOTE_ADDR': '8.8.8.8', 'HTTP_CF_IPCOUNTRY': 'XX'})
        self.assertTrue(result.recorded)
        self.assertEqual(FunnelEvent.objects.get().ip_country, 'CO')

    def test_malformed_ip_does_not_break_the_event_transaction(self):
        result = self.track(meta={'REMOTE_ADDR': 'not-an-ip'})
        self.assertTrue(result.recorded)
        self.assertEqual(FunnelEvent.objects.get().ip_country, '')


class ChannelAllowlistTests(TestCase):
    """A channel is stored only as a known value: on 12-09 a click arrived with
    `"><svg/onload=alert(1)>` as its channel (the Worker passes utm_source on)."""

    XSS = '"><svg/onload=alert(1)>'

    def ingest(self, channel, properties=None, **fields):
        import json
        from django.test import RequestFactory, override_settings
        from users.funnel_ingest import funnel_ingest
        body = {'event_name': 'referral_link_clicked', 'source_type': 'referral_link',
                'channel': channel, 'country': 'DE', 'properties': properties or {}, **fields}
        event_name = body['event_name']
        request = RequestFactory().post('/funnel/ingest', data=json.dumps(body),
                                        content_type='application/json', HTTP_X_FUNNEL_SECRET='s')
        with override_settings(FUNNEL_INGEST_SECRET='s'), \
                self.captureOnCommitCallbacks(execute=True):
            response = funnel_ingest(request)
        self.assertEqual(response.status_code, 200)
        return FunnelEvent.objects.filter(event_name=event_name).latest('id')

    def test_a_worker_click_keeps_a_known_channel(self):
        self.assertEqual(self.ingest('WhatsApp').channel, 'whatsapp')
        self.assertEqual(self.ingest('tiktok_ads').channel, 'tiktok_ads')

    def test_the_apps_own_link_sources_are_known(self):
        # ?source= / utm_source= on the app's and website's invite links.
        for source in ('send', 'receive', 'financieras', 'share', 'team', 'system', 'image'):
            self.assertEqual(self.ingest(source).channel, source)
        self.assertEqual(self.ingest('confio.lat').channel, 'web')
        self.assertEqual(self.ingest('www.confio.lat').channel, 'web')
        self.assertEqual(self.ingest('ig').channel, 'instagram')  # Instagram's link-in-bio tag
        self.assertEqual((self.ingest('fb').channel, self.ingest('YT').channel), ('facebook', 'youtube'))
        self.assertEqual(self.ingest('chatgpt.com').channel, 'chatgpt')

    def test_an_unknown_source_falls_back_to_the_referer(self):
        row = self.ingest('linktree', properties={'referer': 'https://l.instagram.com/?u=x'})
        self.assertEqual((row.channel, row.properties['channel_given']), ('instagram', 'linktree'))

    def test_an_unknown_source_with_an_unknown_referer_is_other(self):
        row = self.ingest('linktree', properties={'referer': 'https://www.netflix.com/'})
        self.assertEqual((row.channel, row.properties['channel_given']), ('other', 'linktree'))

    def test_the_referer_is_read_by_its_host(self):
        from users.funnel import referer_channel
        cases = {'https://www.netflix.com/x': '', 'https://dropbox.com/s/instagram': '', 'https://x.com/a': 'x',
                 'android-app://com.twitter.android/': 'x', 'android-app://com.instagram.android': 'instagram',
                 'android-app://com.example.app/': '', 'https://google.evil.com/': '',
                 'https://google.example.org/': '', 'https://www.google.co.uk/': 'google',
                 'https://www.google.com.ve/': 'google', 'https://m.youtube.com/watch': 'youtube',
                 'https://wa.me/1': 'whatsapp', 'not a url': '', '': '', 'http://[bad': ''}
        self.assertEqual({ref: referer_channel(ref) for ref in cases}, cases)

    def test_a_worker_click_with_an_unknown_channel_is_other_and_keeps_the_value(self):
        row = self.ingest(self.XSS, properties={'utm_source': self.XSS})
        self.assertEqual(row.channel, 'other')
        self.assertEqual(row.properties['channel_given'], self.XSS)
        self.assertEqual(row.properties['utm_source'], self.XSS)
        self.assertEqual(self.ingest('newsletter-xyz').channel, 'other')

    def test_oversized_click_properties_drop_the_bulky_fields_first(self):
        row = self.ingest('newsletter', properties={
            'utm_source': 'newsletter', 'referral_code': 'ANA',
            'referer': 'https://x.example/' + 'a' * 3000, 'user_agent': 'u' * 255})
        self.assertEqual(row.properties['utm_source'], 'newsletter')
        self.assertEqual(row.properties['channel_given'], 'newsletter')
        self.assertNotIn('referer', row.properties)
        self.assertTrue(row.properties['_truncated'])

    def test_properties_too_big_even_without_the_bulky_fields_keep_the_key_ones(self):
        row = self.ingest('newsletter', properties={'utm_term': 'x' * 3000, 'referral_code': 'ANA',
                                                    'utm_medium': 'share_card', 'utm_source': 'whatsapp'})
        self.assertEqual(row.properties, {'referral_code': 'ANA', 'utm_medium': 'share_card', 'utm_source': 'whatsapp',
                                          'channel_given': 'newsletter', '_truncated': True})

    def test_a_click_referral_code_and_ad_ids_must_be_ids(self):
        row = self.ingest('whatsapp', properties={'referral_code': "'onfocus=alert(1)", 'fbclid': self.XSS})
        self.assertNotIn('referral_code', row.properties)
        self.assertNotIn('fbclid', row.properties)
        self.assertEqual((row.properties['referral_code_given'], row.properties['fbclid_given']),
                         ("'onfocus=alert(1)", self.XSS))
        good = self.ingest('whatsapp', properties={'referral_code': 'team~Ab_1-2', 'fbclid': 'IwAR' + 'x' * 200}).properties
        self.assertEqual((good['referral_code'], good['fbclid']), ('team~Ab_1-2', 'IwAR' + 'x' * 200))

    def test_real_ad_click_ids_and_at_codes_pass(self):
        props = self.ingest('tiktok_ads', properties={
            'gclid': 'Cj0KCQiA_abc-xyz_BwE', 'ttclid': 'E.C.P.Cs-ab+cd/ef==', 'referral_code': '@ana'}).properties
        self.assertEqual((props['gclid'], props['ttclid'], props['referral_code']),
                         ('Cj0KCQiA_abc-xyz_BwE', 'E.C.P.Cs-ab+cd/ef==', 'ana'))

    def test_an_ad_id_plus_read_back_as_a_space_is_restored(self):
        from users.referral_mutations import _normalize_attribution_data
        info = SimpleNamespace(context=SimpleNamespace(META={}))
        self.assertEqual(_normalize_attribution_data({'ttclid': 'E.C.P.Cs-ab cd/ef=='}, info)['ttclid'],
                         'E.C.P.Cs-ab+cd/ef==')
        self.assertEqual(self.ingest('tiktok_ads', properties={'ttclid': 'ab cd'}).properties['ttclid'], 'ab+cd')

    def test_a_rejected_ad_id_is_kept_as_given(self):
        from users.referral_mutations import _normalize_attribution_data
        info = SimpleNamespace(context=SimpleNamespace(META={}))
        bad = '"><svg onload=x>'
        self.assertEqual(self.ingest('direct', properties={'fbclid': bad}).properties['fbclid_given'], bad)
        self.assertEqual(_normalize_attribution_data({'gclid': bad}, info)['gclid_given'], bad)

    def test_the_apps_local_invite_key_is_dropped_on_every_path(self):
        from users.referral_mutations import _normalize_attribution_data
        key = 'bscinvite_+584121234567_1000_cUSD'
        props = self.ingest('whatsapp', properties={'invitation_id': key}).properties
        self.assertFalse({'invitation_id', 'invitation_id_given'} & set(props))
        data = _normalize_attribution_data({'invitationId': key}, SimpleNamespace(context=SimpleNamespace(META={})))
        self.assertFalse({'invitation_id', 'invitation_id_given'} & set(data))

    def test_the_last_trim_keeps_the_given_values(self):
        good_gclid = 'Cj0' + 'k' * 200
        props = self.ingest('newsletter', source_type='odd', properties={
            'utm_term': 'x' * 3000, 'referral_code': "'x=1", 'invitation_id': '<i>', 'fbclid': '<f>',
            'gclid': good_gclid}).properties
        self.assertEqual({key: props[key] for key in ('channel_given', 'source_type_given', 'referral_code_given',
                                                       'invitation_id_given', 'fbclid_given', 'gclid')},
                         {'channel_given': 'newsletter', 'source_type_given': 'odd', 'referral_code_given': "'x=1",
                          'invitation_id_given': '<i>', 'fbclid_given': '<f>', 'gclid': good_gclid})

    def test_the_bound_always_holds(self):
        import json
        from users.funnel import MAX_PROPERTIES_BYTES, bounded_properties
        props = bounded_properties({'utm_term': 'x' * 3000, 'invitation_id': 'a' * 64,
                                    **{key: 'k' * 256 for key in ('ttclid', 'fbclid', 'gclid')},
                                    **{key: '😀' * 128 for key in ('utm_source', 'utm_medium', 'utm_campaign')}})
        self.assertLessEqual(len(json.dumps(props)), MAX_PROPERTIES_BYTES)
        self.assertEqual(props['gclid'], 'k' * 256)

    def test_the_last_trim_drops_given_values_that_still_do_not_fit(self):
        from users.funnel import bounded_properties as _bounded
        given = ('channel_given', 'source_type_given', 'invitation_id_given', 'referral_code_given', 'click_id_given',
                 'ttclid_given', 'fbclid_given', 'gclid_given', 'surface_given', 'country_given')
        props = _bounded({'utm_term': 'x' * 3000, 'referral_code': 'ANA', **{key: 'ñ' * 64 for key in given}})
        self.assertEqual(props, {'referral_code': 'ANA', '_truncated': True})
        self.assertFalse([key for key in props if key.endswith('_given')])

    def test_a_click_invitation_id_must_be_an_id(self):
        row = self.ingest('whatsapp', properties={'invitation_id': self.XSS})
        self.assertNotIn('invitation_id', row.properties)
        self.assertEqual(row.properties['invitation_id_given'], self.XSS)
        self.assertEqual(self.ingest('whatsapp', properties={'invitation_id': 'inv-123'}).properties['invitation_id'],
                         'inv-123')

    def test_a_worker_click_drops_odd_labels(self):
        row = self.ingest('direct', source_type=self.XSS, platform='<b>', country='D\nE', session_id='a b<')
        self.assertEqual((row.source_type, row.platform, row.country, row.session_id), ('referral_link', '', '', ''))
        self.assertEqual(row.properties['source_type_given'], self.XSS)
        self.assertNotIn('source_type_given', self.ingest('direct').properties)

    def test_an_invite_click_is_a_send_invite(self):
        row = self.ingest('whatsapp', event_name='invite_link_clicked', source_type='send_invite')
        self.assertEqual(row.source_type, 'send_invite')
        self.assertNotIn('source_type_given', row.properties)
        self.assertEqual(self.ingest('direct', session_id='ab12-cd').session_id, 'ab12-cd')

    def test_app_attribution_channel_is_allowlisted(self):
        from users.referral_mutations import _normalize_attribution_data
        info = SimpleNamespace(context=SimpleNamespace(META={}))
        meta = _normalize_attribution_data({'channel': self.XSS, 'platform': '"><svg', 'country': '<s',
                                            'source_type': self.XSS, 'session_id': '<x>',
                                            'invitation_id': self.XSS}, info)
        self.assertEqual(meta['click_channel'], 'other')
        self.assertEqual(meta['click_channel_given'], self.XSS)
        long_channel = 'c' * 70 + '<'
        self.assertEqual(_normalize_attribution_data({'channel': long_channel}, info)['click_channel_given'],
                         long_channel[:64])
        for key in ('click_platform', 'click_country', 'source_type', 'session_id', 'invitation_id'):
            self.assertNotIn(key, meta)
        self.assertEqual(meta['source_type_given'], self.XSS)
        long_type = 's' * 50 + '<'
        self.assertEqual(_normalize_attribution_data({'source_type': long_type}, info)['source_type_given'], long_type)
        good = _normalize_attribution_data({'channel': 'team', 'platform': 'android', 'country': 've',
                                            'source_type': 'send_invite', 'session_id': 'ab12',
                                            'invitation_id': 'inv-1', 'attach_method': 'deferred_link',
                                            'gclid': 'Cj0KCQ_abc-1'}, info)
        self.assertEqual((good['attach_method'], good['gclid']), ('deferred_link', 'Cj0KCQ_abc-1'))
        # The camelCase keys the app's deep-link metadata carries.
        camel = _normalize_attribution_data({'clickId': 'a' * 32, 'sessionId': 'b' * 32,
                                             'invitationId': 'ph:' + 'c' * 56}, info)
        self.assertEqual((camel['click_id'], camel['session_id'], camel['invitation_id']),
                         ('a' * 32, 'b' * 32, 'ph:' + 'c' * 56))
        bad_click = _normalize_attribution_data({'clickId': '<c>'}, info)
        self.assertNotIn('click_id', bad_click)
        self.assertEqual(bad_click['click_id_given'], '<c>')
        bad_ad = _normalize_attribution_data({'gclid': self.XSS}, info)
        self.assertNotIn('gclid', bad_ad)
        self.assertEqual(bad_ad['gclid_given'], self.XSS)
        self.assertEqual((good['click_channel'], good['click_platform'], good['click_country'],
                          good['source_type'], good['session_id'], good['invitation_id']),
                         ('team', 'android', 'VE', 'send_invite', 'ab12', 'inv-1'))
        self.assertEqual(_normalize_attribution_data({'channel': 'instagram'}, info)['click_channel'], 'instagram')
        self.assertEqual(_normalize_attribution_data({'channel': 'confio.lat'}, info)['click_channel'], 'web')
        self.assertNotIn('click_channel', _normalize_attribution_data({}, info))

    def test_non_string_channels(self):
        from users.funnel import plain_token, referral_click_channel
        for value in (None, 0, '', '   '):
            self.assertEqual(referral_click_channel(value), '')
            self.assertEqual(plain_token(value), '')
        for value in (5, ['whatsapp'], {'a': 1}):
            self.assertEqual(referral_click_channel(value), 'other')
        self.assertEqual(plain_token('a' * 40), 'a' * 32)  # cut, not dropped
        self.assertEqual(plain_token('D\nE', 2), '')  # a newline is never part of a token
        self.assertEqual(plain_token('a' * 31 + '\nzz'), '')

    def test_influencer_attribution_is_read_as_set_referrer_reads_it(self):
        from users.schema import _influencer_attribution
        info = SimpleNamespace(context=SimpleNamespace(META={'REMOTE_ADDR': '1.2.3.4', 'HTTP_USER_AGENT': 'ua'}))
        # graphene's JSONString hands the mutation a dict; no IP or user agent is kept.
        data = _influencer_attribution({'channel': 'x<y', 'platform': '<b>', 'sourceType': '<s>',
                                        'click_channel_given': 'forged', 'k': 1}, info)
        self.assertEqual(data, {'click_channel': 'other', 'click_channel_given': 'x<y', 'source_type_given': '<s>'})
        self.assertEqual(_influencer_attribution({'channel': 'tiktok'}, info), {'click_channel': 'tiktok'})
        self.assertEqual(_influencer_attribution('not json', info), {})
        self.assertEqual(_influencer_attribution(None, info), {})

    def test_a_client_event_drops_labels_that_are_not_plain_tokens(self):
        info = SimpleNamespace(context=SimpleNamespace(META={}, user=None))
        with self.captureOnCommitCallbacks(execute=True):
            TrackFunnelEvent.mutate(None, info, event_name='local_rail_blocked_interest',
                                    channel=self.XSS, source_type=self.XSS, platform='"><', country='<s',
                                    session_id='<x>', properties={})
            TrackFunnelEvent.mutate(None, info, event_name='local_rail_blocked_interest',
                                    channel='receive', source_type='rail_interest', platform='ios', properties={})
        rows = list(FunnelEvent.objects.order_by('id').values_list(
            'channel', 'source_type', 'platform', 'country', 'session_id'))
        self.assertEqual(rows, [('', '', '', '', ''), ('receive', 'rail_interest', 'ios', '', '')])

    def test_a_client_referral_event_takes_its_channel_from_the_allowlist(self):
        info = SimpleNamespace(context=SimpleNamespace(META={}, user=None))
        cases = (('referral_link', 'scam_site'), ('referral_link', self.XSS), ('referral_link', 'confio.lat'),
                 ('send_invite', 'whatsapp'), ('referral_link', ''))
        with self.captureOnCommitCallbacks(execute=True):
            for source_type, channel in cases:
                TrackFunnelEvent.mutate(None, info, event_name='referral_whatsapp_share_tapped',
                                        source_type=source_type, channel=channel, properties={})
        rows = list(FunnelEvent.objects.order_by('id').values_list('channel', 'properties'))
        self.assertEqual([channel for channel, _ in rows], ['other', 'other', 'web', 'whatsapp', ''])
        self.assertEqual([props.get('channel_given') for _, props in rows],
                         ['scam_site', self.XSS, None, None, None])

    def test_a_client_referral_events_ids_and_code_are_checked(self):
        info = SimpleNamespace(context=SimpleNamespace(META={}, user=None))
        with self.captureOnCommitCallbacks(execute=True):
            TrackFunnelEvent.mutate(None, info, event_name='referral_whatsapp_share_tapped',
                                    source_type='send_invite', channel='whatsapp', session_id='ab12-cd',
                                    properties={'invitation_id': self.XSS, 'referral_code': '<x>',
                                                'click_channel': self.XSS, 'gclid': '<g>', 'k': 1})
        row = FunnelEvent.objects.get()
        self.assertEqual(row.session_id, 'ab12-cd')
        self.assertEqual(row.properties, {
            'k': 1, 'click_channel': 'other', 'click_channel_given': self.XSS,
            'invitation_id_given': self.XSS, 'referral_code_given': '<x>', 'gclid_given': '<g>'})

    def test_a_client_referral_events_labels_are_checked(self):
        info = SimpleNamespace(context=SimpleNamespace(META={}, user=None))
        with self.captureOnCommitCallbacks(execute=True):
            TrackFunnelEvent.mutate(None, info, event_name='referral_whatsapp_share_tapped',
                                    source_type='referral_link', channel='whatsapp',
                                    properties={'source_type': self.XSS, 'click_platform': '<b>', 'surface': 'invite',
                                                'country': '<s', 'attach_method': 'deferred_link'})
            TrackFunnelEvent.mutate(None, info, event_name='referral_whatsapp_share_tapped',
                                    source_type='referral_link', channel='ñ' * 40,
                                    properties={'surface': 'invite', 'note': 'x' * 2000})
        first, second = FunnelEvent.objects.order_by('id').values_list('properties', flat=True)
        self.assertEqual(first, {'surface': 'invite', 'attach_method': 'deferred_link',
                                 'property_source_type_given': self.XSS,
                                 'click_platform_given': '<b>', 'country_given': '<s'})
        import json
        from users.funnel import MAX_PROPERTIES_BYTES
        self.assertLessEqual(len(json.dumps(second)), MAX_PROPERTIES_BYTES)
        self.assertEqual(second['channel_given'], 'ñ' * 40)

    def test_a_referral_event_is_checked_whatever_its_source_type(self):
        info = SimpleNamespace(context=SimpleNamespace(META={}, user=None))
        with self.captureOnCommitCallbacks(execute=True):
            TrackFunnelEvent.mutate(None, info, event_name='referral_whatsapp_share_tapped', source_type='x',
                                    channel='<c>', properties={'referral_code': self.XSS, 'invitation_id': '<i>'})
        row = FunnelEvent.objects.get()
        self.assertEqual(row.channel, 'other')
        self.assertEqual(row.properties, {'channel_given': '<c>', 'referral_code_given': self.XSS,
                                          'invitation_id_given': '<i>'})

    def test_an_oversized_referral_event_keeps_its_labels(self):
        from users.funnel import bounded_properties
        props = bounded_properties({'surface': 'invite', 'note': 'x' * 2000, 'click_channel': 'other',
                                    'click_channel_given': 'odd', 'channel_given': 'odd'})
        self.assertEqual(props, {'surface': 'invite', 'click_channel': 'other', 'click_channel_given': 'odd',
                                 'channel_given': 'odd', '_truncated': True})

    def test_an_oversized_referral_event_keeps_its_ids_and_dedupe_key(self):
        info = SimpleNamespace(context=SimpleNamespace(META={}, user=None))
        bsc = '0x' + 'a' * 64
        with self.captureOnCommitCallbacks(execute=True):
            TrackFunnelEvent.mutate(None, info, event_name='whatsapp_share_tapped', source_type='send_invite',
                                    channel='whatsapp', properties={'invitation_id': bsc, 'currency': 'cUSD+',
                                                                    'dedupe_key': 'share:2026-12-09',
                                                                    'note': 'x' * 2100})
        props = FunnelEvent.objects.get().properties
        self.assertEqual({key: props.get(key) for key in ('invitation_id', 'currency', 'dedupe_key', '_truncated')},
                         {'invitation_id': bsc, 'currency': 'cUSD+', 'dedupe_key': 'share:2026-12-09',
                          '_truncated': True})

    def test_a_referral_currency_is_a_token_label(self):
        from users.funnel import clean_referral_properties
        self.assertEqual(clean_referral_properties({'currency': 'cUSD+'}), {'currency': 'cUSD+'})
        self.assertEqual(clean_referral_properties({'currency': '<b>'}), {'currency_given': '<b>'})

    def test_attribution_that_is_not_an_object_is_empty(self):
        from users.referral_mutations import _normalize_attribution_data
        info = SimpleNamespace(context=SimpleNamespace(META={}))
        for value in ('[1]', '"x"', '5'):
            self.assertEqual(_normalize_attribution_data(value, info), {})

    def test_a_country_is_a_whole_code(self):
        from users.funnel import clean_referral_properties, country_code
        self.assertEqual([country_code(v) for v in ('ve', 'T1', 'Mexico', 'xx"><svg', '', None)],
                         ['VE', 'T1', '', '', '', ''])
        self.assertEqual(clean_referral_properties({'country': 'Mexico', 'click_country': 'cl'}),
                         {'country_given': 'Mexico', 'click_country': 'CL'})
        from users.referral_mutations import _normalize_attribution_data
        info = SimpleNamespace(context=SimpleNamespace(META={}))
        self.assertNotIn('click_country', _normalize_attribution_data({'country': 'Chile'}, info))
        self.assertEqual(self.ingest('direct', country='Germany').country, '')

    def test_the_columns_given_channel_is_not_overwritten_by_a_property(self):
        info = SimpleNamespace(context=SimpleNamespace(META={}, user=None))
        with self.captureOnCommitCallbacks(execute=True):
            TrackFunnelEvent.mutate(None, info, event_name='referral_whatsapp_share_tapped', source_type='referral_link',
                                    channel='bar', properties={'channel': 'foo', 'source_type': '<s>'})
        props = FunnelEvent.objects.get().properties
        self.assertEqual(props, {'channel': 'other', 'channel_given': 'bar', 'property_channel_given': 'foo',
                                 'property_source_type_given': '<s>'})

    def test_a_malformed_dedupe_key_still_dedupes(self):
        info = SimpleNamespace(context=SimpleNamespace(META={}, user=None))
        with self.captureOnCommitCallbacks(execute=True):
            for _ in range(2):
                TrackFunnelEvent.mutate(None, info, event_name='referral_whatsapp_share_tapped',
                                        source_type='referral_link', channel='whatsapp',
                                        properties={'dedupe_key': 'share 2026-12-09'})
        self.assertEqual(FunnelEvent.objects.count(), 1)
        self.assertTrue(FunnelEvent.objects.get().properties['dedupe_key'].startswith('h:'))

    def test_an_encoded_code_is_read_decoded(self):
        from users.funnel import referral_code
        self.assertEqual(referral_code('%40ana'), 'ana')
        self.assertEqual(referral_code('%22%3E%3Csvg%2Fonload%3Dalert%281%29%3E'), '')
        self.assertEqual(referral_code('team~abc123'), 'team~abc123')

    def test_a_client_cannot_send_its_own_given_values(self):
        info = SimpleNamespace(context=SimpleNamespace(META={}, user=None))
        with self.captureOnCommitCallbacks(execute=True):
            TrackFunnelEvent.mutate(None, info, event_name='referral_whatsapp_share_tapped',
                                    source_type='referral_link', channel='whatsapp',
                                    properties={'channel_given': '<svg>', 'source_type_given': 'x', 'k': 1})
            TrackFunnelEvent.mutate(None, info, event_name='referral_whatsapp_share_tapped',
                                    source_type='referral_link', channel='odd',
                                    properties={'_truncated': True})
        first, second = FunnelEvent.objects.order_by('id').values_list('properties', flat=True)
        self.assertEqual(first, {'k': 1})
        self.assertEqual(second, {'_truncated': True, 'channel_given': 'odd'})


class GivenChannelForwardingTests(TestCase):
    """The value behind a click_channel 'other' (or a dropped source_type)
    reaches the server-written referral events too."""

    ATTRIBUTION = {'click_channel': 'other', 'click_channel_given': 'newsletter',
                   'source_type_given': 'odd', 'gclid_given': '<g>', 'session_id': 'ab12'}

    def setUp(self):
        from users.models import User
        self.referrer = User.objects.create_user(username='ref', email='ref@x.test', password='x',
                                                 firebase_uid='fb-ref')
        self.user = User.objects.create_user(username='new', email='new@x.test', password='x',
                                             firebase_uid='fb-new')

    def test_referral_attached_and_first_deposit_keep_the_given_values(self):
        from achievements.models import UserReferral
        from ramps.signals import _first_deposit_referral_attribution
        with self.captureOnCommitCallbacks(execute=True):
            UserReferral.objects.create(referred_user=self.user, referrer_user=self.referrer,
                                        referrer_identifier='REF', attribution_data=dict(self.ATTRIBUTION))
        attached = FunnelEvent.objects.get(event_name='referral_attached', user=self.user)
        self.assertEqual(attached.properties['click_channel_given'], 'newsletter')
        self.assertEqual(attached.properties['source_type_given'], 'odd')
        self.assertEqual(attached.properties['gclid_given'], '<g>')
        properties, session_id = _first_deposit_referral_attribution(self.user.id)
        self.assertEqual(UserReferral.objects.get(referred_user=self.user).cohort, 'user_driven')
        self.assertEqual((properties['click_channel_given'], properties['source_type_given'],
                          properties['gclid_given'], session_id), ('newsletter', 'odd', '<g>', 'ab12'))


class ReferralCohortTests(TestCase):
    """A source_type the app sends only sets the cohort when it is a real one."""

    def test_an_odd_source_type_never_becomes_a_cohort(self):
        from achievements.models import UserReferral
        from users.models import User
        from users.referral_mutations import _normalize_attribution_data
        info = SimpleNamespace(context=SimpleNamespace(META={}))
        referrer = User.objects.create_user(username='r', email='r@x.test', password='x', firebase_uid='fb-r')
        cohorts = []
        for name, source_type in (('a', '"><svg/onload=alert(1)>'), ('b', 'send_invite')):
            user = User.objects.create_user(username=name, email=f'{name}@x.test', password='x',
                                            firebase_uid=f'fb-{name}')
            data = _normalize_attribution_data({'source_type': source_type}, info)
            cohorts.append(UserReferral.objects.create(referred_user=user, referrer_user=referrer,
                                                       referrer_identifier='R', attribution_data=data).cohort)
        self.assertEqual(cohorts, ['user_driven', 'send_invite'])


class SetReferrerAttributionTests(TestCase):
    """SetReferrer end to end: hostile labels from the app never reach the
    stored referral or its events."""

    def test_hostile_labels_are_checked_in_the_row_and_its_events(self):
        from achievements.models import UserReferral
        from users.models import User
        from users.referral_mutations import _normalize_attribution_data, register_referrer
        xss = '"><svg/onload=alert(1)>'
        User.objects.create_user(username='inviter', email='i@x.test', password='x', firebase_uid='fb-i')
        user = User.objects.create_user(username='joiner', email='j@x.test', password='x', firebase_uid='fb-j')
        info = SimpleNamespace(context=SimpleNamespace(META={}))
        attribution = _normalize_attribution_data(
            {'channel': xss, 'source_type': xss, 'attach_method': xss, 'platform': xss, 'invitation_id': xss}, info)
        with patch('users.referral_mutations._has_personal_account', return_value=True), \
                self.captureOnCommitCallbacks(execute=True):
            referral, error = register_referrer(user, 'inviter', click_attribution=attribution)
        self.assertIsNone(error)
        data = UserReferral.objects.get(pk=referral.pk).attribution_data
        self.assertEqual((data['click_channel'], data['click_channel_given']), ('other', xss))
        for key in ('source_type', 'attach_method', 'click_platform', 'invitation_id'):
            self.assertNotIn(key, data)
        self.assertEqual(referral.cohort, 'user_driven')
        events = FunnelEvent.objects.filter(user=user, event_name__in=('signup_completed', 'referral_attached'))
        self.assertTrue(events.exists())
        for event in events:
            self.assertEqual(event.properties.get('click_channel'), 'other')
            self.assertNotIn(xss, [str(v) for k, v in event.properties.items() if not k.endswith('_given')])


class ClientLabelsSurviveTests(TestCase):
    """The labels the app really sends pass the plain-token check unchanged."""

    def test_real_app_labels(self):
        info = SimpleNamespace(context=SimpleNamespace(META={}, user=None))
        cases = [('rail_interest', 'receive'), ('rail_interest', 'send'), ('financieras', 'whatsapp'),
                 ('ia_plus', ''), ('smart_account', ''), ('send_invite', 'whatsapp'), ('referral_link', 'whatsapp')]
        with self.captureOnCommitCallbacks(execute=True):
            for source_type, channel in cases:
                TrackFunnelEvent.mutate(None, info, event_name='local_rail_blocked_interest', platform='android',
                                        source_type=source_type, channel=channel, properties={})
        self.assertEqual(list(FunnelEvent.objects.order_by('id').values_list('source_type', 'channel')), cases)

    def test_bounded_properties_that_cannot_be_measured_are_dropped(self):
        from users.funnel import bounded_properties as _bounded
        self.assertEqual(_bounded({'x': object()}), {})


class RealReferralIdsTests(TestCase):
    """Real invitation and ad ids pass whole, on the app's events and its attribution."""

    BSC = '0x' + 'a' * 64
    ALGO = 'ph:' + 'b' * 56

    def test_a_share_event_keeps_real_invitation_ids_and_drops_the_local_key(self):
        info = SimpleNamespace(context=SimpleNamespace(META={}, user=None))
        ids = (self.BSC, self.ALGO, 'bscinvite_+584121234567_1000_cUSD')
        with self.captureOnCommitCallbacks(execute=True):
            for invitation_id in ids:
                TrackFunnelEvent.mutate(None, info, event_name='whatsapp_share_tapped', source_type='send_invite',
                                        channel='whatsapp', properties={'invitation_id': invitation_id})
        stored = list(FunnelEvent.objects.order_by('id').values_list('properties', flat=True))
        self.assertEqual(stored, [{'invitation_id': self.BSC}, {'invitation_id': self.ALGO}, {}])

    def test_attribution_keeps_a_bsc_id_and_an_ad_id_with_a_plus_at_its_end(self):
        from users.referral_mutations import _normalize_attribution_data
        info = SimpleNamespace(context=SimpleNamespace(META={}))
        data = _normalize_attribution_data({'invitationId': self.BSC, 'ttclid': ' ab cd ', 'gclid': '   '}, info)
        self.assertEqual((data['invitation_id'], data['ttclid']), (self.BSC, '+ab+cd+'))
        self.assertNotIn('gclid', data)
        from users.funnel import clean_referral_properties
        self.assertEqual(clean_referral_properties({'gclid': '   '}), {'gclid': ''})
