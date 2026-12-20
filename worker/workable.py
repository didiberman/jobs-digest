"""Workable's public job search (jobs.workable.com): jobs posted directly by employers, across all companies.

Free and keyless. Results are turned into the same shape as the Apify scraper's items, so they go through
the same keyword pass, AI review and de-duplication.
"""
import html
import logging
import re

import requests

import config

LOG = logging.getLogger('digest.workable')
URL = 'https://jobs.workable.com/api/v1/jobs'
PAGE = 20  # fixed by the API
WORKPLACE = {'remote': 'Remote', 'hybrid': 'Hybrid', 'on_site': 'On-site'}


def text(fragment):
    """HTML fragment to plain text, keeping line breaks between blocks."""
    fragment = re.sub(r'(?i)<\s*(br|/p|/li|/h\d|/div)\s*/?>', '\n', fragment or '')
    fragment = re.sub(r'(?i)<\s*li[^>]*>', '- ', fragment)
    plain = html.unescape(re.sub(r'<[^>]+>', ' ', fragment))
    return re.sub(r'[ \t\r\f\v]+', ' ', re.sub(r'\n\s*\n+', '\n', plain)).strip()


def item(job):
    """One Workable result in the Apify item shape."""
    loc = job.get('location') or {}
    place = ', '.join(x for x in (loc.get('city'), loc.get('subregion'), loc.get('countryName')) if x)
    parts = [job.get('description'), job.get('requirementsSection'), job.get('benefitsSection')]
    return {
        'title': job.get('title') or '',
        'company': (job.get('company') or {}).get('title') or '',
        'location': place or ', '.join(l for l in job.get('locations') or [] if l != 'TELECOMMUTE'),
        'workplace': WORKPLACE.get(job.get('workplace') or ''),
        'jobType': job.get('employmentType') or '',
        'salary': None,
        'postedAt': job.get('created') or '',
        'description': '\n\n'.join(text(p) for p in parts if p),
        'url': job.get('url') or '',
        'board': 'workable',
        'alsoOn': [],
        'language': job.get('language') or '',
    }


def search(keyword, country, cfg, session=None):
    """All matching jobs for one keyword in one country, up to max_jobs_per_board."""
    http = session or requests
    params = {'query': keyword, 'location': config.COUNTRIES[country], 'day_range': cfg['posted_within_days']}
    if cfg['remote_only_search']:
        params['workplace'] = 'remote'
    out, token = [], None
    while len(out) < cfg['max_jobs_per_board']:
        response = http.get(URL, params=dict(params, **({'pageToken': token} if token else {})), timeout=30,
                            headers={'User-Agent': 'jobs-digest'})
        response.raise_for_status()
        data = response.json()
        out += [item(j) for j in data.get('jobs') or []]
        token = data.get('nextPageToken')
        if not token or not data.get('jobs'):
            break
    return out[:cfg['max_jobs_per_board']]
