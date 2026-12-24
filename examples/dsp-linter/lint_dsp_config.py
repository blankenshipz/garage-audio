#!/usr/bin/env python3
"""DSP Config Audit: is a CamillaDSP configuration safe for the speakers behind it?

Read-only and standard library only: no network, no file writes, no audio, and nothing is applied. Every check is that
of garage_audio.dsp_linter; this script only reads the configuration, also as YAML, and shows the result.

  python3 examples/dsp-linter/lint_dsp_config.py --list-presets
  python3 examples/dsp-linter/lint_dsp_config.py --preset positive-eq-boost-fail
  python3 examples/dsp-linter/lint_dsp_config.py --config active.yml --speaker-mode biamp --tweeter-channel 0 --json
  python3 examples/dsp-linter/lint_dsp_config.py --config - < config.json

Presets, which are examples and not your system. The options of a preset can be replaced on the command line:

* safe-2p1-garage (default): PASS. Two speakers from 80 Hz and a sealed subwoofer, only cuts, a limiter last.
* biamp-tweeter-safe: PASS. Active two-way speakers, with named tweeters behind a Linkwitz-Riley high-pass at 2000 Hz.
* ported-sub-safe: PASS. 2.1 with a ported subwoofer, tuned to 30 Hz, and a Butterworth high-pass at 25 Hz.
* covered-boost-warn: WARN. A boost of 3 dB that 6 dB of headroom covers.
* positive-eq-boost-fail: FAIL. A bass boost of 6 dB without headroom.
* missing-tweeter-hpf-fail: FAIL. Tweeters without a high-pass.
* missing-limiter-fail: FAIL. A subwoofer output without a limiter.
* missing-subsonic-fail: FAIL. A ported subwoofer without a subsonic high-pass.
* negative-delay-fail: FAIL. A delay below zero.

Name the speakers. The linter cannot see what is connected: without --tweeter-channel and --ported-sub-channel it skips
the high-pass checks, and says so. A channel is the number of an output from 0, or its label in the last mixer.

Files. A name that ends in .json is read as JSON, one in .yml or .yaml as YAML; anything else, and the standard input,
as JSON if it is valid JSON and otherwise as YAML. The YAML reader knows what CamillaDSP configurations use: block and
flow mappings and sequences, quoted and plain text on one line, comments, numbers, true, false and null. It refuses
anchors, aliases, tags, block text (| and >), text over several lines and several documents instead of guessing. As in
CamillaDSP, yes, no, on and off are text. A key that is given twice is refused, in JSON too.

Exit status: 0 for PASS or WARN; 1 for FAIL; 2 for an invalid option or a file that cannot be read or parsed, with one
line on stderr. A pass is not a permission to play loud: the linter does not know the drivers, the amplifier or the
volume.
"""
import argparse
import json
import math
import os
from pathlib import Path
import re
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import dsp_linter  # noqa: E402

SCHEMA_VERSION = 1
MAX_INPUT_BYTES = dsp_linter.MAX_INPUT_BYTES
MAX_DEPTH = 64
DEFAULT_PRESET = 'safe-2p1-garage'


class InputError(ValueError):
    """An option or a file that cannot be used."""


# ---- presets -------------------------------------------------------------------------------------
def biquad(kind, freq, q, gain):
    return {'type': 'Biquad', 'parameters': {'type': kind, 'freq': freq, 'q': q, 'gain': gain}}


def combo(kind, freq):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': 4}}


def gain_filter(gain):
    return {'type': 'Gain', 'parameters': {'gain': gain}}


def delay_filter(delay):
    return {'type': 'Delay', 'parameters': {'delay': delay, 'unit': 'ms'}}


LIMITER = {'type': 'Limiter', 'parameters': {'clip_limit': -0.5, 'soft_clip': True}}


