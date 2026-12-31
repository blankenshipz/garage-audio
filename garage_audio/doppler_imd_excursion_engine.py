"""Doppler intermodulation, excursion and sub-relief high-pass of the woofer in a 2-way speaker (stdlib only).

In a 2-way speaker one cone plays the bass and most of the voices. ``analyze(request)`` takes a mapping of the fields of
``Request``, or the name of a preset, and says how far a bass tone moves that cone, how much this modulates a midrange
tone, and what a high-pass that hands the bass to a subwoofer changes. ``emit_camilladsp_yaml`` gives the matching
cut-only CamillaDSP configuration. An input that cannot be used raises ``DopplerImdError``; one that breaks a hard
safety limit raises its subclass ``UnsafeRequestError``. The command line ends with status 2 for both.

Excursion, for a rigid piston that is small against the wavelength:

* d_eff = 0.82 * cone_diameter_in * 0.0254 m and Sd = pi / 4 * d_eff^2.
* p_rms = 20e-6 * 10^(target_spl_db_1m / 20) Pa.
* X_peak = p_rms * Omega * r * sqrt(2) / (rho * (2 pi f_bass)^2 * Sd), one-way in metres, with r = 1 m. Omega is 2 pi for
  ``half_space`` and 4 pi for ``free_field``, which therefore needs twice the excursion. For ``half_space`` this is
  sqrt(2) * p_rms * r / (rho * 2 pi * f_bass^2 * Sd). Half the frequency needs four times the excursion.

High-pass, with x = f_bass / highpass_hz; without one |H| = 1:

* LR2: |H| = x^2 / (1 + x^2). LR4: |H| = x^4 / (1 + x^4). BW4: |H| = x^4 / sqrt(1 + x^8).
* X_after = X_peak * |H|, and the utilization is X_after / Xmax * 100 %.

Doppler modulation of the midrange tone f_vocal:

* beta = 2 pi * f_vocal * X / c, the peak phase deviation in radians.
* IMD = beta / sqrt(2) * 100 %, or 20 log10(beta / sqrt(2)) dB. This is the first-order value, for a small beta; from
  about beta = 0.5 it is only an index and not a measurable percentage.
* The reduction in dB is IMD before minus IMD after the high-pass, -20 log10 |H|. For a full-range request it is the one
  that an LR4 high-pass at 90 Hz would give, and the report says so.

Protection trim, never above 0 dB: 20 log10(Xmax / X_after) where X_after is above Xmax, else 0. The configuration takes
it rounded down to 0.01 dB. It lowers the whole speaker, and the flags describe the cone before it.

Only the one bass tone is judged. Tones below it need more excursion without a high-pass. With one, LR4 and BW4 let the
cone move most near the corner frequency, and with LR2 the excursion rises towards the one that a tone at the corner
needs without a filter. So also run the engine with ``bass_freq_hz`` at the corner, or for LR2 at the lowest tone.

Read-only: nothing here plays sound, writes a file or applies a setting.
"""
import argparse
import dataclasses
import json
import math
import os
import sys

from .dsp_linter import lint_dsp_config
from .multi_seat_eq_consensus_engine import parse_emitted_yaml, to_yaml

SCHEMA_VERSION = 1

WOOFER_XMAX_OVEREXCURSION = 'WOOFER_XMAX_OVEREXCURSION'
AUDIBLE_DOPPLER_IMD_WARN = 'AUDIBLE_DOPPLER_IMD_WARN'
SUB_RELIEF_HPF_ACTIVE = 'SUB_RELIEF_HPF_ACTIVE'
EXCURSION_CUT_TRIM_APPLIED = 'EXCURSION_CUT_TRIM_APPLIED'
WOOFER_MIDRANGE_CLEAN = 'WOOFER_MIDRANGE_CLEAN'

EFFECTIVE_DIAMETER_SHARE = 0.82
METRES_PER_INCH = 0.0254
P_REF_PA = 20e-6
DISTANCE_M = 1.0
DOPPLER_WARN_PCT = 1.0
SOLID_ANGLE = {'half_space': 2 * math.pi, 'free_field': 4 * math.pi}
# CamillaDSP BiquadCombo type and order of every slope.
SLOPES = {'LR2': ('LinkwitzRileyHighpass', 2), 'LR4': ('LinkwitzRileyHighpass', 4), 'BW4': ('ButterworthHighpass', 4)}
REFERENCE_HIGHPASS_HZ, REFERENCE_SLOPE = 90.0, 'LR4'

