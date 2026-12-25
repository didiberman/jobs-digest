"""Tunable settings ("levers"), shared by the worker and the dashboard.

Stored as config.json in the state bucket. Anything missing falls back to DEFAULTS;
every value is validated. There are no spend caps: runs spend until the Apify or
OpenRouter account balance runs out, and alert emails warn when a balance is low.

The defaults are a worked example (remote platform engineering in the UK and Germany).
Change the profile, keywords, countries and keyword rules from the dashboard for any other search.
"""
import datetime as dt
import json
import os
import re
from urllib.parse import urlsplit


def openrouter_headers(api_key=None):
    """Use one app identity for the worker and dashboard, including unauthenticated model discovery."""
    # Send only the configured origin. Never forward a request host, path, query or credentials.
    origin = 'http://localhost/job-digest'
    try:
        url = urlsplit(os.environ.get('DASHBOARD_URL', ''))
        if url.scheme in ('http', 'https') and url.hostname and url.username is None:
            origin = f'{url.scheme}://{url.netloc}'
    except ValueError:
        pass
    headers = {'HTTP-Referer': origin, 'X-OpenRouter-Title': 'job-digest',
               'X-OpenRouter-App-Visibility': 'hidden'}
    if api_key:
        headers['Authorization'] = f'Bearer {api_key}'
    return headers


# Example profile. Replace it from the dashboard; the saved version lives in the state bucket.
CANDIDATE = """Senior platform / DevOps engineer. Strongest in Kubernetes (managed clusters on AWS),
Terraform, GitOps (Argo CD or Flux) and platform security. Holds Kubernetes certifications.
Languages: fluent English, basic German.

Hard requirements for a role:
- Remote work preferred. Apply the office attendance limit in Settings.
- Must be workable from one of the searched countries.
- Job ad written in English.
- No fluency required in a language I don't speak. No security clearance."""

# Countries the Apify actor supports (OpenAPI input schema, build DOsa0BaxqYsf3pCuX).
COUNTRIES = {
    'US': 'United States', 'GB': 'United Kingdom', 'CA': 'Canada', 'AU': 'Australia', 'IN': 'India', 'DE': 'Germany',
    'FR': 'France', 'NL': 'Netherlands', 'ES': 'Spain', 'IT': 'Italy', 'IE': 'Ireland', 'NZ': 'New Zealand',
    'SG': 'Singapore', 'AE': 'United Arab Emirates', 'ZA': 'South Africa', 'BR': 'Brazil', 'MX': 'Mexico',
    'AT': 'Austria', 'CH': 'Switzerland', 'BE': 'Belgium', 'SE': 'Sweden', 'PL': 'Poland', 'PT': 'Portugal',
    'JP': 'Japan', 'PH': 'Philippines', 'MY': 'Malaysia', 'HK': 'Hong Kong', 'AR': 'Argentina', 'CO': 'Colombia',
    'SA': 'Saudi Arabia', 'DK': 'Denmark', 'NO': 'Norway', 'FI': 'Finland', 'CZ': 'Czech Republic', 'RO': 'Romania',
}
# Other ways ads name a country, used by the keyword pass.
COUNTRY_ALIASES = {
    'US': ['usa', 'u.s.', 'united states', 'america'], 'GB': ['uk', 'u.k.', 'britain', 'british', 'england', 'scotland', 'wales'],
    'DE': ['deutschland'], 'NL': ['holland', 'nederland'], 'CH': ['schweiz', 'suisse'], 'AT': ['österreich', 'osterreich'],
    'AE': ['uae', 'dubai', 'abu dhabi'], 'CZ': ['czechia'], 'ES': ['españa', 'espana'], 'IT': ['italia'],
}
# Per the actor: LinkedIn, Indeed and the remote boards everywhere, plus local boards.
_LOCAL = {'dice': ['US'], 'reed': ['GB'], 'seek': ['AU', 'NZ'], 'stepstone': ['DE', 'BE', 'ZA'],
          'xing': ['DE', 'AT', 'CH'], 'wttj': ['FR', 'BE', 'ES', 'DE', 'GB', 'NL', 'US']}