def configuration(filters, chains, routes=None):
    """A stereo CamillaDSP configuration. ``chains`` has the filter names of every output, and ``routes`` the label and
    the sources (capture channel, gain in dB) of every output of a mixer before them."""
    config = {
        'devices': {
            'samplerate': 48000, 'chunksize': 1024,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': len(chains), 'device': 'hw:PLAYBACK_PLACEHOLDER',
                         'format': 'S32_LE'}},
        'filters': {**filters, 'output_limiter': LIMITER},
        'pipeline': [{'type': 'Filter', 'channels': [index], 'names': names} for index, names in enumerate(chains)]}
    if routes:
        config['mixers'] = {'split': {
            'channels': {'in': 2, 'out': len(routes)}, 'labels': [label for label, _ in routes],
            'mapping': [{'dest': index, 'sources': [{'channel': channel, 'gain': gain} for channel, gain in sources]}
                        for index, (_, sources) in enumerate(routes)]}}
        config['pipeline'].insert(0, {'type': 'Mixer', 'name': 'split'})
    return config


LEFT, RIGHT = [(0, 0.0)], [(1, 0.0)]
MONO = [(0, -6.02), (1, -6.02)]             # the same bass in both channels adds up to 0 dB
ROUTES_2P1 = [('main_left', LEFT), ('main_right', RIGHT), ('sub', MONO)]
ROUTES_BIAMP = [('tweeter_left', LEFT), ('tweeter_right', RIGHT), ('woofer_left', LEFT), ('woofer_right', RIGHT)]
FILTERS_2P1 = {
    'main_highpass': combo('LinkwitzRileyHighpass', 80), 'main_peq': biquad('Peaking', 125, 4.0, -3.0),
    'sub_lowpass': combo('LinkwitzRileyLowpass', 80), 'sub_peq': biquad('Peaking', 42, 5.0, -4.0)}
MAIN_CHAIN = ['main_highpass', 'main_peq', 'output_limiter']
SUB_CHAIN = ['sub_lowpass', 'sub_peq', 'output_limiter']
FILTERS_BIAMP = {
    'tweeter_highpass': combo('LinkwitzRileyHighpass', 2000), 'woofer_lowpass': combo('LinkwitzRileyLowpass', 2000),
    'woofer_peq': biquad('Peaking', 180, 3.0, -2.5)}
WOOFER_CHAIN = ['woofer_lowpass', 'woofer_peq', 'output_limiter']
BIAMP = {'speaker_mode': 'biamp', 'tweeter_channels': ['tweeter_left', 'tweeter_right']}
PORTED = {'speaker_mode': '2.1', 'ported_sub_channels': ['sub'], 'port_tuning_hz': 30.0}

# Preset: what it is, its configuration, and its options by the name of the argument of the linter.
PRESETS = {
    'safe-2p1-garage': (
        'Two speakers from 80 Hz and a sealed subwoofer, only cuts, a limiter last',
        configuration(FILTERS_2P1, [MAIN_CHAIN, MAIN_CHAIN, SUB_CHAIN], ROUTES_2P1), {'speaker_mode': '2.1'}),
    'biamp-tweeter-safe': (
        'Active two-way speakers, named tweeters behind a high-pass at 2000 Hz',
        configuration(FILTERS_BIAMP, [['tweeter_highpass', 'output_limiter']] * 2 + [WOOFER_CHAIN] * 2, ROUTES_BIAMP),
        BIAMP),
    'ported-sub-safe': (
        'A ported subwoofer, tuned to 30 Hz, behind a subsonic high-pass at 25 Hz',
        configuration({'sub_subsonic': combo('ButterworthHighpass', 25), **FILTERS_2P1},
                      [MAIN_CHAIN, MAIN_CHAIN, ['sub_subsonic', *SUB_CHAIN]], ROUTES_2P1), PORTED),
    'covered-boost-warn': (
        'A boost of 3 dB that 6 dB of headroom covers',
        configuration({'headroom': gain_filter(-6.0), 'presence': biquad('Peaking', 3000, 1.0, 3.0)},
                      [['headroom', 'presence', 'output_limiter']] * 2), {'speaker_mode': 'stereo'}),
    'positive-eq-boost-fail': (
        'UNSAFE example: a bass boost of 6 dB without headroom',
        configuration({'bass_boost': biquad('Peaking', 60, 1.0, 6.0)}, [['bass_boost', 'output_limiter']] * 2),
        {'speaker_mode': 'stereo'}),
    'missing-tweeter-hpf-fail': (
        'UNSAFE example: active tweeters without a high-pass',
        configuration({name: FILTERS_BIAMP[name] for name in ('woofer_lowpass', 'woofer_peq')},
                      [['output_limiter']] * 2 + [WOOFER_CHAIN] * 2, ROUTES_BIAMP), BIAMP),
    'missing-limiter-fail': (
        'UNSAFE example: a subwoofer output without a limiter',
        configuration(FILTERS_2P1, [MAIN_CHAIN, MAIN_CHAIN, SUB_CHAIN[:-1]], ROUTES_2P1), {'speaker_mode': '2.1'}),
    'missing-subsonic-fail': (
        'UNSAFE example: a ported subwoofer without a subsonic high-pass',
        configuration(FILTERS_2P1, [MAIN_CHAIN, MAIN_CHAIN, SUB_CHAIN], ROUTES_2P1), PORTED),
    'negative-delay-fail': (
        'UNSAFE example: a subwoofer with a delay of -2 ms',
        configuration({**FILTERS_2P1, 'sub_delay': delay_filter(-2.0)},
                      [MAIN_CHAIN, MAIN_CHAIN, ['sub_delay', *SUB_CHAIN]], ROUTES_2P1), {'speaker_mode': '2.1'})}


