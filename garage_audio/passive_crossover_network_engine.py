"""Two-way passive crossover network, Zobel, L-pad and thermal engine for garage speakers (stdlib only).

``design(profile)`` gives parts and judgement, ``analyze(profile)`` adds the frequency response, ``zobel(profile)`` and
``lpad(profile)`` look at one part of the network, and ``compare(before, after)`` at two networks. All take a plain dict,
as ``--input`` does, and return plain JSON data. An invalid value raises ``CrossoverEngineError``.

Network. With w = 2 pi fc and the design resistance R (the nominal impedance), a low-pass is a ladder of series L and
shunt C, a high-pass one of series C and shunt L. Low-pass parts are L = a R / w and C = b / (w R):

* 1st-order Butterworth: L 1. 2nd-order Butterworth: L 1.4142, C 0.7071. 2nd-order Linkwitz-Riley: L 2, C 0.5, which is
  L = R / (pi fc), C = 1 / (4 pi fc R). 3rd-order Butterworth: L1 1.5, C2 1.3333, L3 0.5.
* 2nd-order Bessel: L 1.3617, C 0.4539. The Bessel polynomial 3 / (s^2 + 3 s + 3) is 3 dB down at
  k = sqrt(3 (sqrt(5) - 1) / 2) = 1.3617. Scaling it to 1 gives 1 / (1 + k s + k^2 s^2 / 3), so L = k and C = k / 3.
* The high-pass is the mirror image, s -> 1 / s: every L becomes a C of 1 / a, every C an L of 1 / b. For 2nd-order
  Butterworth and Linkwitz-Riley these are the same numbers as in the low-pass. For Bessel they are NOT: the high-pass
  needs C 0.7344 and L 2.2032; with the low-pass numbers it would be 7.2 dB down at fc, not 3 dB.
* Butterworth and Bessel are 3 dB down at fc, Linkwitz-Riley 6 dB.
* Every 2nd-order network here needs an inverted tweeter. In Butterworth and Linkwitz-Riley both branches are 180 degrees
  apart, so equal polarity leaves a null at fc; in Bessel they are 149 degrees apart. 1st and 3rd order are 90 or 270
  degrees apart and stay in normal polarity.

Model. A driver is Re + j 2 pi f Le, or its nominal resistance if Re is not given. Motional impedance (the resonance
peaks), box, baffle and driver response are not modelled. An inductor has its DC resistance in series; capacitors are
ideal. The default DCR is typical of 18 AWG wire: 0.42 ohm * mH^0.6 air-core, 0.15 ohm * mH^0.5 iron-core. Below 0.5 mH
an inductor is always air-core. The electrical sum adds the voltages at both drivers. The acoustic sum takes
the tweeter to be more sensitive than the woofer by just the L-pad attenuation. ``values`` selects the exact, E12 or
commercial L and C for the simulation; Zobel and L-pad parts are always simulated as calculated. The impedance minimum is
searched from 20 Hz to 20 kHz.

Zobel: Rz = 1.25 Re, Cz = Le / Rz^2. L-pad: Rs = Z (1 - 10^(-dB/20)), Rp = Z / (10^(dB/20) - 1).

Power. The amplifier voltage is sqrt(amplifier power * nominal impedance). The worst case is a steady tone of that
voltage at the worst frequency. A resistor needs a rating of 2.5 times its dissipation: at the continuous power if given,
otherwise at full amplifier power. A rating below 2.5 times is WARN, below the dissipation itself FAIL. A rating that is
enough for the continuous power but less than the worst-case dissipation is WARN.

Judgement; the overall verdict is the worst check:

* Amplifier load: below 3.2 ohm (amplifier for 4 ohm) or 6.0 ohm (only for 8 ohm) WARN; below half the rated load, 2.0 or
  4.0 ohm, FAIL.
* Woofer roll-off more than 3 dB above the ideal filter at fc, 2 fc, 4 fc or 10 fc: WARN.
* DCR insertion loss above 1 dB: WARN. Chosen parts more than 10 % from the exact values: WARN.
* Rounded high-pass parts that move the corner below a tweeter limit: WARN. The corner is estimated as fc times the
  geometric mean of exact / chosen over the parts.
* Capacitor rating below its peak voltage FAIL, below 1.5 times WARN. Polarized electrolytic capacitor: FAIL, as a
  crossover carries AC. Electrolytic capacitor of 15 years or more: WARN.

Hard safety limits, all inclusive: crossover (the tweeter high-pass) 800 Hz or more and at least 2 Fs of the tweeter, EQ
gain 0 dB or less, shelf Q 0.7071 or less (a steeper cut-only shelf boosts next to its corner), limiter -12.0 to -0.1
dBFS, sweep -12.0 dBFS or less, direct identify -20.0 dBFS or less, sub delay 0 to 20 ms, playback 240 min or less. A
profile outside any of them is FAIL and gets no part values at all, in every command. The high-pass limit judges the
design frequency; the shift by rounded parts is the WARN above. ``lowpass_values`` and ``highpass_values`` are bare
formulas without these limits.

Scope: ``zobel`` and ``lpad`` judge only their own parts and the safety limits. With a crossover frequency they also
give the ``design`` verdict of the whole network as ``network_verdict``, so that a good part cannot hide a bad network.

Read-only: nothing here opens an audio device, writes a file or applies a setting. Only the ``--input`` file is read.

Command line exit codes: 0 PASS or WARN, 1 FAIL, 2 invalid input. ``--all`` uses the worst verdict, ``compare`` the one of
the second network. A closed stdout or stderr changes no exit code.
"""
import argparse
import copy
import json
import math
import os
import sys

SCHEMA_VERSION = 1
PASS, WARN, FAIL, SKIPPED = 'PASS', 'WARN', 'FAIL', 'SKIPPED'
_RANK = {SKIPPED: 0, PASS: 0, WARN: 1, FAIL: 2}

# ---- hard safety limits --------------------------------------------------------------------------
MIN_TWEETER_HPF_HZ, MIN_FS_RATIO = 800.0, 2.0
MAX_EQ_GAIN_DB, MAX_SHELF_Q = 0.0, 0.7071
LIMITER_MIN_DBFS, LIMITER_MAX_DBFS = -12.0, -0.1
MAX_SWEEP_DBFS, MAX_IDENTIFY_DBFS = -12.0, -20.0
MAX_SUB_DELAY_MS, MAX_PLAYBACK_MIN = 20.0, 240.0

# ---- judgement -----------------------------------------------------------------------------------
LOAD_WARN_OHM = {4: 3.2, 8: 6.0}            # by the lowest load the amplifier is made for
LOAD_FAIL_OHM = {4: 2.0, 8: 4.0}
DERATING = 2.5
ROLLOFF_WARN_DB, INSERTION_WARN_DB, PART_WARN_PCT = 3.0, 1.0, 10.0
CAP_VOLTAGE_MARGIN, CAP_AGE_WARN_YEARS = 1.5, 15.0

IMPEDANCES, ORDERS, AMP_LOADS = (4, 6, 8, 16), (1, 2, 3), (4, 8)
VALUE_SETS, CORES = ('exact', 'e12', 'commercial'), ('air', 'iron')
CAP_TYPES = ('film', 'np_electrolytic', 'polarized_electrolytic')
EQ_TYPES = ('Peaking', 'Lowshelf', 'Highshelf')

_K = math.sqrt(3.0 * (math.sqrt(5.0) - 1.0) / 2.0)      # the -3 dB frequency of the 2nd-order Bessel polynomial
# Normalized low-pass ladder from the source to the load: series L, shunt C, series L.
PROTOTYPES = {
    (1, 'butterworth'): (1.0,),
    (2, 'linkwitz-riley'): (2.0, 0.5),
    (2, 'butterworth'): (math.sqrt(2.0), math.sqrt(0.5)),
    (2, 'bessel'): (_K, _K / 3.0),
    (3, 'butterworth'): (1.5, 4.0 / 3.0, 0.5)}
DEFAULT_ALIGNMENT = {1: 'butterworth', 2: 'linkwitz-riley', 3: 'butterworth'}
ALIGNMENTS = ('butterworth', 'linkwitz-riley', 'bessel')

E12 = (1.0, 1.2, 1.5, 1.8, 2.2, 2.7, 3.3, 3.9, 4.7, 5.6, 6.8, 8.2)
FILM_CAPS_UF = (
    0.1, 0.15, 0.22, 0.33, 0.47, 0.56, 0.68, 0.82, 1.0, 1.2, 1.5, 1.8, 2.0, 2.2, 2.5, 2.7, 3.0, 3.3, 3.6, 3.9, 4.0, 4.3,
    4.7, 5.1, 5.6, 6.2, 6.8, 7.5, 8.0, 8.2, 9.1, 10.0, 12.0, 13.0, 15.0, 16.0, 18.0, 20.0, 22.0, 24.0, 25.0, 27.0, 30.0,
    33.0, 36.0, 39.0, 40.0, 43.0, 47.0, 50.0, 51.0, 56.0, 62.0, 68.0, 75.0, 80.0, 82.0, 91.0, 100.0)
AIR_CORES_MH = (
    0.05, 0.07, 0.1, 0.12, 0.15, 0.18, 0.2, 0.22, 0.25, 0.27, 0.3, 0.33, 0.35, 0.39, 0.4, 0.45, 0.47, 0.5, 0.56, 0.6,
    0.68, 0.7, 0.75, 0.8, 0.82, 0.9, 1.0, 1.1, 1.2, 1.3, 1.5, 1.6, 1.8, 2.0, 2.2, 2.5, 2.7, 3.0, 3.3, 3.5, 3.9, 4.0, 4.7,
    5.0, 5.6, 6.0, 6.8, 8.2, 10.0)
