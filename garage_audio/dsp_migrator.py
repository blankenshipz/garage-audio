"""Semantic diff, safety gate and cutover plan for replacing one CamillaDSP configuration by another (stdlib only).

``evaluate_migration(before, after, metadata)`` compares two configurations and returns a frozen ``MigrationReport``;
``to_dict()`` is plain JSON. The parts are also there on their own: ``parse_yaml_subset``, ``load_dsp_config``,
``load_dsp_config_file``, ``diff_dsp_configs``, ``assert_cut_only``, ``config_sha256``, ``build_cutover_plan``,
``list_presets`` and ``get_preset``. Everything invalid raises ``DspMigratorError``, a ``ValueError``.

FAIL, which blocks the cutover. Only ``after`` is judged, so an unsafe ``before`` can always be repaired:

* Any gain above 0 dB: equalizers, shelves, Gain filters, mixer sources, and also graphic and five-point equalizers,
  tilt, loudness, Linkwitz transform and the makeup gain of a compressor. Linear gains are converted first.
* A limiter threshold outside -12.0 to -0.1 dBFS, or an output that lost its limiter. An output that is newly routed
  needs one too if ``before`` had any. ``require_limiter`` asks for one on every routed output.
* A tweeter output without a high-pass of at least 800 Hz.
* A ported subwoofer without a high-pass of at least max(18, 0.75 * port tuning) Hz; any subsonic below 18 Hz.
* A delay outside 0 to 20 ms. Samples, microseconds and millimetres are converted first.
* A play cap above 240 minutes, or a systemd Restart other than "no", if the metadata state them.

WARN: another sample rate without a resampler, a gain step above 6 dB, other channel counts, another crossover slope,
and a subsonic high-pass that is gone although no ported subwoofer was stated.

A protection counts only if it is in the pipeline, not bypassed, and still effective at the output: a mixer that sums
several sources undoes a limiter, and passes on only the high-passes that all its sources have. Tweeter and subwoofer
outputs are known from ``tweeter_channels`` and ``sub_channels`` of the metadata (counted from 0), from the labels of
the last mixer, or from the names of the filters on them. If ``after`` names none, those of ``before`` count.

The hash is that of the canonical JSON of a configuration, not of the bytes of its file. So comments and key order do
not matter. New or changed filters whose gain cannot be judged from their parameters are listed as INFO: Conv, Free,
DiffEq, Volume, GeneralNotch, a high-pass or low-pass with a resonance, and every type that is not known here.

Read-only: nothing here applies a configuration, or opens a device or a network connection. The cutover plan is a text
for whoever carries it out.
"""
from __future__ import annotations

import argparse
import copy
import dataclasses
import hashlib
import json
import math
import os
import re
import sys
from collections import Counter
from pathlib import Path

from . import audio_config

SCHEMA_VERSION = 1
MAX_DEPTH = 32
MAX_BYTES = 512 * 1024
MAX_INTEGER = 2 ** 63
SPEED_OF_SOUND_M_S = 343.0                  # as CamillaDSP converts a delay in mm

LIMITER_MIN_DBFS, LIMITER_MAX_DBFS = -12.0, -0.1
TWEETER_HPF_MIN_HZ = float(audio_config.TWEETER_HIGHPASS_MIN_HZ)
SUBSONIC_MIN_HZ = 18.0
SUBSONIC_MAX_HZ = float(audio_config.PROTECTION_LIMITS['sub_highpass_hz'][1])     # above it is a crossover
SUBSONIC_SHARE = 0.75                       # of the port tuning
DELAY_MIN_MS, DELAY_MAX_MS = map(float, audio_config.ALIGNMENT_LIMITS['delay_ms'])
PLAY_CAP_MAX_MIN = 240
GAIN_JUMP_DB = 6.0
SILENCE_DB = -150.0                         # stands for a linear gain of 0

SAFETY_NOTE = 'Read-only: nothing was applied, and the live sound was not changed.'

EQ_GAIN_TYPES = ('Peaking', 'Lowshelf', 'Highshelf', 'LowshelfFO', 'HighshelfFO')
LEVEL_BIQUADS = ('Notch', 'Bandpass', 'Allpass', 'AllpassFO')     # never above 0 dB
FIVE_POINT_GAINS = ('gls', 'gp1', 'gp2', 'gp3', 'ghs')
METADATA_FLAGS = ('biamp', 'ported_sub', 'require_limiter')
METADATA_NUMBERS = {'port_tune_hz': (5.0, 200.0), 'play_cap_min': (0.0, 1e6)}
METADATA_CHANNELS = ('tweeter_channels', 'sub_channels')
METADATA_TEXTS = ('systemd_restart', 'title', 'notes')

_TWEETER = re.compile(r'tweet|(?:^|[^a-z])tw(?:[^a-z]|$)', re.IGNORECASE)
_TWEETER_LABEL = re.compile(_TWEETER.pattern + r'|^(?:high|hf)[ _-]?(?:l|r|left|right)$', re.IGNORECASE)
_SUB = re.compile(r'(?:^|[^a-z])sub(?:s|woofers?)?(?:[^a-z]|$)', re.IGNORECASE)
_SUBSONIC = re.compile(_SUB.pattern + r'|subsonic|infrasonic', re.IGNORECASE)


class DspMigratorError(ValueError):
    """An invalid configuration, metadata, preset or argument."""


# --- reading ----------------------------------------------------------------------------------------------------------

def _show(value):
    text = ascii(value)
    return text if len(text) <= 60 else text[:57] + '...'


def _clean(value, max_depth, where='configuration', depth=0):
    """A copy of plain data. Refuses everything that is not JSON, and what is nested too deep."""
    if isinstance(value, (dict, list, tuple)):
        if depth >= max_depth:
            raise DspMigratorError(f'nested deeper than {max_depth} levels')
        if not isinstance(value, dict):
            return [_clean(item, max_depth, where, depth + 1) for item in value]
        for key in value:
            if not isinstance(key, str):
                raise DspMigratorError(f'{where}: the key {_show(key)} is not a text')
        return {key: _clean(item, max_depth, where, depth + 1) for key, item in value.items()}
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int) and abs(value) <= MAX_INTEGER or isinstance(value, float) and math.isfinite(value):
        return value
    raise DspMigratorError(f'{where}: {_show(value) if isinstance(value, float) else type(value).__name__} is not '
                           'a finite number or another plain value')


_NULLS = {'', '~', 'null', 'Null', 'NULL'}
_BOOLS = {'true': True, 'True': True, 'TRUE': True, 'false': False, 'False': False, 'FALSE': False}
_INTEGER = re.compile(r'[-+]?(?:0|[1-9][0-9]*)')
_FLOAT = re.compile(r'[-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?')
_LEADING_ZERO = re.compile(r'[-+]?0[0-9]+')
_NON_FINITE = re.compile(r'[-+]?\.?(?:nan|inf|infinity)', re.IGNORECASE)
_FLOW_PLAIN = re.compile(r'(?:[^,\[\]{}:]|:(?![\s,\[\]{}]|$))+')
_KEY_END = re.compile(r':(?:\s+|$)')
_ESCAPES = {'0': '\0', 'a': '\a', 'b': '\b', 't': '\t', 'n': '\n', 'v': '\v', 'f': '\f', 'r': '\r', 'e': '\x1b',
            ' ': ' ', '"': '"', '/': '/', '\\': '\\', 'N': '\x85', '_': '\xa0', 'L': '\u2028', 'P': '\u2029'}
_ESCAPE_DIGITS = {'x': 2, 'u': 4, 'U': 8}


