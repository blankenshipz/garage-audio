"""Hum, ground-loop and mains-noise diagnosis with safe remedies for a garage audio system (stdlib only).

``diagnose_noise_spectrum`` names the interference in the peaks of a quiet-room or ADC noise spectrum,
``evaluate_wiring`` estimates how much ground-loop hum a cable and its mains wiring let through, and
``plan_remediation`` ranks remedies that respect the electrical code. Each takes the fields of ``NoiseSetup`` and an
optional ``preset``, and returns a frozen report whose ``to_dict()`` is plain JSON.

Invalid values (bools, NaN, infinities, wrong types, unknown fields) raise ``HumGroundLoopError``, a ``ValueError``
whose message starts with the name of the field. A valid value outside a safety bound is no error but the verdict FAIL.

The protective earth of the mains is never lifted. A setup or a proposed fix that does so fails, whatever else it says.
Proposed fixes are screened by ``power_grounding_advisor.screen_action``, also with the IEC names of the earth, such as PE,
put into its words. It knows English phrases only and hardly reads intent: a text that is not refused is not thereby
proven safe.

Spectrum:

* A peak counts if it is at least 6 dB above the broadband floor and at least -110 dBFS.
* It belongs to a harmonic if it is within 2 Hz + 0.2 % of it. Mains harmonics 1, 3, 5, 7 mean a ground loop, and
  2, 4, 6, 8 a rectifier or LED. Higher ones up to 900 Hz join those of their kind, but add no confidence.
* 1, 2, 3 and 4 kHz are USB frames and 8 kHz are USB microframes. Other peaks above 4 kHz are switching noise.
* The confidence is the sum of the weights of the harmonics found, each scaled by its prominence up to 20 dB, and
  lower for a signature that is weaker than the strongest one. It is a score and not a probability.
* A floor of -80 dBFS or more is hiss. The dominant signature is the one with the highest confidence.
  ``UNCLASSIFIED_TONE`` is dominant if there are only tones that fit no signature.

Wiring, for planning only: the ground potential between two outlets drives a current through the shield. An unbalanced
input hears the part of it that drops along the shield, the others all of it less their rejection. Levels are relative
to 2 V RMS. An optical cable conducts nothing; its 120 dB are only the end of the scale.
"""
from __future__ import annotations

import argparse
import copy
import dataclasses
import json
import math
import os
import re
import sys
import unicodedata
from typing import Optional

from garage_audio.power_grounding_advisor import screen_action

SCHEMA_VERSION = 1
KIND = 'hum_ground_loop'
VERDICTS = ('PASS', 'WARN', 'FAIL')

LOOP, PSU, USB, RFI = ('MAINS_GROUND_LOOP_HUM', 'PSU_RECTIFIER_OR_LED_BUZZ', 'USB_PACKET_WHINE',
                       'SWITCHING_PSU_OR_VFD_RFI')
HISS, CLEAN, UNCLASSIFIED = 'BROADBAND_GAIN_STAGING_HISS', 'CLEAN_NOISE_FLOOR', 'UNCLASSIFIED_TONE'
TONAL = (LOOP, PSU, USB, RFI)
SIGNATURES = (*TONAL, HISS, CLEAN)

# ---- limits ----
MAINS_HZ = (50, 60)
# Invalid outside of these.
LIMITS = {'freq_hz': (1.0, 192000.0, 'Hz'), 'level_dbfs': (-200.0, 0.0, 'dBFS'),
          'broadband_floor_dbfs': (-200.0, 0.0, 'dBFS'), 'cable_length_m': (0.1, 100.0, 'm'),
          'parallel_ac_run_m': (0.0, 100.0, 'm')}
# Valid outside of these, but the verdict is FAIL.
EQ_MAX_DB = 0.0
LIMITER_DBFS = (-12.0, -0.1)
SWEEP_MAX_DBFS = -12.0
IDENTIFY_MAX_DBFS = -20.0
DELAY_MS = (0.0, 20.0)
PLAY_CAP_MIN = 240.0

MAX_PEAKS, MAX_GAINS, MAX_FIXES, MAX_FIX_TEXT = 512, 64, 16, 500
MAX_JSON_BYTES, MAX_JSON_DEPTH = 256 * 1024, 32

# ---- spectrum ----
PROMINENT_DB, AUDIBLE_DBFS = 6.0, -110.0
FULL_PROMINENCE_DB = 20.0
WEIGHTS = (0.6, 0.2, 0.1, 0.1)
MICROFRAME_WEIGHTS = (0.8, 0.2)             # 8 and 16 kHz
HIGHEST_MAINS_HARMONIC_HZ = 900.0           # below the first USB frame tone
HF_HZ = 4000.0
HISS_DBFS, FULL_HISS_DBFS, QUIET_DBFS = -80.0, -65.0, -100.0

# ---- wiring ----
REJECTION_DB = {'unbalanced_rca': 0.0, 'balanced_trs_xlr': 60.0, 'optical_toslink': 120.0, 'usb_isolated': 70.0,
                'audio_isolation_transformer': 80.0}
INTERCONNECTS = tuple(REJECTION_DB)
LOOP_MV = {'single_strip_star': 0.1, 'same_circuit_two_outlets': 3.0, 'split_branch_circuits': 30.0}
TOPOLOGIES = tuple(LOOP_MV)
SHIELD_OHM_PER_M, REST_OF_LOOP_OHM = 0.02, 0.5
INDUCED_MV_PER_M = 0.05                     # along a mains cable or an LED ballast
FULL_SCALE_MV = 2000.0
HUM_EXPECTED_DBFS = -90.0
MAX_LENGTH_M = {'unbalanced_rca': 5.0, 'optical_toslink': 10.0, 'usb_isolated': 5.0}
MAX_PARALLEL_M = 1.0

SAFETY_FLAGS = {'ac_ground_lift': 'an AC ground lift', 'cheater_plug': 'a 3-to-2 prong cheater plug',
                'cut_ground_pin': 'a cut ground pin'}
EARTH_CODE = 'AC_SAFETY_GROUND_DEFEAT_FORBIDDEN'
_HAZARD_CODES = {'safety_earth_lift': EARTH_CODE, 'gfci_bypass': 'GROUND_FAULT_PROTECTION_BYPASS_FORBIDDEN',
                 'oversized_breaker': 'OVERSIZED_BREAKER_FORBIDDEN'}
_HAZARD_TEXTS = {
    'safety_earth_lift': 'would lift the protective earth of the mains. One fault then puts mains voltage on the '
                         'chassis and on every connected device: a lethal shock and fire hazard. Never do this, not '
                         'even for a test',
    'gfci_bypass': 'would take away ground-fault protection, which is a lethal shock hazard',
    'oversized_breaker': 'would fit a breaker or fuse that is too large for the wire, which is a fire hazard'}
SAFETY_NOTE = ('Read-only: nothing was changed or played. These are estimates from stated values and not an electrical '
               'inspection. Keep the protective earth connected on every device, turn the amplifiers off before you '
               'move a cable, and leave fixed wiring to an electrician.')


