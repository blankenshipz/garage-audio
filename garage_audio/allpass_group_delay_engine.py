"""Crossover phase coherence, unity-gain all-pass alignment and group-delay audibility (stdlib only).

``analyze(...)`` takes the fields of ``Setup``, checks the hard safety bounds, audits the subwoofer path against the
main path and looks for the all-pass that brings them into phase. ``preset_report(name)`` does it for a preset.
``to_camilladsp_config`` and ``to_yaml`` give a CamillaDSP configuration, only if ``dsp_linter`` has no violation and no
warning. Every refusal is an ``AllpassEngineError``, a ``ValueError`` with a stable ``code``.

Model:

* Each filter is a cascade of analog sections H(s) = N(s) / D(s) with s = j f / f0. N is 1 (low-pass), s^n (high-pass)
  or D(-s) (all-pass). For real coefficients D(-j x) is the conjugate of D(j x), so |H| of an all-pass is exactly 1.
* phase = arg N - arg D. The argument of a stable D only rises with frequency, from 0 to n * 90 degrees, so that the
  unwrapped phase needs no history. gd = -d(phase)/d(omega) = Re(D'/D) / omega0, twice that for an all-pass; it is an
  analytic derivative and positive for every filter here.
* CamillaDSP runs bilinear biquads. Far below the sample rate, as at 15 to 500 Hz, they equal the analog ones closely.
* The box is an analog high-pass: sealed of 2nd order, ported of 4th order after Small.

Judgements:

* CROSSOVER_PHASE_MISMATCH: subwoofer and mains are more than 60 degrees apart at the crossover.
* AUDIBLE_GROUP_DELAY_BOOM: from 25 to 150 Hz the subwoofer path exceeds the threshold, 1.5 cycles up to 100 Hz, then
  falling with the logarithm of the frequency to 1.0 cycle from 200 Hz on. This is a rule of thumb in the tradition of
  Blauert and Laws and of Flanagan, whose tests were done at higher frequencies.
* PHASE_COHERENCE_CLEAN: neither of them.

An all-pass can only delay. It therefore goes into the path that leads, and it adds group delay there: it repairs a
phase mismatch, never a boom.

Read-only: nothing here plays sound, opens a device or the network, writes a file or applies a setting.
"""
from __future__ import annotations

import argparse
import cmath
import dataclasses
import json
import math
import os
import sys
from typing import Optional

from garage_audio.crossover_designer_engine import dump_yaml
from garage_audio.dsp_linter import DspLinterError, lint_dsp_config

SCHEMA_VERSION = 1

BAND_HZ = (15.0, 500.0)
BOOM_BAND_HZ = (25.0, 150.0)
TABLE_STEPS_PER_OCTAVE = 6
SCAN_STEPS_PER_OCTAVE = 96

SAMPLE_RATES_HZ = (44100, 48000, 88200, 96000, 176400, 192000)
LIMITER_DBFS = (-12.0, -0.1)
MAX_ALLPASS_Q = 10.0
MIN_GAIN_DB = -24.0
SUBSONIC_MIN_HZ, SUBSONIC_RATIO = 18.0, 0.75  # the values of agent_policy_engine, stricter than 0.7 * Fb

MISMATCH_DEG, TARGET_DEG = 60.0, 15.0
MISMATCH, BOOM, CLEAN = 'CROSSOVER_PHASE_MISMATCH', 'AUDIBLE_GROUP_DELAY_BOOM', 'PHASE_COHERENCE_CLEAN'

# The all-pass search: the Q of the second order, and what a cycle of added group delay costs in degrees.
SOLVER_Q = (0.3, 0.35, 0.4, 0.45, 0.5, 0.55, 0.6, 0.65, 0.707, 0.8, 0.9, 1.0, 1.2, 1.5, 2.0)
SOLVER_DEG_PER_CYCLE = 10.0
MIN_ALLPASS_HZ = 1.0

# (scale, Q) of the sections; Q None is a first-order section. A low-pass section is at scale * corner, a high-pass one
# at corner / scale, so that the Bessel is at -3 dB at the corner as well.
_BW2 = ((1.0, math.sqrt(0.5)),)
_BW4 = ((1.0, 0.5 / math.cos(math.pi / 8)), (1.0, 0.5 / math.sin(math.pi / 8)))
SECTIONS = {'BW1': ((1.0, None),), 'BW2': _BW2, 'BW4': _BW4, 'LR2': ((1.0, 0.5),), 'LR4': _BW2 * 2,
            'BES2': ((1.2720196495140688, 0.5773502691896258),)}
ALIGNMENTS = tuple(SECTIONS)
SUBSONIC_ALIGNMENTS = ('BW2', 'BW4', 'LR4')
PATHS = ('sub', 'main')

SAFETY_NOTE = ('Read-only: nothing was changed. This is a calculation without the room, the distances and the roll-off '
               'of the mains. Turn the volume down before you load a filter, and measure the sum at the crossover.')


class AllpassEngineError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


