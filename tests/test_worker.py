import json
import unittest
from unittest.mock import MagicMock, patch

from tests import paths  # noqa: F401
import ai
import arbeitnow
import config
import main

CFG = dict(config.DEFAULTS)

DESCRIPTION = ('Build a platform using AWS EKS Kubernetes Terraform Terragrunt and GitOps. '
               'This position is fully remote within Germany. English is our working language. '
               'Work with our engineering team to maintain and improve our production systems.')


def job(desc=DESCRIPTION, location='Germany', title='Platform Engineer'):
    return {'title': title, 'description': desc, 'company': 'Example', 'location': location,
            'url': 'https://example.com/job/1', 'postedAt': '2026-12-19'}


class MatchingTests(unittest.TestCase):
    def test_exact_stack_scores_high(self):
        item = main.classify(job(), 'DE', CFG, 7)
        self.assertGreaterEqual(item['score'], 19)
        self.assertIn('terragrunt', item['reasons'])
        self.assertEqual(item['flags'], [])

    def test_clearance_excluded_even_when_only_preferred(self):
        self.assertIsNone(main.classify(job(DESCRIPTION + ' Existing SC clearance preferred.'), 'GB', CFG, 7))

    def test_fluent_german_excluded(self):
        self.assertIsNone(main.classify(job(DESCRIPTION + ' Fluent German required.'), 'DE', CFG, 7))

    def test_non_target_country_excluded(self):
        self.assertIsNone(main.classify(job(location='Portugal'), 'DE', CFG, 7))

    def test_frequent_office_excluded(self):
        self.assertIsNone(main.classify(job(DESCRIPTION + ' Three days per week in the office.'), 'GB', CFG, 7))

    def test_ambiguous_office_flagged(self):
        item = main.classify(job(DESCRIPTION + ' Occasional office visits required.'), 'DE', CFG, 7)
        self.assertIn('Confirm office and travel frequency', item['flags'])

    def test_same_job_in_two_countries_is_merged(self):
        found = {}
        de, gb = main.classify(job(), 'DE', CFG, 7), main.classify(job(location='United Kingdom'), 'GB', CFG, 7)
        main.add_candidate(found, gb, {}, {})
        main.add_candidate(found, de, {}, {})
        self.assertEqual(len(found), 1)
        self.assertEqual(next(iter(found.values()))['countries'], ['GB', 'DE'])

    def test_previously_emailed_under_old_country_key_is_skipped(self):
        import hashlib
        de = main.classify(job(), 'DE', CFG, 7)
        old = hashlib.sha256(b'example|platformengineer|DE').hexdigest()
        found = {}
        main.add_candidate(found, de, {old: '2026-12-01'}, {})
        self.assertEqual(found, {})

    def test_duplicate_identity_ignores_case_and_punctuation(self):
        a = main.classify(job(), 'DE', CFG, 7)
        b = dict(a, company='EXAMPLE', title='Platform engineer')
        self.assertEqual(main.key(a), main.key(b))

    def test_board_workplace_respects_office_limit(self):
        self.assertIsNone(main.classify(dict(job(), workplace='Hybrid'), 'DE', dict(CFG, max_office_days_month=0), 7))
        self.assertIsNotNone(main.classify(dict(job(DESCRIPTION + ' Meet in London two days a month.'), workplace='Hybrid'), 'GB', CFG, 7))
        self.assertIsNotNone(main.classify(dict(job(), workplace='Hybrid'), 'DE', dict(CFG, require_fully_remote=False), 7))
        self.assertIsNotNone(main.classify(dict(job(), workplace='Remote'), 'DE', CFG, 7))

    def test_job_type_contract(self):
        item = main.classify(dict(job(), jobType='Contract'), 'GB', CFG, 7)
        self.assertIn('Contract role', item['flags'])
        self.assertIsNone(main.classify(dict(job(), jobType='Contractor'), 'GB', dict(CFG, exclude_contract=True), 7))

    def test_salary_object_formatted(self):
        self.assertEqual(main.salary_text({'min': 70000, 'max': 85000, 'currency': 'GBP', 'period': 'year'}), 'GBP 70,000–85,000 / year')
        self.assertEqual(main.salary_text({'min': 500, 'max': 500, 'currency': 'GBP', 'period': 'day'}), 'GBP 500 / day')
        self.assertEqual(main.salary_text(None), '')
        self.assertEqual(main.classify(dict(job(), salary={'min': 1, 'currency': 'EUR'}), 'DE', CFG, 7)['salary'], 'EUR 1')


