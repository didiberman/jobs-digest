import base64
import hashlib
import json
import unittest
from unittest.mock import MagicMock, patch

from tests import paths  # noqa: F401
import config

PASSWORD = 'correct horse battery'


def password_hash(pw):
    salt = b'0123456789abcdef'
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f'scrypt$16384$8$1${base64.b64encode(salt).decode()}${base64.b64encode(h).decode()}'


class ConfigTests(unittest.TestCase):
    def test_defaults_are_valid(self):
        self.assertEqual(config.validate({}), config.DEFAULTS)
        self.assertEqual(config.validate(config.validate({})), config.DEFAULTS)

    def test_rejects_unknown_and_out_of_range(self):
        for bad in [{'nope': 1}, {'alert_apify_remaining_usd': -1}, {'interval_days': 0}, {'countries': []},
                    {'countries': ['XX']}, {'boards': {'DE': ['monster']}}, {'boards': {'GB': ['seek']}}, {'keywords': []}, {'email_to': 'x'},
                    {'skill_points': 'kubernetes'}, {'skill_points': 'k8s = 50'}, {'digest_title': ''},
                    {'ai_model': 'bad model'}, {'ai_reasoning_effort': 'max'}, {'paused': 'yes'},
                    {'prefilter_min_score': 9, 'keyword_min_score': 7}, {'exclude_title_words': 'junior'}]:
            with self.assertRaises(config.ConfigError, msg=bad): config.validate(bad)

    def test_old_settings_migrate(self):
        cfg = config.validate({'apify_run_cap_usd': 0.2, 'ai_monthly_budget_usd': 3, 'exclude_german_required': False,
                               'boards_DE': ['indeed', 'glassdoor', 'xing'], 'boards_GB': ['reed']})
        self.assertEqual(cfg['boards']['DE'], ['indeed', 'xing'])
        self.assertEqual(cfg['boards']['GB'], ['reed'])
        self.assertFalse(cfg['exclude_language_required'])
        self.assertNotIn('apify_run_cap_usd', cfg)

    def test_boards_match_actor_schema(self):
        actor = {'linkedin', 'indeed', 'seek', 'stepstone', 'xing', 'wttj', 'dice', 'reed', 'remote'}
        for code, boards in config.BOARDS.items():
            self.assertLessEqual(set(boards) - config.DIRECT_BOARDS, actor, code)
        for code, boards in config.DEFAULTS['boards'].items():
            self.assertLessEqual(set(boards), set(config.BOARDS[code]))
        self.assertEqual(len(config.COUNTRIES), 35)
        self.assertIn('dice', config.BOARDS['US'])
        self.assertNotIn('reed', config.BOARDS['US'])

    def test_skill_lines_round_trip(self):
        text = config.skill_lines(config.DEFAULTS['skill_points'])
        self.assertEqual(config.validate({'skill_points': text})['skill_points'], config.DEFAULTS['skill_points'])

    def test_coerces_form_strings(self):
        cfg = config.validate({'interval_days': '3', 'alert_apify_remaining_usd': '0.333', 'keywords': [' a ', 'a', '', 'b']})
        self.assertEqual(cfg['interval_days'], 3)
        self.assertEqual(cfg['alert_apify_remaining_usd'], 0.33)
        self.assertEqual(cfg['keywords'], ['a', 'b'])


