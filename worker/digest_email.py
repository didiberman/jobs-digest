"""Builds the digest email: an HTML card per job, grouped by fit, with a plain-text fallback.

Layout uses tables and inline styles only, because that is what email clients render reliably.
Gmail cuts off HTML bodies over about 102 KB, so a long digest shows the top jobs in the body and
attaches the full report as an HTML file.
"""
import datetime as dt
from email.message import EmailMessage
from html import escape

import config


def flag(code):
    """Regional-indicator emoji for a two-letter country code (GB -> 🇬🇧)."""
    return ''.join(chr(0x1F1E6 + ord(ch) - ord('A')) for ch in code.upper()) if len(code) == 2 and code.isalpha() else ''


SHORT_NAMES = {'GB': 'UK', 'US': 'US', 'AE': 'UAE'}
SENIORITY = {'junior': 'Junior', 'mid': 'Mid-level', 'senior': 'Senior', 'staff_plus': 'Staff+'}
TIERS = [(title, colour, background) for title, (colour, background) in zip(config.TIERS.values(),
         [('#166534', '#dcfce7'), ('#1e40af', '#dbeafe'), ('#854d0e', '#fef3c7'), ('#374151', '#f3f4f6')])]
MAX_INLINE_BYTES = 90_000  # stays under Gmail's ~102 KB clipping limit with room for headers
GOOD, WARN, PLAIN = ('#166534', '#ecfdf5'), ('#92400e', '#fffbeb'), ('#374151', '#f3f4f6')


def fit(job):
    return job['ai']['fit_score'] if job.get('ai') else None


def tier_of(job):
    return list(config.TIERS).index(config.tier(job))


def posted(date, today):
    try:
        days = (today - dt.date.fromisoformat(date)).days
    except (TypeError, ValueError):
        return 'date unknown'
    return 'today' if days <= 0 else 'yesterday' if days == 1 else f'{days} days ago'


def where(job):
    codes = job.get('countries') or [job['country']]
    flags = ' '.join(flag(c) for c in codes)
    names = ' or '.join(SHORT_NAMES.get(c) or config.COUNTRIES.get(c, c) for c in codes)
    return f'{flags} {names}'.strip()


def chips(job):
    """Short facts as (text, (colour, background)). Only what helps decide whether to click."""
    v, out = job.get('ai'), []
    if v:
        if v['fully_remote'] == 'limited':
            out.append((f"Up to {v['office_days_month']} office days/month", GOOD))
        elif v['fully_remote'] == 'no':
            out.append(('Office attendance required', WARN))
        else:
            out.append(('✓ Fully remote', GOOD) if v['fully_remote'] == 'yes' else ('? Remote unclear', WARN))
        if v['country_ok'] == 'unclear':
            out.append(('? Country not confirmed', WARN))
        if v['employment'] == 'contract':
            out.append(('Contract', WARN))
        elif v['employment'] == 'permanent':
            out.append(('Permanent', PLAIN))
        if v['seniority'] in SENIORITY:
            out.append((SENIORITY[v['seniority']], PLAIN))
        if v.get('other_language', v.get('german')) == 'preferred':
            out.append(('Other language a plus', WARN))
        if v['clearance'] == 'obtainable':
            out.append(('Clearance may be needed', WARN))
        travel = (v.get('office_travel') or '').strip()
        if travel and travel.lower() not in ('none stated', 'none', 'not stated') and len(travel) <= 40:
            out.append((travel[0].upper() + travel[1:], PLAIN))
    elif (job.get('workplace') or '').lower() == 'remote':
        out.append(('Remote (per job board)', PLAIN))
    pay = job.get('salary') or (v['salary'] if v and v['salary'].lower() != 'not stated' else '')
    if pay:
        out.append((pay, GOOD))
    return out


def checks(job):
    v = job.get('ai')
    if v:
        return v['concerns'][:2]
    return ['Not checked by AI'] + [f for f in job.get('flags', []) if f != 'Not AI-checked'][:1]


def safe_url(url):
    return config.safe_url(url)