def fake_response(status=200, data=None):
    r = MagicMock()
    r.status_code, r.ok = status, status < 400
    r.json.return_value = data
    if status >= 400:
        r.raise_for_status.side_effect = main.requests.HTTPError(str(status))
    return r


class ApifyTests(unittest.TestCase):
    def run_fetch(self, final_status, items, post_status=200, cfg=None):
        calls = {}
        def post(url, **kw):
            calls.setdefault('post', []).append((url, kw))
            if url.endswith('/runs'):
                if post_status != 200:
                    return fake_response(post_status, {'error': {'message': 'Field input.boards.4 must be equal to one of the allowed values'}})
                return fake_response(201, {'data': {'id': 'r1', 'status': 'RUNNING'}})
            return fake_response(200, {})
        def get(url, **kw):
            if '/actor-runs/' in url:
                return fake_response(200, {'data': {'id': 'r1', 'status': final_status, 'defaultDatasetId': 'd1', 'usageTotalUsd': 0.3}})
            return fake_response(200, items)
        with patch.object(main.requests, 'post', side_effect=post), patch.object(main.requests, 'get', side_effect=get), \
             patch.object(main.time, 'sleep'):
            result = main.fetch_country('GB', 't', cfg or CFG)
        return result, calls

    def test_request_body_matches_actor_schema(self):
        cfg = dict(CFG, posted_within_days=7, only_with_salary=True)
        _, calls = self.run_fetch('SUCCEEDED', [])
        (url, kw), = calls['post']
        body = kw['json']
        self.assertNotIn('maxTotalChargeUsd', kw['params'])
        self.assertEqual(body['datePosted'], 'month')
        self.assertTrue(body['remoteOnly'])
        self.assertEqual(body['excludeKeywords'], CFG['exclude_title_words'])
        _, calls = self.run_fetch('SUCCEEDED', [], cfg=cfg)
        self.assertEqual(calls['post'][0][1]['json']['datePosted'], 'week')
        self.assertTrue(calls['post'][0][1]['json']['onlyWithSalary'])
        allowed = {'keywords', 'country', 'location', 'remoteOnly', 'maxJobsPerBoard', 'datePosted', 'boards',
                   'includeDetails', 'onlyWithSalary', 'excludeKeywords', 'proxyConfiguration'}
        self.assertLessEqual(set(body), allowed)
        self.assertLessEqual(set(body['boards']), {'linkedin', 'indeed', 'seek', 'stepstone', 'xing', 'wttj', 'dice', 'reed', 'remote'})
        self.assertEqual(body['boards'], [b for b in CFG['boards']['GB'] if b not in config.DIRECT_BOARDS])

    def test_partial_results_kept_when_run_stops_early(self):
        (items, note), _ = self.run_fetch('ABORTED', [{'title': 'x'}] * 3)
        self.assertEqual(len(items), 3)
        self.assertIn('ended early', note)

    def test_stopped_run_with_nothing_is_an_error(self):
        with self.assertRaises(RuntimeError): self.run_fetch('FAILED', [])

    def test_waits_for_free_run_slot(self):
        busy = fake_response(402, {'error': {'message': 'By launching this job you will exceed the limit of concurrent Actor runs'}})
        started = fake_response(201, {'data': {'id': 'r1', 'status': 'RUNNING'}})
        with patch.object(main.requests, 'post', side_effect=[busy, busy, started]) as post, patch.object(main.time, 'sleep'):
            self.assertEqual(main.start_run({}, {}, 'DE')['id'], 'r1')
        self.assertEqual(post.call_count, 3)

    def test_single_keyword_label_and_body(self):
        _, calls = self.run_fetch('SUCCEEDED', [{'title': 'x'}], cfg=CFG)
        (items, note), calls = self.run_fetch('TIMED-OUT', [{'title': 'x'}])
        self.assertIn('GB search ended early', note)
        with patch.object(main.requests, 'post', side_effect=lambda url, **kw: fake_response(201, {'data': {'id': 'r', 'status': 'RUNNING'}}) if url.endswith('/runs') else fake_response()) as post, \
             patch.object(main.requests, 'get', side_effect=lambda url, **kw: fake_response(200, {'data': {'status': 'TIMED-OUT', 'defaultDatasetId': 'd'}}) if '/actor-runs/' in url else fake_response(200, [{'t': 1}])), \
             patch.object(main.time, 'sleep'):
            items, note = main.fetch_country('DE', 't', CFG, ['kubernetes'])
        self.assertEqual(post.call_args_list[0][1]['json']['keywords'], ['kubernetes'])
        self.assertIn("DE 'kubernetes' search ended early", note)

    def test_rejected_input_reports_apify_message(self):
        with self.assertRaises(RuntimeError) as ctx: self.run_fetch('SUCCEEDED', [], post_status=400)
        self.assertIn('allowed values', str(ctx.exception))