# Free feeds read directly by the worker, not through Apify.
DIRECT_BOARDS = {'arbeitnow'}
BOARDS = {c: ['indeed', 'linkedin'] + [b for b, cs in _LOCAL.items() if c in cs] + ['remote', 'arbeitnow'] for c in COUNTRIES}
BOARD_NAMES = {'indeed': 'Indeed', 'linkedin': 'LinkedIn', 'dice': 'Dice', 'reed': 'Reed', 'seek': 'SEEK',
               'stepstone': 'StepStone', 'xing': 'XING', 'wttj': 'Welcome to the Jungle',
               'remote': 'Remote boards (Himalayas, Remotive, Jobicy, Remote OK, WWR, Working Nomads)',
               'arbeitnow': 'Arbeitnow (employer career pages across Europe; free, no Apify cost)'}
# Options that used to be offered but the actor rejects; dropped silently from stored settings.
RETIRED_BOARDS = {'glassdoor'}
# Settings that no longer exist (dropped) or were renamed (moved).
RETIRED_KEYS = {'apify_run_cap_usd', 'apify_monthly_budget_usd', 'ai_run_budget_usd', 'ai_monthly_budget_usd', 'ai_max_jobs', 'max_email_jobs'}
RENAMED_KEYS = {'exclude_german_required': 'exclude_language_required'}
EFFORTS = ['none', 'low', 'medium', 'high']

DEFAULTS = {
    'digest_title': 'Remote platform jobs',
    'paused': False,
    'interval_days': 4,
    'countries': ['GB', 'DE'],
    'keywords': ['platform engineer', 'devops engineer', 'kubernetes', 'terraform'],
    'boards': {'DE': ['indeed', 'remote', 'arbeitnow'], 'GB': ['indeed', 'reed', 'remote', 'arbeitnow']},
    'max_jobs_per_board': 35,
    'remote_only_search': True,
    'apify_parallel_runs': 4,
    'only_with_salary': False,
    'exclude_title_words': ['junior', 'internship', 'werkstudent', 'working student', 'praktikum', 'graduate'],
    'posted_within_days': 14,
    'email_to': '',
    'require_english_ad': True,
    'require_fully_remote': True,
    'max_office_days_month': 3,
    'exclude_language_required': True,
    'exclude_clearance': True,
    'exclude_contract': False,
    # Keyword pass: free and instant, runs before the AI.
    'title_terms': ['platform', 'devops', 'dev ops', 'devsecops', 'sre', 'reliability', 'infrastructure', 'cloud',
                    'kubernetes', 'k8s', 'openshift', 'container'],
    'required_terms': ['kubernetes', 'k8s', 'eks', 'terraform', 'opentofu'],
    'skill_points': [
        {'terms': ['eks', 'elastic kubernetes service'], 'points': 5},
        {'terms': ['kubernetes', 'k8s'], 'points': 4},
        {'terms': ['terraform', 'opentofu'], 'points': 4},
        {'terms': ['terragrunt'], 'points': 3},
        {'terms': ['aws', 'amazon web services'], 'points': 3},
        {'terms': ['argocd', 'argo cd', 'flux', 'gitops'], 'points': 2},
        {'terms': ['security', 'cks', 'vault', 'kyverno'], 'points': 2},
    ],
    'keyword_min_score': 7,
    'prefilter_min_score': 4,
    'ai_enabled': True,
    'ai_model': 'mistralai/mistral-5-flash',
    'ai_reasoning_effort': 'low',
    'cv_model': 'openai/gpt-6.2-sol',  # writes tailored CVs and cover letters in the dashboard
    'ai_min_fit': 5,
    'alert_apify_remaining_usd': 1.00,
    'alert_openrouter_remaining_usd': 2.00,
    'candidate_profile': CANDIDATE,
}

# (type, min, max) for numbers.
NUMBERS = {
    'max_office_days_month': (int, 0, 3),
    'interval_days': (int, 1, 30),
    'max_jobs_per_board': (int, 5, 200),
    'apify_parallel_runs': (int, 1, 5),
    'posted_within_days': (int, 1, 30),
    'keyword_min_score': (int, 0, 100),
    'prefilter_min_score': (int, 0, 100),
    'ai_min_fit': (int, 0, 10),
    'alert_apify_remaining_usd': (float, 0.0, 1000.0),
    'alert_openrouter_remaining_usd': (float, 0.0, 1000.0),
}
BOOLS = ['paused', 'remote_only_search', 'only_with_salary', 'require_english_ad', 'require_fully_remote',
         'exclude_language_required', 'exclude_clearance', 'exclude_contract', 'ai_enabled']