class AllpassSafetyError(AllpassEngineError):
    """A refusal because of a hard safety bound."""

    def __init__(self, message, code='unsafe_request'):
        super().__init__(message, code)


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name):
    """A finite float. Bools, NaN, infinities and texts are no numbers."""
    try:
        if type(value) in (int, float) and math.isfinite(value):
            return float(value) + 0.0
    except OverflowError:
        pass
    raise AllpassEngineError(f'{name}: must be a finite number', 'not_a_number')


def _positive(value, name):
    number = _number(value, name)
    if number <= 0:
        raise AllpassSafetyError(f'{name}: must be above 0')
    return number


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise AllpassEngineError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def _flag(value, name):
    if type(value) is not bool:
        raise AllpassEngineError(f'{name}: must be true or false')
    return value


def _allpass_q(value, name='allpass_q'):
    q = _number(value, name)
    if not 0 < q <= MAX_ALLPASS_Q:
        raise AllpassSafetyError(f'{name}: {q:g} is outside the safe range, above 0 and up to {MAX_ALLPASS_Q:g}; '
                                 'a narrow all-pass rings', 'allpass_q_out_of_bounds')
    return q


def subsonic_floor_hz(ported_fb_hz):
    """The lowest subsonic high-pass for a ported box: max(18 Hz, 0.75 * Fb)."""
    return max(SUBSONIC_MIN_HZ, SUBSONIC_RATIO * _positive(ported_fb_hz, 'ported_fb_hz'))


# ---- sections ------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Section:
    """N(s) / D(s) with s = j f / f0; ``denominator`` has the lowest power first and starts with 1."""

    kind: str                               # lowpass, highpass or allpass
    f0_hz: float
    denominator: tuple

    @property
    def order(self):
        return len(self.denominator) - 1

    def _at(self, freq_hz):
        """s, D(s) and D'(s)."""
        s, value, slope = 1j * freq_hz / self.f0_hz, 0j, 0j
        for coefficient in reversed(self.denominator):
            slope = slope * s + value
            value = value * s + coefficient
        return s, value, slope

    def h(self, freq_hz):
        s, value, _ = self._at(freq_hz)
        if self.kind == 'allpass':
            return value.conjugate() / value
        return (s ** self.order if self.kind == 'highpass' else 1.0) / value

    def magnitude_db(self, freq_hz):
        s, value, _ = self._at(freq_hz)
        if self.kind == 'allpass':
            return 0.0                      # |conj D| = |D|
        top = self.order * math.log10(abs(s)) if self.kind == 'highpass' else 0.0
        return 20 * (top - math.log10(abs(value)))

    def phase_rad(self, freq_hz):
        """The unwrapped phase; 0 at DC for low-pass and all-pass, n * 90 degrees for a high-pass."""
        angle = cmath.phase(self._at(freq_hz)[1]) % (2 * math.pi)
        if self.kind == 'allpass':
            return -2 * angle
        return (self.order * math.pi / 2 if self.kind == 'highpass' else 0.0) - angle

    def group_delay_ms(self, freq_hz):
        _, value, slope = self._at(freq_hz)
        delay = 1000 * (slope / value).real / (2 * math.pi * self.f0_hz)
        return 2 * delay if self.kind == 'allpass' else delay


def _second_order(kind, freq_hz, q):
    return Section(kind, freq_hz, (1.0, 1.0) if q is None else (1.0, 1 / q, 1.0))


def crossover_sections(alignment, kind, freq_hz):
    """The sections of a ``lowpass`` or ``highpass`` of BW1, BW2, BW4, LR2, LR4 or BES2."""
    _choice(kind, 'kind', ('lowpass', 'highpass'))
    freq = _positive(freq_hz, 'freq_hz')
    return tuple(_second_order(kind, freq * scale if kind == 'lowpass' else freq / scale, q)
                 for scale, q in SECTIONS[_choice(alignment, 'alignment', ALIGNMENTS)])


def allpass_sections(order, freq_hz, q=None):
    """A unity-gain all-pass: AP1 is at -90 and AP2 at -180 degrees at ``freq_hz``."""
    freq = _positive(freq_hz, 'allpass_freq_hz')
    if type(order) is not int or order not in (1, 2):
        raise AllpassEngineError('allpass_order: must be 1 or 2')
    if order == 1 and q is not None:
        raise AllpassEngineError('allpass_q: a first-order all-pass has no Q')
    return (_second_order('allpass', freq, None if order == 1 else _allpass_q(q)),)


def sealed_sections(fc_hz, qtc=0.707):
    """A sealed box as a 2nd-order high-pass."""
    return (_second_order('highpass', _positive(fc_hz, 'sealed_fc_hz'), _positive(qtc, 'sealed_qtc')),)


