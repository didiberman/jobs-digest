"""Password-protected settings dashboard for the job digest.

Optionally behind Cloudflare Access (e.g. Google login): when ACCESS_TEAM_DOMAIN and ACCESS_AUD are set, every
request must carry a valid Access token for an allowed email, so the Cloud Run URL can't be used to skip it.
"""
import base64
import datetime as dt
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
from functools import wraps
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import google.auth
import jwt
import requests
from flask import Flask, abort, flash, g, redirect, render_template, request, session
from google.api_core.exceptions import NotFound, PreconditionFailed
from google.auth.transport.requests import AuthorizedSession
from google.cloud import storage

import applications
import config
import inbox

LOG = logging.getLogger('dashboard')
TZ = ZoneInfo(os.environ.get('SCHEDULE_TIMEZONE', 'Europe/Berlin'))
PROJECT = os.environ.get('GCP_PROJECT', '')
REGION = os.environ.get('GCP_REGION', 'europe-west3')
JOB = os.environ.get('JOB_NAME', 'jobs-digest')
APP = '/app'  # the dashboard; '/' is a public entry page when Cloudflare Access guards APP
PREVIEW = '/static/didi-v1.png'
PUBLIC = {'/', '/healthz', PREVIEW}
ACCESS_TEAM = os.environ.get('ACCESS_TEAM_DOMAIN', '').strip().removeprefix('https://').strip('/')
ACCESS_AUD = os.environ.get('ACCESS_AUD', '').strip()
ACCESS_EMAILS = {e.lower() for e in re.split(r'[\s,;]+', os.environ.get('ACCESS_EMAILS', '')) if e}


def read_secret(path):
    try:
        return open(path).read().strip()
    except OSError:
        return ''


if bool(ACCESS_TEAM) != bool(ACCESS_AUD) or (ACCESS_EMAILS and not ACCESS_AUD):
    raise RuntimeError('Incomplete Cloudflare Access configuration')
app = Flask(__name__)
app.template_filter('safe_url')(config.safe_url)
app.secret_key = read_secret('/secrets/dashboard-session/value') or secrets.token_urlsafe(32)
app.config['MAX_CONTENT_LENGTH'] = 6_000_000
app.config.update(SESSION_COOKIE_NAME='__Host-jobs', SESSION_COOKIE_SECURE=True, SESSION_COOKIE_HTTPONLY=True,
                  SESSION_COOKIE_SAMESITE='Strict', PERMANENT_SESSION_LIFETIME=dt.timedelta(hours=12))


@app.template_filter('flag')
def flag(code):
    """Country code to flag emoji (GB -> the UK flag)."""
    code = str(code or '').upper()
    return ''.join(chr(0x1F1E6 + ord(c) - 65) for c in code) if len(code) == 2 and code.isalpha() else code


_bucket = None
_failures = {}
_lock = threading.Lock()
_models = {'at': 0, 'items': {}}
def bucket():
    global _bucket
    if _bucket is None:
        _bucket = storage.Client().bucket(os.environ['STATE_BUCKET'])
    return _bucket


def read_json(name):
    try:
        return json.loads(bucket().blob(name).download_as_text())
    except NotFound:
        return {}