IRON_CORES_MH = (
    0.5, 0.68, 0.8, 1.0, 1.2, 1.5, 1.8, 2.0, 2.2, 2.5, 2.7, 3.0, 3.3, 3.5, 3.9, 4.0, 4.7, 5.0, 5.6, 6.0, 6.8, 7.0, 8.0,
    8.2, 9.0, 10.0, 12.0, 15.0, 18.0, 20.0, 22.0, 25.0, 30.0)
DEFAULT_DCR = {'air': (0.42, 0.6), 'iron': (0.15, 0.5)}     # ohm at 1 mH, exponent of the inductance in mH
RESISTOR_RATINGS_W = (5.0, 10.0, 15.0, 20.0, 25.0, 50.0, 100.0, 200.0, 300.0, 500.0, 1000.0)

LOW_HZ, HIGH_HZ, SEARCH_POINTS, DEFAULT_POINTS = 20.0, 20000.0, 481, 61
ROLLOFF_MULTIPLES = (1, 2, 4, 10)
MAX_INPUT_BYTES, MAX_INPUT_DEPTH, MAX_LABEL, MAX_EQ = 1024 * 1024, 32, 80, 16

# What a number may be at all, both ends allowed. Outside is invalid input (exit 2), not a judgement.
LIMITS = {
    'crossover_hz': (20.0, 20000.0, 'Hz'), 'tweeter_fs_hz': (20.0, 20000.0, 'Hz'),
    'woofer_re_ohm': (0.5, 100.0, 'ohm'), 'tweeter_re_ohm': (0.5, 100.0, 'ohm'),
    'woofer_le_mh': (0.0, 20.0, 'mH'), 'tweeter_le_mh': (0.0, 20.0, 'mH'),
    'inductor_dcr_ohm': (0.0, 20.0, 'ohm'), 'lpad_db': (0.0, 40.0, 'dB'),
    'amp_power_w': (0.1, 5000.0, 'W'), 'continuous_power_w': (0.01, 5000.0, 'W'),
    'lpad_series_rating_w': (0.1, 5000.0, 'W'), 'lpad_parallel_rating_w': (0.1, 5000.0, 'W'),
    'zobel_rating_w': (0.1, 5000.0, 'W'), 'cap_voltage_v': (1.0, 5000.0, 'V'), 'cap_age_years': (0.0, 100.0, 'years'),
    # Judged by the safety limits above, so these ranges only refuse nonsense.
    'limiter_dbfs': (-200.0, 200.0, 'dBFS'), 'sweep_dbfs': (-200.0, 200.0, 'dBFS'),
    'identify_dbfs': (-200.0, 200.0, 'dBFS'), 'sub_delay_ms': (-10000.0, 10000.0, 'ms'),
    'play_min': (0.0, 100000.0, 'min')}
_HELPER_LIMITS = {'impedance_ohm': (0.1, 1000.0, 'ohm'), 'freq_hz': (1.0, 100000.0, 'Hz'), 'gain_db': (-60.0, 60.0, 'dB'),
                  'q': (0.05, 50.0, ''), 'inductance_mh': (1e-6, 1e4, 'mH'), 'dcr_ohm': (0.0, 100.0, 'ohm'),
                  'value': (1e-9, 1e9, ''), 'zobel_le_mh': (1e-6, 20.0, 'mH')}
_CHOICES = {'impedance_ohm': IMPEDANCES, 'tweeter_impedance_ohm': IMPEDANCES, 'amp_min_load_ohm': AMP_LOADS,
            'alignment': ALIGNMENTS, 'values': VALUE_SETS, 'inductor_core': CORES, 'cap_type': CAP_TYPES}
SAFETY_NOTE = ('Read-only: calculated for ideal drivers without resonance, box or baffle. Measure the finished network, '
               'its impedance too, before playing loud.')

_DSP = {'limiter_dbfs': -1.0, 'sweep_dbfs': -18.0, 'identify_dbfs': -26.0, 'play_min': 180.0}
PRESETS = {
    'two-way-bookshelf-lr2-2500hz': {
        'label': 'Bookshelf speaker, 6.5 inch woofer and dome tweeter', 'order': 2, 'alignment': 'linkwitz-riley',
        'crossover_hz': 2500.0, 'impedance_ohm': 8, 'woofer_re_ohm': 6.4, 'woofer_le_mh': 0.5, 'tweeter_re_ohm': 6.4,
        'tweeter_le_mh': 0.03, 'tweeter_fs_hz': 900.0, 'zobel': True, 'lpad_db': 3.0, 'values': 'commercial',
        'amp_power_w': 50.0, 'continuous_power_w': 10.0, 'lpad_series_rating_w': 20.0, 'lpad_parallel_rating_w': 20.0,
        'zobel_rating_w': 20.0, 'cap_type': 'film', 'cap_voltage_v': 250.0, 'cap_age_years': 0.0, **_DSP},
    'econowave-horn-lpad-1600hz': {
        'label': 'Waveguide with compression driver over a 12 inch woofer', 'order': 3, 'alignment': 'butterworth',
        'crossover_hz': 1600.0, 'impedance_ohm': 8, 'woofer_re_ohm': 6.2, 'woofer_le_mh': 0.7, 'tweeter_re_ohm': 6.6,
        'tweeter_le_mh': 0.05, 'tweeter_fs_hz': 650.0, 'zobel': True, 'lpad_db': 10.0, 'values': 'commercial',
        'amp_power_w': 100.0, 'continuous_power_w': 12.5, 'lpad_series_rating_w': 100.0, 'lpad_parallel_rating_w': 50.0,
        'zobel_rating_w': 100.0, 'cap_type': 'film', 'cap_voltage_v': 250.0, 'cap_age_years': 0.0, **_DSP},
    'vintage-garage-recap-audit': {
        'label': 'Vintage two-way with its first electrolytic capacitors', 'order': 1, 'alignment': 'butterworth',
        'crossover_hz': 3000.0, 'impedance_ohm': 8, 'woofer_re_ohm': 6.8, 'woofer_le_mh': 0.4, 'tweeter_re_ohm': 6.8,
        'tweeter_le_mh': 0.03, 'tweeter_fs_hz': 1200.0, 'zobel': True, 'lpad_db': 2.0, 'values': 'e12',
        'amp_power_w': 30.0, 'continuous_power_w': 5.0, 'lpad_series_rating_w': 10.0, 'lpad_parallel_rating_w': 10.0,
        'zobel_rating_w': 25.0, 'cap_type': 'np_electrolytic', 'cap_voltage_v': 50.0, 'cap_age_years': 42.0, **_DSP},
    'high-power-pa-shop-monitor': {
        'label': 'PA monitor for the shop, 15 inch woofer and horn', 'order': 3, 'alignment': 'butterworth',
        'crossover_hz': 1800.0, 'impedance_ohm': 8, 'woofer_re_ohm': 6.0, 'woofer_le_mh': 0.8, 'tweeter_re_ohm': 6.5,
        'tweeter_le_mh': 0.06, 'tweeter_fs_hz': 700.0, 'zobel': True, 'lpad_db': 8.0, 'values': 'commercial',
        'inductor_core': 'iron', 'amp_power_w': 300.0, 'continuous_power_w': 50.0, 'lpad_series_rating_w': 300.0,
        'lpad_parallel_rating_w': 100.0, 'zobel_rating_w': 300.0, 'cap_type': 'film', 'cap_voltage_v': 400.0,
        'cap_age_years': 0.0, **_DSP},
    '4ohm-impedance-dip-warning': {
        'label': '4 ohm car speakers as garage speakers', 'order': 2, 'alignment': 'butterworth', 'crossover_hz': 3000.0,
        'impedance_ohm': 4, 'woofer_re_ohm': 2.9, 'woofer_le_mh': 0.2, 'tweeter_re_ohm': 3.2, 'tweeter_le_mh': 0.02,
        'tweeter_fs_hz': 1300.0, 'zobel': True, 'lpad_db': 0.0, 'amp_min_load_ohm': 4, 'amp_power_w': 50.0,
        'cap_type': 'film', 'cap_voltage_v': 100.0, **_DSP},
    'uncompensated-high-le-woofer': {
        'label': 'High-inductance woofer without a Zobel network', 'order': 1, 'alignment': 'butterworth',
        'crossover_hz': 2000.0, 'impedance_ohm': 8, 'woofer_re_ohm': 6.0, 'woofer_le_mh': 2.0, 'tweeter_re_ohm': 6.4,
        'tweeter_le_mh': 0.03, 'tweeter_fs_hz': 800.0, 'zobel': False, 'lpad_db': 0.0, 'amp_power_w': 60.0,
        'cap_type': 'film', 'cap_voltage_v': 250.0, **_DSP},
    'undersized-lpad-thermal-fail': {
        'label': 'Counterexample: 5 W L-pad resistors behind a 150 W amplifier', 'order': 2,
        'alignment': 'linkwitz-riley', 'crossover_hz': 2200.0, 'impedance_ohm': 8, 'woofer_re_ohm': 6.4,
        'woofer_le_mh': 0.5, 'tweeter_re_ohm': 6.4, 'tweeter_le_mh': 0.03, 'tweeter_fs_hz': 850.0, 'zobel': True,
        'lpad_db': 6.0, 'amp_power_w': 150.0, 'lpad_series_rating_w': 5.0, 'lpad_parallel_rating_w': 5.0,
        'zobel_rating_w': 10.0, 'cap_type': 'film', 'cap_voltage_v': 250.0, **_DSP},
    'unsafe-low-tweeter-hpf-fail': {
        'label': 'Counterexample: dome tweeter crossed over at 500 Hz', 'order': 1, 'alignment': 'butterworth',
        'crossover_hz': 500.0, 'impedance_ohm': 8, 'woofer_re_ohm': 6.4, 'woofer_le_mh': 0.5, 'tweeter_re_ohm': 6.4,
        'tweeter_le_mh': 0.03, 'tweeter_fs_hz': 950.0, 'zobel': True, 'lpad_db': 3.0, 'amp_power_w': 50.0, **_DSP},
    'bessel-studio-nearfield-3000hz': {
        'label': 'Small nearfield monitor for the workbench', 'order': 2, 'alignment': 'bessel', 'crossover_hz': 3000.0,
        'impedance_ohm': 8, 'woofer_re_ohm': 6.6, 'woofer_le_mh': 0.3, 'tweeter_re_ohm': 6.6, 'tweeter_le_mh': 0.02,
        'tweeter_fs_hz': 1000.0, 'zobel': True, 'lpad_db': 1.5, 'values': 'commercial', 'amp_power_w': 30.0,
        'continuous_power_w': 10.0, 'cap_type': 'film', 'cap_voltage_v': 250.0,
        'eq': [{'type': 'Highshelf', 'freq_hz': 8000.0, 'gain_db': -1.5, 'q': 0.7}], **_DSP}}


