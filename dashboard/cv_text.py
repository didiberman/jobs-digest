"""Turns an uploaded CV or cover letter (PDF, Word, plain text) into plain text."""
import io
import re
import unicodedata
import zipfile
from xml.etree import ElementTree

MAX_BYTES = 5_000_000
MAX_CHARS = 40_000
WORD = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


class Unreadable(ValueError):
    """The file can't be used; the message is shown to the user."""


def extract(name, data):
    """Returns (text, links). Links are the web addresses behind words like "LinkedIn", which plain text loses."""
    if len(data) > MAX_BYTES:
        raise Unreadable('That file is over 5 MB.')
    kind = name.lower().rsplit('.', 1)[-1] if '.' in name else ''
    if data[:5] == b'%PDF-':
        text, links = _pdf(data)
    elif data[:2] == b'PK' and kind == 'docx':
        text, links = _docx(data)
    elif kind in ('txt', 'md'):
        text, links = data.decode('utf-8', 'replace'), []
    else:
        raise Unreadable('Use a PDF, Word (.docx) or text file.')
    return tidy(text), web_links(links + re.findall(r'https?://[^\s<>()|,;]+', text))


def web_links(urls):
    """Up to 5 distinct http(s) links."""
    out = []
    for url in urls:
        url = str(url or '').strip().rstrip('.')
        if re.fullmatch(r'https?://[^\s<>"]{3,200}', url) and url.rstrip('/') not in [u.rstrip('/') for u in out]:
            out.append(url)
    return out[:5]


def tidy(text):
    text = unicodedata.normalize('NFKC', text or '').replace('­', '').replace('\r\n', '\n').replace('\r', '\n')
    text = ''.join(c for c in text if c in '\n\t' or unicodedata.category(c) not in ('Cc', 'Cf', 'Co', 'Cn'))
    text = re.sub(r'\n{3,}', '\n\n', '\n'.join(re.sub(r'[ \t]+', ' ', line).strip() for line in text.split('\n'))).strip()
    if len(re.findall(r'\w', text)) < 150:
        raise Unreadable('There is almost no text in that file. If it is a scan, paste the text instead.')
    if len(text) > MAX_CHARS:
        raise Unreadable('That is too long. Keep it under 40,000 characters.')
    return text


def _pdf(data):
    from pypdf import PdfReader
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(''):
            raise Unreadable('That PDF is password-protected.')
        if len(reader.pages) > 15:
            raise Unreadable('That PDF has more than 15 pages.')
        links = []
        for ref in (reader.pages[0].get('/Annots') or []) if reader.pages else []:  # contact links sit on page 1
            links.append((ref.get_object().get('/A') or {}).get('/URI'))
        return '\n'.join(page.extract_text() or '' for page in reader.pages), links
    except Unreadable:
        raise
    except Exception:
        raise Unreadable('That PDF could not be read. Try exporting it again, or paste the text.')


def _docx(data):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = [n for n in z.namelist() if re.fullmatch(r'word/(header\d*|document)\.xml', n)]
            if sum(z.getinfo(n).file_size for n in names) > 20_000_000:
                raise Unreadable('That Word file is too large.')
            # Headers often hold the name and contact details, so they go first.
            parts = [z.read(n) for n in sorted(names, key=lambda n: 'document' in n)]
            rels = [n for n in z.namelist() if re.fullmatch(r'word/_rels/(header\d*|document)\.xml\.rels', n)]
            links = [m for n in rels if z.getinfo(n).file_size < 1_000_000
                     for m in re.findall(r'Target="(https?://[^"]+)"', z.read(n).decode('utf-8', 'replace'))]
            links = [u for u in links if 'schemas.' not in u]
    except (zipfile.BadZipFile, KeyError):
        raise Unreadable('That Word file could not be read.')
    lines = []
    for part in parts:
        if b'<!DOCTYPE' in part:
            raise Unreadable('That Word file could not be read.')
        try:
            root = ElementTree.fromstring(part)
        except ElementTree.ParseError:
            raise Unreadable('That Word file could not be read.')
        for p in root.iter(WORD + 'p'):
            out = []
            for node in p.iter():
                if node.tag == WORD + 't':
                    out.append(node.text or '')
                elif node.tag == WORD + 'tab':
                    out.append('\t')
                elif node.tag in (WORD + 'br', WORD + 'cr'):
                    out.append('\n')
            lines.append(''.join(out))
    return '\n'.join(lines), links