# ---- YAML ----------------------------------------------------------------------------------------
BLANK = ' \t'
INTEGER = re.compile(r'[-+]?(?:0|[1-9][0-9]*)')
FLOAT = re.compile(r'[-+]?(?:\.[0-9]+|(?:0|[1-9][0-9]*)(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?')
OTHER_BASE = re.compile(r'[-+]?0[xob][0-9a-fA-F]+')
SPECIAL = {**dict.fromkeys(('', '~', 'null', 'Null', 'NULL')), **dict.fromkeys(('true', 'True', 'TRUE'), True),
           **dict.fromkeys(('false', 'False', 'FALSE'), False),
           **{sign + text: float(sign + 'inf') for sign in ('', '+', '-') for text in ('.inf', '.Inf', '.INF')},
           **dict.fromkeys(('.nan', '.NaN', '.NAN'), math.nan)}
# Plain text ends at ': ', at ' #' and, inside [] and {}, at one of their characters.
PLAIN_BLOCK = re.compile(r'(?:[^:#]+|:(?![ \t]|\Z)|(?<![ \t])#)*')
PLAIN_FLOW = re.compile(r'(?:[^:#,\[\]{}]+|:(?![ \t,\[\]{}]|\Z)|(?<![ \t])#)*')
SINGLE = re.compile(r"'((?:[^']+|'')*)'")
DOUBLE = re.compile(r'"((?:[^"\\]+|\\.)*)"')
ESCAPE = re.compile(r'\\(?:x([0-9a-fA-F]{2})|u([0-9a-fA-F]{4})|U([0-9a-fA-F]{8})|(.))')
ESCAPES = {'0': '\0', 'a': '\a', 'b': '\b', 't': '\t', 'n': '\n', 'v': '\v', 'f': '\f', 'r': '\r', 'e': '\x1b',
           ' ': ' ', '\t': '\t', '"': '"', '/': '/', '\\': '\\', 'N': '\x85', '_': '\xa0', 'L': '\u2028',
           'P': '\u2029'}
UNSUPPORTED = {'&': 'anchors (&) are not supported', '*': 'aliases (*) are not supported',
               '!': 'tags (!) are not supported', '|': 'block text (|) is not supported',
               '>': 'block text (>) is not supported', '%': 'directives (%) are not supported'}
# U+0085, U+2028 and U+2029 are line breaks for the YAML loader of CamillaDSP, not for the line split of this reader.
FORBIDDEN = re.compile('[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\x85\u2028\u2029]')


def yaml_scalar(text):
    """The value of plain text."""
    if text in SPECIAL:
        return SPECIAL[text]
    if INTEGER.fullmatch(text):
        return int(text)
    return float(text) if FLOAT.fullmatch(text) else text