class DashboardTests(unittest.TestCase):
    def setUp(self):
        import app as dashboard
        self.d = dashboard
        self.d._failures.clear()
        self.d.app.config['TESTING'] = True
        self.store = {}
        self.secrets = {'/secrets/dashboard-password/value': password_hash(PASSWORD)}
        patch.object(self.d, 'read_secret', side_effect=lambda p: self.secrets.get(p, '')).start()
        patch.object(self.d.time, 'sleep').start()
        patch.object(self.d, 'openrouter_models', return_value={'mistralai/mistral-5-flash': {}, '~moonshotai/kimi-pro-latest': {}, 'x/y': {}}).start()
        patch.object(self.d.config, 'load', side_effect=lambda b: (config.validate(self.store.get('cfg', {})), 7, None)).start()
        patch.object(self.d.config, 'save', side_effect=self.fake_save).start()
        patch.object(self.d, 'read_json', return_value={}).start()
        patch.object(self.d, 'bucket', return_value=MagicMock()).start()
        patch.object(self.d, 'ACCESS_TEAM', '').start()  # Access has its own tests below; CI may have it configured
        self.addCleanup(patch.stopall)
        self.c = self.d.app.test_client()

    def fake_save(self, bucket, cfg, generation):
        self.store['cfg'] = config.validate(cfg)
        return self.store['cfg']

    def login(self):
        r = self.c.post('/app/login', data={'password': PASSWORD})
        self.assertEqual(r.status_code, 302)
        with self.c.session_transaction() as s:
            return s['csrf']

    def test_requires_login(self):
        self.assertEqual(self.c.get('/app').headers['Location'], '/app/login')

    def test_wrong_password_and_lockout(self):
        for _ in range(5):
            self.assertEqual(self.c.post('/app/login', data={'password': 'nope'}).status_code, 401)
        self.assertEqual(self.c.post('/app/login', data={'password': PASSWORD}).status_code, 429)

    def test_login_through_proxy_with_browser_origins(self):
        # Through the Cloudflare Worker: Host is the run.app URL, X-Forwarded-Host is the public domain.
        proxy = {'Host': 'jobs-digest-dashboard-x.a.run.app', 'X-Forwarded-Host': 'jobs.example.com'}
        for origin in ('https://jobs.example.com', 'null', None):
            self.c.delete_cookie('__Host-jobs')
            hdrs = dict(proxy, **({'Origin': origin} if origin else {}))
            r = self.c.post('/app/login', data={'password': PASSWORD}, headers=hdrs)
            self.assertEqual(r.status_code, 302, origin)
            csrf = self.c.get('/app', headers=hdrs)
            self.assertEqual(csrf.status_code, 200, origin)

    def test_missing_hash_never_logs_in(self):
        self.secrets.clear()
        self.assertEqual(self.c.post('/app/login', data={'password': ''}).status_code, 401)

    def test_dashboard_renders(self):
        self.login()
        body = self.c.get('/app').get_data(as_text=True)
        self.assertIn('Save settings', body)
        self.assertIn('data-ms', body)                        # country dropdown
        self.assertIn('value="GB" data-country="GB"', body)
        self.assertIn('mistral-5-flash', body)

    def test_dashboard_brand_and_favicon(self):
        login = self.c.get('/app/login').get_data(as_text=True)
        self.login()
        for page in (login, self.c.get('/app').get_data(as_text=True)):
            self.assertIn('<title>JobMaster</title>', page)
            self.assertIn('class="wordmark">JobMaster</span>', page)
            self.assertIn('href="/static/jobmaster.svg"', page)
        with self.c.get('/static/jobmaster.svg') as icon:
            self.assertEqual(icon.mimetype, 'image/svg+xml')
            self.assertIn(b'<svg', icon.data)

    def test_dashboard_navigation_and_latest_digest(self):
        job = {'title': 'Engineer', 'company': 'A & B', 'url': 'https://example.org/1',
               'ai': {'fit_score': 8, 'why': 'Experience with <cloud>'}}
        digest = {'jobs': [job], 'earlier': [dict(job, url='https://example.org/2')]}
        self.d.read_json.side_effect = lambda name: digest if name == 'digest.json' else {}
        self.login()
        body = self.c.get('/app').get_data(as_text=True)
        self.assertIn('data-folder="inbox"', body)
        self.assertIn('data-pref="theme"', body)
        self.assertIn('data-pref="density"', body)
        self.assertEqual(body.count('class="fresh"'), 1)
        self.assertEqual(body.count('class="job-row"'), 2)
        self.assertIn('Experience with &lt;cloud&gt;', body)
        self.assertNotIn('fit_score', body)

    def test_run_status_is_private_and_tracks_worker_lease(self):
        path = '/app/run-status'
        self.assertEqual(self.c.get(path).status_code, 302)
        self.login()
        request = self.d.bucket().blob.return_value
        request.exists.return_value = True
        state = {'status': 'running', 'outbox': {'to': 'private@example.org'}}
        files = {'state.json': state}
        self.d.read_json.side_effect = lambda name: files.get(name, {})
        self.assertEqual(self.c.get(path).json, {'result': 'requested'})
        files['run_lock.json'] = {'expires_at': 10**11}
        self.assertEqual(self.c.get(path).json, {'result': 'running'})
        request.exists.return_value = False
        files['run_lock.json'] = {'expires_at': 1}
        self.assertEqual(self.c.get(path).json, {'result': 'failed'})
        for result in ('successful', 'failed', 'partial'):
            state['status'] = result
            self.assertEqual(self.c.get(path).json, {'result': result})

    def test_dashboard_shows_keyword_filter_counts(self):
        digest = {'at': '2026-12-20T09:00:00+00:00', 'candidates': 3, 'jobs': [],
                  'funnel': {'passed': 3, 'title': 120, 'not English': 40}}
        self.d.read_json.side_effect = lambda name: digest if name == 'digest.json' else {}
        self.login()
        body = self.c.get('/app').get_data(as_text=True)
        self.assertIn('3 of 163 ads passed', body)
        self.assertLess(body.index('<span>title</span>'), body.index('<span>not English</span>'))
        self.assertIn('<span class="num">120</span>', body)

    def test_balance_snapshot_needs_no_provider_keys(self):
        snapshot = {'openrouter': {'remaining': 12.74, 'limit': 105, 'key_today': 1.22, 'key_month': 2.61},
                    'at': '2026-12-20T09:06:00+00:00'}
        self.d.read_json.side_effect = lambda name: {'balances': snapshot} if name == 'state.json' else {}
        self.login()
        with patch.object(self.d, 'read_secret', side_effect=AssertionError):
            body = self.c.get('/app').get_data(as_text=True)
        self.assertIn('$12.74', body)
        self.assertIn('$2.61', body)
        self.assertIn('Worker snapshot', body)

    def test_no_snapshot(self):
        self.login()
        self.assertIn('Shown after the next run', self.c.get('/app').get_data(as_text=True))

    def test_post_without_csrf_rejected(self):
        self.login()
        self.assertEqual(self.c.post('/app/pause').status_code, 403)

    def test_cross_origin_rejected(self):
        csrf = self.login()
        r = self.c.post('/app/pause', data={'csrf': csrf}, headers={'Origin': 'https://evil.example'})
        self.assertEqual(r.status_code, 403)

    def test_save_settings_round_trip(self):
        csrf = self.login()
        form = {'csrf': csrf, 'generation': '7', 'keywords': 'kubernetes\nplatform engineer', 'countries': ['GB'],
                'boards_DE': ['indeed'], 'boards_GB': ['reed', 'remote'], 'email_to': '', 'ai_model': 'x/y',
                'ai_reasoning_effort': 'medium', 'candidate_profile': config.CANDIDATE, 'ai_enabled': 'on', 'digest_title': 'My jobs',
                'skill_points': 'kubernetes, k8s = 4\r\nterraform = 3', 'title_terms': 'platform\r\ndevops', 'required_terms': '',
                'require_english_ad': 'on', 'exclude_clearance': 'on'}
        for name in config.NUMBERS:
            form[name] = str(config.DEFAULTS[name])
        form['ai_min_fit'] = '7'
        form['exclude_title_words'] = 'junior\r\nPraktikum\r\n'
        r = self.c.post('/app/settings', data=form)
        self.assertEqual(r.status_code, 302)
        cfg = self.store['cfg']
        self.assertEqual(cfg['countries'], ['GB'])
        self.assertEqual(cfg['boards']['GB'], ['reed', 'remote'])
        self.assertEqual(cfg['boards']['DE'], ['indeed'])
        self.assertEqual(cfg['skill_points'][0], {'terms': ['kubernetes', 'k8s'], 'points': 4})
        self.assertEqual(cfg['required_terms'], [])
        self.assertEqual(cfg['digest_title'], 'My jobs')
        self.assertEqual(cfg['ai_min_fit'], 7)
        self.assertEqual(cfg['ai_model'], 'x/y')
        self.assertFalse(cfg['require_fully_remote'])
        self.assertTrue(cfg['exclude_clearance'])
        self.assertEqual(cfg['exclude_title_words'], ['junior', 'praktikum'])
        self.assertFalse(cfg['remote_only_search'])

    def test_unknown_model_not_saved(self):
        csrf = self.login()
        r = self.c.post('/app/settings', data={'csrf': csrf, 'ai_model': 'nobody/nothing'})
        self.assertEqual(r.status_code, 302)
        self.assertNotIn('cfg', self.store)

    def test_pause_toggle(self):
        csrf = self.login()
        self.c.post('/app/pause', data={'csrf': csrf})
        self.assertTrue(self.store['cfg']['paused'])


