"""Cut-only LUFS normalization of several sources with a true-peak guard, for one listening level (stdlib only).

``audit_lufs_normalizer(...)`` judges a set of sources, or a ``preset``, and returns a frozen
``LufsNormalizerReport``; ``to_dict()`` is plain JSON. The parts are also there on their own:
``compute_source_trims``, ``effective_target_lufs``, ``assert_cut_only``, ``camilladsp_config``, ``camilladsp_yaml``
and ``list_presets``.

Every invalid value raises ``LufsNormalizerError``, a ``ValueError`` whose message starts with the name of the
parameter. Bools, NaN, infinities and texts are no numbers.

Each source has a ``name``, ``integrated_lufs``, ``true_peak_dbtp``, ``lra_lu`` and, if wanted, ``manual_trim_db``.

Trims, all in dB and never above 0:

* Anchor ``target``: the effective target is target_lufs + quiet_offset_db. Anchor ``quietest``: it is that or the
  loudness of the quietest source, whichever is lower, so that all sources can meet it with cuts alone.
* Loudness trim = effective target - integrated_lufs, at most 0. A source below the target gets no digital boost: it
  stays quieter than the others, and that warns.
* True-peak guard = max_true_peak_dbtp - (true peak + loudness trim), at most 0.
* Final trim = loudness trim + true-peak guard + manual trim.

Judgements:

* Fails: a manual trim or a quiet offset above 0 dB, a limiter outside -12.0 to -0.1 dBFS, and a session above 240 min,
  the 4-hour play cap of Garage Audio. The limits themselves pass.
* Warns: a source below the target, and a peak-to-loudness ratio (true peak - integrated loudness) below 6 dB. Such a
  stream has nearly no pauses in which a voice coil can cool.
* Only noted: sources more than 6 dB apart, a true-peak guard at work, and a limiter below the peaks.

What was refused is never part of the result: a refused boost counts as 0 dB, a limiter that is too high becomes
-1.0 dBFS and one that is too low -12.0 dBFS. So the CamillaDSP configuration is cut-only also for a failed report.

CamillaDSP: one Gain filter per source and one limiter. The gains are alternatives for one stereo input, on which one
source plays at a time; in series they would add up. The pipeline has the gain of the chosen source or, if none is
chosen, the deepest cut, which is safe for every source.

Read-only: nothing here opens a device or a network connection, plays or applies a setting. The only file ever read is
the one given with ``--input``. The values are taken as stated.
"""
from __future__ import annotations

import argparse
import copy
import dataclasses
import json
import math
import os
import re
import stat
import sys
import unicodedata
from typing import Optional

SCHEMA_VERSION = 1

# Safety limits. What is outside them fails.
LIMITER_DB = (-12.0, -0.1)                  # equal to audio_device.LIMITER_DB
PLAY_CAP_MIN = 240.0                        # as in loudness_contour_advisor
MAX_GAIN_DB = 0.0

# Accepted values: low, high, unit. What is outside them is invalid; an infinite limit is judged instead.
LIMITS = {
    'integrated_lufs': (-70.0, 3.0, 'LUFS'), 'true_peak_dbtp': (-70.0, 12.0, 'dBTP'), 'lra_lu': (0.0, 60.0, 'LU'),
    'manual_trim_db': (-60.0, math.inf, 'dB'), 'target_lufs': (-40.0, -5.0, 'LUFS'),
    'max_true_peak_dbtp': (-6.0, -0.3, 'dBTP'), 'quiet_offset_db': (-40.0, math.inf, 'dB'),
    'limiter_dbfs': (-math.inf, math.inf, 'dBFS'), 'session_minutes': (0.0, math.inf, 'min')}
ANCHOR_MODES = ('target', 'quietest')
DEFAULT_TARGET_LUFS, DEFAULT_MAX_TRUE_PEAK_DBTP, DEFAULT_LIMITER_DBFS = -16.0, -1.0, -1.0

# Judgements.
MIN_PLR_DB = 6.0
NOTED_SPREAD_DB = 6.0

MAX_SOURCES, MAX_NAME = 32, 64
MAX_INPUT_BYTES, MAX_INPUT_DEPTH = 1024 * 1024, 32
CHANNELS = (0, 1)
LIMITER_NAME = 'lufs_limiter'


def _preset(description, *sources, **values):
    keys = ('name', 'integrated_lufs', 'true_peak_dbtp', 'lra_lu', 'manual_trim_db')
    return {'description': description, 'sources': [dict(zip(keys, source)) for source in sources], **values}


