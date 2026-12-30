"""Subwoofer enclosure engine: Thiele-Small physics, excursion, port noise, protected CamillaDSP channel (stdlib only).

``analyze(...)`` judges one driver in one sealed or ported cabinet, and returns a plain JSON report. ``build_config``
gives the CamillaDSP 4.1 configuration of the subwoofer channel as a dict and ``to_yaml`` writes one as text. The
physics is there on its own: ``Box``, ``highpass_gain``, ``boundary_gain_db`` and ``classify_alignment``.

Every value that is no usable number raises ``SubEnclosureError``, a ``ValueError`` whose message starts with the name
of the field; the command then ends with 2. Bools, NaN, infinities and texts are no numbers. A usable number that breaks
a safety bound is a finding with the severity FAIL, and the command ends with 1.

Driver, small-signal, with rho0 = 1.204 kg/m^3 and c = 343 m/s:

* ws = 2 pi Fs, Cms = Vas / (rho0 c^2 Sd^2), Mms = 1 / (ws^2 Cms), Bl = sqrt(ws Mms Re / Qes), 1/Qts = 1/Qes + 1/Qms.
  Without qes and qms, Qms is taken as 5.
* P watts mean the voltage that gives P watts in Re: a peak of sqrt(2 P Re). The static free-air excursion is then
  X0 = sqrt(2 P Re) Bl Cms / Re, one-way peak. This is the same as sqrt(2 P Cms / (ws Qes)): Re cancels out, because
  the power and not the voltage is given. Every excursion and air velocity is proportional to sqrt(P).

Sealed, with alpha = Vas / Vb, Fc = Fs sqrt(1 + alpha), Qtc = Qts sqrt(1 + alpha) and s = j f / Fc:

* H = s^2 / (s^2 + s/Qtc + 1), and X = X0 / (1 + alpha) * |1 / (s^2 + s/Qtc + 1)|.
* F3 = Fc sqrt((b + sqrt(b^2 + 4)) / 2) with b = 1/Qtc^2 - 2.

Ported, after Small, with h = Fb / Fs, the leakage losses QL (7 if not given) and s = j f / Fs:

* D = s^4 + a3 s^3 + a2 s^2 + a1 s + a0, a3 = 1/Qts + h/QL, a2 = alpha + 1 + h^2 + h/(Qts QL), a1 = h^2/Qts + h/QL,
  a0 = h^2, and N = s^2 + s h/QL + h^2.
* H = s^4 / D, and X = X0 |N / D|: the smallest excursion is at Fb, and below it the cone is no longer held.
* |U_port / U_cone| = h^2 / |N| = h^2 / sqrt((h^2 - fn^2)^2 + (fn h / QL)^2) with fn = f / Fs. The peak air velocity is
  Sd 2 pi f X |U_port / U_cone| / (area of all ports). Above 17 m/s (Mach 0.05) it warns, flared or not.
* F3 is the highest frequency at which |H| is 3 dB down, found numerically.
* The group delay is -d(phase)/d(omega) itself, Re(D'(s) / D(s)) / (2 pi f0), and no difference of phases.

Alignment, the first rule that fits. These are rules of thumb around the published tables, and no exact alignment:

1. ``boombox``: the response has a peak of 3 dB or more.
2. ``EBS`` (extended bass shelf): h below 0.95, tuned below the driver.
3. ``SBB4`` (super fourth-order boombox): h from 0.95 to 1.05, tuned to the driver.
4. ``QB3`` (quasi third-order Butterworth): h at or above sqrt(hq), with hq = 0.42 Qts^-0.9, the usual fit to the QB3
   table; that is nearer to hq than to 1.
5. ``SC4`` (sub-Chebyshev): what is left, between SBB4 and QB3.

Level at 1 m, far field, without room modes:

* eta0 = 4 pi^2 Fs^3 Vas / (c^3 Qes) and 112.1 + 10 log10(eta0) dB for 1 W are for half space, as in data sheets.
  ``sensitivity_db`` (1 W, 1 m, half space) replaces that. Free space is 6.02 dB less, and is the 0 dB of the boundary
  gain: +6 dB for one surface, +12 for two and +18 for three. Those are theory; ``practical`` takes 5, 9 and 12.
* The most clean level at a frequency is that of the least of three powers at the driver: Pe behind the subsonic
  high-pass, the power that reaches Xmax, and the power that reaches 17 m/s in the port. Crossover and cuts are left
  out.

Protection, all of it mandatory:

* A ported cabinet needs a 24 dB/octave high-pass at max(18 Hz, 0.7 Fb) or above. Behind it the excursion must stay
  within Xmax from 10 to 200 Hz at the rated power Pe. Cuts, crossover and limiter do not count as help.
* No gain above 0 dB, so also no Linkwitz transform. The room gain is only ever cut, by a low shelf.
* The limiter is at -12.0 to -0.1 dBFS, and low enough for Pe if 0 dBFS drives the amplifier to ``amp_watts``. The
  delay is 0 to 20 ms, and a session lasts at most 240 minutes.

Left out: voice coil inductance and heat, port compression, the box losses of a sealed cabinet and nonlinear suspension.
Read-only: nothing here plays sound, opens a device or applies a setting.
"""
import argparse
import json
import math
import os
import stat
import sys

if __package__:
    from . import dsp_linter
else:                                       # run as a file: its directory must not hide modules of Python
    sys.path[0] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    from garage_audio import dsp_linter

SCHEMA_VERSION = 1
SOUND_SPEED_MPS, AIR_DENSITY = 343.0, 1.204             # dry air at 20 degrees C
HALF_SPACE_DB_AT_1W = 112.1                             # 1 acoustic watt into half space at 1 m
FREE_SPACE_DB = -20 * math.log10(2)                     # free space against half space
BAND_HZ = (10.0, 200.0)
SCAN_STEPS = 432                                        # 100 per octave
DEFAULT_QMS, DEFAULT_QL = 5.0, 7.0

# ---- safety bounds -------------------------------------------------------------------------------
HPF_FLOOR_HZ, HPF_FLOOR_RATIO = 18.0, 0.7
LIMITER_DBFS, DELAY_MS, PLAY_CAP_MIN = (-12.0, -0.1), (0.0, 20.0), 240.0
MAX_GAIN_DB = 0.0
PORT_WARN_MPS, PORT_WARN_MACH = 17.0, 0.05
PORT_LIMIT_MPS = min(PORT_WARN_MPS, PORT_WARN_MACH * SOUND_SPEED_MPS)
TOLERANCE = 1e-9

DEFAULT_LIMITER_DBFS, DEFAULT_LOWPASS_HZ = -1.0, 80.0
EXCURSION_WARN_RATIO, QTC_WARN, SENSITIVITY_WARN_DB = 0.9, 1.0, 4.0
TAME_SHELF_HZ, SHELF_Q = 40.0, 0.7071
MIXER_GAIN_DB = -6.03                                   # -6.02 for each of L and R would add up to just above 0 dB
CAPTURE_DEVICE, PLAYBACK_DEVICE = 'hw:CAPTURE_PLACEHOLDER', 'hw:PLAYBACK_PLACEHOLDER'

ENCLOSURES = ('sealed', 'ported')
HPF_TYPES = {'lr4': 'LinkwitzRileyHighpass', 'bw4': 'ButterworthHighpass'}
BOUNDARY_GAIN_DB = {                                    # (theoretical, practical), against free space
    'free_space': (0.0, 0.0), 'half_space_wall': (6.0, 5.0), 'quarter_space_wall_floor': (12.0, 9.0),
    'eighth_space_corner': (18.0, 12.0)}
BOUNDARY_MODELS = ('theoretical', 'practical')
SAMPLE_RATES = (44100, 48000, 88200, 96000, 176400, 192000)

