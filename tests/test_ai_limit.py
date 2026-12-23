import unittest
from unittest.mock import MagicMock, patch

from tests import paths  # noqa: F401
import ai
import config
import main


class NoLimitTests(unittest.TestCase):
    def test_every_candidate_is_reviewed(self):
        jobs = [{'title': 'x', 'description': 'y', 'countries': ['DE'], 'score': 9, 'flags': []} for _ in range(700)]
        with patch.object(ai.Reviewer, 'review_all', side_effect=lambda items, **kw: [ValueError()] * len(items)) as review:
            notes = []
            main.ai_review(jobs, config.validate({}), {}, notes, 'key')
        self.assertEqual(len(review.call_args.args[0]), 700)
        self.assertFalse(any('limit' in n for n in notes))

    def test_old_stored_limit_is_ignored(self):
        cfg = config.validate({'ai_max_jobs': 150, 'max_email_jobs': 100})
        self.assertFalse({'ai_max_jobs', 'max_email_jobs'} & set(cfg))

    def test_busy_provider_is_retried(self):
        answers = [MagicMock(status_code=429), MagicMock(status_code=503), MagicMock(status_code=200)]
        with patch.object(ai.requests, 'post', side_effect=answers) as post, patch.object(ai.time, 'sleep'):
            self.assertEqual(ai.Reviewer('k', 'a/b', 'p')._post({}).status_code, 200)
        self.assertEqual(post.call_count, 3)
        with patch.object(ai.requests, 'post', return_value=MagicMock(status_code=402)) as post:
            ai.Reviewer('k', 'a/b', 'p')._post({})
        self.assertEqual(post.call_count, 1)
