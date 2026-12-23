import datetime as dt
import json
import logging
import os
import re
import smtplib
import ssl
import time
import uuid
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from email.message import EmailMessage

import requests
from google.cloud import storage
from google.api_core.exceptions import NotFound, PreconditionFailed

import ai
import attendance
import identity
from identity import clean, company_name, key, norm as _norm
import arbeitnow
import balances as live
import config
import digest_email

LOG = logging.getLogger('digest')
API = 'https://api.apify.com/v2'
ACTOR = 'centorprat~multi-job-board-scraper'
TODAY = dt.datetime.now(dt.timezone.utc).date()
APIFY_TIMEOUT = 900  # seconds per country run; a run that overruns keeps what it collected
KEEP_UNSORTED_DAYS = 14
ITEM_FIELDS = 'title,company,location,workplace,jobType,salary,postedAt,description,url,board,alsoOn,seniorityClass,applyUrl,applicationUrl,requisitionId,jobRequisitionId'
DASHBOARD = os.environ.get('DASHBOARD_URL', '')
# Places outside the actor's country list that remote boards use as ad locations.
OTHER_PLACES = ['apac', 'asia', 'asia pacific', 'latam', 'latin america', 'americas', 'north america', 'south america',
                'africa', 'middle east', 'vietnam', 'ukraine', 'pakistan', 'nigeria', 'kenya', 'egypt', 'turkey', 'türkiye',
                'serbia', 'bulgaria', 'hungary', 'greece', 'croatia', 'lithuania', 'latvia', 'estonia', 'slovakia', 'slovenia',
                'indonesia', 'thailand', 'china', 'taiwan', 'south korea', 'israel', 'chile', 'peru', 'uruguay', 'costa rica',
                'armenia', 'bangladesh', 'sri lanka', 'nepal', 'ghana', 'morocco', 'tunisia', 'belarus', 'russia', 'kazakhstan']
# Words that turn "German ..." into a nice-to-have rather than a requirement.
SOFT_LANGUAGE = re.compile(r'\b(?:preferred|a plus|nice to have|nice-to-have|not required|not a must|not necessary|advantage|'
                           r'advantageous|beneficial|bonus|helpful|desirable|von vorteil|wünschenswert|optional)\b')


def classify(job, country, cfg, min_score):
    """Cheap keyword pass. Returns a lead dict, or None to drop."""
    return screen(job, country, cfg, min_score)[0]


