"""A/B diff, safety audit and rollback manifest for two CamillaDSP configurations (stdlib only).

``compare_profiles(baseline, candidate, ...)`` says what a candidate changes before it is applied: the frequency
response of every output, the latency, the protection of the speakers and the changed keys. The verdict is
SAFE_TO_APPLY, APPLY_WITH_CAUTION or REFUSE_UNSAFE. ``run_preset(name)`` does the same for an embedded example.

A configuration is a dict (also ``{'config': dict}``) or a path to a YAML or JSON file. The transfer functions and the
lint come from ``dsp_linter``; this module adds stricter bounds on the stated values of the candidate, which it checks
in every filter and mixer that is defined, in use or not.

* Delta: candidate minus baseline in dB, from 20 Hz to 20 kHz. A level below -120 dB, or no signal, counts as -120 dB.
* Level: that of ``dsp_linter.analyze_chain_response``, the highest gain for any signals on the capture channels.
* Headroom delta: peak gain of the baseline minus that of the candidate; positive means more headroom.
* Latency: one chunk, 1000 * chunksize / samplerate. Device buffers and resamplers come on top.

Every unusable input raises ``DspProfileSafetyDiffError``, a ``ValueError``.

Read-only and deterministic: nothing here plays sound, opens an audio device, writes a file or applies a setting.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import os
import re
import stat
import sys

from garage_audio import dsp_linter

SCHEMA_VERSION = 1
PROG = 'python3 -m garage_audio.dsp_profile_safety_diff_engine'

SAFE, CAUTION, REFUSE = 'SAFE_TO_APPLY', 'APPLY_WITH_CAUTION', 'REFUSE_UNSAFE'
EXIT_CODES = {SAFE: 0, CAUTION: 0, REFUSE: 2}
SPEAKER_MODES = ('stereo', 'biamp')

# Hard bounds on the candidate.
LIMITER_DBFS = (-12.0, -0.1)
MIN_TWEETER_HPF_HZ = 800.0
MIN_SUBSONIC_HZ, SUBSONIC_SHARE = 18.0, 0.7
DELAY_MS = (0.0, 20.0)
MAX_MIXER_SUM = 1.0
MIXER_TOLERANCE_DB = dsp_linter.GAIN_TOLERANCE_DB   # two sources at the usual -6.02 dB add up to 1.00007
MAX_BOOST_DB = 0.0
MAX_SHELF_Q = 0.7071
# From here on a change that is within the bounds needs caution.
CAUTION_DELTA_DB = 3.0
CAUTION_LATENCY_MS = 15.0

DEFAULT_CHUNKSIZE = 1024
MAX_CHUNKSIZE = 1 << 24
BAND_HZ = (20.0, 20_000.0)
POINTS_PER_OCTAVE = 24
BANDS = (('sub_bass', 20.0, 80.0), ('mid_bass', 80.0, 250.0), ('midrange', 250.0, 2000.0),
         ('treble', 2000.0, 20_000.0))
NAMED_HZ = (20.0, 63.0, 80.0, 250.0, 1000.0, 2000.0, 20_000.0)     # the band edges, 63 Hz and 1 kHz
FLOOR_DB = dsp_linter.DIFF_FLOOR_DB
ROUNDING = 1e-4                             # of the figures in a report of dsp_linter
TOLERANCE = 1e-9
MAX_INPUT_BYTES = dsp_linter.MAX_INPUT_BYTES
MAX_DEPTH, MAX_WHOLE = 64, 1 << 53
SAFETY_NOTE = 'Read-only: nothing was applied and no sound was played.'


class DspProfileSafetyDiffError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """The JSON form of a DspProfileSafetyDiffError."""
    return {'schema_version': SCHEMA_VERSION, 'ok': False, 'error': {'code': error.code, 'message': error.message}}


# ---- YAML subset ---------------------------------------------------------------------------------
_INTEGER = re.compile(r'[-+]?(?:0|[1-9][0-9]*)')
_FLOAT = re.compile(r'[-+]?(?:[0-9]+\.[0-9]*|\.[0-9]+|[0-9]+(?=[eE]))(?:[eE][-+]?[0-9]+)?')
_NOT_A_NUMBER = re.compile(r'[-+]?0[xob][0-9a-fA-F]+|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN)')
_QUOTED = re.compile(r"'(?:[^']|'')*'" + r'|"(?:[^"\\]|\\.)*"')
_PLAIN_KEY = re.compile(r'(.*?)[ \t]*:(?=[ \t]|$)')
_FLOW_PLAIN = re.compile(r'(?:[^,\[\]{}:]|:(?![ \t,\[\]{}]|$))+')
_CONTROL = re.compile('[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\x85\u2028\u2029]')
_WORDS = {'': None, '~': None, 'null': None, 'Null': None, 'NULL': None, 'true': True, 'True': True, 'TRUE': True,
          'false': False, 'False': False, 'FALSE': False}
_RESERVED = tuple('&*!|>%@`')


class _Yaml:
    """Block and flow mappings and lists, quoted and plain text on one line, comments and one document.

    Anything else (anchors, aliases, tags, block text, several documents, a key given twice) is an error, not a guess.
    """

    def __init__(self, text):
        self.lines = []                     # [indentation, text without its comment, line number]
        self.at = 0
        self._split(text)

    def fail(self, message, number=None):
        if number is None:
            number = self.lines[min(self.at, len(self.lines) - 1)][2] if self.lines else 1
        raise DspProfileSafetyDiffError(f'line {number}: {message}', 'invalid_yaml')

    def read(self):
        if not self.lines:
            self.fail('the document is empty')
        value = self.node()
        if self.at < len(self.lines):
            self.fail('unexpected indentation or text')
        return value

    def _split(self, text):
        depth, started, ended = 0, False, False
        for number, line in enumerate(re.split('\r\n|\r|\n', text), 1):
            if _CONTROL.search(line):
                self.fail('a control character is not allowed', number)
            content, after = self._strip(line, depth, number)
            if not content.strip():
                continue
            if ended:
                self.fail('text after the end of the document', number)
            if content in ('---', '...'):
                if depth or content == '---' and started:
                    self.fail('several documents are not supported', number)
                started, ended = True, content == '...'
                continue
            started = True
            body = content.lstrip(' ')
            if depth:                       # inside [ or { that began on an earlier line
                self.lines[-1][1] += ' ' + body.strip()
            else:
                if body[0] == '\t':
                    self.fail('a tab is not allowed in the indentation', number)
                self.lines.append([len(content) - len(body), body, number])
            depth = after
        if depth:
            self.fail('a [ or { is not closed')

    def _strip(self, line, depth, number):
        """(the line without comment and blanks at its end, the depth of [ and { behind it)."""
        at = 0
        while at < len(line):
            letter, before = line[at], line[:at]
            bare = before.rstrip(' \t')
            blank = bare != before
            opens = (not bare or bare[-1] in ',[{' and depth
                     or bare[-1] in ':-' and (blank or bare[-1] == ':' and depth))
            if letter == '#' and (blank or not before):
                return bare, depth
            if letter in '\'"' and opens:
                found = _QUOTED.match(line, at)
                if not found:
                    self.fail('quoted text must end on its line', number)
                at = found.end()
                continue
            if letter in '[{' and opens:
                depth += 1
            elif letter in ']}' and depth:
                depth -= 1
            at += 1
        return line.rstrip(' \t'), depth

    # Block collections.
    @staticmethod
    def _dash(text):
        return text == '-' or text[:2] in ('- ', '-\t')

    def _key(self, text):
        """(key, text behind the colon), or None if this is no 'key: value'."""
        if text[0] in '[{':
            return None
        if text[0] in '\'"':
            end = _QUOTED.match(text).end()
            found = re.compile(r'[ \t]*:(?=[ \t]|$)').match(text, end)
            return found and (self._quoted(text[:end]), text[found.end():].strip())
        found = _PLAIN_KEY.match(text)
        if not found:
            return None
        if not found[1] or found[1].startswith((*_RESERVED, '? ')) or found[1] == '<<':
            self.fail(f'unsupported key {found[1][:40]!a}')
        return found[1], text[found.end():].strip()

    def node(self):
        indent, text, _ = self.lines[self.at]
        if self._dash(text):
            return self._sequence(indent)
        return self._mapping(indent) if self._key(text) else self._inline(text)

    def _nested(self, indent, in_mapping):
        """What stands on the lines below. A list can be as far left as the key that it belongs to."""
        self.at += 1
        if self.at < len(self.lines):
            below, text, _ = self.lines[self.at]
            if below > indent or in_mapping and below == indent and self._dash(text):
                return self.node()
        return None

    def _here(self, indent):
        """The text of this line if it still belongs to the collection at ``indent``."""
        if self.at >= len(self.lines) or self.lines[self.at][0] < indent:
            return None
        if self.lines[self.at][0] > indent:
            self.fail('unexpected indentation; text over several lines is not supported')
        return self.lines[self.at][1]

    def _mapping(self, indent):
        result = {}
        while (text := self._here(indent)) is not None:
            found = None if self._dash(text) else self._key(text)
            if not found:
                self.fail("expected 'key: value'")
            key, rest = found
            if key in result:
                self.fail(f'the key {key[:40]!a} is given twice')
            result[key] = self._inline(rest) if rest else self._nested(indent, True)
        return result

    def _sequence(self, indent):
        result = []
        while (text := self._here(indent)) is not None and self._dash(text):
            rest = text[1:].lstrip(' \t')
            if not rest:
                result.append(self._nested(indent, False))
                continue
            # Without its dash, the line is the first one of a value that is indented this far.
            self.lines[self.at][:2] = indent + len(text) - len(rest), rest
            result.append(self.node())
        return result

    # Values.
    def _inline(self, text):
        if text[0] in '[{':
            value, end = self._flow(text, 0)
            if text[end:].strip():
                self.fail('unexpected text behind ] or }')
        elif text[0] in '\'"':
            found = _QUOTED.match(text)
            if found.end() != len(text):
                self.fail('unexpected text behind the quotes')
            value = self._quoted(text)
        else:
            if re.search(r':(?:[ \t]|$)', text) or self._dash(text):
                self.fail('quote the text: it looks like a nested value')
            value = self._plain(text)
        self.at += 1
        return value

    def _quoted(self, text):
        if text[0] == "'":
            return text[1:-1].replace("''", "'")
        try:
            return json.loads(text, strict=False)
        except ValueError:
            return self.fail('unsupported escape in the quoted text')

    def _plain(self, text):
        if text.startswith(_RESERVED):
            self.fail(f'{text[0]} is not supported here')
        if _NOT_A_NUMBER.fullmatch(text):
            self.fail(f'the number {text[:40]} is not supported')
        if text in _WORDS:
            return _WORDS[text]
        if _INTEGER.fullmatch(text):
            if len(text) > 30:
                self.fail('a number is too long')
            return int(text)
        return float(text) if _FLOAT.fullmatch(text) else text

    def _flow(self, text, at):
        """(value, position behind it) of one value inside [ ] or { }."""
        def skip(position):
            while text[position:position + 1] in (' ', '\t'):
                position += 1
            return position

        def scalar(position):
            if text[position:position + 1] in ('"', "'"):
                found = _QUOTED.match(text, position)
                if found:
                    return self._quoted(found[0]), found.end(), True
            found = _FLOW_PLAIN.match(text, position)
            if not found:
                self.fail('expected a value inside [ ] or { }')
            return found[0].strip(), found.end(), False

        if text[at:at + 1] not in ('[', '{'):
            value, at, quoted = scalar(at)
            return (value if quoted else self._plain(value)), at
        is_list = text[at] == '['
        result, close = ([], ']') if is_list else ({}, '}')
        at = skip(at + 1)
        while text[at:at + 1] != close:
            if is_list:
                value, at = self._flow(text, at)
                result.append(value)
            else:
                key, at, quoted = scalar(at)
                at = skip(at)
                if text[at:at + 1] != ':' or not quoted and key.startswith(_RESERVED):
                    self.fail("expected 'key: value' inside { }")
                if key in result:
                    self.fail(f'the key {key[:40]!a} is given twice')
                at = skip(at + 1)
                result[key] = None
                if text[at:at + 1] not in (',', '}'):
                    result[key], at = self._flow(text, at)
            at = skip(at)
            if text[at:at + 1] == ',':
                at = skip(at + 1)
            elif text[at:at + 1] != close:
                self.fail(f"expected ',' or '{close}'")
        return result, at + 1


def parse_yaml(text):
    """The value of a YAML text, for the subset that CamillaDSP configurations use."""
    try:
        return _Yaml(text).read()
    except RecursionError:
        raise DspProfileSafetyDiffError('the values are nested too deeply', 'invalid_yaml') from None


# ---- input ---------------------------------------------------------------------------------------
def _parse_json(text, name):
    def pairs(items):
        result = dict(items)
        if len(result) != len(items):
            raise ValueError('a key is given twice')
        return result

    try:
        return json.loads(text, object_pairs_hook=pairs)
    except (ValueError, RecursionError) as error:
        raise DspProfileSafetyDiffError(f'{name}: not valid JSON ({error})', 'invalid_json') from None


def _read_file(path, name):
    try:
        with open(path, 'rb', opener=lambda file, flags: os.open(file, flags | getattr(os, 'O_NONBLOCK', 0))) as file:
            if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                raise DspProfileSafetyDiffError(f'{name}: not a regular file', 'file_unreadable')
            data = file.read(MAX_INPUT_BYTES + 1)
    except (OSError, ValueError) as error:
        if isinstance(error, DspProfileSafetyDiffError):
            raise
        reason = getattr(error, 'strerror', None) or 'cannot be read'
        raise DspProfileSafetyDiffError(f'{name}: {reason}', 'file_unreadable') from None
    if len(data) > MAX_INPUT_BYTES:
        raise DspProfileSafetyDiffError(f'{name}: larger than {MAX_INPUT_BYTES} bytes', 'invalid_file')
    return data


def _check_plain(root, name):
    """Refuse what a configuration never holds, so that nothing behind this has to expect it."""
    stack = [(root, 1)]
    while stack:
        value, depth = stack.pop()
        if depth > MAX_DEPTH:
            raise DspProfileSafetyDiffError(f'{name}: nested too deeply', 'invalid_config')
        if isinstance(value, dict):
            if any(not isinstance(key, str) for key in value):
                raise DspProfileSafetyDiffError(f'{name}: every key must be text', 'invalid_config')
            stack += [(item, depth + 1) for item in value.values()]
        elif isinstance(value, (list, tuple)):
            stack += [(item, depth + 1) for item in value]
        elif type(value) is int and abs(value) > MAX_WHOLE:
            raise DspProfileSafetyDiffError(f'{name}: a whole number is too large', 'invalid_config')


class _Profile:
    """One configuration with its source and hash."""

    def __init__(self, value, name):
        if isinstance(value, (str, os.PathLike)):
            data = _read_file(value, name)
            self.source, self.file_name = 'file', os.path.basename(os.fsdecode(value))
            try:
                text = data.decode('utf-8-sig')
            except UnicodeDecodeError:
                raise DspProfileSafetyDiffError(f'{name}: not UTF-8 text', 'invalid_file') from None
            value = self._parse(text, name)
        else:
            data, self.source, self.file_name = None, 'dict', None
        if not isinstance(value, dict):
            raise DspProfileSafetyDiffError(f'{name}: must be a mapping of CamillaDSP settings', 'invalid_config')
        _check_plain(value, name)
        try:
            canonical = canonical_json(value)
        except (TypeError, ValueError, RecursionError):
            raise DspProfileSafetyDiffError(f'{name}: holds a value that is not finite or not plain JSON data',
                                            'invalid_config') from None
        self.sha256 = hashlib.sha256(canonical if data is None else data).hexdigest()
        if isinstance(value.get('config'), dict) and not any(
                key in value for key in ('devices', 'filters', 'mixers', 'pipeline')):
            value = value['config']
        self.config = value

    def _parse(self, text, name):
        if self.file_name.lower().endswith('.json'):
            return _parse_json(text, name)
        if text.lstrip()[:1] == '{':        # JSON under another name; a YAML flow mapping looks similar
            try:
                return _parse_json(text, name)
            except DspProfileSafetyDiffError:
                pass
        try:
            return parse_yaml(text)
        except DspProfileSafetyDiffError as error:
            raise DspProfileSafetyDiffError(f'{name}: {error.message}', error.code) from None


def canonical_json(value):
    """The bytes that are hashed for a dict: sorted keys, no blanks, ASCII."""
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('ascii')


def load_config(source):
    """The configuration in a YAML or JSON file, or in a dict."""
    return copy.deepcopy(_Profile(source, 'config').config)


# ---- stated values -------------------------------------------------------------------------------
def _number(value):
    """A float, or None for what is no finite number; dsp_linter reports that as a violation."""
    return float(value) if type(value) in (int, float) and math.isfinite(value) else None


def _table(config, key):
    value = config.get(key)
    return value if isinstance(value, dict) else {}


def _list(value):
    return value if isinstance(value, (list, tuple)) else ()


def _dict(value):
    return value if isinstance(value, dict) else {}


def _gain_db(spec, default=None):
    """The gain of a Gain filter or a mixer source in dB, -inf for silence, or None if it is not stated correctly."""
    value = spec.get('gain')
    value = _number(default if value is None else value)
    if value is None or spec.get('scale') != 'linear':
        return value
    return 20 * math.log10(abs(value)) if value else -math.inf


def _delay_ms(spec):
    value, unit = _number(spec.get('delay')), spec.get('unit')
    rate = spec['samplerate']
    for name, factor in (('ms', 1.0), ('us', 1e-3), ('mm', 1 / dsp_linter.SPEED_OF_SOUND_MPS),
                         ('samples', 1000 / rate)):
        if unit == name or unit is None and name == 'ms':
            return None if value is None else value * factor
    return None


def _filter_facts(name, spec, rate):
    """[(parameter, subject, value)] of the stated values of one filter that have a bound."""
    spec = _dict(spec)
    kind, values = spec.get('type'), _dict(spec.get('parameters'))
    shape = values.get('type')
    boosts, shelves = [], []
    if kind == 'Limiter':
        clip = values.get('clip_limit')
        return [('limiter_clip_limit_dbfs', name, 0.0 if clip is None else _number(clip))]
    if kind == 'Delay':
        return [('delay_ms', name, _delay_ms({**values, 'samplerate': rate}))]
    if kind == 'Gain':
        boosts = [(name, _gain_db(values))]
    elif kind == 'Biquad' and shape in ('Peaking', 'Highshelf', 'Lowshelf', 'HighshelfFO', 'LowshelfFO'):
        boosts = [(name, _number(values.get('gain')))]
        if shape in ('Highshelf', 'Lowshelf'):
            shelves = [(name, _number(values.get('q')))]    # a slope is at most 12 dB, which is a Q of 0.7071
    elif kind == 'BiquadCombo' and shape == 'FivePointPeq':
        boosts = [(f'{name}.g{part}', _number(values.get('g' + part))) for part in ('ls', 'p1', 'p2', 'p3', 'hs')]
        shelves = [(f'{name}.q{part}', _number(values.get('q' + part))) for part in ('ls', 'hs')]
    elif kind == 'BiquadCombo' and shape == 'GraphicEqualizer':
        boosts = [(f'{name}.gains[{index}]', _number(gain)) for index, gain in enumerate(_list(values.get('gains')))]
    elif kind == 'BiquadCombo' and shape == 'Tilt':     # lifts one end by half of what it says
        gain = _number(values.get('gain'))
        boosts = [(name, None if gain is None else abs(gain) / 2)]
    return [('eq_gain_db', *item) for item in boosts if item[1] is not None] \
        + [('shelf_q', *item) for item in shelves if item[1] is not None]


def _mixer_facts(name, spec):
    facts = []
    for row in _list(_dict(spec).get('mapping')):
        row = _dict(row)
        total = 0.0
        for source in _list(row.get('sources')):
            source = _dict(source)
            gain = _gain_db(source, 0.0)
            if gain is not None and source.get('mute') is not True and row.get('mute') is not True:
                total += 10 ** (min(gain, 400.0) / 20)
        facts.append(('mixer_sum_linear', f"{name}, output {row.get('dest')}", total))
    return facts


def _facts(config, rate):
    """{(parameter, subject): value} in the order of the configuration."""
    facts = [fact for name, spec in _table(config, 'filters').items() for fact in _filter_facts(name, spec, rate)]
    facts += [fact for name, spec in _table(config, 'mixers').items() for fact in _mixer_facts(name, spec)]
    return {(parameter, subject): value for parameter, subject, value in facts}


# ---- safety bounds -------------------------------------------------------------------------------
_ORDER = ('limiter_clip_limit_dbfs', 'limiter_ceiling_dbfs', 'tweeter_highpass_hz', 'subsonic_highpass_hz', 'delay_ms',
          'mixer_sum_linear', 'eq_gain_db', 'shelf_q')

_PER_OUTPUT = ('limiter_ceiling_dbfs', 'tweeter_highpass_hz', 'subsonic_highpass_hz')


def _bounds(options):
    """{parameter: (low, high, tolerance, unit)}."""
    subsonic = max(MIN_SUBSONIC_HZ, SUBSONIC_SHARE * (options['port_tuning_hz'] or 0.0))
    return {'limiter_clip_limit_dbfs': (*LIMITER_DBFS, TOLERANCE, 'dBFS'),
            'limiter_ceiling_dbfs': (*LIMITER_DBFS, ROUNDING, 'dBFS'),
            'tweeter_highpass_hz': (MIN_TWEETER_HPF_HZ, None, ROUNDING, 'Hz'),
            'subsonic_highpass_hz': (subsonic, None, ROUNDING, 'Hz'),
            'delay_ms': (*DELAY_MS, TOLERANCE, 'ms'),
            'mixer_sum_linear': (None, MAX_MIXER_SUM, 10 ** (MIXER_TOLERANCE_DB / 20) - 1, ''),
            'eq_gain_db': (None, MAX_BOOST_DB, TOLERANCE, 'dB'), 'shelf_q': (None, MAX_SHELF_Q, TOLERANCE, '')}


def _range_text(low, high, unit):
    text = (f'at least {low:.6g}' if high is None else f'at most {high:.6g}' if low is None
            else f'from {low:g} to {high:g}')
    return f'{text} {unit}'.strip()


def _output_facts(lints):
    """The protection of every output, from the lint reports of the baseline and the candidate."""
    rows = [{row['channel']: row for row in lint['channels']} for lint in lints]
    roles = {role: sorted({index for table in rows for index, row in table.items() if row['role'] == role})
             for role in ('tweeter', 'ported_sub')}
    result = []
    for table in rows:
        facts = {('limiter_ceiling_dbfs', f'output {index}'): row['limiter_ceiling_db'] for index, row in table.items()}
        for role, parameter in (('tweeter', 'tweeter_highpass_hz'), ('ported_sub', 'subsonic_highpass_hz')):
            facts.update({(parameter, f'output {index}'): table[index]['highpass_hz']
                          for index in roles[role] if index in table})
        result.append(facts)
    return result


def _tidy(value, digits=4):
    return None if value is None or not math.isfinite(value) else round(value, digits) + 0.0  # no -0.0


def _safety_parameters(old, new, options, evaluated=True):
    """One row per bounded value. A None in the candidate means that it is gone or not usable.

    ``evaluated`` is false if dsp_linter could not follow the candidate to its outputs: their protection is then
    unknown.
    """
    bounds, rows = _bounds(options), []
    # Filters keep the order of the configuration, so equal inputs give equal reports.
    for key in sorted({**old, **new}, key=lambda item: _ORDER.index(item[0])):
        parameter, subject = key
        low, high, tolerance, unit = bounds[parameter]
        before, after = old.get(key), new.get(key)
        limits = _range_text(low, high, unit)
        if key not in new and not evaluated and subject.startswith('output ') and parameter in _PER_OUTPUT:
            status, message = 'fail', f'{parameter} of {subject}: cannot be verified; it must be {limits}.'
        elif key not in new:
            status, message = 'pass', f'{parameter} of {subject}: no longer in the candidate.'
        elif after is None:
            state = 'removed' if before is not None else 'missing or not a usable value'
            status, message = 'fail', f'{parameter} of {subject}: {state}; it must be {limits}.'
        else:
            good = (low is None or after >= low - tolerance) and (high is None or after <= high + tolerance)
            shown = 'silent' if after == -math.inf else f'{after:.6g} {unit}'.strip()
            status = 'pass' if good else 'fail'
            message = f"{parameter} of {subject}: {shown} is {'within' if good else 'outside'} the bound: {limits}."
        both = before is not None and after is not None
        rows.append({'parameter': parameter, 'subject': subject, 'unit': unit or None, 'baseline': _tidy(before, 6),
                     'candidate': _tidy(after, 6), 'delta': _tidy(after - before, 6) if both else None,
                     'min': low, 'max': high, 'status': status, 'message': message})
    return rows


def _limiter_changes(old, new):
    """Texts for every limiter threshold that is not what it was."""
    texts = []
    for key in new:
        if not key[0].startswith('limiter') or key not in old or new[key] is None:
            continue
        before, after = old[key], new[key]
        if before is None:
            texts.append(f'{key[0]} of {key[1]}: added at {after:g} dBFS.')
        elif abs(after - before) > TOLERANCE:
            texts.append(f"{key[0]} of {key[1]}: {'loosened' if after > before else 'tightened'} from {before:g} to "
                         f'{after:g} dBFS.')
    return texts


# ---- response ------------------------------------------------------------------------------------
def _regular_grid():
    count = math.ceil(math.log2(BAND_HZ[1] / BAND_HZ[0]) * POINTS_PER_OCTAVE)
    inner = [BAND_HZ[0] * (BAND_HZ[1] / BAND_HZ[0]) ** (index / count) for index in range(1, count)]
    return (BAND_HZ[0], *inner, BAND_HZ[1])


GRID_HZ = _regular_grid()


def _corners(config):
    """The frequencies of all filters: a narrow notch can lie between two points of the regular grid."""
    found = set()
    for spec in _table(config, 'filters').values():
        for key, value in _dict(_dict(spec).get('parameters')).items():
            if key.startswith('f') and (number := _number(value)) is not None:
                found.add(number)
    return found


def transfer_function(config, frequencies_hz, *, sample_rate_hz=dsp_linter.DEFAULT_SAMPLE_RATE_HZ):
    """({output: (label, magnitudes in dB, phases in degrees)}, whether everything could be evaluated).

    From the exact digital coefficients, through ``dsp_linter.analyze_chain_response``. A phase is None without signal.
    """
    points, result, complete = list(frequencies_hz), {}, True
    try:
        for start in range(0, len(points), dsp_linter.MAX_FREQUENCIES):
            report = dsp_linter.analyze_chain_response(
                config, sample_rate_hz=sample_rate_hz,
                frequencies_hz=points[start:start + dsp_linter.MAX_FREQUENCIES])
            complete = complete and report['complete']
            for row in report['channels']:
                _, levels, phases = result.setdefault(row['channel'], (row['label'], [], []))
                levels += row['magnitude_db']
                phases += row['phase_deg']
    except dsp_linter.DspLinterError as error:
        raise DspProfileSafetyDiffError(error.message, error.code) from None
    return result, complete


def _extremes(points, deltas):
    """The largest rise and fall; 0 without a frequency if there is none."""
    top, low = max(deltas), min(deltas)
    return {'max_positive_delta_db': _tidy(max(top, 0.0)),
            'max_positive_hz': _tidy(points[deltas.index(top)]) if top > 0 else None,
            'max_negative_delta_db': _tidy(min(low, 0.0)),
            'max_negative_hz': _tidy(points[deltas.index(low)]) if low < 0 else None}


def _band_rows(points, deltas):
    rows = {}
    for name, low, high in BANDS:
        inside = [index for index, point in enumerate(points) if low <= point <= high]
        if not inside:                      # above half of a low sample rate
            rows[name] = None
            continue
        regular = [deltas[index] for index in inside if points[index] in _GRID_SET]
        by_point = dict(zip(points, deltas))
        rows[name] = {'low_hz': low, 'high_hz': high,
                      **_extremes([points[index] for index in inside], [deltas[index] for index in inside]),
                      'mean_delta_db': _tidy(math.fsum(regular) / len(regular)) if regular else None,
                      'delta_at_low_edge_db': _tidy(by_point.get(low)),
                      'delta_at_high_edge_db': _tidy(by_point.get(high))}
    return rows


_GRID_SET = frozenset(GRID_HZ)


def _spectral(baseline, candidate, rates, sample_rate_hz):
    """The change of the response of every output, or why there is none."""
    empty = {'available': False, 'complete': False, 'reason': None, 'grid': None, 'channels': [], 'bands': {},
             'max_positive_delta_db': None, 'max_negative_delta_db': None, 'max_abs_delta_db': None,
             'headroom_delta_db': None}
    top = min(BAND_HZ[1], dsp_linter.SWEEP_HIGH_SHARE * min(rates))
    points = sorted(point for point in {*GRID_HZ, *NAMED_HZ, *_corners(baseline), *_corners(candidate)}
                    if BAND_HZ[0] <= point <= top)
    curves, complete = [], True
    for name, config in (('baseline', baseline), ('candidate', candidate)):
        try:
            curve, whole = transfer_function(config, points, sample_rate_hz=sample_rate_hz)
        except DspProfileSafetyDiffError as error:
            return {**empty, 'reason': f'The {name} has no transfer function: {error.message}'}
        curves.append(curve)
        complete = complete and whole
    silent = None, [FLOOR_DB] * len(points), [None] * len(points)
    channels = []
    for index in sorted({*curves[0], *curves[1]}):
        (old_label, old, old_phase), (new_label, new, new_phase) = (curve.get(index, silent) for curve in curves)
        old, new = ([max(level, FLOOR_DB) for level in levels] for levels in (old, new))
        deltas = [after - before for before, after in zip(old, new)]
        at = {point: position for position, point in enumerate(points)}
        regular = [delta for point, delta in zip(points, deltas) if point in _GRID_SET]
        channels.append({
            'channel': index, 'label': new_label or old_label, 'routed_baseline': index in curves[0],
            'routed_candidate': index in curves[1], **_extremes(points, deltas),
            'mean_delta_db': _tidy(math.fsum(regular) / len(regular)),
            'peak_gain_baseline_db': _tidy(max(old)), 'peak_gain_candidate_db': _tidy(max(new)),
            'headroom_delta_db': _tidy(max(old) - max(new)), 'bands': _band_rows(points, deltas),
            'response': [{'freq_hz': point, 'baseline_db': _tidy(old[at[point]]), 'candidate_db': _tidy(new[at[point]]),
                          'delta_db': _tidy(deltas[at[point]]), 'baseline_phase_deg': old_phase[at[point]],
                          'candidate_phase_deg': new_phase[at[point]]} for point in NAMED_HZ if point in at]})
    rise = max(row['max_positive_delta_db'] for row in channels)
    fall = min(row['max_negative_delta_db'] for row in channels)
    bands = {}
    for name, *_ in BANDS:
        rows = [row['bands'][name] for row in channels if row['bands'][name]]
        bands[name] = {'max_positive_delta_db': max(row['max_positive_delta_db'] for row in rows),
                       'max_negative_delta_db': min(row['max_negative_delta_db'] for row in rows)} if rows else None
    return {'available': True, 'complete': complete,
            'reason': None if complete else 'Some filters cannot be evaluated and were counted as a gain of 1.',
            'grid': {'low_hz': BAND_HZ[0], 'high_hz': _tidy(points[-1]), 'points': len(points),
                     'points_per_octave': POINTS_PER_OCTAVE, 'floor_db': FLOOR_DB},
            'channels': channels, 'bands': bands, 'max_positive_delta_db': rise, 'max_negative_delta_db': fall,
            'max_abs_delta_db': max(rise, -fall),
            'headroom_delta_db': _tidy(max(row['peak_gain_baseline_db'] for row in channels)
                                       - max(row['peak_gain_candidate_db'] for row in channels))}


# ---- latency and changed keys --------------------------------------------------------------------
def _timing(config, name, sample_rate_hz):
    """(chunksize, whether it is stated, sample rate, latency in ms)."""
    devices = _table(config, 'devices')
    chunk, rate = devices.get('chunksize'), devices.get('samplerate')
    stated = chunk is not None
    chunk, rate = (chunk if stated else DEFAULT_CHUNKSIZE), (sample_rate_hz if rate is None else rate)
    low, high = dsp_linter.SAMPLE_RATE_HZ
    if type(chunk) is not int or not 1 <= chunk <= MAX_CHUNKSIZE:
        raise DspProfileSafetyDiffError(f'{name}: devices.chunksize must be a whole number from 1 to {MAX_CHUNKSIZE}',
                                        'invalid_config')
    if type(rate) is not int or not low <= rate <= high:
        raise DspProfileSafetyDiffError(f'{name}: devices.samplerate must be a whole number from {low} to {high}',
                                        'invalid_config')
    return {'chunksize': chunk, 'chunksize_stated': stated, 'sample_rate_hz': rate,
            'latency_ms': 1000 * chunk / rate}


def _flat(value, prefix=''):
    """{dotted path: value}; a list is one value."""
    if not isinstance(value, dict) or not value:
        return {prefix: value}
    result = {}
    for key, item in value.items():
        result.update(_flat(item, f'{prefix}.{key}' if prefix else str(key)))
    return result


def _key_changes(old, new):
    rows = []
    for key in sorted({*old, *new}):
        if key not in old:
            rows.append({'key': key, 'change': 'added', 'before': None, 'after': new[key]})
        elif key not in new:
            rows.append({'key': key, 'change': 'removed', 'before': old[key], 'after': None})
        elif old[key] != new[key]:
            rows.append({'key': key, 'change': 'modified', 'before': old[key], 'after': new[key]})
    return rows


def _changes(baseline, candidate):
    """Every added, removed or modified key with its value before and after."""
    result = {}
    for part in ('filters', 'mixers', 'devices'):
        tables = _table(baseline, part), _table(candidate, part)
        if part == 'devices':
            tables = [_flat(table) if table else {} for table in tables]
        result[part] = _key_changes(*tables)
        for row in result[part]:
            if row['change'] == 'modified' and part != 'devices':
                row['fields'] = _key_changes(_flat(row['before']), _flat(row['after']))
    rest = [{key: value for key, value in config.items() if key not in ('filters', 'mixers', 'devices')}
            for config in (baseline, candidate)]
    result['other'] = _key_changes(*rest)   # the pipeline, processors, title and description
    return copy.deepcopy(result)


# ---- manifest ------------------------------------------------------------------------------------
def _manifest(baseline, candidate, changes, verdict, baseline_unsafe):
    keys = {part: {change: [row['key'] for row in rows if row['change'] == change]
                   for change in ('added', 'removed', 'modified')} for part, rows in changes.items()}

    def described(profile):
        return {'source': profile.source, 'file_name': profile.file_name, 'sha256': profile.sha256,
                'hash_of': 'file bytes' if profile.source == 'file' else 'canonical JSON'}

    steps = ['Before applying: store an unchanged copy of the baseline file outside the active configuration '
             'directory, together with this manifest.']
    if verdict == REFUSE:
        steps.append('The candidate was refused: do not apply it. The next steps are for the case that it is already '
                     'active.')
    steps += ['Stop playback and turn the amplifiers down.',
              'Restore the baseline over the active configuration file.',
              f'Verify that the SHA-256 of the restored {described(baseline)["hash_of"]} is {baseline.sha256}.',
              'Lint the restored configuration again with garage_audio.dsp_linter and the same speaker options.']
    if baseline_unsafe:
        steps.append('WARNING: the baseline itself has safety violations. Correct them before it is used again.')
    steps += ['Reload the configuration or restart the CamillaDSP service in the usual way of the installation.',
              'Start at a low volume, check every output, and only then return to the normal level.']
    body = {'schema_version': SCHEMA_VERSION, 'verdict': verdict, 'baseline': described(baseline),
            'candidate': described(candidate), 'identical': baseline.sha256 == candidate.sha256,
            'baseline_passes_safety': not baseline_unsafe, 'changed_keys': keys,
            'rollback_steps': [f'{number}. {step}' for number, step in enumerate(steps, 1)]}
    return {**body, 'manifest_sha256': hashlib.sha256(canonical_json(body)).hexdigest()}


# ---- comparison ----------------------------------------------------------------------------------
def _notes(old, new, options, lints, timing, spectral):
    """What a person should know although it does not change the verdict."""
    notes = [f'Lint warning of the candidate: {text}' for text in lints[1]['warnings']]
    if options['port_tuning_hz'] is not None and options['ported_sub_channels'] is None:
        notes.append('port_tuning_hz was given without a ported sub channel, so no subsonic high-pass was checked.')
    if options['speaker_mode'] != 'biamp' and options['tweeter_channels'] is None:
        notes.append('No tweeter output was declared, so no tweeter high-pass was checked.')
    if timing[0]['sample_rate_hz'] != timing[1]['sample_rate_hz']:
        notes.append('The sample rate changes: check that the devices support the new one.')
    if any(not item['chunksize_stated'] for item in timing):
        notes.append(f'devices.chunksize is missing and was taken as {DEFAULT_CHUNKSIZE}.')
    if any(row['delay_ms'] is not None and row['delay_ms'] > DELAY_MS[1] + TOLERANCE for row in lints[1]['channels']):
        notes.append(f'The delays of one output add up to more than {DELAY_MS[1]:g} ms.')
    for part, key in (('capture', 'capture'), ('playback', 'playback')):
        if _table(old, 'devices').get(key) != _table(new, 'devices').get(key):
            notes.append(f'The {part} device settings change: check the wiring and the channel order.')
    if old.get('mixers') != new.get('mixers') or old.get('pipeline') != new.get('pipeline'):
        notes.append('The routing or the filter chain changes: the response does not show swapped channels or an '
                     'inverted polarity.')
    if spectral['reason']:
        notes.append(spectral['reason'])
    return notes


def compare_profiles(baseline, candidate, *, speaker_mode=None, tweeter_channels=None, ported_sub_channels=None,
                     port_tuning_hz=None, sample_rate_hz=dsp_linter.DEFAULT_SAMPLE_RATE_HZ):
    """The full report for replacing ``baseline`` by ``candidate``; each is a path or a dict.

    Channels are the indexes of the outputs, from 0. ``sample_rate_hz`` is for a configuration that states none.
    """
    if speaker_mode is not None and speaker_mode not in SPEAKER_MODES:
        raise DspProfileSafetyDiffError(f"speaker_mode: must be one of {', '.join(SPEAKER_MODES)}")
    old, new = _Profile(baseline, 'baseline'), _Profile(candidate, 'candidate')
    options = {'speaker_mode': speaker_mode, 'tweeter_channels': tweeter_channels,
               'ported_sub_channels': ported_sub_channels, 'port_tuning_hz': port_tuning_hz,
               'sample_rate_hz': sample_rate_hz}
    try:
        lints = [dsp_linter.lint_dsp_config(profile.config, **options) for profile in (old, new)]
    except dsp_linter.DspLinterError as error:
        raise DspProfileSafetyDiffError(error.message, error.code) from None
    options = {key: lints[0]['inputs'][key] for key in options}     # as dsp_linter normalized them
    timing = [_timing(profile.config, name, sample_rate_hz)
              for profile, name in ((old, 'baseline'), (new, 'candidate'))]
    rates = [item['sample_rate_hz'] for item in timing]
    latency_delta = timing[1]['latency_ms'] - timing[0]['latency_ms']

    facts = [{**_facts(profile.config, rate), **outputs}
             for profile, rate, outputs in zip((old, new), rates, _output_facts(lints))]
    parameters = _safety_parameters(*facts, options, bool(lints[1]['channels']))
    broken = [row['message'] for row in parameters if row['status'] == 'fail']
    baseline_broken = [row for row in _safety_parameters({}, facts[0], options) if row['status'] == 'fail']
    limiter_changes = _limiter_changes(*facts)
    spectral = _spectral(old.config, new.config, rates, sample_rate_hz)

    refusals = broken + [f'dsp_linter: {text}' for text in lints[1]['violations']]
    cautions = []
    if not spectral['available'] or not spectral['complete']:
        cautions.append('The change of the frequency response cannot be verified.')
    if spectral['available'] and spectral['max_abs_delta_db'] >= CAUTION_DELTA_DB:
        cautions.append(f"The response changes by up to {spectral['max_abs_delta_db']:.2f} dB; from "
                        f'{CAUTION_DELTA_DB:g} dB on this needs caution.')
    if abs(latency_delta) >= CAUTION_LATENCY_MS - TOLERANCE:
        cautions.append(f'The latency changes by {latency_delta:+.2f} ms; from {CAUTION_LATENCY_MS:g} ms on this needs '
                        'caution.')
    cautions += limiter_changes
    if refusals:
        verdict, reasons = REFUSE, refusals
    elif cautions:
        verdict, reasons = CAUTION, cautions
    else:
        verdict, reasons = SAFE, [
            'The candidate passes dsp_linter and every safety bound.',
            f"The response changes by at most {spectral['max_abs_delta_db']:.2f} dB, the latency by "
            f'{latency_delta:+.2f} ms, and no limiter threshold changes.']
    changes = _changes(old.config, new.config)
    baseline_unsafe = bool(baseline_broken or lints[0]['violations'])
    return {
        'schema_version': SCHEMA_VERSION, 'ok': verdict != REFUSE, 'verdict': verdict,
        'exit_code': EXIT_CODES[verdict], 'applied': False, 'live_sound_changed': False, 'reasons': reasons,
        'notes': _notes(old.config, new.config, options, lints, timing, spectral), 'inputs': options,
        'lint': {name: {'verdict': lint['verdict'], 'violation_count': len(lint['violations']),
                        'warning_count': len(lint['warnings']), 'violations': lint['violations'],
                        'warnings': lint['warnings']} for name, lint in zip(('baseline', 'candidate'), lints)},
        'spectral': spectral,
        'latency': {'baseline': {**timing[0], 'latency_ms': _tidy(timing[0]['latency_ms'], 6)},
                    'candidate': {**timing[1], 'latency_ms': _tidy(timing[1]['latency_ms'], 6)},
                    'delta_ms': _tidy(latency_delta, 6)},
        'safety': {'bounds_satisfied': not broken, 'violation_count': len(broken),
                   'limiter_threshold_changed': bool(limiter_changes), 'parameters': parameters},
        'changes': changes,
        'rollback_manifest': _manifest(old, new, changes, verdict, baseline_unsafe), 'safety_note': SAFETY_NOTE}


# ---- presets -------------------------------------------------------------------------------------
def _biquad(kind, freq, q, gain):
    return {'type': 'Biquad', 'parameters': {'type': kind, 'freq': freq, 'q': q, 'gain': gain}}


def _combo(kind, freq, order=4):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': order}}


def _limiter(clip=-1.0):
    return {'type': 'Limiter', 'parameters': {'clip_limit': clip, 'soft_clip': True}}


def _devices(outputs, chunksize):
    def device(channels, name):
        return {'type': 'Alsa', 'channels': channels, 'device': name, 'format': 'S32_LE'}

    return {'samplerate': 48000, 'chunksize': chunksize, 'capture': device(2, 'hw:CAPTURE_PLACEHOLDER'),
            'playback': device(outputs, 'hw:PLAYBACK_PLACEHOLDER')}


def _stereo(filters, chunksize=1024):
    """Two full-range speakers; the filters are applied in their order."""
    return {'devices': _devices(2, chunksize), 'filters': filters,
            'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': list(filters)}]}


def _biamp(tweeter_hz=2000, protected=True):
    """Tweeters on outputs 0 and 1, woofers on 2 and 3."""
    filters = {'tweeter_highpass': _combo('LinkwitzRileyHighpass', tweeter_hz),
               'woofer_lowpass': _combo('LinkwitzRileyLowpass', 2000),
               'tweeter_align': {'type': 'Delay', 'parameters': {'delay': 0.15, 'unit': 'ms'}},
               'output_limiter': _limiter()}
    tweeter = ['tweeter_highpass', 'tweeter_align', 'output_limiter']
    if not protected:
        del filters['tweeter_highpass'], tweeter[0]
    mapping = [{'dest': dest, 'sources': [{'channel': dest % 2, 'gain': 0.0}]} for dest in range(4)]
    return {'devices': _devices(4, 1024), 'filters': filters,
            'mixers': {'split': {'channels': {'in': 2, 'out': 4}, 'mapping': mapping}},
            'pipeline': [{'type': 'Mixer', 'name': 'split'},
                         {'type': 'Filter', 'channels': [0, 1], 'names': tweeter},
                         {'type': 'Filter', 'channels': [2, 3], 'names': ['woofer_lowpass', 'output_limiter']}]}


def _workshop(bass=-2.0, treble=-1.0, limiter=True):
    filters = {'rumble_highpass': _combo('ButterworthHighpass', 35, 2),
               'room_mode': _biquad('Peaking', 63, 2.0, bass),
               'treble_shelf': _biquad('Highshelf', 6000, 0.7, treble)}
    return _stereo({**filters, 'output_limiter': _limiter()} if limiter else filters)


def _door(bass, chunksize):
    return _stereo({'rumble_highpass': _combo('ButterworthHighpass', 35, 2),
                    'door_resonance': _biquad('Peaking', 50, 1.4, bass), 'output_limiter': _limiter()}, chunksize)


_BIAMP_OPTIONS = {'speaker_mode': 'biamp', 'tweeter_channels': [0, 1]}
PRESETS = {
    'workshop_to_warm_evening_safe': {
        'description': 'from a bright workshop profile to a warmer one: slightly deeper cuts',
        'baseline': _workshop(), 'candidate': _workshop(-3.0, -2.5), 'options': {'speaker_mode': 'stereo'}},
    'door_closed_to_door_open_caution': {
        'description': 'the open door takes away the bass build-up: a smaller cut and a larger chunk',
        'baseline': _door(-6.0, 1024), 'candidate': _door(-1.5, 2048), 'options': {'speaker_mode': 'stereo'}},
    'biamp_tweeter_crossover_shift_safe': {
        'description': 'active two-way speakers: the tweeter high-pass moves from 2000 to 2100 Hz',
        'baseline': _biamp(), 'candidate': _biamp(2100), 'options': _BIAMP_OPTIONS},
    'unsafe_candidate_positive_boost': {
        'description': 'a bass boost of 4 dB instead of a cut',
        'baseline': _workshop(), 'candidate': _workshop(4.0), 'options': {'speaker_mode': 'stereo'}},
    'unsafe_candidate_tweeter_hpf_removed': {
        'description': 'active two-way speakers: the high-pass that protects the tweeters is gone',
        'baseline': _biamp(), 'candidate': _biamp(protected=False), 'options': _BIAMP_OPTIONS},
    'unsafe_candidate_limiter_removed': {
        'description': 'the limiter at the end of the chain is gone',
        'baseline': _workshop(), 'candidate': _workshop(limiter=False), 'options': {'speaker_mode': 'stereo'}},
}


def get_preset(name):
    """A copy of a preset: description, baseline, candidate and options."""
    if not isinstance(name, str) or name not in PRESETS:
        raise DspProfileSafetyDiffError(f"unknown preset; available: {', '.join(PRESETS)}", 'unknown_preset')
    return copy.deepcopy(PRESETS[name])


def run_preset(name):
    """The report of a preset."""
    preset = get_preset(name)
    return {'preset': name, 'description': preset['description'],
            **compare_profiles(preset['baseline'], preset['candidate'], **preset['options'])}


# ---- command line --------------------------------------------------------------------------------
class _Parser(argparse.ArgumentParser):
    """An argument parser whose errors are refusals like all others."""

    def __init__(self, **options):
        super().__init__(allow_abbrev=False, **options)

    def error(self, message):
        raise DspProfileSafetyDiffError(message, 'invalid_option')


def _parser():
    parser = _Parser(prog=PROG, description='Compare two CamillaDSP configurations before one is applied. Read-only.',
                     epilog='Exit status: 0 SAFE_TO_APPLY or APPLY_WITH_CAUTION; 2 REFUSE_UNSAFE or invalid input.')
    commands = parser.add_subparsers(dest='command', required=True)
    compare = commands.add_parser('compare', help='compare two YAML or JSON files')
    compare.add_argument('baseline', metavar='BASELINE', help='the configuration in use')
    compare.add_argument('candidate', metavar='CANDIDATE', help='the configuration to check')
    compare.add_argument('--speaker-mode', choices=SPEAKER_MODES)
    compare.add_argument('--tweeter-channel', type=int, nargs='+', action='extend', metavar='N',
                         help='outputs that feed a tweeter, from 0')
    compare.add_argument('--ported-sub-channel', type=int, nargs='+', action='extend', metavar='N',
                         help='outputs that feed a ported subwoofer, from 0')
    compare.add_argument('--port-tuning-hz', type=float, metavar='F', help='the tuning of the port')
    compare.add_argument('--sample-rate-hz', type=int, metavar='R', default=dsp_linter.DEFAULT_SAMPLE_RATE_HZ,
                         help='for a configuration that states none (default: %(default)s)')
    preset = commands.add_parser('preset', help='run an embedded example')
    preset.add_argument('name', metavar='NAME')
    for command in (compare, preset):
        command.add_argument('--manifest', action='store_true',
                             help='print only the rollback manifest, as JSON; --json includes it anyway')
    for command in (compare, preset, commands.add_parser('presets', help='list the embedded examples')):
        command.add_argument('--json', action='store_true', help='print JSON')
    return parser


def _signed(value):
    return 'n/a' if value is None else f'{value:+.2f}'


def render_text(report):
    """The report for a person."""
    spectral, latency, manifest = report['spectral'], report['latency'], report['rollback_manifest']
    lines = [f"Verdict: {report['verdict']} (exit {report['exit_code']})",
             *(f'  - {text}' for text in report['reasons'])]
    lines.append('Lint:    ' + '; '.join(
        f"{name} {item['verdict']}, {item['violation_count']} violations, {item['warning_count']} warnings"
        for name, item in report['lint'].items()))
    if spectral['available']:
        lines.append(f"Delta:   {_signed(spectral['max_positive_delta_db'])} / "
                     f"{_signed(spectral['max_negative_delta_db'])} dB at most, headroom "
                     f"{_signed(spectral['headroom_delta_db'])} dB")
        lines.append('  output  ' + ''.join(f'{name:>16}' for name, *_ in BANDS))
        for row in spectral['channels']:
            cells = ['n/a' if band is None else f"{_signed(band['max_positive_delta_db'])}/"
                     f"{_signed(band['max_negative_delta_db'])}" for band in row['bands'].values()]
            lines.append(f"  {row['channel']:<8}" + ''.join(f'{cell:>16}' for cell in cells))
    lines.append(f"Latency: {latency['baseline']['latency_ms']:.2f} -> {latency['candidate']['latency_ms']:.2f} ms "
                 f"({latency['delta_ms']:+.2f} ms)")
    rows = report['safety']['parameters']
    lines.append(f"Bounds:  {len(rows) - report['safety']['violation_count']} of {len(rows)} pass")
    for part, items in report['changes'].items():
        for row in items:
            fields = '; '.join(f"{item['key']}: {json.dumps(item['before'])} -> {json.dumps(item['after'])}"
                               for item in row.get('fields', [row] if part == 'devices' else ()))
            lines.append(f"Changed: {part} {row['key']} {row['change']}" + (f' ({fields})' if fields else ''))
    lines += [f'Note:    {text}' for text in report['notes']]
    lines += [f"Baseline SHA-256:  {manifest['baseline']['sha256']}",
              f"Candidate SHA-256: {manifest['candidate']['sha256']}", report['safety_note']]
    return '\n'.join(lines)


def _run(options):
    """(text for the standard output, exit status)."""
    def dump(value):
        return json.dumps(value, indent=2, allow_nan=False)

    if options.command == 'presets':
        rows = [{'name': name, 'verdict': run_preset(name)['verdict'], 'description': item['description']}
                for name, item in PRESETS.items()]
        if options.json:
            return dump({'schema_version': SCHEMA_VERSION, 'presets': rows}), 0
        return '\n'.join(f"{row['name']:<37} {row['verdict']:<18}  {row['description']}" for row in rows), 0
    if options.command == 'preset':
        report = run_preset(options.name)
    else:
        report = compare_profiles(
            options.baseline, options.candidate, speaker_mode=options.speaker_mode,
            tweeter_channels=options.tweeter_channel, ported_sub_channels=options.ported_sub_channel,
            port_tuning_hz=options.port_tuning_hz, sample_rate_hz=options.sample_rate_hz)
    text = (dump(report) if options.json else dump(report['rollback_manifest']) if options.manifest
            else render_text(report))
    return text, report['exit_code']


def _write(stream, text):
    """Print and flush. A closed pipe is not an error; the null device then keeps the exit silent."""
    try:
        stream.write(text + '\n')
        stream.flush()
    except BrokenPipeError:
        null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null, stream.fileno())
        os.close(null)


def main(argv=None):
    """0 for SAFE_TO_APPLY and APPLY_WITH_CAUTION, 2 for REFUSE_UNSAFE and for invalid input."""
    arguments = sys.argv[1:] if argv is None else list(argv)
    try:
        text, status = _run(_parser().parse_args(arguments))
    except DspProfileSafetyDiffError as error:  # on stdout with --json, so that a caller can always parse it
        _write(sys.stdout if '--json' in arguments else sys.stderr, json.dumps(error_payload(error), indent=2))
        return 2
    _write(sys.stdout, text)
    return status


if __name__ == '__main__':
    sys.exit(main())
