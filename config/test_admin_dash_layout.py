from django.template.loader import render_to_string
from django.test import SimpleTestCase, override_settings


@override_settings(LANGUAGE_CODE="en-us")
class MailboxPresentationTests(SimpleTestCase):
    def render(self, **mailbox):
        return render_to_string('admin/dash/_connections.html', {
            'ia': {'connections': {'mailbox': mailbox}, 'window_days': 30},
        })

    def test_independent_rates_use_lifetime_addresses(self):
        html = self.render(
            activation=[dict(total=5, received=0, sent=1, received_pct=0, sent_pct=20),
                        dict(label='Posted', total=2, received=0, sent=1, received_pct=0, sent_pct=50),
                        dict(label='No welcome', total=3, received=0, sent=0, received_pct=0, sent_pct=0)],
            active=dict(real=4, team=2), paused=dict(real=1, team=0))
        order = ['Total mailboxes', '0/5', '1/5', '0/2', '1/2', '0/3', 'Mailbox activity', 'WhatsApp']
        positions = [html.index(item) for item in order]
        self.assertEqual(positions, sorted(positions))
        self.assertIn('50.0%', html)
        self.assertNotIn('1/4', html)
        self.assertIn('SES acceptance does not confirm delivery', html)

    def test_unavailable_differs_from_empty(self):
        self.assertIn('Mailbox activation unavailable', self.render())
        html = self.render(activation=[dict(total=0), dict(total=0, label='<empty>')])
        self.assertIn('No addresses', html)
        self.assertNotIn('0/0', html)
        self.assertIn('&lt;empty&gt;', html)

    def test_large_denominators_use_roomy_cards(self):
        html = self.render(activation=[dict(total=5678, received=1234, sent=4321)])
        self.assertIn('mail-stats wide-counts', html)
        self.assertIn('1,234/5,678', html)