def screen(job, country, cfg, min_score, targets=None):
    """Keyword pass with the reason: returns (lead, None) or (None, drop reason).
    targets: countries the ad is a candidate for (default: the searched country; remote boards serve several)."""
    title = job.get('title') or ''
    desc = job.get('description') or job.get('descriptionText') or ''
    text = clean(title + ' ' + desc)
    location = clean(job.get('location') or '')
    workplace = clean(job.get('workplace') or '')
    job_type = clean(job.get('jobType') or '')
    if not desc or len(desc) < 120:
        return None, 'too short'
    days = attendance.office_days(text)
    if cfg['require_fully_remote']:
        limit = cfg['max_office_days_month']
        if workplace in ('on-site', 'onsite', 'on site', 'office') or (workplace == 'hybrid' and not limit):
            return None, 'board says hybrid/on-site'
        if days is not None and days > limit:
            return None, 'office days'
    if cfg['exclude_contract'] and re.search(r'contract|freelance|temporary', job_type):
        return None, 'contract'
    if cfg['title_terms'] and not any(term_in(t, clean(title)) for t in cfg['title_terms']):
        return None, 'title'
    if cfg['exclude_clearance'] and attendance.clearance_required(text):
        return None, 'clearance'
    # Language rules here only recognise German; the AI review handles every language.
    if cfg['exclude_language_required'] and german_required(text):
        return None, 'language required'
    if cfg['require_english_ad']:
        german = len(re.findall(r'\b(?:und|der|die|das|deine|deiner|kenntnisse|erfahrung|arbeitest|aufgaben|wir|mit|du|unser)\b', text))
        english = len(re.findall(r'\b(?:and|the|your|you|experience|work|with|our|skills|engineer|are)\b', text))
        if german > max(8, english * 1.4):
            return None, 'not English'
    others = [c for c in config.COUNTRIES if c not in cfg['countries']]
    if any(re.search(rf'\b{re.escape(n)}\s+only\b', text + ' ' + location) for c in others for n in country_names(c)):
        return None, 'other country only'
    reasons, score = [], 0
    for skill in cfg['skill_points']:
        if any(term_in(t, text) for t in skill['terms']):
            score += skill['points']
            reasons.append(skill['terms'][0])
    if score < min_score or (cfg['required_terms'] and not any(term_in(t, text) for t in cfg['required_terms'])):
        return None, 'low score'
    flags = []
    if re.search(r'\b(eligible|eligibility|undergo|obtain|obtainable|clearance|security check|sicherheitsüberprüfung|sicherheitsueberpruefung|\bsc\b)\b', text):
        flags.append('Check clearance requirements')
    if re.search(r'\b(german|deutsch)\b', text):
        flags.append('Check German-language requirement')
    if cfg['require_fully_remote'] and travel_share(text) >= 30:
        return None, 'travel'
    if cfg['require_fully_remote'] and re.search(r'\b(?:50|60|70|80|90|100)\s*%\s+(?:in[ -]office|on[ -]site|onsite|office)', text):
        return None, 'office days'
    if workplace == 'hybrid' and days is None:
        flags.append('Confirm monthly office attendance')
    if re.search(r'\b(?:hybrid|on[ -]site|in[ -]office|office|travel|customer sites|client sites|visits)\b', text):
        flags.append('Confirm office and travel frequency')
    if not re.search(r'fully remote|100\s*%\s*remote|remote first|remote-first|work from anywhere|remote (?:within|in|from|across)|remote work|work remotely', text):
        flags.append('Confirm remote arrangement')
    # Drop ads whose location names only countries we are not searching.
    wanted = [n for c in cfg['countries'] for n in country_names(c)] + ['europe', 'emea', 'worldwide', 'anywhere', 'global']
    elsewhere = [n for c in others for n in country_names(c)] + OTHER_PLACES
    if location and any(term_in(n, location) for n in elsewhere) and not any(term_in(n, location) for n in wanted):
        return None, 'other country location'
    targets = targets or [country]
    if not any(term_in(n, text + ' ' + location) for c in targets for n in country_names(c) + ['europe', 'emea', 'worldwide', 'anywhere']):
        flags.append('Confirm you can work from ' + ' or '.join(f'the {config.COUNTRIES[c]}' if c in ('GB', 'US', 'NL', 'AE', 'PH', 'CZ') else config.COUNTRIES[c] for c in targets))
    if re.search(r'contract|freelance|temporary', job_type):
        flags.append('Contract role')
    elif re.search(r'\b(?:contract|freelance|freelancer|b2b|inside ir35|outside ir35)\b', text):
        flags.append('Check whether this is a permanent role')
    for match in re.finditer(r'\b(\d{1,2})\s*\+?\s*years', text):
        if int(match.group(1)) >= 8:
            flags.append('Check seniority / years of experience')
            break
    return {'title': title, 'company': job.get('company') or 'Employer not stated',
            'location': job.get('location') or country, 'url': job.get('url') or job.get('jobUrl') or '',
            'req_id': job.get('requisitionId') or job.get('jobRequisitionId'),
            'apply_url': job.get('applyUrl') or job.get('applicationUrl'), 'office_days': days,
            'date': (job.get('postedAt') or '')[:10], 'country': country, 'countries': list(targets), 'score': score,
            'reasons': reasons, 'flags': list(dict.fromkeys(flags)),
            'salary': salary_text(job.get('salary')), 'workplace': job.get('workplace') or '', 'job_type': job.get('jobType') or '',
            'board': job.get('board') or '', 'also_on': job.get('alsoOn') or [], 'description': desc, 'ai': None}, None


