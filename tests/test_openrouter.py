import os
import unittest
from unittest.mock import MagicMock, patch

from tests import paths  # noqa: F401
import ai
import app
import balances
import config
import cv_tailor


@patch.dict(os.environ, {'DASHBOARD_URL': 'https://jobs.example.org/app?private=1#inbox'})
class AttributionTests(unittest.TestCase):
    def assert_app(self, call, authenticated=True):
        headers = call.kwargs['headers']
        self.assertEqual(headers['HTTP-Referer'], 'https://jobs.example.org')
        self.assertEqual(headers['X-OpenRouter-Title'], 'job-digest')
        self.assertEqual(headers['X-OpenRouter-App-Visibility'], 'hidden')
        if authenticated:
            self.assertEqual(headers['Authorization'], 'Bearer test-key')
        else:
            self.assertNotIn('Authorization', headers)

    def test_worker_retries_and_cv_calls(self):
        ok = MagicMock(status_code=200)
        ok.json.return_value = {'choices': [{'message': {'content': '{}'}}]}
        with patch('requests.post', side_effect=[MagicMock(status_code=429), ok, ok]) as post, patch('time.sleep'):
            ai.Reviewer('test-key', 'a/b', '')._post({})
            cv_tailor.Model('test-key', 'a/b').ask('system', 'text', {})
        self.assertEqual(post.call_count, 3)
        for call in post.call_args_list:
            self.assert_app(call)

    def test_model_discovery_and_account_lookups(self):
        with patch('requests.get') as get, patch.object(app, '_models', {'items': {}, 'at': 0}):
            get.return_value.json.side_effect = [
                {'data': []}, {'data': {'total_credits': 10, 'total_usage': 2}}, {'data': {}}]
            app.openrouter_models()
            balances.openrouter('test-key')
        models, credits, key = get.call_args_list
        self.assert_app(models, authenticated=False)
        self.assert_app(credits)
        self.assert_app(key)

    def test_no_dashboard_or_embedded_credentials(self):
        for url in ('', 'https://user:password@jobs.example.org/app', 'https://['):
            with patch.dict(os.environ, {'DASHBOARD_URL': url}):
                self.assertEqual(config.openrouter_headers()['HTTP-Referer'], 'http://localhost/job-digest')
