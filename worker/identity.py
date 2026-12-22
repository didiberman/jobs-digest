"""Cross-board vacancy matching. Store hashes, never raw descriptions or tracked URLs."""
import hashlib
import json
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit

LEGAL_FORMS = set('gmbh mbh ag se kg co ltd limited plc llc inc incorporated corp corporation bv nv sa sas sarl srl spa ab as oy aps pty'.split())


def clean(s):
    return ' '.join(unicodedata.normalize('NFKC', s or '').lower().split())


def company_name(s):
    words = re.findall(r'[a-z0-9]+', clean(s))
    while len(words) > 1 and words[-1] in LEGAL_FORMS:
        words.pop()
    return ''.join(words)


def norm(s):
    return re.sub(r'[^a-z0-9]+', '', clean(s))


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def legacy_keys(job):
    title = norm(job['title'])
    for company in {norm(job['company']), company_name(job['company'])}:
        yield digest(f'{company}|{title}')
        for country in job['countries']:
            yield digest(f'{company}|{title}|{country}')


def canonical(url):
    try:
        parts = urlsplit(url or '')
        if parts.scheme not in ('http', 'https') or not parts.hostname:
            return ''
        query = sorted((k, v) for k, v in parse_qsl(parts.query)
                       if not k.lower().startswith('utm_') and k.lower() not in
                       {'source', 'ref', 'refid', 'trackingid', 'trk', 'gclid', 'fbclid', 'gh_src'})
        path = parts.path.rstrip('/')
        if not query and path.lower() in ('', '/careers', '/jobs', '/apply'):
            return ''
        return parts.hostname.removeprefix('www.') + path + '?' + urlencode(query)
    except ValueError:
        return ''


def signature(job):
    company = company_name(job['company'])
    req = str(job.get('req_id') or '').strip().lower()
    link = canonical(job.get('apply_url')) or canonical(job.get('url'))
    words = re.findall(r'\w+', clean(job.get('description')))[:1800]
    # Bottom-k sketch of word shingles, stable when a board adds a header/footer.
    sample = sorted({digest(' '.join(words[i:i+4]))[:12] for i in range(len(words)-3)})[:48]
    return {'group': digest(company + '|' + norm(job['title'])),
            'req': digest(company + '|' + req) if req else '',
            'link': digest(link) if link else '', 'sample': sample}


def key(job):
    sig = job.get('_sig') or signature(job)
    return sig['req'] or sig['link'] or digest(sig['group'] + ''.join(sig['sample']))


def matches(a, b):
    if a['req'] and b['req']:
        return a['req'] == b['req']
    if a['link'] and a['link'] == b['link']:
        return True
    if a['group'] != b['group']:
        return False
    n = max(len(a['sample']), len(b['sample']))
    return n >= 12 and len(set(a['sample']).intersection(b['sample'])) >= 0.8 * n


def remembered(job, cache):
    if any(k in cache for k in legacy_keys(job)):
        return True
    return key(job) in cache or any(isinstance(v, dict) and matches(job['_sig'], v) for v in cache.values())


def sorted_keys(inbox, countries):
    """Company/title fingerprints of the jobs saved, applied to or passed in the dashboard inbox."""
    return {k for r in inbox.get('records', {}).values() if r['folder'] != 'inbox'
            for k in legacy_keys(dict(r['job'], countries=countries))}


def retain(cache, cutoff, always=frozenset()):
    """Drop entries older than cutoff, except those whose company and title are in always."""
    return {k: v for k, v in cache.items() if (v['at'] if isinstance(v, dict) else v) >= cutoff
            or (v['group'] if isinstance(v, dict) else k) in always}


def policy(cfg):
    fields = ['candidate_profile', 'countries', 'require_fully_remote', 'max_office_days_month',
              'require_english_ad', 'exclude_language_required', 'exclude_clearance', 'exclude_contract',
              'ai_min_fit', 'ai_model', 'ai_reasoning_effort', 'title_terms', 'required_terms', 'skill_points',
              'keyword_min_score', 'prefilter_min_score']
    return digest('review-v2:' + json.dumps({k: cfg[k] for k in fields}, sort_keys=True))