def term_in(term, text):
    """Whole-word, case-insensitive match; text is already cleaned. A space in the term also matches a hyphen or
    nothing ("argo cd" finds "argocd", "argo-cd"), and a trailing "s" is allowed ("container" finds "containers")."""
    words = [re.escape(w) for w in term.lower().split()]
    return re.search(r'(?<![a-z0-9])' + r'[\s-]?'.join(words) + r's?(?![a-z0-9])', text) is not None


def german_required(text):
    """True if the ad asks for German as a requirement (not just a nice-to-have)."""
    pattern = (r'\b(german|deutsch)(?:[- ]?language|[- ]?kenntnisse|[- ]?sprachkenntnisse)?\b.{0,60}?\b(required|mandatory|essential|'
               r'fluent|fluency|c1|c2|fließend|erforderlich|voraussetzung|zwingend)\b|\b(fluent|fluency in|native|c1|c2)\b.{0,25}\b(german|deutsch)\b')
    for m in re.finditer(pattern, text):
        # Look at the match and the rest of its clause, so "German C1 required, English a plus" still counts.
        clause = m.group(0) + re.match(r'[^,.;:()\n]{0,30}', text[m.end():]).group(0)
        if not SOFT_LANGUAGE.search(clause):
            return True
    return False


def travel_share(text):
    """Highest travel percentage the ad states ("travel up to 60%", "40% travel"), or 0."""
    shares = [int(a or b) for a, b in re.findall(r'\btravel\w*\b[^.%]{0,40}?\b(\d{2,3})\s*%(?!\s*remote)|\b(\d{2,3})\s*%\s+(?:of (?:the )?time )?(?:travel|on the road)', text)]
    return max([s for s in shares if s <= 100], default=0)


def country_names(code):
    return [config.COUNTRIES[code].lower()] + config.COUNTRY_ALIASES.get(code, [])


def salary_text(s):
    if not s:
        return ''
    if not isinstance(s, dict):
        return str(s)
    fmt = lambda v: f'{v:,.0f}' if isinstance(v, (int, float)) else str(v)
    lo, hi = s.get('min'), s.get('max')
    if lo is None and hi is None:
        return ''
    rng = fmt(hi if lo is None else lo) if hi in (None, lo) or lo is None else f'{fmt(lo)}–{fmt(hi)}'
    return ' '.join(x for x in (s.get('currency') or '', rng) if x) + (f" / {s['period']}" if s.get('period') else '')


def add_candidate(found, parsed, seen, rejected):
    parsed['_sig'] = identity.signature(parsed)
    if identity.remembered(parsed, seen) or identity.remembered(parsed, rejected):
        return
    match = next((k for k, item in found.items() if identity.matches(item['_sig'], parsed['_sig'])), None)
    if match is not None:
        prev = found.pop(match)
        countries = set(prev['countries']) | set(parsed['countries'])
        if prev['score'] >= parsed['score']:
            parsed, prev = prev, parsed
        parsed['countries'] = [c for c in config.COUNTRIES if c in countries]
        parsed['_sig']['req'] = parsed['_sig']['req'] or prev['_sig']['req']
    found[key(parsed)] = parsed


def date_window(days):
    return '24h' if days <= 1 else 'week' if days <= 7 else 'month'


def apify_error(response):
    try:
        return response.json()['error']['message']
    except Exception:
        return response.text[:200]


def fetch_items(dataset_id, headers):
    items, offset = [], 0
    while offset < 20000:
        response = requests.get(f'{API}/datasets/{dataset_id}/items', headers=headers, timeout=60,
                                params={'offset': offset, 'limit': 1000, 'fields': ITEM_FIELDS, 'clean': 'true'})
        response.raise_for_status()
        page = response.json()
        items += page
        if len(page) < 1000:
            break
        offset += 1000
    return items


def start_run(body, headers, label):
    """Start an actor run, waiting while the account's concurrent-run limit is reached."""
    for attempt in range(40):
        response = requests.post(f'{API}/acts/{ACTOR}/runs', params={'timeout': APIFY_TIMEOUT}, headers=headers, json=body, timeout=30)
        if response.ok:
            return response.json()['data']
        message = apify_error(response)
        if response.status_code in (402, 429) and 'concurren' in message.lower():
            LOG.info('%s waiting for a free Apify run slot', label)
            time.sleep(20)
            continue
        raise RuntimeError(f'Apify refused the {label} search (HTTP {response.status_code}): {message}')
    raise RuntimeError(f'{label} search never got an Apify run slot')


