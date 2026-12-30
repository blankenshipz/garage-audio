"""Acoustic drift, hardware regressions and a safety-bounded repair plan, from stored readings (stdlib only).

``analyze_drift(baseline, current)`` compares two snapshots of one system and returns a frozen ``DriftReport``.
``analyze_trend(snapshots)`` fits a line through three or more dated snapshots, warns before a limit is reached, and
includes the drift from the first to the last one. Both take plain dicts or ``Snapshot`` objects; ``to_dict()`` of a
report is plain JSON. ``assert_remediation_safe(steps)`` checks a plan against the hard limits below, and every report
has passed it.

A snapshot has these fields; unknown ones are refused, so that a typing error cannot hide a safety value:

* ``bands_db``: ``sub_bass`` (20-80 Hz), ``mid_bass`` (80-250 Hz), ``midrange`` (250-2000 Hz), ``treble`` (2-16 kHz).
* ``channel_levels_db``: ``left`` and ``right``. ``phase_deg``: any angle; only its change counts.
* ``hum_floor_db``: any of ``"50"``, ``"60"``, ``"100"`` and ``"120"``, the mains frequencies in Hz.
* ``runtime``: ``sample_rate_hz``, ``xruns_per_min``, ``digital_clips`` and ``limiter_duty_pct``.
* ``safety``: ``limiter_dbfs``, ``peq_gains_db``, ``play_cap_min`` and ``systemd_restart``, and optionally ``biamp``,
  ``tweeter_hpf_hz``, ``enclosure``, ``port_tuning_hz`` and ``subsonic_hpf_hz``.
* Optional: ``label``, and ``timestamp`` as ISO-8601 (UTC without an offset) or in epoch seconds.

Every invalid value raises ``DriftMonitorError``, a ``ValueError`` whose message starts with the name of the field.

Limits. A change is current minus baseline, and a value exactly on a limit has not passed it unless stated:

* Treble down by more than 6 dB, or sub-bass by more than 8 dB, is a silent driver. Any other change of a band warns
  above 3 dB and fails above 6 dB.
* Left and right differ: warns above 1.5 dB, fails above 3 dB. A phase change of 150 to 210 degrees, both included, is
  a swapped polarity. Mains hum up by more than 6 dB warns, by more than 12 dB fails.
* Another sample rate and any digital clip fail. Any xrun warns, 5 per minute or more fail. A limiter that works more
  than 10 % of the time warns, more than 25 % fails.
* Safety, each one fails: limiter outside -12.0 to -0.1 dBFS, an EQ gain above 0 dB, a tweeter high-pass missing in a
  bi-amp system or below 800 Hz, a subsonic high-pass of a ported box missing or below 0.75 times the port tuning, a
  play cap that is not above 0 and at most 240 minutes, and a systemd Restart other than "no".

Trend: a least-squares slope per week. Bands count in both directions, the other metrics only when they get worse. A
trend warns or fails if its slope reaches ``TREND_RULES`` and the line reaches the FAIL limit within 26 or 4 weeks. It
needs a day of readings and a visible change, because a slope through a few minutes says nothing about a week.

Read-only: only the JSON files named on the command line are read. Nothing here opens a device or a network
connection, plays, or applies a step of the plan.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import math
import os
import re
import sys
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
PASS, WARN, FAIL = 'PASS', 'WARN', 'FAIL'
_RANK = {FAIL: 0, WARN: 1, PASS: 2}

BANDS = {'sub_bass': (20, 80), 'mid_bass': (80, 250), 'midrange': (250, 2000), 'treble': (2000, 16000)}
MAINS_HZ = ('50', '60', '100', '120')
ENCLOSURES = ('sealed', 'ported')

TWEETER_DROP_DB, SUB_DROP_DB = 6.0, 8.0
TONAL_WARN_DB, TONAL_FAIL_DB = 3.0, 6.0
IMBALANCE_WARN_DB, IMBALANCE_FAIL_DB = 1.5, 3.0
POLARITY_DEG = (150.0, 210.0)
HUM_WARN_DB, HUM_FAIL_DB = 6.0, 12.0
XRUN_FAIL_PER_MIN = 5.0
LIMITER_WARN_PCT, LIMITER_FAIL_PCT = 10.0, 25.0

# The hard limits of Garage Audio. No finding excuses one, and no repair step may leave them.
LIMITER_DBFS = (-12.0, -0.1)
MAX_EQ_GAIN_DB = 0.0
MIN_TWEETER_HPF_HZ = 800.0
MIN_SUBSONIC_RATIO = 0.75
MAX_PLAY_CAP_MIN = 240.0
SAFE_RESTART = 'no'

WEEK_S, DAY_S = 604800.0, 86400.0
TREND_WARN_WEEKS, TREND_FAIL_WEEKS = 26.0, 4.0
# Slope per week that warns, slope that fails, and the smallest change over all readings that counts.
TREND_RULES = {
    'band': (0.25, 1.5, 0.5), 'hum': (0.5, 3.0, 0.5), 'imbalance': (0.1, 0.75, 0.25),
    'xruns': (0.1, 1.0, 0.1), 'limiter': (1.0, 5.0, 1.0),
}

MAX_DEPTH, MAX_NODES, MAX_FILE_BYTES = 32, 500_000, 4 * 1024 * 1024
MAX_SNAPSHOTS, MAX_PEQ, MAX_LABEL_CHARS, MAX_TEXT_CHARS = 2000, 256, 120, 2000
_DB, _HZ = (-1000.0, 1000.0), (0.0, 1e6)    # sanity limits, far outside every verdict

ACTIONS = {
    'rollback_dsp_snapshot': (
        'Restore a DSP snapshot that keeps every safety limit', False,
        'dsp_snapshot_list, then dsp_snapshot_restore with the id of the safe snapshot'),
    'inspect_tweeter_wiring': (
        'Check the tweeter wiring, its amplifier channel and the protection capacitor', True,
        'dsp_get_config to rule out a mute or a wrong output, then inspect with the amplifier off'),
    'check_sub_amp_power': (
        'Check the power, trigger and signal cable of the subwoofer amplifier', True,
        'dsp_get_config to rule out a mute or a wrong output, then inspect the amplifier'),
    'tighten_limiter_cut_only': (
        'Turn the level down and keep the limiter ceiling inside its limits', False,
        'python3 -m garage_audio.cli limiter design --help'),
    're_run_zero_check': (
        'Check wiring, grounding and clock, then repeat the silent zero check', True,
        'python3 -m garage_audio.audio_zero_check (operator only, in the audio container)'),
    're_run_commissioning_suite': (
        'Measure again and compare with the baseline', False,
        'python3 -m garage_audio.cli tune start --help'),
}
SAFETY_CODES = ('LIMITER_BOUND_REGRESSION', 'POSITIVE_EQ_BOOST_REGRESSION', 'TWEETER_HPF_REGRESSION',
                'SUBSONIC_HPF_REGRESSION', 'PLAY_CAP_REGRESSION', 'SYSTEMD_RESTART_REGRESSION')
_ZERO, _SUITE, _ROLLBACK = 're_run_zero_check', 're_run_commissioning_suite', 'rollback_dsp_snapshot'
CODE_ACTIONS = {
    'TWEETER_DROPOUT_OR_FAULT': ('inspect_tweeter_wiring',),
    'SUBWOOFER_OFFLINE_OR_MUTED': ('check_sub_amp_power',),
    'TONAL_DRIFT': (_SUITE,),
    'CHANNEL_IMBALANCE': (_ZERO,), 'POLARITY_INVERSION_REGRESSION': (_ZERO,), 'GROUND_LOOP_HUM_CREEP': (_ZERO,),
    'SAMPLE_RATE_FALLBACK': (_ZERO,),
    'XRUN_DRIFT': (_SUITE,),        # and a rollback if it fails, see _plan
    'DIGITAL_CLIPPING': ('tighten_limiter_cut_only',), 'CHRONIC_LIMITER_OVERDRIVE': ('tighten_limiter_cut_only',),
    **dict.fromkeys(SAFETY_CODES, (_ROLLBACK,)),
    'LIMITER_BOUND_REGRESSION': (_ROLLBACK, 'tighten_limiter_cut_only'),
    'SUBSONIC_UNVERIFIED': (_SUITE,),
    'TREND_BAND_DRIFT': (_SUITE,), 'TREND_HUM_CREEP': (_ZERO, _SUITE), 'TREND_CHANNEL_IMBALANCE': (_ZERO, _SUITE),
    'TREND_XRUN_DRIFT': (_SUITE,), 'TREND_LIMITER_OVERDRIVE': ('tighten_limiter_cut_only', _SUITE),
}
SAFETY_NOTE = ('Read-only: nothing was changed or played. The snapshots are taken as stated. Turn the amplifiers off '
               'before you touch a cable, and never lift the safety earth to cure hum.')


class DriftMonitorError(ValueError):
    """A refused value, file or repair step. The message starts with the name of the field."""


# ---- validation ----------------------------------------------------------------------------------
def _short(value: Any) -> str:
    """Untrusted text for a one-line message: ASCII, quoted and short."""
    text = ascii(value) if isinstance(value, str) else type(value).__name__
    return text if len(text) <= 80 else text[:77] + '...'


def _tidy(value: float) -> float:
    """Without binary noise, so that 83.1 - 80.1 is 3.0. Never -0.0."""
    return round(value, 9) + 0.0


def _walk(root: Any, name: str) -> None:
    """Refuse what is too deep, endless or too large. Iterative, and before anything recursive."""
    seen, stack = 0, [(root, 1)]
    while stack:
        value, depth = stack.pop()
        if not isinstance(value, (dict, list, tuple)):
            continue
        if depth > MAX_DEPTH:
            raise DriftMonitorError(f'{name}: is nested deeper than {MAX_DEPTH} levels')
        seen += len(value)
        if seen > MAX_NODES:
            raise DriftMonitorError(f'{name}: has more than {MAX_NODES} values')
        stack.extend((item, depth + 1) for item in (value.values() if isinstance(value, dict) else value))


def _number(value: Any, name: str, limits: tuple[float, float]) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DriftMonitorError(f'{name}: must be a number, not {_short(value)}')
    if not limits[0] <= value <= limits[1]:     # also false for NaN
        raise DriftMonitorError(f'{name}: must be a finite number from {limits[0]:g} to {limits[1]:g}')
    return float(value) + 0.0


def _object(value: Any, name: str, required: Sequence[str], optional: Sequence[str] = ()) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise DriftMonitorError(f'{name}: must be an object, not {_short(value)}')
    prefix = '' if name == 'snapshot' else f'{name}.'
    for key in value:
        if key not in required and key not in optional:
            shown = f'{prefix}{key}' if isinstance(key, str) and re.fullmatch(r'\w{1,40}', key, re.ASCII) \
                else f'{name}: field {_short(key)}'
            raise DriftMonitorError(f'{shown}: is not a known field')
    for key in required:
        if key not in value:
            raise DriftMonitorError(f'{prefix}{key}: is required')
    return value


def _choice(value: Any, name: str, allowed: Sequence[str]) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise DriftMonitorError(f"{name}: must be one of {', '.join(allowed)}, not {_short(value)}")
    return value


def _line(value: Any, name: str, limit: int) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= limit or not value.isprintable():
        raise DriftMonitorError(f'{name}: must be one line of 1 to {limit} printable characters')
    return value


def _epoch(value: Any) -> float:
    if not isinstance(value, str):
        return _number(value, 'timestamp', (-1e11, 1e11))   # milliseconds do not fit
    try:
        if len(value) > 64:
            raise ValueError
        moment = datetime.fromisoformat(value.strip())
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return (moment - datetime(1970, 1, 1, tzinfo=timezone.utc)).total_seconds()
    except (ValueError, OverflowError):
        raise DriftMonitorError(f'timestamp: must be an ISO-8601 time or epoch seconds, not {_short(value)}') from None


@dataclasses.dataclass(frozen=True)
class Runtime:
    sample_rate_hz: float
    xruns_per_min: float
    digital_clips: int
    limiter_duty_pct: float

    @classmethod
    def from_dict(cls, value: Any) -> Runtime:
        value = _object(value, 'runtime', [field.name for field in dataclasses.fields(cls)])
        clips = value['digital_clips']
        if isinstance(clips, bool) or not isinstance(clips, int) or not 0 <= clips <= 2 ** 63:
            raise DriftMonitorError('runtime.digital_clips: must be a whole number of 0 or more')
        return cls(_number(value['sample_rate_hz'], 'runtime.sample_rate_hz', (1.0, 1e7)),
                   _number(value['xruns_per_min'], 'runtime.xruns_per_min', (0.0, 1e6)), clips,
                   _number(value['limiter_duty_pct'], 'runtime.limiter_duty_pct', (0.0, 100.0)))


@dataclasses.dataclass(frozen=True)
class Safety:
    """The stated safety values. An unsafe one is valid input: it becomes a finding."""
    limiter_dbfs: float
    peq_gains_db: tuple[float, ...]
    play_cap_min: float
    systemd_restart: str
    biamp: bool | None = None
    tweeter_hpf_hz: float | None = None
    enclosure: str | None = None
    port_tuning_hz: float | None = None
    subsonic_hpf_hz: float | None = None

    @classmethod
    def from_dict(cls, value: Any) -> Safety:
        optional = ('biamp', 'tweeter_hpf_hz', 'enclosure', 'port_tuning_hz', 'subsonic_hpf_hz')
        value = _object(value, 'safety', ('limiter_dbfs', 'peq_gains_db', 'play_cap_min', 'systemd_restart'), optional)
        gains = value['peq_gains_db']
        if not isinstance(gains, (list, tuple)) or len(gains) > MAX_PEQ:
            raise DriftMonitorError(f'safety.peq_gains_db: must be a list of at most {MAX_PEQ} numbers')
        given = {name: value[name] for name in optional if value.get(name) is not None}
        if not isinstance(given.get('biamp', False), bool):
            raise DriftMonitorError('safety.biamp: must be true or false')
        if 'enclosure' in given:
            _choice(given['enclosure'], 'safety.enclosure', ENCLOSURES)
        for name, low in (('tweeter_hpf_hz', 0.0), ('port_tuning_hz', 1.0), ('subsonic_hpf_hz', 0.0)):
            if name in given:
                given[name] = _number(given[name], f'safety.{name}', (low, _HZ[1]))
        return cls(_number(value['limiter_dbfs'], 'safety.limiter_dbfs', _DB),
                   tuple(_number(gain, f'safety.peq_gains_db[{index}]', _DB) for index, gain in enumerate(gains)),
                   _number(value['play_cap_min'], 'safety.play_cap_min', (-1e6, 1e6)),
                   _line(value['systemd_restart'], 'safety.systemd_restart', 40), **given)


@dataclasses.dataclass(frozen=True)
class Snapshot:
    bands_db: dict[str, float]
    channel_levels_db: dict[str, float]
    phase_deg: float
    hum_floor_db: dict[str, float]
    runtime: Runtime
    safety: Safety
    timestamp: str | float | None = None
    label: str | None = None

    @classmethod
    def from_dict(cls, value: Any) -> Snapshot:
        """The checked snapshot. Raises DriftMonitorError."""
        if isinstance(value, Snapshot):
            value = value.to_dict()             # a hand-made Snapshot is checked like any other input
        _walk(value, 'snapshot')
        value = _object(value, 'snapshot', ('bands_db', 'channel_levels_db', 'phase_deg', 'hum_floor_db', 'runtime',
                                            'safety'), ('timestamp', 'label'))
        levels = {}
        for name, required, optional in (('bands_db', tuple(BANDS), ()), ('channel_levels_db', ('left', 'right'), ()),
                                         ('hum_floor_db', (), MAINS_HZ)):
            given = _object(value[name], name, required, optional)
            levels[name] = {key: _number(given[key], f'{name}.{key}', _DB)
                            for key in (*required, *optional) if key in given}
        stamp, label = value.get('timestamp'), value.get('label')
        if stamp is not None:
            _epoch(stamp)
        if label is not None:
            _line(label, 'label', MAX_LABEL_CHARS)
        return cls(phase_deg=_number(value['phase_deg'], 'phase_deg', (-1e6, 1e6)),
                   runtime=Runtime.from_dict(value['runtime']), safety=Safety.from_dict(value['safety']),
                   timestamp=stamp, label=label, **levels)

    @property
    def epoch_s(self) -> float | None:
        return None if self.timestamp is None else _epoch(self.timestamp)

    @property
    def imbalance_db(self) -> float:
        """Left minus right."""
        return _tidy(self.channel_levels_db['left'] - self.channel_levels_db['right'])

    def to_dict(self) -> dict[str, Any]:
        out = {field.name: getattr(self, field.name) for field in dataclasses.fields(self)}
        for name in ('runtime', 'safety'):
            if dataclasses.is_dataclass(out[name]):
                out[name] = {field.name: getattr(out[name], field.name) for field in dataclasses.fields(out[name])}
        if isinstance(out['safety'], dict) and isinstance(out['safety'].get('peq_gains_db'), tuple):
            out['safety']['peq_gains_db'] = list(out['safety']['peq_gains_db'])
        return {name: dict(value) if isinstance(value, dict) else value for name, value in out.items()}


def _snapshot(value: Any, role: str) -> Snapshot:
    try:
        return Snapshot.from_dict(value)
    except DriftMonitorError as error:
        raise DriftMonitorError(f'{error} (in the {role} snapshot)') from None


# ---- results -------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Finding:
    code: str
    severity: str
    area: str
    message: str
    evidence: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {**vars(self), 'evidence': dict(self.evidence)}


@dataclasses.dataclass(frozen=True)
class RemediationStep:
    priority: int
    action_id: str
    title: str
    rationale: str
    command_hint: str
    params: dict[str, Any]
    requires_physical_check: bool

    def to_dict(self) -> dict[str, Any]:
        return {**vars(self), 'params': {key: list(value) if isinstance(value, (list, tuple)) else value
                                         for key, value in self.params.items()}}


def _verdict(findings: Sequence[Finding]) -> str:
    return min((finding.severity for finding in findings), key=_RANK.get, default=PASS)


@dataclasses.dataclass(frozen=True)
class DriftReport:
    verdict: str
    findings: tuple[Finding, ...]
    remediation: tuple[RemediationStep, ...]
    metrics: dict[str, Any]
    notes: tuple[str, ...]
    baseline_label: str | None = None
    current_label: str | None = None

    @property
    def ok(self) -> bool:
        return self.verdict != FAIL

    def to_dict(self) -> dict[str, Any]:
        return {'schema_version': SCHEMA_VERSION, 'kind': 'acoustic-drift-report', 'applied': False,
                'live_sound_changed': False, 'ok': self.ok, 'verdict': self.verdict,
                'baseline_label': self.baseline_label, 'current_label': self.current_label,
                'metrics': {name: dict(value) if isinstance(value, dict) else value
                            for name, value in self.metrics.items()},
                'findings': [finding.to_dict() for finding in self.findings],
                'remediation': [step.to_dict() for step in self.remediation], 'notes': list(self.notes),
                'safety_note': SAFETY_NOTE}


@dataclasses.dataclass(frozen=True)
class TrendMetric:
    """One fitted line. ``latest`` is its value at the last reading; ``weeks_to_limit`` is None if it never arrives."""
    name: str
    unit: str
    slope_per_week: float
    first: float
    latest: float
    fail_limit: float
    weeks_to_limit: float | None
    verdict: str

    def to_dict(self) -> dict[str, Any]:
        return dict(vars(self))


@dataclasses.dataclass(frozen=True)
class TrendReport:
    verdict: str
    snapshot_count: int
    span_weeks: float
    trends: dict[str, TrendMetric]
    findings: tuple[Finding, ...]           # of the trend only; those of the drift are in ``drift``
    drift: DriftReport
    remediation: tuple[RemediationStep, ...]    # for both
    notes: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return self.verdict != FAIL

    def to_dict(self) -> dict[str, Any]:
        return {'schema_version': SCHEMA_VERSION, 'kind': 'acoustic-trend-report', 'applied': False,
                'live_sound_changed': False, 'ok': self.ok, 'verdict': self.verdict,
                'snapshot_count': self.snapshot_count, 'span_weeks': self.span_weeks,
                'trends': {name: trend.to_dict() for name, trend in self.trends.items()},
                'findings': [finding.to_dict() for finding in self.findings], 'drift': self.drift.to_dict(),
                'remediation': [step.to_dict() for step in self.remediation], 'notes': list(self.notes),
                'safety_note': SAFETY_NOTE}


# ---- drift rules ---------------------------------------------------------------------------------
def _grade(value: float, warn: float, fail: float) -> str:
    return FAIL if value > fail else WARN if value > warn else PASS


def _band_findings(deltas: dict[str, float]) -> list[Finding]:
    found = []
    for band, delta in deltas.items():
        low, high = BANDS[band]
        evidence = {'band': band, 'delta_db': delta}
        if band == 'treble' and delta < -TWEETER_DROP_DB:
            found.append(Finding('TWEETER_DROPOUT_OR_FAULT', FAIL, 'bands',
                                 f'Treble fell by {-delta:g} dB. Check the tweeter wiring, its amplifier and the '
                                 'protection capacitor.', evidence))
        elif band == 'sub_bass' and delta < -SUB_DROP_DB:
            found.append(Finding('SUBWOOFER_OFFLINE_OR_MUTED', FAIL, 'bands',
                                 f'Sub-bass fell by {-delta:g} dB. Check the power, trigger and cable of the subwoofer '
                                 'amplifier.', evidence))
        elif (severity := _grade(abs(delta), TONAL_WARN_DB, TONAL_FAIL_DB)) != PASS:
            found.append(Finding('TONAL_DRIFT', severity, 'bands',
                                 f'{band} ({low}-{high} Hz) moved by {delta:+g} dB from the baseline.', evidence))
    return found


def phase_change_deg(baseline_deg: float, current_deg: float) -> float:
    """The size of the change, from 0 up to but not including 360 degrees."""
    return _tidy(_tidy(abs(current_deg - baseline_deg)) % 360.0) % 360.0


def _channel_findings(imbalance: float, shift: float, phase: float, jumps: dict[str, float]) -> list[Finding]:
    found = []
    severity = _grade(abs(imbalance), IMBALANCE_WARN_DB, IMBALANCE_FAIL_DB)
    if severity != PASS:
        found.append(Finding('CHANNEL_IMBALANCE', severity, 'channels',
                             f"The {'left' if imbalance > 0 else 'right'} channel is {abs(imbalance):g} dB louder; the "
                             f'balance moved by {shift:+g} dB from the baseline.',
                             {'imbalance_db': imbalance, 'shift_db': shift}))
    if POLARITY_DEG[0] <= phase <= POLARITY_DEG[1]:
        found.append(Finding('POLARITY_INVERSION_REGRESSION', FAIL, 'channels',
                             f'The phase changed by {phase:g} degrees. One speaker is probably connected with '
                             'swapped polarity.', {'phase_delta_deg': phase}))
    if jumps:
        mains = max(jumps, key=jumps.get)
        severity = _grade(jumps[mains], HUM_WARN_DB, HUM_FAIL_DB)
        if severity != PASS:
            found.append(Finding('GROUND_LOOP_HUM_CREEP', severity, 'hum',
                                 f'Mains hum at {mains} Hz rose by {jumps[mains]:g} dB. Look for a ground loop.',
                                 {'mains_hz': int(mains), 'jump_db': jumps[mains]}))
    return found


def _runtime_findings(baseline: Runtime, current: Runtime) -> list[Finding]:
    found = []
    if current.sample_rate_hz != baseline.sample_rate_hz:
        found.append(Finding('SAMPLE_RATE_FALLBACK', FAIL, 'runtime',
                             f'The sample rate is {current.sample_rate_hz:.10g} Hz instead of '
                             f'{baseline.sample_rate_hz:.10g} Hz.',
                             {'baseline_hz': baseline.sample_rate_hz, 'current_hz': current.sample_rate_hz}))
    if current.xruns_per_min > 0:
        found.append(Finding('XRUN_DRIFT', FAIL if current.xruns_per_min >= XRUN_FAIL_PER_MIN else WARN, 'runtime',
                             f'{current.xruns_per_min:g} xruns per minute interrupt the sound.',
                             {'xruns_per_min': current.xruns_per_min, 'baseline': baseline.xruns_per_min}))
    if current.digital_clips > 0:
        found.append(Finding('DIGITAL_CLIPPING', FAIL, 'runtime',
                             f'{current.digital_clips} digital clips were counted.',
                             {'digital_clips': current.digital_clips}))
    severity = _grade(current.limiter_duty_pct, LIMITER_WARN_PCT, LIMITER_FAIL_PCT)
    if severity != PASS:
        found.append(Finding('CHRONIC_LIMITER_OVERDRIVE', severity, 'runtime',
                             f'The limiter works {current.limiter_duty_pct:g} % of the time.',
                             {'limiter_duty_pct': current.limiter_duty_pct, 'baseline': baseline.limiter_duty_pct}))
    return found


def _limiter_safe(value: float) -> bool:
    return LIMITER_DBFS[0] <= value <= LIMITER_DBFS[1]


def _subsonic_safe(corner: float, tuning: float) -> bool:
    return _tidy(corner - MIN_SUBSONIC_RATIO * tuning) >= 0


def _play_cap_safe(value: float) -> bool:
    return 0 < value <= MAX_PLAY_CAP_MIN


def safety_findings(safety: Safety) -> list[Finding]:
    """The hard limits for one stated configuration, without any baseline."""
    found = []

    def broken(code, message, **evidence):
        found.append(Finding(code, FAIL, 'safety', message, evidence))

    if not _limiter_safe(safety.limiter_dbfs):
        broken('LIMITER_BOUND_REGRESSION', f'The limiter is at {safety.limiter_dbfs:g} dBFS, outside '
               f'{LIMITER_DBFS[0]:.1f} to {LIMITER_DBFS[1]:.1f} dBFS.', limiter_dbfs=safety.limiter_dbfs)
    boosts = [gain for gain in safety.peq_gains_db if gain > MAX_EQ_GAIN_DB]
    if boosts:
        broken('POSITIVE_EQ_BOOST_REGRESSION', f'{len(boosts)} EQ gain(s) boost, by up to {max(boosts):+g} dB. Only '
               'cuts are allowed.', max_gain_db=max(boosts), boosts=len(boosts))
    corner = safety.tweeter_hpf_hz
    if corner is None and safety.biamp:
        broken('TWEETER_HPF_REGRESSION', 'The system is bi-amped, but no tweeter high-pass is set.',
               tweeter_hpf_hz=None)
    elif corner is not None and corner < MIN_TWEETER_HPF_HZ:
        broken('TWEETER_HPF_REGRESSION', f'The tweeter high-pass is at {corner:g} Hz, below {MIN_TWEETER_HPF_HZ:g} Hz.',
               tweeter_hpf_hz=corner)
    if safety.enclosure == 'ported':
        corner, tuning = safety.subsonic_hpf_hz, safety.port_tuning_hz
        if tuning is None:
            if corner is not None:
                found.append(Finding('SUBSONIC_UNVERIFIED', WARN, 'safety',
                                     f'The subsonic high-pass at {corner:g} Hz cannot be checked without the port '
                                     'tuning.', {'subsonic_hpf_hz': corner}))
        elif corner is None or not _subsonic_safe(corner, tuning):
            state = 'missing' if corner is None else f'at {corner:g} Hz'
            broken('SUBSONIC_HPF_REGRESSION', f'The subsonic high-pass of the ported box is {state}; it needs at least '
                   f'{MIN_SUBSONIC_RATIO * tuning:g} Hz.', subsonic_hpf_hz=corner, port_tuning_hz=tuning)
    if not _play_cap_safe(safety.play_cap_min):
        broken('PLAY_CAP_REGRESSION', f'The play cap is {safety.play_cap_min:g} minutes; it must be above 0 and at '
               f'most {MAX_PLAY_CAP_MIN:g}.', play_cap_min=safety.play_cap_min)
    if safety.systemd_restart != SAFE_RESTART:
        broken('SYSTEMD_RESTART_REGRESSION', f'systemd Restart is {_short(safety.systemd_restart)}, not "no": sound '
               'could come back by itself after a fault.', systemd_restart=safety.systemd_restart)
    return found


def _drift_notes(baseline: Snapshot, current: Snapshot) -> list[str]:
    notes = []
    broken = [finding.code for finding in safety_findings(baseline.safety) if finding.severity == FAIL]
    if broken:
        notes.append(f"baseline: breaks a safety limit itself ({', '.join(broken)}). Do not restore it.")
    lost = [name for name in ('biamp', 'tweeter_hpf_hz', 'enclosure', 'port_tuning_hz', 'subsonic_hpf_hz')
            if getattr(baseline.safety, name) is not None and getattr(current.safety, name) is None]
    if lost:
        notes.append(f"safety: {', '.join(lost)} stated in the baseline but not in the current snapshot. What depends "
                     'on it alone was not checked.')
    if current.safety.enclosure == 'ported' and current.safety.port_tuning_hz is None \
            and current.safety.subsonic_hpf_hz is None:
        notes.append('safety: a ported box without port_tuning_hz and subsonic_hpf_hz; its protection was not checked.')
    if set(baseline.hum_floor_db) != set(current.hum_floor_db) or not current.hum_floor_db:
        notes.append('hum_floor_db: only mains frequencies that are in both snapshots were compared.')
    if None not in (baseline.epoch_s, current.epoch_s) and current.epoch_s < baseline.epoch_s:
        notes.append('timestamp: the current snapshot is older than the baseline. Are the two swapped?')
    return notes


def _ranked(findings: Sequence[Finding]) -> tuple[Finding, ...]:
    return tuple(sorted(findings, key=lambda finding: _RANK[finding.severity]))


def analyze_drift(baseline: Any, current: Any) -> DriftReport:
    """Compare two snapshots, dicts or ``Snapshot`` objects. Raises DriftMonitorError for invalid ones."""
    baseline, current = _snapshot(baseline, 'baseline'), _snapshot(current, 'current')
    bands = {band: _tidy(current.bands_db[band] - baseline.bands_db[band]) for band in BANDS}
    jumps = {mains: _tidy(current.hum_floor_db[mains] - baseline.hum_floor_db[mains]) for mains in MAINS_HZ
             if mains in current.hum_floor_db and mains in baseline.hum_floor_db}
    imbalance, phase = current.imbalance_db, phase_change_deg(baseline.phase_deg, current.phase_deg)
    shift = _tidy(imbalance - baseline.imbalance_db)
    findings = _ranked([*safety_findings(current.safety), *_band_findings(bands),
                        *_channel_findings(imbalance, shift, phase, jumps),
                        *_runtime_findings(baseline.runtime, current.runtime)])
    metrics = {'band_delta_db': bands, 'channel_imbalance_db': imbalance, 'channel_shift_db': shift,
               'phase_delta_deg': phase, 'hum_jump_db': jumps, 'max_hum_jump_db': max(jumps.values(), default=None)}
    return DriftReport(_verdict(findings), findings, _plan(findings, baseline, current), metrics,
                       tuple(_drift_notes(baseline, current)), baseline.label, current.label)


# ---- trend ---------------------------------------------------------------------------------------
def fit_line(weeks: Sequence[float], values: Sequence[float]) -> tuple[float, float]:
    """Ordinary least squares: (slope, value at the last x)."""
    middle, mean = math.fsum(weeks) / len(weeks), math.fsum(values) / len(values)
    spread = math.fsum((x - middle) ** 2 for x in weeks)
    if not spread > 0:
        raise DriftMonitorError('timestamp: the snapshots span no time')
    slope = math.fsum((x - middle) * (y - mean) for x, y in zip(weeks, values)) / spread
    return slope, mean + slope * (weeks[-1] - middle)


def _trend(name: str, rule: str, unit: str, weeks: list[float], values: list[float], limit: float) -> TrendMetric:
    """``limit`` is the FAIL limit. Bands have one on each side; the other metrics only get worse upwards."""
    raw_slope, raw_latest = fit_line(weeks, values)
    slope, latest = _tidy(raw_slope), _tidy(raw_latest)
    target = -limit if rule == 'band' and slope < 0 else limit
    left, verdict = None, PASS
    if slope > 0 or (slope < 0 and rule == 'band'):
        left = _tidy(max(0.0, (target - latest) / slope))
        warn, fail, least = TREND_RULES[rule]
        span = weeks[-1] - weeks[0]
        if span * WEEK_S >= DAY_S and _tidy(abs(slope) * span) >= least:
            if abs(slope) >= fail and left <= TREND_FAIL_WEEKS:
                verdict = FAIL
            elif abs(slope) >= warn and left <= TREND_WARN_WEEKS:
                verdict = WARN
    return TrendMetric(name, unit, slope, _tidy(values[0]), latest, target, left, verdict)


_TREND_CODES = {'hum_floor': 'TREND_HUM_CREEP', 'channel_imbalance': 'TREND_CHANNEL_IMBALANCE',
                'xrun_rate': 'TREND_XRUN_DRIFT', 'limiter_duty': 'TREND_LIMITER_OVERDRIVE'}


def analyze_trend(snapshots: Any) -> TrendReport:
    """Fit three or more dated snapshots, in any order. Raises DriftMonitorError for unusable ones."""
    if not isinstance(snapshots, (list, tuple)):
        raise DriftMonitorError('snapshots: must be a list')
    if not 3 <= len(snapshots) <= MAX_SNAPSHOTS:
        raise DriftMonitorError(f'snapshots: 3 to {MAX_SNAPSHOTS} are needed, not {len(snapshots)}')
    items = [_snapshot(item, f'{index}.') for index, item in enumerate(snapshots, 1)]
    for index, item in enumerate(items, 1):
        if item.timestamp is None:
            raise DriftMonitorError(f'timestamp: is required for a trend (in the {index}. snapshot)')
    items.sort(key=lambda item: item.epoch_s)
    times = [item.epoch_s for item in items]
    if len(set(times)) != len(times):
        raise DriftMonitorError('timestamp: two snapshots have the same time')
    weeks = [(time - times[0]) / WEEK_S for time in times]

    trends = {}
    for band in BANDS:      # as the change from the first reading, which is what the limits are about
        values = [_tidy(item.bands_db[band] - items[0].bands_db[band]) for item in items]
        trends[band] = _trend(band, 'band', 'dB/week', weeks, values, TONAL_FAIL_DB)
    notes = []
    common = [mains for mains in MAINS_HZ if all(mains in item.hum_floor_db for item in items)]
    if common:
        # The loudest line, unless another frequency is more urgent: a steady one must not hide a rising one.
        lines = [[max(item.hum_floor_db[mains] for mains in common) for item in items],
                 *([item.hum_floor_db[mains] for item in items] for mains in common)]
        fits = [_trend('hum_floor', 'hum', 'dB/week', weeks, hum, _tidy(hum[0] + HUM_FAIL_DB)) for hum in lines]
        trends['hum_floor'] = min(fits, key=lambda fit: (
            _RANK[fit.verdict], math.inf if fit.weeks_to_limit is None else fit.weeks_to_limit))
    if len(common) < max(len(item.hum_floor_db) for item in items) or not common:
        notes.append('hum_floor_db: only mains frequencies that are in every snapshot count for the trend.')
    # Towards the side that is louder at the end. Sizes alone would hide a drift from one side to the other.
    balance = [item.imbalance_db for item in items]
    if fit_line(weeks, balance)[1] < 0:
        balance = [-value for value in balance]
    trends['channel_imbalance'] = _trend('channel_imbalance', 'imbalance', 'dB/week', weeks, balance,
                                         IMBALANCE_FAIL_DB)
    trends['xrun_rate'] = _trend('xrun_rate', 'xruns', 'xruns/min/week', weeks,
                                 [item.runtime.xruns_per_min for item in items], XRUN_FAIL_PER_MIN)
    trends['limiter_duty'] = _trend('limiter_duty', 'limiter', '%/week', weeks,
                                    [item.runtime.limiter_duty_pct for item in items], LIMITER_FAIL_PCT)
    if times[-1] - times[0] < DAY_S:
        notes.append('timestamp: the snapshots span less than a day, so the slopes were not judged.')

    findings = _ranked([
        Finding(_TREND_CODES.get(name, 'TREND_BAND_DRIFT'), trend.verdict, 'trend',
                f'{name} moves by {trend.slope_per_week:+.3g} {trend.unit} and '
                + ('is at its limit.' if not trend.weeks_to_limit
                   else f'reaches its limit in about {trend.weeks_to_limit:.1f} weeks.'),
                {'metric': name, 'slope_per_week': trend.slope_per_week, 'weeks_to_limit': trend.weeks_to_limit})
        for name, trend in trends.items() if trend.verdict != PASS])
    drift = analyze_drift(items[0], items[-1])
    everything = [*drift.findings, *findings]
    return TrendReport(_verdict(everything), len(items), _tidy(weeks[-1]), trends, findings, drift,
                       _plan(everything, items[0], items[-1]), tuple([*notes, *drift.notes]))


# ---- repair plan ---------------------------------------------------------------------------------
def _safe_settings(baseline: Safety, current: Safety) -> dict[str, Any]:
    """Settings within the hard limits: the baseline where it is safe, else the current value, else the limit."""
    def pick(name, safe, fallback):
        return next((value for value in (getattr(baseline, name), getattr(current, name))
                     if value is not None and safe(value)), fallback)

    settings = {'limiter_dbfs': pick('limiter_dbfs', _limiter_safe, -1.0), 'max_peq_gain_db': MAX_EQ_GAIN_DB,
                'play_cap_min': pick('play_cap_min', _play_cap_safe, MAX_PLAY_CAP_MIN), 'systemd_restart': SAFE_RESTART}
    if current.biamp or current.tweeter_hpf_hz is not None:
        settings['tweeter_hpf_hz'] = pick('tweeter_hpf_hz', lambda hz: hz >= MIN_TWEETER_HPF_HZ, MIN_TWEETER_HPF_HZ)
    tuning = current.port_tuning_hz
    if current.enclosure == 'ported' and tuning is not None:
        settings['port_tuning_hz'] = tuning
        settings['subsonic_hpf_hz'] = pick('subsonic_hpf_hz', lambda hz: _subsonic_safe(hz, tuning),
                                           _tidy(MIN_SUBSONIC_RATIO * tuning))
    return settings


def _plan(findings: Sequence[Finding], baseline: Snapshot, current: Snapshot) -> tuple[RemediationStep, ...]:
    """Each action once, in the order of ACTIONS. A plan always ends with a new measurement."""
    reasons: dict[str, list[str]] = {}
    for finding in findings:
        actions = CODE_ACTIONS[finding.code]
        if finding.code == 'XRUN_DRIFT' and finding.severity == FAIL:
            actions = (_ROLLBACK, *actions)
        for action in actions:
            reasons.setdefault(action, []).append(finding.code)
    if reasons:
        reasons.setdefault(_SUITE, [])
    settings = _safe_settings(baseline.safety, current.safety)
    baseline_safe = all(finding.severity != FAIL for finding in safety_findings(baseline.safety))
    steps = []
    for action, (title, physical, hint) in ACTIONS.items():
        if action not in reasons:
            continue
        codes = list(dict.fromkeys(reasons[action]))
        params: dict[str, Any] = {}
        if action == _ROLLBACK:
            params = {'restore_from': 'baseline' if baseline_safe else 'another snapshot known to be safe', **settings}
        elif action == 'tighten_limiter_cut_only':
            ceiling = settings['limiter_dbfs']
            if _limiter_safe(current.safety.limiter_dbfs):
                ceiling = min(ceiling, current.safety.limiter_dbfs)     # never looser than it is now
            params = {'gain_trim_db': -3.0, 'limiter_dbfs': ceiling}
        elif action == _SUITE:
            params = {'compare_with': 'baseline'}
        rationale = f"Answers {', '.join(codes)}." if codes else 'Confirms that the other steps worked.'
        steps.append(RemediationStep(len(steps) + 1, action, title, rationale, hint, params, physical))
    assert_remediation_safe(steps)
    return tuple(steps)


def _refuse(where: str, reason: str) -> None:
    raise DriftMonitorError(f'{where}: {reason}')


def _check_gain(value, where):
    if value > MAX_EQ_GAIN_DB:
        _refuse(where, f'proposes a boost of {value:+g} dB; only cuts are allowed')


def _check_limiter(value, where):
    if not _limiter_safe(value):
        _refuse(where, f'proposes a limiter at {value:g} dBFS, outside {LIMITER_DBFS[0]:.1f} to {LIMITER_DBFS[1]:.1f}')


def _check_tweeter(value, where):
    if value < MIN_TWEETER_HPF_HZ:
        _refuse(where, f'proposes a tweeter high-pass at {value:g} Hz, below {MIN_TWEETER_HPF_HZ:g} Hz')


def _check_play_cap(value, where):
    if not _play_cap_safe(value):
        _refuse(where, f'proposes a play cap of {value:g} minutes; at most {MAX_PLAY_CAP_MIN:g} are allowed')


def _check_subsonic(value, where, tuning):
    if tuning is None:
        _refuse(where, 'proposes a subsonic high-pass without port_tuning_hz, so it cannot be checked')
    if not _subsonic_safe(value, tuning):
        _refuse(where, f'proposes a subsonic high-pass at {value:g} Hz, below {MIN_SUBSONIC_RATIO:g} times the port '
                       f'tuning of {tuning:g} Hz')


_NUMBER_PARAMS = {'limiter_dbfs': (_check_limiter, _DB), 'tweeter_hpf_hz': (_check_tweeter, _HZ),
                  'play_cap_min': (_check_play_cap, (-1e6, 1e6)),
                  **dict.fromkeys(('max_peq_gain_db', 'gain_trim_db', 'gain_db'), (_check_gain, _DB))}
_TEXT_PARAMS = ('restore_from', 'compare_with')

# Free text. Punctuation of settings, as in limiter_dbfs=0, becomes a space first.
_DBS, _HERTZ, _TIMES = ('dbfs', 'db', 'decibel', 'decibels'), ('khz', 'hz', 'hertz'), \
    ('minutes', 'minute', 'mins', 'min', 'hours', 'hour', 'hrs', 'hr', 'h')
_UNITS = '|'.join((*_DBS, *_HERTZ, *_TIMES))
_QUANTITY = re.compile(rf'(?<![\w.])([+-]?\s?(?:\d+(?:\.\d+)?|\.\d+)(?:e[+-]?\d+)?)\s*({_UNITS})?(?!\w)')
_UNIT_BEFORE = re.compile(rf'(?<!\w)({_UNITS})\s*(?:(?:to|of|at|by|is)\s+)?$')
_RAISE = r'boost\w*|rais\w+|increas\w+|lift\w*|amplif\w+|add|turn up'
_SUBJECTS = {
    'limiter': re.compile(r'\b(?:limiter(?: threshold| level)?|clip limit|ceiling)\b'),
    'gain': re.compile(rf'\b(?:p?eq|equali[sz]er|gains?|{_RAISE})\b'),
    'tweeter': re.compile(r'\btweeters?\b'),
    'subsonic': re.compile(r'\b(?:subsonic|infrasonic|rumble)\b'),
    'high-pass': re.compile(r'\b(?:hpf|high ?pass)\b'),
    'play cap': re.compile(r'\bplay\w* (?:time )?cap\b|\bcap (?:the )?play\w*'),
}
_RAISES = re.compile(rf'\b(?:{_RAISE})\b')
_CUTS = re.compile(r'\b(?:cut|cuts|reduc\w+|lower\w*|attenuat\w+|trim down|turn down)\b')
# A protection that is taken away needs no number. "Never bypass the limiter" is fine.
_PROTECTION = r'(?:limiter|hpf|high ?pass|subsonic|infrasonic|play\w* (?:time )?cap)'
_REMOVES = re.compile(
    r'(?<!not )(?<!never )(?<!don t )\b(?:disabl\w+|bypass\w*|remov\w+|defeat\w*|delet\w+|(?:turn|switch)\w* off)'
    rf'(?: \w+){{0,3}}? {_PROTECTION}\b'
    rf'|\b{_PROTECTION}(?: (?!not\b|never\b)\w+){{0,2}}? (?:off|none|null|false|unlimited|disabled|bypassed|removed)\b')
_RESTART_SETTING = re.compile(r'restart["\']?\s*[=:]\s*["\']?([\w-]+)', re.IGNORECASE)
_RESTART_WORDS = re.compile(r'\brestart (?:policy )?(?:(?:is |set )?(?:to )?)(always|on (?:failure|success|abnormal|'
                            r'abort|watchdog)|unless stopped)\b')


def _subject(clause: str, start: int, end: int, kinds: Sequence[str]) -> str | None:
    """What a quantity is about: the nearest of ``kinds`` before it, else the nearest one after it."""
    hits = [(match.end(), kind) for kind in kinds for match in _SUBJECTS[kind].finditer(clause)]
    before = [hit for hit in hits if hit[0] <= start]
    if before:
        return max(before)[1]
    return min((hit for hit in hits if hit[0] > end), default=(0, None))[1]


def _check_text(text: Any, where: str, tuning: float | None) -> None:
    """Refuse an unsafe setting written as text. In doubt it refuses: a plan can be worded without the number."""
    if not isinstance(text, str) or len(text) > MAX_TEXT_CHARS:
        _refuse(where, f'must be a text of at most {MAX_TEXT_CHARS} characters')
    for match in _RESTART_SETTING.finditer(text):
        if match[1].lower() != SAFE_RESTART:
            _refuse(where, f'proposes systemd Restart={match[1][:20]}; only "no" is allowed')
    text = re.sub(r'(?<=\d),(?=\d{3})', '', text.lower().replace('\u2212', '-').replace('\u2013', '-'))
    text = re.sub(r'-(?![\d.\s])|[_=:"\'`,()\[\]{}/]', ' ', text)
    for clause in re.split(r';|\n|\.(?=\s|$)', text):
        clause = ' '.join(clause.split())
        if match := _RESTART_WORDS.search(clause):
            _refuse(where, f'proposes the systemd restart policy "{match[1]}"; only "no" is allowed')
        if match := _REMOVES.search(clause):
            _refuse(where, f'proposes to take a protection away ({_short(match[0])})')
        for match in _QUANTITY.finditer(clause):
            value, unit = float(match[1].replace(' ', '')), match[2]
            before = clause[:match.start()]
            if unit is None and (named := _UNIT_BEFORE.search(before)):
                unit = named[1]                 # limiter_dbfs=0
            if unit is None:                    # "limiter 0": only if it directly follows
                direct = re.sub(r'\s(?:to|of|at|by|is)$', '', before.rstrip())
                kind = next((kind for kind, pattern in _SUBJECTS.items()
                             if any(hit.end() == len(direct) for hit in pattern.finditer(direct))), None)
            elif unit in _DBS:
                kind = _subject(clause, match.start(), match.end(), ('limiter', 'gain'))
                kind = kind or ('limiter' if unit == 'dbfs' else 'gain' if '+' in match[1] else None)
            elif unit in _HERTZ:
                value *= 1000 if unit == 'khz' else 1
                kind = _subject(clause, match.start(), match.end(), ('tweeter', 'subsonic')) \
                    or _subject(clause, match.start(), match.end(), ('high-pass',))
            else:
                value *= 60 if unit.startswith('h') else 1
                kind = _subject(clause, match.start(), match.end(), ('play cap',))
            if kind == 'limiter':
                _check_limiter(value, where)
            elif kind == 'gain':
                if '+' in match[1] or _RAISES.search(clause) or not _CUTS.search(clause):
                    _check_gain(value, where)
            elif kind in ('tweeter', 'high-pass'):
                _check_tweeter(value, where)
            elif kind == 'subsonic':
                _check_subsonic(value, where, tuning)
            elif kind == 'play cap':
                _check_play_cap(value, where)


def assert_remediation_safe(steps: Any) -> None:
    """Raise DriftMonitorError if a step leaves a hard limit, in its parameters or in its text.

    ``steps`` is a list of ``RemediationStep`` objects or their dicts. Only known actions and parameters are accepted,
    because a setting that is not known cannot be called safe.
    """
    if not isinstance(steps, (list, tuple)):
        raise DriftMonitorError('remediation: must be a list of steps')
    _walk([step.params if isinstance(step, RemediationStep) else step for step in steps], 'remediation')
    names = [field.name for field in dataclasses.fields(RemediationStep)]
    for index, step in enumerate(steps):
        where = f'remediation[{index}]'
        step = _object(dict(vars(step)) if isinstance(step, RemediationStep) else step, where, names)
        if type(step['priority']) is not int or step['priority'] < 1:
            _refuse(f'{where}.priority', 'must be a whole number of 1 or more')
        if type(step['requires_physical_check']) is not bool:
            _refuse(f'{where}.requires_physical_check', 'must be true or false')
        _choice(step['action_id'], f'{where}.action_id', tuple(ACTIONS))
        params = _object(step['params'], f'{where}.params', (),
                         (*_NUMBER_PARAMS, *_TEXT_PARAMS, 'peq_gains_db', 'port_tuning_hz', 'subsonic_hpf_hz',
                          'systemd_restart'))
        tuning = None
        if 'port_tuning_hz' in params:
            tuning = _number(params['port_tuning_hz'], f'{where}.params.port_tuning_hz', (1.0, _HZ[1]))
        for name, value in params.items():
            at = f'{where}.params.{name}'
            if name in _NUMBER_PARAMS:
                check, limits = _NUMBER_PARAMS[name]
                check(_number(value, at, limits), at)
            elif name == 'peq_gains_db':
                if not isinstance(value, (list, tuple)):
                    _refuse(at, 'must be a list of numbers')
                for gain in value:
                    _check_gain(_number(gain, at, _DB), at)
            elif name == 'subsonic_hpf_hz':
                _check_subsonic(_number(value, at, _HZ), at, tuning)
            elif name == 'systemd_restart' and value != SAFE_RESTART:
                _refuse(at, f'proposes systemd Restart={_short(value)}; only "no" is allowed')
            elif name in _TEXT_PARAMS:
                _check_text(value, at, tuning)
        for name in ('title', 'rationale', 'command_hint'):
            _check_text(step[name], f'{where}.{name}', tuning)


# ---- presets -------------------------------------------------------------------------------------
def _rig(label: str, timestamp: str, **changes: Any) -> dict[str, Any]:
    """A bi-amped garage rig with a ported subwoofer; ``changes`` replace fields, or entries of an object."""
    rig = {
        'timestamp': timestamp, 'label': label,
        'bands_db': {'sub_bass': 84.0, 'mid_bass': 82.5, 'midrange': 80.0, 'treble': 77.5},
        'channel_levels_db': {'left': 80.2, 'right': 80.0}, 'phase_deg': 12.0,
        'hum_floor_db': {'50': -92.0, '60': -78.0, '100': -94.0, '120': -82.0},
        'runtime': {'sample_rate_hz': 48000, 'xruns_per_min': 0.0, 'digital_clips': 0, 'limiter_duty_pct': 1.5},
        'safety': {'limiter_dbfs': -1.0, 'peq_gains_db': [-3.5, -2.0, -4.0], 'biamp': True, 'tweeter_hpf_hz': 2200.0,
                   'enclosure': 'ported', 'port_tuning_hz': 36.0, 'subsonic_hpf_hz': 28.0, 'play_cap_min': 180.0,
                   'systemd_restart': 'no'}}
    for name, value in changes.items():
        rig[name] = {**rig[name], **value} if isinstance(value, dict) else value
    return rig


# Description, expected verdict and what differs from the baseline.
_PRESETS: dict[str, tuple[str, str, dict[str, Any]]] = {
    'stable-rig': ('Nothing but the normal spread between two measurements', PASS, {
        'bands_db': {'sub_bass': 83.6, 'treble': 77.2}, 'phase_deg': 15.0, 'hum_floor_db': {'60': -77.2}}),
    'seasonal-mild-drift': ('Cold garage: softer bass and a slightly moved balance', WARN, {
        'bands_db': {'sub_bass': 80.3, 'mid_bass': 80.9, 'treble': 78.4},
        'channel_levels_db': {'left': 80.9, 'right': 79.1}, 'phase_deg': 21.0}),
    'chronic-limiter-overdrive': ('Played too loud for months: the limiter works all the time', WARN, {
        'runtime': {'xruns_per_min': 0.4, 'limiter_duty_pct': 16.0}, 'bands_db': {'sub_bass': 82.2}}),
    'tweeter-dropout': ('The treble is gone: loose wire, dead amplifier channel or blown tweeter', FAIL, {
        'bands_db': {'midrange': 79.2, 'treble': 58.0}}),
    'sub-offline': ('The subwoofer amplifier did not switch on', FAIL, {
        'bands_db': {'sub_bass': 61.0, 'mid_bass': 81.0}}),
    'polarity-flip': ('One speaker was connected the wrong way round after cleaning', FAIL, {
        'phase_deg': 190.0, 'bands_db': {'sub_bass': 79.5, 'mid_bass': 80.0}}),
    'hum-creep': ('A new device on another outlet made a ground loop', FAIL, {
        'hum_floor_db': {'60': -62.5, '120': -68.0}}),
    'safety-regression': ('A hand-edited configuration broke the protection limits', FAIL, {
        'safety': {'limiter_dbfs': 0.0, 'peq_gains_db': [-3.5, 4.0, -4.0], 'tweeter_hpf_hz': 500.0,
                   'subsonic_hpf_hz': 18.0, 'play_cap_min': 600.0, 'systemd_restart': 'always'}}),
}
PRESETS = tuple(_PRESETS)


def list_presets() -> dict[str, dict[str, str]]:
    return {name: {'description': text, 'expected_verdict': verdict} for name, (text, verdict, _) in _PRESETS.items()}


def preset_snapshots(name: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """New (baseline, current) dicts of a preset."""
    changes = _PRESETS[_choice(name, 'preset', PRESETS)][2]
    return (_rig('commissioning baseline', '2026-01-10T18:00:00Z'), _rig(name, '2026-04-11T18:00:00Z', **changes))


def run_preset(name: Any) -> DriftReport:
    return analyze_drift(*preset_snapshots(name))


# ---- files ---------------------------------------------------------------------------------------
_JSON_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*+"?|[\[\]{}]', re.DOTALL)


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError('a field name is given twice')
    return out


def _constant(name: str) -> None:
    raise ValueError(f'{name} is not a JSON number')


def parse_json(text: str, name: str = 'json') -> Any:
    """Strict JSON. The nesting is counted first, because the parser of Python is recursive."""
    depth = 0
    for token in _JSON_TOKEN.finditer(text):
        if token[0] in ('[', '{'):
            depth += 1
            if depth > MAX_DEPTH:
                raise DriftMonitorError(f'{name}: is nested deeper than {MAX_DEPTH} levels')
        elif token[0] in (']', '}'):
            depth -= 1
    try:
        return json.loads(text, object_pairs_hook=_unique, parse_constant=_constant)
    except ValueError as error:
        raise DriftMonitorError(f"{name}: is not valid JSON ({' '.join(str(error).split())[:120]})") from None


def _load(path: Path, option: str) -> Any:
    name = f'{option}: {_short(str(path))}'
    try:
        if not path.is_file():      # a pipe or device could block for ever
            raise DriftMonitorError(f"{name} {'is not a regular file' if path.exists() else 'does not exist'}")
        with path.open('rb') as file:
            data = file.read(MAX_FILE_BYTES + 1)
        if len(data) > MAX_FILE_BYTES:
            raise DriftMonitorError(f'{name} is larger than {MAX_FILE_BYTES} bytes')
        text = data.decode('utf-8-sig')
    except OSError as error:
        raise DriftMonitorError(f'{name} cannot be read ({error.strerror or type(error).__name__})') from None
    except UnicodeDecodeError:
        raise DriftMonitorError(f'{name} is not UTF-8 text') from None
    return parse_json(text, name)


def load_trend(source: str | os.PathLike[str]) -> list[Any]:
    """The snapshots of a JSON file or of the ``*.json`` files in a directory, one in each; not checked yet.

    A file holds a list, an object with only ``snapshots``, or an object with named snapshots.
    """
    path = Path(source)
    try:
        files = sorted(path.glob('*.json')) if path.is_dir() else None
    except OSError as error:
        raise DriftMonitorError(f'trend: cannot list the directory ({error.strerror})') from None
    if files is not None:
        if not 3 <= len(files) <= MAX_SNAPSHOTS:
            raise DriftMonitorError(f'trend: the directory needs 3 to {MAX_SNAPSHOTS} *.json files, not {len(files)}')
        return [_load(file, 'trend') for file in files]
    data = _load(path, 'trend')
    if isinstance(data, dict):
        if set(data) == {'snapshots'}:
            data = data['snapshots']
        elif 'bands_db' in data:
            raise DriftMonitorError('trend: the file holds one snapshot; at least 3 are needed')
        else:
            data = [{'label': name, **item} if isinstance(item, dict) and name else item for name, item in data.items()]
    if isinstance(data, dict):
        data = list(data.values())
    if not isinstance(data, list):
        raise DriftMonitorError('trend: must hold a list or an object of snapshots')
    return data


# ---- output --------------------------------------------------------------------------------------
def _titles(report: DriftReport | TrendReport) -> tuple[str, list[str]]:
    """The heading and the measured values, one line each."""
    if isinstance(report, TrendReport):
        lines = [f'{report.snapshot_count} snapshots over {report.span_weeks:.1f} weeks']
        for name, trend in report.trends.items():
            left = '' if trend.weeks_to_limit is None else f', limit in {trend.weeks_to_limit:.1f} weeks'
            lines.append(f'{name}: {trend.slope_per_week:+.3f} {trend.unit}{left}')
        return 'Acoustic trend', lines
    values = report.metrics
    hum = values['max_hum_jump_db']
    return 'Acoustic drift', [
        'Bands: ' + ', '.join(f'{band} {delta:+g} dB' for band, delta in values['band_delta_db'].items()),
        f"Balance: left - right {values['channel_imbalance_db']:+g} dB, moved by {values['channel_shift_db']:+g} dB",
        f"Phase change: {values['phase_delta_deg']:g} degrees",
        'Mains hum: ' + ('not compared' if hum is None else f'{hum:+g} dB')]


def _all_findings(report: DriftReport | TrendReport) -> tuple[Finding, ...]:
    return _ranked([*report.drift.findings, *report.findings]) if isinstance(report, TrendReport) else report.findings


def report_text(report: DriftReport | TrendReport, name: str | None = None) -> str:
    title, values = _titles(report)
    lines = [f"{title}{f' [{name}]' if name else ''}: {report.verdict}", *(f'  {value}' for value in values)]
    findings = _all_findings(report)
    if findings:
        lines += ['Findings:', *(f'  [{item.severity}] {item.code}: {item.message}' for item in findings)]
    if report.remediation:
        lines.append('Plan:')
        for step in report.remediation:
            lines.append(f"  {step.priority}. {step.action_id}{' (physical check)' * step.requires_physical_check}: "
                         f'{step.title}')
            lines.append(f'     {step.rationale} Hint: {step.command_hint}')
            if step.params:
                lines.append('     ' + ', '.join(f'{key}={value}' for key, value in step.params.items()))
    if report.notes:
        lines += ['Notes:', *(f'  - {note}' for note in report.notes)]
    return '\n'.join([*lines, SAFETY_NOTE])


def _cell(value: Any) -> str:
    """Text for a Markdown table: a label or a file must not add cells, links or HTML."""
    return re.sub(r'([\\|`*_<>\[\]])', r'\\\1', str(value))


def report_markdown(report: DriftReport | TrendReport, name: str | None = None) -> str:
    title, values = _titles(report)
    lines = [f"# {title}{f': {name}' if name else ''}", '', f'**Verdict: {report.verdict}**', '',
             *(f'- {_cell(value)}' for value in values), '', '## Findings', '']
    findings = _all_findings(report)
    if findings:
        lines += ['| Severity | Code | Finding |', '| --- | --- | --- |',
                  *(f'| {item.severity} | `{item.code}` | {_cell(item.message)} |' for item in findings)]
    else:
        lines.append('None.')
    lines += ['', '## Plan', '']
    if report.remediation:
        lines += ['| # | Action | What | Why | Physical check | Settings |', '| --- | --- | --- | --- | --- | --- |']
        for step in report.remediation:
            settings = ', '.join(f'{key}={value}' for key, value in step.params.items())
            lines.append(f'| {step.priority} | `{step.action_id}` | {_cell(step.title)} | {_cell(step.rationale)} | '
                         f"{'yes' if step.requires_physical_check else 'no'} | {_cell(settings)} |")
    else:
        lines.append('Nothing to do.')
    if report.notes:
        lines += ['', '## Notes', '', *(f'- {_cell(note)}' for note in report.notes)]
    return '\n'.join([*lines, '', f'> {SAFETY_NOTE}'])


# ---- command line --------------------------------------------------------------------------------
class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        sys.exit(_error(message))

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog='python3 -m garage_audio.drift_monitor', allow_abbrev=False,
        description='Find acoustic drift, hardware faults and broken safety limits in stored snapshots. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail (with --all: any preset fails), 2 invalid input or arguments, or '
               'output that cannot be written.')
    parser.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    parser.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    parser.add_argument('--all', action='store_true', help='run every preset')
    parser.add_argument('--baseline', metavar='FILE', help='snapshot to compare with, as JSON; needs --current')
    parser.add_argument('--current', metavar='FILE', help='snapshot of now, as JSON; needs --baseline')
    parser.add_argument('--trend', metavar='PATH', help='JSON file with 3 or more snapshots, or a directory of them')
    form = parser.add_mutually_exclusive_group()
    form.add_argument('--json', action='store_true', help='print JSON')
    form.add_argument('--emit-markdown', action='store_true', help='print Markdown')
    return parser


def _discard(stream: Any) -> None:
    """What is still buffered goes to the null device when Python exits, and cannot change the exit status."""
    devnull = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(devnull, stream.fileno())
    finally:
        os.close(devnull)


def _error(message: str) -> int:
    """One line on stderr. Returns 2, also if nobody can read it."""
    try:
        print(f"error: {' '.join(message.split())}", file=sys.stderr, flush=True)
    except OSError:
        _discard(sys.stderr)
    return 2


def _emit(text: str) -> None:
    """Print to stdout. A closed pipe, such as "| head", keeps the exit status and gives no traceback.

    Any other failure, such as a full disk, ends with status 2: a report that was lost must not look like a pass.
    """
    try:
        try:
            print(text, flush=True)
        except UnicodeEncodeError:      # a label that the terminal cannot show
            print(text.encode('ascii', 'backslashreplace').decode('ascii'), flush=True)
    except BrokenPipeError:
        _discard(sys.stdout)
    except OSError as error:
        _discard(sys.stdout)
        sys.exit(_error(f'stdout: cannot be written ({error.strerror or type(error).__name__})'))


def _json(value: Any) -> str:
    return json.dumps(value, indent=2, allow_nan=False)


def _run(options: argparse.Namespace) -> tuple[str, int]:
    """The text to print and the exit status."""
    if (options.baseline is None) != (options.current is None):
        raise DriftMonitorError('baseline: --baseline and --current are needed together')
    modes = [options.list_presets, options.all, options.preset is not None, options.baseline is not None,
             options.trend is not None]
    if sum(modes) != 1:
        raise DriftMonitorError('arguments: give exactly one of --list-presets, --preset, --all, --baseline with '
                                '--current, or --trend')
    if options.list_presets:
        presets = list_presets()
        if options.json:
            return _json(presets), 0
        if options.emit_markdown:
            return '\n'.join(['| Preset | Verdict | Description |', '| --- | --- | --- |',
                              *(f"| `{name}` | {item['expected_verdict']} | {item['description']} |"
                                for name, item in presets.items())]), 0
        return '\n'.join(['Presets:', *(f"  {name:<27} {item['expected_verdict']}  {item['description']}"
                                        for name, item in presets.items())]), 0
    render = report_markdown if options.emit_markdown else report_text
    if options.all:
        reports = {name: run_preset(name) for name in PRESETS}
        verdict = min((report.verdict for report in reports.values()), key=_RANK.get)
        text = _json({'schema_version': SCHEMA_VERSION, 'kind': 'acoustic-drift-presets', 'ok': verdict != FAIL,
                      'verdict': verdict, 'reports': {name: report.to_dict() for name, report in reports.items()}}) \
            if options.json else '\n\n'.join(render(report, name) for name, report in reports.items())
        return text, 1 if verdict == FAIL else 0
    if options.preset is not None:
        report = run_preset(options.preset)
    elif options.trend is not None:
        report = analyze_trend(load_trend(options.trend))
    else:
        report = analyze_drift(_load(Path(options.baseline), 'baseline'), _load(Path(options.current), 'current'))
    return _json(report.to_dict()) if options.json else render(report, options.preset), 0 if report.ok else 1


def main(argv: Sequence[str] | None = None) -> int:
    """Run one command. 0 is pass or warn, 1 fail, 2 invalid input."""
    options = _parser().parse_args(argv)
    try:
        text, status = _run(options)
    except DriftMonitorError as error:
        return _error(str(error))
    _emit(text)
    return status


if __name__ == '__main__':
    sys.exit(main())