class AlertTests(unittest.TestCase):
    def test_alerts_escalate_once_and_reset(self):
        state = {}
        low = {'apify': {'remaining': 0.5, 'limit': 5, 'resets': '2026-12-22'}, 'openrouter': {'remaining': 10, 'limit': 95}}
        lines = main.check_alerts(state, CFG, low, set())
        self.assertEqual(len(lines), 1)
        self.assertIn('Apify', lines[0])
        self.assertEqual(main.check_alerts(state, CFG, low, set()), [])
        gone = dict(low, apify={'remaining': 0.0, 'limit': 5})
        self.assertIn('used up', main.check_alerts(state, CFG, gone, set())[0])
        main.check_alerts(state, CFG, dict(low, apify={'remaining': 4, 'limit': 5}), set())
        self.assertEqual(state['alerts']['apify'], 'ok')

    def test_openrouter_402_marks_exhausted(self):
        state = {}
        lines = main.check_alerts(state, CFG, {}, {'openrouter'})
        self.assertIn('OpenRouter', lines[0])
        self.assertEqual(state['alerts']['openrouter'], 'exhausted')


def verdict(**over):
    v = {'ad_language': 'english', 'fully_remote': 'yes', 'country_ok': 'yes', 'other_language': 'not_mentioned',
         'clearance': 'not_mentioned', 'employment': 'permanent', 'seniority': 'senior', 'office_travel': 'none stated',
         'salary': 'not stated', 'fit_score': 8, 'summary': 'EKS platform role.', 'why': 'Core stack.', 'concerns': []}
    v.update(over)
    return v