def fetch_country(country, token, cfg, keywords=None, boards=None):
    """Run the scraper for one country (and optionally a subset of keywords or boards). Returns (items, note).
    Partial results are kept if the run stops early."""
    headers = {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}
    keywords = keywords or cfg['keywords']
    label = f"{country} '{keywords[0]}'" if len(keywords) == 1 else country
    # Input follows the actor's OpenAPI input schema.
    body = {'keywords': keywords, 'country': country, 'boards': boards or [b for b in cfg['boards'][country] if b not in config.DIRECT_BOARDS],
            'remoteOnly': cfg['remote_only_search'], 'maxJobsPerBoard': cfg['max_jobs_per_board'],
            'datePosted': date_window(cfg['posted_within_days']), 'includeDetails': True,
            'onlyWithSalary': cfg['only_with_salary']}
    if cfg['exclude_title_words']:
        body['excludeKeywords'] = cfg['exclude_title_words']
    run = start_run(body, headers, label)
    run_id, done = run['id'], False
    try:
        deadline = time.monotonic() + APIFY_TIMEOUT + 120
        while time.monotonic() < deadline:
            time.sleep(10)
            status = requests.get(f'{API}/actor-runs/{run_id}', headers=headers, timeout=20)
            status.raise_for_status()
            run = status.json()['data']
            if run['status'] in {'SUCCEEDED', 'FAILED', 'ABORTED', 'TIMED-OUT'}:
                done = True
                break
        if not done:
            requests.post(f'{API}/actor-runs/{run_id}/abort', headers=headers, timeout=20)
            done = True
        items = fetch_items(run['defaultDatasetId'], headers)
    except BaseException:
        if not done:
            try: requests.post(f'{API}/actor-runs/{run_id}/abort', headers=headers, timeout=10)
            except Exception: LOG.exception('Could not abort scraper run')
        raise
    cost = run.get('usageTotalUsd')
    LOG.info('%s scraper %s: %s items, $%s', label, run['status'], len(items), cost)
    if run['status'] == 'SUCCEEDED':
        return items, None
    if not items:
        raise RuntimeError(f"{label} scraper ended {run['status']} with no results")
    return items, f"{label} search ended early ({run['status']}); used the {len(items)} ads it had collected."


def search_plan(cfg):
    """{country: boards} for this run. Remote boards are worldwide, so only the first country that has them searches them."""
    plan, remote_done = {}, False
    for c in cfg['countries']:
        # Free feeds (Arbeitnow) are read directly, not through Apify.
        boards = [b for b in cfg['boards'][c] if b not in config.DIRECT_BOARDS and (b != 'remote' or not remote_done)]
        remote_done = remote_done or 'remote' in boards
        if boards:
            plan[c] = boards
    return plan


def fetch_arbeitnow(cfg):
    return arbeitnow.fetch(cfg['posted_within_days'])


def send(message, password):
    with smtplib.SMTP_SSL('smtp.gmail.com', 465, context=ssl.create_default_context(), timeout=30) as smtp:
        smtp.login(os.environ['SMTP_USER'], password.replace(' ', '').strip())
        smtp.send_message(message)


def make_message(jobs, errors, notes, to, title='Job digest'):
    return digest_email.build(jobs, errors, notes, os.environ['SMTP_USER'], to, TODAY, DASHBOARD, title)


def read_secret(path):
    try:
        return open(path).read().strip()
    except OSError:
        return ''