class _Yaml:
    """The YAML of CamillaDSP files. What it does not know, such as anchors, tags and block texts, is an error."""

    def __init__(self, text, max_depth):
        self.max_depth, self.position, self.number = max_depth, 0, 0
        self.lines = self._read(re.split(r'\r\n|\r|\n', text))     # [indentation, content, line number]

    def fail(self, message, number=None):
        raise DspMigratorError(f'invalid YAML, line {number or self.number}: {message}')

    def _read(self, raw):
        lines, parts, open_brackets, start, ended = [], [], 0, 0, False
        for number, line in enumerate(raw, 1):
            self.number = number
            content, open_brackets = self._scan(line, open_brackets)
            if not content:
                continue
            if parts:
                parts.append(content)
            else:
                indent = len(line) - len(line.lstrip())
                if '\t' in line[:indent]:
                    self.fail('tab in the indentation')
                if ended:
                    self.fail('only one document is supported')
                if indent == 0 and content in ('---', '...'):
                    if content == '---' and lines:
                        self.fail('only one document is supported')
                    ended = content == '...'
                    continue
                parts, start = [content], number
            if not open_brackets:
                lines.append([indent, ' '.join(parts), start])
                parts = []
        if parts:
            self.fail('a bracket is not closed', start)
        return lines

    def _scan(self, line, brackets):
        """The line without its comment, and the number of brackets that are open after it."""
        fresh, index, size = True, 0, len(line)                    # fresh: a value may start here
        indent = size - len(line.lstrip())
        while index < size:
            char = line[index]
            after = line[index + 1:index + 2]
            if char == '#' and (index == 0 or line[index - 1] in ' \t'):
                line = line[:index]
                break
            if char == '\t' and index > indent:
                rest = line[index:].lstrip()
                if rest and not rest.startswith('#'):
                    self.fail('tab outside of quotes')
                line = line[:index]
                break
            if fresh and char in '"\'':
                index = self._quoted(line, index)[1]
                fresh = False
                continue
            if char in '[{' and (fresh or brackets):
                brackets, fresh = brackets + 1, True
                if brackets > self.max_depth:
                    self.fail(f'nested deeper than {self.max_depth} levels')
            elif brackets and char in ']}':
                brackets, fresh = brackets - 1, False
            elif brackets and char == ',' or char == ':' and (brackets or after in ('', ' ')):
                fresh = True
            elif char not in ' \t':
                fresh = fresh and char == '-' and after in ('', ' ') and not brackets
            index += 1
        return line.strip(), brackets

    def _quoted(self, text, index):
        """The text in quotes that starts at index, and the index behind it."""
        quote, index, parts = text[index], index + 1, []
        while index < len(text):
            char = text[index]
            if char == quote:
                if quote == '"' or text[index + 1:index + 2] != "'":
                    return ''.join(parts), index + 1
                index += 1
            elif char == '\\' and quote == '"':
                index += 1
                char = text[index:index + 1]
                if char in _ESCAPE_DIGITS:
                    digits = text[index + 1:index + 1 + _ESCAPE_DIGITS[char]]
                    index += len(digits)
                    if not re.fullmatch('[0-9a-fA-F]{%d}' % _ESCAPE_DIGITS[char], digits) or int(digits, 16) > 0x10ffff:
                        self.fail('invalid escape in a quoted text')
                    char = chr(int(digits, 16))
                elif char in _ESCAPES:
                    char = _ESCAPES[char]
                else:
                    self.fail('invalid escape in a quoted text')
            parts.append(char)
            index += 1
        self.fail('a quote is not closed')

    def parse(self):
        if not self.lines:
            raise DspMigratorError('invalid YAML: the document is empty')
        value = self._block(1)
        if self.position < len(self.lines):
            self.fail('unexpected indentation or content', self.lines[self.position][2])
        return value

    def _peek(self):
        """The next line, or one that ends every block."""
        if self.position == len(self.lines):
            return -1, '', self.number
        line = self.lines[self.position]
        self.number = line[2]
        return line

    @staticmethod
    def _is_item(content):
        return content == '-' or content.startswith('- ')

    def _enter(self, depth):
        if depth > self.max_depth:
            self.fail(f'nested deeper than {self.max_depth} levels')

    def _block(self, depth):
        indent, content, _ = self._peek()
        if self._is_item(content):
            return self._sequence(indent, depth)
        if self._key(content) is not None:
            return self._mapping(indent, depth)
        self.position += 1
        return self._value(content, depth)

    def _key(self, content):
        """Key and rest of the line, or None if it is no line of a mapping."""
        if content[0] in '[{':
            return None
        if content[0] in '"\'':
            key, end = self._quoted(content, 0)
            match = _KEY_END.match(content[end:].lstrip())
            return None if match is None else (key, content[end:].lstrip()[match.end():])
        match = _KEY_END.search(content)
        if match is None:
            return None
        key = content[:match.start()].rstrip()
        self._check_plain(key)
        return key, content[match.end():]

    def _mapping(self, indent, depth):
        self._enter(depth)
        result = {}
        while True:
            found, content, _ = self._peek()
            if found < indent or found == indent and self._is_item(content):
                return result
            entry = self._key(content)
            if found > indent or entry is None:
                self.fail('unexpected indentation' if found > indent else 'expected "key: value"')
            key, rest = entry
            self._add(result, key)
            self.position += 1
            if rest:
                result[key] = self._value(rest, depth + 1)
                continue
            found, content, _ = self._peek()
            if found > indent or found == indent and self._is_item(content):
                result[key] = self._block(depth + 1)

    def _sequence(self, indent, depth):
        self._enter(depth)
        result = []
        while True:
            found, content, number = self._peek()
            if found > indent:
                self.fail('unexpected indentation')
            if found < indent or not self._is_item(content):
                return result
            rest = content[1:].lstrip()
            if rest:                                                # the rest is a block of its own
                self.lines[self.position] = [indent + len(content) - len(rest), rest, number]
                result.append(self._block(depth + 1))
            else:
                self.position += 1
                result.append(self._block(depth + 1) if self._peek()[0] > indent else None)

    def _add(self, mapping, key):
        if key in mapping:
            self.fail(f'the key {_show(key)} is there twice')
        if key in ('', '<<'):
            self.fail('empty and merge keys are not supported')
        mapping[key] = None

    def _value(self, text, depth):
        if text[0] in '"\'':
            value, end = self._quoted(text, 0)
        elif text[0] in '[{':
            value, end = self._flow(text, 0, depth)
        else:
            if _KEY_END.search(text):
                self.fail('a mapping is not allowed here')
            return self._plain(text)
        if text[end:].strip():
            self.fail(f'unexpected {_show(text[end:].strip())}')
        return value

    def _check_plain(self, text):
        if not text or text[0] in '&*!|>%@`,[]{}"\'#' or text[0] in '-?:' and text[1:2] in ('', ' '):
            self.fail(f'{_show(text)} is not supported here')

    def _plain(self, text):
        text = text.strip()
        if text in _NULLS:
            return None
        self._check_plain(text)
        if text in _BOOLS:
            return _BOOLS[text]
        if _NON_FINITE.fullmatch(text):
            self.fail(f'{_show(text)} is not a finite number')
        if _LEADING_ZERO.fullmatch(text):
            self.fail(f'{_show(text)} is ambiguous: octal or decimal')
        if _INTEGER.fullmatch(text):
            if len(text) > 20:
                self.fail('the number is too large')
            return int(text)
        if _FLOAT.fullmatch(text):
            value = float(text)
            if not math.isfinite(value):
                self.fail(f'{_show(text)} is not a finite number')
            return value
        return text

    def _flow(self, text, index, depth):
        """The value in brackets, quoted or plain, that starts at index, and the index behind it."""
        index = self._skip(text, index)
        char = text[index:index + 1]
        if char and char in '"\'':
            return self._quoted(text, index)
        if not char or char not in '[{':
            match = _FLOW_PLAIN.match(text, index)
            if match is None:
                self.fail('a value is missing in brackets')
            return self._plain(match.group()), match.end()
        self._enter(depth)
        result, end = ([], ']') if char == '[' else ({}, '}')
        index = self._skip(text, index + 1)
        while text[index:index + 1] != end:
            if char == '[':
                value, index = self._flow(text, index, depth + 1)
                result.append(value)
            else:
                index = self._pair(text, index, depth, result)
            index = self._skip(text, index)
            if text[index:index + 1] == ',':
                index = self._skip(text, index + 1)
            elif text[index:index + 1] != end:
                self.fail(f'expected "," or "{end}"')
        return result, index + 1

    def _pair(self, text, index, depth, result):
        if text[index:index + 1] in ('"', "'"):
            key, index = self._quoted(text, index)
        else:
            match = _FLOW_PLAIN.match(text, index)
            if match is None:
                self.fail('a key is missing in brackets')
            key, index = match.group().strip(), match.end()
            self._check_plain(key)
        index = self._skip(text, index)
        if text[index:index + 1] != ':':
            self.fail(f'expected ": " after the key {_show(key)}')
        self._add(result, key)
        index = self._skip(text, index + 1)
        if text[index:index + 1] not in (',', '}'):
            result[key], index = self._flow(text, index, depth + 1)
        return index

    @staticmethod
    def _skip(text, index):
        while text[index:index + 1] == ' ':
            index += 1
        return index


def _check_text(text, max_bytes):
    if not isinstance(text, str):
        raise DspMigratorError(f'a text is required, not {type(text).__name__}')
    if len(text) > max_bytes or len(text.encode('utf-8', 'surrogatepass')) > max_bytes:
        raise DspMigratorError(f'larger than {max_bytes} bytes')


def parse_yaml_subset(text: str, *, max_depth: int = MAX_DEPTH, max_bytes: int = MAX_BYTES) -> dict:
    """Parse the YAML of a CamillaDSP file: block and inline mappings and lists, quoted and plain values, comments.

    Refused are tabs outside of quotes, keys that are there twice, NaN and infinities, more than one document, anchors,
    tags, block texts, and more than ``max_depth`` nested levels, of which the document itself is the first.
    """
    _check_text(text, max_bytes)
    try:
        value = _Yaml(text.removeprefix('\ufeff'), max_depth).parse()
    except RecursionError:
        raise DspMigratorError('nested too deep') from None
    if not isinstance(value, dict):
        raise DspMigratorError('the document must be a mapping')
    return _clean(value, max_depth)


def _parse_json(text, max_depth):
    depth = 0
    for match in re.finditer(r'"(?:[^"\\]|\\[\s\S])*"|[\[\]{}]', text):
        if match.group() in ('[', '{'):
            depth += 1
            if depth > max_depth:
                raise DspMigratorError(f'nested deeper than {max_depth} levels')
        elif match.group() in (']', '}'):
            depth -= 1

    def pairs(items):
        result = dict(items)
        if len(result) != len(items):
            raise DspMigratorError('invalid JSON: a key is there twice')
        return result

    def constant(name):
        raise DspMigratorError(f'invalid JSON: {name} is not a finite number')

    try:
        return json.loads(text, object_pairs_hook=pairs, parse_constant=constant)
    except RecursionError:
        raise DspMigratorError('nested too deep') from None
    except DspMigratorError:
        raise
    except ValueError as error:                     # also an integer with thousands of digits
        raise DspMigratorError(f'invalid JSON: {error}') from None