# Usable numbers. Wider than the safety bounds, so that breaking one of those is a FAIL and not a wrong input.
NUMBERS = {
    'fs_hz': (5.0, 200.0, 'free-air resonance in Hz'), 'qts': (0.1, 1.5, 'total Q of the driver'),
    'qes': (0.1, 20.0, 'electrical Q (optional)'), 'qms': (0.2, 50.0, 'mechanical Q (optional)'),
    'vas_liters': (0.1, 2000.0, 'equivalent volume in liters'), 'sd_cm2': (10.0, 5000.0, 'cone area in cm2'),
    'xmax_mm': (0.1, 100.0, 'one-way linear excursion in mm'), 'pe_watts': (1.0, 10_000.0, 'rated RMS power in W'),
    're_ohm': (0.1, 64.0, 'DC resistance in ohm'),
    'sensitivity_db': (60.0, 115.0, 'dB at 1 W and 1 m in half space, instead of the calculated one'),
    'vb_liters': (1.0, 5000.0, 'net cabinet volume in liters'), 'fb_hz': (8.0, 150.0, 'port tuning in Hz'),
    'port_area_cm2': (1.0, 10_000.0, 'area of one port in cm2'), 'ql': (1.0, 100.0, 'leakage Q (default 7)'),
    'power_watts': (0.01, 20_000.0, 'power for the tables in W (default: pe_watts)'),
    'amp_watts': (1.0, 50_000.0, 'power of the amplifier at 0 dBFS in W (default: pe_watts)'),
    'subsonic_hpf_hz': (1.0, 200.0, 'corner of the subsonic high-pass in Hz'),
    'lowpass_hz': (30.0, 250.0, 'crossover low-pass in Hz (default 80)'),
    'trim_db': (-60.0, 60.0, 'level trim in dB, never above 0'),
    'room_tame_db': (-60.0, 60.0, 'low-shelf cut of the room gain in dB, never above 0'),
    'limiter_dbfs': (-200.0, 200.0, 'limiter ceiling, -12.0 to -0.1 dBFS'),
    'delay_ms': (-1000.0, 1000.0, 'delay of the subwoofer, 0 to 20 ms'),
    'play_minutes': (0.1, 100_000.0, 'length of a session, at most 240 min')}
CHOICES = {'enclosure': ENCLOSURES, 'placement': tuple(BOUNDARY_GAIN_DB), 'boundary_model': BOUNDARY_MODELS,
           'hpf_type': tuple(HPF_TYPES)}
WHOLE = {'port_count': (1, 8), 'samplerate': SAMPLE_RATES}
FIELDS = (*CHOICES, *NUMBERS, *WHOLE, 'port_flared')
REQUIRED = ('enclosure', 'fs_hz', 'qts', 'vas_liters', 'sd_cm2', 'xmax_mm', 'pe_watts', 're_ohm', 'vb_liters')
PORT_REQUIRED = ('fb_hz', 'port_area_cm2')
PORT_FIELDS = (*PORT_REQUIRED, 'port_count', 'port_flared', 'ql')
DEFAULTS = {'placement': 'half_space_wall', 'boundary_model': 'theoretical', 'hpf_type': 'lr4', 'trim_db': 0.0,
            'delay_ms': 0.0, 'play_minutes': PLAY_CAP_MIN, 'lowpass_hz': DEFAULT_LOWPASS_HZ, 'samplerate': 48000}
PORT_DEFAULTS = {'port_count': 1, 'port_flared': False, 'ql': DEFAULT_QL}

MAX_INPUT_BYTES, MAX_INPUT_DEPTH = 64 * 1024, 8
POINTS, DEFAULT_POINTS = (2, 200), 27

SAFETY_NOTE = ('Read-only: nothing was played or applied. The figures come from a small-signal model of data sheet '
               'values. Start quietly, and measure the impedance to confirm the tuning before using full power.')

_SUB_15 = {'enclosure': 'ported', 'fs_hz': 22.0, 'qts': 0.36, 'qms': 6.0, 'vas_liters': 180.0, 'sd_cm2': 830.0,
           'xmax_mm': 18.0, 'pe_watts': 500.0, 're_ohm': 3.4, 'vb_liters': 150.0, 'fb_hz': 24.0,
           'port_area_cm2': 325.0, 'port_count': 1, 'port_flared': True, 'placement': 'quarter_space_wall_floor',
           'subsonic_hpf_hz': 20.0, 'hpf_type': 'bw4', 'lowpass_hz': 80.0}
PRESETS = {
    'sealed_12in_garage_corner': {
        'description': '12 inch sealed subwoofer in the corner of a garage', 'expected': 'PASS',
        'enclosure': 'sealed', 'fs_hz': 25.0, 'qts': 0.40, 'qms': 6.0, 'vas_liters': 60.0, 'sd_cm2': 500.0,
        'xmax_mm': 16.0, 'pe_watts': 400.0, 're_ohm': 3.5, 'vb_liters': 30.0, 'placement': 'eighth_space_corner',
        'subsonic_hpf_hz': 20.0, 'hpf_type': 'bw4'},
    'ported_15in_24hz_workshop': {
        'description': '15 inch subwoofer tuned to 24 Hz for a workshop', 'expected': 'PASS', **_SUB_15},
    'ported_18in_pa_sub_35hz': {
        'description': '18 inch PA subwoofer tuned to 35 Hz', 'expected': 'PASS',
        'enclosure': 'ported', 'fs_hz': 32.0, 'qts': 0.32, 'qms': 7.0, 'vas_liters': 210.0, 'sd_cm2': 1200.0,
        'xmax_mm': 12.0, 'pe_watts': 800.0, 're_ohm': 5.2, 'vb_liters': 170.0, 'fb_hz': 35.0, 'port_area_cm2': 300.0,
        'port_count': 2, 'port_flared': True, 'subsonic_hpf_hz': 30.0, 'hpf_type': 'bw4', 'lowpass_hz': 100.0},
    'compact_8in_bench_sub': {
        'description': 'compact sealed 8 inch subwoofer under a workbench', 'expected': 'PASS',
        'enclosure': 'sealed', 'fs_hz': 34.0, 'qts': 0.45, 'qms': 5.0, 'vas_liters': 14.0, 'sd_cm2': 215.0,
        'xmax_mm': 10.0, 'pe_watts': 120.0, 're_ohm': 3.6, 'vb_liters': 12.0, 'placement': 'quarter_space_wall_floor',
        'subsonic_hpf_hz': 25.0, 'hpf_type': 'bw4', 'lowpass_hz': 100.0},
    'unprotected_ported_unload_fail': {
        'description': 'the 15 inch ported subwoofer without a subsonic high-pass', 'expected': 'FAIL',
        **_SUB_15, 'subsonic_hpf_hz': None},
    'over_excursion_xmax_fail': {
        'description': 'a protected ported subwoofer with too little Xmax for its power', 'expected': 'FAIL',
        **_SUB_15, 'xmax_mm': 6.0},
    'port_chuffing_velocity_warn': {
        'description': 'the 15 inch ported subwoofer with one 4 inch port', 'expected': 'WARN',
        **_SUB_15, 'port_area_cm2': 81.0},
    'positive_boost_rejected_fail': {
        'description': 'a sealed subwoofer with a boost of 6 dB asked for', 'expected': 'FAIL',
        'enclosure': 'sealed', 'fs_hz': 25.0, 'qts': 0.40, 'qms': 6.0, 'vas_liters': 60.0, 'sd_cm2': 500.0,
        'xmax_mm': 16.0, 'pe_watts': 400.0, 're_ohm': 3.5, 'vb_liters': 30.0, 'subsonic_hpf_hz': 20.0,
        'hpf_type': 'bw4', 'trim_db': 6.0},
}


class SubEnclosureError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message, self.code = message, code