def ported_sections(fb_hz, fs_hz=None, qts=0.383, ql=7.0, compliance_ratio=math.sqrt(2)):
    """PORTED_4TH: a ported box after Small. ``compliance_ratio`` is Vas / Vb; the driver resonance defaults to Fb."""
    fb = _positive(fb_hz, 'ported_fb_hz')
    fs = fb if fs_hz is None else _positive(fs_hz, 'ported_fs_hz')
    qts, ql = _positive(qts, 'ported_qts'), _positive(ql, 'ported_ql')
    alpha = _positive(compliance_ratio, 'ported_compliance_ratio')
    h = fb / fs
    root = math.sqrt(h)
    return (Section('highpass', math.sqrt(fs * fb), (
        1.0, 1 / (root * ql) + root / qts, h + (1 + alpha) / h + 1 / (ql * qts), root / ql + 1 / (root * qts), 1.0)),)


@dataclasses.dataclass(frozen=True)
class Response:
    """What a cascade does at one frequency."""

    freq_hz: float
    magnitude_db: float
    phase_deg: float                        # unwrapped
    gd_ms: float

    @property
    def gd_cycles(self):
        return self.gd_ms / 1000 * self.freq_hz

    def to_dict(self):
        return _plain({**dataclasses.asdict(self), 'gd_cycles': self.gd_cycles})


def transfer(sections, freq_hz):
    """The complex transfer function H(j omega) of a cascade."""
    freq, value = _positive(freq_hz, 'freq_hz'), 1 + 0j
    for section in sections:
        value *= section.h(freq)
    return value


def response(sections, freq_hz):
    """Magnitude, unwrapped phase and group delay of a cascade at one frequency."""
    freq = _positive(freq_hz, 'freq_hz')
    return Response(freq, math.fsum(item.magnitude_db(freq) for item in sections),
                    math.degrees(math.fsum(item.phase_rad(freq) for item in sections)),
                    math.fsum(item.group_delay_ms(freq) for item in sections))


def frequency_grid(low_hz=BAND_HZ[0], high_hz=BAND_HZ[1], steps_per_octave=TABLE_STEPS_PER_OCTAVE):
    """Logarithmic points with both ends."""
    count = max(1, math.ceil(math.log2(high_hz / low_hz) * steps_per_octave))
    return tuple(low_hz * (high_hz / low_hz) ** (step / count) for step in range(count)) + (high_hz,)


def wrap_deg(angle):
    """From above -180 to 180 degrees; half a turn is always +180."""
    wrapped = math.remainder(angle, 360.0)
    return 180.0 if wrapped < -180.0 + 1e-6 else wrapped


def audibility_threshold_cycles(freq_hz):
    """1.5 cycles up to 100 Hz, 1.0 cycle from 200 Hz, logarithmic in between."""
    freq = _positive(freq_hz, 'freq_hz')
    return 1.5 - 0.5 * min(1.0, max(0.0, math.log2(freq / 100)))


