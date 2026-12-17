"""Update now on Windows (app/update_windows.py): the feed's installer, checked, then opened. Never shipped.

The button stays off (ENABLED is false, and PUBLISHER is empty). These tests call the check itself with a stand-in for
Authenticode, against test_setup.py's local HTTPS server. No Windows, and no real signature, is required.

  python3 -B app/tests/test_update_windows.py
"""
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1])]
import test_setup as T            # noqa: E402
import update_windows as W        # noqa: E402
from engine import update         # noqa: E402
from engine.setup import download # noqa: E402

ALLOWED = {'127.0.0.1'}
ROOT = HERE.parents[1]
BODY = b'MZ-lastbook-setup-fixture'
SHA = hashlib.sha256(BODY).hexdigest()
SIGNED = {'ok': True, 'timestamped': True, 'subject': 'CN=Lastbook, O=Lastbook'}


def signed(path):
    return dict(SIGNED)


class UpdateWindowsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.files = T.Files()
        cls.srv, cls.ctx, cls.base = T.start_server(cls.tmp, cls.files)

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.opened = []
        self.closed = []
        self.files.log.clear()
        self.saved = update.NATIVE

    def tearDown(self):
        update.NATIVE = self.saved

    def offer(self, version='1.2.0', body=BODY, **kw):
        url = kw.get('url', f'{self.base}/Lastbook-{version}-Setup.exe')
        windows = {'version': version, 'min_os': kw.get('min_os', '10.0'), 'url': url,
                   'size': kw.get('size', len(body)), 'sha256': kw.get('sha256', hashlib.sha256(body).hexdigest())}
        self.files.data['app-v1.json'] = json.dumps({'version': 1, 'windows': windows}).encode()
        self.files.data[f'Lastbook-{version}-Setup.exe'] = body

    def fetch(self, current='1.1.2', publisher='Lastbook', inspect=signed, **kw):
        return W.verified_installer(current, self.folder, feed_url=f'{self.base}/app-v1.json', allowed=ALLOWED,
                                    context=self.ctx, product=False, publisher=publisher, inspect=inspect,
                                    launch=self.opened.append, quit=lambda: self.closed.append(True), **kw)

    def names(self):
        return [name for name, *_ in self.files.log]

    def test_the_button_stays_off(self):
        src = (ROOT / 'app' / 'update_windows.py').read_text(encoding='utf-8')
        self.assertIn('\nENABLED = False\n', src)
        self.assertIn("PUBLISHER = ''  # PLACEHOLDER", src)
        self.assertNotIn('farbood', src.casefold())
        self.assertFalse(W.button_ready())
        native = W.configure(update, lambda: None)
        self.assertIs(update.NATIVE, native)
        self.assertFalse(native.ready())
        self.assertEqual(native.begin(), {'error': W.NOT_READY})
        shell = (ROOT / 'app' / 'shell_windows.py').read_text(encoding='utf-8')
        body = shell[shell.index('    def build('):shell.index('    def fit_min(')]
        self.assertLess(body.index('_configure_update_now()'), body.index('Application.Run'))
        with mock.patch.object(W, 'ENABLED', True), mock.patch.object(W, 'PUBLISHER', 'Lastbook'):
            self.assertFalse(W.button_ready())   # still not Windows
            with mock.patch.object(W.sys, 'platform', 'win32'):
                self.assertTrue(W.button_ready())
            with mock.patch.object(W, 'PUBLISHER', 'ab' * 20), mock.patch.object(W.sys, 'platform', 'win32'):
                self.assertFalse(W.button_ready())   # a thumbprint is not the publisher identity

    def test_a_matching_installer_is_opened_and_the_app_is_closed(self):
        self.offer()
        path = self.fetch()
        self.assertEqual(self.opened, [path])
        self.assertEqual(self.closed, [True])
        self.assertEqual(path.read_bytes(), BODY)
        self.assertEqual(path.name, 'Lastbook-1.2.0-Setup.exe')
        self.assertIn('app-v1.json', self.names())
        self.assertIn('Lastbook-1.2.0-Setup.exe', self.names())

    def test_the_feed_hash_size_and_address_are_the_ones_that_count(self):
        self.offer(sha256='0' * 64)
        with self.assertRaises(W.Refused) as caught:
            self.fetch()
        self.assertEqual(caught.exception.message, W.MISMATCH)
        self.assertEqual(self.opened, [])
        self.assertFalse(self.folder.joinpath('Lastbook-1.2.0-Setup.exe').exists())

        self.offer(url='https://downloads.lastbook.org/Lastbook-1.2.0-Setup.exe')
        self.files.log.clear()
        with self.assertRaises(W.Refused) as caught:
            self.fetch()
        self.assertIn('did not name', caught.exception.message)
        self.assertNotIn('Lastbook-1.2.0-Setup.exe', self.names())

        self.offer(url='https://evil.example/Lastbook-1.2.0-Setup.exe')
        with self.assertRaises(W.Refused):
            self.fetch()
        self.assertEqual(self.opened, [])

        self.offer(url=f'{self.base}/Lastbook-9.9.9-Setup.exe')   # the path is not the version's own file
        with self.assertRaises(W.Refused):
            self.fetch()

    def test_a_bad_signature_or_the_wrong_publisher_is_not_opened(self):
        self.offer()
        for info in ({'ok': False, 'timestamped': True, 'subject': SIGNED['subject']},
                     {'ok': True, 'timestamped': False, 'subject': SIGNED['subject']},
                     {'ok': True, 'timestamped': True, 'subject': 'CN=Other, O=Other'}):
            self.opened.clear()
            with self.assertRaises(W.Refused) as caught:
                self.fetch(inspect=lambda path, info=info: dict(info))
            self.assertEqual(caught.exception.message, W.UNSIGNED)
            self.assertEqual(self.opened, [])
            self.assertFalse(any(self.folder.iterdir()))
        with self.assertRaises(W.Refused):
            self.fetch(publisher='')
        with self.assertRaises(W.Refused):
            self.fetch(publisher='ab' * 32)   # looks like a SHA-256 thumbprint
        self.assertEqual(self.opened, [])

    def test_cancel_leaves_no_installer(self):
        self.offer()
        control = download.Control()
        control.stop('cancelled')
        with self.assertRaises(W.Refused) as caught:
            self.fetch(control=control)
        self.assertEqual(caught.exception.message, W.CANCELLED)
        self.assertEqual(self.opened, [])
        self.assertEqual(self.closed, [])
        self.assertFalse(any(self.folder.iterdir()))

    def test_an_older_or_unreadable_feed_does_not_download(self):
        self.offer(version='1.1.2')
        with self.assertRaises(W.Refused):
            self.fetch(current='1.1.2')
        self.assertNotIn('Lastbook-1.1.2-Setup.exe', self.names())
        self.files.data['app-v1.json'] = b'{'
        with self.assertRaises(W.Refused):
            self.fetch()
        self.assertEqual(self.opened, [])

    def test_product_rules_and_publisher_match(self):
        self.assertTrue(W.url_is_exact('https://downloads.lastbook.org/Lastbook-1.2.0-Setup.exe', '1.2.0', {W.HOST}, True))
        for url in ('https://downloads.lastbook.org:8443/Lastbook-1.2.0-Setup.exe',
                    'https://user:pw@downloads.lastbook.org/Lastbook-1.2.0-Setup.exe',
                    'https://downloads.lastbook.org/Lastbook-1.2.0-Setup.exe?x=1',
                    'https://github.com/Lastbook-1.2.0-Setup.exe',
                    'http://downloads.lastbook.org/Lastbook-1.2.0-Setup.exe',
                    'https://pub-28c3cc06eb774c5cac057e6c9343efbd.r2.dev/Lastbook-1.2.0-Setup.exe'):
            self.assertFalse(W.url_is_exact(url, '1.2.0', {W.HOST}, True), url)
        doc = {'version': 1, 'windows': {'version': '1.2.0', 'url': 'https://downloads.lastbook.org/Lastbook-1.2.0-Setup.exe',
                                         'size': 10, 'sha256': 'ab' * 32, 'min_os': '10.0'}}
        self.assertEqual(W.parse_offer(doc, '1.1.0', {W.HOST}, True, '10.0.26200')['sha256'], 'ab' * 32)
        with self.assertRaises(W.Refused):
            W.parse_offer(doc, '1.1.0', {W.HOST}, True, '6.1')
        self.assertFalse(W.publisher_matches(SIGNED['subject'], ''))
        self.assertFalse(W.publisher_matches('CN=Lastbook', 'cd' * 20))
        self.assertTrue(W.publisher_matches(SIGNED['subject'], 'Lastbook'))
        self.assertTrue(W.publisher_matches(SIGNED['subject'], SIGNED['subject']))
        self.assertFalse(W.signature_accept({'ok': True, 'timestamped': True, 'subject': 'CN=Lastbook'}, ''))
        self.assertEqual(W.windows_signature(self.folder / 'missing'), {'ok': False, 'timestamped': False, 'subject': ''})

    def test_begin_does_not_download_while_the_button_is_off(self):
        self.offer()
        native = W.Native(lambda: None)
        with mock.patch.object(W, 'verified_installer') as run:
            self.assertIn('download page', native.begin()['error'])
            run.assert_not_called()


if __name__ == '__main__':
    unittest.main(verbosity=2)