class YamlReader:
    """The subset of YAML that CamillaDSP configurations use. What is not known is an InputError, never a guess.

    The position is ``row`` and, inside a line, a column that the methods take and return.
    """

    def __init__(self, text):
        self.lines = re.split('\r\n|\r|\n', text)
        self.row = 0
        for self.row, line in enumerate(self.lines):
            if FORBIDDEN.search(line):
                self.fail('a control character is not allowed')
        self.row = 0

    def fail(self, message):
        raise InputError(f'line {min(self.row + 1, len(self.lines))}: {message}')

    def read(self):
        indent = self.peek(start=True)
        if indent is None:
            raise InputError('it has no content')
        value = self.node(indent, 0)
        if self.peek() is not None:
            self.fail('unexpected indentation or text after the end of the value')
        return value

    # Lines.
    def marker(self, name):
        return re.match(re.escape(name) + r'(?:[ \t]|\Z)', self.lines[self.row])

    def peek(self, start=False):
        """The indentation of the next line with content, or None at the end of the document."""
        while self.row < len(self.lines):
            line = self.lines[self.row]
            text = line.lstrip(BLANK)
            if not text or text[0] == '#':
                self.row += 1
            elif self.marker('---'):
                if not start:
                    self.fail('several documents are not supported')
                self.end_line(3)
                start = False
            elif self.marker('...'):
                self.end_line(3)
                if self.peek_any():
                    self.fail('several documents are not supported')
                return None
            else:
                if '\t' in line[:len(line) - len(text)]:
                    self.fail('a tab is not allowed in the indentation')
                return len(line) - len(text)
        return None

    def peek_any(self):
        """Move to the next line with content, whatever it is."""
        while self.row < len(self.lines) and self.lines[self.row].lstrip(BLANK)[:1] in ('', '#'):
            self.row += 1
        return self.row < len(self.lines)

    def skip(self, column):
        """The next column that is not blank; a comment counts as the end of the line."""
        line = self.lines[self.row]
        while column < len(line) and line[column] in BLANK:
            column += 1
        if column < len(line) and line[column] == '#' and (not column or line[column - 1] in BLANK):
            return len(line)
        return column

    def end_line(self, column):
        """Nothing but a comment can follow; then go to the next line."""
        column = self.skip(column)
        if column < len(self.lines[self.row]):
            self.fail(f'unexpected text: {ascii(self.lines[self.row][column:column + 40])}')
        self.row += 1

    # Scalars.
    def scalar(self, column, flow=False):
        """(text, whether it is quoted, the column behind it)."""
        line = self.lines[self.row]
        first = line[column]
        if first in '\'"':
            found = (SINGLE if first == "'" else DOUBLE).match(line, column)
            if not found:
                self.fail('quoted text must end on its line')
            text = found[1].replace("''", "'") if first == "'" else ESCAPE.sub(self.escape, found[1])
            return text, True, found.end()
        if first in UNSUPPORTED:
            self.fail(UNSUPPORTED[first])
        following = line[column + 1:column + 2]
        if first in ',[]{}#@`' or first in '-?:' and (following in ('', ' ', '\t')
                                                      or flow and (first == '?' or following in ',[]{}')):
            self.fail(f'{ascii(first)} is not allowed here')
        end = (PLAIN_FLOW if flow else PLAIN_BLOCK).match(line, column).end()
        return line[column:end].rstrip(BLANK), False, end

    def escape(self, found):
        *codes, letter = found.groups()
        if letter is not None:
            if letter not in ESCAPES:
                self.fail(f'unknown escape {ascii(found[0])}')
            return ESCAPES[letter]
        code = int(next(filter(None, codes)), 16)
        if code > sys.maxunicode or 0xd800 <= code < 0xe000:
            self.fail(f'{found[0]} is not a character')
        return chr(code)

    def value(self, text, quoted):
        if quoted:
            return text
        if OTHER_BASE.fullmatch(text):
            self.fail('hexadecimal, octal and binary numbers are not supported')
        try:
            return yaml_scalar(text)
        except ValueError:                  # more digits than Python converts
            return self.fail('a number is too long')

    def add(self, mapping, key, quoted):
        if key == '<<' and not quoted:
            self.fail('merge keys (<<) are not supported')
        if key in mapping:
            self.fail(f'the key {ascii(key[:40])} is given twice')
        mapping[key] = None

    # Block collections.
    def dash(self, column):
        line = self.lines[self.row]
        return line[column] == '-' and line[column + 1:column + 2] in ('', ' ', '\t')

    def key(self, column):
        """(key, whether it is quoted, the column behind its colon), or None if there is no key at this place."""
        line = self.lines[self.row]
        if line[column] in '[{':
            return None
        text, quoted, end = self.scalar(column)
        while end < len(line) and line[end] in BLANK:
            end += 1
        if line[end:end + 1] == ':' and line[end + 1:end + 2] in ('', ' ', '\t'):
            return text, quoted, end + 1
        return None

    def node(self, indent, depth):
        """The value that begins at this column of this line."""
        if depth > MAX_DEPTH:
            self.fail(f'more than {MAX_DEPTH} levels')
        if self.dash(indent):
            return self.sequence(indent, depth)
        if self.key(indent):
            return self.mapping(indent, depth)
        return self.inline(indent, depth)

    def inline(self, column, depth):
        """A scalar or a flow collection that ends its line."""
        if self.lines[self.row][column] in '[{':
            value, end = self.flow(column, depth + 1)
        else:
            text, quoted, end = self.scalar(column)
            value = self.value(text, quoted)
            if self.lines[self.row][end:end + 1] == ':':
                self.fail("a second ': ' on the line; quote the text")
        self.end_line(end)
        return value

    def nested(self, indent, depth, in_mapping):
        """The value on the lines below a key or a dash, or None. A sequence can be as far left as its key."""
        self.row += 1
        below = self.peek()
        if below is not None and (below > indent or in_mapping and below == indent and self.dash(below)):
            return self.node(below, depth + 1)
        return None

    def mapping(self, indent, depth):
        result = {}
        while (here := self.peek()) is not None and here >= indent:
            if here > indent:
                self.fail('unexpected indentation; text over several lines is not supported')
            found = None if self.dash(here) else self.key(here)
            if found is None:
                self.fail("expected 'key: value'")
            key, quoted, column = found
            self.add(result, key, quoted)
            column = self.skip(column)
            result[key] = (self.inline(column, depth) if column < len(self.lines[self.row])
                           else self.nested(indent, depth, True))
        return result

    def sequence(self, indent, depth):
        result = []
        while (here := self.peek()) is not None and here >= indent:
            if here > indent:
                self.fail('unexpected indentation; text over several lines is not supported')
            if not self.dash(here):
                break                       # a key of the mapping around it, or an error there
            column = self.skip(here + 1)
            line = self.lines[self.row]
            if column >= len(line):
                result.append(self.nested(indent, depth, False))
                continue
            if '\t' in line[here:column]:
                self.fail('a tab is not allowed in the indentation')
            # Without its dash, the line is the first one of a value that is indented this far.
            self.lines[self.row] = ' ' * column + line[column:]
            result.append(self.node(column, depth + 1))
        return result

    # Flow collections, which can go over several lines.
    def flow_skip(self, column):
        """The column of the next text, which can be on a later line."""
        column = self.skip(column)
        while column >= len(self.lines[self.row]):
            if self.row + 1 >= len(self.lines):
                self.fail('a [ or { is not closed')
            self.row += 1
            if self.marker('---') or self.marker('...'):
                self.fail('the document ends inside [ or {')
            column = self.skip(0)
        return column

    def flow(self, column, depth):
        """(value, the column behind it)."""
        if depth > MAX_DEPTH:
            self.fail(f'more than {MAX_DEPTH} levels')
        first = self.lines[self.row][column]
        if first not in '[{':
            text, quoted, end = self.scalar(column, flow=True)
            return self.value(text, quoted), end
        result, close = ([], ']') if first == '[' else ({}, '}')
        column = self.flow_skip(column + 1)
        while self.lines[self.row][column] != close:
            if first == '[':
                value, column = self.flow(column, depth + 1)
                result.append(value)
            else:
                column = self.flow_pair(result, column, depth)
            column = self.flow_skip(column)
            if self.lines[self.row][column] == ',':
                column = self.flow_skip(column + 1)
            elif self.lines[self.row][column] != close:
                self.fail(f"expected ',' or '{close}'")
        return result, column + 1

    def flow_pair(self, result, column, depth):
        key, quoted, column = self.scalar(column, flow=True)
        self.add(result, key, quoted)
        column = self.flow_skip(column)
        line = self.lines[self.row]
        # After a quoted key, as in JSON, no blank is needed.
        if line[column] != ':' or not quoted and line[column + 1:column + 2] not in ('', *' \t,[]{}'):
            self.fail("expected ': ' after a key")
        column = self.flow_skip(column + 1)
        if self.lines[self.row][column] not in ',}':
            result[key], column = self.flow(column, depth + 1)
        return column