# ---- setup ---------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Setup:
    """One subwoofer and main crossover. Building it checks every hard bound."""

    crossover_hz: float
    main_alignment: str = 'LR4'
    sub_alignment: str = 'LR4'
    sample_rate_hz: int = 48000
    subsonic_hz: Optional[float] = None
    subsonic_alignment: str = 'BW4'
    sealed_fc_hz: Optional[float] = None
    sealed_qtc: float = 0.707
    ported_fb_hz: Optional[float] = None
    ported_fs_hz: Optional[float] = None
    ported_qts: float = 0.383
    ported_ql: float = 7.0
    ported_compliance_ratio: float = math.sqrt(2)
    invert_sub: bool = False
    allpass_order: Optional[int] = None     # None: the solver chooses
    allpass_freq_hz: Optional[float] = None
    allpass_q: Optional[float] = None
    allpass_path: Optional[str] = None      # None: the path that leads
    gain_db: float = 0.0                    # trim of the subwoofer, a cut only
    limiter_dbfs: float = -1.0
    allow_positive_gain_boost: bool = False

    def __post_init__(self):
        def put(name, value):
            object.__setattr__(self, name, value)

        if _flag(self.allow_positive_gain_boost, 'allow_positive_gain_boost'):
            raise AllpassSafetyError('allow_positive_gain_boost: a positive gain is never allowed here',
                                     'positive_gain_refused')
        rate = _number(self.sample_rate_hz, 'sample_rate_hz')
        if rate not in SAMPLE_RATES_HZ:
            raise AllpassSafetyError(f"sample_rate_hz: must be one of {', '.join(map(str, SAMPLE_RATES_HZ))}",
                                     'sample_rate_unsupported')
        put('sample_rate_hz', int(rate))
        for name in ('crossover_hz', 'subsonic_hz', 'allpass_freq_hz'):
            if getattr(self, name) is None and name != 'crossover_hz':
                continue
            freq = _number(getattr(self, name), name)
            if not 0 < freq < rate / 2:
                raise AllpassSafetyError(f'{name}: must be above 0 and below half the sample rate, {rate / 2:g} Hz',
                                         f'{name}_out_of_bounds')
            put(name, freq)
        _choice(self.main_alignment, 'main_alignment', ALIGNMENTS)
        _choice(self.sub_alignment, 'sub_alignment', ALIGNMENTS)
        _choice(self.subsonic_alignment, 'subsonic_alignment', SUBSONIC_ALIGNMENTS)
        _flag(self.invert_sub, 'invert_sub')
        gain = _number(self.gain_db, 'gain_db')
        if gain > 0:
            raise AllpassSafetyError(f'gain_db: {gain:g} dB is a boost; only 0 dB or a cut is allowed',
                                     'positive_gain_refused')
        if gain < MIN_GAIN_DB:
            raise AllpassEngineError(f'gain_db: must not be below {MIN_GAIN_DB:g} dB')
        put('gain_db', gain)
        limiter = _number(self.limiter_dbfs, 'limiter_dbfs')
        if not LIMITER_DBFS[0] <= limiter <= LIMITER_DBFS[1]:
            raise AllpassSafetyError(f'limiter_dbfs: must be from {LIMITER_DBFS[0]:g} to {LIMITER_DBFS[1]:g} dBFS',
                                     'limiter_out_of_bounds')
        put('limiter_dbfs', limiter)
        self._check_allpass()
        self._check_enclosure(put)

    def _check_allpass(self):
        if self.allpass_q is not None:
            _allpass_q(self.allpass_q)
        if self.allpass_order is not None and (type(self.allpass_order) is not int
                                               or self.allpass_order not in (1, 2)):
            raise AllpassEngineError('allpass_order: must be 1 or 2')
        if self.allpass_order == 1 and self.allpass_q is not None:
            raise AllpassEngineError('allpass_q: a first-order all-pass has no Q')
        if self.allpass_path is not None:
            _choice(self.allpass_path, 'allpass_path', PATHS)
            if self.allpass_freq_hz is None:
                raise AllpassEngineError('allpass_path: needs allpass_freq_hz; the solver uses the leading path')

    def _check_enclosure(self, put):
        for name in ('sealed_qtc', 'ported_qts', 'ported_ql', 'ported_compliance_ratio'):
            put(name, _positive(getattr(self, name), name))
        for name in ('sealed_fc_hz', 'ported_fb_hz', 'ported_fs_hz'):
            if getattr(self, name) is not None:
                put(name, _positive(getattr(self, name), name))
        if self.sealed_fc_hz is not None and self.ported_fb_hz is not None:
            raise AllpassEngineError('sealed_fc_hz: a box is either sealed or ported')
        if self.ported_fs_hz is not None and self.ported_fb_hz is None:
            raise AllpassEngineError('ported_fs_hz: needs ported_fb_hz')
        if self.ported_fb_hz is not None:
            floor = subsonic_floor_hz(self.ported_fb_hz)
            if self.subsonic_hz is None:
                raise AllpassSafetyError(f'subsonic_hz: a ported subwoofer needs a subsonic high-pass of at least '
                                         f'{floor:g} Hz', 'subsonic_missing')
            if self.subsonic_hz < floor:
                raise AllpassSafetyError(
                    f'subsonic_hz: {self.subsonic_hz:g} Hz is below the floor of {floor:g} Hz for a port tuned to '
                    f'{self.ported_fb_hz:g} Hz, max(18, 0.75 * Fb); below its tuning the port does not hold the cone',
                    'subsonic_below_ported_floor')
        if self.subsonic_hz is not None and self.subsonic_hz >= self.crossover_hz:
            raise AllpassEngineError('subsonic_hz: must be below crossover_hz')

    @property
    def enclosure(self):
        return 'sealed' if self.sealed_fc_hz is not None else 'ported' if self.ported_fb_hz is not None else 'none'

    def sections(self, path):
        """The sections of the ``sub`` or ``main`` path, without the all-pass."""
        if _choice(path, 'path', PATHS) == 'main':
            return crossover_sections(self.main_alignment, 'highpass', self.crossover_hz)
        found = crossover_sections(self.sub_alignment, 'lowpass', self.crossover_hz)
        if self.subsonic_hz is not None:
            found += crossover_sections(self.subsonic_alignment, 'highpass', self.subsonic_hz)
        if self.enclosure == 'sealed':
            found += sealed_sections(self.sealed_fc_hz, self.sealed_qtc)
        elif self.enclosure == 'ported':
            found += ported_sections(self.ported_fb_hz, self.ported_fs_hz, self.ported_qts, self.ported_ql,
                                     self.ported_compliance_ratio)
        return found


@dataclasses.dataclass(frozen=True)
class Allpass:
    """A unity-gain all-pass in one path."""

    path: str
    order: int
    freq_hz: float
    q: Optional[float] = None

    def sections(self, path):
        return allpass_sections(self.order, self.freq_hz, self.q) if path == self.path else ()

    def camilladsp(self):
        parameters = {'type': 'AllpassFO', 'freq': self.freq_hz} if self.order == 1 else {
            'type': 'Allpass', 'freq': self.freq_hz, 'q': self.q}
        return {'type': 'Biquad', 'parameters': parameters}


# ---- audit ---------------------------------------------------------------------------------------
def _path(setup, allpass, path):
    return setup.sections(path) + (allpass.sections(path) if allpass else ())