def ai_review(candidates, cfg, state, notes, api_key):
    """Returns (kept, dropped, exhausted). dropped is a list of (job, reason, fit). Falls back to keyword rules on failure."""
    month = TODAY.strftime('%Y-%m')
    usage = state.get('ai', {})
    if usage.get('month') != month: usage = {'month': month, 'spent': 0.0}
    state['ai'] = usage
    usage['incomplete'] = False
    keyword_only = [j for j in candidates if j['score'] >= cfg['keyword_min_score']]
    if not cfg['ai_enabled']:
        notes.append('AI review is switched off; ranked by keyword rules only.')
        return keyword_only, [], False
    if not api_key:
        usage['incomplete'] = bool(candidates)
        notes.append('OpenRouter key is not available; ranked by keyword rules only.')
        return keyword_only, [], False
    reviewer = ai.Reviewer(api_key, cfg['ai_model'], cfg['candidate_profile'], cfg['ai_reasoning_effort'])
    results = reviewer.review_all([(j, j['description'], j['countries']) for j in candidates])
    usage['spent'] = round(usage['spent'] + reviewer.spent, 4)
    kept, dropped, failed = [], [], 0
    for job, verdict in zip(candidates, results):
        if isinstance(verdict, Exception):
            failed += 1
            if job['score'] >= cfg['keyword_min_score']:
                kept.append(dict(job, flags=job['flags'] + ['Not AI-checked']))
            continue
        if verdict['fully_remote'] == 'yes' and (job.get('office_days') or verdict.get('office_days_month', -1) > 0):
            verdict['fully_remote'] = 'limited'
            verdict['office_days_month'] = max(job.get('office_days') or 0, verdict.get('office_days_month', -1))
        reason = ai.decide(verdict, cfg)
        if reason:
            LOG.info('AI dropped %s (%s): %s', job['title'], job['company'], reason)
            job['drop_evidence'] = verdict.get('evidence', {})
            dropped.append((job, reason, verdict['fit_score']))
            continue
        kept.append(dict(job, ai=verdict, flags=ai.flags(verdict)))
    usage['incomplete'] = bool(failed)
    if reviewer.exhausted:
        notes.append('OpenRouter credits ran out during this run; the remaining ads used keyword rules only.')
    notes.append(f"AI review ({cfg['ai_model']}): {len(candidates) - failed} checked, {len(dropped)} dropped, "
                 f'{failed} not checked; cost ${reviewer.spent:.3f} (this month ${usage["spent"]:.2f}).')
    LOG.info('AI calls=%s spent=%.4f', reviewer.calls, reviewer.spent)
    return kept, dropped, reviewer.exhausted


LEVELS = {'ok': 0, 'low': 1, 'exhausted': 2}


def check_alerts(state, cfg, balances, exhausted):
    """Return alert lines for balances that got worse since the last alert. Each level alerts once until it recovers."""
    alerts = state.setdefault('alerts', {})
    lines = []
    for kind, label, threshold, top_up in (
            ('apify', 'Apify (job scraping)', cfg['alert_apify_remaining_usd'], 'https://console.apify.com/billing'),
            ('openrouter', 'OpenRouter (AI review)', cfg['alert_openrouter_remaining_usd'], 'https://openrouter.ai/settings/credits')):
        b = balances.get(kind)
        if b is None and kind not in exhausted:
            continue
        remaining = b['remaining'] if b else 0.0
        level = 'exhausted' if kind in exhausted or remaining <= 0.01 else 'low' if remaining < threshold else 'ok'
        if LEVELS[level] > LEVELS[alerts.get(kind, 'ok')]:
            detail = f"${remaining:.2f} left" + (f" of ${b['limit']:.2f}" if b else '')
            if b and b.get('resets'): detail += f", resets {b['resets']}"
            what = 'is used up' if level == 'exhausted' else f'is below your ${threshold:.2f} alert level'
            lines.append(f'{label} {what}: {detail}. Top up: {top_up}')
        alerts[kind] = level
    return lines


def send_alert(lines, password, to):
    msg = EmailMessage()
    msg['From'] = os.environ['SMTP_USER']
    msg['To'] = to
    msg['Subject'] = 'Job search alert: balance ' + ('used up' if any('used up' in l for l in lines) else 'running low')
    msg.set_content('\n\n'.join(lines + ['Runs keep going and fall back where they can.' + (f' Settings: {DASHBOARD}' if DASHBOARD else '')]))
    send(msg, password)