class AiTests(unittest.TestCase):
    def test_parse_clamps_and_defaults(self):
        out = ai.parse('```json\n' + json.dumps(verdict(fit_score=42, fully_remote='maybe', concerns=['a', 'b', 'c', 'd'])) + '\n```')
        self.assertEqual(out['fit_score'], 10)
        self.assertEqual(out['fully_remote'], 'unclear')
        self.assertEqual(len(out['concerns']), 2)

    def test_parse_rejects_missing_score(self):
        with self.assertRaises(ValueError): ai.parse(json.dumps(verdict(fit_score=None)))

    def test_decide_hard_rules(self):
        self.assertIsNone(ai.decide(verdict(), CFG))
        self.assertIsNone(ai.decide(verdict(fully_remote='unclear', other_language='preferred'), CFG))
        for over in [{'ad_language': 'other'}, {'fully_remote': 'no'}, {'country_ok': 'no'},
                     {'other_language': 'required'}, {'clearance': 'required'}, {'fit_score': 4}]:
            self.assertIsNotNone(ai.decide(verdict(**over), CFG), over)

    def test_flags_for_unclear(self):
        self.assertIn('Confirm fully remote', ai.flags(verdict(fully_remote='unclear')))

    def test_reviewer_tracks_cost_and_stops_on_402(self):
        r = ai.Reviewer('k', 'm', config.CANDIDATE)
        ok = fake_response(200, {'choices': [{'message': {'content': json.dumps(verdict())}}], 'usage': {'cost': 0.02}})
        with patch.object(ai.requests, 'post', side_effect=[ok, fake_response(402, {})]) as post:
            results = r.review_all([(job() | {'date': '2026-12-19'}, DESCRIPTION, 'DE')] * 4, workers=1)
        self.assertEqual(results[0]['fit_score'], 8)
        self.assertTrue(all(isinstance(x, ai.CreditsExhausted) for x in results[1:]))
        self.assertEqual(post.call_count, 2)
        self.assertTrue(r.exhausted)
        self.assertAlmostEqual(r.spent, 0.02)


    def test_model_without_temperature_support_retries_once(self):
        r = ai.Reviewer('k', 'mistralai/mistral-5-flash', config.CANDIDATE)
        refused = fake_response(404, {})
        refused.text = '{"error":{"message":"No endpoints found that can handle the requested parameters."}}'
        ok = fake_response(200, {'choices': [{'message': {'content': json.dumps(verdict())}}], 'usage': {'cost': 0.001}})
        sent, replies = [], iter([refused, ok, ok])
        def post(url, json=None, **kw):
            sent.append(dict(json))
            return next(replies)
        with patch.object(ai.requests, 'post', side_effect=post):
            results = r.review_all([(job() | {'date': '2026-12-19'}, DESCRIPTION, 'DE')] * 2, workers=1)
        self.assertEqual([x['fit_score'] for x in results], [8, 8])
        self.assertEqual(len(sent), 3)  # one refusal, then no temperature for every later call
        self.assertEqual(['temperature' in b for b in sent], [True, False, False])