PRESETS = {
    'mixed-garage-sources': _preset(
        'pop, classic rock and a podcast, all met at -16 LUFS',
        ('Spotify Connect', -8.5, -0.3, 5.0), ('AirPlay Classic Rock', -13.5, -0.8, 9.0),
        ('Podcast', -16.0, -1.5, 6.0),
        target_lufs=-16.0, limiter_dbfs=-1.0, session_minutes=120.0),
    'vinyl-anchored-20lufs': _preset(
        'digital sources cut down to a record player at -20 LUFS',
        ('Vinyl Phono Aux', -20.0, -3.5, 11.0), ('Classic Rock', -14.0, -1.0, 9.0),
        ('Spotify Pop', -9.0, -0.2, 5.0),
        target_lufs=-16.0, anchor_mode='quietest', limiter_dbfs=-1.0, session_minutes=180.0),
    'quiet-hours-night-6db': _preset(
        'night listening, 6 dB below the usual target',
        ('Spotify', -9.0, -0.4, 6.0), ('Podcast', -16.0, -1.5, 6.0), ('AirPlay Jazz', -15.0, -2.0, 12.0),
        target_lufs=-16.0, quiet_offset_db=-6.0, limiter_dbfs=-2.0, session_minutes=90.0),
    'brickwalled-edm-stream': _preset(
        'a hyper-compressed stream next to a podcast',
        ('Brickwalled EDM', -5.5, -0.1, 2.5), ('Podcast', -16.0, -1.5, 6.0),
        target_lufs=-16.0, limiter_dbfs=-1.0, session_minutes=120.0),
    'quiet-phono-under-target': _preset(
        'a record player that is quieter than the target and gets no digital boost',
        ('Quiet Phono Aux', -20.0, -4.0, 11.0), ('Spotify', -9.0, -0.5, 6.0),
        target_lufs=-16.0, anchor_mode='target', limiter_dbfs=-1.0, session_minutes=120.0),
    'positive-boost-requested': _preset(
        'a digital boost of 3 dB is requested, which is refused',
        ('Quiet Podcast', -16.0, -3.0, 7.0, 3.0), ('Spotify', -9.0, -0.5, 6.0),
        target_lufs=-16.0, limiter_dbfs=-1.0, session_minutes=120.0),
    'unsafe-limiter-0dbfs': _preset(
        'a limiter at 0 dBFS, which protects nothing',
        ('Spotify', -9.0, -0.5, 6.0), ('Podcast', -16.0, -1.5, 6.0),
        target_lufs=-16.0, limiter_dbfs=0.0, session_minutes=120.0),
    'play-cap-over-240m': _preset(
        'five hours of music, longer than the 4-hour play cap',
        ('Spotify', -9.0, -0.5, 6.0), ('Podcast', -16.0, -1.5, 6.0),
        target_lufs=-16.0, limiter_dbfs=-1.0, session_minutes=300.0),
}

SEVERITIES = ('PASS', 'WARN', 'FAIL')
ASSUMPTIONS = (
    'The loudness is the integrated one of ITU-R BS.1770, and each value stands for all that the source plays. A '
    'single track can be louder or quieter.',
    'True peaks are measured with oversampling. Plain sample peaks are lower and hide inter-sample overs.',
    'The loudness range is reported but not judged.',
    'One source plays at a time. Several at once add up, and only the limiter holds them then.')
SAFETY_NOTE = ('Read-only: nothing was changed. This is an estimate from stated values and not a measurement. Turn the '
               'volume down before you load or remove the filters, and raise it slowly.')