def parse_yaml(text):
    return YamlReader(text).read()


# ---- configuration files -------------------------------------------------------------------------
def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('a key is given twice')
    return result


def no_constant(name):
    raise ValueError(f'{name} is not a JSON number')


def parse_json(text):
    try:
        return json.loads(text, object_pairs_hook=unique, parse_constant=no_constant)
    except RecursionError:
        raise InputError('not valid JSON: too many levels') from None
    except ValueError as error:
        raise InputError(f'not valid JSON: {error}') from None


def parse_config(text, suffix=''):
    """(configuration, 'json' or 'yaml')."""
    if not text.strip():
        raise InputError('it is empty')
    known = {'.json': 'json', '.yml': 'yaml', '.yaml': 'yaml'}.get(suffix.lower())
    kind = known or 'json'
    if kind == 'json':
        try:
            config = parse_json(text)
        except InputError:
            if known:
                raise
            kind = 'yaml'
    if kind == 'yaml':
        try:
            config = parse_yaml(text)
        except InputError as error:
            raise InputError(f"not valid {'' if known else 'JSON or '}YAML of the supported kind: {error}") from None
    if not isinstance(config, dict):
        raise InputError('the configuration must be a mapping')
    return config, kind


def read_bytes(path):
    if path == '-':
        return sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
    # O_NONBLOCK: a pipe without a writer is refused below and does not wait.
    with open(path, 'rb', opener=lambda name, flags: os.open(name, flags | os.O_NONBLOCK)) as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise InputError('not a regular file')
        return stream.read(MAX_INPUT_BYTES + 1)


