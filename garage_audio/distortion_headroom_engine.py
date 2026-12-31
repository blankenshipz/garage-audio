"""Harmonic distortion, clipping classification and a cut-only clean-headroom ceiling (stdlib only).

``analyze(values)`` takes the second to fifth harmonic of one distortion measurement, each in dB below the fundamental,
and returns a plain JSON dict. ``dsp_config(values)`` returns the matching CamillaDSP configuration and ``render_yaml``
its text. Every refused request raises ``DistortionHeadroomError``: nothing is clamped into range.

* Harmonic amplitude a_k = 10^(-h_k / 20), so 40 dB below the fundamental is 1 %.
* THD = sqrt(a_2^2 + a_3^2 + a_4^2 + a_5^2), relative to the fundamental.
* Odd to even = 20 log10(sqrt(a_3^2 + a_5^2) / sqrt(a_2^2 + a_4^2)). Symmetric clipping makes odd harmonics.
* Cut = -0.5 x (THD dB - limit dB), kept within -18 to -1 dB, and only when THD is above the limit of the band.

The cut assumes that THD falls 2 dB for each dB less drive. That is right for the third harmonic; a second harmonic falls
only about 1 dB, so the cut is an estimate and the measurement has to be repeated after it.

Read-only: nothing here plays sound, writes a file or applies a setting.
"""
import argparse
import json
import math
import sys

from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
HARMONICS = (2, 3, 4, 5)
ENCLOSURES = ('sealed', 'ported')
# Highest clean THD in percent. In dB: -20, -30.46, -36.48 and -40; the calculation uses the exact value.
BAND_LIMITS_PCT = {'subwoofer': 10.0, 'woofer': 3.0, 'midrange': 1.5, 'tweeter': 1.0}
CHANNELS = (0, 1)
SAMPLE_RATE_HZ = 48000

ODD_DOMINANT_DB = 6.0
RATIO_FLOOR = 1e-12
THD_DB_PER_DRIVE_DB = 2.0
MAX_CUT_DB, MIN_CUT_DB = -18.0, -1.0
MAX_MEASUREMENT_DBFS = -12.0
MIN_TWEETER_HPF_HZ = 800.0
MIN_SUBSONIC_HPF_HZ = 18.0
SUBSONIC_FB_RATIO = 0.75
BUTTERWORTH_Q = 0.7071                      # sqrt(0.5) rounded down, so that the high-pass never peaks

CLEAN = 'CLEAN_HEADROOM_VERIFIED'
CLIPPING = 'AMP_CLIPPING_ODD_HARMONIC_HAZARD'
EXCURSION = 'DRIVER_EXCURSION_NONLINEARITY_WARN'
ADVICE = {
    CLEAN: 'THD is within the limit of this band at the measured level. Nothing above that level was tested.',
    CLIPPING: 'Odd harmonics dominate, as when an amplifier clips. The added high-frequency energy can destroy '
              'tweeters: turn down, check the gain staging and measure again.',
    EXCURSION: 'THD is above the limit without the odd-harmonic pattern of clipping: the driver probably leaves its '
               'linear excursion. Turn down and measure again.',
}

# name: (lowest, highest, unit)
LIMITS = {
    'fundamental_spl_db': (60.0, 125.0, 'dB'),
    'test_freq_hz': (10.0, 20000.0, 'Hz'),
    **{f'h{k}_db_below_f1': (6.0, 120.0, 'dB') for k in HARMONICS},
    'drive_level_dbfs': (-40.0, 0.0, 'dBFS'),
    'measurement_level_dbfs': (-80.0, MAX_MEASUREMENT_DBFS, 'dBFS'),
    'limiter_db': (-12.0, -0.1, 'dBFS'),
    'fb_hz': (15.0, 150.0, 'Hz'),
    'subsonic_hpf_hz': (10.0, 200.0, 'Hz'),
    'tweeter_hpf_hz': (MIN_TWEETER_HPF_HZ, 20000.0, 'Hz'),
}
OPTIONAL = ('test_freq_hz', 'fb_hz', 'subsonic_hpf_hz', 'tweeter_hpf_hz')
# (name, which side is dangerous): the code of a number beyond that limit
UNSAFE_SIDES = {('measurement_level_dbfs', 'high'): 'unsafe_measurement_level',
                ('limiter_db', 'high'): 'unsafe_limiter', ('limiter_db', 'low'): 'unsafe_limiter',
                ('subsonic_hpf_hz', 'low'): 'unsafe_subsonic_hpf', ('tweeter_hpf_hz', 'low'): 'unsafe_tweeter_hpf'}