def _load(source, max_depth, max_bytes):
    """The mapping in a dict, a JSON or YAML text, or the file at a Path."""
    if isinstance(source, os.PathLike):
        source = _read_file(source, max_bytes)
    if isinstance(source, str):
        _check_text(source, max_bytes)
        source = source.removeprefix('\ufeff')
        if source.lstrip()[:1] not in ('{', '['):
            return parse_yaml_subset(source, max_depth=max_depth, max_bytes=max_bytes)
        source = _parse_json(source, max_depth)
    if not isinstance(source, dict):
        raise DspMigratorError(f'the document must be a mapping, not {type(source).__name__}')
    return _clean(source, max_depth)


def _read_file(path, max_bytes):
    try:
        with open(path, 'rb') as file:
            data = file.read(max_bytes + 1)
    except (OSError, ValueError) as error:
        raise DspMigratorError(f'cannot read the file: {getattr(error, "strerror", None) or error}') from None
    if len(data) > max_bytes:
        raise DspMigratorError(f'larger than {max_bytes} bytes')
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        raise DspMigratorError('the file is not UTF-8 text') from None


def load_dsp_config(source, *, max_depth: int = MAX_DEPTH, max_bytes: int = MAX_BYTES) -> dict:
    """Load and check a configuration from a dict, a JSON or YAML text, or a ``Path``.

    A text that starts with a bracket is JSON. A ``str`` is always the text itself; for a path as ``str`` there is
    ``load_dsp_config_file``. The result is a copy.
    """
    config = _load(source, max_depth, max_bytes)
    _check_config(config)
    return config


def load_dsp_config_file(path, *, max_depth: int = MAX_DEPTH, max_bytes: int = MAX_BYTES) -> dict:
    """Load and check the configuration in the JSON or YAML file at ``path``."""
    try:
        return load_dsp_config(Path(path), max_depth=max_depth, max_bytes=max_bytes)
    except DspMigratorError as error:
        raise DspMigratorError(f'{path}: {error}') from None


# --- structure --------------------------------------------------------------------------------------------------------

def _number(value, where, low=-math.inf, high=math.inf):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise DspMigratorError(f'{where} must be a finite number, not {_show(value)}')
    if not low <= value <= high:
        raise DspMigratorError(f'{where} must be from {low:g} to {high:g}, not {value:g}')
    return float(value)


def _whole(value, where, low=0, high=4096):
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise DspMigratorError(f'{where} must be a whole number from {low} to {high}, not {_show(value)}')
    return value


def _typed(value, kind, where):
    """A dict, list or str; None counts as an empty one, as in CamillaDSP."""
    if value is None and kind is not str:
        return kind()
    if not isinstance(value, kind):
        name = {dict: 'a mapping', list: 'a list', str: 'a text'}[kind]
        raise DspMigratorError(f'{where} must be {name}, not {_show(value)}')
    return value


def _flag(value, where):
    if value is not None and not isinstance(value, bool):
        raise DspMigratorError(f'{where} must be true or false, not {_show(value)}')
    return bool(value)


def _db(gain, scale, where):
    """A gain in dB. A linear one may be negative, which only inverts."""
    gain = _number(gain, where)
    if scale not in (None, 'dB', 'linear'):
        raise DspMigratorError(f'{where}: unknown scale {_show(scale)}')
    if scale != 'linear':
        return gain
    return max(SILENCE_DB, 20 * math.log10(abs(gain))) if gain else SILENCE_DB


def _tidy(value):
    """Without the noise of floating point: 20.0 and not 20.000000000000004."""
    return round(value, 9) + 0.0


@dataclasses.dataclass(frozen=True)
class _Filter:
    """What matters of one filter. Everything that it does not have is None."""
    name: str
    type: str
    subtype: str | None = None
    band: str | None = None                 # Highpass or Lowpass
    freq: float | None = None
    q: float | None = None
    order: int | None = None
    slope: str | None = None                # such as LR4
    gain_db: float | None = None
    gains: tuple = ()                       # (parameter, highest gain in dB)
    threshold: float | None = None
    delay_ms: float | None = None
    unjudged: bool = False                  # its gain cannot be judged from the parameters


def _section(config, key):
    return _typed(config.get(key), list if key == 'pipeline' else dict, key)


def _parse_filter(name, spec, rate):
    where = f'filter {name!a}'
    spec = _typed(spec, dict, where)
    kind = _typed(spec.get('type'), str, f'{where}: type')
    fields = _typed(spec.get('parameters'), dict, f'{where}: parameters')
    subtype = fields.get('type')
    if subtype is not None or kind in ('Biquad', 'BiquadCombo'):
        _typed(subtype, str, f'{where}: parameters.type')
    found = {'name': name, 'type': kind, 'subtype': subtype}

    def number(key, *limits):
        return _number(fields.get(key), f'{where}: {key}', *limits)

    if fields.get('freq') is not None:
        found['freq'] = number('freq', 1e-3, 1e6)
    if kind in ('Biquad', 'BiquadCombo') and fields.get('q') is not None:
        found['q'] = number('q', 1e-6, 1e6)
    if kind == 'Gain':
        found['gain_db'] = _db(fields.get('gain'), fields.get('scale'), f'{where}: gain')
        _flag(fields.get('inverted'), f'{where}: inverted')
        _flag(fields.get('mute'), f'{where}: mute')
    elif kind == 'Limiter':
        found['threshold'] = number('clip_limit')
    elif kind == 'Delay':
        delay, unit = number('delay'), fields.get('unit') or 'ms'
        if unit == 'samples' and rate is None:
            raise DspMigratorError(f'{where}: a delay in samples needs devices.samplerate')
        factor = {'ms': 1.0, 'us': 1e-3, 'mm': 1 / SPEED_OF_SOUND_M_S, 'samples': 1000 / (rate or 1)}
        if not isinstance(unit, str) or unit not in factor:
            raise DspMigratorError(f'{where}: unknown unit {_show(unit)}')
        found['delay_ms'] = _tidy(delay * factor[unit])
    elif kind == 'Loudness':
        # With attenuate_mid the same curve is lowered as a whole, and nothing is above 0 dB.
        if not _flag(fields.get('attenuate_mid'), f'{where}: attenuate_mid'):
            found['gains'] = tuple((key, _number(10.0 if fields.get(key) is None else fields[key], f'{where}: {key}'))
                                   for key in ('low_boost', 'high_boost'))
    elif kind in ('Biquad', 'BiquadCombo'):
        found |= _parse_eq(kind, subtype, fields, number, where)
    elif kind != 'Dither':                          # Conv, DiffEq, Volume, and whatever is not known here
        found['unjudged'] = True
    if found.get('gain_db') is not None:
        found['gains'] = (('gain', found['gain_db']),)
    return _Filter(**found)


def _parse_eq(kind, subtype, fields, number, where):
    if kind == 'Biquad':
        for band in ('Highpass', 'Lowpass'):
            if subtype in (band, band + 'FO'):
                number('freq')
                if subtype.endswith('FO'):
                    return {'band': band, 'order': 1, 'slope': 'BW1'}
                q = fields.get('q') or 0.0
                known = (short for short, value in (('BW2', math.sqrt(0.5)), ('LR2', 0.5)) if abs(q - value) < 0.01)
                # Above the Q of BW2 it has a peak, which only the other sections of a cascade may level out.
                return {'band': band, 'order': 2, 'slope': next(known, 'order 2'),
                        'unjudged': q > math.sqrt(0.5) + 0.01}
        if subtype in EQ_GAIN_TYPES:
            return {'gain_db': number('gain')}
        if subtype == 'LinkwitzTransform':
            actual, target = number('freq_act', 1e-3, 1e6), number('freq_target', 1e-3, 1e6)
            return {'gains': (('freq_target', 40 * math.log10(actual / target)),)}
        return {'unjudged': subtype not in LEVEL_BIQUADS}
    for prefix, short in (('LinkwitzRiley', 'LR'), ('Butterworth', 'BW')):
        for band in ('Highpass', 'Lowpass'):
            if subtype == prefix + band:
                order = _whole(fields.get('order'), f'{where}: order', 1, 64)
                if short == 'LR' and order % 2:
                    raise DspMigratorError(f'{where}: the order of a Linkwitz-Riley filter is even, not {order}')
                number('freq')
                return {'band': band, 'order': order, 'slope': f'{short}{order}'}
    if subtype == 'GraphicEqualizer':
        gains = _typed(fields.get('gains'), list, f'{where}: gains')
        return {'gains': tuple((f'gains[{index}]', _number(gain, f'{where}: gains[{index}]'))
                               for index, gain in enumerate(gains))}
    if subtype == 'FivePointPeq':
        return {'gains': tuple((key, number(key)) for key in FIVE_POINT_GAINS)}
    if subtype == 'Tilt':                           # half of it up at one end, and down at the other
        return {'gains': (('gain', abs(number('gain')) / 2),)}
    return {'unjudged': True}


def _rate(config):
    rate = _section(config, 'devices').get('samplerate')
    return None if rate is None else _whole(rate, 'devices.samplerate', 1, 10 ** 7)


def _filters(config):
    rate = _rate(config)
    return {name: _parse_filter(name, spec, rate) for name, spec in _section(config, 'filters').items()}


