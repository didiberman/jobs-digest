"""Conservative prefilter. Only count days attached to attendance, never working-week length."""
import re

NUMBERS = 'zero one two three four five six seven eight nine ten'.split()
NUMBER = r'(?:[0-9]{1,2}|' + '|'.join(NUMBERS[1:]) + ')'
DAYS = re.compile(rf'\b(?:{NUMBER}\s*(?:to|[-–])\s*)?({NUMBER})\s+(?:office\s+)?days?\s*(?:per|a|each|every|/)\s*(week|month)\b')
OFFICE = r'(?:office|on[ -]?site|in[ -]?person|client site|headquarters|hq|attendance)'
BEFORE = re.compile(rf'\b{OFFICE}\b(?:\s+(?:for|up to|at least|is|of|required|expected|only|maximum|attendance|presence))?\s*[:,-]?\s*$')
AFTER = re.compile(rf'^\s*(?:(?:at|from|in|to)\s+(?:(?:the|our)\s+)?(?:\w+\s+)?)?{OFFICE}\b')


def office_days(text):
    counts = []
    for m in DAYS.finditer(text):
        before, after = text[:m.start()], text[m.end():]
        if (BEFORE.search(before) or AFTER.search(after) or 'office' in m[0]
                or re.search(r'\b(?:meet|attend|visit|commute)(?: in| at| to)? [\w -]{1,35} $', before)):
            n = int(m[1]) if m[1].isdigit() else NUMBERS.index(m[1])
            counts.append(n * (4 if m[2] == 'week' else 1))
    if re.search(r'\b(?:weekly (?:office|on[ -]?site) (?:attendance|visits?)|(?:in the office|on[ -]?site) (?:once a week|weekly))\b', text):
        counts.append(4)
    return max(counts, default=None)


def clearance_required(text):
    text = re.sub(r'(?:security )?clearance\W{0,3}(?:level\W{0,3})?(?:bpss|baseline)\b|\b(?:bpss|baseline)(?: security)?(?: clearance| check)?', ' ', text)
    # Remove just the negated clause. A subsequent obligation to obtain SC still counts.
    kind = r'(?:(?:sc|dv)(?: security)?(?: clearance)?|security clearance|clearance)'
    text = re.sub(rf'\b(?:no (?:existing |active |current )?{kind}(?: (?:is )?(?:required|needed|necessary))?|{kind} (?:is )?not (?:required|needed|necessary)|(?:do not|don.t|will not) need (?:to (?:hold|obtain) )?{kind})\b', ' ', text)
    return bool(re.search(
        r'\b(?:sc|dv|developed vetting|security check|sicherheitsüberprüfung|sicherheitsueberpruefung|ü2|sü2)\b[^.;]{0,65}\b(?:required|essential|mandatory|cleared|voraussetzung|erforderlich|eligibility|eligible|vetting)\b|'
        r'\b(?:required|active|current|must hold|holding|existing|eligible|eligibility|undergo|obtain|obtainable|qualify for|able to get|pass)\b[^.;]{0,50}\b(?:sc|dv|security clearance)\b|'
        r'\b(?:sc[ -]cleared|sc (?:security )?clearance|security clearance|dv clearance|uk clearance|sc[ -]eligible)\b', text))
