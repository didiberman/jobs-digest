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
            self.assertIn('workable', boards)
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
        self.addCleanup(patch.stopall)
        self.c = self.d.app.test_client()

    def fake_save(self, bucket, cfg, generation):
        self.store['cfg'] = config.validate(cfg)
        return self.store['cfg']

    def login(self):
        r = self.c.post('/login', data={'password': PASSWORD})
        self.assertEqual(r.status_code, 302)
        with self.c.session_transaction() as s:
            return s['csrf']

    def test_requires_login(self):
        self.assertEqual(self.c.get('/').headers['Location'], '/login')

    def test_wrong_password_and_lockout(self):
        for _ in range(5):
            self.assertEqual(self.c.post('/login', data={'password': 'nope'}).status_code, 401)
        self.assertEqual(self.c.post('/login', data={'password': PASSWORD}).status_code, 429)

    def test_login_through_proxy_with_browser_origins(self):
        # Through the Cloudflare Worker: Host is the run.app URL, X-Forwarded-Host is the public domain.
        proxy = {'Host': 'jobs-digest-dashboard-x.a.run.app', 'X-Forwarded-Host': 'jobs.example.com'}
        for origin in ('https://jobs.example.com', 'null', None):
            self.c.delete_cookie('__Host-jobs')
            hdrs = dict(proxy, **({'Origin': origin} if origin else {}))
            r = self.c.post('/login', data={'password': PASSWORD}, headers=hdrs)
            self.assertEqual(r.status_code, 302, origin)
            csrf = self.c.get('/', headers=hdrs)
            self.assertEqual(csrf.status_code, 200, origin)

    def test_missing_hash_never_logs_in(self):
        self.secrets.clear()
        self.assertEqual(self.c.post('/login', data={'password': ''}).status_code, 401)

    def test_dashboard_renders(self):
        self.login()
        body = self.c.get('/').get_data(as_text=True)
        self.assertIn('Save settings', body)
        self.assertIn('mistral-5-flash', body)

    def test_dashboard_shows_keyword_filter_counts(self):
        digest = {'at': '2026-12-20T09:00:00+00:00', 'candidates': 3, 'jobs': [],
                  'funnel': {'passed': 3, 'title': 120, 'not English': 40}}
        self.d.read_json.side_effect = lambda name: digest if name == 'digest.json' else {}
        self.login()
        body = self.c.get('/').get_data(as_text=True)
        self.assertIn('3 of 163 ads passed', body)
        self.assertLess(body.index('title: 120'), body.index('not English: 40'))

    def test_post_without_csrf_rejected(self):
        self.login()
        self.assertEqual(self.c.post('/pause').status_code, 403)

    def test_cross_origin_rejected(self):
        csrf = self.login()
        r = self.c.post('/pause', data={'csrf': csrf}, headers={'Origin': 'https://evil.example'})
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
        r = self.c.post('/settings', data=form)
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
        r = self.c.post('/settings', data={'csrf': csrf, 'ai_model': 'nobody/nothing'})
        self.assertEqual(r.status_code, 302)
        self.assertNotIn('cfg', self.store)

    def test_pause_toggle(self):
        csrf = self.login()
        self.c.post('/pause', data={'csrf': csrf})
        self.assertTrue(self.store['cfg']['paused'])


if __name__ == '__main__': unittest.main()