def _edges(config):
    """{(mixer, dest, src): gain in dB, inverted, mute} of every source of every mixer."""
    edges = {}
    for name, spec in _section(config, 'mixers').items():
        where = f'mixer {name!a}'
        dests = set()
        for row in _typed(_typed(spec, dict, where).get('mapping'), list, f'{where}: mapping'):
            row = _typed(row, dict, f'{where}: mapping')
            dest = _whole(row.get('dest'), f'{where}: dest')
            if dest in dests:
                raise DspMigratorError(f'{where}: dest {dest} is there twice')
            dests.add(dest)
            for source in _typed(row.get('sources'), list, f'{where}: sources'):
                source = _typed(source, dict, f'{where}: sources')
                key = name, dest, _whole(source.get('channel'), f'{where}: channel')
                if key in edges:
                    raise DspMigratorError(f'{where}: channel {key[2]} is there twice for dest {dest}')
                gain = 0.0 if source.get('gain') is None else source['gain']
                edges[key] = {'gain_db': _db(gain, source.get('scale'), f'{where}: gain'),
                              'inverted': _flag(source.get('inverted'), f'{where}: inverted'),
                              'mute': _flag(source.get('mute'), f'{where}: mute')}
    return edges


@dataclasses.dataclass(frozen=True)
class _Stage:
    type: str
    names: tuple
    channels: tuple | None                  # None: all of them
    bypassed: bool

    @property
    def key(self):
        return self.type, self.names, self.channels

    def plain(self, index):
        return {'index': index, 'type': self.type, 'names': list(self.names),
                'channels': None if self.channels is None else list(self.channels)}


def _stages(config):
    known = {'Filter': _section(config, 'filters'), 'Mixer': _section(config, 'mixers'),
             'Processor': _section(config, 'processors')}
    stages = []
    for index, step in enumerate(_section(config, 'pipeline')):
        where = f'pipeline[{index}]'
        kind = _typed(step, dict, where).get('type')
        if not isinstance(kind, str) or kind not in known:
            raise DspMigratorError(f'{where}: unknown type {_show(kind)}')
        channels = None
        if kind == 'Filter':
            names = _typed(step.get('names'), list, f'{where}: names')
            channels = step.get('channels')
            if channels is None and step.get('channel') is not None:        # CamillaDSP 2 and before
                channels = [step['channel']]
            if channels is not None:
                channels = tuple(sorted({_whole(item, f'{where}: channels')
                                         for item in _typed(channels, list, f'{where}: channels')}))
        else:
            names = [step.get('name')]
        for name in names:
            if not isinstance(name, str) or name not in known[kind]:
                raise DspMigratorError(f'{where}: {_show(name)} is not defined')
        stages.append(_Stage(kind, tuple(names), channels, _flag(step.get('bypassed'), f'{where}: bypassed')))
    return stages


def _channel_count(config, side):
    count = _typed(_section(config, 'devices').get(side), dict, f'devices.{side}').get('channels')
    return None if count is None else _whole(count, f'devices.{side}.channels', 1)


def _resampler(config):
    """Whether there is one, and its type. Before version 1 of CamillaDSP it had a switch of its own."""
    devices = _section(config, 'devices')
    value = devices.get('resampler')
    if value is None:
        value = devices.get('resampler_type')
    enabled = devices.get('enable_resampling')
    enabled = value is not None if enabled is None else _flag(enabled, 'devices.enable_resampling')
    kind = value.get('type') if isinstance(value, dict) else value
    if kind is not None and not isinstance(kind, str):
        raise DspMigratorError('devices.resampler: its type must be a text')
    return enabled, kind


def _boosts(config):
    """(what, gain) of everything above 0 dB."""
    found = [(f'filter {item.name!a} {key}', gain) for item in _filters(config).values() for key, gain in item.gains]
    found += [(f'mixer {name!a} dest {dest} channel {source}', edge['gain_db'])
              for (name, dest, source), edge in _edges(config).items()]
    for name, spec in _section(config, 'processors').items():
        where = f'processor {name!a} makeup_gain'
        gain = _typed(_typed(spec, dict, where).get('parameters'), dict, where).get('makeup_gain')
        if gain is not None:
            found.append((where, _number(gain, where)))
    return [(what, gain) for what, gain in found if gain > 0.0]


def _check_config(config):
    """Read every part once, so that whatever is invalid is found here."""
    for side in ('capture', 'playback'):
        _channel_count(config, side)
    if _section(config, 'devices').get('chunksize') is not None:
        _whole(config['devices']['chunksize'], 'devices.chunksize', 1, 2 ** 30)
    _resampler(config)
    _boosts(config)
    _View(config)


class _View:
    """The filters that are effective at each output, followed through the active pipeline."""

    def __init__(self, config):
        self.filters, self.stages, self.labels = _filters(config), _stages(config), {}
        edges, mixers = _edges(config), _section(config, 'mixers')
        count = _channel_count(config, 'capture')
        if count is None:
            first = next((stage for stage in self.stages if stage.type == 'Mixer'), None)
            channels = {source for name, _, source in edges if first and name == first.names[0]} or \
                {channel for stage in self.stages for channel in stage.channels or ()} or {0, 1}
            count = max(channels) + 1
        # Per channel the names behind the last mixer, the high-passes and the limiters.
        self.outputs = {channel: ([], set(), set()) for channel in range(count)}
        self.active = set()
        for stage in self.stages:
            if stage.bypassed:
                continue
            if stage.type == 'Mixer':
                self._mix(stage.names[0], edges)
                labels = _typed(mixers[stage.names[0]].get('labels'), list, f'mixer {stage.names[0]!a}: labels')
                self.labels = {index: label for index, label in enumerate(labels) if isinstance(label, str)}
            elif stage.type == 'Filter':
                self.active.update(stage.names)
                for channel in self.outputs if stage.channels is None else stage.channels:
                    if channel in self.outputs:
                        names, highpasses, limiters = self.outputs[channel]
                        names.extend(stage.names)
                        highpasses.update(name for name in stage.names if self.filters[name].band == 'Highpass')
                        limiters.update(name for name in stage.names if self.filters[name].type == 'Limiter')
        self.limiters = {name for name in self.active if self.filters[name].type == 'Limiter'}

    def _mix(self, mixer, edges):
        sources = {}
        for (name, dest, source), edge in edges.items():
            if name == mixer and not edge['mute'] and edge['gain_db'] > SILENCE_DB and source in self.outputs:
                sources.setdefault(dest, []).append(self.outputs[source])
        self.outputs = {dest: ([], set.intersection(*(item[1] for item in found)),
                               set(found[0][2]) if len(found) == 1 else set())
                        for dest, found in sorted(sources.items())}

    def limited(self, channel):
        return bool(self.outputs[channel][2])

    def highest(self, channel):
        """The high-pass with the highest corner at an output, or None."""
        return max((self.filters[name] for name in self.outputs[channel][1]),
                   key=lambda item: (item.freq, item.name), default=None)

    def named(self, pattern):
        return {channel for channel, (names, _, _) in self.outputs.items() if any(map(pattern.search, names))}

    def labelled(self, pattern):
        return {channel for channel, label in self.labels.items() if channel in self.outputs and pattern.search(label)}

    def slopes(self, channel):
        """{(band, freq): order} of the filters in series. Two sections of order 2 are one filter of order 4."""
        found = Counter()
        for name in self.outputs[channel][0]:
            item = self.filters[name]
            if item.band:
                found[item.band, item.freq] += item.order
        return found


# --- diff -------------------------------------------------------------------------------------------------------------

def _change(before, after):
    return {'before': before, 'after': after, 'changed': before != after}


def _delta(before, after):
    return None if before is None or after is None else _tidy(after - before)


def _diff_devices(before, after):
    old, new = _section(before, 'devices'), _section(after, 'devices')
    (old_on, old_type), (new_on, new_type) = _resampler(before), _resampler(after)
    result = {'samplerate': _change(old.get('samplerate'), new.get('samplerate')),
              'chunksize': _change(old.get('chunksize'), new.get('chunksize')),
              'resampler_enabled': _change(old_on, new_on), 'resampler_type': _change(old_type, new_type)}
    for side in ('capture', 'playback'):
        pair = [_typed(devices.get(side), dict, f'devices.{side}') for devices in (old, new)]
        result[side] = {key: _change(pair[0].get(key), pair[1].get(key)) for key in ('channels', 'format', 'type')}
        result[side]['other_changed'] = sorted(
            key for key in {*pair[0], *pair[1]} - {'channels', 'format', 'type'}
            if pair[0].get(key) != pair[1].get(key))
    known = {'samplerate', 'chunksize', 'resampler', 'resampler_type', 'enable_resampling', 'capture', 'playback'}
    result['other_changed'] = sorted(key for key in {*old, *new} - known if old.get(key) != new.get(key))
    return result


def _diff_filters(before, after):
    old, new = _filters(before), _filters(after)
    modified = []
    for name in sorted(old.keys() & new.keys()):
        a, b = old[name], new[name]
        fields = [_typed(config['filters'][name].get('parameters'), dict, name) for config in (before, after)]
        changed = {key: {'before': fields[0].get(key), 'after': fields[1].get(key)}
                   for key in sorted({*fields[0], *fields[1]}) if fields[0].get(key) != fields[1].get(key)}
        if a == b and not changed:
            continue
        both = a.slope and b.slope and a.band == b.band
        modified.append({
            'name': name, 'type_before': a.type, 'type_after': b.type,
            'subtype_before': a.subtype, 'subtype_after': b.subtype,
            'gain_delta_db': _delta(a.gain_db, b.gain_db), 'freq_delta_hz': _delta(a.freq, b.freq),
            'q_delta': _delta(a.q, b.q),
            'slope_change': f'{a.slope} -> {b.slope}' if both and a.slope != b.slope else None,
            'order_change': f'{a.order} -> {b.order}' if both and a.order != b.order else None,
            'threshold_delta_dbfs': _delta(a.threshold, b.threshold), 'delay_delta_ms': _delta(a.delay_ms, b.delay_ms),
            'changed_params': changed})
    return {'added': sorted(new.keys() - old.keys()), 'removed': sorted(old.keys() - new.keys()), 'modified': modified}