def load_config(path):
    """(configuration, 'json' or 'yaml') of a file, or of the standard input for '-'."""
    try:
        try:
            data = read_bytes(path)
        except OSError as error:
            raise InputError(error.strerror or 'cannot be read') from None
        except (AttributeError, ValueError) as error:   # no standard input, or a null byte in the path
            raise error if isinstance(error, InputError) else InputError('cannot be read') from None
        if len(data) > MAX_INPUT_BYTES:
            raise InputError(f'larger than {MAX_INPUT_BYTES} bytes')
        try:
            text = data.decode('utf-8-sig')
        except UnicodeDecodeError:
            raise InputError('not UTF-8 text') from None
        return parse_config(text, '' if path == '-' else Path(path).suffix)
    except InputError as error:
        raise InputError(f'--config {source_name(path)}: {error}') from None


def source_name(path):
    if path == '-':
        return 'standard input'
    return path if path.isprintable() else ascii(path)


# ---- options -------------------------------------------------------------------------------------
def finite(text):
    """A finite number. The linter checks the range."""
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(f'must be a finite number, not {text!r}')
    return value


def rate(text):
    value = finite(text)
    return int(value) if value.is_integer() else value


def channel(text):
    """Digits are an index, everything else is a label: the rule of garage-audio lint-dsp."""
    return int(text) if text.isascii() and text.isdigit() and len(text) < 9 else text


# Argument of the linter: its option on the command line, and what argparse needs to know about it.
CHANNEL = {'type': channel, 'action': 'append', 'metavar': 'CHANNEL'}
OPTIONS = {
    'sample_rate_hz': ('--sample-rate', {
        'type': rate, 'metavar': 'HZ', 'help': 'for a configuration without devices.samplerate (default: 48000)'}),
    'speaker_mode': ('--speaker-mode', {
        'choices': dsp_linter.SPEAKER_MODES, 'help': 'biamp requires the high-pass of the tweeters'}),
    'tweeter_channels': ('--tweeter-channel', {
        **CHANNEL, 'help': 'output that feeds a tweeter alone, by number from 0 or label; can be repeated'}),
    'tweeter_hpf_floor_hz': ('--tweeter-hpf-floor', {
        'type': finite, 'metavar': 'HZ', 'help': 'lowest high-pass for a tweeter, at least 800 (default: 800)'}),
    'ported_sub_channels': ('--ported-sub-channel', {
        **CHANNEL, 'help': 'output that feeds a ported subwoofer; can be repeated; needs --port-tuning-hz'}),
    'port_tuning_hz': ('--port-tuning-hz', {
        'type': finite, 'metavar': 'HZ', 'help': 'tuning of the port, 5 to 200'}),
    'max_gain_db': ('--max-gain-db', {
        'type': finite, 'metavar': 'DB', 'help': 'highest gain of an output, -60 to 12 (default: 0)'})}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line and exit status 2, without the usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")


