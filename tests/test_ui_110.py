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
            import os
            browser = pw.chromium.launch(executable_path=os.getenv('HUM_TEST_CHROMIUM'))
        except Exception as exc:
            if "Executable doesn't exist" in str(exc):
                self.skipTest('Playwright Chromium required')
            raise
        self.addCleanup(browser.close)
        self.page = browser.new_page(viewport={'width': 390, 'height': 844})
        self.page.set_default_timeout(1800)
        self.errors, self.providers, self.calls = [], [], []
        self.items = []
        self.page.on('pageerror', lambda error: self.errors.append(error))
        self.page.route('**/*', self.route)

    def route(self, route):
        path = urlsplit(route.request.url).path
        if not path.startswith('/api/'):
            return route.fulfill(path=WEB / (path.strip('/') or 'index.html'))
        body = route.request.post_data_json
        self.calls.append((path, body))
        result: dict = dict(ok=True, providers=self.providers, agents=[dict(id='agent'), dict(id='beta')],
                      events=[], rules=[], models=[], favorites=[])
        if path.startswith('/api/proxy/'):
            result = dict(ok=True, type='http', host='proxy.test', port=8080, has_auth=True)
            if path.endswith('/check'):
                result = dict(ok=True, ip='192.0.2.1')
        if path == '/api/migration/scan':
            result['items'] = self.items if body['profile'] == 'beta' else []
        if path == '/api/migration/apply':
            self.items = []
        if path == '/api/catalog':
            result['models'] = [dict(id='m1', is_free=True)]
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
        if path == '/api/providers/save':
            result['provider'] = self.provider(models=body.get('models'))
            self.providers[:] = [result['provider']]
        route.fulfill(json=result)

    def provider(self, **values):
        return dict(id='unorouter', name='UnoRouter', base_url='https://api.unorouter.com/v1',
                    api_mode='chat_completions', enabled=True, has_key=True, editable=True,
                    in_use=False, source='api', models=['m1']) | values

    def test_general_settings(self):
        self.start(self.provider())
        p = self.page
        p.click('#gear')
        p.select_option('#settings select', 'en')
        p.click('[data-id="light"]')
        p.click('[data-tab="1"]')
        p.click('[data-id="30"]')
        p.click('#settings-save')
        p.reload(wait_until='networkidle')
        self.assertEqual(p.locator('html').get_attribute('lang'), 'en')
        self.assertEqual(p.input_value('#period'), '30')
        self.assertTrue(p.evaluate('document.documentElement.classList.contains("light")'))
        p.click('#gear')
        p.select_option('#settings select', 'zh')
        p.click('[data-id="dark"]')
        p.keyboard.press('Escape')
        self.assertEqual(p.locator('html').get_attribute('lang'), 'en')
        p.click('#gear')
        p.click('[data-tab="3"]')
        p.click('#check-version')
        p.wait_for_selector('#version-status.warn')
        self.assertFalse(self.errors)
        self.assertTrue(p.eval_on_selector('#settings', 'e=>e.scrollWidth<=e.clientWidth'))

    def start(self, *providers):
        self.providers.extend(providers)
        self.page.goto('http://hum.test/', wait_until='networkidle')
        self.assertNotIn('/api/catalog', dict(self.calls))
        self.assertFalse(self.errors)
        self.assertTrue(self.page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
        return self.page

    def choose_agent(self, page):
        self.assertFalse(page.is_visible('#key'))
        page.select_option('#profile', 'beta')
        page.click('#next')

    def test_first_run(self):
        p = self.start()
        self.assertIn('1.3.0', p.title())
        self.assertIn('Подключений пока нет', p.inner_text('body'))
        self.assertTrue(p.is_disabled('.card'))
        p.click('#providers button')
        self.choose_agent(p)
        for name, url, mode in [('UnoRouter', 'https://api.unorouter.com/v1', 'chat_completions'),
                                ('Xingchi', 'https://api.xingchiapi.com/v1', 'codex_responses')]:
            p.select_option('#preset', label=name)
            self.assertEqual([p.input_value('#' + k) for k in ('nm', 'url', 'mode')], [name, url, mode])
        self.assertNotIn('/api/catalog', dict(self.calls))

    def test_proxy(self):
        p = self.start()
        p.click('[data-settings=beta]')
        p.wait_for_selector('#proxy-type:enabled')
        self.assertEqual(dict(self.calls)['/api/proxy/read'], {'profile': 'beta'})
        self.assertEqual(p.input_value('#proxy-host'), 'proxy.test')
        self.assertEqual(p.input_value('#proxy-user'), '')
        self.assertEqual(p.input_value('#proxy-password'), '')
        self.assertEqual(p.eval_on_selector_all('#proxy-type option', 'a=>a.map(x=>x.value)'),
                         ['direct', 'http', 'https', 'socks5'])
        p.select_option('#proxy-type', 'socks5')
        p.fill('#proxy-user', 'fixture-user')
        p.fill('#proxy-password', 'fixture-password')
        p.click('#proxy-check')
        p.get_by_text('192.0.2.1', exact=False).wait_for()
        p.click('#proxy-save')
        p.wait_for_function("document.querySelector('#proxy-password').value === ''")
        self.assertEqual(p.input_value('#proxy-user'), '')
        for action in ('check', 'save'):
            self.assertEqual(dict(self.calls)['/api/proxy/' + action], dict(
                profile='beta', type='socks5', host='proxy.test', port=8080,
                username='fixture-user', password='fixture-password', clear_auth=False))
        p.check('#proxy-clear')
        with p.expect_request('**/api/proxy/save') as request:
            p.click('#proxy-save')
        self.assertTrue((request.value.post_data_json or {})['clear_auth'])
        p.select_option('#proxy-type', 'direct')
        self.assertFalse(p.is_visible('#proxy-user'))
        self.assertTrue(p.eval_on_selector('#agent-settings', 'e=>e.scrollWidth<=e.clientWidth'))
        p.keyboard.press('Escape')
        self.assertNotIn('fixture-', p.evaluate('JSON.stringify([localStorage, sessionStorage])'))
        self.assertFalse(self.errors)

    def test_migration(self):
        self.items = [dict(id=s, label='Secret <' + s + '>', status=s, can_migrate=s == 'inline')
                      for s in ('inline', 'missing', 'conflict', 'legacy', 'env')]
        p = self.start()
        p.wait_for_selector('#migration-notice')
        self.assertIn('beta', p.inner_text('#migration-notice'))
        p.click('#migration-notice button')
        p.wait_for_selector('#agent-settings #migrations button')
        self.assertIn('Secret <conflict>', p.inner_text('#migrations'))
        self.assertEqual(p.locator('#migrations button').count(), 1)
        p.once('dialog', lambda d: d.dismiss())
        p.click('#migrations button')
        self.assertNotIn('/api/migration/apply', dict(self.calls))
        p.once('dialog', lambda d: d.accept())
        p.click('#migrations button')
        p.get_by_text('Секрет перенесён', exact=False).wait_for()
        self.assertEqual(dict(self.calls)['/api/migration/apply'], dict(profile='beta', item_id='inline'))
        self.items = [dict(id='new', label='Another', status='legacy', can_migrate=True)]
        p.reload(wait_until='networkidle')
        self.assertFalse(p.is_visible('#migration-notice'))
        self.assertFalse(self.errors)

    def test_catalog_profile(self):
        p = self.start(self.provider())
        p.click('.card[data-target=beta]')
        with p.expect_request('**/api/check') as single:
            p.click('[data-check=m1]')
        self.assertEqual((single.value.post_data_json or {}).get('profile'), 'beta')
        p.select_option('#target', 'agent')
        p.once('dialog', lambda d: d.accept())
        with p.expect_request('**/api/check') as batch:
            p.click('#btn-checkall')
        self.assertEqual((batch.value.post_data_json or {}).get('profile'), 'agent')
        self.assertFalse(self.errors)

    def test_leave_page(self):
        p = self.start()
        p.click('#add')
        self.choose_agent(p)
        p.fill('#key', 'fixture-key')
        p.evaluate("window.dispatchEvent(new Event('pagehide'))")
        self.assertFalse(p.locator('#key').count())
        p.click('[data-settings=beta]')
        p.fill('#proxy-password', 'fixture-password')
        p.evaluate("window.dispatchEvent(new Event('pagehide'))")
        self.assertFalse(p.locator('#proxy-password').count())
        self.assertFalse(self.errors)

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
        self.choose_agent(p)
        self.assertIn('используется', p.inner_text('#wizard'))
        self.assertEqual(p.input_value('#key'), '')
        for _ in range(3):
            p.click('#next')
        p.wait_for_selector('#confirmation')
        for action in ('models', 'test'):
            payload = dict(self.calls)['/api/providers/' + action]
            self.assertEqual(payload['profile'], 'beta')
            self.assertIs(payload['model_only'], False)
            self.assertEqual(payload['edit_id'], 'unorouter')
            self.assertEqual(payload['api_key'], '')
        self.assertNotIn('/api/providers/save', dict(self.calls))
        p.click('#next')
        p.wait_for_selector('#catalog')
        self.assertEqual(dict(self.calls)['/api/providers/save'], self.tested)
        self.assertEqual(p.locator('nav [data-page=unorouter]').count(), 1)
        self.assertFalse(self.errors)

    def test_replace_key_manual(self):
        p = self.start(self.provider(source='manual'))
        p.click('[data-action=edit]')
        self.choose_agent(p)
        p.check('#model-only')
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
        self.assertIs(self.tested['model_only'], True)
        self.assertEqual(self.tested['test_model'], 'm2')
        p.click('#next')
        p.wait_for_selector('#catalog')
        self.assertEqual(dict(self.calls)['/api/providers/save'], self.tested)
        self.assertFalse(p.locator('#key').count())
        self.assertNotIn('fixture-replacement', p.evaluate('JSON.stringify([localStorage,sessionStorage])'))
        self.assertNotIn('/api/providers/models', dict(self.calls))

    def test_imported_without_key(self):
        p = self.start(self.provider(source='profiles', editable=False, has_key=False))
        self.assertIn('Нет ключа', p.inner_text('#providers'))
        self.assertFalse(p.locator('#providers [data-action]').count())
        self.assertTrue(p.is_disabled('.card'))

    def test_local_provider_without_key(self):
        # Локальный сервер без ключа доступен: карточка активна, «Нет ключа» не показывается.
        self.start(self.provider(id='local-test', name='ollama', source='profiles', editable=False,
                                 has_key=False, local=True, models=['m1']))
        p = self.page
        self.assertIn('Локальный сервер · без ключа', p.inner_text('#providers'))
        self.assertNotIn('Нет ключа', p.inner_text('#providers'))
        self.assertTrue(p.is_enabled('#providers [data-page="local-test"]'))

    def test_add_local_provider_without_key(self):
        # Мастер пропускает http-адрес локальной сети без API-ключа.
        p = self.start()
        p.click('#add')
        self.choose_agent(p)
        p.fill('#nm', 'Ollama LAN')
        p.fill('#url', 'http://192.168.1.108:11434/v1')
        for _ in range(3):
            p.click('#next')
        p.wait_for_selector('#confirmation')
        p.click('#next')
        p.wait_for_selector('#catalog')
        saved = dict(self.calls)['/api/providers/save']
        self.assertEqual(saved['api_key'], '')
        self.assertEqual(saved['base_url'], 'http://192.168.1.108:11434/v1')

    def test_create(self):
        self.page.set_viewport_size({'width': 1240, 'height': 850})
        p = self.start()
        p.click('#add')
        self.choose_agent(p)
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
