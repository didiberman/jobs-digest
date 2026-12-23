"""The finished CV and cover letter as PDF: real, selectable text that applicant systems can read."""
import datetime as dt
import io
import os
import re
from html import escape
from urllib.parse import urlsplit

from reportlab.lib.colors import HexColor
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import HRFlowable, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer

import cv_tailor

FONTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fonts')
for _name in ('Regular', 'Bold', 'Italic'):
    pdfmetrics.registerFont(TTFont(f'Carlito-{_name}', os.path.join(FONTS, f'Carlito-{_name}.ttf')))
pdfmetrics.registerFontFamily('Carlito-Regular', normal='Carlito-Regular', bold='Carlito-Bold', italic='Carlito-Italic', boldItalic='Carlito-Bold')
GLYPHS = pdfmetrics.getFont('Carlito-Regular').face.charToGlyph
BLUE, GREY, INK = '#1f5fa8', '#595959', '#1a1a1a'


def _style(name, size=10.2, lead=13.6, **kw):
    return ParagraphStyle(name, fontName=kw.pop('fontName', 'Carlito-Regular'), fontSize=size, leading=lead, textColor=HexColor(kw.pop('color', INK)), **kw)


NAME = _style('name', 21, 26, fontName='Carlito-Bold', alignment=TA_CENTER)
HEADLINE = _style('headline', 11.2, 15, color=BLUE, alignment=TA_CENTER, spaceBefore=2)
CONTACT = _style('contact', 9.8, 13, color=GREY, alignment=TA_CENTER, spaceBefore=2)
HEADING = _style('heading', 9.8, 13, fontName='Carlito-Bold', color=BLUE, spaceAfter=3)
BODY = _style('body')
ROLE = _style('role', 10.8, 14, spaceBefore=5, spaceAfter=1)
BULLET = _style('bullet', leftIndent=14, bulletIndent=2, spaceAfter=1.2, bulletFontName='Carlito-Bold', bulletFontSize=11)
LETTER = _style('letter', 11, 15.6, spaceAfter=9)


def text(value):
    """Escaped text, without characters the font can't draw."""
    value = value.replace('‑', '-').replace(' ', ' ')
    return escape(''.join(c for c in value if ord(c) in GLYPHS), quote=False)


def _lead(value):
    """Bold the lead-in: "Security: ..." or the first part of "CKS | CNCF | Apr 2026"."""
    m = re.match(r'([^:.|]{2,60}):\s+(.+)', value, re.S)
    if m:
        return f'<b>{text(m[1])}:</b> {text(m[2])}'
    m = re.match(r'(.+?)\s+([|·])\s+(.+)', value, re.S)
    if m:
        return f'<b>{text(m[1])}</b> <font color="{GREY}">{m[2]} {text(m[3])}</font>'
    return text(value)


def link_label(url):
    host = (urlsplit(url).hostname or url).removeprefix('www.')
    return {'linkedin.com': 'LinkedIn', 'de.linkedin.com': 'LinkedIn', 'github.com': 'GitHub', 'gitlab.com': 'GitLab'}.get(host, host)


def _header(profile):
    c = profile['contact']
    a = lambda href, label: f'<a href="{escape(href)}" color="{BLUE}"><u>{text(label)}</u></a>'
    bits = [text(c['location'])] if c['location'] else []
    if c['email']:
        bits.append(a('mailto:' + c['email'], c['email']))
    if c['phone']:
        bits.append(text(c['phone']))
    bits += [a(u, link_label(u)) for u in c['links']]
    out = [Paragraph(text(profile['name']), NAME)]
    if profile['headline']:
        out.append(Paragraph(text(profile['headline']), HEADLINE))
    return out + [Paragraph(' &nbsp;·&nbsp; '.join(bits), CONTACT), Spacer(1, 9)]


def _section(title, rows):
    """Heading kept on the same page as its first row. A row is a flowable, or a list of flowables to keep together."""
    if not rows:
        return []
    head = [HRFlowable(width='100%', thickness=1, color=HexColor(BLUE), spaceBefore=7, spaceAfter=5), Paragraph(text(title), HEADING)]
    first, *rest = [r if isinstance(r, list) else [r] for r in rows]
    return [KeepTogether(head + first), *(KeepTogether(r) if len(r) > 1 else r[0] for r in rest)]


