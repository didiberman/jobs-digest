"""CV & applications: stores the CV and example letter, and one tailored CV and letter per job.

Everything lives under applications/ in the private state bucket. Uploaded files are read and thrown away; only
their text is kept. Each application keeps its own copy of the CV facts, so its proof still holds after a new upload.
"""
import datetime as dt
import json
import re
import secrets

from flask import Blueprint, Response, abort, request
from google.api_core.exceptions import NotFound, PreconditionFailed

import config
import cv_pdf
import cv_tailor
import cv_text
import inbox

CV, LETTER, INDEX = 'applications/cv.json', 'applications/letter.json', 'applications/index.json'
ID = re.compile(r'[0-9a-f]{16}')
KEEP = 200


class Changed(Exception):
    """Someone else saved the same application first."""


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')


def load(bucket, name):
    """(data, generation); ({}, 0) if it does not exist."""
    blob = bucket.blob(name)
    try:
        blob.reload()
        return json.loads(blob.download_as_text(if_generation_match=blob.generation)), blob.generation
    except NotFound:
        return {}, 0


def save(bucket, name, data, generation):
    try:
        bucket.blob(name).upload_from_string(json.dumps(data, ensure_ascii=False), content_type='application/json',
                                             if_generation_match=generation)
    except PreconditionFailed:
        raise Changed


def remove(bucket, name):
    try:
        bucket.blob(name).delete()
    except NotFound:
        pass


def index(bucket, change):
    """Apply change(items) to the list of applications."""
    for _ in range(4):
        data, generation = load(bucket, INDEX)
        items = change(data.get('items', []))[:KEEP]
        try:
            return save(bucket, INDEX, {'items': items}, generation)
        except Changed:
            continue
    raise Changed


def path(key):
    if not ID.fullmatch(key):
        abort(404)
    return f'applications/{key}.json'


def view(record):
    """What the page needs to show an application and its proof."""
    profile, draft = record['profile'], record.get('draft')
    out = {k: record.get(k) for k in ('id', 'at', 'job', 'status', 'cost', 'model')}
    out['job'] = {k: record['job'].get(k) for k in ('title', 'company', 'url')}
    if not draft:
        return out
    known = cv_tailor.facts(profile)
    if record.get('letter'):
        known.update(cv_tailor.letter_facts(record['letter']))
    used = {s for r in draft['cv']['roles'] for l in r['lines'] for s in l['sources']} | {s for l in draft['cv']['projects'] for s in l['sources']}
    out.update(draft=draft, facts=known, name=cv_pdf.person(profile), greeting=cv_pdf.greeting(record['job'], draft['letter']),
               headline=profile['headline'], sections=profile['sections'],
               roles=[{k: r[k] for k in ('id', 'title', 'company', 'dates')} for r in profile['roles']],
               unused={**{r['id']: [b['id'] for b in r['bullets'] if b['id'] not in used] for r in profile['roles']},
                       'projects': [p['id'] for p in profile['projects'] if p['id'] not in used]},
               fixed=fixed(profile))
    return out


def fixed(profile):
    """Sections copied word for word, in the CV's own order."""
    names = {s['kind']: s['heading'] for s in reversed(profile['sections'])}
    order = [s['heading'] for s in profile['sections']]
    parts = [{'heading': names.get(n, n.title()), 'lines': profile[n]} for n in ('certifications', 'education', 'languages')] + profile['other']
    parts.sort(key=lambda o: order.index(o['heading']) if o['heading'] in order else len(order))
    return [{'heading': o['heading'], 'ids': [f['id'] for f in o['lines']]} for o in parts if o['lines']]


