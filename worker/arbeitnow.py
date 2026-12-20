"""Arbeitnow's free job feed (arbeitnow.com/api/job-board-api).

Arbeitnow collects jobs from company career pages across Europe (with UK, Swiss and other country sites)
and publishes them as one feed, newest first, updated hourly. It has no search, so the worker reads the
recent part of the feed once per run and the keyword pass picks out the relevant ads. Free for personal use;
Arbeitnow asks for a link back (see the README).
"""
import datetime as dt
import html
import logging
import re
import time

import requests

LOG = logging.getLogger('digest.arbeitnow')
URL = 'https://www.arbeitnow.com/api/job-board-api'
MAX_PAGES = 40  # up to 300 ads per page; a week of the feed is about 12-15 pages


def text(fragment):
    """HTML fragment to plain text, keeping line breaks between blocks."""
    fragment = re.sub(r'(?i)<\s*(br|/p|/li|/h\d|/div)\s*/?>', '\n', fragment or '')
    fragment = re.sub(r'(?i)<\s*li[^>]*>', '- ', fragment)
    plain = html.unescape(re.sub(r'<[^>]+>', ' ', fragment))
    return re.sub(r'[ \t\r\f\v]+', ' ', re.sub(r'\n\s*\n+', '\n', plain)).strip()


def item(job):
    """One feed entry in the Apify item shape."""
    posted = dt.datetime.fromtimestamp(job['created_at'], dt.timezone.utc).isoformat() if job.get('created_at') else ''
    return {
        'title': job.get('title') or '',
        'company': job.get('company_name') or '',
        'location': job.get('location') or '',
        # The feed only says remote or not; "not remote" may still be hybrid, so it is left for the checks below.
        'workplace': 'Remote' if job.get('remote') else None,
        'jobType': ', '.join(job.get('job_types') or []),
        'salary': None,
        'postedAt': posted,
        'description': text(job.get('description')),
        'url': job.get('url') or '',
        'board': 'arbeitnow',
        'alsoOn': [],
    }


def fetch(days, session=None, pause=1.5):
    """Ads posted in the last `days` days, and a note if the feed stopped early (else None).
    The feed is only roughly newest-first, so it reads until a whole page is older than the window."""
    http = session or requests
    cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).timestamp()
    out = []
    for page in range(1, MAX_PAGES + 1):
        if page > 1:
            time.sleep(pause)  # the free API rate-limits quick paging
        try:
            data = _get(http, page)
        except requests.RequestException as exc:
            if not out:
                raise
            return out, f'Arbeitnow stopped at page {page} ({type(exc).__name__}); used the {len(out)} ads read before that.'
        jobs = data.get('data') or []
        out += [item(j) for j in jobs if (j.get('created_at') or 0) >= cutoff]
        if not jobs or not (data.get('links') or {}).get('next') or max(j.get('created_at') or 0 for j in jobs) < cutoff:
            return out, None
    return out, None


def _get(http, page, retries=3):
    for attempt in range(retries + 1):
        response = http.get(URL, params={'page': page}, timeout=60, headers={'User-Agent': 'jobs-digest'})
        if response.status_code == 429 and attempt < retries:
            time.sleep(15 * (attempt + 1))
            continue
        response.raise_for_status()
        return response.json()