def _diff_mixers(before, after):
    old, new = _edges(before), _edges(after)

    def plain(key, **values):
        return {**dict(zip(('mixer', 'dest', 'src'), key)), **values}

    return {'added': [plain(key, **new[key]) for key in sorted(new.keys() - old.keys())],
            'removed': [plain(key, **old[key]) for key in sorted(old.keys() - new.keys())],
            'modified': [plain(key, gain_before_db=old[key]['gain_db'], gain_after_db=new[key]['gain_db'],
                               gain_delta_db=_delta(old[key]['gain_db'], new[key]['gain_db']),
                               inverted_changed=old[key]['inverted'] != new[key]['inverted'],
                               mute_changed=old[key]['mute'] != new[key]['mute'])
                         for key in sorted(old.keys() & new.keys()) if old[key] != new[key]]}


def _in_common(old, new):
    """Both lists without what the other one does not have."""
    result = []
    for items, other in ((old, new), (new, old)):
        left, kept = Counter(old) & Counter(new), []
        for item in items:
            if left[item] > 0:
                left[item] -= 1
                kept.append(item)
        result.append(kept)
    return result


def _surplus(stages, other):
    left, found = Counter(stage.key for stage in other), []
    for index, stage in enumerate(stages):
        if left[stage.key] > 0:
            left[stage.key] -= 1
        else:
            found.append(stage.plain(index))
    return found


def _lost_protection(old, new):
    """Limiters and protective high-passes at an output of ``before`` that nothing replaces in ``after``."""
    lost = {}
    for channel in old.outputs.keys() & new.outputs.keys():
        tweeter = channel in old.named(_TWEETER) | old.labelled(_TWEETER_LABEL)
        found = [('limiter', name) for name in old.outputs[channel][2] if not new.limited(channel)]
        highest = new.highest(channel)
        for name in old.outputs[channel][1]:
            role, floor = None, 0.0
            if _TWEETER.search(name) or tweeter and old.filters[name].freq >= TWEETER_HPF_MIN_HZ:
                role, floor = 'tweeter_highpass', TWEETER_HPF_MIN_HZ
            elif _SUBSONIC.search(name) or old.filters[name].freq <= SUBSONIC_MAX_HZ:
                role, floor = 'subsonic_highpass', SUBSONIC_MIN_HZ
            kept = name in new.outputs[channel][1] \
                or highest is not None and highest.freq >= min(floor, old.filters[name].freq)
            if role and not kept:
                found.append((role, name))
        for item in found:
            lost.setdefault(item, set()).add(channel)
    if not new.limiters:                            # also those that a mixer had undone anyway
        for name in old.limiters:
            lost.setdefault(('limiter', name), set())
    bypassed = {name for stage in new.stages if stage.bypassed for name in stage.names}
    return [{'role': role, 'name': name, 'channels': sorted(channels),
             'reason': 'bypassed' if name in bypassed else 'removed'}
            for (role, name), channels in sorted(lost.items())]


def _diff_pipeline(before, after):
    old, new = _View(before), _View(after)
    atoms = [[(stage.type, stage.channels, name) for stage in view.stages for name in stage.names]
             for view in (old, new)]
    first, second = _in_common(*atoms)
    was_active = Counter(stage.key for stage in old.stages if not stage.bypassed)
    is_active = Counter(stage.key for stage in new.stages if not stage.bypassed)
    fewer, newly = was_active - is_active, []
    for index, stage in enumerate(new.stages):
        if stage.bypassed and fewer[stage.key] > 0:
            fewer[stage.key] -= 1
            newly.append(stage.plain(index))
    return {'order_changed': first != second, 'stages_added': _surplus(new.stages, old.stages),
            'stages_removed': _surplus(old.stages, new.stages), 'newly_bypassed': newly,
            'removed_safety_filters': _lost_protection(old, new)}


def _diff(before, after):
    known = ('devices', 'filters', 'mixers', 'pipeline')
    return {'devices': _diff_devices(before, after), 'filters': _diff_filters(before, after),
            'mixers': _diff_mixers(before, after), 'pipeline': _diff_pipeline(before, after),
            'other_changed': sorted(key for key in {*before, *after} - {*known} if before.get(key) != after.get(key))}


def diff_dsp_configs(before, after) -> dict:
    """What differs between two configurations, as plain and deterministic JSON data.

    Deltas are ``after`` minus ``before``, and None if one of them does not have the value.
    """
    return _diff(load_dsp_config(before), load_dsp_config(after))


# --- safety gate ------------------------------------------------------------------------------------------------------

def assert_cut_only(config) -> bool:
    """True if no filter, mixer source or makeup gain is above 0 dB; otherwise ``DspMigratorError``."""
    boosts = _boosts(load_dsp_config(config))
    if boosts:
        raise DspMigratorError('not cut-only: ' + ', '.join(f'{what} is {gain:+g} dB' for what, gain in boosts))
    return True


def config_sha256(config) -> str:
    """SHA-256 of the canonical JSON of a configuration. It does not depend on the order of the keys."""
    try:
        text = json.dumps(config, sort_keys=True, separators=(',', ':'), allow_nan=False)
    except (TypeError, ValueError, RecursionError) as error:
        raise DspMigratorError(f'no canonical JSON: {error}') from None
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


@dataclasses.dataclass(frozen=True)
class Finding:
    """One finding: ``severity`` is FAIL, WARN or INFO."""
    severity: str
    code: str
    message: str


@dataclasses.dataclass(frozen=True)
class MigrationReport:
    """The result of ``evaluate_migration``."""
    verdict: str
    blocked: bool
    before_sha256: str
    after_sha256: str
    findings: tuple
    diff: dict
    cutover_plan: dict
    metadata: dict
    summary: str
    applied: bool = False
    live_sound_changed: bool = False

    def codes(self, severity=None):
        """The codes of the findings, each once and in order."""
        return list(dict.fromkeys(item.code for item in self.findings if severity in (None, item.severity)))

    def to_dict(self) -> dict:
        """A copy as plain JSON data."""
        return {'schema_version': SCHEMA_VERSION, 'kind': 'dsp-migration', **dataclasses.asdict(self),
                'findings': [dataclasses.asdict(item) for item in self.findings], 'safety_note': SAFETY_NOTE}


def _check_metadata(metadata):
    """A misspelt key would silently switch off a check, so unknown ones are refused."""
    if metadata is None:
        return {}
    if not isinstance(metadata, dict):
        raise DspMigratorError(f'metadata must be a mapping, not {type(metadata).__name__}')
    metadata = _clean(metadata, 4, 'metadata')
    for key, value in metadata.items():
        where = f'metadata {key}'
        if key in METADATA_FLAGS:
            if not isinstance(value, bool):
                raise DspMigratorError(f'{where} must be true or false, not {_show(value)}')
        elif key in METADATA_NUMBERS:
            _number(value, where, *METADATA_NUMBERS[key])
        elif key in METADATA_CHANNELS:
            if not isinstance(value, list) or not value:
                raise DspMigratorError(f'{where} must be a list of channels, not {_show(value)}')
            for channel in value:
                _whole(channel, where)
        elif key not in METADATA_TEXTS:
            raise DspMigratorError(f'unknown metadata key {_show(key)}')
        elif not isinstance(value, str):
            raise DspMigratorError(f'{where} must be a text, not {_show(value)}')
    return metadata


def _outputs_text(channels):
    channels = sorted(channels)
    return f"output{'s' if len(channels) != 1 else ''} {', '.join(map(str, channels))}"


