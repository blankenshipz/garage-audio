"""Import REW generic EQ text, cut-only PK filters; reject unsupported lines."""
import argparse
import json
import re
import sys
from .profile import load, validate

MAX_BYTES = 262144
MAX_FILTERS = 10
# The limits of the legacy profile schema (profile.validate).
FREQ_RANGE = (20, 20000)
Q_RANGE = (0.1, 20)
MIN_GAIN = -20

HEADER = re.compile(r'Filter\s+(\d+)\s*:', re.ASCII)
SWITCH = re.compile(r'\b(?:ON|OFF)\b')
# At most six digits on each side of the point; '100.' and '.5' have always been accepted.
NUMBER = re.compile(r'(?:\d{1,6}(?:\.\d{0,6})?|\.\d{1,6})', re.ASCII)
THOUSANDS = re.compile(r'[1-9]\d?,\d{3}(?:\.\d{1,6})?', re.ASCII)
LABELS = ('ON', 'PK', 'Fc', 'Hz', 'Gain', 'dB', 'Q')


class RewError(ValueError):
    """A refused import. ``filter`` is the slot number and ``line`` the 1-based line number;
    each is None when the refusal is not about one slot or one line."""

    def __init__(self, reason, filter=None, line=None):
        where = f'Filter {filter}' if filter is not None else ''
        if line is not None:
            where = f'{where} (line {line})' if where else f'Line {line}'
        super().__init__(f'{where}: {reason}' if where else reason)
        self.filter = filter
        self.line = line


def _number(token, name, signed=False):
    digits = token[1:] if signed and token[:1] in ('+', '-') else token
    if not NUMBER.fullmatch(digits):
        raise ValueError(f'{name} is not a plain number with at most six digits '
                         'before and six after the decimal point')
    return float(token)


def _peak(tokens):
    """The filter on one 'ON PK' line, or why it is skipped (text). Raises ValueError with the reason."""
    well_formed = len(tokens) == 10 and (*tokens[:3], *tokens[4:6], *tokens[7:9]) == LABELS
    commas = [i for i, token in enumerate(tokens) if ',' in token]
    if commas:
        # '1,000' is a thousands separator only if the line itself shows a decimal point elsewhere.
        if not (well_formed and commas == [3] and THOUSANDS.fullmatch(tokens[3])
                and ('.' in tokens[6] or '.' in tokens[9])):
            raise ValueError('ambiguous comma; export from REW with a point as the decimal sign')
        tokens = [token.replace(',', '') for token in tokens]
    if not well_formed:
        raise ValueError('unrecognised layout; expected "ON PK Fc <n> Hz Gain <n> dB Q <n>"')
    freq = _number(tokens[3], 'frequency')
    gain = _number(tokens[6], 'gain', signed=True)
    q = _number(tokens[9], 'Q')
    if gain > 0:
        raise ValueError('is a boost; the import is cut-only')
    if gain < MIN_GAIN:
        raise ValueError(f'gain is below {MIN_GAIN} dB')
    if not FREQ_RANGE[0] <= freq <= FREQ_RANGE[1]:
        raise ValueError(f'frequency is outside {FREQ_RANGE[0]}..{FREQ_RANGE[1]} Hz')
    if not Q_RANGE[0] <= q <= Q_RANGE[1]:
        raise ValueError(f'Q is outside {Q_RANGE[0]}..{Q_RANGE[1]}')
    return {'freq': freq, 'gain': gain, 'q': q} if gain else 'the gain is exactly 0 dB'


def _slot(body):
    """The filter in one slot, or why the slot is skipped (text)."""
    tokens = re.findall(r'[^ \t]+', body)
    if tokens[:1] == ['OFF']:
        return 'the filter is switched off'
    if tokens == ['ON', 'None']:
        return 'the slot is empty'
    if tokens[:1] != ['ON'] or len(tokens) < 2:
        raise ValueError('unrecognised layout; expected ON or OFF and a filter type')
    if tokens[1] == 'None':
        raise ValueError('unexpected text after the empty filter type None')
    if tokens[1] != 'PK':
        raise ValueError('only peaking (PK) cuts can be imported')
    return _peak(tokens)