class CloudflareAccessTests(unittest.TestCase):
    """The dashboard accepts only requests that passed Cloudflare Access as an allowed email."""

    def setUp(self):
        import time as _time
        from cryptography.hazmat.primitives.asymmetric import rsa
        import app as dashboard
        import jwt as pyjwt
        self.d, self.jwt, self.now = dashboard, pyjwt, int(_time.time())
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        signing = MagicMock()
        signing.get_signing_key_from_jwt.return_value = MagicMock(key=self.key.public_key())
        for name, value in (('ACCESS_TEAM', 'team.cloudflareaccess.com'), ('ACCESS_AUD', 'aud123'),
                            ('ACCESS_EMAILS', {'me@example.com'}), ('_jwks', signing)):
            patcher = patch.object(dashboard, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.c = dashboard.app.test_client()

    def token(self, **over):
        claims = {'email': 'me@example.com', 'aud': ['aud123'], 'iss': 'https://team.cloudflareaccess.com',
                  'iat': self.now, 'exp': self.now + 600}
        claims.update(over)
        return self.jwt.encode(claims, self.key, algorithm='RS256')

    def status(self, token=None, cookie=False):
        if cookie and token:
            self.c.set_cookie('CF_Authorization', token)
            return self.c.get('/app/login').status_code
        return self.c.get('/app/login', headers={'Cf-Access-Jwt-Assertion': token} if token else {}).status_code

    def test_allowed_email_skips_the_password(self):
        self.assertEqual(self.status(self.token()), 302)       # /app/login -> /app: no password with Google login
        self.assertEqual(self.status(self.token(email='ME@example.com'), cookie=True), 302)

    def test_everything_else_is_refused(self):
        self.assertEqual(self.status(), 403)                                   # no token: the run.app URL directly
        self.assertEqual(self.status(self.token(email='other@example.com')), 403)
        self.assertEqual(self.status(self.token(aud=['another-app'])), 403)
        self.assertEqual(self.status(self.token(exp=self.now - 120)), 403)
        self.assertEqual(self.status(self.token(iss='https://evil.cloudflareaccess.com')), 403)
        self.assertEqual(self.status('not-a-token'), 403)

    def test_health_check_stays_open(self):
        self.assertEqual(self.c.get('/healthz').status_code, 200)

    def test_entry_page_is_public_and_leads_to_the_guarded_app(self):
        r = self.c.get('/')
        self.assertEqual(r.status_code, 200)
        body = r.get_data(as_text=True)
        self.assertIn('Continue with Google', body)
        self.assertIn('href="/app"', body)
        self.assertNotIn('JobMaster', body)                       # keep the private dashboard brand behind login

    def test_share_preview_is_public_but_other_static_paths_stay_guarded(self):
        page = self.c.get('/?share=1', base_url='https://origin.run.app',
                          headers={'X-Forwarded-Host': 'jobs.example.org'})
        body = page.get_data(as_text=True)
        self.assertIn('property="og:url" content="https://jobs.example.org/"', body)
        self.assertIn(f'property="og:image" content="https://jobs.example.org{self.d.PREVIEW}"', body)
        self.assertNotIn('origin.run.app', body)
        self.assertEqual(page.headers['Cache-Control'], 'no-store')
        with self.c.get(self.d.PREVIEW) as image:
            self.assertEqual(image.status_code, 200)
            self.assertEqual(image.mimetype, 'image/png')
            self.assertTrue(image.cache_control.public)
            data = image.get_data()
            self.assertTrue(data.startswith(b'\x89PNG\r\n\x1a\n'))
            for name, pos in [('width', 16), ('height', 20)]:
                dimension = int.from_bytes(data[pos:pos + 4], 'big')
                self.assertIn(f'property="og:image:{name}" content="{dimension}"', body)
        self.assertEqual(self.c.get('/static/private.png').status_code, 403)
        self.assertEqual(self.c.get('/app').status_code, 403)

    def test_dashboard_opens_with_google_login_only(self):
        cfg = config.validate({})
        with patch.object(self.d.config, 'load', return_value=(cfg, 1, None)), patch.object(self.d, 'read_json', return_value={}), \
                patch.object(self.d, 'bucket', return_value=MagicMock()), patch.object(self.d, 'openrouter_models', return_value={}):
            r = self.c.get('/app', headers={'Cf-Access-Jwt-Assertion': self.token()})
            self.assertEqual(r.status_code, 200)
            self.assertIn('Signed in as me@example.com', r.get_data(as_text=True))
            with self.c.session_transaction() as sess:
                csrf = sess['csrf']
            out = self.c.post('/app/logout', data={'csrf': csrf}, headers={'Cf-Access-Jwt-Assertion': self.token()})
            body = out.get_data(as_text=True)
            self.assertEqual(out.status_code, 200)                 # back on the entry page, not Cloudflare's
            self.assertIn('Continue with Google', body)
            self.assertIn("fetch('/cdn-cgi/access/logout'", body)  # the Access session still ends
            self.assertIn('CF_Authorization=;', out.headers.get('Set-Cookie', ''))

    def test_off_when_not_configured(self):
        with patch.object(self.d, 'ACCESS_TEAM', ''):
            self.assertEqual(self.status(), 200)                  # the password page
            self.assertEqual(self.c.get('/').headers['Location'], '/app')


if __name__ == '__main__': unittest.main()