class CrossoverEngineError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message, self.code = message, code


# ---- validation ----------------------------------------------------------------------------------
def check_number(name, value, label=None):
    """The value as a finite float in its range. Bools, texts, NaN and infinities are refused."""
    low, high, unit = LIMITS.get(name) or _HELPER_LIMITS[name]
    if type(value) not in (int, float) or not low <= value <= high:     # NaN fails every comparison
        raise CrossoverEngineError(f'{label or name}: must be a finite number from {low:g} to {high:g} {unit}'.rstrip())
    return float(value) + 0.0               # no -0.0


def _amount(name, value):
    """A finite number of 0 or more. A NaN would pass every comparison of a judgement."""
    if type(value) not in (int, float) or not 0 <= value <= sys.float_info.max:
        raise CrossoverEngineError(f'{name}: must be a finite number of 0 or more')
    return float(value)


def _choice(name, value):
    allowed = _CHOICES[name]
    numeric = type(allowed[0]) is int
    if type(value) not in ((int, float) if numeric else (str,)) or value not in allowed:
        raise CrossoverEngineError(f"{name}: must be one of {', '.join(map(str, allowed))}")
    return int(value) if numeric else value


def _fields(value, label, allowed):
    if type(value) is not dict:
        raise CrossoverEngineError(f'{label}: must be an object', 'invalid_input')
    for key in value:
        if type(key) is not str or key not in allowed:
            raise CrossoverEngineError(f'{label}: unknown field {ascii(key)[:60]}', 'unknown_field')
    return {key: item for key, item in value.items() if item is not None}


def _topology(order, alignment=None):
    if type(order) is not int or order not in ORDERS:
        raise CrossoverEngineError('order: must be 1, 2 or 3', 'unsupported_topology')
    alignment = DEFAULT_ALIGNMENT[order] if alignment is None else _choice('alignment', alignment)
    if (order, alignment) not in PROTOTYPES:
        raise CrossoverEngineError(f'alignment: {alignment} is not supported for order {order}', 'unsupported_topology')
    return order, alignment


def _eq(value, index):
    path = f'eq[{index}]'
    value = _fields(value, path, ('type', 'freq_hz', 'gain_db', 'q'))
    for name in ('type', 'freq_hz', 'gain_db'):
        if name not in value:
            raise CrossoverEngineError(f'{path}.{name}: is required', 'missing_field')
    if type(value['type']) is not str or value['type'] not in EQ_TYPES:
        raise CrossoverEngineError(f"{path}.type: must be one of {', '.join(EQ_TYPES)}")
    return {'type': value['type'], **{name: check_number(name, value.get(name, 0.7), f'{path}.{name}')
                                      for name in ('freq_hz', 'gain_db', 'q')}}


_PROFILE_FIELDS = ('label', 'order', 'zobel', 'points', 'eq', *_CHOICES, *LIMITS)
_DEFAULTS = {'impedance_ohm': 8, 'amp_min_load_ohm': 4, 'values': 'exact', 'inductor_core': 'air', 'cap_type': 'film'}


def validate_profile(profile, required=()):
    """The profile with every value checked and every default filled in. Safety limits are judged, not checked, here."""
    value = _fields(profile, 'profile', _PROFILE_FIELDS)
    label = value.get('label', 'custom network')
    if type(label) is not str or not 1 <= len(label) <= MAX_LABEL or not label.isprintable():
        raise CrossoverEngineError(f'label: must be 1 to {MAX_LABEL} printable characters')
    order, alignment = _topology(value.get('order', 2), value.get('alignment'))
    result = {'label': label, 'order': order, 'alignment': alignment}
    for name in _CHOICES:
        if name != 'alignment':
            default = result['impedance_ohm'] if name == 'tweeter_impedance_ohm' else _DEFAULTS.get(name)
            result[name] = _choice(name, value.get(name, default))
    for name in LIMITS:
        result[name] = check_number(name, value[name]) if name in value else None
    result['lpad_db'] = result['lpad_db'] or 0.0
    result['zobel'] = value.get('zobel', False)
    if type(result['zobel']) is not bool:
        raise CrossoverEngineError('zobel: must be true or false')
    result['points'] = value.get('points', DEFAULT_POINTS)
    if type(result['points']) is not int or not 2 <= result['points'] <= 1000:
        raise CrossoverEngineError('points: must be a whole number from 2 to 1000')
    eq = value.get('eq', [])
    if type(eq) not in (list, tuple) or len(eq) > MAX_EQ:
        raise CrossoverEngineError(f'eq: must be a list of up to {MAX_EQ} filters')
    result['eq'] = [_eq(item, index) for index, item in enumerate(eq)]

    def need(name, reason):
        if result[name] is None:
            raise CrossoverEngineError(f'{name}: is required {reason}'.rstrip(), 'missing_field')

    for name in required:
        need(name, '')
    for driver in ('woofer', 'tweeter'):
        if result[f'{driver}_le_mh'] is not None:
            need(f'{driver}_re_ohm', f'with {driver}_le_mh')
    if result['zobel']:
        need('woofer_re_ohm', 'for a Zobel network')
        need('woofer_le_mh', 'for a Zobel network')
        check_number('zobel_le_mh', result['woofer_le_mh'], 'woofer_le_mh')
    for name in ('continuous_power_w', 'lpad_series_rating_w', 'lpad_parallel_rating_w', 'zobel_rating_w',
                 'cap_voltage_v'):
        if result[name] is not None:
            need('amp_power_w', f'with {name}')
    if (result['continuous_power_w'] or 0.0) > (result['amp_power_w'] or 0.0):
        raise CrossoverEngineError('continuous_power_w: must not be above amp_power_w')
    return result


# ---- judgement helpers ---------------------------------------------------------------------------
def worst(statuses):
    """The worst of some statuses; PASS if there is none."""
    return max((PASS, *(PASS if item == SKIPPED else item for item in statuses)), key=_RANK.__getitem__)


def _check(status, value, limit, message):
    return {'status': status, 'value': value, 'limit': limit, 'message': message}


def _range_check(value, low, high, unit, what):
    good = (low is None or value >= low) and (high is None or value <= high)
    limit = f'{low:g} to {high:g} {unit}' if None not in (low, high) else (
        f'{high:g} {unit} or less' if low is None else f'{low:g} {unit} or more')
    return _check(PASS if good else FAIL, value, limit, f"{what} {value:.10g} {unit} is {'inside' if good else 'OUTSIDE'} "
                                                        f'the safety limit')


def safety_checks(profile):
    """The hard limits for every value that a validated profile has."""
    checks = {}
    rules = (('tweeter_hpf', 'crossover_hz', MIN_TWEETER_HPF_HZ, None, 'Hz', 'tweeter high-pass'),
             ('limiter', 'limiter_dbfs', LIMITER_MIN_DBFS, LIMITER_MAX_DBFS, 'dBFS', 'limiter'),
             ('sweep', 'sweep_dbfs', None, MAX_SWEEP_DBFS, 'dBFS', 'measurement sweep'),
             ('identify', 'identify_dbfs', None, MAX_IDENTIFY_DBFS, 'dBFS', 'direct identify'),
             ('sub_delay', 'sub_delay_ms', 0.0, MAX_SUB_DELAY_MS, 'ms', 'sub delay'),
             ('playback', 'play_min', 0.0, MAX_PLAYBACK_MIN, 'min', 'playback'))
    for name, field, low, high, unit, what in rules:
        if profile[field] is not None:
            checks[name] = _range_check(profile[field], low, high, unit, what)
    if profile['crossover_hz'] is not None and profile['tweeter_fs_hz'] is not None:
        checks['tweeter_fs'] = _range_check(profile['crossover_hz'], MIN_FS_RATIO * profile['tweeter_fs_hz'], None, 'Hz',
                                            'against twice the tweeter resonance, the high-pass')
    for index, item in enumerate(profile['eq']):
        checks[f'eq_{index}'] = _range_check(item['gain_db'], None, MAX_EQ_GAIN_DB, 'dB', 'EQ gain')
        if item['type'] != 'Peaking':
            checks[f'eq_{index}_q'] = _range_check(item['q'], None, MAX_SHELF_Q, 'Q', 'shelf')
    return checks