def phase_difference_deg(setup, freq_hz, allpass=None):
    """Phase of the subwoofer path minus that of the main path, wrapped. Positive: the subwoofer leads."""
    sub, main = (response(_path(setup, allpass, path), freq_hz).phase_deg for path in PATHS)
    return wrap_deg(sub - main + (180.0 if setup.invert_sub else 0.0))


def summation_loss_db(setup, freq_hz, allpass=None):
    """What the sum of both paths loses against the same two levels in phase; 0 is ideal, -200 a cancellation."""
    sub, main = (10 ** (response(setup.sections(path), freq_hz).magnitude_db / 20) for path in PATHS)
    angle = math.radians(phase_difference_deg(setup, freq_hz, allpass))
    return 20 * math.log10(max(1e-10, abs(sub * cmath.exp(1j * angle) + main) / (sub + main)))


def peak_group_delay(sections):
    """The response in 25-150 Hz that is worst against the threshold."""
    return max((response(sections, freq) for freq in frequency_grid(*BOOM_BAND_HZ, SCAN_STEPS_PER_OCTAVE)),
               key=lambda item: item.gd_cycles / audibility_threshold_cycles(item.freq_hz))


def audit(setup, allpass=None):
    """The flags and numbers of a setup with or without an all-pass."""
    difference = phase_difference_deg(setup, setup.crossover_hz, allpass)
    peak = peak_group_delay(_path(setup, allpass, 'sub'))
    threshold = audibility_threshold_cycles(peak.freq_hz)
    flags = [MISMATCH] if abs(difference) > MISMATCH_DEG else []
    if peak.gd_cycles > threshold:
        flags.append(BOOM)
    return {'flags': flags or [CLEAN], 'phase_diff_deg': difference,
            'leading_path': None if abs(difference) < 0.01 else 'sub' if difference > 0 else 'main',
            'summation_loss_db': summation_loss_db(setup, setup.crossover_hz, allpass),
            'peak_freq_hz': peak.freq_hz, 'peak_gd_ms': peak.gd_ms, 'peak_gd_cycles': peak.gd_cycles,
            'audibility_threshold_cycles': threshold}


# ---- solver --------------------------------------------------------------------------------------
def _allpass_freq(lag_deg, freq_hz, q=None):
    """Where an all-pass must sit to lag by ``lag_deg`` at ``freq_hz``; q None is the first order."""
    tangent = math.tan(math.radians(lag_deg / 2))
    if q is None:
        return freq_hz / tangent
    # arg(1 - x^2 + j x / q) = lag / 2, so x^2 tan + x / q - tan = 0 for x = freq / f0, in a form without cancellation.
    return freq_hz * (1 / q + math.sqrt(1 / q ** 2 + 4 * tangent ** 2)) / (2 * tangent)


def solve_allpass(setup):
    """The all-pass for the leading path, or None if the paths are within 15 degrees already.

    For each Q the frequency that closes the gap at the crossover has a closed form. Among these candidates the smallest
    remaining mismatch within half an octave of the crossover wins, with 10 degrees for each cycle of added delay there.
    """
    crossover = setup.crossover_hz
    lead = phase_difference_deg(setup, crossover)
    if abs(lead) <= TARGET_DEG:
        return None
    path, best = 'sub' if lead > 0 else 'main', None
    shapes = [] if setup.allpass_order == 2 or setup.allpass_q is not None else [(1, None)]
    if setup.allpass_order != 1:
        shapes += [(2, float(q)) for q in ((setup.allpass_q,) if setup.allpass_q is not None else SOLVER_Q)]
    around = [crossover * 2 ** (step / 8) for step in range(-4, 5)]
    before = [phase_difference_deg(setup, freq) for freq in around]
    for order, q in shapes:
        # Half a turn and more is out of reach of the first order.
        if order == 1 and abs(lead) >= 180.0 - TARGET_DEG:
            continue
        freq = round(_allpass_freq(abs(lead), crossover, q), 2)
        if not MIN_ALLPASS_HZ <= freq <= 0.45 * setup.sample_rate_hz:
            continue
        candidate = Allpass(path, order, freq, q)
        if abs(phase_difference_deg(setup, crossover, candidate)) > TARGET_DEG:
            continue
        sections, sign = candidate.sections(path), 1 if path == 'sub' else -1
        error = math.sqrt(math.fsum(wrap_deg(value + sign * response(sections, at).phase_deg) ** 2
                                    for value, at in zip(before, around)) / len(around))
        score = error + SOLVER_DEG_PER_CYCLE * response(sections, crossover).gd_cycles
        if best is None or score < best[0] - 1e-9:
            best = score, candidate
    return best[1] if best else None