class _Gate:
    """Collects the findings on one migration."""

    def __init__(self, before, after, metadata, diff):
        self.before, self.after, self.metadata, self.diff = before, after, metadata, diff
        self.old, self.new, self.findings = _View(before), _View(after), []
        playback = _channel_count(after, 'playback')
        for key in METADATA_CHANNELS:
            if any(channel >= playback for channel in metadata.get(key, ())):
                raise DspMigratorError(f'metadata {key}: the outputs are 0 to {playback - 1}')

    def add(self, severity, code, message):
        self.findings.append(Finding(severity, code, message))

    def run(self):
        for check in (self.gains, self.limiters, self.tweeters, self.subsonics, self.delays, self.policy,
                      self.devices, self.jumps, self.slopes, self.unjudged):
            check()
        rank = {'FAIL': 0, 'WARN': 1, 'INFO': 2}
        return tuple(sorted(self.findings, key=lambda item: rank[item.severity]))

    def gains(self):
        try:
            assert_cut_only(self.after)
        except DspMigratorError:
            for what, gain in _boosts(self.after):
                self.add('FAIL', 'POSITIVE_GAIN_VIOLATION', f'{what} is {gain:+g} dB; at most 0 dB is allowed')

    def limiters(self):
        for item in self.new.filters.values():
            if item.threshold is not None and not LIMITER_MIN_DBFS <= item.threshold <= LIMITER_MAX_DBFS:
                self.add('FAIL', 'LIMITER_THRESHOLD_OUT_OF_BOUNDS',
                         f'limiter {item.name!a} is at {item.threshold:g} dBFS; it must be from '
                         f'{LIMITER_MIN_DBFS:g} to {LIMITER_MAX_DBFS:g} dBFS')
        bare = {channel for channel in self.new.outputs if not self.new.limited(channel)}
        required = self.metadata.get('require_limiter', False)
        if not required:
            if not self.old.limiters:
                return
            # An output that had none before is no regression; every other one needs it.
            bare -= {channel for channel in self.old.outputs if not self.old.limited(channel)}
        if bare or not self.new.limiters:
            place = f'on {_outputs_text(bare)}' if bare else 'in the pipeline'
            self.add('FAIL', 'LIMITER_REMOVED', f'no active limiter {place}'
                     + ('; the policy requires one' if required else '; the current configuration has one'))

    def _role(self, key, label, *patterns):
        """The outputs of tweeters or subwoofers in ``after``."""
        for pattern in patterns:
            named = self.new.named(pattern)
            stated = self.metadata.get(key) or self.new.labelled(label)
            if stated:
                return (set(stated) | named) & self.new.outputs.keys()
            found = (named | self.old.named(pattern) | self.old.labelled(label)) & self.new.outputs.keys()
            if found:
                return found
        return set()

    def _highpasses(self, channels, floor):
        """The outputs without a high-pass, and the names of those that are too low."""
        missing, low = set(), set()
        for channel in channels:
            item = self.new.highest(channel)
            if item is None:
                missing.add(channel)
            elif item.freq < floor - 1e-9:
                low.add(item.name)
        return missing, low

    def tweeters(self):
        channels = self._role('tweeter_channels', _TWEETER_LABEL, _TWEETER)
        missing, low = self._highpasses(channels, TWEETER_HPF_MIN_HZ)
        named = {name for name, item in self.new.filters.items() if item.band == 'Highpass' and _TWEETER.search(name)}
        low |= {name for name in named if self.new.filters[name].freq < TWEETER_HPF_MIN_HZ}
        for name in sorted(low):
            self.add('FAIL', 'TWEETER_HPF_TOO_LOW', f'tweeter high-pass {name!a} is at {self.new.filters[name].freq:g} '
                     f'Hz; at least {TWEETER_HPF_MIN_HZ:g} Hz is required')
        if missing:
            self.add('FAIL', 'TWEETER_HPF_MISSING', f'no active high-pass on tweeter {_outputs_text(missing)}')
        elif not channels and not low and (self.metadata.get('biamp') or named):
            corners = [item.freq for item in map(self.new.highest, self.new.outputs) if item]
            if max(corners, default=0.0) < TWEETER_HPF_MIN_HZ:
                self.add('FAIL', 'TWEETER_HPF_MISSING',
                         f'bi-amped, but no output has an active high-pass of at least {TWEETER_HPF_MIN_HZ:g} Hz')

    def subsonics(self):
        tuning = self.metadata.get('port_tune_hz')
        ported = tuning is not None or self.metadata.get('ported_sub', False)
        floor = max(SUBSONIC_MIN_HZ, SUBSONIC_SHARE * (tuning or 0.0))
        low = {name for name, item in self.new.filters.items()
               if item.band == 'Highpass' and _SUBSONIC.search(name) and item.freq < SUBSONIC_MIN_HZ}
        low |= {item.name for item in map(self.new.highest, self.new.outputs) if item and item.freq < SUBSONIC_MIN_HZ}
        missing = set()
        if ported:
            channels = self._role('sub_channels', _SUB, _SUB, _SUBSONIC)
            missing, more = self._highpasses(channels, floor)
            low |= more
            if missing or not channels and not low:
                self.add('FAIL', 'SUBSONIC_HPF_MISSING', 'no active subsonic high-pass on '
                         + (f'ported subwoofer {_outputs_text(missing)}' if missing else 'any subwoofer output')
                         + f'; at least {floor:g} Hz is required')
        for name in sorted(low):
            self.add('FAIL', 'SUBSONIC_HPF_TOO_LOW', f'subsonic high-pass {name!a} is at '
                     f'{self.new.filters[name].freq:g} Hz; at least {floor:g} Hz is required')
        for item in self.diff['pipeline']['removed_safety_filters']:
            if item['role'] == 'subsonic_highpass' and not (missing or low):
                self.add('WARN', 'SUBSONIC_HPF_REMOVED', f"subsonic high-pass {item['name']!a} is {item['reason']} on "
                         f"{_outputs_text(item['channels'])}; a ported subwoofer needs it")

    def delays(self):
        for item in self.new.filters.values():
            if item.delay_ms is not None and not DELAY_MIN_MS <= item.delay_ms <= DELAY_MAX_MS:
                self.add('FAIL', 'DELAY_OUT_OF_BOUNDS', f'delay {item.name!a} is {item.delay_ms:g} ms; it must be from '
                         f'{DELAY_MIN_MS:g} to {DELAY_MAX_MS:g} ms')

    def policy(self):
        cap, restart = self.metadata.get('play_cap_min'), self.metadata.get('systemd_restart')
        if cap is not None and cap > PLAY_CAP_MAX_MIN:
            self.add('FAIL', 'PLAY_CAP_EXCEEDED', f'the play cap is {cap:g} min; at most {PLAY_CAP_MAX_MIN} is allowed')
        if restart is not None and restart != 'no':
            self.add('FAIL', 'SYSTEMD_RESTART_UNSAFE', f'systemd Restart is {_show(restart)}; it must be "no", so that '
                     'nothing starts to play again by itself')

    def devices(self):
        devices = self.diff['devices']
        rate = devices['samplerate']
        if rate['changed'] and not devices['resampler_enabled']['after']:
            self.add('WARN', 'SAMPLERATE_CHANGE_NO_RESAMPLER',
                     f"the sample rate goes from {rate['before']} to {rate['after']} Hz without a resampler")
        for side in ('capture', 'playback'):
            count = devices[side]['channels']
            if count['changed']:
                self.add('WARN', 'CHANNEL_COUNT_CHANGED', f"{side} goes from {count['before']} to {count['after']} "
                         'channels; verify the routing again')

    def jumps(self):
        def gain(view, name):
            item = view.filters.get(name)
            return item.gain_db if item and item.gain_db is not None and name in view.active else 0.0

        deltas = {item['name']: item['gain_delta_db'] or 0.0 for item in self.diff['filters']['modified']}
        found = []
        for name in sorted(self.old.filters.keys() | self.new.filters.keys()):
            # One that is added, removed or bypassed changes the level by its whole gain.
            effective = _tidy(gain(self.new, name) - gain(self.old, name))
            found.append((f'filter {name!a}', max(deltas.get(name, 0.0), effective, key=abs)))
        found += [(f"mixer {edge['mixer']!a} dest {edge['dest']} channel {edge['src']}", edge['gain_delta_db'])
                  for edge in self.diff['mixers']['modified']]
        for what, delta in found:
            if abs(delta) > GAIN_JUMP_DB:
                self.add('WARN', 'LARGE_GAIN_JUMP',
                         f'{what} changes by {delta:+g} dB in one step; more than {GAIN_JUMP_DB:g} dB')

    def slopes(self):
        risk = 'check polarity and phase at the crossover'
        told = set()
        for item in self.diff['filters']['modified']:
            if item['slope_change']:
                told |= {(view.filters[item['name']].band, view.filters[item['name']].freq)
                         for view in (self.old, self.new)}
                self.add('WARN', 'CROSSOVER_SLOPE_CHANGE',
                         f"filter {item['name']!a} goes from {item['slope_change'].replace('->', 'to')}; {risk}")
        cascades = {}
        for channel in self.old.outputs.keys() & self.new.outputs.keys():
            old, new = self.old.slopes(channel), self.new.slopes(channel)
            for key in (old.keys() & new.keys()) - told:
                if old[key] != new[key]:
                    cascades.setdefault((*key, old[key], new[key]), set()).add(channel)
        for (band, freq, old, new), channels in sorted(cascades.items()):
            self.add('WARN', 'CROSSOVER_SLOPE_CHANGE', f'the {band} at {freq:g} Hz on {_outputs_text(channels)} goes '
                     f'from order {old} to {new}; {risk}')

    def unjudged(self):
        changed = {item['name'] for item in self.diff['filters']['modified']} | {*self.diff['filters']['added']}
        for name in sorted(changed):
            if self.new.filters[name].unjudged:
                self.add('INFO', 'GAIN_NOT_JUDGED',
                         f'the gain of filter {name!a} cannot be judged from its parameters; measure it')


def _load_complete(source, side):
    """A configuration that CamillaDSP could run, not only a part of one."""
    try:
        config = load_dsp_config(source)
        if _rate(config) is None or _channel_count(config, 'playback') is None:
            raise DspMigratorError('devices.samplerate and devices.playback.channels are required')
    except DspMigratorError as error:
        raise DspMigratorError(f'{side}: {error}') from None
    return config