class ArbeitnowTests(unittest.TestCase):
    NOW = int(__import__('time').time())

    def entry(self, age_days=1, **over):
        e = {'slug': 'x', 'company_name': 'Acme GmbH', 'title': 'Senior DevOps Engineer', 'remote': True,
             'url': 'https://www.arbeitnow.com/jobs/companies/acme/senior-devops', 'tags': [], 'job_types': ['full time'],
             'location': 'Berlin', 'created_at': self.NOW - age_days * 86400,
             'description': '<p>Run our <b>EKS</b> platform.</p><ul><li>Terraform</li></ul><p>Fully remote &amp; async.</p>'}
        e.update(over)
        return e

    def test_entry_becomes_scraper_item(self):
        it = arbeitnow.item(self.entry())
        self.assertEqual((it['company'], it['workplace'], it['board'], it['jobType']), ('Acme GmbH', 'Remote', 'arbeitnow', 'full time'))
        self.assertIn('- Terraform', it['description'])
        self.assertIn('Fully remote & async.', it['description'])
        self.assertIsNone(arbeitnow.item(self.entry(remote=False))['workplace'])

    def test_fetch_stops_at_the_date_window(self):
        pages = [fake_response(200, {'data': [self.entry(1)] * 3, 'links': {'next': 'p2'}}),
                 fake_response(200, {'data': [self.entry(9), self.entry(5)], 'links': {'next': 'p3'}}),  # pages mix dates
                 fake_response(200, {'data': [self.entry(8), self.entry(10)], 'links': {'next': 'p4'}})]
        session = MagicMock()
        session.get.side_effect = pages
        out, note = arbeitnow.fetch(7, session, pause=0)
        self.assertEqual(len(out), 4)          # ads older than 7 days are left out
        self.assertIsNone(note)
        self.assertEqual(session.get.call_count, 3)  # page 3 is wholly outside the window, so no page 4

    def test_rate_limit_retried_and_partial_results_kept(self):
        busy = fake_response(429, {})
        session = MagicMock()
        session.get.side_effect = [fake_response(200, {'data': [self.entry(1)] * 2, 'links': {'next': 'p2'}}),
                                   busy, fake_response(200, {'data': [self.entry(2)], 'links': {'next': None}})]
        with patch.object(arbeitnow.time, 'sleep'):
            out, note = arbeitnow.fetch(7, session)
        self.assertEqual((len(out), note), (3, None))
        session.get.side_effect = [fake_response(200, {'data': [self.entry(1)] * 2, 'links': {'next': 'p2'}})] + [busy] * 4
        with patch.object(arbeitnow.time, 'sleep'):
            out, note = arbeitnow.fetch(7, session)
        self.assertEqual(len(out), 2)
        self.assertIn('stopped at page 2', note)

    def test_arbeitnow_is_not_sent_to_apify(self):
        cfg = dict(CFG, countries=['GB', 'DE'], boards={'GB': ['indeed', 'arbeitnow'], 'DE': ['arbeitnow']})
        self.assertEqual(main.search_plan(cfg), {'GB': ['indeed']})

    def test_legal_form_does_not_split_a_job(self):
        a = dict(main.classify(job(), 'DE', CFG, 7), company='Quantum-Systems GmbH')
        b = dict(main.classify(job(), 'DE', CFG, 7), company='Quantum Systems')
        self.assertEqual(main.key(a), main.key(b))
        self.assertNotEqual(main.company_name('AS Roma'), '')

    def test_jobs_seen_under_the_old_key_stay_seen(self):
        lead = dict(main.classify(job(), 'DE', CFG, 7), company='Acme GmbH')
        old = __import__('hashlib').sha256((main._norm('Acme GmbH') + '|' + main._norm(lead['title'])).encode()).hexdigest()
        found = {}
        main.add_candidate(found, lead, {old: '2026-12-01'}, {})
        self.assertEqual(found, {})

    def test_old_per_country_key_matches_other_spelling(self):
        # Rejected on 20 Dec from LinkedIn as "Quantum Systems" (per-country key), later seen as "Quantum-Systems GmbH".
        title = 'Senior Software Engineer - Developer Infrastructure (m/f/d)'
        old = __import__('hashlib').sha256((main._norm('Quantum Systems') + '|' + main._norm(title) + '|DE').encode()).hexdigest()
        lead = dict(main.classify(job(), 'DE', CFG, 7), company='Quantum-Systems GmbH', title=title, countries=['GB', 'DE', 'CH'])
        found = {}
        main.add_candidate(found, lead, {}, {old: '2026-12-20'})
        self.assertEqual(found, {})


class BalanceTests(unittest.TestCase):
    def test_openrouter_balance_and_key_spend(self):
        import balances
        credits = fake_response(200, {'data': {'total_credits': 105, 'total_usage': 92.2588}})
        key = fake_response(200, {'data': {'usage_daily': 1.2229, 'usage_monthly': 2.6102, 'limit_remaining': None}})
        with patch.object(balances.requests, 'get', side_effect=[credits, key]):
            b = balances.openrouter('k')
        self.assertEqual((b['remaining'], b['key_month'], b['key_today']), (12.74, 2.6102, 1.2229))
        self.assertNotIn('key_remaining', b)

    def test_key_spend_is_optional(self):
        import balances
        credits = fake_response(200, {'data': {'total_credits': 10, 'total_usage': 4}})
        with patch.object(balances.requests, 'get', side_effect=[credits, main.requests.ConnectionError()]):
            self.assertEqual(balances.openrouter('k')['remaining'], 6)