def _chosen_allpass(setup):
    """(source, all-pass): the stated one, or that of the solver."""
    if setup.allpass_freq_hz is None:
        allpass = solve_allpass(setup)
        if allpass:
            return 'solver', allpass
        reached = abs(phase_difference_deg(setup, setup.crossover_hz)) <= TARGET_DEG
        return ('not_needed' if reached else 'not_found'), None
    order = setup.allpass_order or (1 if setup.allpass_q is None else 2)
    q = None if order == 1 else float(0.707 if setup.allpass_q is None else setup.allpass_q)
    leading = 'main' if phase_difference_deg(setup, setup.crossover_hz) < 0 else 'sub'
    return 'stated', Allpass(setup.allpass_path or leading, order, setup.allpass_freq_hz, q)


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _pass_filters(name, alignment, kind, freq_hz):
    family = {'BW': 'Butterworth', 'LR': 'LinkwitzRiley'}.get(alignment[:2])
    if family and alignment != 'BW1':
        return {name: {'type': 'BiquadCombo', 'parameters': {
            'type': family + kind.capitalize(), 'freq': freq_hz, 'order': int(alignment[2:])}}}
    section, = crossover_sections(alignment, kind, freq_hz)
    parameters = {'type': kind.capitalize() + ('FO' if alignment == 'BW1' else ''), 'freq': section.f0_hz}
    if alignment != 'BW1':
        parameters['q'] = SECTIONS[alignment][0][1]
    return {name: {'type': 'Biquad', 'parameters': parameters}}