def evaluate_migration(before, after, metadata=None) -> MigrationReport:
    """Judge the change from ``before`` to ``after``, both as ``load_dsp_config`` takes them.

    ``metadata`` may have ``biamp``, ``ported_sub``, ``require_limiter``, ``port_tune_hz``, ``play_cap_min``,
    ``systemd_restart``, ``tweeter_channels``, ``sub_channels``, ``title`` and ``notes``.
    """
    before, after = _load_complete(before, 'before'), _load_complete(after, 'after')
    metadata = _check_metadata(metadata)
    diff = _diff(before, after)
    findings = _Gate(before, after, metadata, diff).run()
    counts = Counter(item.severity for item in findings)
    verdict = next((name for name in ('FAIL', 'WARN') if counts[name]), 'PASS')
    hashes = {'before_sha256': config_sha256(before), 'after_sha256': config_sha256(after)}
    outcome = {'FAIL': 'the cutover is blocked', 'WARN': 'the cutover is allowed after a review',
               'PASS': 'the cutover is allowed'}[verdict]
    same = '; both configurations are the same' if len(set(hashes.values())) == 1 else ''
    return MigrationReport(
        verdict=verdict, blocked=verdict == 'FAIL', **hashes, findings=findings, diff=diff,
        cutover_plan=build_cutover_plan(before, after, verdict=verdict, **hashes), metadata=metadata,
        summary=f"{verdict}: {counts['FAIL']} violation(s), {counts['WARN']} warning(s); {outcome}{same}")


def build_cutover_plan(before, after, *, verdict, before_sha256, after_sha256) -> dict:
    """The ordered steps of a cutover without a thump, and those that undo it. Nothing is carried out."""
    before, after = load_dsp_config(before), load_dsp_config(after)
    if verdict not in ('PASS', 'WARN', 'FAIL'):
        raise DspMigratorError(f'unknown verdict {_show(verdict)}')
    for side, config, stated in (('before', before, before_sha256), ('after', after, after_sha256)):
        if config_sha256(config) != stated:
            raise DspMigratorError(f'{side}_sha256 is not the hash of {side}')
    outputs = sorted(_View(before).outputs.keys() | _View(after).outputs.keys())
    mute = ('mute_outputs', f'Mute {_outputs_text(outputs)} before anything is reloaded, so that nothing thumps.',
            {'outputs': outputs})
    unmute = ('unmute_ramp', 'Unmute with a slow ramp up to the headroom of the configuration, never above 0 dB.',
              {'outputs': outputs, 'max_gain_db': 0.0})

    def steps(items, on_failure):
        return [{'step': number, 'action': action, 'description': text, **values,
                 'on_failure': on_failure if number > 1 else 'abort'}
                for number, (action, text, values) in enumerate(items, 1)]

    forward = steps([
        ('snapshot_current_sha256', 'Verify that the live configuration has before_sha256, and write a backup of it.',
         {'expected_sha256': before_sha256}),
        mute,
        ('write_candidate_atomic', 'Write the candidate to a temporary file, fsync it, rename it over the live one and '
         'verify after_sha256.', {'expected_sha256': after_sha256}),
        ('camilladsp_check', 'Validate the candidate with camilladsp --check.', {'expected_sha256': after_sha256}),
        ('reload_and_zero_check', 'Reload CamillaDSP while muted. Verify silence at the outputs and an active limiter.',
         {'expected_sha256': after_sha256}),
        unmute], 'rollback')
    rollback = steps([
        mute,
        ('restore_snapshot_atomic', 'Replace the candidate (after_sha256) by the backup through a temporary file, '
         'fsync and rename, and verify before_sha256.',
         {'replaces_sha256': after_sha256, 'expected_sha256': before_sha256}),
        ('camilladsp_check', 'Validate the restored configuration with camilladsp --check.',
         {'expected_sha256': before_sha256}),
        ('reload_and_zero_check', 'Reload CamillaDSP while muted. Verify silence at the outputs and an active limiter.',
         {'expected_sha256': before_sha256}),
        unmute], 'stay_muted')
    rollback[0]['on_failure'] = 'power_off_amplifiers'
    return {'allowed': verdict != 'FAIL', 'blocked': verdict == 'FAIL', 'verdict': verdict,
            'hash': 'sha256 of the canonical JSON', 'before_sha256': before_sha256, 'after_sha256': after_sha256,
            'steps': forward, 'rollback': rollback}


# --- presets ----------------------------------------------------------------------------------------------------------

def _combo(kind, freq, order=4):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': order}}


def _peaking(freq, q, gain):
    return {'type': 'Biquad', 'parameters': {'type': 'Peaking', 'freq': freq, 'q': q, 'gain': gain}}


def _base_config():
    """Bi-amped speakers and one ported subwoofer that is tuned to 28 Hz."""
    def step(channels, *names):
        return {'type': 'Filter', 'channels': channels, 'names': [*names, 'output_limiter']}

    return {
        'devices': {
            'samplerate': 48000, 'chunksize': 1024,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': 5, 'device': 'PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}},
        'filters': {
            'headroom': {'type': 'Gain', 'parameters': {'gain': -6.0, 'inverted': False}},
            'tweeter_highpass': _combo('LinkwitzRileyHighpass', 2000),
            'woofer_lowpass': _combo('LinkwitzRileyLowpass', 2000),
            'woofer_highpass': _combo('LinkwitzRileyHighpass', 80),
            'sub_lowpass': _combo('LinkwitzRileyLowpass', 80),
            'sub_subsonic': _combo('ButterworthHighpass', 25),
            'sub_delay': {'type': 'Delay', 'parameters': {'delay': 1.0, 'unit': 'ms'}},
            'woofer_peq_1': _peaking(125, 4.0, -3.0),
            'sub_peq_1': _peaking(38, 5.0, -4.0),
            'output_limiter': {'type': 'Limiter', 'parameters': {'clip_limit': -1.0, 'soft_clip': False}}},
        'mixers': {'route': {
            'channels': {'in': 2, 'out': 5},
            'labels': ['tweeter_left', 'tweeter_right', 'woofer_left', 'woofer_right', 'sub'],
            'mapping': [*({'dest': dest, 'sources': [{'channel': dest % 2, 'gain': 0.0}]} for dest in range(4)),
                        {'dest': 4, 'sources': [{'channel': 0, 'gain': -6.02}, {'channel': 1, 'gain': -6.02}]}]}},
        'pipeline': [
            {'type': 'Filter', 'channels': [0, 1], 'names': ['headroom']}, {'type': 'Mixer', 'name': 'route'},
            step([0, 1], 'tweeter_highpass'), step([2, 3], 'woofer_highpass', 'woofer_lowpass', 'woofer_peq_1'),
            step([4], 'sub_subsonic', 'sub_lowpass', 'sub_peq_1', 'sub_delay')]}


def _preset(description, verdict, codes=(), *, drop=(), **parameters):
    """The base and a copy of it with other filter parameters and without the filters in ``drop``."""
    before, after = _base_config(), _base_config()
    for name, values in parameters.items():
        if name == 'devices':
            after['devices'].update(values)
        else:
            after['filters'][name]['parameters'].update(values)
    for name in drop:
        del after['filters'][name]
        for step in after['pipeline']:
            if name in step.get('names', ()):
                step['names'].remove(name)
    return {'description': description, 'expected_verdict': verdict, 'expected_codes': list(codes),
            'before': before, 'after': after,
            'metadata': {'biamp': True, 'ported_sub': True, 'port_tune_hz': 28.0, 'require_limiter': True,
                         'play_cap_min': 240, 'systemd_restart': 'no'}}


PRESETS = {
    'room-eq-cut-update': _preset(
        'Room correction with other cuts', 'PASS',
        woofer_peq_1={'freq': 118, 'gain': -4.5}, sub_peq_1={'q': 4.0, 'gain': -6.0}),
    'sub-delay-refinement': _preset(
        'Subwoofer delay from 1.0 to 3.25 ms', 'PASS', sub_delay={'delay': 3.25}),
    'sample-rate-switch': _preset(
        'From 48 to 96 kHz without a resampler', 'WARN', ['SAMPLERATE_CHANGE_NO_RESAMPLER'],
        devices={'samplerate': 96000}),
    'crossover-slope-lr4-to-lr2': _preset(
        'Subwoofer crossover from LR4 to LR2, which needs one side inverted', 'WARN', ['CROSSOVER_SLOPE_CHANGE'],
        woofer_highpass={'order': 2}, sub_lowpass={'order': 2}),
    'positive-eq-boost': _preset(
        'A dip filled with +2 dB', 'FAIL', ['POSITIVE_GAIN_VIOLATION'], woofer_peq_1={'gain': 2.0}),
    'limiter-removed': _preset(
        'The limiter is gone from every output', 'FAIL', ['LIMITER_REMOVED'], drop=['output_limiter']),
    'tweeter-hpf-lowered': _preset(
        'Tweeter high-pass from 2000 down to 500 Hz', 'FAIL', ['TWEETER_HPF_TOO_LOW'], tweeter_highpass={'freq': 500}),
    'negative-delay-and-subsonic-missing': _preset(
        'A delay of -2.5 ms, and a ported subwoofer without its subsonic high-pass', 'FAIL',
        ['SUBSONIC_HPF_MISSING', 'DELAY_OUT_OF_BOUNDS'], drop=['sub_subsonic'], sub_delay={'delay': -2.5}),
}


def list_presets() -> list:
    """Name, description and expected verdict of every preset."""
    return [{'name': name, 'description': item['description'], 'expected_verdict': item['expected_verdict']}
            for name, item in PRESETS.items()]


def get_preset(name) -> dict:
    """A copy of one preset: ``before``, ``after``, ``metadata`` and what is expected of them."""
    if not isinstance(name, str) or name not in PRESETS:
        raise DspMigratorError(f"unknown preset {_show(name)}; known are {', '.join(PRESETS)}")
    return {'name': name, **copy.deepcopy(PRESETS[name])}