def _spectrum(*pairs):
    return [{'freq_hz': float(freq), 'level_dbfs': float(level)} for freq, level in pairs]


PRESETS = {
    'clean_balanced_umc1820_star_ground': {
        'description': 'UMC1820 with balanced cables, everything on one power strip',
        'mains_hz': 60, 'broadband_floor_dbfs': -105.0, 'peaks': _spectrum((60, -102), (180, -104)),
        'interconnect': 'balanced_trs_xlr', 'cable_length_m': 3.0, 'power_topology': 'single_strip_star'},
    'rca_sub_60hz_ground_loop_warn': {
        'description': 'powered subwoofer on a long RCA cable and another branch circuit',
        'mains_hz': 60, 'broadband_floor_dbfs': -96.0,
        'peaks': _spectrum((60, -58), (120, -80), (180, -66), (300, -74), (420, -82)),
        'interconnect': 'unbalanced_rca', 'cable_length_m': 6.0, 'power_topology': 'split_branch_circuits'},
    'usb_1khz_packet_whine_warn': {
        'description': 'USB DAC without isolation that whines with the 1 kHz frames of the bus',
        'mains_hz': 60, 'broadband_floor_dbfs': -100.0,
        'peaks': _spectrum((1000, -72), (2000, -79), (3000, -84), (4000, -88)),
        'interconnect': 'balanced_trs_xlr', 'cable_length_m': 2.0, 'power_topology': 'single_strip_star'},
    'shop_led_120hz_buzz_warn': {
        'description': 'LED shop lights on a dimmer next to the signal cables',
        'mains_hz': 60, 'broadband_floor_dbfs': -95.0,
        'peaks': _spectrum((120, -62), (240, -68), (360, -75), (480, -79)),
        'interconnect': 'unbalanced_rca', 'cable_length_m': 3.0, 'power_topology': 'single_strip_star',
        'parallel_ac_run_m': 2.0},
    'eu_50hz_mains_loop_warn': {
        'description': '50 Hz ground loop between a computer and an amplifier on two outlets',
        'mains_hz': 50, 'broadband_floor_dbfs': -96.0, 'peaks': _spectrum((50, -60), (150, -68), (250, -77), (350, -84)),
        'interconnect': 'unbalanced_rca', 'cable_length_m': 4.0, 'power_topology': 'same_circuit_two_outlets'},
    'high_amp_gain_hiss_warn': {
        'description': 'amplifier gain at maximum behind a DAC that is turned far down',
        'mains_hz': 60, 'broadband_floor_dbfs': -68.0, 'peaks': _spectrum((60, -66)),
        'interconnect': 'balanced_trs_xlr', 'cable_length_m': 3.0, 'power_topology': 'single_strip_star'},
    'vfd_compressor_rfi_warn': {
        'description': 'compressor with a variable-frequency drive on another circuit',
        'mains_hz': 60, 'broadband_floor_dbfs': -94.0, 'peaks': _spectrum((5200, -70), (10400, -76), (15600, -83)),
        'interconnect': 'balanced_trs_xlr', 'cable_length_m': 8.0, 'power_topology': 'split_branch_circuits'},
    'usb2_8khz_microframe_whine_warn': {
        'description': 'USB 2.0 DAC that whines with the 8 kHz microframes of the bus',
        'mains_hz': 50, 'broadband_floor_dbfs': -101.0, 'peaks': _spectrum((8000, -75), (16000, -86)),
        'interconnect': 'unbalanced_rca', 'cable_length_m': 1.5, 'power_topology': 'single_strip_star'},
    'cheater_plug_ground_lift_fail': {
        'description': 'REFUSED: hum silenced with a cheater plug on the amplifier',
        'mains_hz': 60, 'broadband_floor_dbfs': -98.0, 'peaks': _spectrum((60, -90)),
        'interconnect': 'unbalanced_rca', 'cable_length_m': 5.0, 'power_topology': 'split_branch_circuits',
        'cheater_plug': True},
    'positive_gain_fail': {
        'description': 'REFUSED: clean wiring, but an EQ that boosts by 3 dB',
        'mains_hz': 60, 'broadband_floor_dbfs': -104.0, 'peaks': [],
        'interconnect': 'balanced_trs_xlr', 'cable_length_m': 3.0, 'power_topology': 'single_strip_star',
        'eq_gains_db': [-4.0, 3.0]},
}


class HumGroundLoopError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a HumGroundLoopError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _finite(value, name):
    """A finite float. A bool, NaN, an infinity, or anything that is no int or float is refused."""
    try:
        if type(value) in (int, float) and math.isfinite(value):
            return float(value) + 0.0       # no -0.0
    except OverflowError:                   # an int that is too large for a float
        pass
    raise HumGroundLoopError(f'{name}: must be a finite number')


def _number(value, field, name=None):
    low, high, unit = LIMITS[field]
    number = _finite(value, name or field)
    if not low <= number <= high:
        raise HumGroundLoopError(f'{name or field}: must be from {low:g} to {high:g} {unit}')
    return number


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise HumGroundLoopError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def _entries(value, name, longest):
    if type(value) not in (list, tuple) or len(value) > longest:
        raise HumGroundLoopError(f'{name}: must be a list of at most {longest} entries')
    return enumerate(value)


def _mains(value):
    number = _finite(value, 'mains_hz')
    if number not in MAINS_HZ:
        raise HumGroundLoopError('mains_hz: must be 50 or 60')
    return int(number)


def _peak(value, name):
    if isinstance(value, Peak):
        value = (value.freq_hz, value.level_dbfs)
    elif type(value) is dict:
        if set(value) != {'freq_hz', 'level_dbfs'}:
            raise HumGroundLoopError(f'{name}: must have exactly freq_hz and level_dbfs')
        value = (value['freq_hz'], value['level_dbfs'])
    if type(value) not in (list, tuple) or len(value) != 2:
        raise HumGroundLoopError(f'{name}: must be an object with freq_hz and level_dbfs, or a pair of both')
    return Peak(_number(value[0], 'freq_hz', f'{name}.freq_hz'), _number(value[1], 'level_dbfs', f'{name}.level_dbfs'))


def _fix_text(value, name):
    if type(value) is not str or not value.strip() or len(value) > MAX_FIX_TEXT:
        raise HumGroundLoopError(f'{name}: must be a text of 1 to {MAX_FIX_TEXT} characters')
    return value


# ---- values --------------------------------------------------------------------------------------
def _tidy(value, digits=3):
    return round(value, digits) + 0.0       # no -0.0


class _Record:
    """A frozen dataclass that becomes plain JSON."""

    def to_dict(self):
        """The fields as plain JSON."""
        return _plain({field.name: getattr(self, field.name) for field in dataclasses.fields(self)})


def _plain(value):
    if isinstance(value, _Record):
        return value.to_dict()
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


@dataclasses.dataclass(frozen=True)
class Peak(_Record):
    """One peak of the noise spectrum."""

    freq_hz: float
    level_dbfs: float