def balances_now(token, or_key):
    out = {}
    for kind, fn, secret in (('apify', live.apify, token), ('openrouter', live.openrouter, or_key)):
        if not secret:
            continue
        try:
            out[kind] = fn(secret)
        except Exception as exc:
            LOG.warning('Could not read %s balance: %s', kind, type(exc).__name__)
    return out


def rank(job):
    """Eligibility first, then fit and keyword score."""
    v = job.get('ai')
    unclear = sum(v[k] == 'unclear' for k in ('fully_remote', 'country_ok')) if v else 2
    return (list(config.TIERS).index(config.tier(job)), -(v['fit_score'] if v else -1), unclear, -job['score'], job['title'].lower())


def take_run_request(bucket):
    """Consume a 'Run now' request left by the dashboard. Returns True if one was present."""
    blob = bucket.blob('run_request.json')
    try:
        blob.reload()
        blob.delete(if_generation_match=blob.generation)
        return True
    except (NotFound, PreconditionFailed):
        return False


def read_inbox(bucket):
    """The dashboard's inbox decisions; empty until the first one is made."""
    try:
        return json.loads(bucket.blob('inbox.json').download_as_text())
    except NotFound:
        return {}


def due(state, cfg, forced):
    """Return a reason not to run, or None."""
    if forced:
        return None
    if cfg['paused']:
        return 'Paused in settings'
    last = config.schedule_base(state)
    if last and (TODAY - dt.date.fromisoformat(last)).days < cfg['interval_days']:
        return f"Last run {last}; next after {cfg['interval_days']} days"
    return None


def public(job):
    # The ad text lets the dashboard tailor a CV to the job later.
    return {k: job.get(k) for k in ('title', 'company', 'location', 'url', 'date', 'country', 'countries', 'score', 'reasons', 'flags', 'ai',
                                    'salary', 'workplace', 'job_type', 'board', 'also_on')} | {'description': (job.get('description') or '')[:20_000]}


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')


@contextmanager
def run_lock(bucket):
    # Longer than Cloud Run's 60-minute task timeout. Compare generations on takeover and release.
    lock = bucket.blob('run_lock.json')
    try:
        try:
            lock.reload()
            generation = lock.generation
            if config.active_lock(json.loads(lock.download_as_text(if_generation_match=generation))):
                yield False
                return
        except NotFound:
            generation = 0
        lock.upload_from_string(json.dumps({'expires_at': time.time() + 3900}), content_type='application/json',
                                if_generation_match=generation)
    except PreconditionFailed:
        yield False
        return
    try:
        yield True
    finally:
        try:
            lock.delete(if_generation_match=lock.generation)
        except (NotFound, PreconditionFailed):
            LOG.warning('Run lease was already removed or replaced')


