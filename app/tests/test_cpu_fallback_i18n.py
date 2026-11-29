"""Processor-fallback notices are desktop-catalogue messages.

English defines the keys. Other shipped catalogues omit them, which is how an
untranslated message falls back to English. A locale that does translate a key
is used for that notice. Needs Node; skipped without it.
"""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which('node')
KEYS = {
    'chat.local.readyProcessor': 'Local AI ready · on the processor',
    'chat.local.availableProcessor': 'Local AI available · the graphics chip could not load the model, so the next question uses the processor',
    'chat.local.startingProcessor': 'The graphics chip could not load the model. Starting on the processor…',
    'chat.local.startingProcessorPercent': 'The graphics chip could not load the model. Starting on the processor {pct}%',
    'chat.local.startingProcessorProgress': 'The graphics chip could not load the model. Starting on the processor… {pct}%',
    'about.local.runningProcessor': 'Local AI: {name}, running now on the processor.',
    'about.local.startingProcessor': 'Local AI: {name}, starting on the processor.',
}
RUN = r"""
const fs = require('fs');
const path = require('path');
const root = process.argv[1];
const createI18n = require(path.join(root, 'web/i18n-core.js'));
const en = JSON.parse(fs.readFileSync(path.join(root, 'translations/desktop/en.json'), 'utf8'));
const es = {
  'chat.local.readyProcessor': 'IA local lista · en el procesador',
  'chat.local.startingProcessorPercent': 'En el procesador {pct}%',
  'about.local.runningProcessor': 'IA local: {name}, en el procesador.',
};
const engine = createI18n({ catalogs: { en, 'es-419': es }, locale: 'es-419' });
globalThis.LastbookI18n = { t(key, params) { return engine.t(key, params); } };
const app = fs.readFileSync(path.join(root, 'web/app.js'), 'utf8');
const chat = fs.readFileSync(path.join(root, 'web/chat.js'), 'utf8');
const escLine = app.split('\n').find(line => /^const esc\s*=/.test(line));
const src = chat.replace('return { page, count };', 'return { localLine, workLabel };');
if (src === chat) throw new Error('chat.js no longer ends with return { page, count }');
const stubs = [escLine, 'const localStorage = { getItem: () => null, setItem() {} };', 'const addEventListener = () => {};'].join('\n');
const { localLine, workLabel } = new Function(stubs + '\n' + src + '\nreturn Chat;')();
const start = app.indexOf('function catalogueText(');
const end = app.indexOf('async function localAI(');
if (start < 0 || end < start) throw new Error('localAbout helpers moved');
const localAbout = new Function('esc', app.slice(start, end) + '\nreturn localAbout;')(new Function(escLine + '\nreturn esc;')());
const shippedEs = JSON.parse(fs.readFileSync(path.join(root, 'translations/desktop/es-419.json'), 'utf8'));
const shipped = createI18n({ catalogs: { en, 'es-419': shippedEs }, locale: 'es-419' });
const ready = localLine({ state: 'ready', cpu_fallback: true });
const out = {
  ready, available: localLine({ state: 'stopped', cpu_fallback: true }),
  loading: localLine({ state: 'loading', cpu_fallback: true, pct: 40 }),
  loadingPlain: localLine({ state: 'loading', cpu_fallback: true }),
  work: workLabel({ cpu: true, state: 'starting', pct: 40 }),
  workPlain: workLabel({ cpu: true, state: 'starting' }),
  aboutReady: localAbout({ local: { state: 'ready', cpu_fallback: true, name: 'Gemma <b>', placement: [] } }),
  aboutLoading: localAbout({ local: { state: 'loading', cpu_fallback: true, name: 'Gemma', placement: [] } }),
  shippedReady: shipped.t('chat.local.readyProcessor'),
  shippedMissing: shipped.t('chat.local.notARealKey') ?? null,
};
delete globalThis.LastbookI18n;
out.readyBare = localLine({ state: 'ready', cpu_fallback: true });
out.aboutBare = localAbout({ local: { state: 'loading', cpu_fallback: true, name: 'Gemma', placement: [] } });
process.stdout.write(JSON.stringify(out));
"""


class CatalogueKeys(unittest.TestCase):
    def test_english_defines_the_fallback_notices(self):
        english = json.loads((ROOT / 'translations/desktop/en.json').read_text(encoding='utf-8'))
        for key, text in KEYS.items():
            self.assertEqual(english.get(key), text)

    def test_other_catalogues_omit_the_new_keys(self):
        # Untranslated messages are left out. The runtime falls back to English.
        for name in ('es-419.json', 'zh-Hans.json', 'de.json'):
            catalogue = json.loads((ROOT / 'translations/desktop' / name).read_text(encoding='utf-8'))
            for key in KEYS:
                self.assertNotIn(key, catalogue, name)


@unittest.skipUnless(NODE, 'needs Node')
class CatalogueLookup(unittest.TestCase):
    def run_script(self):
        result = subprocess.run([NODE, '-e', RUN, str(ROOT)], capture_output=True, text=True, check=True, encoding='utf-8')
        return json.loads(result.stdout)

    def test_a_translated_locale_is_used_and_a_missing_key_stays_english(self):
        got = self.run_script()
        self.assertEqual(got['ready'][1], 'IA local lista · en el procesador')
        self.assertEqual(got['ready'][2], 'chat.local.readyProcessor')
        self.assertEqual(got['available'][1], KEYS['chat.local.availableProcessor'])
        self.assertEqual(got['available'][2], 'chat.local.availableProcessor')
        self.assertEqual(got['loading'][1], 'En el procesador 40%')
        self.assertEqual(got['loading'][2], 'chat.local.startingProcessorPercent')
        self.assertEqual(got['loadingPlain'][1], KEYS['chat.local.startingProcessor'])
        self.assertEqual(got['work'], 'The graphics chip could not load the model. Starting on the processor… 40%')
        self.assertEqual(got['workPlain'], KEYS['chat.local.startingProcessor'])
        self.assertIn('data-i18n="about.local.runningProcessor"', got['aboutReady'])
        self.assertIn('IA local: Gemma &lt;b&gt;, en el procesador.', got['aboutReady'])
        self.assertNotIn('<b>', got['aboutReady'])
        self.assertIn('data-i18n="about.local.startingProcessor"', got['aboutLoading'])
        self.assertIn('Local AI: Gemma, starting on the processor.', got['aboutLoading'])
        self.assertEqual(got['shippedReady'], KEYS['chat.local.readyProcessor'])
        self.assertIsNone(got['shippedMissing'])
        self.assertEqual(got['readyBare'][1], KEYS['chat.local.readyProcessor'])
        self.assertIn('Local AI: Gemma, starting on the processor.', got['aboutBare'])


if __name__ == '__main__':
    unittest.main()