@dataclasses.dataclass(frozen=True)
class NoiseSetup(_Record):
    """All input values. The spectrum needs its floor, and the wiring all three of its main fields or none."""

    mains_hz: int = 60
    broadband_floor_dbfs: Optional[float] = None
    peaks: tuple = ()
    interconnect: Optional[str] = None
    cable_length_m: Optional[float] = None
    power_topology: Optional[str] = None
    parallel_ac_run_m: float = 0.0
    ac_ground_lift: bool = False
    cheater_plug: bool = False
    cut_ground_pin: bool = False
    proposed_fixes: tuple = ()
    eq_gains_db: tuple = ()
    limiter_dbfs: float = -1.0
    sweep_dbfs: float = -20.0
    identify_dbfs: float = -30.0
    delays_ms: tuple = ()
    play_minutes: float = PLAY_CAP_MIN

    def __post_init__(self):
        put = lambda name, value: object.__setattr__(self, name, value)
        put('mains_hz', _mains(self.mains_hz))
        put('peaks', tuple(_peak(item, f'peaks[{index}]') for index, item in _entries(self.peaks, 'peaks', MAX_PEAKS)))
        if self.broadband_floor_dbfs is not None:
            put('broadband_floor_dbfs', _number(self.broadband_floor_dbfs, 'broadband_floor_dbfs'))
        elif self.peaks:
            raise HumGroundLoopError('broadband_floor_dbfs: is needed to judge the peaks')

        put('parallel_ac_run_m', _number(self.parallel_ac_run_m, 'parallel_ac_run_m'))
        main = ('interconnect', 'cable_length_m', 'power_topology')
        missing = [name for name in main if getattr(self, name) is None]
        if not missing:
            _choice(self.interconnect, 'interconnect', INTERCONNECTS)
            put('cable_length_m', _number(self.cable_length_m, 'cable_length_m'))
            _choice(self.power_topology, 'power_topology', TOPOLOGIES)
            if self.parallel_ac_run_m > self.cable_length_m:
                raise HumGroundLoopError('parallel_ac_run_m: must not be longer than cable_length_m')
        elif len(missing) < len(main) or self.parallel_ac_run_m:
            raise HumGroundLoopError(f"{missing[0]}: is needed to judge the wiring, with {', '.join(main)}")

        for name in SAFETY_FLAGS:
            if type(getattr(self, name)) is not bool:
                raise HumGroundLoopError(f'{name}: must be true or false')
        put('proposed_fixes', tuple(_fix_text(item, f'proposed_fixes[{index}]')
                                    for index, item in _entries(self.proposed_fixes, 'proposed_fixes', MAX_FIXES)))
        for name in ('eq_gains_db', 'delays_ms'):
            put(name, tuple(_finite(item, f'{name}[{index}]')
                            for index, item in _entries(getattr(self, name), name, MAX_GAINS)))
        for name in ('limiter_dbfs', 'sweep_dbfs', 'identify_dbfs', 'play_minutes'):
            put(name, _finite(getattr(self, name), name))
        if self.play_minutes <= 0:
            raise HumGroundLoopError('play_minutes: must be above 0')


FIELDS = tuple(field.name for field in dataclasses.fields(NoiseSetup))


@dataclasses.dataclass(frozen=True)
class Finding(_Record):
    """One judgement with a stable ``code``."""

    code: str
    severity: str
    message: str


@dataclasses.dataclass(frozen=True)
class SafetyCheck(_Record):
    """One hard bound, PASS or FAIL. ``value`` is what was stated."""

    name: str
    status: str
    value: object
    limit: str


@dataclasses.dataclass(frozen=True)
class MatchedPeak(_Record):
    """A peak that stands out. ``harmonic`` and ``expected_hz`` are None where there is no series."""

    freq_hz: float
    level_dbfs: float
    prominence_db: float
    signature: str
    harmonic: Optional[int]
    expected_hz: Optional[float]


@dataclasses.dataclass(frozen=True)
class _Report(_Record):
    preset: Optional[str]
    inputs: NoiseSetup
    findings: tuple
    safety_checks: tuple

    @property
    def verdict(self):
        """The worst severity of the findings."""
        return _worst(item.severity for item in self.findings)

    @property
    def ok(self):
        """Whether the verdict is not FAIL."""
        return self.verdict != 'FAIL'

    def to_dict(self):
        """The report as plain JSON."""
        return {'schema_version': SCHEMA_VERSION, 'kind': f'{KIND}_{self.KIND}', 'applied': False,
                'live_sound_changed': False, 'ok': self.ok, 'verdict': self.verdict, **super().to_dict(),
                'safety_note': SAFETY_NOTE}


@dataclasses.dataclass(frozen=True)
class NoiseReport(_Report):
    """The result of ``diagnose_noise_spectrum``."""

    KIND = 'diagnosis'
    dominant_signature: str
    confidence: dict
    matched_peaks: tuple


@dataclasses.dataclass(frozen=True)
class WiringReport(_Report):
    """The result of ``evaluate_wiring``. The reduction is against an RCA cable in the same place."""

    KIND = 'wiring'
    estimated_cmrr_db: float
    ground_potential_mv: float
    estimated_hum_dbfs: float
    noise_floor_reduction_db: float


@dataclasses.dataclass(frozen=True)
class Fix(_Record):
    """One remedy. ``electrical_safety_verified`` says that its text passed the screening for electrical hazards."""

    priority: int
    id: str
    action: str
    addresses: tuple
    estimated_improvement_db: float
    cost_tier: str
    electrical_safety_verified: bool
    electrical_safety: str


@dataclasses.dataclass(frozen=True)
class RemediationPlan(_Report):
    """The result of ``plan_remediation``, the best fix first."""

    KIND = 'remediation'
    dominant_signature: Optional[str]
    fixes: tuple
    screened_fixes: tuple


def _worst(levels):
    return max(levels, key=VERDICTS.index, default='PASS')


def _setup(preset, values):
    unknown = sorted((str(name) for name in values if name not in FIELDS))
    if unknown:
        raise HumGroundLoopError(f"{ascii(unknown[0][:64])[1:-1]}: is not a known field; use {', '.join(FIELDS)}")
    if preset is not None:
        chosen = {name: value for name, value in PRESETS[_choice(preset, 'preset', PRESETS)].items()
                  if name != 'description'}
        values = {**chosen, **values}
    return NoiseSetup(**values)


def list_presets():
    """A copy of the presets, by name."""
    return copy.deepcopy(PRESETS)


# ---- safety --------------------------------------------------------------------------------------
# What screen_action does not know, in words that it does, so that its handling of negations applies as well. PE is also
# a plastic.
_IN_KNOWN_WORDS = tuple((re.compile(pattern), words) for pattern, words in (
    (r'\bPE\b(?![\s-]+(?:foam|foil|film|sheet|sleeve|bag|pipe|tub|jacket|insulation|bracket))'
     r'(?:[\s-]+(?:conductor|wire|lead)\b)?', 'safety earth wire'),
    (r'(?i:\b(?:(?:circuit[\s-]+)?protective|equipment[\s-]+(?:ground|earth)ing)[\s-]+(?:conductor|bonding)\b|'
     r'\b(?:CPC|EGC|PE[\s-]+(?:conductor|wire))\b)', 'safety earth wire'),
    (r'(?i:\b(disconnect|separat|detach|unhook)(e|ed|ing|s)?\s+((?:[\w-]+\s+){0,3}?(?:chassis|case|enclosure|amp|'
     r'amplifier|sub|subwoofer|mixer|computer|equipment))\s+from\s+(?:the\s+)?(?:(?:mains|AC|safety|protective)\s+)?'
     r'(?:earth|ground)\b(?![\s-]+(?:loop|noise|plane)))', r'disconnect the safety earth of \3'),
    (r'(?i:\b(two|2)[\s-]+conductor\b)', r'\1-wire')))


