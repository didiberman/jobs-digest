"""A job sorted in the dashboard inbox never comes back, however long ago it was emailed."""
import datetime as dt
import json
import unittest
from unittest.mock import patch

from google.api_core.exceptions import NotFound

from tests import paths  # noqa: F401
import config
import inbox
import main
from tests.test_worker import job as ad


class Blob:
    def __init__(self, files, name):
        self.files, self.name, self.generation = files, name, 1

    def reload(self):
        if self.name not in self.files:
            raise NotFound(self.name)

    def download_as_text(self, **_):
        self.reload()
        return self.files[self.name]

    def upload_from_string(self, data, **_):
        self.files[self.name] = data

    def exists(self):
        return self.name in self.files


class Bucket:
    def __init__(self):
        self.files = {}

    def blob(self, name):
        return Blob(self.files, name)


class SortedJobsTests(unittest.TestCase):
    def setUp(self):
        self.bucket = Bucket()
        cfg = dict(config.DEFAULTS, ai_enabled=False, interval_days=1, countries=['DE'], boards={'DE': ['arbeitnow']})
        self.bucket.files['config.json'] = json.dumps(config.validate(cfg))
        for target, value in [('read_secret', ''), ('balances_now', {}), ('send', None)]:
            patch.object(main, target, return_value=value).start()
        patch.dict(main.os.environ, {'EMAIL_TO': 'me@example.com', 'SMTP_USER': 'me@example.com'}).start()
        self.addCleanup(patch.stopall)

    def run_on(self, day, *ads):
        """Run the worker on a date; return the titles it emailed."""
        ads = [dict(a, postedAt=day.isoformat(), board='arbeitnow') for a in ads]
        with patch.object(main, 'TODAY', day), patch.object(main, 'fetch_arbeitnow', return_value=(ads, None)):
            main.execute(self.bucket)
        return [j['title'] for j in json.loads(self.bucket.files['digest.json'])['jobs']]

    def move(self, previous, folder):
        shown = json.loads(self.bucket.files['digest.json'])['jobs']
        records = json.loads(self.bucket.files.get(inbox.FILE, '{}')).get('records', {})
        key = inbox.job_id(shown[0]) if shown else next(iter(records))
        inbox.update(self.bucket, {'id': key, 'previous': previous, 'folder': folder})

    def test_sorted_jobs_never_return(self):
        first = dt.date(2026, 1, 1)
        for folder in ('passed', 'applied', 'saved'):
            with self.subTest(folder):
                self.bucket.files = {'config.json': self.bucket.files['config.json']}
                self.assertEqual(self.run_on(first, ad()), ['Platform Engineer'])
                self.move('inbox', folder)
                for days in (30, 120, 400):
                    again = dict(ad(), url=f'https://other-board.example/{days}?id=9', company='EXAMPLE GmbH')
                    self.assertEqual(self.run_on(first + dt.timedelta(days), again), [], days)

    def test_unsorted_and_restored_jobs_return_after_90_days(self):
        first = dt.date(2026, 1, 1)
        self.run_on(first, ad())
        self.assertEqual(self.run_on(first + dt.timedelta(120), ad()), ['Platform Engineer'])
        self.move('inbox', 'passed')
        self.assertEqual(self.run_on(first + dt.timedelta(300), ad()), [])
        self.move('passed', 'inbox')
        self.assertEqual(self.run_on(first + dt.timedelta(301), ad()), ['Platform Engineer'])

    def test_a_different_job_at_the_same_company_still_arrives(self):
        first = dt.date(2026, 1, 1)
        self.run_on(first, ad())
        self.move('inbox', 'passed')
        other = dict(ad(title='DevOps Engineer'), url='https://example.com/job/2')
        self.assertEqual(self.run_on(first + dt.timedelta(120), ad(), other), ['DevOps Engineer'])

    def folders(self):
        entries = inbox.entries(json.loads(self.bucket.files['digest.json']), json.loads(self.bucket.files.get(inbox.FILE, '{}')))
        return {e['title']: (e['folder'], e['has_ad']) for e in entries}

    def test_unsorted_jobs_stay_for_14_days(self):
        day = lambda n: dt.date(2026, 1, 1) + dt.timedelta(n)
        extra = lambda title, n: dict(ad(title=title), url=f'https://example.com/job/{n}', description=ad()['description'] * 5)
        self.run_on(day(0), extra('Platform Engineer', 1), extra('Cloud Engineer', 2))
        # A new run emails only the new job, and the inbox still has the old ones with their full ads.
        self.assertEqual(self.run_on(day(3), extra('DevOps Engineer', 3)), ['DevOps Engineer'])
        self.assertEqual(self.folders(), {t: ('inbox', True) for t in ('DevOps Engineer', 'Platform Engineer', 'Cloud Engineer')})
        # A carried-over job can still be sorted, and then leaves the list of unsorted jobs.
        old = next(j for j in json.loads(self.bucket.files['digest.json'])['earlier'] if j['title'] == 'Cloud Engineer')
        inbox.update(self.bucket, {'id': inbox.job_id(old), 'previous': 'inbox', 'folder': 'saved'})
        self.assertTrue(inbox.find(self.bucket, inbox.job_id(old))['ad'])
        self.run_on(day(14))
        self.assertEqual([j['title'] for j in json.loads(self.bucket.files['digest.json'])['earlier']], ['DevOps Engineer', 'Platform Engineer'])
        self.assertEqual(self.folders()['Cloud Engineer'], ('saved', True))
        self.run_on(day(15))
        self.assertEqual(set(self.folders()), {'DevOps Engineer', 'Cloud Engineer'})

    def test_an_unreadable_old_digest_does_not_stop_a_run(self):
        self.bucket.files['digest.json'] = 'broken'
        self.assertEqual(self.run_on(dt.date(2026, 1, 1), ad()), ['Platform Engineer'])
