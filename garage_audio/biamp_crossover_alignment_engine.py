"""Active two-way bi-amp crossover alignment: Linkwitz-Riley summation, Z-offset delay, lobing, tweeter protection.

``analyze(values)`` gives the report, ``dsp_config(values)`` a checked cut-only CamillaDSP configuration and
``render_yaml(config)`` its text. ``values`` is a dict with the fields in DEFAULTS; ``preset_values`` returns those of a
preset. An invalid or unsafe value raises ``CrossoverAlignmentError``.

* c = 331.3 sqrt(1 + T / 273.15). A driver z behind the baffle arrives z / c later: exp(-j 2 pi f z / c).
* delay = |tweeter z - woofer z| / c, on the driver that is closer to the listener. It is never negative.
* Crossover: analog prototypes. LRn is a Butterworth filter of order n / 2, squared. LP + HP is an all-pass for LR4 and
  LR8, LP - HP is one for LR2, whose tweeter is therefore inverted.
* Lobe tilt: the direction where both arrivals are equal, sin(angle) = (tweeter z - woofer z) / spacing. The sum leans
  toward the driver that arrives LATE, because only a position nearer to that driver makes up for its lag. A positive
  angle is toward the tweeter, which is assumed to be above the woofer.
* Level match = a pad of 0 dB or less on the more sensitive driver.

Standard library and this package only. Read-only: nothing is played, written or applied.
"""
import argparse
import cmath
import json
import math
import sys

from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
TOPOLOGIES = {'LR2': 2, 'LR4': 4, 'LR8': 8}
ENCLOSURES = ('sealed', 'ported')
WOOFER_CHANNELS, TWEETER_CHANNELS = (0, 1), (2, 3)
SAMPLE_RATE_HZ = 48000

MIN_TWEETER_HPF_HZ = 800.0
TWEETER_FS_RATIO = 2.0
MIN_SUBSONIC_HPF_HZ = 18.0
SUBSONIC_FB_RATIO = 0.75
MAX_DELAY_MS = 20.0
BUTTERWORTH_Q = 0.7071                      # sqrt(0.5) rounded down, so that the high-pass never peaks
LEVEL_FLOOR_DB = -120.0                     # a perfect null is minus infinity, which JSON cannot hold
MAX_LOCKED_RIPPLE_DB = 0.1
MAX_LOCKED_NULL_DB = -20.0
SWEEP_OCTAVES, POINTS_PER_OCTAVE = 2, 48    # 0.25 to 4 times the crossover; the crossover itself is a point