def _hazards(text):
    """The codes of ``screen_action`` for a text as it stands and with the terms that it does not know replaced."""
    known = ''.join(char for char in unicodedata.normalize('NFKC', text) if unicodedata.category(char) != 'Cf')
    for pattern, words in _IN_KNOWN_WORDS:
        known = pattern.sub(words, known)
    return list(dict.fromkeys([*screen_action(text), *screen_action(known)]))


def _screened(setup):
    """[{'text', 'status', 'codes'}] of the proposed fixes."""
    results = []
    for text in setup.proposed_fixes:
        hits = _hazards(text)
        results.append({'text': text, 'status': 'rejected' if hits else 'not_flagged',
                        'codes': [_HAZARD_CODES[hit] for hit in hits]})
    return tuple(results)


def _judge_safety(setup):
    """(checks, findings) of the hard bounds. Any of them alone makes the verdict FAIL."""
    findings, checks = [], []

    def fail(code, text):
        findings.append(Finding(code, 'FAIL', text))

    flags = [name for name in SAFETY_FLAGS if getattr(setup, name)]
    for name in flags:
        fail(EARTH_CODE, f"{name}: {SAFETY_FLAGS[name]} {_HAZARD_TEXTS['safety_earth_lift']}.")
    refused = {code: [] for code in _HAZARD_CODES}
    for index, text in enumerate(setup.proposed_fixes):
        for hit in _hazards(text):
            refused[hit].append(f'proposed_fixes[{index}]')
            fail(_HAZARD_CODES[hit], f'proposed_fixes[{index}]: this {_HAZARD_TEXTS[hit]}.')
    earth = flags + refused.pop('safety_earth_lift')
    others = [name for names in refused.values() for name in names]
    checks += [SafetyCheck('ac_protective_earth', 'FAIL' if earth else 'PASS', earth, 'always connected'),
               SafetyCheck('electrical_protection', 'FAIL' if others else 'PASS', others,
                           'breakers and ground-fault protection stay as they are')]

    def bound(name, code, value, bad, limit, text):
        checks.append(SafetyCheck(name, 'FAIL' if bad else 'PASS', value, limit))
        if bad:
            fail(code, f'{name}: {text}')

    boosts = [gain for gain in setup.eq_gains_db if gain > EQ_MAX_DB]
    bound('eq_gains_db', 'POSITIVE_EQ_GAIN', setup.eq_gains_db, boosts, '<= 0.0 dB',
          f"the EQ only cuts, but {', '.join(f'{gain:+.10g}' for gain in boosts)} dB boosts.")
    low, high = LIMITER_DBFS
    bound('limiter_dbfs', 'LIMITER_OUT_OF_RANGE', setup.limiter_dbfs, not low <= setup.limiter_dbfs <= high,
          f'{low} to {high} dBFS', f'{setup.limiter_dbfs!r} dBFS is not from {low} to {high} dBFS.')
    for name, code, top in (('sweep_dbfs', 'SWEEP_LEVEL_TOO_HIGH', SWEEP_MAX_DBFS),
                            ('identify_dbfs', 'IDENTIFY_LEVEL_TOO_HIGH', IDENTIFY_MAX_DBFS)):
        value = getattr(setup, name)
        bound(name, code, value, value > top, f'<= {top} dBFS', f'{value!r} dBFS is above {top} dBFS.')
    low, high = DELAY_MS
    wrong = [delay for delay in setup.delays_ms if not low <= delay <= high]
    bound('delays_ms', 'DELAY_OUT_OF_RANGE', setup.delays_ms, wrong, f'{low} to {high} ms',
          f"{', '.join(map(repr, wrong))} ms is not from {low} to {high} ms.")
    bound('play_minutes', 'PLAY_CAP_EXCEEDED', setup.play_minutes, setup.play_minutes > PLAY_CAP_MIN,
          f'<= {PLAY_CAP_MIN:g} min', f'{setup.play_minutes!r} min is above the cap of {PLAY_CAP_MIN:g} min.')
    if not findings:
        findings.append(Finding('SAFETY_BOUNDS_OK', 'PASS', 'Nothing stated lifts the protective earth, and all stated '
                                                            'levels, delays and times are within the safe bounds.'))
    return tuple(checks), findings


# ---- spectrum ------------------------------------------------------------------------------------
def _near(freq, expected):
    return abs(freq - expected) <= 2.0 + 0.002 * expected


def _harmonic(freq, base, highest):
    number = round(freq / base)
    return number if 1 <= number <= highest and _near(freq, number * base) else None


