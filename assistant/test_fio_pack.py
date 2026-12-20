import tempfile
from pathlib import Path
from unittest.mock import patch

from django.test import TestCase
from . import fio_pack as fio


class FioReleaseTests(TestCase):
    root = '/graphql/fio/v1/'

    # The production pool cleanup would close the TestCase transaction.
    @patch("config.middleware.close_old_connections", lambda: None)
    def test_version_and_all_sprites(self):
        result = self.client.get(self.root+'manifest.json')
        self.assertEqual(result.status_code, 200)
        pack = result.json()
        self.assertEqual(pack['schema'], 1)
        self.assertEqual(len(pack['assets']), 20)
        self.assertEqual(self.client.get(self.root+'manifest.json', HTTP_IF_NONE_MATCH=result['ETag']).status_code, 304)
        for slot, item in pack['assets'].items():
            res = self.client.get(self.root+item['sha']+'.png')
            self.assertEqual(res.status_code, 200, slot)
            self.assertEqual(fio.sha(res.content), item['sha'])
            self.assertIn('immutable', res['Cache-Control'])
            self.assertEqual(fio.inspect_png(res.content, item['cols'], item['rows']), item['cell'])
        self.assertEqual(self.client.post(self.root+'manifest.json').status_code, 405)
        self.assertEqual(self.client.get(self.root+'0'*64+'.png').status_code, 404)

    def test_add_new_named_clip_and_rollback_without_changing_app(self):
        with tempfile.TemporaryDirectory() as directory:
            lib = Path(directory)
            config = lib/'pack.json'
            config.write_bytes(fio.CONFIG.read_bytes())
            with patch.object(fio, 'LIB', lib), patch.object(fio, 'CONFIG', config):
                initial = fio.catalog()
                original = initial['assets']['body.wait']['name']
                # Re-encode the fixture at another compression level to get a new content ID.
                from PIL import Image
                png = lib/'test.png'
                with Image.open(fio.bundled('body.wait')) as image:
                    image.save(png, compress_level=2)
                with patch('sys.argv',['fio','body.wait','qa_wait','--image',str(png),'--ms','1400']):
                    fio.main()
                pack = fio.catalog()
                self.assertNotEqual(initial['version'], pack['version'])
                item = pack['assets']['body.wait']
                self.assertEqual(fio.payload(item['sha']), png.read_bytes())
                self.assertEqual(item['ms'], 1400)
                with patch('sys.argv',['fio','body.wait',original]):
                    fio.main()
                self.assertEqual(initial, fio.catalog())
                (lib/(item['sha']+'.png')).write_bytes(b'damaged')
                self.assertIsNone(fio.payload(item['sha']))

    def test_invalid_layout(self):
        item = fio.catalog()['assets']['face.listening']
        for extra in [dict(rows=2), dict(cols=100), dict(cycles=-1), dict(sha='../path')]:
            with self.assertRaises(ValueError):
                fio.validate('face.listening', {**item, **extra})
