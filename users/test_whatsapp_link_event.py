"""What the WhatsApp screen may report: three steps it saw, and nothing else it sends."""
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from users.funnel_schema import TrackFunnelEvent


class WhatsAppLinkEventTests(SimpleTestCase):
    def track(self, properties):
        info = SimpleNamespace(context=SimpleNamespace(META={}, user=None))
        with patch('users.funnel.emit_event') as emit, patch('users.funnel_schema._cached_ip_country', return_value=''):
            out = TrackFunnelEvent.mutate(None, info, event_name='whatsapp_link_funnel',
                                          properties=json.dumps(properties))
        return out, emit

    def test_a_screen_step_is_kept_alone(self):
        for stage in ('sheet_opened', 'code_copied', 'whatsapp_opened'):
            out, emit = self.track({'stage': stage, 'phone': '+59171234567', 'code': 'ABCD-EFGH'})
            self.assertEqual(set(emit.call_args.kwargs['properties']), {'stage', 'app_version'})
            self.assertEqual(emit.call_args.kwargs['properties']['stage'], stage)
            self.assertEqual(emit.call_args.kwargs['source_type'], 'whatsapp_link')

    def test_the_app_cannot_write_the_servers_steps(self):
        for properties in ({'stage': 'linked'}, {'stage': 'code_asked'}, {'stage': 'cancelled'}, {}, {'stage': ['x']}):
            out, emit = self.track(properties)
            self.assertFalse(out.recorded)
            emit.assert_not_called()