def collect(cfg, state, forced, token, or_key, balances, inbox):
    cutoff = lambda days: (TODAY - dt.timedelta(days=days)).isoformat()
    # Jobs sorted in the dashboard inbox (passed, applied, saved) are never emailed again. Restoring one lifts that.
    seen = identity.retain(state.get('seen', {}), cutoff(90), identity.sorted_keys(inbox, config.COUNTRIES))
    policy = identity.policy(cfg)
    rejected = identity.retain(state.get('rejected', {}), cutoff(30)) if state.get('policy') == policy else {}
    found, errors, notes = {}, [], []
    # One run per country, or per (country, keyword) when running in parallel: each keyword takes minutes per run.
    parallel = cfg['apify_parallel_runs']
    groups = [None] if parallel == 1 else [[k] for k in cfg['keywords']]
    plan = search_plan(cfg)
    if plan and (not token or balances.get('apify', {}).get('remaining', 1) <= 0.01):
        errors.append('Paid searches skipped because Apify credentials or credit are unavailable.')
        plan = {}
    tasks = [(c, g) for c in plan for g in groups]
    # Worldwide sources are read once per run; each ad is a candidate for every country that has the source on.
    targets_for = {b: [c for c in cfg['countries'] if b in cfg['boards'][c]] for b in ('remote', 'arbeitnow')}
    with ThreadPoolExecutor(max_workers=max(1, min(parallel, len(tasks)) if parallel > 1 else len(plan))) as pool:
        futures = []
        if targets_for['arbeitnow']:
            futures.append((targets_for['arbeitnow'][0], 'Arbeitnow', pool.submit(fetch_arbeitnow, cfg)))
        futures += [(c, f"{c} '{g[0]}'" if g else c, pool.submit(fetch_country, c, token, cfg, g, plan[c])) for c, g in tasks]
    funnel, completed, partial = {}, 0, False
    min_score = cfg['prefilter_min_score'] if cfg['ai_enabled'] else cfg['keyword_min_score']
    for country, label, future in futures:
        try:
            rows, note = future.result()
        except Exception as exc:
            LOG.exception('%s search failed', label)
            errors.append(f'{label} search failed: {exc}')
            continue
        completed += 1
        if note:
            partial = True
            notes.append(note)
        for row in rows:
            if not isinstance(row, dict):
                funnel['malformed'] = funnel.get('malformed', 0) + 1
                continue
            board = str(row.get('board') or '')
            targets = targets_for['remote'] if board.startswith('remote') else targets_for.get(board) or [country]
            try:
                parsed, reason = screen(row, country, cfg, min_score, targets)
            except (TypeError, ValueError, AttributeError):
                funnel['malformed'] = funnel.get('malformed', 0) + 1
                continue
            if not parsed or not digest_email.safe_url(parsed['url']) or not parsed['date']:
                reason = reason or 'no link or date'
                funnel[reason] = funnel.get(reason, 0) + 1
                continue
            try: posted = dt.date.fromisoformat(parsed['date'])
            except ValueError:
                funnel['no link or date'] = funnel.get('no link or date', 0) + 1
                continue
            if not TODAY - dt.timedelta(days=cfg['posted_within_days']) <= posted <= TODAY:
                funnel['too old'] = funnel.get('too old', 0) + 1
                continue
            funnel['passed'] = funnel.get('passed', 0) + 1
            add_candidate(found, parsed, seen, rejected)
    if not completed:
        raise RuntimeError('No search completed. ' + ' '.join(errors))
    candidates = sorted(found.values(), key=lambda x: (-x['score'], x['title'].lower()))
    kept, dropped, ai_exhausted = ai_review(candidates, cfg, state, notes, or_key)
    for job, _, _ in dropped:
        rejected[key(job)] = dict(job['_sig'], at=TODAY.isoformat())
    jobs = sorted(kept, key=rank)
    state.update(seen=seen, rejected=rejected, policy=policy)
    digest = {'at': now(), 'forced': forced, 'candidates': len(candidates), 'funnel': funnel,
              'jobs': [dict(public(j), found=TODAY.isoformat()) for j in jobs], 'notes': notes, 'errors': errors,
              'dropped': [{'title': j['title'], 'company': j['company'], 'url': j['url'],
                           'country': '/'.join(j['countries']), 'reason': reason, 'fit': fit,
                           'evidence': j.get('drop_evidence', {})} for j, reason, fit in dropped]}
    return {'id': uuid.uuid4().hex, 'digest': digest, 'title': cfg['digest_title'],
            'to': cfg['email_to'] or os.environ['EMAIL_TO'],
            'identities': {key(j): j['_sig'] for j in jobs},
            'partial': bool(errors or partial or ai_exhausted or state['ai']['incomplete'])}, ai_exhausted


def unsorted_jobs(bucket, digest):
    """Jobs from earlier digests that were not sorted in the inbox yet, so a new run does not sweep them away.
    Each stays for KEEP_UNSORTED_DAYS after it was found."""
    try:
        old = json.loads(bucket.blob('digest.json').download_as_text())
    except (NotFound, ValueError):
        return []
    skip = {j['url'] for j in digest['jobs']} | {r['job'].get('url') for r in read_inbox(bucket).get('records', {}).values() if r['folder'] != 'inbox'}
    oldest, out = (TODAY - dt.timedelta(days=KEEP_UNSORTED_DAYS)).isoformat(), []
    for job in old.get('jobs', []) + old.get('earlier', []):
        found = job.get('found') or (old.get('at') or '')[:10]
        if found >= oldest and job.get('url') not in skip:
            skip.add(job.get('url'))
            out.append(dict(job, found=found))
    return out