def edit_line(record, form):
    """One change by the user. Their own wording is kept as is and marked as theirs, not as checked."""
    draft, action, key = record['draft'], form.get('action'), form.get('line', '')
    cv, known = draft['cv'], cv_tailor.facts(record['profile'])
    if action in ('hide', 'show'):
        if not re.fullmatch(r'[celo]\d+', key) or key not in known:
            abort(400)
        hidden = [h for h in cv.get('hidden', []) if h != key]
        cv['hidden'] = hidden + [key] if action == 'hide' else hidden
        return
    if action == 'add':
        rows = next((r['lines'] for r in cv['roles'] if key.startswith(r['id'] + 'b')), cv['projects'] if re.fullmatch(r'p\d+', key) else None)
        if rows is None or key not in known:
            abort(400)
        rows.append({'id': f'k{key}', 'text': known[key], 'sources': [key], 'covers': [], 'state': 'original'})
        return
    groups = [cv['summary'], cv['projects'], *[r['lines'] for r in cv['roles']], *draft['letter']['paragraphs']]
    rows, line = next(((g, l) for g in groups for l in g if l['id'] == key), (None, None))
    if line is None:
        abort(400)
    if action == 'remove':
        rows.remove(line)
    elif action == 'original':
        own = [s for s in line['sources'] if s in known and not re.fullmatch(r'r\d+', s)]
        if not own or any(rows is p for p in draft['letter']['paragraphs']):
            abort(400)
        line.update(text=' '.join(known[s] for s in own), state='original')
    elif action == 'edit':
        text = ' '.join(form.get('text', '').split())
        if not 1 <= len(text) <= 1200:
            abort(400)
        if text != line['text']:
            line.update(text=text, state='edited')
    else:
        abort(400)
    draft['letter']['paragraphs'] = [p for p in draft['letter']['paragraphs'] if p]