def judge_load(min_ohm, amp_min_load_ohm=4):
    """PASS, WARN or FAIL for the lowest impedance at an amplifier for 4 ohm or only for 8 ohm."""
    amp = _choice('amp_min_load_ohm', amp_min_load_ohm)
    ohm = _amount('min_ohm', min_ohm) * (1.0 + 1e-9)            # rounding must not turn a constant 6 ohm into a dip
    return FAIL if ohm < LOAD_FAIL_OHM[amp] else WARN if ohm < LOAD_WARN_OHM[amp] else PASS


def judge_rating(rating_w, basis_w, worst_w):
    """The status of a resistor rating; ``basis_w`` is the dissipation that the 2.5 times derating applies to."""
    rating_w, basis_w, worst_w = (_amount(name, value) for name, value in (
        ('rating_w', rating_w), ('basis_w', basis_w), ('worst_w', worst_w)))
    near = 1.0 + 1e-9                       # rounding must not refuse a rating of exactly 2.5 times
    if rating_w * near < basis_w:
        return FAIL
    return WARN if rating_w * near < max(DERATING * basis_w, worst_w) else PASS


# ---- part values ---------------------------------------------------------------------------------
def lowpass_values(order, alignment, crossover_hz, impedance_ohm):
    """The exact low-pass parts from the source to the woofer: (name, 'L' or 'C', 'series' or 'shunt', value in H or F)."""
    prototype = PROTOTYPES[_topology(order, alignment)]
    omega = 2.0 * math.pi * check_number('crossover_hz', crossover_hz)
    ohm = check_number('impedance_ohm', impedance_ohm)
    return [(f'L{index + 1}', 'L', 'series', factor * ohm / omega) if index % 2 == 0 else
            (f'C{index + 1}', 'C', 'shunt', factor / (omega * ohm)) for index, factor in enumerate(prototype)]


def highpass_values(order, alignment, crossover_hz, impedance_ohm):
    """The exact high-pass parts from the source to the tweeter, mirrored from the low-pass by s -> 1 / s."""
    prototype = PROTOTYPES[_topology(order, alignment)]
    omega = 2.0 * math.pi * check_number('crossover_hz', crossover_hz)
    ohm = check_number('impedance_ohm', impedance_ohm)
    return [(f'C{index + 1}', 'C', 'series', 1.0 / (factor * omega * ohm)) if index % 2 == 0 else
            (f'L{index + 1}', 'L', 'shunt', ohm / (factor * omega)) for index, factor in enumerate(prototype)]


def tweeter_inverted(order, alignment=None):
    """True if the tweeter has to be connected with reversed polarity: every 2nd-order network."""
    return _topology(order, alignment)[0] == 2


def nearest_e12(value):
    """The E12 value with the smallest ratio to a value, in the same unit."""
    value = check_number('value', value)
    decade = math.floor(math.log10(value))
    # Scaling by a rounded decimal keeps 0.47 from becoming 0.47000000000000003.
    options = [float(f'{step}e{power}') for power in (decade - 1, decade, decade + 1) for step in E12]
    return _nearest(value, options)


def _nearest(value, options):
    return min(options, key=lambda item: abs(math.log(item / value)))


def nearest_commercial(kind, value, core='air'):
    """The nearest common film capacitor in uF ('C') or air or iron-core inductor in mH ('L')."""
    if kind not in ('C', 'L'):
        raise CrossoverEngineError('kind: must be C or L')
    value, core = check_number('value', value), _choice('inductor_core', core)
    return _nearest(value, FILM_CAPS_UF if kind == 'C' else IRON_CORES_MH if _core(value, core) == 'iron' else
                    AIR_CORES_MH)


def _core(value_mh, wanted):
    """Iron cores are not made for small inductances, so those stay air-core."""
    return 'iron' if wanted == 'iron' and value_mh >= IRON_CORES_MH[0] else 'air'


def default_dcr_ohm(inductance_mh, core='air'):
    """A typical DC resistance of an 18 AWG inductor."""
    factor, exponent = DEFAULT_DCR[_choice('inductor_core', core)]
    return factor * check_number('inductance_mh', inductance_mh) ** exponent


def dcr_insertion_loss_db(dcr_ohm, load_ohm):
    """The loss, as a positive number, of a resistance in series with a load."""
    load = check_number('impedance_ohm', load_ohm)
    return 20.0 * math.log10((load + check_number('dcr_ohm', dcr_ohm)) / load)


def zobel_values(re_ohm, le_mh):
    """(Rz in ohm, Cz in F): Rz = 1.25 Re, Cz = Le / Rz^2."""
    resistor = 1.25 * check_number('woofer_re_ohm', re_ohm, 're_ohm')
    return resistor, check_number('zobel_le_mh', le_mh, 'le_mh') / 1000.0 / resistor ** 2


def lpad_values(impedance_ohm, attenuation_db):
    """(Rs, Rp) in ohm. At 0 dB there is no pad: Rs is 0 and Rp None, an open circuit."""
    ohm = check_number('impedance_ohm', impedance_ohm)
    loss = check_number('lpad_db', attenuation_db, 'attenuation_db') * math.log(10.0) / 20.0
    if loss < 1e-12:
        return 0.0, None
    return -ohm * math.expm1(-loss), ohm / math.expm1(loss)     # expm1 stays exact for a tiny loss


def lpad_input_ohm(impedance_ohm, series_ohm, parallel_ohm):
    """What the crossover sees: Rs + (Rp || Z)."""
    impedance_ohm = check_number('impedance_ohm', impedance_ohm)
    series_ohm = _amount('series_ohm', series_ohm)
    if parallel_ohm is None:
        return series_ohm + impedance_ohm
    parallel_ohm = _amount('parallel_ohm', parallel_ohm)
    return series_ohm + parallel_ohm * impedance_ohm / (parallel_ohm + impedance_ohm)


# ---- simulation ----------------------------------------------------------------------------------
def driver_impedance(freq_hz, re_ohm, le_mh=0.0):
    """Re + j 2 pi f Le."""
    return complex(_amount('re_ohm', re_ohm),
                   2.0 * math.pi * _amount('freq_hz', freq_hz) * _amount('le_mh', le_mh) / 1000.0)


def _part_impedance(part, omega):
    kind, value, extra = part['kind'], part['si'], part.get('ohm', 0.0)
    if kind == 'L':
        return complex(extra, omega * value)
    if kind == 'C':                         # extra is the resistor of a Zobel network
        return complex(extra, -1.0 / (omega * value))
    return complex(value, 0.0)


def solve_ladder(parts, load, freq_hz):
    """A ladder at 1 V: {'input': impedance, 'transfer': load voltage, 'parts': {name: (voltage, current)}}.

    Works back from the load for the impedances, then forward from the source for the voltages.
    """
    omega = 2.0 * math.pi * freq_hz
    impedances = [_part_impedance(part, omega) for part in parts]
    seen = [load]
    for part, value in zip(reversed(parts), reversed(impedances), strict=True):
        after = seen[-1]
        seen.append(after + value if part['place'] == 'series' else after * value / (after + value))
    seen.reverse()                          # seen[i] is what follows from part i on, the last one is the load
    voltage, found = 1.0 + 0.0j, {}
    for index, (part, value) in enumerate(zip(parts, impedances, strict=True)):
        if part['place'] == 'series':
            current = voltage / seen[index]
            found[part['name']] = (current * value, current)
            voltage = current * seen[index + 1]
        else:
            found[part['name']] = (voltage, voltage / value)
    return {'input': seen[0], 'transfer': voltage, 'parts': found}


def db(value):
    """20 log10 of a magnitude, not below -300 dB."""
    return 20.0 * math.log10(max(abs(value), 1e-15))


def log_frequencies(points, low=LOW_HZ, high=HIGH_HZ):
    """Log-spaced frequencies with both ends exact."""
    return [low if not index else high if index == points - 1 else low * (high / low) ** (index / (points - 1))
            for index in range(points)]


def _ladder(values, profile):
    """Reported rows and simulated parts for exact crossover values."""
    parts = []
    for name, kind, place, exact in values:
        shown = exact * (1e3 if kind == 'L' else 1e6)
        options = {'exact': shown, 'e12': nearest_e12(shown),
                   'commercial': nearest_commercial(kind, shown, profile['inductor_core'])}
        used = options[profile['values']]
        part = {'name': name, 'kind': kind, 'place': place, 'si': used / (1e3 if kind == 'L' else 1e6),
                'unit': 'mH' if kind == 'L' else 'uF', **options, 'used': used,
                'deviation_pct': 100.0 * (used / shown - 1.0)}
        if kind == 'L':
            given = profile['inductor_dcr_ohm']
            part['core'] = _core(shown, profile['inductor_core'])
            part['ohm'] = default_dcr_ohm(used, part['core']) if given is None else given
        parts.append(part)
    return parts