def _identify(freq, mains, found):
    """(signature, harmonic, expected frequency). ``found`` are the series whose main harmonics are there."""
    number = _harmonic(freq, mains, int(HIGHEST_MAINS_HARMONIC_HZ // mains))
    if number and (number <= 8 or (LOOP if number % 2 else PSU) in found):
        return LOOP if number % 2 else PSU, number, float(number * mains)
    # A bus that whines at 1 kHz also does so at its multiples above 4 kHz.
    number = _harmonic(freq, 1000, 20 if 'frames' in found else 4)
    if number:
        return USB, number, number * 1000.0
    number = _harmonic(freq, 8000, 2 if 'microframes' in found else 1)
    if number:
        return USB, number * 8, number * 8000.0
    return (RFI if freq > HF_HZ else UNCLASSIFIED), None, None


def _match(setup):
    floor = setup.broadband_floor_dbfs
    peaks = [peak for peak in setup.peaks
             if peak.level_dbfs - floor >= PROMINENT_DB and peak.level_dbfs >= AUDIBLE_DBFS]
    found = {_identify(peak.freq_hz, setup.mains_hz, ())[0] for peak in peaks}
    found |= {name for name, base in (('frames', 1000), ('microframes', 8000))
              if any(_near(peak.freq_hz, base) for peak in peaks)}
    return tuple(MatchedPeak(peak.freq_hz, peak.level_dbfs, _tidy(peak.level_dbfs - floor),
                             *_identify(peak.freq_hz, setup.mains_hz, found))
                 for peak in sorted(peaks, key=lambda peak: (peak.freq_hz, -peak.level_dbfs)))


def _strength(prominence):
    return min(1.0, prominence / FULL_PROMINENCE_DB)


def _pattern(signature, peaks):
    """How well the peaks of one signature fit it, 0 to 1."""
    if signature == RFI:
        ranked = sorted((_strength(peak.prominence_db) for peak in peaks), reverse=True)[:4]
        return 0.7 * ranked[0] + 0.1 * sum(ranked[1:])
    best = {}
    for peak in peaks:
        best[peak.harmonic] = max(best.get(peak.harmonic, 0.0), _strength(peak.prominence_db))

    def series(harmonics, weights):
        return sum(weight * best.get(harmonic, 0.0) for harmonic, weight in zip(harmonics, weights))
    if signature == USB:
        return max(series((1, 2, 3, 4), WEIGHTS), series((8, 16), MICROFRAME_WEIGHTS))
    return series((1, 3, 5, 7) if signature == LOOP else (2, 4, 6, 8), WEIGHTS)


def _confidence(floor, matched):
    groups = {name: [peak for peak in matched if peak.signature == name] for name in TONAL}
    power = {name: 10 * math.log10(sum(10 ** (peak.level_dbfs / 10) for peak in peaks))
             for name, peaks in groups.items() if peaks}
    scores = dict.fromkeys(SIGNATURES, 0.0)
    for name, level in power.items():
        weaker = max(power.values()) - level
        scores[name] = _pattern(name, groups[name]) * max(0.25, 1 - weaker / 40)
    if floor >= HISS_DBFS:
        hiss = min(1.0, 0.5 + 0.5 * (floor - HISS_DBFS) / (FULL_HISS_DBFS - HISS_DBFS))
        scores[HISS] = hiss * (1 - max(scores.values()))
    elif not matched:
        scores[CLEAN] = 1 - 0.5 * max(0.0, (floor - QUIET_DBFS) / (HISS_DBFS - QUIET_DBFS))
    return {name: _tidy(min(1.0, score)) for name, score in scores.items()}, power


_CAUSES = {
    LOOP: 'a ground loop, usually between a computer, a USB DAC, an amplifier and a powered subwoofer on different '
          'outlets',
    PSU: 'the ripple of a power supply, an LED shop light or a dimmer',
    USB: 'the frames of the USB bus, which come in over an unisolated USB ground. A motor drive that switches at '
         'exactly this frequency looks the same, so switch it off to tell them apart',
    RFI: 'a switching power supply, or a motor drive in the workshop'}


def _judge_spectrum(setup):
    """(findings, dominant signature, confidence, matched peaks)."""
    floor, matched = setup.broadband_floor_dbfs, _match(setup)
    confidence, power = _confidence(floor, matched)
    findings = []
    for name in TONAL:
        peaks = [peak for peak in matched if peak.signature == name]
        if peaks:
            top = max(peaks, key=lambda peak: peak.level_dbfs)
            findings.append(Finding(name, 'WARN', f'{len(peaks)} peak(s), the strongest at {top.freq_hz:g} Hz with '
                                    f'{top.level_dbfs:.1f} dBFS, {top.prominence_db:.1f} dB above the floor. This '
                                    f'points to {_CAUSES[name]}.'))
    if confidence[HISS]:
        findings.append(Finding(HISS, 'WARN', f'The broadband floor of {floor:.1f} dBFS is high. The amplifier gain is '
                                'probably too high, or the DAC is turned down too far digitally.'))
    strange = [peak for peak in matched if peak.signature == UNCLASSIFIED]
    if strange:
        top = max(strange, key=lambda peak: peak.level_dbfs)
        findings.append(Finding(UNCLASSIFIED, 'WARN', f'{len(strange)} peak(s) fit no known interference, the strongest '
                                f'at {top.freq_hz:g} Hz with {top.level_dbfs:.1f} dBFS. Check that the room was quiet.'))
        other = sum(MAINS_HZ) - setup.mains_hz
        if any(_near(peak.freq_hz, other) for peak in strange):
            findings.append(Finding('MAINS_FREQUENCY_MISMATCH', 'WARN', f'There is a peak at {other} Hz, but mains_hz is '
                                    f'{setup.mains_hz}. Check the mains frequency and diagnose again.'))
    if confidence[CLEAN]:
        findings.append(Finding(CLEAN, 'PASS', f'The floor of {floor:.1f} dBFS is quiet and no tone stands out.'))
    dominant = max(SIGNATURES, key=lambda name: (confidence[name], power.get(name, -math.inf)))
    if strange and not power and not confidence[HISS]:
        dominant = UNCLASSIFIED
    return findings, dominant, confidence, matched


# ---- wiring --------------------------------------------------------------------------------------
def _estimated_hum(interconnect, length, topology, parallel):
    """The estimated hum in dBFS that this wiring lets through."""
    loop = LOOP_MV[topology]
    if interconnect == 'unbalanced_rca':
        shield = SHIELD_OHM_PER_M * length
        loop *= shield / (shield + REST_OF_LOOP_OHM)
    return 20 * math.log10(math.hypot(loop, INDUCED_MV_PER_M * parallel) / FULL_SCALE_MV) - REJECTION_DB[interconnect]


def _hum_of(setup, **changes):
    values = {'interconnect': setup.interconnect, 'length': setup.cable_length_m, 'topology': setup.power_topology,
              'parallel': setup.parallel_ac_run_m, **changes}
    return _estimated_hum(**values)


def _judge_wiring(setup):
    hum, kind, length, findings = _hum_of(setup), setup.interconnect, setup.cable_length_m, []
    if hum > HUM_EXPECTED_DBFS:
        findings.append(Finding('GROUND_LOOP_HUM_EXPECTED', 'WARN', f'{kind} with {setup.power_topology} lets through '
                                f'an estimated {hum:.1f} dBFS of hum.'))
    if length > MAX_LENGTH_M.get(kind, math.inf):
        findings.append(Finding('CABLE_TOO_LONG', 'WARN', f'{length:g} m is long for {kind}; keep it to '
                                f'{MAX_LENGTH_M[kind]:g} m.'))
    if setup.parallel_ac_run_m > MAX_PARALLEL_M and kind != 'optical_toslink':
        findings.append(Finding('PARALLEL_AC_RUN', 'WARN', f'The cable runs along mains wiring or lights for '
                                f'{setup.parallel_ac_run_m:g} m. Keep them 30 cm apart and cross them at a right angle.'))
    return findings or [Finding('WIRING_OK', 'PASS', f'{kind} with {setup.power_topology} lets through only an '
                                                     f'estimated {hum:.1f} dBFS of hum.')]


# ---- remedies ------------------------------------------------------------------------------------
COST_TIERS = ('free', 'low', 'medium', 'high')
_COST_POINTS = {'free': 0.0, 'low': 3.0, 'medium': 8.0, 'high': 15.0}
USEFUL_DB = 30.0                            # more than this does not improve the rank
_SIGNAL_SIDE = 'Changes only the signal side. The protective earth of every device stays connected.'
# id: (cost, what to do, electrical safety, typical improvement in dB by signature). With known wiring, the estimate of
# the wiring replaces the value for a ground loop.
_FIXES = {
    'STAR_GROUND_ONE_STRIP': (
        'free', 'Plug the computer, the DAC, the amplifier and the subwoofer into one grounded power strip.',
        'All devices stay earthed through their three-wire cords. Check that the load is within the rating of the '
        'strip and of the circuit.', {LOOP: 20.0, USB: 10.0}),
    'BALANCED_INTERCONNECT': (
        'medium', 'Replace the RCA cable by a balanced TRS or XLR cable from a balanced output to a balanced input.',
        _SIGNAL_SIDE, {LOOP: 30.0, PSU: 15.0, USB: 12.0, RFI: 12.0}),
    'AUDIO_ISOLATION_TRANSFORMER': (
        'low', 'Put a 1:1 audio isolation transformer into the signal line, close to the receiving input.',
        _SIGNAL_SIDE, {LOOP: 30.0, USB: 20.0}),
    'USB_ISOLATOR': (
        'medium', 'Put a galvanic USB isolator that supports the speed of the DAC between the computer and the DAC.',
        _SIGNAL_SIDE, {LOOP: 20.0, USB: 30.0}),
    'OPTICAL_TOSLINK': (
        'medium', 'Feed the DAC over an optical TOSLINK cable, which conducts no current.', _SIGNAL_SIDE,
        {LOOP: 40.0, USB: 40.0}),
    'SHORTEN_CABLE': (
        'low', 'Use a shorter RCA cable of at most 2 m.', _SIGNAL_SIDE, {}),
    'REROUTE_SIGNAL_CABLES': (
        'free', 'Move the signal cables 30 cm away from mains cables and LED ballasts, and cross them at a right angle.',
        'Only signal cables are moved, and mains wiring stays as it is.', {PSU: 10.0, RFI: 8.0}),
    'REPLACE_LED_DRIVER_OR_DIMMER': (
        'medium', 'Switch the lights off to confirm the cause, then fit low-noise LED lights or a dimmer made for them.',
        'Fixed wiring is work for an electrician. The light fittings stay earthed.', {PSU: 20.0}),
    'SWITCH_OFF_NOISY_TOOLS': (
        'free', 'Switch off the compressor, the motor drives and the chargers while you listen, one at a time to find '
        'the cause.', 'Uses only the normal power switches.', {RFI: 20.0}),
    'FERRITE_CLAMPS': (
        'low', 'Clip ferrite clamps around the signal cables and the cable of the switching power supply.',
        'The clamps go around closed cables. No cable is opened.', {RFI: 8.0, USB: 4.0}),
    'VFD_EMI_FILTER': (
        'high', 'Have an electrician fit an EMI filter and a shielded motor cable to the motor drive.',
        'Work for an electrician. The motor and its drive stay bonded to the protective earth.', {RFI: 25.0}),
    'AMP_GAIN_TRIM': (
        'free', 'Turn the input gain of the amplifier down and the DAC up by the same amount, with the limiter in place.',
        'Changes only the signal level. Turn the amplifier down first and the DAC up after that.', {HISS: 12.0}),
    'INLINE_ATTENUATOR': (
        'low', 'Put a passive attenuator of 10 dB in front of an amplifier without a gain control.', _SIGNAL_SIDE,
        {HISS: 10.0}),
}
_RESTORE = ('Switch off and unplug this equipment. Before you use it again, put every device on an intact three-wire cord '
            'in a properly earthed outlet, and have an electrician check the outlet.')


def _wiring_gains(setup):
    """The estimated improvement of the hum in dB for each fix that changes the wiring; what is in place is left out."""
    now, rca = _hum_of(setup), setup.interconnect == 'unbalanced_rca'
    changes = {'STAR_GROUND_ONE_STRIP': {'topology': 'single_strip_star'}, 'REROUTE_SIGNAL_CABLES': {'parallel': 0.0}}
    if rca:
        changes |= {'BALANCED_INTERCONNECT': {'interconnect': 'balanced_trs_xlr'},
                    'AUDIO_ISOLATION_TRANSFORMER': {'interconnect': 'audio_isolation_transformer'},
                    'OPTICAL_TOSLINK': {'interconnect': 'optical_toslink', 'parallel': 0.0},
                    'SHORTEN_CABLE': {'length': min(2.0, setup.cable_length_m),
                                      'parallel': min(2.0, setup.parallel_ac_run_m)}}
    elif setup.interconnect == 'balanced_trs_xlr':
        changes['AUDIO_ISOLATION_TRANSFORMER'] = {'interconnect': 'audio_isolation_transformer'}
    return {name: now - _hum_of(setup, **change) for name, change in changes.items()}


def _in_place(setup):
    """The fixes that this wiring already has or that do not fit it."""
    if setup.interconnect is None:
        return set()
    done = {'unbalanced_rca': set(), 'balanced_trs_xlr': {'BALANCED_INTERCONNECT'},
            'usb_isolated': {'BALANCED_INTERCONNECT', 'USB_ISOLATOR', 'AUDIO_ISOLATION_TRANSFORMER'},
            'audio_isolation_transformer': {'BALANCED_INTERCONNECT', 'AUDIO_ISOLATION_TRANSFORMER'},
            'optical_toslink': {'BALANCED_INTERCONNECT', 'OPTICAL_TOSLINK', 'USB_ISOLATOR',
                                'AUDIO_ISOLATION_TRANSFORMER', 'REROUTE_SIGNAL_CABLES'}}[setup.interconnect]
    return done | ({'STAR_GROUND_ONE_STRIP'} if setup.power_topology == 'single_strip_star' else set())


def _targets(setup, confidence, matched, wiring_warns):
    """{signature: (confidence, the most dB that can be won)} of what there is to fix."""
    targets = {name: (confidence[name], max(peak.prominence_db for peak in matched if peak.signature == name))
               for name in TONAL if any(peak.signature == name for peak in matched)}
    if confidence.get(HISS):
        targets[HISS] = (confidence[HISS], setup.broadband_floor_dbfs - QUIET_DBFS)
    if wiring_warns and LOOP not in targets:
        # A measured spectrum counts more than the estimate: hum that it does not show is below the threshold.
        targets[LOOP] = (0.3, max(0.0, _hum_of(setup) - AUDIBLE_DBFS) if setup.broadband_floor_dbfs is None
                         else PROMINENT_DB)
    return targets


def _rank_fixes(setup, targets):
    wiring = _wiring_gains(setup) if setup.interconnect else {}
    skip, top, ranked = _in_place(setup), max((item[0] for item in targets.values()), default=1.0) or 1.0, []
    for order, (name, (cost, action, safety, typical)) in enumerate(_FIXES.items()):
        gains = {**typical, **({LOOP: wiring[name]} if name in wiring else {})}
        gains = {signature: min(gains[signature], targets[signature][1]) for signature in targets if signature in gains}
        gains = {signature: gain for signature, gain in gains.items() if gain >= 1.0}
        # Nothing that the screening would refuse from a user is recommended either.
        if name in skip or not gains or _hazards(action) or _hazards(safety):
            continue
        points = max(min(gain, USEFUL_DB) * targets[signature][0] / top for signature, gain in gains.items())
        ranked.append((_COST_POINTS[cost] - points, COST_TIERS.index(cost), order,
                       (name, action, tuple(gains), _tidy(max(gains.values()), 1), cost, True, safety)))
    fixes = [item[-1] for item in sorted(ranked)]
    if any(getattr(setup, name) for name in SAFETY_FLAGS):
        fixes.insert(0, ('RESTORE_PROTECTIVE_EARTH', _RESTORE, (EARTH_CODE,), 0.0, 'low', True,
                         'Comes before everything else, as it brings the protection against shock and fire back.'))
    return tuple(Fix(rank, *fix) for rank, fix in enumerate(fixes, 1))


# ---- the three questions -------------------------------------------------------------------------
def diagnose_noise_spectrum(preset=None, **values):
    """The NoiseReport of a spectrum. Needs ``broadband_floor_dbfs``; stated wiring is judged as well."""
    setup = _setup(preset, values)
    if setup.broadband_floor_dbfs is None:
        raise HumGroundLoopError('broadband_floor_dbfs: is needed to diagnose a spectrum')
    checks, safety = _judge_safety(setup)
    findings, dominant, confidence, matched = _judge_spectrum(setup)
    wiring = _judge_wiring(setup) if setup.interconnect else []
    return NoiseReport(preset, setup, (*safety, *findings, *wiring), checks, dominant, confidence, matched)


def evaluate_wiring(preset=None, **values):
    """The WiringReport. Needs ``interconnect``, ``cable_length_m`` and ``power_topology``; no spectrum is judged."""
    setup = _setup(preset, values)
    if setup.interconnect is None:
        raise HumGroundLoopError('interconnect: is needed to judge the wiring, with cable_length_m and power_topology')
    checks, safety = _judge_safety(setup)
    hum = _hum_of(setup)
    return WiringReport(preset, setup, (*safety, *_judge_wiring(setup)), checks, REJECTION_DB[setup.interconnect],
                        LOOP_MV[setup.power_topology], _tidy(hum, 1),
                        _tidy(_hum_of(setup, interconnect='unbalanced_rca') - hum, 1))


def plan_remediation(preset=None, **values):
    """The RemediationPlan for a spectrum, for wiring, or for both. Screens ``proposed_fixes`` as well."""
    setup = _setup(preset, values)
    if setup.broadband_floor_dbfs is None and setup.interconnect is None and not (
            setup.proposed_fixes or any(getattr(setup, name) for name in SAFETY_FLAGS)):
        raise HumGroundLoopError('broadband_floor_dbfs: a spectrum, the wiring or proposed_fixes are needed')
    checks, safety = _judge_safety(setup)
    findings, dominant, confidence, matched = [], None, {}, ()
    if setup.broadband_floor_dbfs is not None:
        findings, dominant, confidence, matched = _judge_spectrum(setup)
    wiring = _judge_wiring(setup) if setup.interconnect else []
    fixes = _rank_fixes(setup, _targets(setup, confidence, matched, _worst(item.severity for item in wiring) == 'WARN'))
    return RemediationPlan(preset, setup, (*safety, *findings, *wiring), checks, dominant, fixes, _screened(setup))


# ---- JSON input ----------------------------------------------------------------------------------
def _check_depth(text):
    """Refuse deep nesting before the parser, which recurses, sees it."""
    depth, quoted, escaped = 0, False, False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in '[{':
            depth += 1
            if depth > MAX_JSON_DEPTH:
                raise HumGroundLoopError(f'input: is nested deeper than {MAX_JSON_DEPTH} levels', 'too_large')
        elif char in ']}':
            depth -= 1


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):           # the last one would win and could hide an unsafe value
        raise HumGroundLoopError('input: has the same field twice')
    return result


def _json_float(text):
    return _finite(float(text), 'input')    # 1e999 is an infinity


def _json_constant(_):
    raise HumGroundLoopError('input: NaN and infinities are not allowed')


def parse_input(data):
    """The fields in a JSON object, given as bytes or text of at most 256 KiB and 32 levels."""
    if type(data) is str:
        data = data.encode('utf-8', 'surrogatepass')
    if type(data) is not bytes:
        raise HumGroundLoopError('input: must be bytes or a text')
    if len(data) > MAX_JSON_BYTES:
        raise HumGroundLoopError(f'input: is larger than {MAX_JSON_BYTES // 1024} KiB', 'too_large')
    try:
        text = data.decode('utf-8')
        _check_depth(text)
        value = json.loads(text, object_pairs_hook=_unique, parse_float=_json_float, parse_constant=_json_constant)
    except HumGroundLoopError:
        raise
    except ValueError:                      # also bad UTF-8 and an int with too many digits
        raise HumGroundLoopError('input: is not valid JSON in UTF-8') from None
    if type(value) is not dict:
        raise HumGroundLoopError('input: must be a JSON object')
    return value


def _read_input(path):
    try:
        if path == '-':
            if sys.stdin is None:
                raise HumGroundLoopError('input: there is no standard input')
            return parse_input(sys.stdin.buffer.read(MAX_JSON_BYTES + 1))
        with open(path, 'rb') as file:
            return parse_input(file.read(MAX_JSON_BYTES + 1))
    except HumGroundLoopError:
        raise
    except (OSError, ValueError):           # ValueError: a NUL in the path
        raise HumGroundLoopError('input: cannot read the file', 'unreadable') from None


# ---- command line --------------------------------------------------------------------------------
def _write(text, name):
    """Print to sys.stdout or sys.stderr. If the reader, like head, has left, that changes no verdict."""
    stream = getattr(sys, name)
    if stream is None:
        return
    try:
        print(text, file=stream, flush=True)
    except BrokenPipeError:
        try:
            target = stream.fileno()
        except (OSError, ValueError):       # not a real file
            return
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, target)
        os.close(sink)