def cv_story(profile, cv):
    known, hidden = cv_tailor.facts(profile), set(cv.get('hidden', []))
    bullet = lambda t: Paragraph(_lead(t), BULLET, bulletText='•')
    static = lambda name, make: [make(f['text']) for f in profile[name] if f['id'] not in hidden]
    plain = lambda t: Paragraph(_lead(t), BODY)
    story, done, others = _header(profile), set(), list(profile['other'])

    def rows(kind, heading):
        if kind == 'summary':
            return [Paragraph(text(' '.join(l['text'] for l in cv['summary'])), BODY)] if cv['summary'] else []
        if kind == 'skills':
            return [bullet((g['group'] + ': ' if g['group'] else '') + ', '.join(known[i] for i in g['items'])) for g in cv['skills']]
        if kind == 'experience':
            out = []
            for role, given in zip(profile['roles'], cv['roles']):
                rest = [text(x) for x in (role['company'], role['location']) if x]
                line = f"<b>{text(role['title'] or role['company'])}</b>"
                if role['title'] and rest:
                    line += f' <font color="{GREY}">&nbsp;|&nbsp; {" · ".join(rest)}</font>'
                if role['dates']:
                    line += f' <font color="{GREY}">&nbsp;|&nbsp; <i>{text(role["dates"])}</i></font>'
                bullets = [bullet(l['text']) for l in given['lines']]
                out += [[Paragraph(line, ROLE), *bullets[:1]], *bullets[1:]]
            return out
        if kind == 'projects':
            return [bullet(l['text']) for l in cv['projects']]
        if kind == 'certifications':
            return static('certifications', bullet)
        if kind == 'education':
            return static('education', plain)
        if kind == 'languages':
            items = [_lead(f['text']) for f in profile['languages'] if f['id'] not in hidden]
            return [Paragraph(' &nbsp;·&nbsp; '.join(items), BODY)] if items else []
        match = next((o for o in others if cv_tailor.squash(o['heading']) == cv_tailor.squash(heading)), None)
        if not match:
            return []
        others.remove(match)
        return [Paragraph(text(l['text']), BODY) for l in match['lines'] if l['id'] not in hidden]

    for s in profile['sections']:
        if s['kind'] != 'other' and s['kind'] in done:
            continue
        done.add(s['kind'])
        story += _section(s['heading'], rows(s['kind'], s['heading']))
    # Anything whose heading was not recognised still has to appear.
    for kind, title in (('experience', 'Experience'), ('projects', 'Projects'), ('skills', 'Skills'), ('certifications', 'Certifications'),
                        ('education', 'Education'), ('languages', 'Languages')):
        if kind not in done:
            story += _section(title, rows(kind, title))
    for o in list(others):
        story += _section(o['heading'] or 'More', rows('other', o['heading']))
    return story


def person(profile):
    name = profile['name']
    return name.title() if name.isupper() else name


def greeting(job, letter):
    if letter.get('contact'):
        return f"Dear {letter['contact']},"
    return f"Dear {job['company']} team," if job['company'] else 'Dear hiring team,'


def letter_story(profile, job, letter, today=None):
    today = today or dt.date.today()
    head = LETTER.clone('subject', fontName='Carlito-Bold')
    story = _header(profile) + [HRFlowable(width='100%', thickness=1, color=HexColor(BLUE), spaceAfter=16),
                                Paragraph(f'{today.day} {today:%B %Y}', LETTER)]
    if job['title']:
        story.append(Paragraph(text(f"Application: {job['title']}" + (f", {job['company']}" if job['company'] else '')), head))
    story.append(Paragraph(text(greeting(job, letter)), LETTER))
    story += [Paragraph(text(' '.join(l['text'] for l in para)), LETTER) for para in letter['paragraphs'] if para]
    return story + [KeepTogether([Spacer(1, 4), Paragraph('Kind regards,', LETTER), Paragraph(text(person(profile)), LETTER)])]


def build(which, record, today=None):
    """which: cv, letter or both (letter first). Returns PDF bytes."""
    profile, job, draft = record['profile'], record['job'], record['draft']
    story = []
    if which in ('letter', 'both'):
        story += letter_story(profile, job, draft['letter'], today)
    if which == 'both':
        story.append(PageBreak())
    if which in ('cv', 'both'):
        story += cv_story(profile, draft['cv'])
    out = io.BytesIO()
    label = {'cv': 'CV', 'letter': 'Cover letter', 'both': 'Application'}[which]
    SimpleDocTemplate(out, pagesize=A4, leftMargin=52, rightMargin=52, topMargin=46, bottomMargin=44, title=f'{label} - {person(profile)}',
                      author=person(profile), subject=job['title']).build(story)
    return out.getvalue()


def filename(which, record):
    label = {'cv': 'CV', 'letter': 'Cover Letter', 'both': 'Application'}[which]
    parts = [person(record['profile']), label, record['job']['company']]
    return ' - '.join(' '.join(re.sub(r'[^\w &.+-]', ' ', p).split()) for p in parts if p)[:110].strip(' .-') + '.pdf'