def build_parser():
    parser = Parser(description=__doc__.split('\n\n')[0], allow_abbrev=False,
                    usage='%(prog)s [--preset NAME | --config PATH] [options] [--json]    (see --help)',
                    epilog='Read-only: nothing is played, written or applied. Exit status: 0 PASS or WARN, 1 FAIL, '
                           '2 invalid option or unusable file.')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--preset', choices=tuple(PRESETS), metavar='NAME',
                        help=f'built-in example, see --list-presets (default: {DEFAULT_PRESET})')
    source.add_argument('--config', metavar='PATH', help='your CamillaDSP configuration, YAML or JSON; - is the '
                                                         'standard input')
    parser.add_argument('--list-presets', action='store_true', help='list the presets and stop')
    parser.add_argument('--json', action='store_true', help='print JSON instead of text')
    group = parser.add_argument_group('linter options', 'They replace those of a preset.')
    for name, (flag, arguments) in OPTIONS.items():
        # Without a default, only the options that were given are in the result.
        group.add_argument(flag, dest=name, default=argparse.SUPPRESS, **arguments)
    return parser


# ---- audit ---------------------------------------------------------------------------------------
def lint(config, options):
    """The report of the linter. Its refusal names the option instead of the argument."""
    # The linter gives this a FAIL; here it is a forgotten option and not a fault of the configuration.
    if options.get('ported_sub_channels') and options.get('port_tuning_hz') is None:
        raise InputError('--ported-sub-channel: needs --port-tuning-hz')
    try:
        return dsp_linter.lint_dsp_config(config, **options)
    except dsp_linter.DspLinterError as error:
        name, colon, rest = str(error).partition(':')
        raise InputError((OPTIONS[name][0] if name in OPTIONS else name) + colon + rest) from None


def audit(preset, path, overrides):
    """The whole report, ready for JSON. The part of the linter is in ``report``, as it is."""
    if path is None:
        preset = preset or DEFAULT_PRESET
        description, config, options = PRESETS[preset]
        source = {'type': 'preset', 'name': preset, 'format': None, 'description': description}
    else:
        config, kind = load_config(path)
        options = {}
        source = {'type': 'stdin' if path == '-' else 'file', 'name': source_name(path), 'format': kind,
                  'description': None}
    report = lint(config, {**options, **overrides})
    verdict = report['verdict'].upper()
    return {'schema_version': SCHEMA_VERSION, 'source': source, 'applied': False, 'verdict': verdict,
            'exit_code': 1 if verdict == 'FAIL' else 0, 'overrides': overrides, 'report': report}


def as_text(result):
    source = result['source']
    kind = f" ({source['format'].upper()})" if source['format'] else ''
    return '\n'.join([f"DSP Config Audit: {source['type']} {source['name']}{kind}" if source['type'] != 'stdin'
                      else f"DSP Config Audit: {source['name']}{kind}",
                      *([source['description']] if source['description'] else []), '',
                      dsp_linter.format_report('check', result['report'])])


def preset_list(as_json):
    if as_json:
        return json.dumps({'default': DEFAULT_PRESET, 'presets': {name: item[0] for name, item in PRESETS.items()}},
                          indent=2)
    return '\n'.join(f"{name:<26}{item[0]}{' (default)' if name == DEFAULT_PRESET else ''}"
                     for name, item in PRESETS.items())


# ---- command line --------------------------------------------------------------------------------
def main(argv=None):
    parser = build_parser()
    overrides = vars(parser.parse_args(argv))
    preset, path, as_json, listing = (overrides.pop(name) for name in ('preset', 'config', 'json', 'list_presets'))
    if listing:
        print(preset_list(as_json))
        return 0
    try:
        result = audit(preset, path, overrides)
    except InputError as error:
        parser.error(str(error))            # exits with 2
    print(json.dumps(result, indent=2, allow_nan=False) if as_json else as_text(result))
    return result['exit_code']


if __name__ == '__main__':
    sys.stdout.reconfigure(errors='backslashreplace')   # a label can have characters that the terminal does not
    sys.exit(main())