class AiReviewFlowTests(unittest.TestCase):
    def setUp(self):
        self.strong = main.classify(job(), 'DE', CFG, 7)
        self.weak = dict(self.strong, title='Cloud Engineer', score=5)

    def run_review(self, results):
        state, notes = {}, []
        with patch.object(main.ai.Reviewer, 'review_all', return_value=results):
            kept, dropped, _ = main.ai_review([self.strong, self.weak], CFG, state, notes, 'key')
        return kept, dropped, state, notes

    def test_ai_drop_and_keep(self):
        kept, dropped, state, notes = self.run_review([verdict(fully_remote='no'), verdict(fit_score=7)])
        self.assertEqual([j['title'] for j in kept], ['Cloud Engineer'])
        self.assertEqual([main.key(j) for j, _, _ in dropped], [main.key(self.strong)])
        self.assertIn('AI review', notes[-1])

    def test_ai_failure_falls_back_to_regex_threshold(self):
        kept, dropped, _, _ = self.run_review([RuntimeError('x'), RuntimeError('x')])
        self.assertEqual([j['title'] for j in kept], ['Platform Engineer'])
        self.assertIn('Not AI-checked', kept[0]['flags'])
        self.assertEqual(dropped, [])

    def test_no_key_uses_keyword_threshold(self):
        notes = []
        kept, _, _ = main.ai_review([self.strong, self.weak], CFG, {}, notes, '')
        self.assertEqual(len(kept), 1)
        self.assertIn('not available', notes[0])

    def test_message_includes_ai_fields(self):
        j = dict(self.strong, ai=verdict(), flags=[])
        with patch.dict(main.os.environ, {'SMTP_USER': 'a@example.com', 'EMAIL_TO': 'b@example.com'}):
            msg = main.make_message([j], [], ['note'], 'b@example.com')
        text, html = msg.get_body(('plain',)).get_content(), msg.get_body(('html',)).get_content()
        self.assertIn('[8/10]', text)
        self.assertIn('EKS platform role.', text)
        self.assertIn('Excellent matches', html)
        self.assertIn('✓ Fully remote', html)
        self.assertEqual(msg['Subject'], f"Job digest: 1 excellent match · 1 new ({main.TODAY.strftime('%-d %b')})")

    def test_email_escapes_and_drops_unsafe_links(self):
        j = dict(self.strong, title='<b>x</b>', url='javascript:alert(1)', ai=verdict(summary='<script>'), flags=[])
        with patch.dict(main.os.environ, {'SMTP_USER': 'a@example.com'}):
            html = main.make_message([j], [], [], 'b@example.com').get_body(('html',)).get_content()
        self.assertNotIn('<script>', html)
        self.assertNotIn('javascript:', html)
        self.assertIn('&lt;b&gt;x&lt;/b&gt;', html)

    def test_email_groups_by_fit_and_handles_unchecked(self):
        jobs = [dict(self.strong, ai=verdict(fit_score=9), flags=[]), dict(self.strong, title='B', ai=verdict(fit_score=6), flags=[]),
                dict(self.strong, title='C', ai=None, flags=['Not AI-checked'])]
        with patch.dict(main.os.environ, {'SMTP_USER': 'a@example.com'}):
            text = main.make_message(jobs, ['DE failed'], [], 'b@example.com').get_body(('plain',)).get_content()
        self.assertLess(text.index('EXCELLENT MATCHES'), text.index('GOOD MATCHES'))
        self.assertLess(text.index('GOOD MATCHES'), text.index('UNREVIEWED'))
        self.assertIn('Not checked by AI', text)
        self.assertIn('DE failed', text)

    def test_short_email_has_no_attachment(self):
        with patch.dict(main.os.environ, {'SMTP_USER': 'a@example.com'}):
            msg = main.make_message([dict(self.strong, ai=verdict(), flags=[])], [], [], 'b@example.com')
        self.assertEqual(list(msg.iter_attachments()), [])

    def test_long_email_stays_under_gmail_limit_and_attaches_full_report(self):
        jobs = [dict(self.strong, title=f'Job {i:03}', url=f'https://example.com/{i}',
                     ai=verdict(fit_score=9 - i % 4, summary='Platform role. ' * 20), flags=[]) for i in range(150)]
        with patch.dict(main.os.environ, {'SMTP_USER': 'a@example.com'}):
            msg = main.make_message(jobs, [], [], 'b@example.com')
        body = msg.get_body(('html',)).get_content()
        self.assertLessEqual(len(body.encode()), main.digest_email.MAX_INLINE_BYTES)
        self.assertIn('Job 000', body)
        self.assertIn('more in the attached full report', body)
        [report] = list(msg.iter_attachments())
        self.assertEqual(report.get_filename(), f'job-digest-{main.TODAY.isoformat()}.html')
        full = report.get_content()
        self.assertTrue(all(f'Job {i:03}' in full for i in range(150)))
        self.assertNotIn('more in the attached', full)
        self.assertIn('Job 149', msg.get_body(('plain',)).get_content())

    def test_ai_disabled_uses_keyword_threshold(self):
        notes = []
        kept, _, _ = main.ai_review([self.strong, self.weak], dict(CFG, ai_enabled=False), {}, notes, 'key')
        self.assertEqual([j['title'] for j in kept], ['Platform Engineer'])
        self.assertIn('switched off', notes[0])