def build_network(profile):
    """Both ladders with their loads, for a validated profile."""
    topology = profile['order'], profile['alignment'], profile['crossover_hz']
    low = _ladder(lowpass_values(*topology, profile['impedance_ohm']), profile)
    high = _ladder(highpass_values(*topology, profile['tweeter_impedance_ohm']), profile)
    zobel_part = None
    if profile['zobel']:
        resistor, farad = zobel_values(profile['woofer_re_ohm'], profile['woofer_le_mh'])
        zobel_part = {'name': 'zobel', 'kind': 'C', 'place': 'shunt', 'si': farad, 'ohm': resistor}
        low.append(zobel_part)
    series, parallel = lpad_values(profile['tweeter_impedance_ohm'], profile['lpad_db'])
    if parallel is not None:
        high += [{'name': 'lpad_series', 'kind': 'R', 'place': 'series', 'si': series},
                 {'name': 'lpad_parallel', 'kind': 'R', 'place': 'shunt', 'si': parallel}]
    return {'low': low, 'high': high, 'inverted': tweeter_inverted(*topology[:2]), 'lpad_db': profile['lpad_db'],
            'woofer': (profile['woofer_re_ohm'] or float(profile['impedance_ohm']), profile['woofer_le_mh'] or 0.0),
            'tweeter': (profile['tweeter_re_ohm'] or float(profile['tweeter_impedance_ohm']),
                        profile['tweeter_le_mh'] or 0.0)}


def simulate(network, freq_hz):
    """Both branches, their sums and the impedance at the terminals, all complex, at one frequency."""
    low = solve_ladder(network['low'], driver_impedance(freq_hz, *network['woofer']), freq_hz)
    high = solve_ladder(network['high'], driver_impedance(freq_hz, *network['tweeter']), freq_hz)
    tweeter = -high['transfer'] if network['inverted'] else high['transfer']
    return {'freq_hz': freq_hz, 'low': low, 'high': high, 'woofer': low['transfer'], 'tweeter': tweeter,
            'electrical_sum': low['transfer'] + tweeter,
            'acoustic_sum': low['transfer'] + tweeter * 10.0 ** (network['lpad_db'] / 20.0),
            'impedance': low['input'] * high['input'] / (low['input'] + high['input'])}


def _angle(value):
    return math.degrees(math.atan2(value.imag, value.real))


def _row(point):
    return {'freq_hz': point['freq_hz'], 'woofer_db': db(point['woofer']), 'woofer_phase_deg': _angle(point['woofer']),
            'tweeter_db': db(point['tweeter']), 'tweeter_phase_deg': _angle(point['tweeter']),
            'electrical_sum_db': db(point['electrical_sum']), 'acoustic_sum_db': db(point['acoustic_sum']),
            'impedance_ohm': abs(point['impedance']), 'impedance_phase_deg': _angle(point['impedance'])}


def rolloff(profile):
    """The low-pass at 1, 2, 4 and 10 fc with an ideal load, the driver alone, and the driver with a Zobel network.

    Exact parts without DCR, so that only the load differs.
    """
    parts = [{'name': name, 'kind': kind, 'place': place, 'si': value} for name, kind, place, value in lowpass_values(
        profile['order'], profile['alignment'], profile['crossover_hz'], profile['impedance_ohm'])]
    resistor, farad = zobel_values(profile['woofer_re_ohm'], profile['woofer_le_mh'])
    helped = [*parts, {'name': 'zobel', 'kind': 'C', 'place': 'shunt', 'si': farad, 'ohm': resistor}]
    rows = []
    for multiple in ROLLOFF_MULTIPLES:
        freq = multiple * profile['crossover_hz']
        driver = driver_impedance(freq, profile['woofer_re_ohm'], profile['woofer_le_mh'])
        ideal = db(solve_ladder(parts, complex(profile['impedance_ohm']), freq)['transfer'])
        alone = db(solve_ladder(parts, driver, freq)['transfer'])
        both = db(solve_ladder(helped, driver, freq)['transfer'])
        rows.append({'multiple': multiple, 'freq_hz': freq, 'ideal_db': ideal, 'uncompensated_db': alone,
                     'compensated_db': both, 'uncompensated_deviation_db': alone - ideal,
                     'compensated_deviation_db': both - ideal, 'zobel_benefit_db': alone - both,
                     'driver_ohm': abs(driver),
                     'compensated_ohm': abs(solve_ladder(helped[-1:], driver, freq)['input'])})
    return rows


# ---- power ---------------------------------------------------------------------------------------
def lpad_dissipation(power_w, attenuation_db):
    """(Rs, Rp, tweeter) in W for a power into an L-pad with its nominal load. The three add up to the power."""
    power_w = _amount('power_w', power_w)
    ratio = 10.0 ** (-check_number('lpad_db', attenuation_db, 'attenuation_db') / 20.0)
    return power_w * (1.0 - ratio), power_w * ratio * (1.0 - ratio), power_w * ratio ** 2


def _resistor(name, ohm, full_w, profile):
    """A resistor row; ``full_w`` is the dissipation at full amplifier power."""
    amp, steady = profile['amp_power_w'], profile['continuous_power_w']
    rating = profile[f'{name}_rating_w']
    continuous = None if steady is None else full_w * steady / amp
    basis = full_w if continuous is None else continuous
    required = DERATING * basis
    advised = next((item for item in RESISTOR_RATINGS_W if item * (1.0 + 1e-9) >= max(required, full_w)), None)
    status = SKIPPED if rating is None else judge_rating(rating, basis, full_w)
    text = f'dissipates {full_w:.1f} W at full power'
    if continuous is not None:
        text += f', {continuous:.1f} W continuous'
    text += f'; use {advised:g} W or more' if advised else '; share the heat between several resistors'
    if rating is None:
        text += '; not judged, as no rating is given'
    else:
        text += f'; the {rating:g} W part is ' + {PASS: 'enough', WARN: 'too small for a safe margin',
                                                  FAIL: 'UNDERSIZED and will overheat'}[status]
    return {'name': name, 'ohm': ohm, 'nearest_e12_ohm': nearest_e12(ohm), 'worst_case_w': full_w,
            'continuous_w': continuous, 'required_rating_w': required, 'recommended_rating_w': advised,
            'undersized_common_ratings_w': [item for item in (5.0, 10.0) if judge_rating(item, basis, full_w) != PASS],
            'rating_w': rating, 'status': status, 'message': f"{name.replace('_', ' ')}: {text}"}


def _amp_volts(profile):
    return math.sqrt(profile['amp_power_w'] * profile['impedance_ohm'])


def _peaks(network, grid):
    """The largest voltage and current of every part at 1 V, over the whole band."""
    peaks = {}
    for branch in ('low', 'high'):
        for part in network[branch]:
            found = [point[branch]['parts'][part['name']] for point in grid]
            peaks[f"{branch}:{part['name']}"] = (max(abs(item[0]) for item in found), max(abs(item[1]) for item in found))
    return peaks


def _lpad_rows(profile, peaks=None):
    """Resistor rows of the L-pad. ``peaks`` are those of the simulation, if the crossover is known."""
    series, parallel = lpad_values(profile['tweeter_impedance_ohm'], profile['lpad_db'])
    if parallel is None or profile['amp_power_w'] is None:
        return []
    square = _amp_volts(profile) ** 2
    powers = lpad_dissipation(square / profile['tweeter_impedance_ohm'], profile['lpad_db'])
    rows = []
    for name, ohm, power in (('lpad_series', series, powers[0]), ('lpad_parallel', parallel, powers[1])):
        if peaks:                           # a real driver load can draw more than the nominal one
            power = max(power, square * peaks[f'high:{name}'][1] ** 2 * ohm)
        rows.append(_resistor(name, ohm, power, profile))
    return rows


def _cap_check(profile, peak_v):
    kind, age, rating = profile['cap_type'], profile['cap_age_years'], profile['cap_voltage_v']
    found = []
    if kind == 'polarized_electrolytic':
        found.append((FAIL, 'polarized electrolytic capacitors must not carry AC; use film or non-polar ones'))
    if kind != 'film' and age is not None and age >= CAP_AGE_WARN_YEARS:
        found.append((WARN, f'electrolytic capacitors {age:g} years old have drifted or dried out; replace them'))
    if rating is not None:
        if rating < peak_v:
            found.append((FAIL, f'the {rating:g} V rating is below the peak of {peak_v:.1f} V'))
        elif rating < CAP_VOLTAGE_MARGIN * peak_v:
            found.append((WARN, f'the {rating:g} V rating leaves less than 1.5 times the peak of {peak_v:.1f} V'))
    if not found:
        peak = '' if peak_v is None else f', peak {peak_v:.1f} V'
        found.append((PASS, f"{kind.replace('_', ' ')} capacitors{peak}"))
    limit = None if peak_v is None else f'{CAP_VOLTAGE_MARGIN * peak_v:.1f} V or more'
    return _check(worst(item[0] for item in found), rating, limit, '; '.join(item[1] for item in found))


# ---- reports -------------------------------------------------------------------------------------
def _tidy(value, digits=6):
    """Rounded floats for a report. Judgement always comes before this."""
    if isinstance(value, float):
        return round(value, digits) + 0.0
    if isinstance(value, dict):
        return {key: _tidy(item, digits) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_tidy(item, digits) for item in value]
    return value


def _head(action, label):
    return {'schema_version': SCHEMA_VERSION, 'action': action, 'label': label}


def _finish(action, profile, checks, body):
    """A report. After a safety violation the body stays away: nobody should build that network."""
    scope = {'scope': 'whole network'}
    if action in _PART_SCOPE:
        whole = None if profile['crossover_hz'] is None else _evaluate(profile, 'design')['verdict']
        scope = {'scope': _PART_SCOPE[action], 'network_verdict': whole}
    safe = all(item['status'] == PASS for item in safety_checks(profile).values())
    return _tidy({**_head(action, profile['label']), 'verdict': worst(item['status'] for item in checks.values()),
                  **scope, 'refused': not safe, 'checks': checks,
                  'recommendations': [item['message'] for item in checks.values() if item['status'] in (WARN, FAIL)],
                  **(body if safe else {}), 'note': SAFETY_NOTE})