TERM_LISTS = {'keywords': (1, 10, 60), 'exclude_title_words': (0, 30, 40), 'title_terms': (0, 40, 40), 'required_terms': (0, 40, 40)}


class ConfigError(ValueError):
    pass


def parse_skill_line(line):
    """'EKS, elastic kubernetes service = 5' -> {'terms': [...], 'points': 5}."""
    if '=' not in line:
        raise ConfigError(f'skill line needs "= points": {line[:40]}')
    terms, points = line.rsplit('=', 1)
    try:
        points = int(points.strip())
    except ValueError:
        raise ConfigError(f'points must be a whole number: {line[:40]}')
    return {'terms': [t.strip() for t in terms.split(',')], 'points': points}


def skill_lines(skills):
    return '\n'.join(f"{', '.join(s['terms'])} = {s['points']}" for s in skills)


def _migrate(raw):
    raw = {k: v for k, v in raw.items() if k not in RETIRED_KEYS}
    for old, new in RENAMED_KEYS.items():
        if old in raw:
            raw.setdefault(new, raw.pop(old))
    # boards_XX (one key per country) became one 'boards' map.
    legacy = {k[7:]: raw.pop(k) for k in list(raw) if k.startswith('boards_') and len(k) == 9}
    if legacy:
        raw['boards'] = dict(legacy, **(raw.get('boards') or {}))
    return raw


def _terms(cfg, name):
    lo, hi, length = TERM_LISTS[name]
    value = cfg[name]
    if not isinstance(value, list):
        raise ConfigError(f'{name} must be a list')
    value = list(dict.fromkeys(v.strip() for v in value if isinstance(v, str) and v.strip()))
    if name != 'keywords':
        value = [v.lower() for v in value]
    if not lo <= len(value) <= hi or any(len(v) > length for v in value):
        raise ConfigError(f'{name}: use {lo}-{hi} entries of up to {length} characters')
    return value