class GeneralSearchTests(unittest.TestCase):
    def test_custom_keyword_rules_for_another_field(self):
        cfg = config.validate({'countries': ['US'], 'title_terms': ['designer'], 'required_terms': ['figma'],
                               'skill_points': 'figma = 5\nux research, user research = 3', 'keyword_min_score': 5, 'prefilter_min_score': 5})
        ad = job('Lead product design for our app in Figma, run UX research and ship weekly. ' * 3, location='Remote, United States', title='Senior Product Designer')
        item = main.classify(ad, 'US', cfg, 5)
        self.assertEqual(item['score'], 8)
        self.assertEqual(item['reasons'], ['figma', 'ux research'])
        self.assertIsNone(main.classify(dict(ad, title='Backend Engineer'), 'US', cfg, 5))

    def test_ads_limited_to_unsearched_country_dropped(self):
        cfg = dict(CFG, countries=['GB'])
        self.assertIsNone(main.classify(job(DESCRIPTION + ' Remote, Poland only.'), 'GB', cfg, 7))
        self.assertIsNone(main.classify(job(location='Lisbon, Portugal'), 'GB', cfg, 7))
        self.assertIsNotNone(main.classify(job(location='Remote, Europe'), 'GB', cfg, 7))

    def test_eligibility_flag_names_country(self):
        item = main.classify(job(DESCRIPTION.replace('within Germany', 'from home'), location='Remote'), 'GB', CFG, 7)
        self.assertIn('Confirm you can work from the United Kingdom', item['flags'])


class SettingsInWorkerTests(unittest.TestCase):
    def test_contract_toggle(self):
        self.assertIsNone(ai.decide(verdict(employment='contract'), CFG))
        self.assertEqual(ai.decide(verdict(employment='contract'), dict(CFG, exclude_contract=True)), 'contract role')

    def test_min_fit_lever(self):
        self.assertIsNone(ai.decide(verdict(fit_score=6), CFG))
        self.assertIsNotNone(ai.decide(verdict(fit_score=6), dict(CFG, ai_min_fit=7)))

    def test_clearance_toggle_in_keyword_pass(self):
        text = DESCRIPTION + ' Existing SC clearance preferred.'
        self.assertIsNone(main.classify(job(text), 'GB', CFG, 7))
        self.assertIsNotNone(main.classify(job(text), 'GB', dict(CFG, exclude_clearance=False), 7))

    def test_due_respects_pause_interval_and_force(self):
        today = main.TODAY.isoformat()
        self.assertIsNone(main.due({}, CFG, False))
        self.assertIn('Paused', main.due({}, dict(CFG, paused=True), False))
        self.assertIsNotNone(main.due({'last_attempt': today}, CFG, False))
        self.assertIsNone(main.due({'last_attempt': today}, dict(CFG, paused=True), True))