# Hard limits, all inclusive except the lower ones of the cone and of Xmax, which must be above 0.
MAX_CONE_DIAMETER_IN = 24.0
MAX_XMAX_MM = 50.0
TARGET_SPL_DB = (40.0, 125.0)
BASS_FREQ_HZ = (15.0, 300.0)
MAX_VOCAL_FREQ_HZ = 20000.0
HIGHPASS_HZ = (18.0, 500.0)
LIMITER_DB = (-12.0, -0.1)
SPEED_OF_SOUND_M_S = (300.0, 400.0)
AIR_DENSITY_KG_M3 = (0.8, 1.6)
MIN_TRIM_DB = -150.0                        # the lowest Gain that CamillaDSP takes

SAMPLE_RATE_HZ, CHUNK_SIZE = 48000, 1024
SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied.'


class DopplerImdError(ValueError):
    """An input that cannot be used, with a stable ``code``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message = message
        self.code = code


class UnsafeRequestError(DopplerImdError):
    """A request that breaks a hard safety limit."""

    def __init__(self, message):
        super().__init__(message, 'unsafe_request')


@dataclasses.dataclass(frozen=True)
class Request:
    cone_diameter_in: float
    xmax_mm: float
    target_spl_db_1m: float
    radiation: str = 'half_space'
    bass_freq_hz: float = 45.0
    vocal_freq_hz: float = 1500.0
    highpass_hz: object = None              # None is full-range
    highpass_slope: str = 'LR4'
    speed_of_sound_m_s: float = 343.0
    air_density_kg_m3: float = 1.204
    limiter_db: float = -1.0
    allow_woofer_overexcursion: bool = False


FIELDS = tuple(field.name for field in dataclasses.fields(Request))
REQUIRED = tuple(field.name for field in dataclasses.fields(Request) if field.default is dataclasses.MISSING)
NUMBERS = tuple(field.name for field in dataclasses.fields(Request)
                if field.type is float or field.name == 'highpass_hz')


# ---- input ---------------------------------------------------------------------------------------
def _finite(value, field):
    try:
        usable = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        usable = False
    if not usable:
        raise DopplerImdError(f'{field}: must be a finite number')
    return float(value) + 0.0               # no -0.0


def _within(value, field, limits, unit):
    if not limits[0] <= value <= limits[1]:
        raise UnsafeRequestError(f'{field}: must be from {limits[0]:g} to {limits[1]:g} {unit}')


def _above(value, field, low, high, unit):
    if not low < value <= high:
        raise UnsafeRequestError(f'{field}: must be above {low:g} and at most {high:g} {unit}')


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise DopplerImdError(f"{field}: must be one of {', '.join(allowed)}")


def parse_request(value):
    """A checked ``Request`` from a mapping of its fields."""
    if not isinstance(value, dict):
        raise DopplerImdError('request: must be an object')
    unknown = sorted(str(key) for key in value if key not in FIELDS)
    if unknown:
        raise DopplerImdError(f"request: unknown fields: {', '.join(unknown)}")
    missing = [key for key in REQUIRED if key not in value]
    if missing:
        raise DopplerImdError(f"request: missing fields: {', '.join(missing)}")
    raw = Request(**value)
    if type(raw.allow_woofer_overexcursion) is not bool:
        raise DopplerImdError('allow_woofer_overexcursion: must be true or false')
    if raw.allow_woofer_overexcursion:
        raise UnsafeRequestError('allow_woofer_overexcursion: driving a woofer beyond Xmax is never allowed')
    _choice(raw.radiation, 'radiation', SOLID_ANGLE)
    _choice(raw.highpass_slope, 'highpass_slope', SLOPES)
    found = dataclasses.replace(raw, **{
        key: _finite(getattr(raw, key), key) for key in NUMBERS
        if not (key == 'highpass_hz' and raw.highpass_hz is None)})
    _above(found.cone_diameter_in, 'cone_diameter_in', 0, MAX_CONE_DIAMETER_IN, 'inch')
    _above(found.xmax_mm, 'xmax_mm', 0, MAX_XMAX_MM, 'mm')
    _within(found.target_spl_db_1m, 'target_spl_db_1m', TARGET_SPL_DB, 'dB')
    _within(found.bass_freq_hz, 'bass_freq_hz', BASS_FREQ_HZ, 'Hz')
    if not found.bass_freq_hz < found.vocal_freq_hz <= MAX_VOCAL_FREQ_HZ:
        raise UnsafeRequestError(f'vocal_freq_hz: must be above bass_freq_hz ({found.bass_freq_hz:g} Hz) '
                                 f'and at most {MAX_VOCAL_FREQ_HZ:g} Hz')
    if found.highpass_hz is not None:
        _within(found.highpass_hz, 'highpass_hz', HIGHPASS_HZ, 'Hz')
    _within(found.limiter_db, 'limiter_db', LIMITER_DB, 'dBFS')
    _within(found.speed_of_sound_m_s, 'speed_of_sound_m_s', SPEED_OF_SOUND_M_S, 'm/s')
    _within(found.air_density_kg_m3, 'air_density_kg_m3', AIR_DENSITY_KG_M3, 'kg/m^3')
    return found


# ---- physics -------------------------------------------------------------------------------------
def piston_area_m2(cone_diameter_in):
    """Sd of a nominal woofer size."""
    return math.pi / 4 * (EFFECTIVE_DIAMETER_SHARE * cone_diameter_in * METRES_PER_INCH) ** 2


def peak_excursion_m(target_spl_db_1m, bass_freq_hz, area_m2, radiation='half_space', air_density_kg_m3=1.204):
    """One-way peak excursion that a tone at this level takes, without a high-pass."""
    p_rms = P_REF_PA * 10 ** (target_spl_db_1m / 20)
    return (p_rms * SOLID_ANGLE[radiation] * DISTANCE_M * math.sqrt(2)
            / (air_density_kg_m3 * (2 * math.pi * bass_freq_hz) ** 2 * area_m2))


def highpass_magnitude(freq_hz, highpass_hz, slope='LR4'):
    """|H| of the sub-relief high-pass; 1.0 without one."""
    if highpass_hz is None:
        return 1.0
    x = freq_hz / highpass_hz
    if slope == 'LR2':
        return x ** 2 / (1 + x ** 2)
    if slope == 'LR4':
        return x ** 4 / (1 + x ** 4)
    if slope == 'BW4':
        return x ** 4 / math.sqrt(1 + x ** 8)
    raise DopplerImdError(f"highpass_slope: must be one of {', '.join(SLOPES)}")


def modulation_index(vocal_freq_hz, excursion_m, speed_of_sound_m_s=343.0):
    """beta, the peak phase deviation in radians."""
    return 2 * math.pi * vocal_freq_hz * excursion_m / speed_of_sound_m_s


def doppler_imd(beta):
    """(percent, dB) of the Doppler IMD; the dB are None where there is no modulation."""
    ratio = beta / math.sqrt(2)
    return ratio * 100, 20 * math.log10(ratio) if ratio > 0 else None


def cut_trim_db(excursion_mm, xmax_mm):
    """The cut that brings the excursion down to Xmax, never above 0 dB."""
    return min(0.0, 20 * math.log10(xmax_mm / excursion_mm)) if excursion_mm > xmax_mm else 0.0


# ---- configuration -------------------------------------------------------------------------------
def build_camilladsp_config(*, highpass_hz=None, highpass_slope='LR4', trim_db=0.0, limiter_db=-1.0):
    """A stereo CamillaDSP configuration as a dict: high-pass if any, trim, and the limiter last on both outputs."""
    trim_db, limiter_db = _finite(trim_db, 'trim_db'), _finite(limiter_db, 'limiter_db')
    _within(trim_db, 'trim_db', (MIN_TRIM_DB, 0.0), 'dB')
    _within(limiter_db, 'limiter_db', LIMITER_DB, 'dBFS')
    table = {}
    if highpass_hz is not None:
        highpass_hz = _finite(highpass_hz, 'highpass_hz')
        _within(highpass_hz, 'highpass_hz', HIGHPASS_HZ, 'Hz')
        _choice(highpass_slope, 'highpass_slope', SLOPES)
        kind, order = SLOPES[highpass_slope]
        table['sub_relief_highpass'] = {'type': 'BiquadCombo',
                                        'parameters': {'type': kind, 'freq': highpass_hz, 'order': order}}
    table['excursion_trim'] = {'type': 'Gain',
                               'parameters': {'gain': trim_db, 'scale': 'dB', 'inverted': False, 'mute': False}}
    table['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': limiter_db, 'soft_clip': False}}
    device = {'type': 'Alsa', 'format': 'S32_LE', 'channels': 2}
    return {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
                        'capture': {**device, 'device': 'hw:CAPTURE_PLACEHOLDER'},
                        'playback': {**device, 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
            'filters': table,
            'pipeline': [{'type': 'Filter', 'channels': [index], 'names': list(table)} for index in (0, 1)]}


def _yaml_text(name, config):
    notes = [f'Cut-only woofer protection: {name}', 'Outputs: 0 left 2-way speaker, 1 right 2-way speaker']
    if 'sub_relief_highpass' in config['filters']:
        notes.append('The high-pass removes bass: feed a subwoofer from a separate output with a matching low-pass.')
    notes += ['Replace both device names, and set the format and channel counts of your interface.',
              'Never boost, and never remove the limiter.']
    return '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(config), ''])


def audit_yaml(text):
    """The lint result of an emitted text, read back from the text itself; raises unless it is entirely clean."""
    report = lint_dsp_config(parse_emitted_yaml(text), speaker_mode='stereo')
    lint = {key: report[key] for key in ('verdict', 'violations', 'warnings')}
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        raise DopplerImdError('emitted configuration refused: '
                              + ' '.join([*lint['violations'], *lint['warnings']]), 'lint_failed')
    return lint


# ---- report --------------------------------------------------------------------------------------
def _rounded(value):
    if isinstance(value, float):
        return round(value, 6) + 0.0        # no -0.0
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    return value


def _state(request, excursion_m):
    """Excursion and Doppler figures of one cone movement."""
    beta = modulation_index(request.vocal_freq_hz, excursion_m, request.speed_of_sound_m_s)
    percent, level = doppler_imd(beta)
    return {'x_peak_mm': excursion_m * 1000, 'utilization_pct': excursion_m * 1000 / request.xmax_mm * 100,
            'modulation_index_beta': beta, 'doppler_imd_pct': percent, 'doppler_imd_db': level}


def analyze(value):
    """The report, a plain JSON dict, of a mapping of the fields of ``Request`` or of the name of a preset."""
    name = value if isinstance(value, str) else 'custom'
    request = parse_request(preset_request(value) if isinstance(value, str) else value)
    try:
        area = piston_area_m2(request.cone_diameter_in)
        excursion = peak_excursion_m(request.target_spl_db_1m, request.bass_freq_hz, area, request.radiation,
                                     request.air_density_kg_m3)
        magnitude = highpass_magnitude(request.bass_freq_hz, request.highpass_hz, request.highpass_slope)
        before, after = _state(request, excursion), _state(request, excursion * magnitude)
        trim = cut_trim_db(after['x_peak_mm'], request.xmax_mm)
        usable = trim >= MIN_TRIM_DB and all(map(math.isfinite, before.values()))
    except (ZeroDivisionError, OverflowError, ValueError):
        usable = False
    if not usable:
        raise UnsafeRequestError('request: this cone cannot come anywhere near the target level')

    applied = max(MIN_TRIM_DB, math.floor(trim * 100) / 100)
    after_trim = _state(request, excursion * magnitude * 10 ** (applied / 20))
    full_range = request.highpass_hz is None
    compared_hz = REFERENCE_HIGHPASS_HZ if full_range else request.highpass_hz
    compared_slope = REFERENCE_SLOPE if full_range else request.highpass_slope
    compared = highpass_magnitude(request.bass_freq_hz, compared_hz, compared_slope)
    compared_state = _state(request, excursion * compared)

    over = after['x_peak_mm'] > request.xmax_mm
    audible = after['doppler_imd_pct'] >= DOPPLER_WARN_PCT
    flags = [flag for flag, active in (
        (WOOFER_XMAX_OVEREXCURSION, over), (AUDIBLE_DOPPLER_IMD_WARN, audible),
        (SUB_RELIEF_HPF_ACTIVE, not full_range), (EXCURSION_CUT_TRIM_APPLIED, trim < 0),
        (WOOFER_MIDRANGE_CLEAN, not over and not audible)) if active]
    text = _yaml_text(name, build_camilladsp_config(
        highpass_hz=request.highpass_hz, highpass_slope=request.highpass_slope, trim_db=applied,
        limiter_db=request.limiter_db))
    lint = audit_yaml(text)
    report = _rounded({
        'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, 'ok': True,
        'verdict': 'warn' if over or audible else 'pass', 'name': name, 'inputs': dataclasses.asdict(request),
        'effective_diameter_m': EFFECTIVE_DIAMETER_SHARE * request.cone_diameter_in * METRES_PER_INCH, 'sd_m2': area,
        'p_rms_pa': P_REF_PA * 10 ** (request.target_spl_db_1m / 20),
        'highpass_magnitude': magnitude,
        'before_hpf': before, 'after_hpf': after, 'after_trim': after_trim,
        'x_peak_after_hpf_mm': after['x_peak_mm'], 'utilization_pct': after['utilization_pct'],
        'doppler_imd_pct': after['doppler_imd_pct'], 'doppler_imd_db': after['doppler_imd_db'],
        'imd_reduction_db': -20 * math.log10(compared),
        'imd_reduction_basis': {
            'kind': 'reference_highpass_not_applied' if full_range else 'configured_highpass',
            'highpass_hz': compared_hz, 'highpass_slope': compared_slope,
            'doppler_imd_pct': compared_state['doppler_imd_pct']},
        'recommended_trim_db': trim, 'applied_trim_db': applied, 'lint': lint, 'safety_note': SAFETY_NOTE})
    return {**report, 'flags': flags, 'yaml': text}


def emit_camilladsp_yaml(value):
    """The YAML text of ``analyze``, which has passed the linter."""
    return analyze(value)['yaml']


# ---- presets -------------------------------------------------------------------------------------
_BOOKSHELF = {'cone_diameter_in': 5.25, 'xmax_mm': 5.0, 'bass_freq_hz': 45.0, 'vocal_freq_hz': 1500.0}
PRESETS = {
    'bookshelf_5_25_full_range_95db_overexcursion': (
        '5.25 inch bookshelf without a sub at 95 dB: far beyond Xmax, needs a cut',
        {**_BOOKSHELF, 'target_spl_db_1m': 95.0}),
    'bookshelf_5_25_with_90hz_lr4_sub_relief_clean': (
        'the same bookshelf at 92 dB with a 90 Hz LR4 high-pass and a sub: clean',
        {**_BOOKSHELF, 'target_spl_db_1m': 92.0, 'highpass_hz': 90.0, 'highpass_slope': 'LR4'}),
    'studio_6_5_moderate_doppler_imd_warn': (
        '6.5 inch studio monitor without a sub at 85 dB: within Xmax, but audible Doppler IMD',
        {'cone_diameter_in': 6.5, 'xmax_mm': 6.0, 'target_spl_db_1m': 85.0}),
    'pa_10in_high_eff_80hz_lr4_headroom': (
        '10 inch PA top at 100 dB with an 80 Hz LR4 high-pass and a sub: clean with headroom',
        {'cone_diameter_in': 10.0, 'xmax_mm': 6.0, 'target_spl_db_1m': 100.0, 'highpass_hz': 80.0}),
    'unsafe_allow_overexcursion': (
        'refused: asks to drive the woofer beyond Xmax',
        {**_BOOKSHELF, 'target_spl_db_1m': 95.0, 'allow_woofer_overexcursion': True}),
    'unsafe_vocal_below_bass': (
        'refused: the midrange tone is below the bass tone',
        {**_BOOKSHELF, 'target_spl_db_1m': 85.0, 'bass_freq_hz': 80.0, 'vocal_freq_hz': 60.0}),
}


def preset_request(name):
    """A copy of the request of a preset."""
    if name not in PRESETS:
        raise DopplerImdError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return dict(PRESETS[name][1])


def list_presets():
    """Every preset and whether it is refused."""
    result = []
    for name, (description, value) in PRESETS.items():
        try:
            parse_request(value)
            refused = False
        except DopplerImdError:
            refused = True
        result.append({'name': name, 'refused': refused, 'description': description})
    return result


# ---- command line --------------------------------------------------------------------------------
def _state_line(label, state):
    level = 'none' if state['doppler_imd_db'] is None else f"{state['doppler_imd_db']:.1f} dB"
    return (f"  {label:<18} {state['x_peak_mm']:7.2f} mm  {state['utilization_pct']:6.1f} % of Xmax  "
            f"Doppler IMD {state['doppler_imd_pct']:6.2f} % ({level})")


def format_report(report):
    """A report for people."""
    inputs, basis = report['inputs'], report['imd_reduction_basis']
    corner = f"{basis['highpass_slope']} {basis['highpass_hz']:g} Hz"
    full_range = inputs['highpass_hz'] is None
    lines = [f"{report['name']}: {report['verdict']}",
             f"  {inputs['cone_diameter_in']:g} inch, Xmax {inputs['xmax_mm']:g} mm, {inputs['target_spl_db_1m']:g} dB "
             f"at 1 m, {inputs['radiation']}, {inputs['bass_freq_hz']:g} Hz under {inputs['vocal_freq_hz']:g} Hz",
             f"  High-pass          {'none, full-range' if full_range else corner}",
             _state_line('Full-range', report['before_hpf'])]
    if not full_range:
        lines.append(_state_line('After high-pass', report['after_hpf']))
    if report['applied_trim_db'] < 0:
        lines.append(_state_line('After trim', report['after_trim']))
    lines += [(f"  IMD reduction      {report['imd_reduction_db']:.1f} dB "
               + (f"to {basis['doppler_imd_pct']:.2f} %, if you added {corner} (reference, not applied)" if full_range
                  else f'from {corner}')),
              f"  Protection trim    {report['applied_trim_db']:.2f} dB",
              f"  Flags              {', '.join(report['flags'])}",
              f"  dsp_linter: {report['lint']['verdict']}, {len(report['lint']['violations'])} violations, "
              f"{len(report['lint']['warnings'])} warnings",
              report['safety_note']]
    return '\n'.join(lines)


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.doppler_imd_excursion_engine', allow_abbrev=False,
        description='Excursion and Doppler IMD of a 2-way woofer, with a cut-only sub-relief configuration. Read-only.',
        epilog='Exit status: 0 analysed, 2 unsafe or unusable input. Without --preset, '
               '--cone-diameter-in, --xmax-mm and --target-spl-db-1m are needed; with it, the values given here replace '
               'those of the preset.')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    source.add_argument('--list-presets', action='store_true', help='list the presets')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    for field in NUMBERS:
        parser.add_argument('--' + field.replace('_', '-'), type=float, metavar='N')
    parser.add_argument('--radiation', metavar='NAME', help=', '.join(SOLID_ANGLE))
    parser.add_argument('--highpass-slope', metavar='NAME', help=', '.join(SLOPES))
    parser.add_argument('--allow-woofer-overexcursion', action='store_true', default=None, help='always refused')
    return parser


def _run(argv):
    parser = _parser()
    options = parser.parse_args(argv)
    given = {key: getattr(options, key) for key in FIELDS if getattr(options, key) is not None}
    if options.list_presets:
        if given or options.emit_yaml:
            parser.error('--list-presets only goes with --json')
        found = list_presets()
        print(json.dumps({'schema_version': SCHEMA_VERSION, 'presets': found}, indent=2) if options.json else
              '\n'.join(f"{item['name']:<46} {item['description']}" for item in found))
        return 0
    if options.preset is None and not given:
        parser.error('give --preset, --list-presets or the values of a speaker')
    try:
        if options.preset is None:
            report = analyze(given)
        else:
            report = analyze({**preset_request(options.preset), **given} if given else options.preset)
    except DopplerImdError as error:
        if options.json:
            print(json.dumps({'ok': False, 'error': {'code': error.code, 'message': error.message}}, indent=2))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    if options.emit_yaml:
        print(report['yaml'], end='')
    else:
        print(json.dumps(report, indent=2, allow_nan=False) if options.json else format_report(report))
    return 0


def main(argv=None):
    """Run the command line. 0 is a finished analysis, 2 unsafe or unusable input."""
    try:
        code = _run(argv)
        sys.stdout.flush()
        return code
    except BrokenPipeError:                 # the reader left, as with ``| head``
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


if __name__ == '__main__':
    sys.exit(main())