# name: (lowest, highest, unit)
LIMITS = {
    'crossover_hz': (MIN_TWEETER_HPF_HZ, 6000.0, 'Hz'),
    'tweeter_fs_hz': (300.0, 2500.0, 'Hz'),
    'woofer_sensitivity_db': (80.0, 105.0, 'dB'),
    'tweeter_sensitivity_db': (80.0, 115.0, 'dB'),
    'woofer_z_offset_mm': (0.0, 400.0, 'mm'),
    'tweeter_z_offset_mm': (0.0, 400.0, 'mm'),
    'driver_spacing_mm': (50.0, 500.0, 'mm'),
    'temperature_c': (-10.0, 45.0, 'C'),
    'limiter_db': (-12.0, -0.1, 'dBFS'),
    'woofer_fb_hz': (15.0, 150.0, 'Hz'),
    'woofer_subsonic_hpf_hz': (MIN_SUBSONIC_HPF_HZ, 200.0, 'Hz'),
}
OPTIONAL = ('woofer_fb_hz', 'woofer_subsonic_hpf_hz')
# Each of these asks for something that can destroy a driver. True is always refused.
UNSAFE_FLAGS = {
    'omit_tweeter_hpf': 'the tweeter high-pass is mandatory: bass at amplifier power destroys a diaphragm at once',
    'allow_tweeter_hpf_below_floor': 'the tweeter high-pass floor of max(800 Hz, 2 x Fs) cannot be lowered',
    'allow_positive_driver_boost': 'driver levels are cut-only: pad the louder driver, never boost the quieter one',
    'allow_negative_delay': 'a delay cannot be negative: delay the driver that is closer to the listener',
}
DEFAULTS = {
    'crossover_hz': 1200.0, 'topology': 'LR4', 'tweeter_fs_hz': 500.0,
    'woofer_sensitivity_db': 95.0, 'tweeter_sensitivity_db': 105.0,
    'woofer_z_offset_mm': 45.0, 'tweeter_z_offset_mm': 195.0, 'driver_spacing_mm': 270.0,
    'temperature_c': 20.0, 'limiter_db': -1.0,
    'woofer_enclosure_type': 'sealed', 'woofer_fb_hz': None, 'woofer_subsonic_hpf_hz': None,
    **dict.fromkeys(UNSAFE_FLAGS, False),
}
DEFAULT_PRESET = 'pa_12in_horn_lr4_aligned'
PRESETS = {
    'pa_12in_horn_lr4_aligned': ('12 inch PA woofer with a deep compression driver horn', {}),
    'bookshelf_6in_dome_lr4_aligned': ('6 inch bookshelf woofer with a flush silk dome', {
        'crossover_hz': 2200.0, 'tweeter_fs_hz': 950.0, 'woofer_sensitivity_db': 86.0,
        'tweeter_sensitivity_db': 90.0, 'woofer_z_offset_mm': 35.0, 'tweeter_z_offset_mm': 5.0,
        'driver_spacing_mm': 145.0}),
    'two_way_lr2_inverted_polarity': ('5 inch two-way with LR2 slopes and an inverted tweeter', {
        'crossover_hz': 2500.0, 'topology': 'LR2', 'tweeter_fs_hz': 900.0, 'woofer_sensitivity_db': 87.0,
        'tweeter_sensitivity_db': 89.0, 'woofer_z_offset_mm': 30.0, 'tweeter_z_offset_mm': 4.0,
        'driver_spacing_mm': 120.0}),
    'ported_15in_horn_high_sensitivity_pad': ('Ported 15 inch woofer with a 110 dB horn and a subsonic high-pass', {
        'tweeter_fs_hz': 550.0, 'woofer_sensitivity_db': 97.0, 'tweeter_sensitivity_db': 110.0,
        'woofer_z_offset_mm': 60.0, 'tweeter_z_offset_mm': 230.0, 'driver_spacing_mm': 280.0,
        'woofer_enclosure_type': 'ported', 'woofer_fb_hz': 45.0, 'woofer_subsonic_hpf_hz': 35.0}),
    'wide_spacing_lr8_lobing_warning': ('LR8 with the horn mounted far above the woofer', {
        'crossover_hz': 1800.0, 'topology': 'LR8', 'driver_spacing_mm': 380.0}),
    'unsafe_tweeter_hpf_below_800hz': ('Refused: 500 Hz high-pass on a compression driver', {
        'crossover_hz': 500.0}),
    'unsafe_omit_tweeter_hpf': ('Refused: tweeter without a high-pass', {'omit_tweeter_hpf': True}),
    'unsafe_positive_woofer_boost': ('Refused: woofer boosted up to the level of the horn', {
        'allow_positive_driver_boost': True}),
}
SAFETY_NOTE = ('Calculated from entered values: measure at low level before playing loud. '
               'Nothing was played or changed.')