# Each of these asks for something that can destroy a driver. True is always refused.
UNSAFE_FLAGS = {
    'allow_amp_clipping': 'a clipping amplifier sends its harmonics to the tweeter: turn down instead',
    'allow_excessive_thd': 'the THD limit of a band cannot be waived: turn down instead',
    'allow_positive_eq_boost': 'the output is cut-only: a boost uses up the headroom that is being measured',
}
DEFAULTS = {
    'driver_band': None, 'fundamental_spl_db': None, 'test_freq_hz': None,
    **{f'h{k}_db_below_f1': None for k in HARMONICS},
    'drive_level_dbfs': None, 'measurement_level_dbfs': -15.0, 'limiter_db': -1.0,
    'enclosure_type': None, 'fb_hz': None, 'subsonic_hpf_hz': None, 'tweeter_hpf_hz': None,
    **dict.fromkeys(UNSAFE_FLAGS, False),
}


def _preset(band, spl, freq, harmonics, drive, **others):
    return {'driver_band': band, 'fundamental_spl_db': spl, 'test_freq_hz': freq, 'drive_level_dbfs': drive,
            **{f'h{k}_db_below_f1': value for k, value in zip(HARMONICS, harmonics)}, **others}


_WOOFER = _preset('woofer', 95.0, 100.0, (46.0, 52.0, 64.0, 70.0), -15.0, enclosure_type='sealed')
_TWEETER = _preset('tweeter', 98.0, 3000.0, (46.0, 54.0, 66.0, 72.0), -18.0, tweeter_hpf_hz=1200.0)
PRESETS = {
    'clean_12in_woofer_low_thd': ('12 inch woofer in a sealed box, well within its limits', _WOOFER),
    'ported_15in_sub_excursion_thd_trimmed': (
        'Ported 15 inch subwoofer driven past its linear excursion',
        _preset('subwoofer', 112.0, 35.0, (15.0, 18.0, 30.0, 34.0), -6.0, enclosure_type='ported', fb_hz=32.0)),
    'clipping_pa_amp_odd_harmonic_hazard': (
        'PA woofer on an amplifier that clips',
        _preset('woofer', 108.0, 200.0, (40.0, 22.0, 48.0, 28.0), -3.0, enclosure_type='sealed')),
    'horn_tweeter_protected_clean_headroom': ('Horn tweeter behind a 1200 Hz high-pass', _TWEETER),
    'unsafe_allow_amp_clipping': ('Refused: asks to accept a clipping amplifier',
                                  {**_WOOFER, 'allow_amp_clipping': True}),
    'unsafe_measurement_above_neg12_dbfs': ('Refused: measurement at -6 dBFS',
                                            {**_WOOFER, 'measurement_level_dbfs': -6.0}),
    'unsafe_tweeter_hpf_below_800hz': ('Refused: 500 Hz high-pass on a tweeter', {**_TWEETER, 'tweeter_hpf_hz': 500.0}),
}
SAFE_PRESETS = tuple(name for name in PRESETS if not name.startswith('unsafe_'))
SAFETY_NOTE = ('Calculated from entered values: repeat the measurement at low level after any change. '
               'Nothing was played or changed.')