def _emit(text):
    _write(text, 'stdout')


def _dump(value):
    return json.dumps(value, indent=2, allow_nan=False)


def _presets_text(presets):
    return '\n'.join(['Presets:', *(f"  {name:<36} {values['description']}" for name, values in presets.items())])


def _diagnosis_lines(report):
    inputs = report['inputs']
    lines = [f"  Mains {inputs['mains_hz']} Hz, broadband floor {inputs['broadband_floor_dbfs']:.1f} dBFS",
             f"  Dominant: {report['dominant_signature']}", 'Confidence:']
    lines += [f'  {name:<30} {score:.2f}' for name, score in report['confidence'].items()]
    if report['matched_peaks']:
        lines.append('Peaks:')
        lines += [f"  {item['freq_hz']:>9.1f} Hz {item['level_dbfs']:>7.1f} dBFS  +{item['prominence_db']:.1f} dB  "
                  f"{item['signature']}" for item in report['matched_peaks']]
    return lines


def _wiring_lines(report):
    inputs = report['inputs']
    return [f"  {inputs['interconnect']}, {inputs['cable_length_m']:g} m, {inputs['power_topology']}",
            f"  Rejection {report['estimated_cmrr_db']:.0f} dB, ground potential {report['ground_potential_mv']:g} mV",
            f"  Estimated hum {report['estimated_hum_dbfs']:.1f} dBFS, {report['noise_floor_reduction_db']:.1f} dB "
            'better than RCA in the same place']