# --- rendering --------------------------------------------------------------------------------------------------------

def _diff_lines(diff):
    """The differences, one line for each."""
    devices, lines = diff['devices'], []
    pairs = [(key, devices[key]) for key in ('samplerate', 'chunksize', 'resampler_enabled', 'resampler_type')]
    pairs += [(f'{side} {key}', devices[side][key]) for side in ('capture', 'playback')
              for key in ('channels', 'format', 'type')]
    lines += [f"{key}: {_show(item['before'])} -> {_show(item['after'])}" for key, item in pairs if item['changed']]
    others = [*devices['other_changed'], *(f'{side} {key}' for side in ('capture', 'playback')
                                           for key in devices[side]['other_changed'])]
    lines += [f'devices: {key!a} changed' for key in others]
    for what in ('added', 'removed'):
        lines += [f'filter {name!a} {what}' for name in diff['filters'][what]]
    for item in diff['filters']['modified']:
        changes = [f"{key!a} {_show(value['before'])} -> {_show(value['after'])}"
                   for key, value in item['changed_params'].items()]
        if item['type_before'] != item['type_after']:
            changes.insert(0, f"type {item['type_before']!a} -> {item['type_after']!a}")
        if not changes:                             # the same number of samples at another rate
            changes = [f"delay {item['delay_delta_ms']:+g} ms"]
        lines.append(f"filter {item['name']!a}: {', '.join(changes)}")
    for what in ('added', 'removed', 'modified'):
        for edge in diff['mixers'][what]:
            text = f"mixer {edge['mixer']!a} channel {edge['src']} -> dest {edge['dest']}"
            if what == 'modified':
                flags = [name for name in ('inverted', 'mute') if edge[name + '_changed']]
                text += f": {edge['gain_delta_db']:+g} dB" + ''.join(f', {name} changed' for name in flags)
            else:
                text += f" {what} at {edge['gain_db']:g} dB"
            lines.append(text)
    pipeline = diff['pipeline']
    if pipeline['order_changed']:
        lines.append('pipeline: another order')
    for key, what in (('stages_added', 'added'), ('stages_removed', 'removed'), ('newly_bypassed', 'bypassed')):
        lines += [f"pipeline: {stage['type']} {', '.join(map(ascii, stage['names']))} on "
                  f"{'all channels' if stage['channels'] is None else stage['channels']} {what}"
                  for stage in pipeline[key]]
    lines += [f"protection lost: {item['role']} {item['name']!a} {item['reason']}"
              for item in pipeline['removed_safety_filters']]
    return lines + [f'section {key!a} changed' for key in diff['other_changed']] or ['no difference']


def render_text(report: MigrationReport) -> str:
    """The report for a terminal."""
    plan = report.cutover_plan
    lines = [report.summary, f'  before  {report.before_sha256}', f'  after   {report.after_sha256}', 'Changes:']
    lines += [f'  - {line}' for line in _diff_lines(report.diff)]
    lines += ['Findings:', *(f'  [{item.severity}] {item.code}: {item.message}' for item in report.findings)]
    if not report.findings:
        lines.append('  none')
    for title, key in (('Cutover', 'steps'), ('Rollback', 'rollback')):
        lines.append(f"{title}{' (BLOCKED, do not carry out)' if plan['blocked'] and key == 'steps' else ''}:")
        lines += [f"  {step['step']}. {step['action']}: {step['description']}" for step in plan[key]]
    return '\n'.join([*lines, SAFETY_NOTE])


def _escape(text):
    return re.sub(r'([\\`*_<>|\[\]])', r'\\\1', text)


def render_markdown(report: MigrationReport) -> str:
    """The report as Markdown, for a pull request or a log."""
    plan = report.cutover_plan
    lines = [f'# DSP migration: {report.verdict}', '', _escape(report.summary), '',
             f'- Before: `{report.before_sha256}`', f'- After: `{report.after_sha256}`', '', '## Findings', '']
    lines += [f'- **{item.severity}** `{item.code}`: {_escape(item.message)}' for item in report.findings] or ['None.']
    lines += ['', '## Changes', '', *(f'- {_escape(line)}' for line in _diff_lines(report.diff))]
    for title, key in (('Cutover', 'steps'), ('Rollback', 'rollback')):
        lines += ['', f'## {title}', '']
        if plan['blocked'] and key == 'steps':
            lines += ['**BLOCKED: do not carry out these steps.**', '']
        lines += [f"{step['step']}. `{step['action']}`: {_escape(step['description'])}" for step in plan[key]]
    return '\n'.join([*lines, '', f'*{SAFETY_NOTE}*'])


# --- command line -----------------------------------------------------------------------------------------------------

def _emit(text, stream):
    """Print a text. If the reader, like head, has stopped, that is no error, and the exit status still counts."""
    if stream is None:                              # closed; print would take stdout in place of a closed stderr
        return
    try:
        print(text, file=stream, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, stream.fileno())
        os.close(sink)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _emit(f"error: {' '.join(message.split())}", sys.stderr)
        self.exit(2)

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'), sys.stdout)
        else:
            super().print_help(file)


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.dsp_migrator', allow_abbrev=False,
        description='Compare two CamillaDSP configurations and judge whether the change is safe. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail (with --all: any fail), 2 invalid input or wrong arguments.')
    parser.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    parser.add_argument('--preset', metavar='NAME', help='evaluate one preset')
    parser.add_argument('--all', action='store_true', help='evaluate every preset')
    parser.add_argument('--before', metavar='PATH', help='current configuration, YAML or JSON')
    parser.add_argument('--after', metavar='PATH', help='new configuration, YAML or JSON')
    parser.add_argument('--metadata', metavar='PATH', help='metadata, YAML or JSON')
    parser.add_argument('--metadata-json', metavar='JSON', help='metadata; replaces values of --metadata')
    parser.add_argument('--biamp', action='store_true', default=None, help='there are tweeters on their own outputs')
    parser.add_argument('--port-tune-hz', type=float, metavar='HZ', help='tuning of the ported subwoofer')
    parser.add_argument('--play-cap-min', type=float, metavar='MIN', help='play cap, at most 240')
    parser.add_argument('--systemd-restart', metavar='VALUE', help='Restart= of the systemd unit, must be no')
    parser.add_argument('--json', action='store_true', help='print JSON')
    parser.add_argument('--emit-markdown', action='store_true', help='print Markdown')
    return parser


def _cli_metadata(options):
    """The metadata of the command line. The options replace --metadata-json, and that replaces --metadata."""
    result = {}
    for option, source in (('--metadata', options.metadata and Path(options.metadata)),
                           ('--metadata-json', options.metadata_json)):
        if source is None:
            continue
        try:
            result |= _load(source, MAX_DEPTH, MAX_BYTES) if option == '--metadata' else \
                _clean_object(_parse_json(source, MAX_DEPTH))
        except DspMigratorError as error:
            raise DspMigratorError(f'{option}: {error}') from None
    for key in ('biamp', 'port_tune_hz', 'play_cap_min', 'systemd_restart'):
        if getattr(options, key) is not None:
            result[key] = getattr(options, key)
    return result


def _clean_object(value):
    if not isinstance(value, dict):
        raise DspMigratorError(f'an object is required, not {type(value).__name__}')
    return value


def _run(options):
    """The text to print and the exit status."""
    files = options.before is not None or options.after is not None
    if options.json and options.emit_markdown:
        raise DspMigratorError('--json and --emit-markdown exclude each other')
    if sum((options.list_presets, options.preset is not None, options.all, files)) != 1:
        raise DspMigratorError('exactly one of --list-presets, --preset, --all, or --before with --after is required')
    if files and None in (options.before, options.after):
        raise DspMigratorError('--before and --after are required together')
    if options.list_presets:
        if options.json:
            return json.dumps(list_presets(), indent=2, allow_nan=False), 0
        line = '- `{name}` ({expected_verdict}): {description}' if options.emit_markdown else \
            '{name:<36} {expected_verdict:<5} {description}'
        return '\n'.join(line.format(**item) for item in list_presets()), 0
    metadata = _cli_metadata(options)
    if files:
        reports = {None: evaluate_migration(load_dsp_config_file(options.before), load_dsp_config_file(options.after),
                                            metadata)}
    else:
        reports = {}
        for name in PRESETS if options.all else [options.preset]:
            preset = get_preset(name)
            reports[name] = evaluate_migration(preset['before'], preset['after'], {**preset['metadata'], **metadata})
    status = int(any(report.blocked for report in reports.values()))
    if options.json:
        plain = [report.to_dict() if name is None else {'preset': name, **report.to_dict()}
                 for name, report in reports.items()]
        return json.dumps(plain if options.all else plain[0], indent=2, allow_nan=False), status
    if options.emit_markdown:
        return '\n\n'.join(('' if name is None else f'<!-- preset: {name} -->\n') + render_markdown(report)
                           for name, report in reports.items()), status
    return '\n\n'.join(('' if name is None else f'Preset {name}\n') + render_text(report)
                       for name, report in reports.items()), status


def main(argv=None):
    """Evaluate and print. 0 is pass or warn, 1 fail, 2 invalid input."""
    options = _parser().parse_args(argv)
    try:
        text, status = _run(options)
    except DspMigratorError as error:
        _emit(f"error: {' '.join(str(error).split())}", sys.stderr)
        return 2
    _emit(text, sys.stdout)
    return status


if __name__ == '__main__':
    sys.exit(main())