class DistortionHeadroomError(ValueError):
    """A refused request, with a stable ``code``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message, self.code = message, code


def error_payload(error):
    return {'schema_version': SCHEMA_VERSION, 'verdict': 'refused', 'refused': True, 'applied': False,
            'live_sound_changed': False, 'error': {'code': error.code, 'message': error.message}}


# ---- input ---------------------------------------------------------------------------------------
def subsonic_floor_hz(fb_hz):
    return max(MIN_SUBSONIC_HPF_HZ, SUBSONIC_FB_RATIO * fb_hz)


def _number(name, value):
    low, high, unit = LIMITS[name]
    if type(value) not in (int, float) or not low <= value <= high:     # NaN fails every comparison
        code = None
        if type(value) in (int, float) and value == value:
            code = UNSAFE_SIDES.get((name, 'low' if value < low else 'high'))
        raise DistortionHeadroomError(f'{name}: must be a finite number from {low:g} to {high:g} {unit}',
                                      code or 'invalid_input')
    return float(value) + 0.0               # no -0.0


def _choice(name, value, choices):
    if not isinstance(value, str) or value not in choices:
        raise DistortionHeadroomError(f"{name}: must be one of {', '.join(choices)}")


def validate(values):
    """All inputs, with the defaults filled in and every safety bound checked."""
    if not isinstance(values, dict):
        raise DistortionHeadroomError('values: must be a dict')
    unknown = [name for name in values if name not in DEFAULTS]
    if unknown:
        raise DistortionHeadroomError(f'unknown input: {unknown[0]!r}')
    result = {**DEFAULTS, **values}
    for name, reason in UNSAFE_FLAGS.items():
        if type(result[name]) is not bool:
            raise DistortionHeadroomError(f'{name}: must be true or false')
        if result[name]:
            raise DistortionHeadroomError(f'{name}: {reason}', 'unsafe_override')
    _choice('driver_band', result['driver_band'], BAND_LIMITS_PCT)
    if result['enclosure_type'] is not None:
        _choice('enclosure_type', result['enclosure_type'], ENCLOSURES)
    for name in LIMITS:
        if result[name] is not None or name not in OPTIONAL:
            result[name] = _number(name, result[name])
    ported = result['enclosure_type'] == 'ported'
    if result['driver_band'] == 'tweeter':
        if result['tweeter_hpf_hz'] is None:
            raise DistortionHeadroomError(
                f'tweeter_hpf_hz: is mandatory for a tweeter, at {MIN_TWEETER_HPF_HZ:g} Hz or above',
                'unsafe_tweeter_hpf')
        if ported or result['subsonic_hpf_hz'] is not None:
            raise DistortionHeadroomError('driver_band: a tweeter has no ported box and no subsonic high-pass')
    elif result['tweeter_hpf_hz'] is not None:
        raise DistortionHeadroomError('tweeter_hpf_hz: only applies to a tweeter')
    if not ported:
        if result['fb_hz'] is not None:
            raise DistortionHeadroomError('fb_hz: only a ported box has a port tuning')
        return result
    if result['fb_hz'] is None:
        raise DistortionHeadroomError('fb_hz: is needed for a ported box', 'missing_port_tuning')
    floor = subsonic_floor_hz(result['fb_hz'])
    if result['subsonic_hpf_hz'] is None:
        result['subsonic_hpf_hz'] = floor
    elif result['subsonic_hpf_hz'] < floor:
        raise DistortionHeadroomError(
            f"subsonic_hpf_hz: {result['subsonic_hpf_hz']:g} Hz is below {floor:g} Hz, max(18, 0.75 x Fb) for this port",
            'unsafe_subsonic_hpf')
    return result


def preset_values(name):
    if not isinstance(name, str) or name not in PRESETS:
        raise DistortionHeadroomError(f"preset: must be one of {', '.join(PRESETS)}")
    return {**DEFAULTS, **PRESETS[name][1]}


# ---- physics -------------------------------------------------------------------------------------
def ratio_db(ratio):
    return 20.0 * math.log10(max(RATIO_FLOOR, ratio))


def harmonic_amplitude(db_below_f1):
    """Relative to the fundamental: 40 dB below is 0.01."""
    return 10 ** (-db_below_f1 / 20.0)


def harmonic_metrics(h2, h3, h4, h5):
    """THD and the balance of odd and even harmonics, from levels in dB below the fundamental."""
    a2, a3, a4, a5 = map(harmonic_amplitude, (h2, h3, h4, h5))
    thd = math.sqrt(a2 ** 2 + a3 ** 2 + a4 ** 2 + a5 ** 2)
    even, odd = math.sqrt(a2 ** 2 + a4 ** 2), math.sqrt(a3 ** 2 + a5 ** 2)
    return {'harmonic_amplitudes': {'h2': a2, 'h3': a3, 'h4': a4, 'h5': a5},
            'thd_ratio': thd, 'thd_percent': thd * 100.0, 'thd_db': ratio_db(thd),
            'even_ratio': even, 'odd_ratio': odd,
            'odd_to_even_db': 20.0 * math.log10(max(RATIO_FLOOR, odd) / max(RATIO_FLOOR, even))}


def band_limit_db(driver_band):
    return 20.0 * math.log10(BAND_LIMITS_PCT[driver_band] / 100.0)


def classify(thd_percent, odd_to_even_db, band_limit_pct):
    """THD equal to the limit is still clean."""
    if thd_percent <= band_limit_pct:
        return CLEAN
    return CLIPPING if odd_to_even_db >= ODD_DOMINANT_DB else EXCURSION


def clean_ceiling_cut_db(thd_percent, thd_db, driver_band):
    """0 when clean, otherwise from -18 to -1 dB."""
    if thd_percent <= BAND_LIMITS_PCT[driver_band]:
        return 0.0
    return max(MAX_CUT_DB, min(MIN_CUT_DB, -(thd_db - band_limit_db(driver_band)) / THD_DB_PER_DRIVE_DB))


# ---- configuration -------------------------------------------------------------------------------
def _up(value):
    """Six decimals, as in the YAML. A high-pass is rounded up, so that it never ends below its floor."""
    return math.ceil(round(value * 1e6, 3)) / 1e6


def _down(value):
    """Six decimals, rounded toward the lower level."""
    return math.floor(round(value * 1e6, 3)) / 1e6


def _build(inputs, cut_db):
    filters = {}
    if inputs['driver_band'] == 'tweeter':
        filters['tweeter_highpass'] = {'type': 'Biquad', 'parameters': {
            'type': 'Highpass', 'freq': _up(inputs['tweeter_hpf_hz']), 'q': BUTTERWORTH_Q}}
    elif inputs['subsonic_hpf_hz'] is not None:
        filters['subsonic_highpass'] = {'type': 'Biquad', 'parameters': {
            'type': 'Highpass', 'freq': _up(inputs['subsonic_hpf_hz']), 'q': BUTTERWORTH_Q}}
    if cut_db < 0:
        filters['clean_headroom_ceiling'] = {'type': 'Gain', 'parameters': {
            'gain': _down(cut_db), 'inverted': False, 'mute': False}}
    filters['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': _down(inputs['limiter_db'])}}
    return {
        'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024, 'volume_limit': 0.0,
                    'capture': {'type': 'Stdin', 'channels': 2, 'format': 'F32_LE'},
                    'playback': {'type': 'Stdout', 'channels': 2, 'format': 'F32_LE'}},
        'filters': filters,
        'pipeline': [{'type': 'Filter', 'channels': list(CHANNELS), 'names': list(filters)}]}


def lint_config(config, inputs):
    """The report of the DSP linter, with the floors of this driver."""
    tweeter, ported = inputs['driver_band'] == 'tweeter', inputs['enclosure_type'] == 'ported'
    return lint_dsp_config(
        config, speaker_mode='biamp' if tweeter else 'stereo', tweeter_channels=list(CHANNELS) if tweeter else None,
        ported_sub_channels=list(CHANNELS) if ported else None, port_tuning_hz=inputs['fb_hz'] if ported else None)


def _evaluate(values):
    inputs = validate(values)
    band = inputs['driver_band']
    metrics = harmonic_metrics(*(inputs[f'h{k}_db_below_f1'] for k in HARMONICS))
    limit_pct, limit_db = BAND_LIMITS_PCT[band], band_limit_db(band)
    verdict = classify(metrics['thd_percent'], metrics['odd_to_even_db'], limit_pct)
    cut = clean_ceiling_cut_db(metrics['thd_percent'], metrics['thd_db'], band)
    needed = 0.0 if verdict == CLEAN else -(metrics['thd_db'] - limit_db) / THD_DB_PER_DRIVE_DB
    config = _build(inputs, cut)
    lint = lint_config(config, inputs)
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        raise DistortionHeadroomError('configuration: refused by the DSP linter: '
                                      + '; '.join([*lint['violations'], *lint['warnings']]), 'lint_failed')
    flags = [verdict]
    if cut < 0:
        flags.append('CLEAN_CEILING_CUT_APPLIED')
    flags += ['MEASUREMENT_CEILING_VERIFIED', 'CUT_ONLY_NO_BOOST_VERIFIED']     # validate() refused the rest
    return {
        'schema_version': SCHEMA_VERSION, 'verdict': 'pass' if verdict == CLEAN else 'warn',
        'refused': False, 'applied': False, 'live_sound_changed': False,
        'inputs': {name: value for name, value in inputs.items() if name not in UNSAFE_FLAGS},
        **metrics, 'band_limit_pct': limit_pct, 'band_limit_db': limit_db, 'classification': verdict,
        'clean_ceiling_cut_db': cut, 'clean_spl_ceiling_db': inputs['fundamental_spl_db'] + cut,
        # None when clean: how much further the driver could go was not measured.
        'estimated_drive_at_band_limit_dbfs': None if verdict == CLEAN else inputs['drive_level_dbfs'] + needed,
        'cut_reaches_band_limit_estimate': cut <= needed,
        'flags': flags,
        'safety': {'max_filter_gain_db': 0.0, 'measurement_ceiling_dbfs': MAX_MEASUREMENT_DBFS,
                   'limiter_db': inputs['limiter_db'], 'limiter_last': True,
                   'tweeter_hpf_hz': inputs['tweeter_hpf_hz'], 'subsonic_hpf_hz': inputs['subsonic_hpf_hz'],
                   'subsonic_floor_hz': subsonic_floor_hz(inputs['fb_hz']) if inputs['fb_hz'] else None},
        'lint': {key: lint[key] for key in ('verdict', 'violations', 'warnings')},
        'advice': ADVICE[verdict], 'safety_note': SAFETY_NOTE}, config


def analyze(values):
    """The report for one measurement. The verdict is pass if THD is clean, otherwise warn."""
    return _evaluate(values)[0]


def dsp_config(values):
    """The CamillaDSP configuration as a dict, with the same protection on both outputs."""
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
    raise DistortionHeadroomError('yaml: unsupported value', 'internal')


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
    inputs, safety = report['inputs'], report['safety']
    frequency = '' if inputs['test_freq_hz'] is None else f" at {inputs['test_freq_hz']:g} Hz"
    highpass = safety['tweeter_hpf_hz'] or safety['subsonic_hpf_hz']
    drive = report['estimated_drive_at_band_limit_dbfs']
    ceiling = 'clean at the measured level' if drive is None else f'limit reached near {drive:.1f} dBFS drive (estimate)'
    return '\n'.join([
        f"{title}: {report['verdict']}, {report['classification']}",
        f"  Measured   {inputs['driver_band']}, {inputs['fundamental_spl_db']:g} dB SPL{frequency}, "
        f"drive {inputs['drive_level_dbfs']:g} dBFS",
        f"  THD        {report['thd_percent']:.2f} % ({report['thd_db']:.2f} dB), "
        f"limit {report['band_limit_pct']:g} % ({report['band_limit_db']:.2f} dB)",
        f"  Odd/even   {report['odd_to_even_db']:+.2f} dB",
        f"  Ceiling    {report['clean_spl_ceiling_db']:.2f} dB SPL, cut {report['clean_ceiling_cut_db']:.2f} dB, {ceiling}",
        f"  Protection high-pass {'none' if highpass is None else f'{highpass:g} Hz'}, "
        f"limiter {inputs['limiter_db']:g} dBFS",
        f"  DSP linter {report['lint']['verdict']}",
        '  Flags      ' + ', '.join(report['flags']),
        '  ' + report['advice']])


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.distortion_headroom_engine', allow_abbrev=False,
        description='Harmonic distortion and clean headroom of a speaker. Read-only. Without arguments, all safe presets.')
    parser.add_argument('--preset', help='start from this preset; other inputs replace its values')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print the report as JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    parser.add_argument('--list-presets', action='store_true')
    parser.add_argument('--driver-band', help=', '.join(BAND_LIMITS_PCT))
    parser.add_argument('--enclosure-type', help=', '.join(ENCLOSURES))
    for name, (low, high, unit) in LIMITS.items():
        parser.add_argument('--' + name.replace('_', '-'), type=float, metavar=unit.upper(),
                            help=f'{low:g} to {high:g}')
    for name, reason in UNSAFE_FLAGS.items():
        parser.add_argument('--' + name.replace('_', '-'), action='store_true', default=None,
                            help='always refused: ' + reason)
    return parser


def _run(args):
    if args.list_presets:
        if args.json:
            return json.dumps({name: item[0] for name, item in PRESETS.items()}, indent=2)
        return '\n'.join(f'{name:<40}{item[0]}' for name, item in PRESETS.items())
    given = {name: getattr(args, name) for name in DEFAULTS if getattr(args, name) is not None}
    if args.preset is None and not given:
        if args.emit_yaml:
            raise DistortionHeadroomError('--emit-yaml: needs a --preset or the inputs of one speaker')
        reports = {name: analyze(preset_values(name)) for name in SAFE_PRESETS}
        if args.json:
            return json.dumps({'schema_version': SCHEMA_VERSION, 'presets': reports}, indent=2, allow_nan=False)
        return '\n\n'.join([*(format_report(report, name) for name, report in reports.items()), SAFETY_NOTE])
    values = {} if args.preset is None else preset_values(args.preset)
    if given.get('enclosure_type') == 'sealed':     # the port of the preset is gone too
        values.update(fb_hz=None, subsonic_hpf_hz=None)
    elif 'fb_hz' in given:                          # and its high-pass was for the other tuning
        values['subsonic_hpf_hz'] = None
    report, config = _evaluate({**values, **given})
    if args.emit_yaml:
        return render_yaml(config).rstrip('\n')
    if args.json:
        return json.dumps({'preset': args.preset, 'overrides': given, **report}, indent=2, allow_nan=False)
    title = args.preset + (' (changed)' if given else '') if args.preset else 'custom'
    return format_report(report, title) + '\n' + SAFETY_NOTE


def main(argv=None):
    """0 is safe (pass or warn), 2 refused or invalid."""
    args = _parser().parse_args(argv)
    try:
        print(_run(args))
    except DistortionHeadroomError as error:
        if args.json:
            print(json.dumps(error_payload(error), indent=2))
        print('refused: ' + error.message.encode('ascii', 'backslashreplace').decode('ascii'), file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