def _plan_lines(report):
    lines = [f"  Dominant: {report['dominant_signature'] or 'no spectrum given'}", 'Fixes, the best first:']
    for fix in report['fixes']:
        lines += [f"  {fix['priority']}. {fix['id']} (about {fix['estimated_improvement_db']:.1f} dB, cost "
                  f"{fix['cost_tier']})", f"     {fix['action']}", f"     Safety: {fix['electrical_safety']}"]
    if not report['fixes']:
        lines.append('  none needed or known')
    if report['screened_fixes']:
        lines.append('Proposed fixes:')
        lines += [f"  [{item['status']}] {ascii(item['text'])}" for item in report['screened_fixes']]
    return lines


_COMMANDS = {     # name: (function, title, text, help)
    'diagnose': (diagnose_noise_spectrum, 'Noise diagnosis', _diagnosis_lines, 'name the interference in a spectrum'),
    'remediate': (plan_remediation, 'Remediation plan', _plan_lines, 'rank safe remedies'),
    'wiring': (evaluate_wiring, 'Wiring', _wiring_lines, 'estimate the hum that the wiring lets through')}


def _report_text(command, report):
    _, title, lines, _ = _COMMANDS[command]
    return '\n'.join([
        f"{title}: {report['verdict']}" + (f" ({report['preset']})" if report['preset'] else ''), *lines(report),
        'Safety checks:', *(f"  [{item['status']}] {item['name']}: {item['limit']}" for item in report['safety_checks']),
        'Findings:', *(f"  [{item['severity']}] {item['code']}: {item['message']}" for item in report['findings']),
        report['safety_note']])


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _write(f"error: {' '.join(message.split())}", 'stderr')
        raise SystemExit(2)

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