def validate(raw):
    """Return a complete, clean config from a partial dict, or raise ConfigError."""
    if not isinstance(raw, dict):
        raise ConfigError('config must be an object')
    raw = _migrate(dict(raw))
    unknown = set(raw) - set(DEFAULTS)
    if unknown:
        raise ConfigError(f'unknown settings: {", ".join(sorted(unknown))}')
    cfg = dict(DEFAULTS, **raw)
    for name, (kind, lo, hi) in NUMBERS.items():
        try:
            value = kind(cfg[name])
        except (TypeError, ValueError):
            raise ConfigError(f'{name} must be a number')
        if isinstance(cfg[name], bool) or not lo <= value <= hi:
            raise ConfigError(f'{name} must be between {lo} and {hi}')
        cfg[name] = round(value, 2) if kind is float else value
    for name in BOOLS:
        if not isinstance(cfg[name], bool):
            raise ConfigError(f'{name} must be true or false')
    countries = cfg['countries']
    if not isinstance(countries, list) or not countries or any(c not in COUNTRIES for c in countries):
        raise ConfigError('choose at least one supported country')
    cfg['countries'] = [c for c in COUNTRIES if c in countries]
    boards = cfg['boards']
    if not isinstance(boards, dict) or any(c not in COUNTRIES or not isinstance(b, list) for c, b in boards.items()):
        raise ConfigError('boards must map country codes to lists')
    clean_boards = {}
    for code in cfg['countries']:
        chosen = [b for b in boards.get(code, BOARDS[code][:2]) if b not in RETIRED_BOARDS]
        if any(b not in BOARDS[code] for b in chosen):
            raise ConfigError(f'unsupported board for {COUNTRIES[code]}')
        if not chosen:
            raise ConfigError(f'choose at least one board for {COUNTRIES[code]}')
        clean_boards[code] = [b for b in BOARDS[code] if b in chosen]
    # Keep choices for unselected countries so toggling a country back on restores them.
    for code, chosen in boards.items():
        if code not in clean_boards:
            clean_boards[code] = [b for b in BOARDS[code] if b in chosen]
    cfg['boards'] = clean_boards
    for name in TERM_LISTS:
        cfg[name] = _terms(cfg, name)
    skills = cfg['skill_points']
    if isinstance(skills, str):
        skills = [parse_skill_line(l) for l in skills.splitlines() if l.strip()]
    if not isinstance(skills, list) or len(skills) > 40:
        raise ConfigError('use up to 40 skill lines')
    clean_skills = []
    for s in skills:
        if not isinstance(s, dict) or not isinstance(s.get('terms'), list) or isinstance(s.get('points'), bool):
            raise ConfigError('each skill needs terms and points')
        terms = [t.strip().lower() for t in s['terms'] if isinstance(t, str) and t.strip()]
        try:
            points = int(s['points'])
        except (TypeError, ValueError):
            raise ConfigError('skill points must be whole numbers')
        if not terms or not 1 <= points <= 20:
            raise ConfigError('each skill needs at least one term and 1-20 points')
        clean_skills.append({'terms': terms, 'points': points})
    cfg['skill_points'] = clean_skills
    email = str(cfg['email_to'] or '').strip()
    if email and not re.fullmatch(r'[^@\s,;]+@[^@\s,;]+\.[A-Za-z]{2,}', email):
        raise ConfigError('email_to is not a valid address')
    cfg['email_to'] = email
    title = str(cfg['digest_title'] or '').strip()
    if not 1 <= len(title) <= 60:
        raise ConfigError('digest title must be 1-60 characters')
    cfg['digest_title'] = title
    for name in ('ai_model', 'cv_model'):
        cfg[name] = str(cfg[name]).strip()
        if not re.fullmatch(r'~?[a-z0-9._-]+/[A-Za-z0-9._:-]+', cfg[name]):
            raise ConfigError(f'{name} must look like provider/model')
    if cfg['ai_reasoning_effort'] not in EFFORTS:
        raise ConfigError(f'ai_reasoning_effort must be one of {", ".join(EFFORTS)}')
    profile = str(cfg['candidate_profile']).strip()
    if not 50 <= len(profile) <= 6000:
        raise ConfigError('candidate profile must be 50-6000 characters')
    cfg['candidate_profile'] = profile
    if cfg['prefilter_min_score'] > cfg['keyword_min_score']:
        raise ConfigError('AI prefilter score cannot be above the keyword-only score')
    return cfg


def load(bucket):
    """Return (config, generation, error). Invalid stored config falls back to defaults."""
    blob = bucket.blob('config.json')
    try:
        blob.reload()
    except Exception as exc:
        if type(exc).__name__ == 'NotFound':
            return validate({}), 0, None
        raise
    try:
        return validate(json.loads(blob.download_as_text(if_generation_match=blob.generation))), blob.generation, None
    except (ConfigError, json.JSONDecodeError) as exc:
        return validate({}), blob.generation, f'Stored settings were invalid ({exc}); defaults were used.'


def save(bucket, cfg, generation):
    clean = validate(cfg)
    bucket.blob('config.json').upload_from_string(
        json.dumps(clean, indent=2), content_type='application/json', if_generation_match=generation)
    return clean

# Used by both the email and dashboard, including digests saved before this release.
TIERS = {'strong': 'Excellent matches', 'good': 'Good matches',
         'verify': 'Needs verification', 'unchecked': 'Unreviewed'}


def tier(job):
    v = job.get('ai')
    if not v:
        return 'unchecked'
    if (v.get('country_ok') != 'yes' or v.get('fully_remote') not in ('yes', 'limited')
            or v.get('clearance') != 'not_mentioned' or v.get('other_language') == 'required'):
        return 'verify'
    return 'strong' if v['fit_score'] >= 8 else 'good'


def active_lock(lock):
    return bool(lock and lock.get('expires_at', 0) > dt.datetime.now(dt.timezone.utc).timestamp())


def schedule_base(state):
    return state.get('last_sent') or (state.get('last_attempt') if 'status' not in state else None)


def safe_url(url):
    try:
        parts = urlsplit(url or '')
        if parts.scheme in ('http', 'https') and parts.hostname and not parts.username:
            return url
    except (ValueError, AttributeError):
        pass
    return ''