def error_payload(error):
    """{'code', 'message'} of a SubEnclosureError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _number(value, field, low, high):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not low <= value <= high:     # NaN fails every comparison
        raise SubEnclosureError(f'{field}: must be a finite number from {low:g} to {high:g}')
    return float(value) + 0.0                                           # no -0.0


def _printable(name):
    """A name out of an input file, short and without control characters for the terminal."""
    return ''.join(char if char.isprintable() else '?' for char in ' '.join(str(name).split())[:40])


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise SubEnclosureError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _checked(field, value):
    if field in NUMBERS:
        return _number(value, field, *NUMBERS[field][:2])
    if field in CHOICES:
        return _choice(value, field, CHOICES[field])
    if field == 'port_flared':
        if type(value) is not bool:
            raise SubEnclosureError('port_flared: must be true or false')
    elif field == 'port_count':
        if type(value) is not int or not WHOLE[field][0] <= value <= WHOLE[field][1]:
            raise SubEnclosureError('port_count: must be a whole number from {} to {}'.format(*WHOLE[field]))
    elif type(value) is not int or value not in SAMPLE_RATES:
        raise SubEnclosureError(f"samplerate: must be one of {', '.join(map(str, SAMPLE_RATES))}")
    return value


def resolve_setup(preset=None, values=None):
    """The checked values of a setup: those of ``values`` over those of the preset over the defaults.

    None takes a value of the preset away.
    """
    given = {}
    if preset is not None:
        given = dict(PRESETS[_choice(preset, 'preset', PRESETS)])
        del given['description'], given['expected']
    if values is not None:
        if not isinstance(values, dict):
            raise SubEnclosureError('input: must be an object')
        for field in values:
            if field not in FIELDS:
                raise SubEnclosureError(f"{_printable(field)}: is not a known field", 'unknown_field')
        if preset is not None and {'qts', 'qes', 'qms'} & set(values):  # the Q values of a driver belong together
            given.pop('qes', None)
            given.pop('qms', None)
        given.update(values)
    given = {field: _checked(field, value) for field, value in given.items() if value is not None}
    missing = [field for field in REQUIRED if field not in given]
    if given.get('enclosure') == 'ported':
        missing += [field for field in PORT_REQUIRED if field not in given]
    if missing:
        raise SubEnclosureError(f"{missing[0]}: is missing; needed are {', '.join(missing)}", 'missing_parameter')
    if given['enclosure'] == 'sealed':
        extra = [field for field in PORT_FIELDS if field in given]
        if extra:
            raise SubEnclosureError(f'{extra[0]}: a sealed cabinet has no port')
    setup = {**DEFAULTS, **(PORT_DEFAULTS if given['enclosure'] == 'ported' else {}), **given}
    qts, qes, qms = setup['qts'], setup.get('qes'), setup.get('qms')
    for name, value in (('qes', qes), ('qms', qms)):
        if value is not None and value <= qts:
            raise SubEnclosureError(f'{name}: must be above qts')
    if qes and qms:
        if abs(qes * qms / (qes + qms) / qts - 1) > 0.1:
            raise SubEnclosureError(f'qts: does not match qes and qms, which give {qes * qms / (qes + qms):.3f}')
    elif qes:
        setup['qms'] = qts * qes / (qes - qts)
    else:
        setup['qms'] = qms or DEFAULT_QMS
        setup['qes'] = qts * setup['qms'] / (setup['qms'] - qts)
    setup.setdefault('power_watts', setup['pe_watts'])
    setup.setdefault('amp_watts', setup['pe_watts'])
    return setup


# ---- physics -------------------------------------------------------------------------------------
def sealed_f3(fc_hz, qtc):
    """The -3 dB frequency of a second-order high-pass."""
    b = 1 / qtc ** 2 - 2
    return fc_hz * math.sqrt((b + math.sqrt(b * b + 4)) / 2)


def highpass_gain(corner_hz, kind, freq_hz):
    """The gain of the 24 dB/octave subsonic high-pass; 1 without one."""
    if corner_hz is None:
        return 1.0
    ratio = (freq_hz / corner_hz) ** 4
    return ratio / (1 + ratio) if kind == 'lr4' else ratio / math.sqrt(1 + ratio * ratio)


def hpf_floor_hz(fb_hz):
    """The lowest subsonic high-pass that is allowed for a ported cabinet."""
    return max(HPF_FLOOR_HZ, HPF_FLOOR_RATIO * fb_hz)


def boundary_gain_db(placement, model='theoretical'):
    """The gain of the surfaces next to the subwoofer against free space."""
    gains = BOUNDARY_GAIN_DB[_choice(placement, 'placement', BOUNDARY_GAIN_DB)]
    return gains[BOUNDARY_MODELS.index(_choice(model, 'boundary_model', BOUNDARY_MODELS))]


def _db(value):
    return 20 * math.log10(max(value, 1e-15))


class Box:
    """The small-signal model of a driver in its cabinet, from a checked setup. See the module text for the formulas."""

    def __init__(self, setup):
        self.ported = setup['enclosure'] == 'ported'
        self.fs, self.qts, self.sd = setup['fs_hz'], setup['qts'], setup['sd_cm2'] * 1e-4
        vas, ws, re, qes = setup['vas_liters'] * 1e-3, 2 * math.pi * self.fs, setup['re_ohm'], setup['qes']
        self.cms = vas / (AIR_DENSITY * SOUND_SPEED_MPS ** 2 * self.sd ** 2)
        self.mms = 1 / (ws ** 2 * self.cms)
        self.bl = math.sqrt(ws * self.mms * re / qes)
        self.re = re
        self.eta0 = 4 * math.pi ** 2 * self.fs ** 3 * vas / (SOUND_SPEED_MPS ** 3 * qes)
        self.model_sensitivity_db = HALF_SPACE_DB_AT_1W + 10 * math.log10(self.eta0)
        self.sensitivity_db = setup.get('sensitivity_db', self.model_sensitivity_db)
        self.alpha = setup['vas_liters'] / setup['vb_liters']
        rise = math.sqrt(1 + self.alpha)
        self.fc, self.qtc = self.fs * rise, self.qts * rise             # of the closed cabinet
        if self.ported:
            self.fb, self.ql = setup['fb_hz'], setup['ql']
            self.h = h = self.fb / self.fs
            self.vb = setup['vb_liters'] * 1e-3
            self.port_one = setup['port_area_cm2'] * 1e-4
            self.port_count, self.flared = setup['port_count'], setup['port_flared']
            self.port_area = self.port_one * self.port_count
            self.f0 = self.fs
            self.poly = (h * h, h * h / self.qts + h / self.ql,
                         self.alpha + 1 + h * h + h / (self.qts * self.ql), 1 / self.qts + h / self.ql, 1.0)
            self.rest = 1.0                                             # static excursion against that in free air
        else:
            self.f0, self.poly, self.rest = self.fc, (1.0, 1 / self.qtc, 1.0), 1 / (1 + self.alpha)
        self.order = len(self.poly) - 1

    def _s(self, freq_hz):
        return 1j * freq_hz / self.f0

    def _denominator(self, s):
        return sum(value * s ** power for power, value in enumerate(self.poly))

    def _vent(self, s):
        """N of a ported cabinet; 1 for a sealed one."""
        return s * s + s * self.h / self.ql + self.h ** 2 if self.ported else 1.0

    def response(self, freq_hz):
        """The complex response, relative to the level far above the bass."""
        s = self._s(freq_hz)
        return s ** self.order / self._denominator(s)

    def response_db(self, freq_hz):
        return _db(abs(self.response(freq_hz)))

    def phase_deg(self, freq_hz):
        """Continuous: from 180 degrees (sealed) or 360 (ported) at 0 Hz down to 0 far above the bass."""
        value = self._denominator(self._s(freq_hz))
        turned = math.degrees(math.atan2(value.imag, value.real)) % 360     # rises steadily from 0, never past 360
        return 90 * self.order - turned

    def group_delay_ms(self, freq_hz):
        s = self._s(freq_hz)
        slope = sum(power * value * s ** (power - 1) for power, value in enumerate(self.poly) if power)
        return 1000 * (slope / self._denominator(s)).real / (2 * math.pi * self.f0)

    def static_excursion_mm(self, watts):
        """X0: one-way peak in free air at 0 Hz."""
        return 1000 * math.sqrt(2 * watts * self.re) * self.bl * self.cms / self.re

    def excursion_mm(self, freq_hz, watts):
        """One-way peak excursion for ``watts`` at the driver."""
        s = self._s(freq_hz)
        return self.static_excursion_mm(watts) * self.rest * abs(self._vent(s) / self._denominator(s))

    def port_ratio(self, freq_hz):
        """|U_port / U_cone|."""
        return self.h ** 2 / abs(self._vent(self._s(freq_hz)))

    def port_velocity_mps(self, freq_hz, watts):
        """Peak air velocity in the port; None for a sealed cabinet."""
        if not self.ported:
            return None
        cone = self.sd * 2 * math.pi * freq_hz * self.excursion_mm(freq_hz, watts) / 1000
        return cone * self.port_ratio(freq_hz) / self.port_area

    def spl_db(self, freq_hz, watts, boundary_db=0.0):
        """At 1 m, for ``watts`` at the driver and a boundary gain against free space."""
        return (self.sensitivity_db + FREE_SPACE_DB + boundary_db + self.response_db(freq_hz)
                + 10 * math.log10(max(watts, 1e-30)))

    def _far_above_hz(self):
        """A frequency where the response is flat, also for a tiny cabinet or a tuning far above the driver."""
        return 20 * max(self.fs, self.fc, self.fb if self.ported else 0.0)

    def f3_hz(self):
        if not self.ported:
            return sealed_f3(self.fc, self.qtc)
        limit, high, step = math.sqrt(0.5), self._far_above_hz(), 2 ** (1 / 48)
        while abs(self.response(high / step)) > limit:                  # ends: the response falls to 0 at 0 Hz
            high /= step
        low = high / step
        for _ in range(50):
            middle = math.sqrt(low * high)
            if abs(self.response(middle)) > limit:
                high = middle
            else:
                low = middle
        return high

    def peak_db(self):
        """The highest level of the response; 0 or more, because it ends at 0 dB."""
        return max(0.0, _db(_peak(lambda f: abs(self.response(f)), 0.2 * self.fs, self._far_above_hz())[1]))

    def port_length_mm(self):
        """The length of each port that gives the tuning, less the end correction; 0 or less cannot be built."""
        correction = (2 * 0.85 if self.flared else 2 * 0.732) * math.sqrt(self.port_one / math.pi)
        return 1000 * (self.port_area * SOUND_SPEED_MPS ** 2 / ((2 * math.pi * self.fb) ** 2 * self.vb) - correction)


def classify_alignment(h, qts, peak_db):
    """(name, reason) of a ported cabinet by the rules in the module text."""
    quasi = 0.42 * qts ** -0.9
    if peak_db >= 3:
        return 'boombox', f'the response has a peak of {peak_db:.1f} dB'
    if h < 0.95:
        return 'EBS', f'tuned below the driver, h = {h:.2f}'
    if h <= 1.05:
        return 'SBB4', f'tuned to the driver, h = {h:.2f}'
    if h >= math.sqrt(quasi):
        return 'QB3', f'h = {h:.2f} is near or above the {quasi:.2f} of a QB3 for this Qts'
    return 'SC4', f'h = {h:.2f} is between that of an SBB4 (1) and of a QB3 ({quasi:.2f})'


def log_frequencies(points=DEFAULT_POINTS, low=BAND_HZ[0], high=BAND_HZ[1]):
    """Frequencies with the same ratio between neighbors, with exact ends."""
    if type(points) is not int or not POINTS[0] <= points <= POINTS[1]:
        raise SubEnclosureError('points: must be a whole number from {} to {}'.format(*POINTS))
    return _log_grid(points - 1, low, high)


def _log_grid(steps, low, high):
    return [low, *(low * (high / low) ** (step / steps) for step in range(1, steps)), high]


def _peak(measure, low=BAND_HZ[0], high=BAND_HZ[1]):
    """(frequency, value) of the maximum: a dense scan, then ever closer around the best point."""
    best = low
    for steps in (SCAN_STEPS, 16, 16, 16):
        grid = _log_grid(steps, low, high)
        index = max(range(len(grid)), key=lambda item: measure(grid[item]))
        best, low, high = grid[index], grid[max(index - 1, 0)], grid[min(index + 1, steps)]
    return best, measure(best)


# ---- DSP -----------------------------------------------------------------------------------------
def room_tame_db(placement):
    """The cut for the room gain: what surfaces really add beyond the half space of a data sheet. Never above 0."""
    half = boundary_gain_db('half_space_wall', 'practical')
    return min(0.0, half - boundary_gain_db(placement, 'practical'))


def thermal_ceiling_db(pe_watts, amp_watts):
    """The highest limiter ceiling that keeps a sine wave within Pe, rounded down to 0.1 dB."""
    return min(0.0, math.floor(100 * math.log10(pe_watts / amp_watts) + 1e-6) / 10)


def limiter_ceiling_dbfs(pe_watts, amp_watts):
    """The ceiling that is recommended: inside -12.0 to -0.1 dBFS."""
    return max(LIMITER_DBFS[0], min(DEFAULT_LIMITER_DBFS, thermal_ceiling_db(pe_watts, amp_watts)))


def _dsp_values(setup):
    """What goes into the configuration, with the calculated values for those that are not given."""
    return {'subsonic_hpf_hz': setup.get('subsonic_hpf_hz'), 'hpf_type': setup['hpf_type'],
            'lowpass_hz': setup['lowpass_hz'], 'trim_db': setup['trim_db'],
            'room_tame_db': setup.get('room_tame_db', room_tame_db(setup['placement'])),
            'limiter_dbfs': setup.get('limiter_dbfs', limiter_ceiling_dbfs(setup['pe_watts'], setup['amp_watts'])),
            'delay_ms': setup['delay_ms'], 'samplerate': setup['samplerate']}


def build_config(dsp):
    """The CamillaDSP 4.1 configuration of the subwoofer channel, as a dict. The limiter is always the last filter."""
    filters = {}
    if dsp['subsonic_hpf_hz'] is not None:
        filters['subsonic_highpass'] = {'type': 'BiquadCombo', 'parameters': {
            'type': HPF_TYPES[dsp['hpf_type']], 'freq': dsp['subsonic_hpf_hz'], 'order': 4}}
    filters['crossover_lowpass'] = {'type': 'BiquadCombo', 'parameters': {
        'type': 'LinkwitzRileyLowpass', 'freq': dsp['lowpass_hz'], 'order': 4}}
    if dsp['room_tame_db']:
        filters['room_gain_tame'] = {'type': 'Biquad', 'parameters': {
            'type': 'Lowshelf', 'freq': TAME_SHELF_HZ, 'q': SHELF_Q, 'gain': dsp['room_tame_db']}}
    filters['sub_trim'] = {'type': 'Gain', 'parameters': {'gain': dsp['trim_db'], 'inverted': False, 'mute': False}}
    filters['sub_delay'] = {'type': 'Delay', 'parameters': {'delay': dsp['delay_ms'], 'unit': 'ms'}}
    filters['safety_limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': dsp['limiter_dbfs'], 'soft_clip': True}}

    def device(name, channels):
        return {'type': 'Alsa', 'channels': channels, 'device': name, 'format': 'S32_LE'}

    return {
        'devices': {'samplerate': dsp['samplerate'], 'chunksize': 1024, 'capture': device(CAPTURE_DEVICE, 2),
                    'playback': device(PLAYBACK_DEVICE, 1)},
        'filters': filters,
        'mixers': {'stereo_to_sub': {
            'channels': {'in': 2, 'out': 1}, 'labels': ['sub'],
            'mapping': [{'dest': 0, 'sources': [{'channel': 0, 'gain': MIXER_GAIN_DB},
                                                {'channel': 1, 'gain': MIXER_GAIN_DB}]}]}},
        'pipeline': [{'type': 'Mixer', 'name': 'stereo_to_sub'},
                     {'type': 'Filter', 'channels': [0], 'names': list(filters)}]}


def _scalar(value):
    return json.dumps(value, allow_nan=False)       # numbers, true, false and quoted text are the same in YAML


def _yaml_lines(value, indent):
    pad = ' ' * indent
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, (dict, list)) and not _flat(item):
                yield f'{pad}{key}:'
                yield from _yaml_lines(item, indent + 2)
            else:
                yield f'{pad}{key}: {_inline(item)}'
    else:
        for item in value:
            first, *others = _yaml_lines(item, indent + 2)
            yield f'{pad}- {first.lstrip()}'
            yield from others


def _flat(value):
    return isinstance(value, list) and not any(isinstance(item, (dict, list)) for item in value)


def _inline(value):
    return f"[{', '.join(map(_scalar, value))}]" if isinstance(value, list) else _scalar(value)


def to_yaml(config, comments=()):
    """A configuration of ``build_config`` as YAML text."""
    return '\n'.join([*(f'# {line}' for line in comments), *_yaml_lines(config, 0)]) + '\n'


def _lint(config, box):
    options = {'ported_sub_channels': [0], 'port_tuning_hz': box.fb} if box.ported else {}
    return dsp_linter.lint_dsp_config(config, max_gain_db=MAX_GAIN_DB, **options)


# ---- judgement -----------------------------------------------------------------------------------
def _finding(code, severity, message, advice=None):
    return {'code': code, 'severity': severity, 'message': message, 'recommendation': advice}


def _judge_dsp(setup, dsp):
    """The findings for the values of the DSP that break a safety bound."""
    for name in ('trim_db', 'room_tame_db'):
        if dsp[name] > MAX_GAIN_DB:
            yield _finding('POSITIVE_BOOST_REJECTED_FAIL', 'FAIL', f'{name} is {dsp[name]:+g} dB. Only cuts are '
                           'allowed: a boost takes excursion and heat that the driver does not have.',
                           f'Set {name} to 0 dB or below.')
    ceiling, most = dsp['limiter_dbfs'], thermal_ceiling_db(setup['pe_watts'], setup['amp_watts'])
    if not LIMITER_DBFS[0] <= ceiling <= LIMITER_DBFS[1]:
        yield _finding('LIMITER_OUT_OF_BOUNDS_FAIL', 'FAIL', f'The limiter is at {ceiling:g} dBFS, outside '
                       f'{LIMITER_DBFS[0]:g} to {LIMITER_DBFS[1]:g} dBFS.',
                       f"Set it to {limiter_ceiling_dbfs(setup['pe_watts'], setup['amp_watts']):g} dBFS.")
    elif ceiling > most + TOLERANCE:
        yield _finding('LIMITER_ABOVE_THERMAL_FAIL', 'FAIL', f'With the limiter at {ceiling:g} dBFS the amplifier of '
                       f"{setup['amp_watts']:g} W gives more than the {setup['pe_watts']:g} W of the driver.",
                       f'Set the limiter to {most:g} dBFS.' if most >= LIMITER_DBFS[0] else
                       'No allowed ceiling is low enough. Turn the gain of the amplifier down, or use a smaller one.')
    if not DELAY_MS[0] <= dsp['delay_ms'] <= DELAY_MS[1]:
        yield _finding('DELAY_OUT_OF_BOUNDS_FAIL', 'FAIL', f"The delay is {dsp['delay_ms']:g} ms, outside "
                       f'{DELAY_MS[0]:g} to {DELAY_MS[1]:g} ms.', 'If the subwoofer is late, delay the main speakers.')
    if setup['play_minutes'] > PLAY_CAP_MIN:
        yield _finding('PLAY_CAP_EXCEEDED_FAIL', 'FAIL', f"The session lasts {setup['play_minutes']:g} min, more than "
                       f'the 4-hour cap of {PLAY_CAP_MIN:g} min.', f'Stop after {PLAY_CAP_MIN:g} min.')
    if setup['power_watts'] > setup['pe_watts']:
        yield _finding('THERMAL_POWER_FAIL', 'FAIL', f"{setup['power_watts']:g} W are more than the rated "
                       f"{setup['pe_watts']:g} W.", 'Stay within the rated power of the driver.')
    corner = dsp['subsonic_hpf_hz']
    if corner is not None and corner >= dsp['lowpass_hz']:
        yield _finding('CROSSOVER_BELOW_HPF_FAIL', 'FAIL', f"The low-pass at {dsp['lowpass_hz']:g} Hz is not above the "
                       f'high-pass at {corner:g} Hz, so nothing is left to play.', 'Move the crossover up.')


def _judge_hpf(box, dsp):
    if not box.ported:
        return
    corner, floor = dsp['subsonic_hpf_hz'], hpf_floor_hz(box.fb)
    if corner is None or corner < floor - TOLERANCE:
        state = 'no subsonic high-pass' if corner is None else f'a subsonic high-pass at only {corner:g} Hz'
        yield _finding('UNPROTECTED_PORTED_SUB_FAIL', 'FAIL', f'The ported cabinet has {state}. Below {box.fb:g} Hz '
                       'nothing holds the cone.', f'Set a 24 dB/octave high-pass at {_up(floor):g} Hz or above.')
    else:
        yield _finding('SUBSONIC_HPF_OK', 'PASS', f'The subsonic high-pass at {corner:g} Hz is not below the floor of '
                       f'{floor:.4g} Hz.')


def _up(value):
    return math.ceil(value * 10 - 1e-6) / 10


def recommended_hpf_hz(box, setup):
    """The lowest corner, in steps of 0.5 Hz from the floor, that keeps the cone within Xmax at Pe, or None."""
    corner = _up(hpf_floor_hz(box.fb)) if box.ported else 10.0
    grid = _log_grid(SCAN_STEPS, *BAND_HZ)
    points = [(freq, box.excursion_mm(freq, setup['pe_watts'])) for freq in grid]
    while corner < setup['lowpass_hz']:
        if max(x * highpass_gain(corner, setup['hpf_type'], freq) for freq, x in points) <= 0.999 * setup['xmax_mm']:
            return corner
        corner += 0.5
    return None


def _judge_excursion(box, setup, freq, peak, watts):
    xmax = setup['xmax_mm']
    text = f'At {watts:g} W the cone moves {peak:.2f} mm at {freq:.1f} Hz, {100 * peak / xmax:.0f} % of Xmax'
    if peak > xmax * (1 + TOLERANCE):
        corner = recommended_hpf_hz(box, setup)
        fits = math.floor(10 * watts * (xmax / peak) ** 2) / 10
        limit = (f' the power to {fits:g} W and state that as pe_watts.' if fits >= NUMBERS['pe_watts'][0] else
                 'ing the power does not help: even 1 W is too much. Use a driver with more Xmax.')
        return _finding('OVER_EXCURSION_XMAX_FAIL', 'FAIL', f'{text}.',
                        (f"Set the {setup['hpf_type']} high-pass to {corner:g} Hz, or limit" if corner else 'Limit')
                        + limit)
    if peak > EXCURSION_WARN_RATIO * xmax:
        return _finding('EXCURSION_MARGIN_WARN', 'WARN', f'{text}. Little is left.', 'Leave 10 % for real drivers.')
    return _finding('EXCURSION_OK', 'PASS', f'{text}.')


def _judge_port(box, freq, peak, watts):
    mach = peak / SOUND_SPEED_MPS
    text = f'At {watts:g} W the air in the port reaches {peak:.1f} m/s (Mach {mach:.3f}) at {freq:.1f} Hz'
    if peak > PORT_WARN_MPS or mach > PORT_WARN_MACH:
        area = math.ceil(1e4 * box.port_area * peak / PORT_LIMIT_MPS)
        yield _finding('PORT_CHUFFING_VELOCITY_WARN', 'WARN', f'{text}. Above {PORT_WARN_MPS:g} m/s (Mach '
                       f'{PORT_WARN_MACH:g}) it can be heard.', f'Use at least {area} cm2 of port in all, and make '
                       'the port longer to keep the tuning.')
    else:
        yield _finding('PORT_VELOCITY_OK', 'PASS', f'{text}.')
    if box.port_length_mm() <= 0:
        yield _finding('PORT_LENGTH_WARN', 'WARN', f'This port is too small for {box.fb:g} Hz: it would have no '
                       'length.', 'Use more port area.')


def _judge_model(box, setup):
    if not box.ported and box.qtc > QTC_WARN:
        yield _finding('HIGH_QTC_WARN', 'WARN', f'Qtc is {box.qtc:.2f}: the bass booms.', 'Use a larger cabinet.')
    gap = box.sensitivity_db - box.model_sensitivity_db
    if abs(gap) > SENSITIVITY_WARN_DB:
        yield _finding('SENSITIVITY_MISMATCH_WARN', 'WARN', f'The stated sensitivity is {gap:+.1f} dB from the '
                       f'{box.model_sensitivity_db:.1f} dB that the driver values give.', 'Check the driver values. '
                       'A sensitivity at 2.83 V is not one at 1 W.')


def clean_limit(box, setup, freq_hz):
    """(most clean SPL, limiting factor, {factor: watts at the driver}) at one frequency."""
    hpf = highpass_gain(setup.get('subsonic_hpf_hz'), setup['hpf_type'], freq_hz)
    pe = setup['pe_watts']
    powers = {'thermal_Pe': pe * hpf ** 2,
              'mechanical_Xmax': pe * (setup['xmax_mm'] / box.excursion_mm(freq_hz, pe)) ** 2}
    if box.ported:
        powers['port_velocity_limit'] = pe * (PORT_LIMIT_MPS / box.port_velocity_mps(freq_hz, pe)) ** 2
    factor = min(powers, key=powers.get)
    gain = boundary_gain_db(setup['placement'], setup['boundary_model'])
    return box.spl_db(freq_hz, powers[factor], gain), factor, powers


def _tidy(value, digits=3):
    return None if value is None else round(value, digits) + 0.0


def frequency_table(box, setup, points=DEFAULT_POINTS):
    """One row per frequency. Response, phase and group delay are those of the cabinet alone; excursion and air velocity
    are behind the subsonic high-pass, at ``power_watts``."""
    rows, watts = [], setup['power_watts']
    for freq in log_frequencies(points):
        hpf = highpass_gain(setup.get('subsonic_hpf_hz'), setup['hpf_type'], freq)
        air = box.port_velocity_mps(freq, watts)
        spl, factor, _ = clean_limit(box, setup, freq)
        rows.append({
            'freq_hz': _tidy(freq), 'response_db': _tidy(box.response_db(freq)), 'hpf_db': _tidy(_db(hpf)),
            'phase_deg': _tidy(box.phase_deg(freq)), 'group_delay_ms': _tidy(box.group_delay_ms(freq)),
            'excursion_unfiltered_mm': _tidy(box.excursion_mm(freq, watts), 4),
            'excursion_mm': _tidy(box.excursion_mm(freq, watts) * hpf, 4),
            'port_velocity_mps': None if air is None else _tidy(air * hpf),
            'max_clean_spl_db': _tidy(spl), 'limited_by': factor})
    return rows


def analyze(preset=None, values=None, points=DEFAULT_POINTS):
    """Judge one subwoofer and return a JSON-ready report. Raises SubEnclosureError for values that are not usable.

    ``values`` are the names in ``FIELDS``; they replace those of the preset. ``status`` is the worst severity of all
    findings. ``config`` and ``camilladsp_yaml`` are None unless every safety check passed.
    """
    setup = resolve_setup(preset, values)
    log_frequencies(points)
    box, dsp = Box(setup), _dsp_values(setup)
    corner, kind = dsp['subsonic_hpf_hz'], dsp['hpf_type']
    worst = max(setup['pe_watts'], setup['power_watts'])                # never less than the rated power
    x_freq, x_peak = _peak(lambda f: box.excursion_mm(f, worst) * highpass_gain(corner, kind, f))
    raw_freq, raw_peak = _peak(lambda f: box.excursion_mm(f, worst))
    findings = [*_judge_dsp(setup, dsp), *_judge_hpf(box, dsp), _judge_excursion(box, setup, x_freq, x_peak, worst)]
    system = {'alpha': _tidy(box.alpha, 4), 'f3_hz': _tidy(box.f3_hz()), 'response_peak_db': _tidy(box.peak_db())}
    port = None
    if box.ported:
        v_freq, v_peak = _peak(lambda f: box.port_velocity_mps(f, worst) * highpass_gain(corner, kind, f))
        findings += _judge_port(box, v_freq, v_peak, worst)
        name, reason = classify_alignment(box.h, box.qts, box.peak_db())
        system.update(tuning_ratio_h=_tidy(box.h, 4), alignment=name, alignment_reason=reason, ql=box.ql)
        port = {'area_total_cm2': _tidy(box.port_area * 1e4), 'length_each_mm': _tidy(box.port_length_mm(), 1),
                'peak_velocity_mps': _tidy(v_peak), 'peak_mach': _tidy(v_peak / SOUND_SPEED_MPS, 5),
                'peak_freq_hz': _tidy(v_freq), 'warn_above_mps': PORT_LIMIT_MPS}
    else:
        system.update(fc_hz=_tidy(box.fc), qtc=_tidy(box.qtc, 4))
    findings += _judge_model(box, setup)

    config = text = lint = None
    if not any(item['severity'] == 'FAIL' for item in findings):
        config = build_config(dsp)
        checked = _lint(config, box)
        lint = {'verdict': checked['verdict'], 'violations': checked['violations'], 'warnings': checked['warnings'],
                'peak_gain_db': max((item['peak_gain_db'] for item in checked['channels']), default=None)}
        if not checked['ok']:
            findings.append(_finding('DSP_LINT_FAIL', 'FAIL', 'The linter refuses the configuration: '
                                     + ' '.join(checked['violations']), 'Correct the values it names.'))
            config = None
        else:
            findings.append(_finding('DSP_LINT_OK', 'PASS', 'The CamillaDSP configuration passes dsp_linter.'))
            text = to_yaml(config, (
                'Subwoofer channel, from garage_audio.sub_enclosure_engine. Replace both device names, and set the',
                'format and channel counts of your interface. Cut-only: do not add a boost. Keep the limiter last.',
                *(f"WARN {item['code']}: {item['message']}" for item in findings if item['severity'] == 'WARN')))
    severities = {item['severity'] for item in findings}
    status = next(level for level in ('FAIL', 'WARN', 'PASS') if level in severities)
    placement = setup['placement']
    return {
        'schema_version': SCHEMA_VERSION, 'kind': 'sub_enclosure_analysis', 'applied': False,
        'live_sound_changed': False, 'ok': status != 'FAIL', 'status': status, 'preset': preset, 'inputs': setup,
        'driver': {'cms_mm_per_n': _tidy(box.cms * 1000, 5), 'mms_g': _tidy(box.mms * 1000), 'bl_tm': _tidy(box.bl),
                   'eta0_percent': _tidy(box.eta0 * 100, 4), 'sensitivity_db': _tidy(box.sensitivity_db),
                   'sensitivity_source': 'stated' if 'sensitivity_db' in setup else 'calculated'},
        'system': system,
        'excursion': {'power_watts': worst, 'peak_mm': _tidy(x_peak, 4), 'peak_freq_hz': _tidy(x_freq),
                      'unfiltered_peak_mm': _tidy(raw_peak, 4), 'unfiltered_peak_freq_hz': _tidy(raw_freq),
                      'xmax_mm': setup['xmax_mm'], 'xmax_percent': _tidy(100 * x_peak / setup['xmax_mm'], 2)},
        'port': port,
        'boundary': {'placement': placement, 'theoretical_db': boundary_gain_db(placement),
                     'practical_db': boundary_gain_db(placement, 'practical'), 'used': setup['boundary_model']},
        'protection': {**dsp, 'hpf_floor_hz': _tidy(hpf_floor_hz(box.fb)) if box.ported else None,
                       'play_cap_minutes': PLAY_CAP_MIN},
        'table': frequency_table(box, setup, points), 'findings': findings, 'lint': lint, 'config': config,
        'camilladsp_yaml': text, 'safety_note': SAFETY_NOTE}


def excursion_report(preset=None, values=None, points=DEFAULT_POINTS):
    """The excursion behind the high-pass at 1 W and at 1/4, 1/2 and all of the rated power, with the same verdict."""
    report = analyze(preset, values, points)
    box, setup = Box(report['inputs']), report['inputs']
    powers = sorted({1.0, setup['pe_watts'] / 4, setup['pe_watts'] / 2, setup['pe_watts'], setup['power_watts']})
    rows = []
    for freq in log_frequencies(points):
        hpf = highpass_gain(setup.get('subsonic_hpf_hz'), setup['hpf_type'], freq)
        rows.append({'freq_hz': _tidy(freq),
                     'excursion_mm': [_tidy(hpf * box.excursion_mm(freq, watts), 4) for watts in powers],
                     'unfiltered_mm': _tidy(box.excursion_mm(freq, setup['pe_watts']), 4)})
    kept = ('schema_version', 'applied', 'live_sound_changed', 'ok', 'status', 'preset', 'inputs', 'excursion',
            'findings', 'safety_note')
    return {'kind': 'sub_enclosure_excursion', **{key: report[key] for key in kept}, 'powers_watts': powers,
            'table': rows}


def yaml_report(preset=None, values=None):
    """The configuration with its verdict; ``camilladsp_yaml`` is None if a safety check failed."""
    report = analyze(preset, values)
    kept = ('schema_version', 'applied', 'live_sound_changed', 'ok', 'status', 'preset', 'protection', 'findings',
            'lint', 'config', 'camilladsp_yaml', 'safety_note')
    return {'kind': 'sub_enclosure_config', **{key: report[key] for key in kept}}


def list_presets():
    """The values of all presets by name."""
    return {name: dict(values) for name, values in PRESETS.items()}


# ---- input file ----------------------------------------------------------------------------------
def _depth(data):
    """How deep the brackets outside of strings are nested. Works on text that is no valid JSON too."""
    depth = most = 0
    quoted = escaped = False
    for char in data:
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
            most = max(most, depth)
        elif char in ']}':
            depth -= 1
    return most


def _no_constant(name):
    raise SubEnclosureError(f'--input: {name} is not a finite number', 'invalid_file')


def _unique(pairs):
    found = {}
    for key, value in pairs:
        if key in found:
            raise SubEnclosureError('--input: has a field twice', 'invalid_file')
        found[key] = value
    return found


def parse_input(data):
    """The object in the bytes of a JSON file, within the limits of size and depth."""
    if len(data) > MAX_INPUT_BYTES:
        raise SubEnclosureError(f'--input: larger than {MAX_INPUT_BYTES} bytes', 'invalid_file')
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        raise SubEnclosureError('--input: not UTF-8 text', 'invalid_file') from None
    if _depth(text) > MAX_INPUT_DEPTH:
        raise SubEnclosureError(f'--input: nested deeper than {MAX_INPUT_DEPTH} levels', 'invalid_file')
    try:
        value = json.loads(text, parse_constant=_no_constant, object_pairs_hook=_unique)
    except SubEnclosureError:
        raise
    except (ValueError, RecursionError):
        raise SubEnclosureError('--input: not valid JSON', 'invalid_file') from None
    if not isinstance(value, dict):
        raise SubEnclosureError('--input: must be a JSON object', 'invalid_file')
    return value


def read_input(path):
    """The object in a regular JSON file, or on the standard input for ``-``."""
    try:
        if path == '-':
            if sys.stdin is None:                   # started with a closed stdin
                raise SubEnclosureError('--input: the standard input is closed', 'file_unreadable')
            return parse_input(sys.stdin.buffer.read(MAX_INPUT_BYTES + 1))
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise SubEnclosureError('--input: not a regular file', 'file_unreadable')
            data = stream.read(MAX_INPUT_BYTES + 1)
    except OSError as error:
        raise SubEnclosureError(f"--input: {error.strerror or 'cannot be read'}", 'file_unreadable') from None
    except SubEnclosureError:
        raise
    except ValueError:                              # a null byte in the path
        raise SubEnclosureError('--input: not a usable path', 'invalid_file') from None
    return parse_input(data)


# ---- command line --------------------------------------------------------------------------------
def _findings_text(report):
    for item in report['findings']:
        yield f"  [{item['severity']}] {item['code']}: {item['message']}"
        if item['recommendation']:
            yield f"         {item['recommendation']}"


def _title(report):
    return f"Subwoofer enclosure{' ' + report['preset'] if report['preset'] else ''}: {report['status']}"


def _analysis_text(report):
    system, moved, port, dsp = report['system'], report['excursion'], report['port'], report['protection']
    corner = dsp['subsonic_hpf_hz']
    box = (f"Fc {system['fc_hz']:.1f} Hz, Qtc {system['qtc']:.3f}" if port is None else
           f"h {system['tuning_ratio_h']:.3f}, {system['alignment']} ({system['alignment_reason']})")
    lines = [_title(report), f"  Cabinet        {report['inputs']['enclosure']}, alpha {system['alpha']:.3f}, {box}",
             f"  F3             {system['f3_hz']:.1f} Hz",
             f"  Excursion      {moved['peak_mm']:.2f} mm at {moved['peak_freq_hz']:.1f} Hz and "
             f"{moved['power_watts']:g} W, {moved['xmax_percent']:.0f} % of Xmax "
             f"({moved['unfiltered_peak_mm']:.2f} mm without high-pass)"]
    if port is not None:
        lines.append(f"  Port           {port['peak_velocity_mps']:.1f} m/s (Mach {port['peak_mach']:.3f}) at "
                     f"{port['peak_freq_hz']:.1f} Hz, {port['length_each_mm']:.0f} mm long")
    lines += [f"  Boundary gain  +{report['boundary']['theoretical_db']:g} dB in theory, "
              f"+{report['boundary']['practical_db']:g} dB in practice ({report['boundary']['placement']}); "
              f"max SPL is {report['boundary']['used']}",
              '  Protection     ' + ('no high-pass' if corner is None else f"high-pass {corner:g} Hz {dsp['hpf_type']}")
              + f", low-pass {dsp['lowpass_hz']:g} Hz, limiter {dsp['limiter_dbfs']:g} dBFS, room gain "
              f"{dsp['room_tame_db']:g} dB, trim {dsp['trim_db']:g} dB",
              '       Hz  resp dB   hpf dB    phase    gd ms     X mm  port m/s  max SPL  limited by']
    for row in report['table']:
        air = '-' if row['port_velocity_mps'] is None else f"{row['port_velocity_mps']:.2f}"
        lines.append(f"  {row['freq_hz']:>7.2f} {row['response_db']:>8.2f} {row['hpf_db']:>8.2f} "
                     f"{row['phase_deg']:>8.1f} {row['group_delay_ms']:>8.2f} {row['excursion_mm']:>8.3f} {air:>9} "
                     f"{row['max_clean_spl_db']:>8.1f}  {row['limited_by']}")
    return '\n'.join([*lines, 'Checks:', *_findings_text(report), report['safety_note']])


def _excursion_text(report):
    lines = [_title(report), '  Excursion in mm, one-way peak, behind the subsonic high-pass',
             '       Hz ' + ''.join(f'{f"{watts:g} W":>10}' for watts in report['powers_watts']) + '  no filter']
    lines += [f"  {row['freq_hz']:>7.2f} " + ''.join(f'{value:>10.3f}' for value in row['excursion_mm'])
              + f"{row['unfiltered_mm']:>11.3f}" for row in report['table']]
    return '\n'.join([*lines, f"  Xmax is {report['excursion']['xmax_mm']:g} mm; no filter is at the rated power.",
                      'Checks:', *_findings_text(report), report['safety_note']])


def _yaml_text(report):
    """Valid YAML in every case: without a configuration there are only comments."""
    if report['camilladsp_yaml'] is not None:
        return report['camilladsp_yaml'].rstrip('\n')
    return '\n'.join(f'# {line}' for line in (f'{_title(report)}. No configuration is given.', *_findings_text(report)))


def _presets_text(rows):
    return '\n'.join(['Presets:', *(f"  {name:<32} {row.get('status', row['expected'])}  {row['description']}"
                                    for name, row in rows.items())])


def _emit(text):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    try:
        print(text, flush=True)                     # does nothing if sys.stdout is None, as with a closed stdout
    except BrokenPipeError:
        _mute(sys.stdout)
    except OSError as error:                        # a full disk: the output is incomplete, so there is no verdict
        _mute(sys.stdout)
        _complain(f"cannot write the output: {error.strerror or 'unknown error'}")
        sys.exit(2)


def _complain(message):
    """One line on stderr. Without a reader there, the exit status still counts."""
    if sys.stderr is not None:                      # print would take stdout instead
        try:
            print(f'error: {message}', file=sys.stderr, flush=True)
        except OSError:
            _mute(sys.stderr)


def _mute(stream):
    """Send what is left in a broken stream to nowhere, for the flush of the interpreter at its end."""
    sink = os.open(os.devnull, os.O_WRONLY)
    os.dup2(sink, stream.fileno())
    os.close(sink)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _complain(' '.join(message.split()))
        self.exit(2)

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


def _add_fields(parser):
    parser.add_argument('--input', metavar='FILE', help='JSON object with the fields below (names with _); - is stdin')
    group = parser.add_argument_group('fields', 'These replace the values of --input, and those the ones of --preset.')
    for name, allowed in CHOICES.items():
        group.add_argument('--' + name.replace('_', '-'), dest=name, metavar='NAME', default=argparse.SUPPRESS,
                           help=', '.join(allowed))
    for name, (_, _, text) in NUMBERS.items():
        group.add_argument('--' + name.replace('_', '-'), dest=name, type=float, metavar='N',
                           default=argparse.SUPPRESS, help=text)
    group.add_argument('--port-count', type=int, metavar='N', default=argparse.SUPPRESS, help='equal ports (default 1)')
    group.add_argument('--port-flared', action='store_true', default=argparse.SUPPRESS, help='both ends are flared')
    group.add_argument('--samplerate', type=int, metavar='N', default=argparse.SUPPRESS,
                       help='of the CamillaDSP configuration (default 48000)')
    group.add_argument('--no-hpf', action='store_true', help='take the subsonic high-pass of the preset away')


def _parser():
    epilog = 'Exit status: 0 pass or warn, 1 fail, 2 invalid values or wrong arguments. --all gives the worst.'
    parser = _Parser(prog='python3 -m garage_audio.sub_enclosure_engine', allow_abbrev=False, epilog=epilog,
                     description='Check a subwoofer cabinet and give a protected CamillaDSP channel. Read-only.')
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND')
    for name, text in (('analyze', 'response, excursion, port noise, clean level and verdict'),
                       ('excursion', 'cone excursion over frequency and power'),
                       ('emit-yaml', 'CamillaDSP configuration, only if every safety check passes'),
                       ('presets', 'list the presets')):
        command = commands.add_parser(name, help=text, description=f'{text[0].upper()}{text[1:]}.',
                                      allow_abbrev=False, epilog=epilog)
        command.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
        command.add_argument('--all', action='store_true', help='every preset' if name != 'presets' else
                             'judge every preset; the exit status is 1 if one is not as expected')
        command.add_argument('--json', action='store_true', help='print JSON')
        if name in ('analyze', 'excursion'):
            command.add_argument('--points', type=int, metavar='N', default=DEFAULT_POINTS,
                                 help=f'frequencies in the table (default {DEFAULT_POINTS})')
        if name != 'presets':
            _add_fields(command)
    return parser


def _run_presets(preset, every, as_json):
    rows = list_presets()
    if preset is not None:
        rows = {_choice(preset, 'preset', PRESETS): rows[preset]}
    if every:
        for name, row in rows.items():
            row['status'] = analyze(name)['status']
    _emit(json.dumps(rows, indent=2, allow_nan=False) if as_json else _presets_text(rows))
    return 0 if all(row.get('status', row['expected']) == row['expected'] for row in rows.values()) else 1


def _run(options):
    command, preset, every, as_json = (options.pop(name) for name in ('command', 'preset', 'all', 'json'))
    if every and preset is not None:
        raise SubEnclosureError('--all: cannot be used with --preset')
    if command == 'presets':
        return _run_presets(preset, every, as_json)
    path, no_hpf = options.pop('input'), options.pop('no_hpf')
    extra = {'points': options.pop('points')} if 'points' in options else {}
    if no_hpf:
        if 'subsonic_hpf_hz' in options:
            raise SubEnclosureError('--no-hpf: cannot be used with --subsonic-hpf-hz')
        options['subsonic_hpf_hz'] = None
    if every and (path is not None or options):
        raise SubEnclosureError('--all: cannot be used with --input or with values')
    values = {**(read_input(path) if path is not None else {}), **options}
    build, show = {'analyze': (analyze, _analysis_text), 'excursion': (excursion_report, _excursion_text),
                   'emit-yaml': (yaml_report, _yaml_text)}[command]
    reports = [build(name, values, **extra) for name in (PRESETS if every else [preset])]
    failed = [report for report in reports if not report['ok']]
    if as_json:
        _emit(json.dumps({'ok': not failed, 'reports': reports} if every else reports[0], indent=2, allow_nan=False))
    else:
        _emit(('\n---\n' if command == 'emit-yaml' else '\n\n').join(map(show, reports)))
    if failed and command == 'emit-yaml':           # stdout can be a file that nobody looks at
        for report in failed:
            codes = ', '.join(item['code'] for item in report['findings'] if item['severity'] == 'FAIL')
            _complain(f"no configuration{' for ' + report['preset'] if report['preset'] else ''}: {codes}")
    return 1 if failed else 0


def main(argv=None):
    """Run one command. 0 is pass or warn, 1 fail, 2 invalid values."""
    options = vars(_parser().parse_args(argv))
    as_json = options['json']
    try:
        return _run(options)
    except SubEnclosureError as error:
        if as_json:
            _emit(json.dumps(error_payload(error), indent=2, allow_nan=False))
        _complain(error.message)
        return 2


if __name__ == '__main__':
    sys.exit(main())