def deliver(bucket, state, save, password):
    pending = state['outbox']
    d = pending['digest']
    if not pending.get('sent_at'):
        message = make_message(d['jobs'], d['errors'], d['notes'], pending['to'], pending['title'])
        message['Message-ID'] = f"<{pending['id']}@jobs-digest.local>"
        send(message, password)
        pending['sent_at'] = now()
        for k, sig in pending['identities'].items():
            state['seen'][k] = dict(sig, at=TODAY.isoformat())
        state.update(last_sent=TODAY.isoformat(), last_success_at=pending['sent_at'])
        save()  # A retry after this checkpoint only has to publish the dashboard.
    d['earlier'] = unsorted_jobs(bucket, d)
    bucket.blob('digest.json').upload_from_string(json.dumps(d), content_type='application/json')
    state['status'] = 'partial' if pending['partial'] else 'successful'
    state.pop('outbox')
    save()
    LOG.info('Sent digest with %s jobs and %s search errors', len(d['jobs']), len(d['errors']))


def execute(bucket):
    cfg, _, error = config.load(bucket)
    if error:
        raise ValueError('Invalid stored settings. Refusing to run with fallback values.')
    forced = take_run_request(bucket)
    blob = bucket.blob('state.json')
    try:
        blob.reload()
        generation = blob.generation
        state = json.loads(blob.download_as_text(if_generation_match=generation))
    except NotFound:
        state, generation = {}, 0

    def save():
        nonlocal generation
        blob.upload_from_string(json.dumps(state), content_type='application/json', if_generation_match=generation)
        generation = blob.generation

    if cfg['paused'] and not forced:
        return
    token = read_secret('/secrets/apify/token')
    or_key = read_secret('/secrets/openrouter/key')
    password = read_secret('/secrets/mail/password')
    skip = due(state, cfg, forced)
    if skip and not state.get('outbox'):
        LOG.info('Not running: %s', skip)
        snapshot = balances_now(token, or_key)
        if snapshot:
            state['balances'] = dict(snapshot, at=now())
            save()
        return
    state.update(last_attempt=TODAY.isoformat(), last_attempt_at=now(), status='running')
    state.pop('last_error', None)
    state.pop('last_skip', None)
    save()

    def refresh(exhausted=()):
        balances = balances_now(token, or_key)
        state['balances'] = dict(balances, at=now())
        previous = dict(state.get('alerts', {}))
        lines = check_alerts(state, cfg, balances, set(exhausted))
        if lines:
            try:
                send_alert(lines, password, cfg['email_to'] or os.environ['EMAIL_TO'])
            except Exception:
                state['alerts'] = previous
                LOG.exception('Could not send alert email')
        return balances

    try:
        if 'outbox' not in state:
            balances = refresh()
            pending, exhausted = collect(cfg, state, forced, token, or_key, balances, read_inbox(bucket))
            state['outbox'] = pending
            save()  # Durable before SMTP. Never rescrape to retry a queued email.
            latest = refresh(['openrouter'] if exhausted else [])
            if latest:
                pending['digest']['notes'].append('Balances: ' + '; '.join(
                    f"{k} ${b['remaining']:.2f} left" for k, b in latest.items()))
            save()
        deliver(bucket, state, save, password)
    except Exception as exc:
        # Never overwrite another writer's generation or mark an undelivered digest as successful.
        state.update(status='failed', last_error=type(exc).__name__)
        if not isinstance(exc, PreconditionFailed):
            save()
        raise


def main():
    logging.basicConfig(level=logging.INFO)
    bucket = storage.Client().bucket(os.environ['STATE_BUCKET'])
    with run_lock(bucket) as acquired:
        if acquired:
            execute(bucket)
        else:
            LOG.info('Another execution holds the run lease')


if __name__ == '__main__':
    main()
