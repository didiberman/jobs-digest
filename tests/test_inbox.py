import json
import unittest
from unittest.mock import MagicMock, patch

from tests import paths  # noqa: F401
import app
import inbox
from google.api_core.exceptions import NotFound, PreconditionFailed


def job(**overrides):
    return dict({'title': 'Platform Engineer', 'company': 'Example', 'url': 'https://jobs.example/jobs?id=1',
                 'workplace': 'Remote', 'location': 'Europe', 'ai': {'fit_score': 9, 'country_ok': 'yes',
                 'fully_remote': 'yes', 'evidence': {'country': 'We hire in Germany.', 'remote': 'Fully remote'}}},
                **overrides)


class InboxTests(unittest.TestCase):
    def setUp(self):
        self.bucket = MagicMock()
        self.store = MagicMock()
        self.digest = MagicMock()
        self.bucket.blob.side_effect = lambda name: {inbox.FILE: self.store, 'digest.json': self.digest}[name]
        self.digest.download_as_text.return_value = json.dumps({'jobs': [job()]})
        self.store.reload.side_effect = NotFound('new inbox')
        self.form = {'id': inbox.job_id(job()), 'previous': 'inbox', 'folder': 'saved'}

    def persist(self):
        inbox.update(self.bucket, self.form)
        args, kwargs = self.store.upload_from_string.call_args
        self.store.reload.side_effect = None
        self.store.generation = 22
        self.store.download_as_text.return_value = args[0]
        return json.loads(args[0]), kwargs['if_generation_match']

    def test_decisions_survive_replacement_without_ratings(self):
        state, gen = self.persist()
        self.assertEqual(gen, 0)
        self.assertNotIn('fit_score', json.dumps(state))
        self.digest.download_as_text.return_value = '{"jobs":[]}'
        for previous, folder in [('saved', 'applied'), ('applied', 'passed'), ('passed', 'inbox')]:
            self.form.update(previous=previous, folder=folder)
            state, gen = self.persist()
            self.assertEqual(gen, 22)
            self.assertEqual(inbox.entries({}, state)[0]['folder'], folder)

    def test_reject_stale_decision_and_unsourced_job(self):
        self.persist()
        with self.assertRaises(inbox.Conflict):
            self.persist()
        self.form['id'] = 'made-up'
        with self.assertRaises(inbox.Conflict):
            self.persist()
        self.assertEqual(self.store.upload_from_string.call_count, 1)

    def test_retry_competing_writes_and_sync_position(self):
        self.store.upload_from_string.side_effect = [PreconditionFailed('busy'), None]
        self.form['folder'] = 'position'
        state, _ = self.persist()
        self.assertEqual(state['position'], self.form['id'])
        self.assertFalse(state['records'])

    def test_evidence_and_safe_links(self):
        original = job()
        self.assertFalse(inbox.present(inbox.snapshot(original))['verify'])
        original['ai']['evidence']['remote'] = 'Workplace (from job board): Remote'
        item = inbox.present(inbox.snapshot(original))
        self.assertTrue(item['verify'])
        self.assertTrue(item['evidence'][0]['board'])
        legacy = inbox.present(inbox.snapshot(job(ai=None, url='javascript:alert(1)')))
        self.assertEqual(legacy['url'], '')
        self.assertTrue(legacy['verify'])
        self.assertEqual(inbox.job_id(job()), inbox.job_id(job(url=job()['url'] + '&utm_source=x')))
        self.assertNotEqual(inbox.job_id(job()), inbox.job_id(job(url='https://jobs.example/jobs?id=2')))

    def test_route_requires_session_and_csrf(self):
        with patch.object(app, 'bucket', return_value=self.bucket), patch.object(app, 'ACCESS_TEAM', ''):
            client = app.app.test_client()
            self.assertEqual(client.post('/app/inbox', data=self.form).status_code, 403)
            with client.session_transaction() as session:
                session.update(auth=True, csrf='token')
            self.assertEqual(client.post('/app/inbox', data=self.form).status_code, 403)
            self.form['csrf'] = 'token'
            self.assertEqual(client.post('/app/inbox', data=self.form).json, {'ok': True})
            self.form['folder'] = 'invalid'
            self.assertEqual(client.post('/app/inbox', data=self.form).status_code, 400)