_PART_SCOPE = {'zobel': 'Zobel network only', 'lpad': 'L-pad only'}


def _unsafe(checks):
    return any(item['status'] == FAIL for item in checks.values())


def _nominal(profile):
    return {name: profile[name] for name in ('order', 'alignment', 'crossover_hz', 'impedance_ohm',
                                             'tweeter_impedance_ohm', 'amp_min_load_ohm', 'values', 'inductor_core',
                                             'zobel', 'lpad_db', 'amp_power_w', 'continuous_power_w')}


def _evaluate(profile, action):
    checks = safety_checks(profile)
    if _unsafe(checks):
        return _finish(action, profile, checks, {})
    network = build_network(profile)
    grid = [simulate(network, freq) for freq in log_frequencies(SEARCH_POINTS)]

    lowest = min(grid, key=lambda point: abs(point['impedance']))
    min_ohm, amp = abs(lowest['impedance']), profile['amp_min_load_ohm']
    status = judge_load(min_ohm, amp)
    load = {'min_ohm': min_ohm, 'min_freq_hz': lowest['freq_hz'], 'amp_min_load_ohm': amp,
            'threshold_ohm': LOAD_WARN_OHM[amp], 'status': status}
    checks['amplifier_load'] = _check(
        status, min_ohm, f'{LOAD_WARN_OHM[amp]:g} ohm or more',
        f"the impedance minimum is {min_ohm:.2f} ohm at {lowest['freq_hz']:.0f} Hz"
        + ('' if status == PASS else f', a DANGEROUS load for an amplifier made for {amp} ohm'))

    dcr = sum(part['ohm'] for part in network['low'] if part['kind'] == 'L')
    loss = dcr_insertion_loss_db(dcr, network['woofer'][0])
    checks['insertion_loss'] = _check(
        WARN if loss > INSERTION_WARN_DB else PASS, loss, f'{INSERTION_WARN_DB:g} dB or less',
        f'the woofer inductors have {dcr:.2f} ohm and lose {loss:.2f} dB'
        + ('; use thicker wire or an iron core' if loss > INSERTION_WARN_DB else ''))

    crossover = [part for branch in ('low', 'high') for part in network[branch] if 'used' in part]
    off = max((part['deviation_pct'] for part in crossover), key=abs)
    checks['part_values'] = _check(
        WARN if abs(off) > PART_WARN_PCT else PASS, off, f'{PART_WARN_PCT:g} % or less',
        f"the {profile['values']} parts are up to {abs(off):.1f} % from the exact values")

    chosen = [part for part in network['high'] if 'used' in part]
    corner = profile['crossover_hz'] * math.prod(part['exact'] / part['used'] for part in chosen) ** (1 / len(chosen))
    lowest_hz = max(MIN_TWEETER_HPF_HZ, MIN_FS_RATIO * (profile['tweeter_fs_hz'] or 0.0))
    low = corner * (1.0 + 1e-9) < lowest_hz     # rounding must not refuse exact parts at the limit
    checks['built_hpf'] = _check(
        WARN if low else PASS, corner, f'{lowest_hz:g} Hz or more',
        f'with these parts the tweeter high-pass is at about {corner:.0f} Hz'
        + (f', below the {lowest_hz:g} Hz that protect the tweeter; use smaller parts or a higher crossover' if low
           else ''))

    table = None
    if profile['woofer_le_mh']:
        table = rolloff(profile)
        side = 'compensated' if profile['zobel'] else 'uncompensated'
        excess = max(row[f'{side}_deviation_db'] for row in table)
        bad = excess > ROLLOFF_WARN_DB
        checks['woofer_rolloff'] = _check(
            WARN if bad else PASS, excess, f'{ROLLOFF_WARN_DB:g} dB or less',
            f'the {side} woofer is at most {round(excess, 1) + 0.0:+.1f} dB from the ideal low-pass'
            + ('; add a Zobel network' if bad and not profile['zobel'] else ''))

    peaks = _peaks(network, grid)
    resistors, peak_v = [], None
    if profile['amp_power_w'] is not None:
        volts = _amp_volts(profile)
        resistors = _lpad_rows(profile, peaks)
        if profile['zobel']:
            ohm = zobel_values(profile['woofer_re_ohm'], profile['woofer_le_mh'])[0]
            resistors.append(_resistor('zobel', ohm, (volts * peaks['low:zobel'][1]) ** 2 * ohm, profile))
        # For the Zobel network this is the voltage over R and C together, a little above that of C.
        peak_v = math.sqrt(2.0) * volts * max([peaks[f"{branch}:{part['name']}"][0] for branch in ('low', 'high')
                                               for part in network[branch] if part['kind'] == 'C'], default=0.0)
    checks['capacitors'] = _cap_check(profile, peak_v)
    for row in resistors:
        checks[row['name']] = _check(row['status'], row['rating_w'], f"{row['required_rating_w']:.1f} W or more",
                                     row['message'])

    def shown(branch):
        return [{**{key: part[key] for key in ('name', 'kind', 'place', 'unit', 'exact', 'e12', 'commercial', 'used',
                                               'deviation_pct')},
                 'dcr_ohm': part.get('ohm'), 'core': part.get('core')} for part in network[branch] if 'used' in part]

    body = {'network': _nominal(profile), 'lowpass': shown('low'), 'highpass': shown('high'),
            'tweeter_polarity': 'inverted' if network['inverted'] else 'normal', 'insertion_loss_db': loss,
            'zobel': _zobel_parts(profile) if profile['zobel'] else None, 'lpad': _lpad_parts(profile),
            'resistors': resistors, 'capacitor_peak_v': peak_v, 'load': load,
            'at_crossover': _row(simulate(network, profile['crossover_hz']))}
    if action == 'analyze':
        body['rolloff'] = table
        body['response'] = [_row(simulate(network, freq)) for freq in log_frequencies(profile['points'])]
    return _finish(action, profile, checks, body)


def design(profile):
    """Part values, polarity, power and judgement of a two-way network."""
    return _evaluate(validate_profile(profile, ('crossover_hz',)), 'design')


def analyze(profile):
    """``design`` with the roll-off table and the response from 20 Hz to 20 kHz."""
    return _evaluate(validate_profile(profile, ('crossover_hz',)), 'analyze')


def _zobel_parts(profile):
    resistor, farad = zobel_values(profile['woofer_re_ohm'], profile['woofer_le_mh'])
    return {'re_ohm': profile['woofer_re_ohm'], 'le_mh': profile['woofer_le_mh'], 'resistor_ohm': resistor,
            'capacitor_uf': farad * 1e6, 'resistor_e12_ohm': nearest_e12(resistor),
            'capacitor_e12_uf': nearest_e12(farad * 1e6)}


def _lpad_parts(profile):
    ohm = float(profile['tweeter_impedance_ohm'])
    series, parallel = lpad_values(ohm, profile['lpad_db'])
    return {'attenuation_db': profile['lpad_db'], 'impedance_ohm': ohm, 'needed': parallel is not None,
            'series_ohm': series, 'parallel_ohm': parallel, 'series_e12_ohm': nearest_e12(series) if parallel else None,
            'parallel_e12_ohm': nearest_e12(parallel) if parallel else None,
            'input_ohm': lpad_input_ohm(ohm, series, parallel)}


def zobel(profile):
    """The Zobel network of the woofer and, with a crossover frequency, what it does to the low-pass."""
    profile = validate_profile(profile, ('woofer_re_ohm', 'woofer_le_mh'))
    check_number('zobel_le_mh', profile['woofer_le_mh'], 'woofer_le_mh')
    checks = safety_checks(profile)
    if _unsafe(checks):
        return _finish('zobel', profile, checks, {})
    body = {'zobel': _zobel_parts(profile), 'rolloff': None, 'resistors': []}
    if profile['crossover_hz'] is not None:
        body['rolloff'] = rolloff(profile)
        alone, both = (max(row[f'{side}_deviation_db'] for row in body['rolloff'])
                       for side in ('uncompensated', 'compensated'))
        checks['woofer_rolloff'] = _check(
            WARN if both > ROLLOFF_WARN_DB else PASS, both, f'{ROLLOFF_WARN_DB:g} dB or less',
            f'at most {round(alone, 1) + 0.0:+.1f} dB from the ideal low-pass without and {round(both, 1) + 0.0:+.1f} dB with the Zobel network')
    if profile['amp_power_w'] is not None:
        resistor, farad = zobel_values(profile['woofer_re_ohm'], profile['woofer_le_mh'])
        part = {'name': 'zobel', 'kind': 'C', 'place': 'shunt', 'si': farad, 'ohm': resistor}
        parts = [part]
        if profile['crossover_hz'] is not None:
            parts = [*_ladder(lowpass_values(profile['order'], profile['alignment'], profile['crossover_hz'],
                                             profile['impedance_ohm']), profile), part]
        current = max(abs(solve_ladder(parts, driver_impedance(freq, profile['woofer_re_ohm'], profile['woofer_le_mh']),
                                       freq)['parts']['zobel'][1]) for freq in log_frequencies(SEARCH_POINTS))
        row = _resistor('zobel', resistor, (_amp_volts(profile) * current) ** 2 * resistor, profile)
        body['resistors'].append(row)
        checks['zobel'] = _check(row['status'], row['rating_w'], f"{row['required_rating_w']:.1f} W or more",
                                 row['message'])
    return _finish('zobel', profile, checks, body)