def subject(jobs, today, title):
    strong = sum(1 for j in jobs if tier_of(j) == 0)
    when = today.strftime('%-d %b')
    if not jobs:
        return f'{title}: nothing new ({when})'
    lead = f'{strong} excellent match{"es" if strong != 1 else ""} · ' if strong else ''
    return f'{title}: {lead}{len(jobs)} new ({when})'


def text_body(jobs, errors, notes, today, dashboard, title):
    lines = [subject(jobs, today, title), '']
    for i, (name, _, _) in enumerate(TIERS):
        group = [j for j in jobs if tier_of(j) == i]
        if not group:
            continue
        lines += [f'{name.upper()} ({len(group)})', '']
        for j in group:
            f = fit(j)
            lines.append(f"{f'[{f}/10] ' if f is not None else ''}{j['title']}")
            lines.append(f"    {j['company']} · {where(j)} · {posted(j['date'], today)}")
            if j.get('ai'):
                lines.append(f"    {j['ai']['summary']}")
                for k, quote in j['ai'].get('evidence', {}).items():
                    lines.append(f'    {k.title()} — “{quote}”')
            facts = [t for t, _ in chips(j)]
            if facts:
                lines.append('    ' + ' · '.join(facts))
            c = checks(j)
            if c:
                lines.append('    Check: ' + '; '.join(c))
            lines += [f"    {safe_url(j['url'])}", '']
    if not jobs:
        lines += ['No new qualifying jobs this time.', '']
    if errors:
        lines += ['Search problems:', *[f'  - {e}' for e in errors], '']
    if notes:
        lines += ['Run notes:', *[f'  - {n}' for n in notes], '']
    if dashboard:
        lines.append(f'Change what you get: {dashboard}')
    return '\n'.join(lines)


def card(job, today, colour, background):
    f = fit(job)
    badge = (f'<span style="display:inline-block;min-width:26px;padding:2px 6px;margin-right:8px;border-radius:6px;'
             f'background:{background};color:{colour};font-weight:700;font-size:14px;text-align:center">{f}</span>'
             if f is not None else '')
    url = safe_url(job['url'])
    title = escape(job['title'])
    title_html = (f'<a href="{escape(url)}" style="color:#1d4ed8;text-decoration:none;font-weight:600;font-size:16px">{title}</a>'
                  if url else f'<span style="font-weight:600;font-size:16px">{title}</span>')
    meta = f"{escape(job['company'])} · {escape(where(job))} · {posted(job['date'], today)}"
    parts = [f'<div style="line-height:1.35">{badge}{title_html}</div>',
             f'<div style="color:#6b7280;font-size:13px;margin-top:3px">{meta}</div>']
    v = job.get('ai')
    if v and v['summary']:
        parts.append(f'<div style="margin-top:8px;font-size:14px;color:#111827">{escape(v["summary"])}</div>')
    if v and v['why']:
        parts.append(f'<div style="margin-top:3px;font-size:13px;color:#6b7280">{escape(v["why"])}</div>')
    if v:
        for k, quote in v.get('evidence', {}).items():
            parts.append(f'<div style="font-size:12px;color:#475569">{escape(k.title())} — “{escape(quote)}”</div>')
    chip_html = ''.join(
        f'<span style="display:inline-block;margin:6px 6px 0 0;padding:2px 8px;border-radius:999px;font-size:12px;'
        f'background:{bg};color:{fg}">{escape(text)}</span>' for text, (fg, bg) in chips(job))
    if chip_html:
        parts.append(f'<div style="margin-top:4px">{chip_html}</div>')
    c = checks(job)
    if c:
        parts.append(f'<div style="margin-top:8px;font-size:12px;color:#92400e">Check: {escape("; ".join(c))}</div>')
    return ('<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border:1px solid #e5e7eb;'
            'border-radius:10px;margin:0 0 12px;background:#ffffff"><tr><td style="padding:14px 16px">'
            + ''.join(parts) + '</td></tr></table>')


def report_name(today):
    return f'job-digest-{today.isoformat()}.html'