def _build_config(setup, allpass):
    main = _pass_filters('main_highpass', setup.main_alignment, 'highpass', setup.crossover_hz)
    sub = {'sub_trim': {'type': 'Gain', 'parameters': {
        'gain': setup.gain_db, 'scale': 'dB', 'inverted': False, 'mute': False}}}
    if setup.subsonic_hz is not None:
        sub.update(_pass_filters('sub_subsonic', setup.subsonic_alignment, 'highpass', setup.subsonic_hz))
    sub.update(_pass_filters('sub_lowpass', setup.sub_alignment, 'lowpass', setup.crossover_hz))
    if allpass:
        (sub if allpass.path == 'sub' else main)[f'{allpass.path}_allpass'] = allpass.camilladsp()

    def source(channel, gain, inverted=False):
        return {'channel': channel, 'gain': gain, 'scale': 'dB', 'inverted': inverted}

    half = 20 * math.log10(0.5)             # the same signal on both inputs stays at 0 dB
    return {
        'title': 'allpass_group_delay_engine', 'description': '2.1: stereo mains and one mono subwoofer',
        'devices': {
            'samplerate': setup.sample_rate_hz, 'chunksize': 2048 if setup.sample_rate_hz > 48000 else 1024,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': 3, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}},
        'filters': {**main, **sub, 'safety_limiter': {'type': 'Limiter', 'parameters': {
            'clip_limit': setup.limiter_dbfs, 'soft_clip': False}}},
        'mixers': {'sub_routing': {
            'channels': {'in': 2, 'out': 3}, 'labels': ['L', 'R', 'Sub'],
            'mapping': [{'dest': 0, 'sources': [source(0, 0.0)]}, {'dest': 1, 'sources': [source(1, 0.0)]},
                        {'dest': 2, 'sources': [source(channel, half, setup.invert_sub) for channel in (0, 1)]}]}},
        'pipeline': [{'type': 'Mixer', 'name': 'sub_routing'},
                     {'type': 'Filter', 'channels': [0, 1], 'names': list(main)},
                     {'type': 'Filter', 'channels': [2], 'names': list(sub)},
                     {'type': 'Filter', 'channels': [0, 1, 2], 'names': ['safety_limiter']}]}


def lint(setup, config):
    """The report of ``dsp_linter`` with what this setup knows about the subwoofer output."""
    options = {'sample_rate_hz': setup.sample_rate_hz, 'speaker_mode': '2.1'}
    if setup.enclosure == 'ported':
        options.update(ported_sub_channels=[2], port_tuning_hz=setup.ported_fb_hz)
    try:
        return lint_dsp_config(config, **options)
    except DspLinterError as error:
        raise AllpassEngineError(f'dsp_linter: {error}', 'linter_refused') from None


def to_camilladsp_config(setup):
    """The configuration with the all-pass, refused unless ``dsp_linter`` finds nothing at all."""
    config = _build_config(setup, _chosen_allpass(setup)[1])
    result = lint(setup, config)
    if result['verdict'] != 'pass' or result['violations'] or result['warnings']:
        raise AllpassEngineError('dsp_linter: ' + ' '.join(result['violations'] + result['warnings']),
                                 'linter_refused')
    return config


def to_yaml(setup):
    """The configuration as CamillaDSP YAML."""
    return ('# CamillaDSP crossover with unity-gain phase alignment. Not applied, not measured.\n'
            '# Replace both device placeholders and turn the volume down before the first use.\n'
            + dump_yaml(to_camilladsp_config(setup)))


# ---- report --------------------------------------------------------------------------------------
def _plain(value):
    """JSON types with rounded numbers."""
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return round(value, 4) + 0.0 if type(value) is float else value


def _recommendations(setup, source, before, after):
    texts = []
    if source == 'solver':
        texts.append(f"Put the all-pass into the {before['leading_path']} path, which leads at the crossover.")
    elif source == 'not_found':
        texts.append('No all-pass with these limits closes the gap; choose matching crossover slopes.')
    elif source == 'stated' and abs(after['phase_diff_deg']) > TARGET_DEG:
        texts.append('The stated all-pass leaves more than 15 degrees; leave its frequency out to have it solved.')
    flipped = abs(wrap_deg(before['phase_diff_deg'] + 180))
    if flipped <= MISMATCH_DEG < abs(before['phase_diff_deg']):
        texts.append(f'Try the polarity of the subwoofer first: inverted, {flipped:.1f} degrees are left without any '
                     'filter.')
    if BOOM in after['flags']:
        texts.append('An all-pass cannot remove group delay. Use a gentler subsonic high-pass (not below its floor), '
                     'more losses or a different tuning of the box, or a sealed box.')
    if not BAND_HZ[0] <= setup.crossover_hz <= BAND_HZ[1]:
        texts.append('The crossover is outside 15-500 Hz, for which this engine is made.')
    return texts


def analyze_setup(setup):
    """The whole report as plain JSON types."""
    source, allpass = _chosen_allpass(setup)
    before, after = audit(setup), audit(setup, allpass)
    linter = lint(setup, _build_config(setup, allpass))
    grid = sorted({*frequency_grid(), *([setup.crossover_hz] if BAND_HZ[0] <= setup.crossover_hz <= BAND_HZ[1]
                                        else [])})
    table = [{'freq_hz': freq, 'audibility_threshold_cycles': audibility_threshold_cycles(freq),
              **{path: {key: value for key, value in response(_path(setup, allpass, path), freq).to_dict().items()
                        if key != 'freq_hz'} for path in PATHS}} for freq in grid]
    found = None
    if allpass:
        found = {**dataclasses.asdict(allpass), 'gain_db': 0.0, 'camilladsp': allpass.camilladsp(),
                 'added_gd_ms_at_crossover': response(allpass.sections(allpass.path), setup.crossover_hz).gd_ms}
    return _plain({
        'schema_version': SCHEMA_VERSION, 'ok': True, 'applied': False, 'live_sound_changed': False,
        'setup': {**dataclasses.asdict(setup), 'enclosure': setup.enclosure},
        'flags': before['flags'], 'aligned_flags': after['flags'], 'before': before, 'aligned': after,
        'allpass_source': source, 'allpass': found,
        'dsp_linter': {key: linter[key] for key in ('verdict', 'violations', 'warnings')},
        'recommendations': _recommendations(setup, source, before, after), 'response': table,
        'safety_note': SAFETY_NOTE})


def analyze(**fields):
    """Check the fields of ``Setup`` and return the report."""
    return analyze_setup(make_setup(**fields))


def make_setup(**fields):
    unknown = sorted(set(fields) - {field.name for field in dataclasses.fields(Setup)})
    if unknown:
        raise AllpassEngineError(f"unknown field: {', '.join(unknown)}")
    if 'crossover_hz' not in fields:
        raise AllpassEngineError('crossover_hz: is required')
    return Setup(**fields)


# ---- presets -------------------------------------------------------------------------------------
_PORTED = {'crossover_hz': 80.0, 'ported_fb_hz': 28.0, 'ported_fs_hz': 25.0, 'ported_qts': 0.35, 'ported_ql': 15.0,
           'ported_compliance_ratio': 0.7, 'subsonic_hz': 24.0}
PRESETS = {                                 # name: (description, expected flags or None if refused, fields)
    'matched_lr4_80hz_phase_coherent': (
        'LR4 on both sides at 80 Hz: in phase at the crossover', (CLEAN,), {'crossover_hz': 80.0}),
    'mismatched_lr4_main_bw2_sub_allpass_fix': (
        'LR4 mains and the BW2 plate amplifier of a subwoofer: 90 degrees apart, repaired by an all-pass',
        (MISMATCH,), {'crossover_hz': 80.0, 'sub_alignment': 'BW2'}),
    'ported_28hz_sub_group_delay_boom_warn': (
        'Large low-loss ported box tuned to 28 Hz with a steep subsonic high-pass: the bass hangs on',
        (MISMATCH, BOOM), _PORTED),
    'sealed_sub_tight_group_delay_clean': (
        'Sealed subwoofer with a resonance of 32 Hz: short delay, small phase error', (CLEAN,),
        {'crossover_hz': 80.0, 'sealed_fc_hz': 32.0}),
    'unsafe_subsonic_below_ported_floor': (
        'REFUSED: subsonic high-pass at 16 Hz for a port tuned to 28 Hz', None, {**_PORTED, 'subsonic_hz': 16.0}),
    'unsafe_allpass_q_25': (
        'REFUSED: all-pass with a Q of 25', None,
        {'crossover_hz': 80.0, 'sub_alignment': 'BW2', 'allpass_freq_hz': 80.0, 'allpass_q': 25.0}),
}


def list_presets():
    """Name, description, whether it is safe, and the flags it raises."""
    return [{'name': name, 'description': text, 'safe': flags is not None, 'expected_flags': list(flags or ())}
            for name, (text, flags, _) in PRESETS.items()]


def preset_fields(name):
    """The fields of a preset, as a new dict."""
    if type(name) is not str or name not in PRESETS:
        raise AllpassEngineError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return dict(PRESETS[name][2])


def preset_report(name):
    """The report of a preset; the unsafe ones raise ``AllpassSafetyError``."""
    return analyze(**preset_fields(name))


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    """The report as text."""
    setup, allpass = report['setup'], report['allpass']
    lines = [f"Crossover: {setup['crossover_hz']:g} Hz, main {setup['main_alignment']}, "
             f"sub {setup['sub_alignment']}, box {setup['enclosure']}", f"Flags: {', '.join(report['flags'])}"]

    def numbers(title, part):
        lines.extend((
            f'{title}:', f"  phase sub - main   {round(part['phase_diff_deg'], 1) + 0.0:.1f} deg",
            f"  summation loss     {part['summation_loss_db']:.2f} dB",
            f"  worst group delay  {part['peak_gd_ms']:.2f} ms = {part['peak_gd_cycles']:.2f} cycles at "
            f"{part['peak_freq_hz']:.1f} Hz (audible above {part['audibility_threshold_cycles']:.2f})"))

    numbers('As stated', report['before'])
    if allpass:
        shape = '' if allpass['q'] is None else f", Q {allpass['q']:g}"
        lines.append(f"All-pass ({report['allpass_source']}): order {allpass['order']} at {allpass['freq_hz']:g} Hz"
                     f"{shape}, 0.0 dB, in the {allpass['path']} path")
        numbers('With the all-pass', report['aligned'])
        lines.append(f"Flags with the all-pass: {', '.join(report['aligned_flags'])}")
    else:
        lines.append(f"All-pass: {report['allpass_source'].replace('_', ' ')}")
    linter = report['dsp_linter']
    lines.append(f"dsp_linter: {linter['verdict'].upper()}, {len(linter['violations'])} violations, "
                 f"{len(linter['warnings'])} warnings")
    lines.extend(f'- {text}' for text in report['recommendations'])
    return '\n'.join([*lines, report['safety_note']])


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.allpass_group_delay_engine', allow_abbrev=False,
        description='Crossover phase coherence, unity-gain all-pass alignment and group-delay audibility. Read-only.',
        epilog='Exit status: 0 for a report, also with warnings; 2 for a refused or invalid request.')
    parser.add_argument('--preset', metavar='NAME', help='start from a preset; other options replace its values')
    parser.add_argument('--list-presets', action='store_true', help='print the presets')
    parser.add_argument('--json', action='store_true', help='print JSON')
    parser.add_argument('--emit-yaml', action='store_true', help='print the CamillaDSP configuration')
    choices = {'main_alignment': ALIGNMENTS, 'sub_alignment': ALIGNMENTS, 'subsonic_alignment': SUBSONIC_ALIGNMENTS,
               'allpass_path': PATHS}
    for field in dataclasses.fields(Setup):
        options = {'dest': field.name, 'default': argparse.SUPPRESS}
        if field.default is False:
            options['action'] = 'store_true'
        elif field.name in choices:
            options['choices'] = choices[field.name]
        else:
            options.update(type=int if field.name == 'allpass_order' else float, metavar='N')
        if field.name == 'allow_positive_gain_boost':
            options['help'] = 'always refused'
        parser.add_argument('--' + field.name.replace('_', '-'), **options)
    return parser