def lpad(profile):
    """The L-pad of the tweeter with its power dissipation."""
    profile = validate_profile(profile)
    checks = safety_checks(profile)
    if _unsafe(checks):
        return _finish('lpad', profile, checks, {})
    peaks = None
    if profile['crossover_hz'] is not None:     # as in design, so that both advise the same ratings
        network = build_network(profile)
        peaks = _peaks(network, [simulate(network, freq) for freq in log_frequencies(SEARCH_POINTS)])
    body = {'lpad': _lpad_parts(profile), 'resistors': _lpad_rows(profile, peaks)}
    for row in body['resistors']:
        checks[row['name']] = _check(row['status'], row['rating_w'], f"{row['required_rating_w']:.1f} W or more",
                                     row['message'])
    return _finish('lpad', profile, checks, body)


def _metrics(report):
    """The numbers of a design report for a comparison; None for a refused network."""
    if report['refused']:
        return dict.fromkeys(('min_impedance_ohm', 'insertion_loss_db', 'acoustic_sum_at_fc_db', 'hottest_resistor_w',
                              'rolloff_excess_db'))
    return {'min_impedance_ohm': report['load']['min_ohm'], 'insertion_loss_db': report['insertion_loss_db'],
            'acoustic_sum_at_fc_db': report['at_crossover']['acoustic_sum_db'],
            'hottest_resistor_w': max((row['worst_case_w'] for row in report['resistors']), default=None),
            'rolloff_excess_db': report['checks'].get('woofer_rolloff', {}).get('value')}


def compare(before, after):
    """Two networks side by side. The verdict is that of the second one."""
    reports = design(before), design(after)
    metrics = [_metrics(report) for report in reports]
    ranks = [_RANK[report['verdict']] for report in reports]
    return _tidy({
        **_head('compare', f"{reports[0]['label']} -> {reports[1]['label']}"), 'verdict': reports[1]['verdict'],
        'result': 'better' if ranks[1] < ranks[0] else 'worse' if ranks[1] > ranks[0] else 'same verdict',
        'before': {key: reports[0][key] for key in ('label', 'verdict', 'refused')},
        'after': {key: reports[1][key] for key in ('label', 'verdict', 'refused')},
        'metrics': {name: {'before': one, 'after': metrics[1][name],
                           'change': None if None in (one, metrics[1][name]) else metrics[1][name] - one}
                    for name, one in metrics[0].items()},
        'recommendations': reports[1]['recommendations'], 'note': SAFETY_NOTE})


def get_preset(name):
    """A copy of a preset."""
    if type(name) is not str or name not in PRESETS:
        raise CrossoverEngineError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return copy.deepcopy(PRESETS[name])


def list_presets(names=None, full=False):
    """Names, labels and verdicts of the presets."""
    rows = []
    for name in PRESETS if names is None else names:
        profile = get_preset(name)
        rows.append({'name': name, 'label': profile['label'], 'design_verdict': design(profile)['verdict'],
                     **({'profile': profile} if full else {})})
    return {**_head('presets', 'built-in networks'), 'presets': rows}


def thresholds():
    """Every limit that is judged."""
    return {
        **_head('thresholds', 'limits and thresholds'),
        'safety': {'min_tweeter_hpf_hz': MIN_TWEETER_HPF_HZ, 'min_tweeter_fs_ratio': MIN_FS_RATIO,
                   'max_eq_gain_db': MAX_EQ_GAIN_DB, 'max_shelf_q': MAX_SHELF_Q, 'limiter_min_dbfs': LIMITER_MIN_DBFS,
                   'limiter_max_dbfs': LIMITER_MAX_DBFS, 'max_sweep_dbfs': MAX_SWEEP_DBFS,
                   'max_identify_dbfs': MAX_IDENTIFY_DBFS, 'min_sub_delay_ms': 0.0, 'max_sub_delay_ms': MAX_SUB_DELAY_MS,
                   'max_playback_min': MAX_PLAYBACK_MIN},
        'amplifier_load': {f'amp_{amp}_ohm_{kind}_below_ohm': limits[amp] for amp in AMP_LOADS
                           for kind, limits in (('warn', LOAD_WARN_OHM), ('fail', LOAD_FAIL_OHM))},
        'parts': {'resistor_derating': DERATING, 'cap_voltage_margin': CAP_VOLTAGE_MARGIN,
                  'cap_age_warn_years': CAP_AGE_WARN_YEARS, 'rolloff_warn_db': ROLLOFF_WARN_DB,
                  'insertion_loss_warn_db': INSERTION_WARN_DB, 'part_deviation_warn_pct': PART_WARN_PCT},
        'input': {'max_bytes': MAX_INPUT_BYTES, 'max_depth': MAX_INPUT_DEPTH}}


# ---- JSON input ----------------------------------------------------------------------------------
def parse_json(data):
    """JSON from bytes, limited in size and depth, without duplicate names, NaN or Infinity."""
    def refuse(reason):
        raise CrossoverEngineError(f'input: {reason}', 'invalid_input')

    def pairs(items):
        result = dict(items)
        if len(result) != len(items):
            refuse('has a duplicate name')
        return result

    if len(data) > MAX_INPUT_BYTES:
        refuse(f'must be {MAX_INPUT_BYTES} bytes or less')
    depth, quoted, skip = 0, False, False
    for char in data:                       # before json.loads, which recurses
        if skip:
            skip = False
        elif quoted:
            skip, quoted = char == 0x5c, char != 0x22
        elif char == 0x22:
            quoted = True
        elif char in b'[{':
            depth += 1
            if depth > MAX_INPUT_DEPTH:
                refuse(f'must not be nested deeper than {MAX_INPUT_DEPTH} levels')
        elif char in b']}':
            depth -= 1
    try:
        return json.loads(data.decode('utf-8'), object_pairs_hook=pairs,
                          parse_constant=lambda name: refuse(f'{name} is not allowed'))
    except CrossoverEngineError:
        raise
    except (ValueError, RecursionError):
        refuse('is not valid JSON in UTF-8')


def read_input(path):
    """The JSON of a file, or of stdin for '-'."""
    try:
        if path == '-':
            data = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        else:
            with open(path, 'rb') as file:
                data = file.read(MAX_INPUT_BYTES + 1)
    except (OSError, ValueError, AttributeError) as error:      # a NUL in the name; stdin is None
        reason = getattr(error, 'strerror', None) or 'not readable'
        raise CrossoverEngineError(f'input: cannot be read ({reason})', 'input_unreadable') from None
    return parse_json(data)


# ---- text output ---------------------------------------------------------------------------------
def _num(value, digits=2):
    return '-' if value is None else f'{value:.{digits}f}'


def _text(report):
    action = report['action']
    if action == 'presets':
        lines = [f"{row['design_verdict']}  {row['name']:<33}{row['label']}" for row in report['presets']]
        for row in report['presets']:
            if 'profile' in row:
                lines += ['', f"{row['name']}:", json.dumps(row['profile'], indent=2, allow_nan=False)]
        return '\n'.join(lines)
    if action == 'thresholds':
        return '\n'.join(line for group in ('safety', 'amplifier_load', 'parts', 'input') for line in (
            f'{group}:', *(f'  {name}: {value:g}' if isinstance(value, float) else f'  {name}: {value}'
                           for name, value in report[group].items())))
    if action.endswith('-all'):
        if action != 'compare-all':
            return '\n\n'.join(f"# {item['preset']}\n{_text(item)}" for item in report['reports'])
        names = {'min_impedance_ohm': 'min ohm', 'insertion_loss_db': 'loss dB', 'acoustic_sum_at_fc_db': 'sum dB',
                 'hottest_resistor_w': 'max W', 'rolloff_excess_db': 'excess dB'}
        return '\n'.join([f"{'preset':<33}{'verdict':<8}" + ''.join(f'{name:>11}' for name in names.values()), *(
            f"{row['name']:<33}{row['verdict']:<8}" + ''.join(f'{_num(row[name]):>11}' for name in names)
            for row in report['rows'])])
    lines = [f"{report['verdict']}: {report['label']}"]
    if action in _PART_SCOPE:
        lines = [f"{report['verdict']} ({report['scope']}): {report['label']}"]
        if report['network_verdict'] is not None:
            lines.append(f"Whole network: {report['network_verdict']}"
                         + ('' if report['network_verdict'] == PASS else '; run design for the reasons'))
    if action == 'compare':
        lines.append(f"Result: {report['result']} ({report['before']['verdict']} -> {report['after']['verdict']})")
        lines += [f"  {name:<24}{_num(item['before']):>9} -> {_num(item['after']):>9}"
                  for name, item in report['metrics'].items()]
        return '\n'.join([*lines, *(f'Advice: {text}' for text in report['recommendations']), report['note']])
    if report['refused']:
        lines.append('Refused: outside a hard safety limit, so no part values are given.')
    if report.get('network'):
        net = report['network']
        lines.append(f"Order {net['order']} {net['alignment']} at {net['crossover_hz']:g} Hz, {net['impedance_ohm']} ohm; "
                     f"tweeter polarity {report['tweeter_polarity']}")
        for title, branch in (('Low-pass', 'lowpass'), ('High-pass', 'highpass')):
            lines.append(f'{title}:')
            lines += [f"  {part['name']} {part['place']:<7}{part['exact']:>9.4f} {part['unit']}  E12 {part['e12']:g}  "
                      f"commercial {part['commercial']:g}"
                      + ('' if part['dcr_ohm'] is None else f"  DCR {part['dcr_ohm']:.2f} ohm")
                      for part in report[branch]]
    if report.get('zobel'):
        item = report['zobel']
        lines.append(f"Zobel: {item['resistor_ohm']:.2f} ohm and {item['capacitor_uf']:.2f} uF in series, across the "
                     'woofer')
    if report.get('lpad'):
        item = report['lpad']
        lines.append(f"L-pad: {item['attenuation_db']:g} dB, series {item['series_ohm']:.2f} ohm, parallel "
                     f"{item['parallel_ohm']:.2f} ohm, input {item['input_ohm']:.2f} ohm" if item['needed'] else
                     'L-pad: 0 dB, no resistors needed')
    if report.get('at_crossover'):
        item = report['at_crossover']
        lines.append(f"At crossover: woofer {item['woofer_db']:.2f} dB, tweeter {item['tweeter_db']:.2f} dB, acoustic sum "
                     f"{item['acoustic_sum_db']:.2f} dB")
    if report.get('rolloff'):
        lines.append('Low-pass in dB:  ideal  without Zobel  with Zobel')
        lines += [f"  {row['freq_hz']:>9.0f} Hz {row['ideal_db']:>9.2f} {row['uncompensated_db']:>14.2f} "
                  f"{row['compensated_db']:>11.2f}" for row in report['rolloff']]
    if report.get('response'):
        lines.append('       Hz   woofer  tweeter      sum      ohm')
        lines += [f"{row['freq_hz']:>9.0f}{row['woofer_db']:>9.2f}{row['tweeter_db']:>9.2f}{row['acoustic_sum_db']:>9.2f}"
                  f"{row['impedance_ohm']:>9.2f}" for row in report['response']]
    lines.append('Checks:' if report['checks'] else 'Checks: none, as no power, rating or level is given')
    lines += [f"  {item['status']:<8}{name}: {item['message']}" for name, item in report['checks'].items()]
    return '\n'.join([*lines, report['note']])


