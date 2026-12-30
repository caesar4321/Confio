import hashlib
import json
from datetime import timedelta
from types import SimpleNamespace

from django.template.loader import render_to_string
from django.test import TestCase
from django.utils.timezone import now

from config import analyst, analyst_memory as m
from config.test_analyst import fixture


def packet(end, value=19):
    data, response = fixture(end)
    data['reports']['ia']['People'][1] = value
    del data['digest']
    data['digest'] = response['digest'] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    return data, analyst.validate(data, response)


def demo(end):
    data, report = packet(end)
    item = dict(author='Claude', version='Claude Opus', direction='up', ref='ia/People',
                text='More people will return after the reminder.')
    return data, report, dict(forecasts=[item], discussion=[dict(author='Codex', text='Watch repeat use.') ])


def page(tab, **params):
    return SimpleNamespace(user=SimpleNamespace(is_active=True, is_superuser=True, is_staff=True),
                           GET=dict(analysis=tab, **params))


class MemoryTests(TestCase):
    def setUp(self):
        self.end = now().replace(minute=0, second=0, microsecond=0) - timedelta(days=61)
        self.args = demo(self.end)

    def test_restore_and_history(self):
        data, report, _ = self.args
        old = dict(packet=data, report=report)
        self.assertTrue(m.restore(old, now()))
        self.assertFalse(m.save(*self.args, now()))
        self.assertFalse(m.Study.objects.exists())
        self.assertEqual(analyst.latest(now()), report)
        self.assertEqual(len(m.view(page('history', report=data['digest']))['rows'][0]['metrics']), 20)
        data['reports']['ia']['People'][0] = 0
        with self.assertRaises(ValueError):
            m.restore(old, now())

    def test_atomic(self):
        self.args[2]['forecasts'][0]['author'] = 'Gemini'
        with self.assertRaises(ValueError):
            m.save(*self.args, now())
        self.assertEqual(m.Report.objects.count(), 0)

    def test_settle(self):
        m.save(*self.args, now())
        for day, value in [(1, 20), (7, 0), (28, 19)]:
            m.save(*packet(self.end+timedelta(days=day), value), {}, now())
        self.assertEqual(m.settle(self.end+timedelta(hours=23)), 0)
        self.assertEqual(m.settle(self.end+timedelta(days=60)), 3)
        self.assertEqual(m.settle(now()), 1)
        self.assertEqual(m.settle(now()), 0)
        result = m.memory()
        self.assertEqual([r['status'] for r in result['reviewed']],
                         ['Inconclusive', 'Contradicted', 'Contradicted', 'Supported'])
        self.assertEqual([r['flat'] for r in result['models']], [0, 0, 1, 0])
        self.assertEqual([r['total'] for r in result['models']], [1, 1, 1, 0])
        self.assertFalse(result['open'])
        for tab in m.TABS:
            view = m.view(page(tab))
            self.assertNotIn('error', view)
            self.assertIn('analyst-memory', render_to_string('admin/dash/_memory.html', dict(memory=view)))
        request = page('models')
        request.user.is_superuser = False
        self.assertIsNone(m.view(request))

    def test_intervention(self):
        m.save(*self.args, now())
        item = dict(kind='deployment', version='release', ref='ia/People', text='A shorter flow.',
                    direction='up', digest=self.args[0]['digest'], started=(self.end+analyst.HOUR).isoformat())
        with self.assertRaises(ValueError):
            m.change(item, now())
        m.Report.objects.update(recorded=self.end)
        self.assertTrue(m.change(item, now()))
        self.assertFalse(m.change(item, now()))
        m.save(*packet(self.end+timedelta(hours=26)), {}, now())
        m.settle(now())
        self.assertTrue(m.assessments().get(day=1, study__kind='forecast').overlap)
        self.assertFalse(m.assessments().get(day=1, study__kind='deployment').overlap)
        self.assertEqual(len(m.memory()['changes']), 4)

    def test_late_publication_and_missing_values(self):
        m.save(*self.args, now())
        due = self.end + timedelta(days=1)
        m.save(*packet(due, None), {}, now())
        self.assertEqual(m.settle(due + m.GRACE), 0)
        m.save(*packet(due + timedelta(hours=5), 0), {}, now())
        self.assertEqual(m.settle(due + m.GRACE + timedelta(minutes=20)), 1)
        self.assertEqual(m.memory()['reviewed'][0]['actual'], 0)

    def test_later_report_arriving_first(self):
        m.save(*self.args, now())
        due = self.end + timedelta(days=1)
        m.save(*packet(due + analyst.HOUR, 0), {}, now())
        self.assertEqual(m.settle(due + timedelta(minutes=65)), 0)
        m.save(*packet(due, 25), {}, now())
        self.assertEqual(m.settle(due + timedelta(minutes=80)), 1)
        self.assertEqual(m.memory()['reviewed'][0]['status'], 'Supported')
