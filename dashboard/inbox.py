"""One private inbox for all devices signed into this personal dashboard."""
import hashlib
import json
from urllib.parse import parse_qsl, urlsplit

from google.api_core.exceptions import NotFound, PreconditionFailed

import config

FILE = 'inbox.json'
FOLDERS = ('inbox', 'saved', 'applied', 'passed')


class Conflict(Exception):
    """The ad or its status changed while the page was open."""


def job_id(job):
    # Keep vacancy query parameters and fragments. Strip cross-board tracking.
    link = urlsplit(config.safe_url(job.get('url')))
    query = sorted((k, v) for k, v in parse_qsl(link.query, keep_blank_values=True)
                   if not k.lower().startswith('utm_') and k.lower() not in ('gclid', 'fbclid', 'gh_src', 'trk'))
    value = [link.hostname, link.path.rstrip('/'), query, link.fragment]
    if not link.hostname or (not query and not link.fragment and value[1] in ('', '/jobs', '/careers')):
        value.extend([job.get('company'), job.get('title'), job.get('date')])
    return hashlib.sha256(json.dumps(value).encode()).hexdigest()


def snapshot(job):
    # Only keep fields displayed by the dashboard. Never accept job content from a client.
    item = {k: job.get(k) for k in ('title', 'company', 'location', 'board', 'date', 'salary',
                                    'workplace', 'flags', 'reasons', 'job_type')}
    item['url'] = config.safe_url(job.get('url'))
    item['ai'] = {k: v for k, v in (job.get('ai') or {}).items() if k != 'fit_score'}
    return item


def listed(digest):
    """The latest digest's jobs, then unsorted ones from earlier digests that the worker carried over."""
    return digest.get('jobs', []) + digest.get('earlier', [])


def full_ad(text):
    """The ad text, or '' if a board only gave a teaser (Reed sometimes sends 150 characters and "...")."""
    text = (text or '').strip()
    return '' if len(text) < 400 or (len(text) < 1000 and text.endswith(('...', '…'))) else text


def find(bucket, key):
    """The job with this id, with the full ad text ('' if it was found before ads were kept)."""
    try:
        digest = json.loads(bucket.blob('digest.json').download_as_text())
    except NotFound:
        digest = {}
    job = next((j for j in listed(digest) if job_id(j) == key), None)
    if job:
        return dict(snapshot(job), ad=full_ad(job.get('description')))
    try:
        record = json.loads(bucket.blob(FILE).download_as_text()).get('records', {}).get(key)
    except NotFound:
        record = None
    return dict(record['job'], ad=record.get('ad') or '') if record else None


def present(job):
    ai = job['ai']
    evidence = ai.get('evidence') or {}
    fields = []
    for key, label in [('remote', 'Remote work'), ('country', 'Location'), ('language', 'Language'),
                       ('clearance', 'Clearance'), ('salary', 'Pay')]:
        quote = evidence.get(key, '')
        if not quote and key not in ('remote', 'country'):
            continue
        board = quote.lower().startswith(('workplace (from job board)', 'location:', 'salary (from job board)',
                                          'job type (from job board)', 'title:'))
        metadata = {'country': 'location', 'remote': 'workplace', 'salary': 'salary'}
        if key in metadata and quote and quote.casefold() == (job.get(metadata[key]) or '').casefold():
            board = True
        fields.append(dict(label=label, quote=quote, board=board))
    remote = ai.get('fully_remote')
    if remote == 'limited' and ai.get('office_days_month', -1) > 0:
        days = ai['office_days_month']
        arrangement = f"Up to {days} office day{'s' if days != 1 else ''} per month"
    elif remote == 'yes' and fields[0]['quote'] and not fields[0]['board']:
        arrangement = 'Remote'
    elif (job.get('workplace') or '').lower() == 'remote':
        arrangement = 'Remote per board' if remote == 'yes' or not ai else 'Check attendance'
    else:
        arrangement = 'Check attendance'
    verify = (remote not in ('yes', 'limited') or ai.get('country_ok') != 'yes'
              or any(f['board'] or not f['quote'] for f in fields[:2])
              or ai.get('clearance') in ('required', 'obtainable') or ai.get('other_language') == 'required')
    return dict(job, evidence=fields, arrangement=arrangement, verify=verify)


def entries(digest, state):
    current = {job_id(j): snapshot(j) for j in digest.get('jobs', [])}
    latest = set(current)
    for job in digest.get('earlier', []):
        current.setdefault(job_id(job), snapshot(job))
    records = state.get('records', {})
    with_ad = {job_id(j) for j in listed(digest) if full_ad(j.get('description'))} | {k for k, r in records.items() if r.get('ad')}
    for key, record in records.items():
        current.setdefault(key, record['job'])
    return [dict(present(job), id=key, latest=key in latest, folder=records.get(key, {}).get('folder', 'inbox'), has_ad=key in with_ad)
            for key, job in current.items()]


def update(bucket, form):
    """Compare the previous folder and GCS generation so concurrent tabs cannot lose decisions."""
    key, target = form.get('id', ''), form.get('folder')
    if target not in FOLDERS and target != 'position':
        raise ValueError('Invalid folder')
    for _ in range(3):
        blob = bucket.blob(FILE)
        try:
            try:
                blob.reload()
                generation = blob.generation
                state = json.loads(blob.download_as_text(if_generation_match=generation))
            except NotFound:
                state, generation = {}, 0
            records = state.setdefault('records', {})
            previous = records.get(key, {})
            if previous.get('folder', 'inbox') != form.get('previous'):
                raise Conflict
            job = previous.get('job')
            if not job:
                digest = json.loads(bucket.blob('digest.json').download_as_text())
                job = next((snapshot(j) for j in listed(digest) if job_id(j) == key), None)
            if not job:
                raise Conflict
            if target == 'position':
                state['position'] = key
            else:
                records[key] = {'folder': target, 'job': job}
                if target in ('saved', 'applied'):
                    # The ad text goes when the next digest arrives, so keep it for jobs that may need a CV.
                    ad = previous.get('ad') or (find(bucket, key) or {}).get('ad')
                    if ad:
                        records[key]['ad'] = ad
                state['position'] = ''
            blob.upload_from_string(json.dumps(state, ensure_ascii=False), content_type='application/json',
                                    if_generation_match=generation)
            return
        except PreconditionFailed:
            continue
    raise Conflict