# ---- command line --------------------------------------------------------------------------------
def _silence(stream):
    """Point a broken stream at the null device, so that the interpreter can flush it at its end without an error."""
    try:
        sink = os.open(os.devnull, os.O_WRONLY)
        os.dup2(sink, stream.fileno())
        os.close(sink)
    except (OSError, ValueError):           # no file behind the stream
        pass


def _complain(message):
    """One line on stderr, if there is one."""
    if sys.stderr is not None:              # print would use stdout instead
        try:
            print(f"error: {' '.join(message.split())}", file=sys.stderr, flush=True)
        except OSError:
            _silence(sys.stderr)


def _emit(text):
    """Print a text. A reader that has stopped, like head, is no error: the verdict still counts."""
    try:
        encoding = getattr(sys.stdout, 'encoding', None) or 'utf-8'
        print(text.encode(encoding, 'backslashreplace').decode(encoding), flush=True)
    except OSError as error:
        _silence(sys.stdout)
        if not isinstance(error, BrokenPipeError):
            raise CrossoverEngineError('output: cannot be written', 'output_failed') from None


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        _complain(message)
        self.exit(2)

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


def _eq_option(text):
    """TYPE:FREQ:GAIN or TYPE:FREQ:GAIN:Q as a dict; its values are checked with the profile."""
    kind, *numbers = text.split(':')
    try:
        if len(numbers) not in (2, 3):
            raise ValueError
        return {'type': kind, **dict(zip(('freq_hz', 'gain_db', 'q'), map(float, numbers)))}
    except ValueError:
        raise argparse.ArgumentTypeError(f'must be TYPE:FREQ:GAIN[:Q], such as Peaking:3200:-3:1, not {ascii(text)}'
                                         ) from None


_ALIASES = {'woofer_re_ohm': '--re-ohm', 'woofer_le_mh': '--le-mh', 'lpad_db': '--attenuation-db'}
_ACTIONS = {'design': design, 'analyze': analyze, 'zobel': zobel, 'lpad': lpad}


def _parser():
    parser = _Parser(prog='python3 -m garage_audio.passive_crossover_network_engine', allow_abbrev=False,
                     description='Two-way passive crossover, Zobel, L-pad and resistor power. Read-only.',
                     epilog='Exit codes: 0 PASS or WARN, 1 FAIL, 2 invalid input.')
    commands = parser.add_subparsers(dest='action', metavar='COMMAND', required=True)

    def add(name, text):
        command = commands.add_parser(name, help=text, description=text, allow_abbrev=False)
        command.add_argument('--json', action='store_true', help='print JSON')
        return command

    for name, text in (('design', 'Calculate and judge the parts of a network.'),
                       ('analyze', 'Design a network and simulate it from 20 Hz to 20 kHz.'),
                       ('zobel', 'Calculate a Zobel network and its effect on the low-pass.'),
                       ('lpad', 'Calculate an L-pad and its power dissipation.')):
        command = add(name, text)
        base = command.add_mutually_exclusive_group()
        base.add_argument('--preset', metavar='NAME', help='a built-in network; see presets')
        base.add_argument('--input', metavar='FILE', help='a network as JSON, or - for stdin')
        base.add_argument('--all', action='store_true', help='every preset')
        command.add_argument('--label')
        command.add_argument('--order', type=int, help='1, 2 or 3 (default 2)')
        command.add_argument('--points', type=int, help=f'rows of the response (default {DEFAULT_POINTS})')
        command.add_argument('--zobel', action=argparse.BooleanOptionalAction, default=None,
                             help='with a Zobel network across the woofer')
        for option, allowed in _CHOICES.items():
            command.add_argument('--' + option.replace('_', '-'), type=float if type(allowed[0]) is int else str,
                                 metavar='VALUE', help=', '.join(map(str, allowed)))
        for option, (_, _, unit) in LIMITS.items():
            names = ['--' + option.replace('_', '-'), *([_ALIASES[option]] if option in _ALIASES else [])]
            command.add_argument(*names, dest=option, type=float, metavar=unit.upper())
        command.add_argument('--eq', action='append', type=_eq_option, metavar='TYPE:FREQ:GAIN[:Q]',
                             help='a DSP trim filter, 0 dB or less, repeatable')
    command = add('compare', 'Compare two networks. The exit code is that of the second one.')
    base = command.add_mutually_exclusive_group(required=True)
    base.add_argument('--preset', action='append', metavar='NAME', help='give it twice: before and after')
    base.add_argument('--input', metavar='FILE', help='JSON with before and after, or - for stdin')
    base.add_argument('--all', action='store_true', help='a table of every preset')
    command = add('presets', 'List the built-in networks.')
    base = command.add_mutually_exclusive_group()
    base.add_argument('--preset', metavar='NAME', help='one of them in full')
    base.add_argument('--all', action='store_true', help='all of them in full')
    add('thresholds', 'List every limit and threshold.')
    return parser


def _run(options):
    """The report of a command."""
    action, every = options.pop('action'), options.pop('all', False)
    preset, source = options.pop('preset', None), options.pop('input', None)
    if action == 'thresholds':
        return thresholds()
    if action == 'presets':
        return list_presets(None if preset is None else [preset], every or preset is not None)
    if action == 'compare':
        if every:
            reports = [(name, design(profile)) for name, profile in PRESETS.items()]
            return {**_head('compare-all', 'all presets'), 'verdict': worst(item['verdict'] for _, item in reports),
                    'rows': [{'name': name, 'verdict': item['verdict'], **_metrics(item)} for name, item in reports]}
        if preset is not None:
            if len(preset) != 2:
                raise CrossoverEngineError('preset: must be given twice, before and after')
            return compare(*map(get_preset, preset))
        both = _fields(read_input(source), 'input', ('before', 'after'))
        if len(both) != 2:
            raise CrossoverEngineError('input: needs before and after', 'missing_field')
        return compare(both['before'], both['after'])
    given = {name: value for name, value in options.items() if value is not None}
    if every:
        if given:
            raise CrossoverEngineError(f'{next(iter(given))}: cannot be given together with all', 'conflict')
        reports = [{'preset': name, **_ACTIONS[action](get_preset(name))} for name in PRESETS]
        return {**_head(f'{action}-all', 'all presets'), 'verdict': worst(item['verdict'] for item in reports),
                'reports': reports}
    profile = {}
    if preset is not None:
        profile = get_preset(preset)
    elif source is not None:
        profile = _fields(read_input(source), 'input', _PROFILE_FIELDS)
    return _ACTIONS[action]({**profile, **given})


def main(argv=None):
    """Run a command and print its report. 0 is PASS or WARN, 1 FAIL, 2 invalid input."""
    as_json = False
    try:
        options = vars(_parser().parse_args(argv))
        as_json = options.pop('json')
        report = _run(options)
        _emit(json.dumps(report, indent=2, allow_nan=False) if as_json else _text(report))
        return 1 if report.get('verdict') == FAIL else 0
    except CrossoverEngineError as error:
        try:
            if as_json and error.code != 'output_failed':
                _emit(json.dumps({'error': {'code': error.code, 'message': error.message}}, indent=2, allow_nan=False))
                return 2
        except CrossoverEngineError as second:
            error = second
        _complain(error.message)
        return 2
    except KeyboardInterrupt:               # such as at --input - without a pipe
        return 130


if __name__ == '__main__':
    sys.exit(main())
