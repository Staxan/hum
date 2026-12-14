"""Isolated UI contract tests. Optional Playwright with Chromium."""
import unittest
from pathlib import Path
from urllib.parse import urlsplit

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

WEB = Path(__file__).resolve().parents[1] / 'web'


@unittest.skipUnless(sync_playwright, 'Playwright required')
class ProviderUI(unittest.TestCase):
    def setUp(self):
        assert sync_playwright
        pw = sync_playwright().start()
        self.addCleanup(pw.stop)
        try:
            browser = pw.chromium.launch()
        except Exception as exc:
            if "Executable doesn't exist" in str(exc):
                self.skipTest('Playwright Chromium required')
            raise
        self.addCleanup(browser.close)
        self.page = browser.new_page(viewport={'width': 390, 'height': 844})
        self.page.set_default_timeout(1800)
        self.errors, self.providers, self.calls = [], [], []
        self.page.on('pageerror', self.errors.append)
        self.page.route('**/*', self.route)

    def route(self, route):
        path = urlsplit(route.request.url).path
        if not path.startswith('/api/'):
            return route.fulfill(path=WEB / (path.strip('/') or 'index.html'))
        body = route.request.post_data_json
        self.calls.append((path, body))
        result: dict = dict(ok=True, providers=self.providers, agents=[dict(id='agent')],
                      events=[], rules=[], models=[], favorites=[])
        if path == '/api/providers/manage':
            if body['action'] == 'enable':
                self.providers[0]['in_use'] = False  # Agent switched before next refresh.
            if body['action'] == 'delete':
                self.providers.clear()
            else:
                self.providers[0]['enabled'] = body['action'] == 'enable'
        if path == '/api/providers/models':
            result['models'] = ['m1', 'm2']
        if path == '/api/providers/test':
            self.tested = body
            result['ticket'] = 'checked'
        if path == '/api/providers/save':
            result['provider'] = self.provider(models=self.tested['models'])
            self.providers[:] = [result['provider']]
        route.fulfill(json=result)

    def provider(self, **values):
        return dict(id='unorouter', name='UnoRouter', base_url='https://api.unorouter.com/v1',
                    api_mode='chat_completions', enabled=True, has_key=True, editable=True,
                    in_use=False, source='api', models=['m1']) | values

    def start(self, *providers):
        self.providers.extend(providers)
        self.page.goto('http://hum.test/', wait_until='networkidle')
        self.assertNotIn('/api/catalog', dict(self.calls))
        self.assertFalse(self.errors)
        self.assertTrue(self.page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
        return self.page

    def test_first_run(self):
        p = self.start()
        self.assertIn('1.1.1', p.title())
        self.assertIn('Подключений пока нет', p.inner_text('body'))
        self.assertTrue(p.is_disabled('.card'))
        p.click('#providers button')
        for name, url, mode in [('UnoRouter', 'https://api.unorouter.com/v1', 'chat_completions'),
                                ('Xingchi', 'https://api.xingchiapi.com/v1', 'codex_responses')]:
            p.select_option('#preset', label=name)
            self.assertEqual([p.input_value('#' + k) for k in ('nm', 'url', 'mode')], [name, url, mode])
        self.assertNotIn('/api/catalog', dict(self.calls))

    def test_manage(self):
        p = self.start(self.provider(in_use=True))
        self.assertTrue(p.is_disabled('[data-action=delete]'))
        notices = []
        def accept(dialog):
            notices.append(dialog.message)
            dialog.accept()
        p.on('dialog', accept)
        for action, caption in [('disable', 'Выключить'), ('enable', 'Включить'), ('delete', 'Удалить')]:
            p.get_by_text(caption, exact=True).click()
            p.wait_for_function("document.querySelector('#total').textContent === '0'" if action == 'delete'
                                else f"document.querySelectorAll('nav button').length === {1 if action == 'disable' else 2}")
            self.assertEqual(dict(self.calls)['/api/providers/manage'], dict(provider_id='unorouter', action=action))
        self.assertIn('используется', notices[0])
        self.assertNotIn('/api/catalog', dict(self.calls))
        self.assertFalse(self.errors)

    def test_edit(self):
        p = self.start(self.provider(in_use=True))
        p.click('[data-action=edit]')
        self.assertIn('используется', p.inner_text('#wizard'))
        self.assertEqual(p.input_value('#key'), '')
        for _ in range(3):
            p.click('#next')
        p.wait_for_selector('#confirmation')
        for action in ('models', 'test'):
            payload = dict(self.calls)['/api/providers/' + action]
            self.assertEqual(payload['edit_id'], 'unorouter')
            self.assertEqual(payload['api_key'], '')
        self.assertNotIn('/api/providers/save', dict(self.calls))
        p.click('#next')
        p.wait_for_selector('#catalog')
        self.assertEqual(dict(self.calls)['/api/providers/save'], {'ticket': 'checked'})
        self.assertEqual(p.locator('nav [data-page=unorouter]').count(), 1)
        self.assertFalse(self.errors)

    def test_replace_key_manual(self):
        p = self.start(self.provider(source='manual'))
        p.click('[data-action=edit]')
        p.fill('#url', 'https://example.org/v1')
        p.click('#next')
        self.assertIn('новый ключ', p.inner_text('#err'))
        p.fill('#key', 'fixture-replacement')
        p.click('#next')
        self.assertEqual(p.input_value('#ids'), 'm1')
        p.fill('#ids', 'm2')
        p.click('#next')
        p.click('#next')
        p.wait_for_selector('#confirmation')
        self.assertEqual(self.tested['api_key'], 'fixture-replacement')
        self.assertEqual(self.tested['models'], ['m2'])
        self.assertNotIn('/api/providers/models', dict(self.calls))

    def test_imported_without_key(self):
        p = self.start(self.provider(source='profiles', editable=False, has_key=False))
        self.assertIn('Нет ключа', p.inner_text('#providers'))
        self.assertFalse(p.locator('#providers [data-action]').count())
        self.assertTrue(p.is_disabled('.card'))

    def test_create(self):
        self.page.set_viewport_size({'width': 1240, 'height': 850})
        p = self.start()
        p.click('#add')
        p.select_option('#preset', label='UnoRouter')
        p.fill('#key', 'fixture-value')
        for _ in range(3):
            p.click('#next')
        p.wait_for_selector('#confirmation')
        self.assertNotIn('edit_id', self.tested)
        self.assertNotIn('/api/catalog', dict(self.calls))
        with p.expect_request('**/api/catalog?provider=unorouter'):
            p.click('#next')
        p.click('nav [data-page=""]')
        self.assertEqual(p.locator('.provider').count(), 1)
        self.assertFalse(self.errors)