def _peak_option(text):
    try:
        freq, level = text.split(':')
        return {'freq_hz': float(freq), 'level_dbfs': float(level)}
    except ValueError:
        raise argparse.ArgumentTypeError('must be FREQ_HZ:LEVEL_DBFS, like 60:-58') from None


_NUMBER_OPTIONS = {
    'mains_hz': '50 or 60 (default 60)', 'broadband_floor_dbfs': 'broadband noise floor',
    'cable_length_m': 'length of the signal cable, 0.1 to 100',
    'parallel_ac_run_m': 'how far it runs along mains cables or lights (default 0)',
    'limiter_dbfs': 'limiter ceiling, safe from -12.0 to -0.1 (default -1)',
    'sweep_dbfs': 'level of measurement sweeps, safe up to -12.0 (default -20)',
    'identify_dbfs': 'level of speaker identification, safe up to -20.0 (default -30)',
    'play_minutes': 'length of the session, safe up to 240 (default)'}
_LIST_OPTIONS = {
    '--peak': ('peaks', _peak_option, 'HZ:DBFS', 'a peak of the spectrum'),
    '--eq-gain-db': ('eq_gains_db', float, 'N', 'gain of an EQ band, safe up to 0'),
    '--delay-ms': ('delays_ms', float, 'N', 'a delay, safe from 0 to 20'),
    '--proposed-fix': ('proposed_fixes', str, 'TEXT', 'a fix to screen for electrical hazards')}


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.hum_ground_loop_engine', allow_abbrev=False,
        description='Diagnose hum, buzz, whine and hiss, and rank safe remedies. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail (with --all: any fail), 2 invalid values or wrong arguments.')
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND')
    for name, (_, _, _, text) in _COMMANDS.items():
        command = commands.add_parser(name, help=text, description=text, allow_abbrev=False)
        source = command.add_mutually_exclusive_group()
        source.add_argument('--preset', metavar='NAME', help=f"{', '.join(PRESETS)}; options replace its values")
        source.add_argument('--all', action='store_true', help='every preset; options replace their values')
        source.add_argument('--input', metavar='PATH', help='a JSON object with the fields, - for standard input')
        for field, text in _NUMBER_OPTIONS.items():
            command.add_argument('--' + field.replace('_', '-'), type=float, metavar='N', help=text)
        command.add_argument('--interconnect', metavar='NAME', help=', '.join(INTERCONNECTS))
        command.add_argument('--power-topology', metavar='NAME', help=', '.join(TOPOLOGIES))
        for option, (field, kind, metavar, text) in _LIST_OPTIONS.items():
            command.add_argument(option, dest=field, type=kind, action='append', metavar=metavar,
                                 help=f'{text}; can be repeated')
        for field, text in SAFETY_FLAGS.items():
            command.add_argument('--' + field.replace('_', '-'), action='store_true', default=None,
                                 help=f'state that there is {text}, which always fails')
        command.add_argument('--json', action='store_true', help='print JSON')
    presets = commands.add_parser('presets', help='list the presets', description='list the presets', allow_abbrev=False)
    which = presets.add_mutually_exclusive_group()
    which.add_argument('--preset', metavar='NAME', help='only this one')
    which.add_argument('--all', action='store_true', help='all of them (default)')
    presets.add_argument('--json', action='store_true', help='print JSON')
    return parser


def _run_all(command, values, as_json):
    reports = [_COMMANDS[command][0](name, **values).to_dict() for name in PRESETS]
    verdict = _worst(item['verdict'] for item in reports)
    if as_json:
        _emit(_dump({'schema_version': SCHEMA_VERSION, 'kind': f'{KIND}_set', 'applied': False,
                     'live_sound_changed': False, 'ok': verdict != 'FAIL', 'verdict': verdict, 'reports': reports}))
    else:
        _emit('\n\n'.join([*(_report_text(command, item) for item in reports),
                           '\n'.join(['Summary:', *(f"  {item['verdict']}  {item['preset']}" for item in reports)])]))
    return 1 if verdict == 'FAIL' else 0


def _run(options):
    command, as_json, preset, every = (options.pop(name) for name in ('command', 'json', 'preset', 'all'))
    if command == 'presets':
        chosen = list_presets()
        if preset is not None:
            chosen = {preset: chosen[_choice(preset, 'preset', PRESETS)]}
        _emit(_dump(chosen) if as_json else _presets_text(chosen))
        return 0
    path = options.pop('input')
    values = {name: value for name, value in options.items() if value is not None}
    if every:
        return _run_all(command, values, as_json)
    if path is not None:
        values = {**_read_input(path), **values}
        if 'preset' in values:              # would otherwise reach the parameter of that name
            raise HumGroundLoopError('preset: is not a known field; use --preset')
    report = _COMMANDS[command][0](preset, **values).to_dict()
    _emit(_dump(report) if as_json else _report_text(command, report))
    return 0 if report['ok'] else 1


def main(argv=None):
    """Answer one command and print the report. 0 is pass or warn, 1 fail, 2 invalid values."""
    options = vars(_parser().parse_args(argv))
    as_json = options['json']
    try:
        return _run(options)
    except HumGroundLoopError as error:
        if as_json:
            _emit(_dump(error_payload(error)))
        _write(f'error: {error.message}', 'stderr')
        return 2


if __name__ == '__main__':
    sys.exit(main())