class CrossoverAlignmentError(ValueError):
    """A refused request, with a stable ``code``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message, self.code = message, code


def error_payload(error):
    return {'schema_version': SCHEMA_VERSION, 'verdict': 'refused', 'refused': True, 'applied': False,
            'live_sound_changed': False, 'error': {'code': error.code, 'message': error.message}}


# ---- input ---------------------------------------------------------------------------------------
def tweeter_hpf_floor_hz(tweeter_fs_hz):
    return max(MIN_TWEETER_HPF_HZ, TWEETER_FS_RATIO * tweeter_fs_hz)


def subsonic_floor_hz(woofer_fb_hz):
    return max(MIN_SUBSONIC_HPF_HZ, SUBSONIC_FB_RATIO * woofer_fb_hz)


def _number(name, value):
    low, high, unit = LIMITS[name]
    if type(value) not in (int, float) or not low <= value <= high:     # NaN fails every comparison
        code = 'unsafe_tweeter_hpf' if name == 'crossover_hz' and type(value) in (int, float) and value < low \
            else 'invalid_input'
        raise CrossoverAlignmentError(f'{name}: must be a finite number from {low:g} to {high:g} {unit}', code)
    return float(value) + 0.0               # no -0.0


def validate(values=None):
    """All inputs, with the defaults filled in and every safety bound checked."""
    if values is None:
        values = {}
    if not isinstance(values, dict):
        raise CrossoverAlignmentError('values: must be a dict')
    unknown = [name for name in values if name not in DEFAULTS]
    if unknown:
        raise CrossoverAlignmentError(f'unknown input: {unknown[0]!r}')
    result = {**DEFAULTS, **values}
    for name, reason in UNSAFE_FLAGS.items():
        if type(result[name]) is not bool:
            raise CrossoverAlignmentError(f'{name}: must be true or false')
        if result[name]:
            raise CrossoverAlignmentError(f'{name}: {reason}', 'unsafe_override')
    for name, choices in (('topology', tuple(TOPOLOGIES)), ('woofer_enclosure_type', ENCLOSURES)):
        if not isinstance(result[name], str) or result[name] not in choices:
            raise CrossoverAlignmentError(f"{name}: must be one of {', '.join(choices)}")
    for name in LIMITS:
        if result[name] is not None or name not in OPTIONAL:
            result[name] = _number(name, result[name])
    floor = tweeter_hpf_floor_hz(result['tweeter_fs_hz'])
    if result['crossover_hz'] < floor:
        raise CrossoverAlignmentError(
            f"crossover_hz: {result['crossover_hz']:g} Hz is below the tweeter high-pass floor of {floor:g} Hz, "
            f"max(800, 2 x Fs) for Fs = {result['tweeter_fs_hz']:g} Hz", 'unsafe_tweeter_hpf')
    if result['woofer_enclosure_type'] == 'ported':
        if result['woofer_fb_hz'] is None:
            raise CrossoverAlignmentError('woofer_fb_hz: is needed for a ported woofer')
        floor = subsonic_floor_hz(result['woofer_fb_hz'])
        if result['woofer_subsonic_hpf_hz'] is None:
            result['woofer_subsonic_hpf_hz'] = floor
        elif result['woofer_subsonic_hpf_hz'] < floor:
            raise CrossoverAlignmentError(
                f"woofer_subsonic_hpf_hz: {result['woofer_subsonic_hpf_hz']:g} Hz is below {floor:g} Hz, "
                'max(18, 0.75 x Fb) for this port', 'unsafe_subsonic_hpf')
    elif result['woofer_fb_hz'] is not None:
        raise CrossoverAlignmentError('woofer_fb_hz: only a ported woofer has a port tuning')
    return result


def preset_values(name):
    if not isinstance(name, str) or name not in PRESETS:
        raise CrossoverAlignmentError(f"preset: must be one of {', '.join(PRESETS)}")
    return {**DEFAULTS, **PRESETS[name][1]}


# ---- physics -------------------------------------------------------------------------------------
def speed_of_sound(temperature_c):
    return 331.3 * math.sqrt(1 + temperature_c / 273.15)


def alignment_delays_ms(woofer_z_offset_mm, tweeter_z_offset_mm, speed_mps):
    """(woofer, tweeter): the driver that is closer to the listener waits for the other one."""
    delta = tweeter_z_offset_mm - woofer_z_offset_mm
    delay = abs(delta) / speed_mps          # mm / (m/s) is ms
    if not 0.0 <= delay <= MAX_DELAY_MS:
        raise CrossoverAlignmentError(f'delay: {delay:g} ms is outside 0 to {MAX_DELAY_MS:g} ms', 'unsafe_delay')
    return (delay, 0.0) if delta > 0 else (0.0, delay)


def level_trims_db(woofer_sensitivity_db, tweeter_sensitivity_db):
    """(woofer, tweeter): the more sensitive driver is cut, the other one stays at 0 dB."""
    delta = tweeter_sensitivity_db - woofer_sensitivity_db
    return min(0.0, delta), min(0.0, -delta) + 0.0


def crossover_response(topology, freq_hz, crossover_hz):
    """(low-pass, high-pass) as complex numbers at one frequency."""
    s, half = 1j * freq_hz / crossover_hz, TOPOLOGIES[topology] // 2
    # The poles of a Butterworth filter are evenly spaced on the left half of the unit circle.
    butterworth = math.prod((s - cmath.exp(1j * math.pi * (2 * k + half + 1) / (2 * half)) for k in range(half)),
                            start=1 + 0j)
    return 1 / butterworth ** 2, (s ** half / butterworth) ** 2


def summed_response(inputs, freq_hz, woofer_delay_ms=0.0, tweeter_delay_ms=0.0, polarity=None):
    """Both drivers on axis, level matched, with the acoustic lag of their depth. In phase it has a magnitude of 1."""
    speed = speed_of_sound(inputs['temperature_c'])
    polarity = polarity or tweeter_polarity(inputs['topology'])
    low, high = crossover_response(inputs['topology'], freq_hz, inputs['crossover_hz'])
    turn = -2j * math.pi * freq_hz / 1000
    return (low * cmath.exp(turn * (inputs['woofer_z_offset_mm'] / speed + woofer_delay_ms))
            + polarity * high * cmath.exp(turn * (inputs['tweeter_z_offset_mm'] / speed + tweeter_delay_ms)))


def tweeter_polarity(topology):
    return -1 if topology == 'LR2' else 1


def level_db(value):
    size = abs(value)
    return max(LEVEL_FLOOR_DB, 20 * math.log10(size)) if size > 0 else LEVEL_FLOOR_DB


def sweep_hz(crossover_hz):
    count = SWEEP_OCTAVES * POINTS_PER_OCTAVE
    return [crossover_hz * 2 ** (step / POINTS_PER_OCTAVE) for step in range(-count, count + 1)]


def _summation(inputs, delays):
    corner, polarity = inputs['crossover_hz'], tweeter_polarity(inputs['topology'])

    def ripple(*used):
        levels = [level_db(summed_response(inputs, freq, *used)) for freq in sweep_hz(corner)]
        return max(levels) - min(levels)
    unaligned, aligned = ripple(), ripple(*delays)
    at_corner = level_db(summed_response(inputs, corner, *delays))
    reversed_level = level_db(summed_response(inputs, corner, *delays, polarity=-polarity))
    return {'unaligned_ripple_db': unaligned, 'aligned_ripple_db': aligned,
            'crossover_dip_recovered_db': unaligned - aligned,
            'unaligned_level_at_crossover_db': level_db(summed_response(inputs, corner)),
            'aligned_level_at_crossover_db': at_corner,
            'polarity_check_null_depth_db': max(LEVEL_FLOOR_DB, reversed_level - at_corner)}


def _lobing(inputs, speed):
    wavelength = speed / inputs['crossover_hz'] * 1000
    delta = inputs['tweeter_z_offset_mm'] - inputs['woofer_z_offset_mm']
    sine = delta / inputs['driver_spacing_mm']
    return {'lambda_xo_mm': wavelength, 'spacing_ratio': inputs['driver_spacing_mm'] / wavelength,
            'unaligned_lobe_tilt_deg': math.degrees(math.asin(max(-1.0, min(1.0, sine)))),
            'unaligned_lobe_tilt_clamped': abs(sine) > 1,
            'unaligned_lobe_tilt_toward': 'tweeter' if delta > 0 else 'woofer' if delta < 0 else 'none',
            'aligned_lobe_tilt_deg': 0.0}


# ---- configuration -------------------------------------------------------------------------------
def _tidy(value, digits=6):
    if type(value) is float:
        return round(value, digits) + 0.0
    if type(value) is dict:
        return {key: _tidy(item, digits) for key, item in value.items()}
    if type(value) in (list, tuple):
        return [_tidy(item, digits) for item in value]
    return value


def _build(inputs, delays, trims):
    corner, order = inputs['crossover_hz'], TOPOLOGIES[inputs['topology']]
    filters, chains = {}, {'woofer': [], 'tweeter': []}

    def add(driver, name, kind, **parameters):
        filters[f'{driver}_{name}'] = {'type': kind, 'parameters': parameters}
        chains[driver].append(f'{driver}_{name}')
    if inputs['woofer_subsonic_hpf_hz'] is not None:
        add('woofer', 'subsonic_highpass', 'Biquad', type='Highpass', freq=inputs['woofer_subsonic_hpf_hz'],
            q=BUTTERWORTH_Q)
    add('woofer', 'lowpass', 'BiquadCombo', type='LinkwitzRileyLowpass', freq=corner, order=order)
    add('tweeter', 'highpass', 'BiquadCombo', type='LinkwitzRileyHighpass', freq=corner, order=order)
    inverted = {'woofer': False, 'tweeter': tweeter_polarity(inputs['topology']) < 0}
    for driver, delay, trim in zip(chains, delays, trims):
        add(driver, 'delay', 'Delay', delay=delay, unit='ms', subsample=True)
        add(driver, 'level', 'Gain', gain=trim, inverted=inverted[driver], mute=False)
        add(driver, 'limiter', 'Limiter', clip_limit=inputs['limiter_db'])
    mapping = [{'dest': dest, 'sources': [{'channel': dest % 2, 'gain': 0.0}]} for dest in range(4)]
    return _tidy({
        'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024, 'volume_limit': 0.0,
                    'capture': {'type': 'Stdin', 'channels': 2, 'format': 'F32_LE'},
                    'playback': {'type': 'Stdout', 'channels': 4, 'format': 'F32_LE'}},
        'mixers': {'biamp': {'channels': {'in': 2, 'out': 4}, 'mapping': mapping}},
        'filters': filters,
        'pipeline': [{'type': 'Mixer', 'name': 'biamp'},
                     {'type': 'Filter', 'channels': list(WOOFER_CHANNELS), 'names': chains['woofer']},
                     {'type': 'Filter', 'channels': list(TWEETER_CHANNELS), 'names': chains['tweeter']}]})


def lint_config(config, inputs):
    """The report of the DSP linter, with the floors of this speaker."""
    ported = inputs['woofer_enclosure_type'] == 'ported'
    return lint_dsp_config(
        config, speaker_mode='biamp', tweeter_channels=list(TWEETER_CHANNELS),
        tweeter_hpf_floor_hz=tweeter_hpf_floor_hz(inputs['tweeter_fs_hz']),
        ported_sub_channels=list(WOOFER_CHANNELS) if ported else None,
        port_tuning_hz=inputs['woofer_fb_hz'] if ported else None)


def _evaluate(values):
    inputs = validate(values)
    speed = speed_of_sound(inputs['temperature_c'])
    delays = alignment_delays_ms(inputs['woofer_z_offset_mm'], inputs['tweeter_z_offset_mm'], speed)
    trims = level_trims_db(inputs['woofer_sensitivity_db'], inputs['tweeter_sensitivity_db'])
    config = _build(inputs, delays, trims)
    lint = lint_config(config, inputs)
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        raise CrossoverAlignmentError('configuration: refused by the DSP linter: '
                                      + '; '.join([*lint['violations'], *lint['warnings']]), 'lint_failed')
    summation, lobing = _summation(inputs, delays), _lobing(inputs, speed)
    flags = [name for name, found in (
        ('BIAMP_TIME_ALIGNED_PHASE_LOCKED', summation['aligned_ripple_db'] <= MAX_LOCKED_RIPPLE_DB
         and summation['polarity_check_null_depth_db'] < MAX_LOCKED_NULL_DB),
        ('LR2_TWEETER_POLARITY_INVERTED', inputs['topology'] == 'LR2'),
        ('WOOFER_DELAYED_FOR_HORN_DEPTH', inputs['tweeter_z_offset_mm'] > inputs['woofer_z_offset_mm']),
        ('TWEETER_PADDED_CUT_ONLY', trims[1] < 0),
        ('VERTICAL_COMB_LOBING_WARN', lobing['spacing_ratio'] > 1),
        ('TWEETER_HPF_PROTECTION_VERIFIED', True),      # validate() and the linter refused everything else
    ) if found]
    report = {
        'schema_version': SCHEMA_VERSION, 'verdict': 'warn' if 'VERTICAL_COMB_LOBING_WARN' in flags else 'pass',
        'refused': False, 'applied': False, 'live_sound_changed': False,
        'inputs': {name: value for name, value in inputs.items() if name not in UNSAFE_FLAGS},
        'speed_of_sound_mps': speed, 'delta_z_mm': inputs['tweeter_z_offset_mm'] - inputs['woofer_z_offset_mm'],
        'woofer_delay_ms': delays[0], 'tweeter_delay_ms': delays[1],
        'tweeter_polarity': tweeter_polarity(inputs['topology']), **summation, **lobing,
        'sensitivity_delta_db': inputs['tweeter_sensitivity_db'] - inputs['woofer_sensitivity_db'],
        'woofer_trim_db': trims[0], 'tweeter_pad_db': trims[1],
        'tweeter_hpf_hz': inputs['crossover_hz'],
        'tweeter_hpf_floor_hz': tweeter_hpf_floor_hz(inputs['tweeter_fs_hz']),
        'woofer_subsonic_hpf_hz': inputs['woofer_subsonic_hpf_hz'], 'limiter_db': inputs['limiter_db'],
        'flags': flags, 'lint': {key: lint[key] for key in ('verdict', 'violations', 'warnings')},
        'safety_note': SAFETY_NOTE}
    return _tidy(report), config


def analyze(values=None):
    """The report for one speaker. The verdict is warn if the spacing makes lobes, otherwise pass."""
    return _evaluate(values)[0]


def dsp_config(values=None):
    """The CamillaDSP configuration as a dict: outputs 0 and 1 are the woofers, 2 and 3 the tweeters."""
    return _evaluate(values)[1]


def _scalar(value):
    if type(value) is bool:
        return 'true' if value else 'false'
    if type(value) is int:
        return str(value)
    if type(value) is float:                # fixed notation: YAML 1.1 reads 1e-05 as a text
        text = f'{value:.6f}'.rstrip('0')
        return text + '0' if text.endswith('.') else text
    if type(value) is str and value and all(c.isascii() and (c.isalnum() or c == '_') for c in value):
        return value
    raise CrossoverAlignmentError('yaml: unsupported value', 'internal')


def _yaml(value, indent):
    pad, lines = ' ' * indent, []
    if type(value) is dict:
        for key, item in value.items():
            if type(item) is dict or type(item) is list and item and type(item[0]) is dict:
                lines += [f'{pad}{key}:', *_yaml(item, indent + 2)]
            elif type(item) is list:
                lines.append(f"{pad}{key}: [{', '.join(map(_scalar, item))}]")
            else:
                lines.append(f'{pad}{key}: {_scalar(item)}')
    else:
        for item in value:
            block = _yaml(item, indent + 2)
            lines += [f'{pad}- {block[0].lstrip()}', *block[1:]]
    return lines


def render_yaml(config):
    """A configuration of ``dsp_config`` as YAML text."""
    return '\n'.join(_yaml(config, 0)) + '\n'


# ---- command line --------------------------------------------------------------------------------
def format_report(report, title='custom'):
    inputs = report['inputs']
    subsonic = report['woofer_subsonic_hpf_hz']
    polarity = 'inverted' if report['tweeter_polarity'] < 0 else 'normal'
    tilt = f"{abs(report['unaligned_lobe_tilt_deg']):.1f} deg"
    if report['unaligned_lobe_tilt_toward'] != 'none':
        tilt += f" toward the {report['unaligned_lobe_tilt_toward']}"
    return '\n'.join([
        f"{title}: {report['verdict']}, {inputs['topology']} at {inputs['crossover_hz']:g} Hz",
        f"  Delay      woofer {report['woofer_delay_ms']:.4f} ms, tweeter {report['tweeter_delay_ms']:.4f} ms "
        f"(depth difference {report['delta_z_mm']:+g} mm, c {report['speed_of_sound_mps']:.1f} m/s)",
        f"  Level      woofer {report['woofer_trim_db']:.1f} dB, tweeter {report['tweeter_pad_db']:.1f} dB",
        f"  Polarity   tweeter {polarity}",
        f"  Ripple     {report['unaligned_ripple_db']:.2f} dB unaligned, {report['aligned_ripple_db']:.2f} dB aligned, "
        f"{report['crossover_dip_recovered_db']:.2f} dB recovered",
        f"  Null check {report['polarity_check_null_depth_db']:.1f} dB with the tweeter polarity flipped",
        f"  Lobing     spacing {report['spacing_ratio']:.2f} wavelengths, tilt {tilt} unaligned, 0.0 deg aligned",
        f"  Protection tweeter high-pass {report['tweeter_hpf_hz']:g} Hz (floor {report['tweeter_hpf_floor_hz']:g} Hz), "
        f"woofer subsonic {'none' if subsonic is None else f'{subsonic:g} Hz'}, limiter {report['limiter_db']:g} dBFS",
        f"  DSP linter {report['lint']['verdict']}",
        '  Flags      ' + ', '.join(report['flags']), report['safety_note']])


def _parser():
    parser = argparse.ArgumentParser(prog='python3 -m garage_audio.biamp_crossover_alignment_engine',
                                     description='Two-way bi-amp crossover alignment. Read-only.', allow_abbrev=False)
    parser.add_argument('--preset', default=DEFAULT_PRESET, help=f'start from this preset (default {DEFAULT_PRESET})')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print the report as JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    parser.add_argument('--list-presets', action='store_true')
    parser.add_argument('--topology', help=', '.join(TOPOLOGIES))
    parser.add_argument('--woofer-enclosure-type', help=', '.join(ENCLOSURES))
    for name, (low, high, unit) in LIMITS.items():
        parser.add_argument('--' + name.replace('_', '-'), type=float, metavar=unit.upper(),
                            help=f'{low:g} to {high:g}')
    for name, reason in UNSAFE_FLAGS.items():
        parser.add_argument('--' + name.replace('_', '-'), action='store_true', default=None,
                            help='always refused: ' + reason)
    return parser


def main(argv=None):
    """0 is safe (pass or warn), 2 refused or invalid."""
    args = _parser().parse_args(argv)
    try:
        if args.list_presets:
            if args.json:
                print(json.dumps({name: item[0] for name, item in PRESETS.items()}, indent=2))
            else:
                print('\n'.join(f'{name:<40}{item[0]}' for name, item in PRESETS.items()))
            return 0
        values = preset_values(args.preset)
        given = {name: getattr(args, name) for name in DEFAULTS if getattr(args, name) is not None}
        if given.get('woofer_enclosure_type') == 'sealed':      # the port of the preset is gone too
            values.update(woofer_fb_hz=None, woofer_subsonic_hpf_hz=None)
        elif 'woofer_fb_hz' in given:                           # and its high-pass was for the other tuning
            values['woofer_subsonic_hpf_hz'] = None
        report, config = _evaluate({**values, **given})
    except CrossoverAlignmentError as error:
        if args.json:
            print(json.dumps(error_payload(error), indent=2))
        print('refused: ' + error.message.encode('ascii', 'backslashreplace').decode('ascii'), file=sys.stderr)
        return 2
    if args.emit_yaml:
        sys.stdout.write(render_yaml(config))
    elif args.json:
        print(json.dumps({'preset': args.preset, 'overrides': given, **report}, indent=2, allow_nan=False))
    else:
        print(format_report(report, args.preset + (' (changed)' if given else '')))
    return 0


if __name__ == '__main__':
    sys.exit(main())