def _run(options):
    """The text to print."""
    if options.list_presets:
        presets = list_presets()
        if options.json:
            return json.dumps({'schema_version': SCHEMA_VERSION, 'presets': presets}, indent=2)
        return '\n'.join(f"{item['name']}\n    {item['description']}" for item in presets)
    given = vars(options)
    fields = preset_fields(options.preset) if options.preset is not None else {}
    fields.update({field.name: given[field.name] for field in dataclasses.fields(Setup) if field.name in given})
    if not fields:
        raise AllpassEngineError('nothing to do: give --preset, --crossover-hz or --list-presets')
    setup = make_setup(**fields)
    text = to_yaml(setup) if options.emit_yaml else None
    if options.json:
        report = analyze_setup(setup)
        if text is not None:
            report['camilladsp_yaml'] = text
        return json.dumps(report, indent=2, allow_nan=False)
    return format_report(analyze_setup(setup)) if text is None else text.rstrip('\n')


def main(argv=None):
    """0 for a report, 2 for a refusal."""
    options = _parser().parse_args(argv)
    try:
        text = _run(options)
    except AllpassEngineError as error:
        print(f'error: {error.message}', file=sys.stderr)
        if options.json:
            print(json.dumps({'schema_version': SCHEMA_VERSION, 'ok': False,
                              'error': {'code': error.code, 'message': error.message}}, indent=2))
        return 2
    try:
        print(text, flush=True)
    except BrokenPipeError:                 # a reader like head has stopped
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return 0


if __name__ == '__main__':
    sys.exit(main())