def create(bucket_of, login_required, api_key):
    """bucket_of and api_key are called per request."""
    bp = Blueprint('applications', __name__)

    def reply(fn):
        """Run a step and turn known problems into a message for the page."""
        try:
            return fn()
        except (cv_tailor.TailorError, cv_text.Unreadable) as exc:
            return {'error': str(exc)}, 422
        except Changed:
            return {'error': 'This changed in another tab. Reload and try again.'}, 409

    def key():
        value = api_key()
        if not value:
            raise cv_tailor.TailorError('The OpenRouter key is not connected to the dashboard yet.')
        return value

    def record(app_id, *status):
        data, generation = load(bucket_of(), path(app_id))
        if not data:
            abort(404)
        if status and data['status'] not in status:
            raise Changed
        return data, generation

    def put(data, generation):
        save(bucket_of(), path(data['id']), data, generation)

    def mark(data):
        def change(items):
            row = {'id': data['id'], 'at': data['at'], 'status': data['status'], 'title': data['job']['title'], 'company': data['job']['company'],
                   'job': data.get('inbox', '')}
            return [row] + [i for i in items if i['id'] != data['id']] if not any(i['id'] == data['id'] for i in items) else [
                row if i['id'] == data['id'] else i for i in items]
        index(bucket_of(), change)

    def upload():
        """(filename, text, links) from the posted file or pasted text."""
        f = request.files.get('file')
        if f and f.filename:
            text, links = cv_text.extract(f.filename, f.read(cv_text.MAX_BYTES + 1))
            return f.filename[:120], text, links
        text = request.form.get('text', '')
        return 'Pasted text', cv_text.tidy(text), cv_text.web_links(re.findall(r'https?://[^\s<>()|,;]+', text))

    @bp.get('/data')
    @login_required
    def data():
        cv, letter = load(bucket_of(), CV)[0], load(bucket_of(), LETTER)[0]
        profile = cv.get('profile')
        return {'cv': profile and {'file': cv['file'], 'at': cv['at'], 'name': cv_pdf.person(profile), 'facts': len(cv_tailor.facts(profile)),
                                   'roles': [', '.join(x for x in (r['title'], r['company']) if x) for r in profile['roles']],
                                   'missed': profile['missed'], 'text': cv['text']},
                'letter': letter.get('text') and {'file': letter['file'], 'at': letter['at'], 'text': letter['text']},
                'items': load(bucket_of(), INDEX)[0].get('items', [])}

    @bp.post('/cv')
    @login_required
    def put_cv():
        def run():
            name, text, links = upload()
            old, generation = load(bucket_of(), CV)
            if not links and old.get('profile') and request.form.get('text'):  # editing the text keeps the links from the file
                links = old['profile']['contact']['links']
            profile = cv_tailor.read_cv(cv_tailor.Model(key(), cv_tailor.READER), text, links)
            save(bucket_of(), CV, {'file': name, 'at': now(), 'text': text, 'profile': profile}, generation)
            return {'ok': True}
        return reply(run)

    @bp.post('/letter')
    @login_required
    def put_letter():
        def run():
            name, text, _ = upload()
            save(bucket_of(), LETTER, {'file': name, 'at': now(), 'text': text}, load(bucket_of(), LETTER)[1])
            return {'ok': True}
        return reply(run)

    @bp.post('/forget')
    @login_required
    def forget():
        """Delete the CV, the example letter, or everything in this section."""
        what = request.form.get('what')
        if what == 'all':
            for item in load(bucket_of(), INDEX)[0].get('items', []):
                remove(bucket_of(), path(item['id']))
        names = {'cv': [CV], 'letter': [LETTER], 'all': [CV, LETTER, INDEX]}.get(what)
        if not names:
            abort(400)
        for name in names:
            remove(bucket_of(), name)
        return {'ok': True}

    @bp.post('/new')
    @login_required
    def new():
        def run():
            cv = load(bucket_of(), CV)[0]
            if not cv:
                raise cv_tailor.TailorError('Upload your CV first.')
            job = {k: ' '.join(request.form.get(k, '').split())[:200] for k in ('title', 'company')}
            job.update(ad=request.form.get('ad', '').replace('\r\n', '\n').strip(), url='')
            if request.form.get('job'):
                found = inbox.find(bucket_of(), request.form['job'])
                if not found:
                    raise cv_tailor.TailorError('That job is no longer in the inbox. Reload the page.')
                job = {'title': found['title'] or '', 'company': found['company'] or '', 'url': found['url'], 'ad': job['ad'] or found['ad']}
            if len(job['ad']) < 200:
                raise cv_tailor.TailorError('Paste the full job ad, so there is something to tailor to.')
            if not job['title']:
                raise cv_tailor.TailorError('Add the job title.')
            job['ad'] = job['ad'][:cv_tailor.AD_CHARS]
            data = {'id': secrets.token_hex(8), 'at': now(), 'status': 'new', 'inbox': request.form.get('job', ''), 'job': job, 'cost': 0.0, 'profile': cv['profile'],
                    'letter': load(bucket_of(), LETTER)[0].get('text', '')}
            put(data, 0)
            mark(data)
            return {'id': data['id']}
        return reply(run)

    # Writing and checking are separate requests, so each stays well under the proxy's time limit.
    @bp.post('/<app_id>/write')
    @login_required
    def write(app_id):
        def run():
            data, generation = record(app_id, 'new', 'written')
            cfg, _, _ = config.load(bucket_of())
            model = cv_tailor.Model(key(), cfg['cv_model'])
            data.update(draft=cv_tailor.write(model, data['profile'], data['job'], data['letter']), status='written', model=model.name)
            data['cost'] = round(data['cost'] + model.spent, 4)
            put(data, generation)
            return {'ok': True}
        return reply(run)

    @bp.post('/<app_id>/check')
    @login_required
    def check(app_id):
        def run():
            data, generation = record(app_id, 'written')
            checker, writer = cv_tailor.Model(key(), cv_tailor.CHECKER), cv_tailor.Model(key(), data['model'])
            cv_tailor.check(checker, writer, data['draft'], data['profile'], data['job'], data['letter'])
            data['status'] = 'ready'
            data['cost'] = round(data['cost'] + checker.spent + writer.spent, 4)
            put(data, generation)
            mark(data)
            return view(data)
        return reply(run)

    @bp.get('/<app_id>')
    @login_required
    def show(app_id):
        return view(record(app_id)[0])

    @bp.post('/<app_id>/line')
    @login_required
    def line(app_id):
        def run():
            data, generation = record(app_id, 'ready')
            edit_line(data, request.form)
            put(data, generation)
            return view(data)
        return reply(run)

    @bp.post('/<app_id>/delete')
    @login_required
    def delete(app_id):
        remove(bucket_of(), path(app_id))
        index(bucket_of(), lambda items: [i for i in items if i['id'] != app_id])
        return {'ok': True}

    @bp.get('/<app_id>/<which>.pdf')
    @login_required
    def pdf(app_id, which):
        if which not in ('cv', 'letter', 'both'):
            abort(404)
        data, _ = load(bucket_of(), path(app_id))
        if not data or data['status'] != 'ready':  # nothing unchecked ever becomes a PDF
            abort(404)
        resp = Response(cv_pdf.build(which, data), mimetype='application/pdf')
        resp.headers.set('Content-Disposition', 'attachment' if 'download' in request.args else 'inline', filename=cv_pdf.filename(which, data))
        return resp

    return bp