def check_password(candidate):
    stored = read_secret('/secrets/dashboard-password/value')
    try:
        _, n, r, p, salt, digest = stored.split('$')
        got = hashlib.scrypt(candidate.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(got, base64.b64decode(digest))
    except (ValueError, TypeError):
        LOG.error('Dashboard password hash missing or malformed')
        return False


def client_ip():
    return (request.headers.get('CF-Connecting-IP') or request.headers.get('X-Forwarded-For', '').split(',')[0]
            or request.remote_addr or '?').strip()


def too_many_failures(ip):
    now = time.time()
    with _lock:
        for k in [k for k, (_, t) in _failures.items() if now - t > 900]:
            del _failures[k]
        count, _ = _failures.get(ip, (0, now))
        total = sum(c for c, _ in _failures.values())
    return count >= 5 or total >= 30


def note_failure(ip):
    with _lock:
        count, first = _failures.get(ip, (0, time.time()))
        _failures[ip] = (count + 1, first)


def access_on():
    return bool(ACCESS_TEAM and ACCESS_AUD)


def login_required(view):
    """With Cloudflare Access on, the Google login (checked in cloudflare_access) is the only login.
    Without it, the dashboard password is."""
    @wraps(view)
    def wrapper(*args, **kwargs):
        if access_on() and not session.get('auth'):
            session.permanent = True
            session['auth'] = True
            session['csrf'] = secrets.token_urlsafe(24)
        if not session.get('auth'):
            return redirect(APP + '/login')
        return view(*args, **kwargs)
    return wrapper


_jwks = None


def access_email(token):
    """The email in a valid Cloudflare Access token if it is allowed, else None."""
    global _jwks
    if _jwks is None:
        _jwks = jwt.PyJWKClient(f'https://{ACCESS_TEAM}/cdn-cgi/access/certs', cache_keys=True, lifespan=3600)
    try:
        key = _jwks.get_signing_key_from_jwt(token).key
        claims = jwt.decode(token, key, algorithms=['RS256'], audience=ACCESS_AUD, issuer=f'https://{ACCESS_TEAM}', leeway=30)
    except Exception as exc:
        LOG.warning('Rejected Cloudflare Access token: %s', type(exc).__name__)
        return None
    email = str(claims.get('email') or '').lower()
    return email if email and (not ACCESS_EMAILS or email in ACCESS_EMAILS) else None


@app.before_request
def cloudflare_access():
    if not access_on() or request.path in PUBLIC:
        return
    token = request.headers.get('Cf-Access-Jwt-Assertion') or request.cookies.get('CF_Authorization', '')
    email = access_email(token) if token else None
    if not email:
        abort(403)
    g.email = email


@app.before_request
def csrf_protect():
    if request.method != 'POST':
        return
    # Browsers send "Origin: null" in some privacy modes; the CSRF token below still guards every other form.
    origin = request.headers.get('Origin')
    allowed = {request.headers.get('X-Forwarded-Host'), request.host}
    if origin and origin != 'null' and urlparse(origin).netloc not in allowed:
        abort(403)
    if request.path != APP + '/login' and not hmac.compare_digest(request.form.get('csrf', ''), session.get('csrf', '-')):
        abort(403)


@app.after_request
def headers(resp):
    resp.headers['X-Frame-Options'] = 'DENY'
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    # same-origin (not no-referrer) so browsers send the real Origin on our own form posts.
    resp.headers['Referrer-Policy'] = 'same-origin'
    resp.headers['Cache-Control'] = ('public, max-age=86400' if request.path == PREVIEW and resp.status_code in (200, 304)
                                     else 'no-store')
    resp.headers['Content-Security-Policy'] = "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; img-src 'self' data:; form-action 'self'; frame-ancestors 'none'"
    return resp


@app.get('/healthz')
def healthz():
    return 'ok'


@app.get('/')
def welcome():
    """Public entry page. With Google login on, its button leads to APP, which Cloudflare Access guards."""
    if not access_on():
        return redirect(APP)
    # The Worker overwrites X-Forwarded-Host with the public hostname before proxying to Cloud Run.
    host = request.headers.get('X-Forwarded-Host', '')
    if not re.fullmatch(r'[A-Za-z0-9.-]+', host):
        host = request.host
    return render_template('welcome.html', app_url=APP, public_origin=f'https://{host}', preview=PREVIEW)


@app.route(APP + '/login', methods=['GET', 'POST'])
def login():
    if access_on():
        return redirect(APP)
    if request.method == 'POST':
        ip = client_ip()
        if too_many_failures(ip):
            time.sleep(1)
            return render_template('login.html', error='Too many attempts. Try again in 15 minutes.'), 429
        if check_password(request.form.get('password', '')):
            session.clear()
            session.permanent = True
            session['auth'] = True
            session['csrf'] = secrets.token_urlsafe(24)
            return redirect(APP)
        note_failure(ip)
        time.sleep(1)
        return render_template('login.html', error='Wrong password.'), 401
    return render_template('login.html', error=None)


@app.post(APP + '/logout')
@login_required
def logout():
    session.clear()
    if not access_on():
        return redirect(APP + '/login')
    # Show the entry page; its script calls Cloudflare's logout endpoint (ending the Access session for every
    # app) in the background, then settles on '/'. Cloudflare's own logged-out page is never shown.
    resp = app.make_response(render_template('welcome.html', app_url=APP, signing_out=True))
    resp.delete_cookie('CF_Authorization', path='/')
    return resp


def openrouter_models():
    if time.time() - _models['at'] > 3600:
        try:
            data = requests.get('https://openrouter.ai/api/v1/models', headers=config.openrouter_headers(), timeout=10).json()['data']
            _models['items'] = {m['id']: m for m in data if 'structured_outputs' in (m.get('supported_parameters') or [])}
            _models['at'] = time.time()
        except Exception:
            LOG.warning('Could not load OpenRouter models')
    return _models['items']


def model_price(model_id):
    m = openrouter_models().get(model_id)
    if not m:
        return None
    p = m.get('pricing', {})
    try:
        return f"${float(p['prompt']) * 1e6:.2f} in / ${float(p['completion']) * 1e6:.2f} out per million tokens"
    except (KeyError, TypeError, ValueError):
        return None


def next_run(state, cfg):
    if cfg['paused']:
        return 'Paused'
    now = dt.datetime.now(TZ)
    day = now.date()
    last = None if state.get('outbox') else config.schedule_base(state)
    if last:
        day = max(day, dt.date.fromisoformat(last) + dt.timedelta(days=cfg['interval_days']))
    slot = dt.datetime.combine(day, dt.time(9), TZ)
    if slot <= now:
        slot += dt.timedelta(days=1)
    return slot.strftime('%a %d %b, 09:00 ') + TZ.key.split('/')[-1].replace('_', ' ')


def run_result(state):
    # A worker marked running without a live lease was interrupted.
    return 'failed' if state.get('status') == 'running' else state.get('status')


@app.get(APP + '/run-status')
@login_required
def run_status():
    if config.active_lock(read_json('run_lock.json')):
        return {'result': 'running'}
    if bucket().blob('run_request.json').exists():
        return {'result': 'requested'}
    return {'result': run_result(read_json('state.json'))}


@app.get(APP)
@login_required
def index():
    cfg, generation, cfg_error = config.load(bucket())
    state, digest = read_json('state.json'), read_json('digest.json')
    month = dt.date.today().strftime('%Y-%m')
    ai_use = state.get('ai', {}) if state.get('ai', {}).get('month') == month else {}
    running = config.active_lock(read_json('run_lock.json'))
    pending = running or bucket().blob('run_request.json').exists()
    review = read_json(inbox.FILE)
    entries = inbox.entries(digest, review)
    status = {
        'last_attempt': state.get('last_attempt_at') or state.get('last_attempt'),
        'last_sent': state.get('last_sent'),
        'result': 'running' if running else run_result(state),
        'retry': bool(state.get('outbox')),
        'error': state.get('last_error'),
        'last_skip': state.get('last_skip'),
        'next_run': next_run(state, cfg),
        'balances': state.get('balances') or {},
        'alerts': state.get('alerts', {}),
        'ai_spent': ai_use.get('spent', 0.0),
        'seen': len(state.get('seen', {})),
        'rejected': len(state.get('rejected', {})),
        'pending': pending,
    }
    return render_template('index.html', cfg=cfg, generation=generation, cfg_error=cfg_error, status=status,
                           digest=digest, entries=entries, position=review.get('position', ''), numbers=config.NUMBERS, countries=config.COUNTRIES, boards=config.BOARDS,
                           board_names=config.BOARD_NAMES, skill_text=config.skill_lines(cfg['skill_points']),
                           efforts=config.EFFORTS, models=sorted(openrouter_models()), price=model_price(cfg['ai_model']), cv_price=model_price(cfg['cv_model']),
                           default_email=os.environ.get('EMAIL_TO', ''), csrf=session['csrf'], user=g.get('email'))


@app.post(APP + '/inbox')
@login_required
def update_inbox():
    try:
        inbox.update(bucket(), request.form)
    except ValueError:
        abort(400)
    except (inbox.Conflict, NotFound):
        return {'error': 'This job changed. Reload to see the latest inbox.'}, 409
    return {'ok': True}


def form_to_config(form):
    cfg = {}
    for name in config.NUMBERS:
        cfg[name] = form.get(name, '').strip()
    for name in config.BOOLS:
        cfg[name] = form.get(name) == 'on'
    cfg['countries'] = form.getlist('countries')
    cfg['boards'] = {code: form.getlist(f'boards_{code}') for code in config.COUNTRIES if f'boards_{code}' in form or code in cfg['countries']}
    for name in config.TERM_LISTS:
        cfg[name] = form.get(name, '').splitlines()
    cfg['skill_points'] = form.get('skill_points', '')
    for name in ('digest_title', 'email_to', 'ai_model', 'ai_reasoning_effort', 'candidate_profile'):
        cfg[name] = form.get(name, '')
    if form.get('cv_model'):  # missing when the page was opened before this setting existed
        cfg['cv_model'] = form['cv_model']
    cfg['candidate_profile'] = cfg['candidate_profile'].replace('\r\n', '\n')
    return cfg


def write_config(cfg, generation):
    try:
        config.save(bucket(), cfg, generation)
        return True
    except config.ConfigError as exc:
        flash(f'Not saved: {exc}.', 'error')
    except PreconditionFailed:
        flash('Not saved: settings changed somewhere else. Reload and try again.', 'error')
    return False


@app.post(APP + '/settings')
@login_required
def save_settings():
    cfg = form_to_config(request.form)
    models = openrouter_models()
    for name in ('ai_model', 'cv_model'):
        if models and name in cfg and cfg[name].strip() not in models:
            flash(f"Not saved: OpenRouter has no model '{cfg[name]}' that supports structured output.", 'error')
            return redirect(APP + '#ai')
    if write_config(cfg, int(request.form.get('generation', '0'))):
        flash('Settings saved. They apply from the next run.', 'ok')
    return redirect(APP)


@app.post(APP + '/pause')
@login_required
def toggle_pause():
    cfg, generation, _ = config.load(bucket())
    cfg['paused'] = not cfg['paused']
    if write_config(cfg, generation):
        flash('Paused. Scheduled runs are skipped until you resume.' if cfg['paused'] else 'Resumed.', 'ok')
    return redirect(APP)


@app.post(APP + '/reset')
@login_required
def reset():
    if write_config(dict(config.DEFAULTS), int(request.form.get('generation', '0'))):
        flash('All settings reset to defaults.', 'ok')
    return redirect(APP)


@app.post(APP + '/run')
@login_required
def run_now():
    if config.active_lock(read_json('run_lock.json')):
        flash('A run is already in progress.', 'error')
        return redirect(APP)
    blob = bucket().blob('run_request.json')
    try:
        blob.upload_from_string(json.dumps({'at': dt.datetime.now(dt.timezone.utc).isoformat()}),
                                content_type='application/json', if_generation_match=0)
    except PreconditionFailed:
        flash('A run is already requested.', 'error')
        return redirect(APP)
    try:
        creds, _ = google.auth.default(scopes=['https://www.googleapis.com/auth/cloud-platform'])
        url = f'https://run.googleapis.com/v2/projects/{PROJECT}/locations/{REGION}/jobs/{JOB}:run'
        AuthorizedSession(creds).post(url, json={}, timeout=30).raise_for_status()
    except Exception:
        LOG.exception('Could not start job')
        try:
            blob.delete(if_generation_match=blob.generation)
        except (NotFound, PreconditionFailed):
            pass
        flash('Could not start the run. Check the dashboard logs.', 'error')
        return redirect(APP)
    flash('Run started. It takes about 5-10 minutes; you can keep browsing while it runs.', 'ok')
    return redirect(APP)


app.register_blueprint(applications.create(lambda: bucket(), login_required, lambda: read_secret('/secrets/openrouter/key')),
                       url_prefix=APP + '/applications')


if __name__ == '__main__':
    app.run(port=int(os.environ.get('PORT', 8080)))