class AuditFixTests(unittest.TestCase):
    """Cases found by replaying a real UK/Germany scan (2026-12-20)."""

    def test_title_variants_are_matched(self):
        for title in ('Lead Dev Ops Engineer | Remote', 'Senior DevSecOps Engineer', 'Senior OpenShift Engineer',
                      'Senior Software Engineer, Containers'):
            self.assertIsNotNone(main.classify(job(title=title), 'DE', CFG, 7), title)

    def test_spaced_and_hyphenated_terms_match(self):
        self.assertTrue(main.term_in('argo cd', 'we use argocd and argo-cd'))
        self.assertTrue(main.term_in('dev ops', 'lead devops engineer'))
        self.assertFalse(main.term_in('aws', 'labour laws'))

    def test_german_as_a_plus_is_not_a_requirement(self):
        for text in (' Fluency in English; German is a plus but not required.', ' Fluent English, fluent German preferred.'):
            self.assertIsNotNone(main.classify(job(DESCRIPTION + text), 'DE', CFG, 7), text)
        for text in (' German (C1) required, English a plus.', ' Fluent German and English are required.'):
            self.assertIsNone(main.classify(job(DESCRIPTION + text), 'DE', CFG, 7), text)

    def test_bpss_is_not_a_clearance(self):
        self.assertIsNotNone(main.classify(job(DESCRIPTION + ' Security clearance: BPSS.'), 'GB', CFG, 7))
        self.assertIsNone(main.classify(job(DESCRIPTION + ' Security clearance: BPSS and SC required.'), 'GB', CFG, 7))

    def test_heavy_travel_is_not_remote(self):
        lead, reason = main.screen(job(DESCRIPTION + ' Ability to travel up to 60% of the time.'), 'GB', CFG, 7)
        self.assertEqual((lead, reason), (None, 'travel'))
        self.assertIsNotNone(main.classify(job(DESCRIPTION + ' Travel up to 10%. No travel, 100% remote.'), 'GB', CFG, 7))

    def test_regions_outside_search_dropped(self):
        for loc in ('Vietnam', 'APAC', 'Ukraine', 'LATAM'):
            self.assertEqual(main.screen(job(location=loc), 'GB', CFG, 7)[1], 'other country location', loc)

    def test_remote_boards_searched_once(self):
        cfg = dict(CFG, countries=['GB', 'DE', 'CH'],
                   boards={'GB': ['indeed', 'remote'], 'DE': ['linkedin', 'remote'], 'CH': ['remote']})
        self.assertEqual(main.search_plan(cfg), {'GB': ['indeed', 'remote'], 'DE': ['linkedin']})
        cfg['boards']['GB'] = ['indeed']
        self.assertEqual(main.search_plan(cfg), {'GB': ['indeed'], 'DE': ['linkedin', 'remote']})

    def test_remote_board_ad_targets_every_country(self):
        item = main.classify(job(DESCRIPTION.replace('within Germany', 'from home'), location='Remote'), 'GB', CFG, 7)
        lead, _ = main.screen(job(DESCRIPTION.replace('within Germany', 'from home'), location='Remote'), 'GB', CFG, 7, ['GB', 'DE'])
        self.assertEqual(lead['countries'], ['GB', 'DE'])
        self.assertIn('Confirm you can work from the United Kingdom or Germany', lead['flags'])
        self.assertEqual(item['countries'], ['GB'])

    def test_concerns_do_not_repeat_flags(self):
        out = ai.flags(verdict(fully_remote='unclear', concerns=['Fully remote working is not stated', 'Go experience needed']))
        self.assertEqual(out, ['Confirm fully remote', 'Go experience needed'])

    def test_rank_prefers_confirmed_eligibility_before_fit(self):
        sure = {'title': 'B', 'score': 5, 'ai': verdict(fit_score=9)}
        unsure = {'title': 'A', 'score': 20, 'ai': verdict(fit_score=9, fully_remote='unclear')}
        better = {'title': 'C', 'score': 5, 'ai': verdict(fit_score=10, fully_remote='unclear')}
        self.assertEqual([j['title'] for j in sorted([unsure, sure, better], key=main.rank)], ['B', 'C', 'A'])


if __name__ == '__main__': unittest.main()