def _near_miss(content):
    """Whether a line that does not match HEADER still looks like a filter slot.

    Such a line must refuse the file: ignoring it would silently drop a filter. str.isdigit is
    deliberately not limited to ASCII."""
    return content.startswith('Filter') and (
        any(char.isdigit() for char in content) or SWITCH.search(content) is not None)


def _walk(text, skipped):
    """The filters in ``text``; appends each skipped slot to ``skipped``. Raises RewError."""
    if not isinstance(text, str):
        raise RewError('REW filter text must be a string')
    if len(text) > MAX_BYTES or len(text.encode('utf-8', 'surrogatepass')) > MAX_BYTES:
        raise RewError(f'REW filter text is larger than {MAX_BYTES} bytes')
    # A byte order mark would otherwise hide a filter on the first line.
    text = text.removeprefix('\ufeff')
    result = []
    for line, content in enumerate(text.splitlines(), 1):
        content = content.strip()
        header = HEADER.match(content)
        if not header:
            if _near_miss(content):
                raise RewError('looks like a filter but does not start with "Filter <n>:"', line=line)
            continue
        # The slot number is only a label, so an absurdly long one is not converted.
        slot = int(header[1]) if len(header[1]) <= 6 else None
        try:
            found = _slot(content[header.end():])
        except ValueError as error:
            raise RewError(str(error), slot, line) from None
        if isinstance(found, str):
            skipped.append({'filter': slot, 'reason': found})
            continue
        if len(result) == MAX_FILTERS:
            raise RewError(f'more than {MAX_FILTERS} filters; at most {MAX_FILTERS} can be imported', slot, line)
        result.append(found)
    if not result:
        raise RewError('no enabled filters')
    return result


def parse(text):
    """The enabled PK cuts in ``text`` as a list of {'freq', 'gain', 'q'}; raises RewError."""
    return _walk(text, [])


def describe(text):
    """What parse(text) does, as data: {'ok', 'filters', 'skipped', 'error'}. Never raises for bad text.

    A refused text imports nothing, so its ``filters`` is empty; ``skipped`` then holds the slots
    skipped before the refusal. A slot number of more than six digits is given as None."""
    skipped = []
    try:
        return {'ok': True, 'filters': _walk(text, skipped), 'skipped': skipped, 'error': None}
    except RewError as error:
        return {'ok': False, 'filters': [], 'skipped': skipped,
                'error': {'filter': error.filter, 'line': error.line, 'message': str(error)}}


def check(path):
    """Print what importing ``path`` would do; returns the exit status. Writes no file.

    Only fixed text and numbers are printed, never content of the file or its name."""
    try:
        with open(path, 'rb') as f:
            data = f.read(MAX_BYTES + 1)
    except OSError as error:
        print(f'cannot read the file: {error.strerror}', file=sys.stderr)
        return 2
    if len(data) > MAX_BYTES:
        print(f'Refused: REW filter text is larger than {MAX_BYTES} bytes')
        return 1
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        print('Refused: the file is not UTF-8 text')
        return 1
    found = describe(text)
    for eq in found['filters']:
        print(f"Import: PK {eq['freq']} Hz, gain {eq['gain']} dB, Q {eq['q']}")
    for slot in found['skipped']:
        name = 'a filter' if slot['filter'] is None else f"Filter {slot['filter']}"
        print(f"Skipped: {name}: {slot['reason']}")
    if not found['ok']:
        print(f"Refused: {found['error']['message']}")
        return 1
    print(f"OK: {len(found['filters'])} filter(s) can be imported")
    return 0


def main():
    # Exactly '--check FILE'. The import form needs four arguments, so the two cannot be confused.
    if len(sys.argv) == 3 and sys.argv[1] == '--check':
        sys.exit(check(sys.argv[2]))
    a=argparse.ArgumentParser(epilog='To check a REW file without writing anything: python3 -m garage_audio.rew --check FILE')
    a.add_argument('profile');a.add_argument('channel',choices=['left','right','sub']);a.add_argument('rew');a.add_argument('output');args=a.parse_args()
    p=load(args.profile)
    with open(args.rew) as f:p['channels'][args.channel]['peq']=parse(f.read())
    p=validate(p)
    with open(args.output,'x') as f:json.dump(p,f,indent=2)

if __name__=='__main__':main()