class LufsNormalizerError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a LufsNormalizerError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _is_finite(value):
    """Whether this is an int or float, no bool, that is finite also as a float."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                   # an int that is too large for a float
        return False


def _number(value, name):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    low, high, unit = LIMITS[name]
    if not _is_finite(value) or not low <= value <= high or (name == 'session_minutes' and value == 0):
        if name == 'session_minutes':
            words = 'above 0'
        elif math.isinf(low):
            words = 'in'
        else:
            words = f'of at least {low:g}' if math.isinf(high) else f'from {low:g} to {high:g}'
        raise LufsNormalizerError(f'{name}: must be a finite number {words} {unit}')
    return float(value) + 0.0               # no -0.0


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise LufsNormalizerError(f"{name}: must be one of {', '.join(allowed)}")
    return value


# ---- numbers -------------------------------------------------------------------------------------
def _tidy(value, digits=6):
    return round(value, digits) + 0.0       # no -0.0


def _plain(value):
    """A dataclass value as JSON types, with rounded numbers."""
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return _tidy(value) if type(value) is float else value


def _fixed(value, width):
    """A table cell with two decimals. A cut that rounds to nothing is 0.00 and not -0.00."""
    return f'{_tidy(value, 2):>{width}.2f}'


def _text(value):
    """A number as stated, without needless zeros."""
    return f'{value:.10g}'


# ---- sources -------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class SourceLoudness:
    """The stated values of one source, validated."""

    name: str
    integrated_lufs: float
    true_peak_dbtp: float
    lra_lu: float
    manual_trim_db: Optional[float] = None

    def __post_init__(self):
        name = self.name
        if type(name) is not str or not 1 <= len(name) <= MAX_NAME or not name.isprintable() or name != name.strip():
            raise LufsNormalizerError(f'name: must be printable text of 1 to {MAX_NAME} characters without blanks '
                                      'around it')
        for key in ('integrated_lufs', 'true_peak_dbtp', 'lra_lu', 'manual_trim_db'):
            value = getattr(self, key)
            if key != 'manual_trim_db' or value is not None:
                object.__setattr__(self, key, _number(value, key))

    def to_dict(self):
        """The source as plain JSON, not rounded."""
        return dataclasses.asdict(self)


_SOURCE_FIELDS = tuple(field.name for field in dataclasses.fields(SourceLoudness))


def _source(value, label):
    if isinstance(value, SourceLoudness):
        return value
    if type(value) is not dict:
        raise LufsNormalizerError(f'{label}: must be an object')
    if any(key not in _SOURCE_FIELDS for key in value):
        raise LufsNormalizerError(f"{label}: has an unknown field; known are {', '.join(_SOURCE_FIELDS)}",
                                  'unknown_field')
    for key in _SOURCE_FIELDS[:4]:
        if value.get(key) is None:
            raise LufsNormalizerError(f'{label}.{key}: is required', 'missing_field')
    try:
        return SourceLoudness(**value)
    except LufsNormalizerError as error:
        raise LufsNormalizerError(f'{label}.{error.message}', error.code) from None


def _sources(values):
    if type(values) not in (list, tuple) or not 1 <= len(values) <= MAX_SOURCES:
        raise LufsNormalizerError(f'sources: must be a list of 1 to {MAX_SOURCES} sources')
    found, names = [], set()
    for index, value in enumerate(values):
        source = _source(value, f'sources[{index}]')
        key = unicodedata.normalize('NFC', source.name.casefold())      # one accented letter has two spellings
        if key in names:
            raise LufsNormalizerError(f'sources[{index}].name: is a duplicate; upper and lower case do not count')
        names.add(key)
        found.append(source)
    return tuple(found)


def _filter_names(sources):
    """A plain and unique filter name for every source."""
    names = []
    for source in sources:
        ascii_name = unicodedata.normalize('NFKD', source.name).encode('ascii', 'ignore').decode().lower()
        stem = 'trim_' + (re.sub('[^a-z0-9]+', '_', ascii_name).strip('_')[:40].strip('_') or 'source')
        name, number = stem, 2
        while name in names:
            name, number = f'{stem}_{number}', number + 1
        names.append(name)
    return names


# ---- trims ---------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class SourceTrim:
    """The trims of one source. ``manual_trim_db`` is what is used: 0 if it was refused."""

    name: str
    filter_name: str
    integrated_lufs: float
    true_peak_dbtp: float
    lra_lu: float
    plr_db: float
    effective_target_lufs: float
    under_target_db: float
    loudness_trim_db: float
    true_peak_guard_db: float
    manual_trim_db: float
    manual_trim_refused: bool
    final_trim_db: float
    post_trim_lufs: float
    post_trim_true_peak_dbtp: float

    def to_dict(self):
        """The trims as plain JSON."""
        return _plain(dataclasses.asdict(self))


def _anchor(sources, target_lufs, quiet_offset_db, anchor_mode):
    """The effective target of validated values."""
    target = target_lufs + quiet_offset_db
    if anchor_mode == 'quietest':
        target = min(target, *(source.integrated_lufs for source in sources))
    return _tidy(target)


def _no_boost(quiet_offset_db):
    offset = _number(quiet_offset_db, 'quiet_offset_db')
    if offset > MAX_GAIN_DB:
        raise LufsNormalizerError('quiet_offset_db: must not be above 0 dB; digital boost is forbidden',
                                  'positive_gain_forbidden')
    return offset


def effective_target_lufs(sources, target_lufs=DEFAULT_TARGET_LUFS, quiet_offset_db=0.0, anchor_mode='target'):
    """The loudness that all sources are cut down to."""
    return _anchor(_sources(sources), _number(target_lufs, 'target_lufs'), _no_boost(quiet_offset_db),
                   _choice(anchor_mode, 'anchor_mode', ANCHOR_MODES))


def compute_source_trims(sources, target_lufs=DEFAULT_TARGET_LUFS, max_true_peak_dbtp=DEFAULT_MAX_TRUE_PEAK_DBTP,
                         quiet_offset_db=0.0, anchor_mode='target'):
    """One SourceTrim for each source, none of them above 0 dB.

    A ``quiet_offset_db`` above 0 dB raises. A ``manual_trim_db`` above 0 dB is not used and marked with
    ``manual_trim_refused``; ``audit_lufs_normalizer`` fails for both.
    """
    sources = _sources(sources)
    ceiling = _number(max_true_peak_dbtp, 'max_true_peak_dbtp')
    target = effective_target_lufs(sources, target_lufs, quiet_offset_db, anchor_mode)
    trims = []
    for source, filter_name in zip(sources, _filter_names(sources)):
        stated = source.manual_trim_db or 0.0
        refused = stated > MAX_GAIN_DB
        manual = 0.0 if refused else _tidy(stated)
        wanted = _tidy(target - source.integrated_lufs)
        loudness = min(0.0, wanted)
        guard = min(0.0, _tidy(ceiling - source.true_peak_dbtp - loudness))
        final = _tidy(loudness + guard + manual)
        trims.append(SourceTrim(
            source.name, filter_name, source.integrated_lufs, source.true_peak_dbtp, source.lra_lu,
            _tidy(source.true_peak_dbtp - source.integrated_lufs), target, max(0.0, wanted), loudness, guard, manual,
            refused, final, _tidy(source.integrated_lufs + final), _tidy(source.true_peak_dbtp + final)))
    assert_cut_only(trims, quiet_offset_db)
    return tuple(trims)


# ---- safety --------------------------------------------------------------------------------------
def _unsafe(name, message):
    raise LufsNormalizerError(f'{name}: {message}', 'unsafe_filter')


def _cut(value, name):
    if not _is_finite(value) or value > MAX_GAIN_DB:
        _unsafe(name, 'must be a finite number of at most 0 dB')


def _check_config(config):
    """Only cuts and exactly one safe limiter, which is the last filter of the pipeline."""
    if type(config) is not dict or set(config) != {'filters', 'pipeline'} or type(config['filters']) is not dict:
        _unsafe('config', 'must have filters and a pipeline and nothing else')
    limiters = []
    for key, entry in config['filters'].items():
        name = f'filters[{key}]'
        values = entry.get('parameters') if type(entry) is dict else None
        if type(values) is not dict or set(entry) != {'type', 'parameters'}:
            _unsafe(name, 'must have a type and parameters')
        if entry['type'] == 'Gain':
            _cut(values.get('gain'), f'{name}.gain')
            if not set(values) <= {'gain', 'inverted', 'mute'}:     # a linear scale would turn -3 into a boost
                _unsafe(name, 'has an unknown parameter')
        elif entry['type'] == 'Limiter':
            limit = values.get('clip_limit')
            if not _is_finite(limit) or not LIMITER_DB[0] <= limit <= LIMITER_DB[1]:
                _unsafe(f'{name}.clip_limit', f'must be from {LIMITER_DB[0]:.1f} to {LIMITER_DB[1]:.1f} dBFS')
            limiters.append(key)
        else:
            _unsafe(name, 'must be a Gain or a Limiter')
    if len(limiters) != 1:
        _unsafe('filters', 'exactly one limiter is required')
    steps = config['pipeline']
    if type(steps) is not list or len(steps) != 1 or type(steps[0]) is not dict \
            or set(steps[0]) != {'type', 'channels', 'names'} or steps[0]['type'] != 'Filter':
        _unsafe('pipeline', 'must be one filter step')
    names = steps[0]['names']
    if type(names) is not list or not names or any(type(item) is not str or item not in config['filters']
                                                   for item in names):
        _unsafe('pipeline', 'must name filters that exist')
    if names[-1] != limiters[0] or names.count(limiters[0]) != 1:
        _unsafe('pipeline', 'must end with the limiter')


def assert_cut_only(trims=(), quiet_offset_db=0.0, config=None):
    """Raise LufsNormalizerError unless nothing boosts.

    ``trims`` is a list of SourceTrim or of plain gains in dB. In a CamillaDSP ``config`` every gain, used or not, must
    be at most 0 dB, and its one limiter must be from -12.0 to -0.1 dBFS and come last.
    """
    if type(trims) not in (list, tuple):
        _unsafe('trims', 'must be a list')
    for index, item in enumerate(trims):
        if isinstance(item, SourceTrim):
            for key in ('loudness_trim_db', 'true_peak_guard_db', 'manual_trim_db', 'final_trim_db'):
                _cut(getattr(item, key), f'trims[{index}].{key}')
        else:
            _cut(item, f'trims[{index}]')
    _cut(quiet_offset_db, 'quiet_offset_db')
    if config is not None:
        _check_config(config)


# ---- inputs and results --------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class LufsNormalizerSetup:
    """The stated values, validated. ``session_minutes`` is None if it is not given."""

    sources: tuple
    target_lufs: float = DEFAULT_TARGET_LUFS
    max_true_peak_dbtp: float = DEFAULT_MAX_TRUE_PEAK_DBTP
    quiet_offset_db: float = 0.0
    anchor_mode: str = 'target'
    limiter_dbfs: float = DEFAULT_LIMITER_DBFS
    session_minutes: Optional[float] = None

    def __post_init__(self):
        object.__setattr__(self, 'sources', _sources(self.sources))
        _choice(self.anchor_mode, 'anchor_mode', ANCHOR_MODES)
        for name in ('target_lufs', 'max_true_peak_dbtp', 'quiet_offset_db', 'limiter_dbfs', 'session_minutes'):
            value = getattr(self, name)
            if name != 'session_minutes' or value is not None:
                object.__setattr__(self, name, _number(value, name))

    def to_dict(self):
        """The inputs as plain JSON, not rounded."""
        return {**dataclasses.asdict(self), 'sources': [source.to_dict() for source in self.sources]}


_SETUP_FIELDS = tuple(field.name for field in dataclasses.fields(LufsNormalizerSetup))


@dataclasses.dataclass(frozen=True)
class Finding:
    """One judgement. ``source`` is None if it is about all of them."""

    code: str
    category: str
    severity: str
    message: str
    recommendation: str
    source: Optional[str] = None

    def to_dict(self):
        """The finding as plain JSON."""
        return dataclasses.asdict(self)


@dataclasses.dataclass(frozen=True)
class LufsNormalizerReport:
    """The judged normalization. ``quiet_offset_db`` and ``limiter_dbfs`` are what is used, not what was refused."""

    preset: Optional[str]
    setup: LufsNormalizerSetup
    trims: tuple
    effective_target_lufs: float
    quiet_offset_db: float
    limiter_dbfs: float
    raw_spread_db: float
    normalized_spread_db: float
    findings: tuple
    not_judged: tuple

    @property
    def status(self):
        """The worst severity of all findings."""
        return max((item.severity for item in self.findings), key=SEVERITIES.index)

    @property
    def ok(self):
        """Whether nothing failed."""
        return self.status != 'FAIL'

    def recommendations(self):
        """What to do about everything that did not pass, the failures first."""
        return tuple(item.recommendation for level in ('FAIL', 'WARN') for item in self.findings
                     if item.severity == level)

    def to_dict(self):
        """The report as plain JSON. ``inputs`` are not rounded and give the same judgement again."""
        texts = {level: [item.message for item in self.findings if item.severity == level] for level in SEVERITIES}
        minutes = self.setup.session_minutes
        return {'schema_version': SCHEMA_VERSION, 'kind': 'lufs_normalizer', 'applied': False,
                'live_sound_changed': False, 'ok': self.ok, 'status': self.status, 'preset': self.preset,
                'inputs': self.setup.to_dict(), 'effective_target_lufs': _tidy(self.effective_target_lufs),
                'quiet_offset_db': _tidy(self.quiet_offset_db), 'limiter_dbfs': _tidy(self.limiter_dbfs),
                'sources': [item.to_dict() for item in self.trims], 'raw_spread_db': _tidy(self.raw_spread_db),
                'normalized_spread_db': _tidy(self.normalized_spread_db),
                'spread_reduction_db': _tidy(self.raw_spread_db - self.normalized_spread_db),
                'play_cap': {'session_minutes': minutes, 'play_cap_minutes': PLAY_CAP_MIN,
                             'within_cap': None if minutes is None else minutes <= PLAY_CAP_MIN},
                'camilladsp_config': camilladsp_config(self), 'camilladsp_yaml': camilladsp_yaml(self),
                'findings': [item.to_dict() for item in self.findings],
                'recommendations': list(self.recommendations()), 'warnings': texts['WARN'],
                'violations': texts['FAIL'], 'not_judged': list(self.not_judged), 'assumptions': list(ASSUMPTIONS),
                'safety_note': SAFETY_NOTE}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _active_trim(report, source_name):
    """The trim in the pipeline: that of the source or, without one, the deepest cut."""
    if not isinstance(report, LufsNormalizerReport):
        raise LufsNormalizerError('report: must be a LufsNormalizerReport')
    if source_name is None:
        return min(report.trims, key=lambda item: item.final_trim_db)
    for item in report.trims:
        if type(source_name) is str and item.name == source_name:
            return item
    raise LufsNormalizerError('source_name: is not the name of a source in this report', 'unknown_source')


def camilladsp_config(report, source_name=None):
    """The cut-only filters and pipeline of a report as a dict, for two channels.

    With ``source_name`` it has the gain of that source only. Without, it has the gains of all sources, and the pipeline
    uses the deepest cut. The limiter always comes last.
    """
    active = _active_trim(report, source_name)
    filters = {item.filter_name: {'type': 'Gain', 'parameters': {
        'gain': item.final_trim_db, 'inverted': False, 'mute': False}}
        for item in (report.trims if source_name is None else (active,))}
    filters[LIMITER_NAME] = {'type': 'Limiter', 'parameters': {'clip_limit': _tidy(report.limiter_dbfs),
                                                               'soft_clip': False}}
    config = {'filters': filters, 'pipeline': [{'type': 'Filter', 'channels': list(CHANNELS),
                                                'names': [active.filter_name, LIMITER_NAME]}]}
    assert_cut_only(report.trims, report.quiet_offset_db, config)
    return config


def _scalar(value):
    """A YAML scalar: a bool or a float, never as 1e-05, which YAML 1.1 reads as a text."""
    if type(value) is bool:
        return 'true' if value else 'false'
    text = f'{value:.6f}'.rstrip('0')
    return text + '0' if text.endswith('.') else text


def camilladsp_yaml(report, source_name=None):
    """``camilladsp_config`` as a CamillaDSP YAML snippet."""
    config, active = camilladsp_config(report, source_name), _active_trim(report, source_name)
    lines = ['# Cut-only loudness trims. Merge them into your configuration, before any crossover.',
             '# Keep the limiter last.']
    if not report.ok:
        lines.append('# Verdict FAIL: what was refused is not in here. Correct the inputs before you use it.')
    if source_name is None:
        lines += ['# One source plays at a time: put only its trim into the pipeline. The deepest cut is in there now.',
                  *(f'#   {item.filter_name}: {item.name}' for item in report.trims)]
    else:
        lines.append(f'#   {active.filter_name}: {active.name}')
    lines.append('filters:')
    for name, entry in config['filters'].items():
        lines += [f'  {name}:', f"    type: {entry['type']}", '    parameters:',
                  *(f'      {key}: {_scalar(value)}' for key, value in entry['parameters'].items())]
    lines.append('pipeline:')
    for step in config['pipeline']:
        lines += [f"  - type: {step['type']}", f"    channels: [{', '.join(map(str, step['channels']))}]",
                  '    names:', *(f'      - {name}' for name in step['names'])]
    return '\n'.join(lines) + '\n'


# ---- judgement -----------------------------------------------------------------------------------
_NOTHING = 'No change is needed for this check.'


def _judge_gains(setup, trims):
    found = []
    if setup.quiet_offset_db > MAX_GAIN_DB:
        found.append(Finding('POSITIVE_GAIN_FORBIDDEN', 'gain', 'FAIL', 'The quiet offset of '
                             f'{setup.quiet_offset_db:+.10g} dB is a boost. It was refused and counts as 0 dB.',
                             'Set quiet_offset_db to 0 or below.'))
    for source, trim in zip(setup.sources, trims):
        if trim.manual_trim_refused:
            found.append(Finding('POSITIVE_GAIN_FORBIDDEN', 'gain', 'FAIL', f'{source.name}: the manual trim of '
                                 f'{source.manual_trim_db:+.10g} dB is a digital boost. It was refused and counts as '
                                 '0 dB.', 'Set manual_trim_db to 0 or below, and raise the gain of the analog '
                                 'preamplifier if the source is too quiet.', source.name))
    if not found:
        found.append(Finding('CUT_ONLY_OK', 'gain', 'PASS', 'Every trim is at most 0 dB.', _NOTHING))
    return found


def _judge_limiter(setup, used):
    text = f'The limiter ceiling of {_text(setup.limiter_dbfs)} dBFS is'
    if not LIMITER_DB[0] <= setup.limiter_dbfs <= LIMITER_DB[1]:
        return Finding('UNSAFE_LIMITER_CEILING', 'limiter', 'FAIL', f'{text} outside {LIMITER_DB[0]:.1f} to '
                       f'{LIMITER_DB[1]:.1f} dBFS. The filters have {used:g} dBFS instead.',
                       f'Set limiter_dbfs from {LIMITER_DB[0]:.1f} to {LIMITER_DB[1]:.1f}; '
                       f'{DEFAULT_LIMITER_DBFS:.1f} is usual.')
    return Finding('LIMITER_OK', 'limiter', 'PASS', f'{text} within {LIMITER_DB[0]:.1f} to {LIMITER_DB[1]:.1f} dBFS.',
                   _NOTHING)


def _judge_play_cap(minutes):
    text = f'The session lasts {_text(minutes)} min'
    if minutes > PLAY_CAP_MIN:
        return Finding('PLAY_CAP_EXCEEDED', 'session', 'FAIL', f'{text}, more than the 4-hour play cap of '
                       f'{PLAY_CAP_MIN:g} min.', f'Keep the session to {PLAY_CAP_MIN:g} min, with breaks in between.')
    return Finding('PLAY_CAP_OK', 'session', 'PASS', f'{text}, within the 4-hour play cap of {PLAY_CAP_MIN:g} min.',
                   _NOTHING)


def _judge_source(trim, ceiling, limiter, offset):
    """The findings for one source, of which there can be none."""
    reach = _tidy(trim.integrated_lufs - offset)        # the target_lufs that leads to the loudness of this source
    lower = f' or lower the target to {_text(reach)} LUFS' if reach >= LIMITS['target_lufs'][0] else ''
    if trim.plr_db < MIN_PLR_DB:
        yield Finding('BRICKWALL_THERMAL_WARN', 'thermal', 'WARN', f'{trim.name}: the peak-to-loudness ratio of '
                      f'{_text(trim.plr_db)} dB is below {MIN_PLR_DB:g} dB. Such a brickwalled stream heats the voice '
                      'coils nearly without a pause.', 'Set a lower limiter ceiling for this source, and keep sessions '
                      'at a high level short.', trim.name)
    if trim.under_target_db > 0:
        yield Finding('UNDER_TARGET_ANALOG_TRIM_NOTE', 'anchor', 'WARN', f'{trim.name}: at '
                      f'{_text(trim.integrated_lufs)} LUFS it is {_text(trim.under_target_db)} dB below the target of '
                      f'{_text(trim.effective_target_lufs)} LUFS. It gets no digital boost, so it does not reach '
                      'the target.', f'Raise the gain of the analog preamplifier by {_text(trim.under_target_db)} dB '
                      'if its peaks allow it, or cut the other sources: use the anchor mode quietest'
                      f'{lower}.', trim.name)
    if trim.true_peak_guard_db < 0:
        yield Finding('TRUE_PEAK_GUARD_APPLIED', 'true_peak', 'PASS', f'{trim.name}: cut by a further '
                      f'{_text(-trim.true_peak_guard_db)} dB, so that its true peaks stay at or below {_text(ceiling)} '
                      'dBTP.', _NOTHING, trim.name)
    if trim.post_trim_true_peak_dbtp > limiter:
        yield Finding('LIMITER_BELOW_PEAKS', 'limiter', 'PASS', f'{trim.name}: true peaks of '
                      f'{_text(trim.post_trim_true_peak_dbtp)} dBTP are above the limiter at {_text(limiter)} dBFS, '
                      'which will clip them.', _NOTHING, trim.name)


def _judge_spread(raw, normalized):
    if raw > NOTED_SPREAD_DB:
        saved = _tidy(raw - normalized)
        effect = f'{_text(saved)} dB less of a volume shock' if saved > 0 else 'which is no improvement'
        return Finding('RAW_SPREAD_NOTE', 'spread', 'PASS', f'The sources are {_text(raw)} dB apart, a jump of more '
                       f'than {NOTED_SPREAD_DB:g} dB when you switch. With the trims it is {_text(normalized)} dB, '
                       f'{effect}.', _NOTHING)
    return Finding('RAW_SPREAD_OK', 'spread', 'PASS', f'The sources are {_text(raw)} dB apart, and '
                   f'{_text(normalized)} dB with the trims.', _NOTHING)


def _safe_limiter(limiter_dbfs):
    """The ceiling for the filters. One that is too high gets the usual one, not the highest that is allowed."""
    if limiter_dbfs > LIMITER_DB[1]:
        return DEFAULT_LIMITER_DBFS
    return max(limiter_dbfs, LIMITER_DB[0])


def _spread(values):
    return _tidy(max(values) - min(values))


def audit_lufs_normalizer(sources=None, *, preset=None, target_lufs=None, max_true_peak_dbtp=None,
                          quiet_offset_db=None, anchor_mode=None, limiter_dbfs=None, session_minutes=None):
    """Judge the normalization of some sources and return a LufsNormalizerReport.

    ``sources`` is a list of dicts or SourceLoudness. All values replace those of the ``preset``; None stands for one
    that is not given. The status is the worst severity of all findings. Raises ValueError for invalid values.
    """
    given = {'sources': sources, 'target_lufs': target_lufs, 'max_true_peak_dbtp': max_true_peak_dbtp,
             'quiet_offset_db': quiet_offset_db, 'anchor_mode': anchor_mode, 'limiter_dbfs': limiter_dbfs,
             'session_minutes': session_minutes}
    values = {}
    if preset is not None:
        values = {key: value for key, value in PRESETS[_choice(preset, 'preset', PRESETS)].items()
                  if key != 'description'}
    values.update((key, value) for key, value in given.items() if value is not None)
    if 'sources' not in values:
        raise LufsNormalizerError('sources: is required', 'missing_field')
    setup = LufsNormalizerSetup(**values)

    offset, limiter = min(MAX_GAIN_DB, setup.quiet_offset_db), _safe_limiter(setup.limiter_dbfs)
    trims = compute_source_trims(setup.sources, setup.target_lufs, setup.max_true_peak_dbtp, offset, setup.anchor_mode)
    raw = _spread([item.integrated_lufs for item in trims])
    normalized = _spread([item.post_trim_lufs for item in trims])
    findings, not_judged = [*_judge_gains(setup, trims), _judge_limiter(setup, limiter)], []
    if setup.session_minutes is None:
        not_judged.append(f'session_minutes: not given, so the 4-hour play cap of {PLAY_CAP_MIN:g} min is not checked.')
    else:
        findings.append(_judge_play_cap(setup.session_minutes))
    for trim in trims:
        findings += _judge_source(trim, setup.max_true_peak_dbtp, limiter, offset)
    findings.append(_judge_spread(raw, normalized))
    return LufsNormalizerReport(preset, setup, trims, trims[0].effective_target_lufs, offset, limiter, raw, normalized,
                                tuple(findings), tuple(not_judged))


def list_presets():
    """The values of all presets by name."""
    return copy.deepcopy(PRESETS)


# ---- JSON input ----------------------------------------------------------------------------------
def _bad_input(message):
    raise LufsNormalizerError(f'input: {message}', 'invalid_file')


def _read_bytes(path):
    """At most one byte more than allowed from a regular file, or from stdin for "-"."""
    if path == '-':
        if sys.stdin is None:
            _bad_input('stdin is closed')
        data = getattr(sys.stdin, 'buffer', sys.stdin).read(MAX_INPUT_BYTES + 1)
        return data.encode('utf-8', 'surrogatepass') if type(data) is str else data
    with os.fdopen(os.open(path, os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0)), 'rb') as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            _bad_input('is not a regular file; use - to read from a pipe')
        return stream.read(MAX_INPUT_BYTES + 1)


def _constant(_):
    _bad_input('NaN and infinities are not allowed')


def _object(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):
        _bad_input('an object has the same field twice')
    return found


def _check_depth(value):
    level, depth = [value], 0
    while level := [item for item in level if type(item) in (dict, list)]:
        depth += 1
        if depth > MAX_INPUT_DEPTH:
            _bad_input(f'is nested deeper than {MAX_INPUT_DEPTH} levels')
        level = [child for item in level for child in (item.values() if type(item) is dict else item)]


def _read_input(path):
    """The arguments of ``audit_lufs_normalizer`` from a JSON object, or from a list of sources."""
    try:
        data = _read_bytes(path)
    except LufsNormalizerError:
        raise
    except OSError as error:
        raise LufsNormalizerError(f"input: {error.strerror or 'cannot be read'}", 'file_unreadable') from None
    except ValueError:                      # a null byte in the path
        _bad_input('is not a usable path')
    if len(data) > MAX_INPUT_BYTES:
        _bad_input(f'is larger than {MAX_INPUT_BYTES} bytes')
    try:
        value = json.loads(data, parse_constant=_constant, object_pairs_hook=_object)
    except LufsNormalizerError:
        raise
    except RecursionError:
        _bad_input(f'is nested deeper than {MAX_INPUT_DEPTH} levels')
    except ValueError:
        _bad_input('is not valid JSON')
    _check_depth(value)
    if type(value) is list:
        return {'sources': value}
    if type(value) is not dict:
        _bad_input('must be an object with sources, or a list of sources')
    if any(key not in _SETUP_FIELDS for key in value):
        raise LufsNormalizerError(f"input: has an unknown field; known are {', '.join(_SETUP_FIELDS)}",
                                  'unknown_field')
    return value


# ---- command line --------------------------------------------------------------------------------
def _presets_text():
    return '\n'.join(['Presets:', *(f"  {name:<26} {values['description']}" for name, values in PRESETS.items())])


def _report_text(report):
    inputs, session = report['inputs'], report['play_cap']['session_minutes']
    width = max(6, *(len(item['name']) for item in report['sources']))
    lines = [f"LUFS normalizer: {report['status']}",
             f"  Target             {report['effective_target_lufs']:g} LUFS, anchor {inputs['anchor_mode']}, quiet "
             f"offset {report['quiet_offset_db']:g} dB",
             f"  True-peak ceiling  {inputs['max_true_peak_dbtp']:g} dBTP",
             f"  Limiter            {report['limiter_dbfs']:g} dBFS",
             f"  Spread             {report['raw_spread_db']:g} dB, {report['normalized_spread_db']:g} dB with the "
             'trims',
             f"  Play cap           {'no session given' if session is None else f'{_text(session)} min'}, cap "
             f'{PLAY_CAP_MIN:g} min',
             f"  {'Source':<{width}}    LUFS   dBTP    PLR  loudness   guard  manual  trim dB  after LUFS"]
    columns = (('integrated_lufs', 7), ('true_peak_dbtp', 6), ('plr_db', 6), ('loudness_trim_db', 9),
               ('true_peak_guard_db', 7), ('manual_trim_db', 7), ('final_trim_db', 8), ('post_trim_lufs', 11))
    lines += [' '.join([f"  {item['name']:<{width}}", *(_fixed(item[key], size) for key, size in columns)])
              for item in report['sources']]
    lines += ['Checks:', *(f"  [{item['severity']}] {item['code']}: {item['message']}" for item in report['findings'])]
    for title, texts in (('Not judged:', report['not_judged']), ('Recommendations:', report['recommendations']),
                         ('Assumptions:', report['assumptions'])):
        if texts:
            lines += [title, *(f'  - {text}' for text in texts)]
    lines += ['CamillaDSP:', *(f'  {line}' for line in report['camilladsp_yaml'].splitlines())]
    return '\n'.join([*lines, report['safety_note']])


def _all_presets():
    """The reports of all presets in one. It fails if one of them does."""
    reports = [audit_lufs_normalizer(preset=name).to_dict() for name in PRESETS]
    status = max((report['status'] for report in reports), key=SEVERITIES.index)
    return {'schema_version': SCHEMA_VERSION, 'kind': 'lufs_normalizer_presets', 'applied': False,
            'live_sound_changed': False, 'ok': status != 'FAIL', 'status': status, 'reports': reports,
            'safety_note': SAFETY_NOTE}


def _all_text(result):
    lines = [f"LUFS normalizer, all presets: {result['status']}"]
    for report in result['reports']:
        codes = dict.fromkeys(item['code'] for item in report['findings'] if item['severity'] != 'PASS')
        lines.append(f"  [{report['status']}] {report['preset']:<26} {', '.join(codes)}".rstrip())
    return '\n'.join([*lines, result['safety_note']])


def _emit(text, error=False):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    stream = sys.stderr if error else sys.stdout
    if stream is None:                              # as with a closed stdout
        return
    try:
        try:
            print(text, file=stream, flush=True)
        except UnicodeEncodeError:                  # a source name on a terminal that is not UTF-8
            print(text.encode('ascii', 'backslashreplace').decode(), file=stream, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, stream.fileno())
        os.close(sink)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _emit(f"error: {' '.join(message.split())}", error=True)
        self.exit(2)

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


_NUMBER_HELP = {
    'target_lufs': f'loudness to cut down to, in LUFS (default {DEFAULT_TARGET_LUFS:g})',
    'max_true_peak_dbtp': 'highest true peak after the trim, -6.0 to -0.3 dBTP '
                          f'(default {DEFAULT_MAX_TRUE_PEAK_DBTP:g})',
    'quiet_offset_db': 'shift of the target for quiet hours in dB, 0 or below (default 0)',
    'limiter_dbfs': f'limiter ceiling, -12.0 to -0.1 dBFS (default {DEFAULT_LIMITER_DBFS:g})',
    'session_minutes': f'length of the session, at most {PLAY_CAP_MIN:g} min'}


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.lufs_normalizer', allow_abbrev=False,
        description='Work out cut-only loudness trims for several sources. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail, 2 invalid values or wrong arguments.')
    start = parser.add_mutually_exclusive_group()
    start.add_argument('--preset', metavar='NAME', help=f"{', '.join(PRESETS)}; other options replace its values")
    start.add_argument('--input', metavar='PATH', help='JSON file with sources and the values below, or - for stdin')
    start.add_argument('--all', action='store_true', help='judge all presets; fails if one of them does')
    start.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    for name, text in _NUMBER_HELP.items():
        parser.add_argument('--' + name.replace('_', '-'), dest=name, type=float, metavar='N', help=text)
    parser.add_argument('--anchor-mode', metavar='NAME', help=f"{' or '.join(ANCHOR_MODES)} (default target)")
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP filters and pipeline')
    parser.add_argument('--source', metavar='NAME', help='with --emit-yaml: only the trim of this source')
    return parser


def _run(options, source, emit_yaml):
    """(report, YAML or None) for the options of the command line."""
    path = options.pop('input')
    if options['preset'] is None and path is None:
        raise LufsNormalizerError('sources: are required; use --preset or --input', 'missing_field')
    values = {} if path is None else _read_input(path)
    values.update((key, value) for key, value in options.items() if value is not None)
    report = audit_lufs_normalizer(**values)
    return report, camilladsp_yaml(report, source) if emit_yaml else None


def main(argv=None):
    """Audit the given values and print the report. 0 is pass or warn, 1 fail, 2 invalid values."""
    parser = _parser()
    options = vars(parser.parse_args(argv))
    as_json, emit_yaml, source = (options.pop(name) for name in ('json', 'emit_yaml', 'source'))
    everything, listing = options.pop('all'), options.pop('list_presets')
    if source is not None and not emit_yaml:
        parser.error('--source: needs --emit-yaml')
    if everything or listing:
        if emit_yaml or any(value is not None for value in options.values()):
            parser.error(f"{'--all' if everything else '--list-presets'}: takes no other option than --json")
        if listing:
            _emit(json.dumps(list_presets(), indent=2, allow_nan=False) if as_json else _presets_text())
            return 0
        result = _all_presets()
        _emit(json.dumps(result, indent=2, allow_nan=False) if as_json else _all_text(result))
        return 0 if result['ok'] else 1
    try:
        report, yaml = _run(options, source, emit_yaml)
    except LufsNormalizerError as error:
        if as_json:
            _emit(json.dumps(error_payload(error), indent=2, allow_nan=False))
        _emit(f'error: {error.message}', error=True)
        return 2
    if emit_yaml:
        _emit(yaml.rstrip('\n'))
    else:
        _emit(json.dumps(report.to_dict(), indent=2, allow_nan=False) if as_json else _report_text(report.to_dict()))
    return 0 if report.ok else 1


if __name__ == '__main__':
    sys.exit(main())