def html_body(jobs, errors, notes, today, dashboard, title, shown=None):
    """shown: the jobs to render as cards (default all). Counts always cover every job."""
    shown = jobs if shown is None else shown
    strong = sum(1 for j in jobs if tier_of(j) == 0)
    head = (f'{len(jobs)} new job{"s" if len(jobs) != 1 else ""}' + (f' · {strong} excellent match{"es" if strong != 1 else ""}' if strong else '')
            if jobs else 'No new qualifying jobs this time')
    sections = []
    for i, (name, colour, background) in enumerate(TIERS):
        group = [j for j in jobs if tier_of(j) == i]
        if not group:
            continue
        visible = [j for j in shown if tier_of(j) == i]
        label = f'{name} <span style="color:#9ca3af;font-weight:400">({len(group)})</span>'
        rest = len(group) - len(visible)
        more = (f'<div style="font-size:13px;color:#6b7280;margin:0 0 12px">+ {rest} more in the attached full report</div>'
                if rest else '')
        sections.append(f'<h2 style="font-size:13px;letter-spacing:.06em;text-transform:uppercase;color:#6b7280;margin:24px 0 10px">{label}</h2>'
                        + ''.join(card(j, today, colour, background) for j in visible) + more)
    banner = ''
    if len(shown) < len(jobs):
        banner = ('<div style="margin-top:14px;padding:10px 14px;border-radius:8px;background:#dbeafe;color:#1e3a8a;font-size:14px">'
                  f'This email shows the top {len(shown)} of {len(jobs)} jobs. All {len(jobs)} are in the attached '
                  f'full report, <b>{escape(report_name(today))}</b>.</div>')
    foot = []
    if errors:
        foot.append('<div style="color:#b91c1c;margin-bottom:6px">Search problems: ' + escape('; '.join(errors)) + '</div>')
    if notes:
        foot.append(''.join(f'<div style="margin-bottom:3px">{escape(n)}</div>' for n in notes))
    if safe_url(dashboard):
        foot.append(f'<div style="margin-top:10px"><a href="{escape(dashboard)}" style="color:#1d4ed8">Change what you get</a></div>')
    return f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light"></head>
<body style="margin:0;padding:0;background:#f3f4f6;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f3f4f6"><tr><td align="center" style="padding:20px 12px">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:640px"><tr><td>
<div style="font-size:22px;font-weight:700;color:#111827">{escape(title)}</div>
<div style="font-size:14px;color:#6b7280;margin-top:2px">{today.strftime('%A %-d %B')} · {escape(head)}</div>
{banner}{''.join(sections)}
<div style="font-size:12px;color:#6b7280;margin-top:24px;border-top:1px solid #e5e7eb;padding-top:12px">{''.join(foot)}</div>
</td></tr></table></td></tr></table></body></html>"""


def size(html):
    return len(html.encode('utf-8'))


def inline_jobs(jobs, errors, notes, today, dashboard, title):
    """The longest run of top-ranked jobs (in email order) whose body fits under MAX_INLINE_BYTES."""
    ordered = [j for i in range(len(TIERS)) for j in jobs if tier_of(j) == i]
    budget = MAX_INLINE_BYTES - size(html_body(jobs, errors, notes, today, dashboard, title, shown=[]))
    shown = []
    for job in ordered:
        budget -= size(card(job, today, '#000000', '#000000'))
        if budget < 0:
            break
        shown.append(job)
    return shown


def build(jobs, errors, notes, sender, to, today, dashboard, title='Job digest'):
    msg = EmailMessage()
    msg['From'] = sender
    msg['To'] = to
    msg['Subject'] = subject(jobs, today, title)
    msg.set_content(text_body(jobs, errors, notes, today, dashboard, title))
    full = html_body(jobs, errors, notes, today, dashboard, title)
    if size(full) <= MAX_INLINE_BYTES:
        msg.add_alternative(full, subtype='html')
        return msg
    shown = inline_jobs(jobs, errors, notes, today, dashboard, title)
    msg.add_alternative(html_body(jobs, errors, notes, today, dashboard, title, shown=shown), subtype='html')
    msg.add_attachment(full.encode('utf-8'), maintype='text', subtype='html', filename=report_name(today))
    return msg
