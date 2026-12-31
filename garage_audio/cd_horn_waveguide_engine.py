"""Pattern control, directivity and cut-only mass-rolloff EQ of a constant-directivity (CD) horn (stdlib only).

``analyze`` takes the nominal coverage and the mouth of a horn or waveguide, the mass breakpoint of its compression
driver and the sensitivities of horn and woofer:

    directivity factor       Q_dir = 41253 / (H_deg * V_deg)
    directivity index        DI_db = 10 log10(Q_dir)
    pattern-control cutoff   f_pc_h = 343.0 / (mouth_width_m * sin(radians(H_deg / 2)))
                             f_pc_v = 343.0 / (mouth_height_m * sin(radians(V_deg / 2)))
    mass rolloff             rolloff_db = 6.0206 * log2(upper_target_hz / mass_breakpoint_hz)
    CD shelf                 cd_shelf_cut_db = max(max_cd_cut_db, -rolloff_db)                      always <= 0
    horn after the shelf     effective_horn_sens_db = driver_sens_db_1w1m + cd_shelf_cut_db
    sensitivity margin       margin_db = effective_horn_sens_db - woofer_sens_db_1w1m
    level-match pad          level_match_pad_db = min(0, -margin_db)                                always <= 0

The usual CD equalization lifts the treble above the mass breakpoint. This engine never does. It lowers what is below
the breakpoint with a Lowshelf, which spends surplus horn sensitivity instead of amplifier power and diaphragm travel.

The emitted CamillaDSP configuration is for a stereo two-way: a fourth-order Linkwitz-Riley crossover, made of two
second-order sections per side, the shelf and the pad on the horns, and a limiter last on all four outputs.

Limits of the model: the coverage angles are nominal, the rolloff is a straight line on a logarithmic axis, and a
shelf is only an approximation of its inverse: with its corner on the breakpoint it leaves a hump there, which
``residual_peak`` estimates. Nothing here plays sound, opens a device or applies a setting, and the same input always
gives the same result.
"""
import argparse
import json
import math
import os
import sys

from .dsp_linter import analyze_chain_response, lint_dsp_config
from .multi_seat_eq_consensus_engine import parse_emitted_yaml, to_yaml

SCHEMA_VERSION = 1
SPEED_OF_SOUND_MPS = 343.0
SPHERE_SQUARE_DEGREES = 41253.0
DB_PER_OCTAVE = 6.0206
SAMPLE_RATE_HZ = 48000
CHUNK_SIZE = 1024
BUTTERWORTH_Q = 0.7071                      # two equal sections in series make one Linkwitz-Riley filter

# ---- hard safety limits; no option relaxes them, and both ends are allowed unless a check says otherwise
NOMINAL_H_DEG = (20.0, 180.0)
NOMINAL_V_DEG = (15.0, 180.0)
MAX_MOUTH_M = 2.0
MIN_CROSSOVER_HZ = 800.0
MAX_UPPER_TARGET_HZ = 22000.0
MAX_SHELF_Q = 0.7071
MAX_CD_CUT_DB = (-24.0, 0.0)                # -18 to 0 is the usual range
LIMITER_DBFS = (-12.0, -0.1)
SENSITIVITY_DB = (60.0, 130.0)              # plausibility only

# ---- flags
CD_CUT_ONLY_SHELF_ACTIVE = 'CD_CUT_ONLY_SHELF_ACTIVE'
HORN_LOSES_PATTERN_CONTROL_BELOW_XO = 'HORN_LOSES_PATTERN_CONTROL_BELOW_XO'
CD_ROLLOFF_CLAMPED_TO_MAX_CUT = 'CD_ROLLOFF_CLAMPED_TO_MAX_CUT'
HORN_SENSITIVITY_SURPLUS_OK = 'HORN_SENSITIVITY_SURPLUS_OK'
HORN_BELOW_WOOFER_SENS_WARN = 'HORN_BELOW_WOOFER_SENS_WARN'
CD_HORN_OPTIMAL = 'CD_HORN_OPTIMAL'
WARNING_FLAGS = (HORN_LOSES_PATTERN_CONTROL_BELOW_XO, CD_ROLLOFF_CLAMPED_TO_MAX_CUT, HORN_BELOW_WOOFER_SENS_WARN)

SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied.'
DEFAULTS = {'shelf_q': 0.55, 'max_cd_cut_db': -12.0, 'limiter_db': -1.0, 'allow_positive_cd_boost': False}
NUMBERS = {
    'nominal_h_deg': 'nominal horizontal coverage in degrees, 20 to 180',
    'nominal_v_deg': 'nominal vertical coverage in degrees, 15 to 180',
    'mouth_width_m': 'inner width of the mouth in meters, above 0 to 2',
    'mouth_height_m': 'inner height of the mouth in meters, above 0 to 2',
    'mass_breakpoint_hz': 'mass breakpoint of the compression driver, between crossover and upper target',
    'upper_target_hz': 'top of the compensated band in Hz, at most 22000',
    'crossover_hz': 'crossover and horn high-pass in Hz, at least 800',
    'driver_sens_db_1w1m': 'sensitivity of the driver on its horn in dB, 1 W at 1 m',
    'woofer_sens_db_1w1m': 'sensitivity of the woofer in dB, 1 W at 1 m',
    'shelf_q': 'Q of the shelf, above 0 to 0.7071 (default 0.55)',
    'max_cd_cut_db': 'deepest shelf cut in dB, -24 to 0 (default -12)',
    'limiter_db': 'limiter ceiling in dBFS, -12 to -0.1 (default -1)',
}
FIELDS = (*NUMBERS, 'allow_positive_cd_boost')


class CdHornError(ValueError):
    """An input that cannot be used, with a stable ``code``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message = message
        self.code = code


class UnsafeRequestError(CdHornError):
    """A request that breaks a hard safety limit."""

    def __init__(self, message):
        super().__init__(message, 'unsafe_request')


# ---- input ---------------------------------------------------------------------------------------
def _number(value, field):
    try:
        usable = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        usable = False
    if not usable:
        raise CdHornError(f'{field}: must be a finite number')
    return float(value) + 0.0               # no -0.0


def _within(values, field, limits, unit=''):
    if not limits[0] <= values[field] <= limits[1]:
        raise UnsafeRequestError(f'{field}: must be from {limits[0]:g} to {limits[1]:g}{unit}, got {values[field]:g}')


def validate(values):
    """The checked inputs with their defaults. Raises ``CdHornError`` for anything unusable or unsafe."""
    if not isinstance(values, dict):
        raise CdHornError('input: must be an object')
    unknown = sorted(str(key) for key in values if key not in FIELDS)
    if unknown:
        raise CdHornError(f"input: unknown field {', '.join(unknown)}")
    merged = {**DEFAULTS, **values}
    missing = [field for field in FIELDS if field not in merged]
    if missing:
        raise CdHornError(f"input: missing {', '.join(missing)}")
    boost = merged['allow_positive_cd_boost']
    if type(boost) is not bool:
        raise CdHornError('allow_positive_cd_boost: must be true or false')
    if boost:
        raise UnsafeRequestError('allow_positive_cd_boost: refused, a treble boost overdrives the compression driver; '
                                 'the mass rolloff is compensated with cuts only')
    found = {field: _number(merged[field], field) for field in NUMBERS}
    if found['crossover_hz'] < MIN_CROSSOVER_HZ:
        raise UnsafeRequestError(f"crossover_hz: must be at least {MIN_CROSSOVER_HZ:g} Hz to protect the compression "
                                 f"driver, got {found['crossover_hz']:g}")
    if found['upper_target_hz'] > MAX_UPPER_TARGET_HZ:
        raise UnsafeRequestError(f"upper_target_hz: must be at most {MAX_UPPER_TARGET_HZ:g} Hz, "
                                 f"got {found['upper_target_hz']:g}")
    if not found['crossover_hz'] < found['mass_breakpoint_hz'] < found['upper_target_hz']:
        raise UnsafeRequestError('mass_breakpoint_hz: must be above crossover_hz and below upper_target_hz, '
                                 f"got {found['mass_breakpoint_hz']:g}")
    _within(found, 'nominal_h_deg', NOMINAL_H_DEG, ' degrees')
    _within(found, 'nominal_v_deg', NOMINAL_V_DEG, ' degrees')
    for field, top, unit in (('mouth_width_m', MAX_MOUTH_M, ' m'), ('mouth_height_m', MAX_MOUTH_M, ' m'),
                             ('shelf_q', MAX_SHELF_Q, '')):
        if not 0.0 < found[field] <= top:
            raise UnsafeRequestError(f'{field}: must be above 0 and at most {top:g}{unit}, got {found[field]:g}')
    _within(found, 'max_cd_cut_db', MAX_CD_CUT_DB, ' dB')
    _within(found, 'limiter_db', LIMITER_DBFS, ' dBFS')
    _within(found, 'driver_sens_db_1w1m', SENSITIVITY_DB, ' dB')
    _within(found, 'woofer_sens_db_1w1m', SENSITIVITY_DB, ' dB')
    return {**found, 'allow_positive_cd_boost': False}


# ---- physics -------------------------------------------------------------------------------------
def directivity_factor(h_deg, v_deg):
    return SPHERE_SQUARE_DEGREES / (h_deg * v_deg)


def directivity_index_db(h_deg, v_deg):
    return 10.0 * math.log10(directivity_factor(h_deg, v_deg))


def pattern_control_hz(mouth_m, coverage_deg):
    """The frequency below which a mouth of this size no longer holds the coverage angle in its plane."""
    return SPEED_OF_SOUND_MPS / (mouth_m * math.sin(math.radians(coverage_deg / 2.0)))


def mass_rolloff_db(upper_hz, breakpoint_hz):
    """The loss at ``upper_hz``, as a positive number."""
    return DB_PER_OCTAVE * math.log2(upper_hz / breakpoint_hz)


def cd_shelf_cut_db(rolloff_db, max_cut_db):
    return min(0.0, max(max_cut_db, -rolloff_db)) + 0.0


def level_match_pad_db(margin_db):
    return min(0.0, -margin_db) + 0.0


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _biquad(kind, freq, q, **more):
    return {'type': 'Biquad', 'parameters': {'type': kind, 'freq': round(freq, 4), 'q': round(q, 6), **more}}


def build_camilladsp_config(inputs, cut_db, pad_db):
    """The configuration as a dict. Outputs 0 and 1 are the woofers, 2 and 3 the horns."""
    crossover = inputs['crossover_hz']
    cut_db, pad_db = round(cut_db, 4) + 0.0, round(pad_db, 4) + 0.0
    horn = {f'horn_highpass_{index}': _biquad('Highpass', crossover, BUTTERWORTH_Q) for index in (1, 2)}
    if cut_db < 0:
        horn['cd_shelf_cut'] = _biquad('Lowshelf', inputs['mass_breakpoint_hz'], inputs['shelf_q'], gain=cut_db)
    if pad_db < 0:
        horn['horn_level_match'] = {'type': 'Gain', 'parameters': {'gain': pad_db, 'inverted': False, 'mute': False}}
    woofer = {f'woofer_lowpass_{index}': _biquad('Lowpass', crossover, BUTTERWORTH_Q) for index in (1, 2)}
    limiter = {'type': 'Limiter', 'parameters': {'clip_limit': round(inputs['limiter_db'], 4), 'soft_clip': False}}
    device = {'type': 'Alsa', 'format': 'S32_LE'}
    routes = [{'dest': dest, 'sources': [{'channel': dest % 2, 'gain': 0.0, 'inverted': False}]} for dest in range(4)]
    return {
        'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
                    'capture': {**device, 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER'},
                    'playback': {**device, 'channels': 4, 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
        'mixers': {'two_way': {'channels': {'in': 2, 'out': 4}, 'mapping': routes}},
        'filters': {**woofer, **horn, 'limiter': limiter},
        'pipeline': [{'type': 'Mixer', 'name': 'two_way'},
                     {'type': 'Filter', 'channels': [0, 1], 'names': [*woofer, 'limiter']},
                     {'type': 'Filter', 'channels': [2, 3], 'names': [*horn, 'limiter']}]}


def audit_config(config):
    """(lint result, every broken rule) of a configuration of ``build_camilladsp_config``."""
    report = lint_dsp_config(config, speaker_mode='biamp', tweeter_channels=[2, 3],
                             tweeter_hpf_floor_hz=MIN_CROSSOVER_HZ)
    lint = {key: report[key] for key in ('verdict', 'violations', 'warnings')}
    found = [*lint['violations'], *lint['warnings']]
    for name, item in config['filters'].items():
        kind, values = item['type'], item['parameters']
        if values.get('gain', 0.0) > 0:
            found.append(f'{name}: boosts.')
        if kind == 'Biquad' and not 0 < values['q'] <= MAX_SHELF_Q:
            found.append(f'{name}: Q must be above 0 and at most {MAX_SHELF_Q:g}.')
        if kind == 'Biquad' and values['type'] == 'Highpass' and values['freq'] < MIN_CROSSOVER_HZ:
            found.append(f'{name}: below {MIN_CROSSOVER_HZ:g} Hz.')
        if kind == 'Limiter' and not LIMITER_DBFS[0] <= values['clip_limit'] <= LIMITER_DBFS[1]:
            found.append(f'{name}: outside {LIMITER_DBFS[0]:g} to {LIMITER_DBFS[1]:g} dBFS.')
    if lint['verdict'] != 'pass' and not found:
        found.append('dsp_linter does not pass the configuration.')
    return lint, found


def _yaml_text(name, config):
    notes = (f'Cut-only CD horn crossover: {name}',
             'Outputs: 0 woofer left, 1 woofer right, 2 horn left, 3 horn right',
             'Replace both device names, and set the format and channel counts of your interface.',
             'Never boost, never lower the horn high-pass and never remove the limiter.')
    return '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(config), ''])


def shelf_response(config, frequencies_hz):
    """The gain in dB of the shelf alone at each frequency, from the filter itself."""
    if 'cd_shelf_cut' not in config['filters']:
        return [0.0 for _ in frequencies_hz]
    alone = {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE,
                         'capture': {'type': 'Stdin', 'channels': 1, 'format': 'F32_LE'},
                         'playback': {'type': 'Stdout', 'channels': 1, 'format': 'F32_LE'}},
             'filters': {'cd_shelf_cut': config['filters']['cd_shelf_cut']},
             'pipeline': [{'type': 'Filter', 'channels': [0], 'names': ['cd_shelf_cut']}]}
    result = analyze_chain_response(alone, sample_rate_hz=SAMPLE_RATE_HZ, frequencies_hz=list(frequencies_hz))
    return result['channels'][0]['magnitude_db']


def residual_peak(inputs, config, cut_db):
    """(level in dB, frequency) of the highest hump that shelf and driver leave between crossover and upper target.

    The driver is taken as a first-order low-pass at the mass breakpoint. 0 dB is the plateau below the shelf.
    """
    low, high = inputs['crossover_hz'], inputs['upper_target_hz']
    steps = max(1, math.ceil(12 * math.log2(high / low)))
    grid = [round(low * (high / low) ** (index / steps), 2) for index in range(steps + 1)]
    levels = [gain - cut_db - 10.0 * math.log10(1.0 + (freq / inputs['mass_breakpoint_hz']) ** 2)
              for freq, gain in zip(grid, shelf_response(config, grid))]
    peak = max(levels)
    return peak, grid[levels.index(peak)]


# ---- report --------------------------------------------------------------------------------------
def _flags(inputs, cutoff_h, rolloff, margin):
    flags = [CD_CUT_ONLY_SHELF_ACTIVE] if inputs['max_cd_cut_db'] < 0 else []
    if inputs['crossover_hz'] < cutoff_h:
        flags.append(HORN_LOSES_PATTERN_CONTROL_BELOW_XO)
    if -rolloff < inputs['max_cd_cut_db']:
        flags.append(CD_ROLLOFF_CLAMPED_TO_MAX_CUT)
    flags.append(HORN_SENSITIVITY_SURPLUS_OK if margin >= 0 else HORN_BELOW_WOOFER_SENS_WARN)
    if not set(flags) & set(WARNING_FLAGS):
        flags.append(CD_HORN_OPTIMAL)
    return flags


def analyze(values, name='custom'):
    """The full report for a dict of inputs or the name of a preset, with the checked YAML text in ``yaml``."""
    if isinstance(values, str):
        name, values = values, preset_inputs(values)
    if not isinstance(name, str) or not name.replace('_', '').isalnum() or not name.isascii():
        raise CdHornError('name: must be letters, digits and underscores')
    inputs = validate(values)
    h_deg, v_deg = inputs['nominal_h_deg'], inputs['nominal_v_deg']
    cutoff_h = pattern_control_hz(inputs['mouth_width_m'], h_deg)
    cutoff_v = pattern_control_hz(inputs['mouth_height_m'], v_deg)
    rolloff = mass_rolloff_db(inputs['upper_target_hz'], inputs['mass_breakpoint_hz'])
    cut = cd_shelf_cut_db(rolloff, inputs['max_cd_cut_db'])
    effective = inputs['driver_sens_db_1w1m'] + cut
    margin = effective - inputs['woofer_sens_db_1w1m']
    pad = level_match_pad_db(margin)
    flags = _flags(inputs, cutoff_h, rolloff, margin)

    text = _yaml_text(name, build_camilladsp_config(inputs, cut, pad))
    config = parse_emitted_yaml(text)
    lint, broken = audit_config(config)       # the emitted text itself is what gets checked
    if broken:
        raise CdHornError('emitted configuration refused: ' + ' '.join(broken), 'lint_failed')
    peak, peak_hz = residual_peak(inputs, config, cut)

    results = {
        'directivity_factor': directivity_factor(h_deg, v_deg),
        'directivity_index_db': directivity_index_db(h_deg, v_deg),
        'pattern_control_h_hz': cutoff_h, 'pattern_control_v_hz': cutoff_v,
        'rolloff_db': rolloff, 'cd_shelf_cut_db': cut, 'uncompensated_rolloff_db': rolloff + cut,
        'effective_horn_sens_db': effective, 'sensitivity_margin_db': margin, 'level_match_pad_db': pad,
        'residual_peak_db': peak, 'residual_peak_hz': peak_hz}
    return {
        'schema_version': SCHEMA_VERSION, 'name': name, 'applied': False, 'live_sound_changed': False,
        'verdict': 'warn' if set(flags) & set(WARNING_FLAGS) else 'pass', 'flags': flags, 'inputs': inputs,
        **{key: round(value, 4) + 0.0 for key, value in results.items()},
        'horizontal_control_at_crossover': inputs['crossover_hz'] >= cutoff_h,
        'vertical_control_at_crossover': inputs['crossover_hz'] >= cutoff_v,
        'lint': lint, 'yaml': text, 'safety_note': SAFETY_NOTE}


def emit_camilladsp_yaml(values, name='custom'):
    """The YAML text of ``analyze``, which has passed the audit and the linter."""
    return analyze(values, name)['yaml']


# ---- presets -------------------------------------------------------------------------------------
def _preset(h_deg, v_deg, width, height, breakpoint_hz, upper, crossover, driver, woofer, **more):
    return dict(zip(NUMBERS, (h_deg, v_deg, width, height, breakpoint_hz, upper, crossover, driver, woofer)), **more)


_ECONOWAVE = _preset(90, 50, 0.305, 0.152, 3500, 13000, 1600, 108, 95)
PRESETS = {
    'econowave_90x50_1600hz_optimal': (
        '90x50 waveguide with a 12 inch wide mouth over a 12 inch woofer', _ECONOWAVE),
    'pa_90x60_high_di_1200hz_pattern_warn': (
        'WARN: 90x60 PA horn that is crossed below its pattern control',
        _preset(90, 60, 0.28, 0.20, 3500, 12000, 1200, 110, 96)),
    'wide_120x60_shallow_mouth_garage_coverage': (
        '120x60 horn with a wide, low mouth that covers a two-car garage',
        _preset(120, 60, 0.36, 0.15, 3200, 12000, 1500, 107, 94)),
    'heavy_diaphragm_low_fmb_clamped_cut': (
        'WARN: heavy diaphragm with a low breakpoint, its rolloff exceeds the deepest cut',
        _preset(90, 40, 0.457, 0.26, 2500, 16000, 1200, 109, 95)),
    'unsafe_positive_cd_highshelf_boost': (
        'REFUSED: asks for a treble boost', {**_ECONOWAVE, 'allow_positive_cd_boost': True}),
    'unsafe_crossover_600hz': (
        'REFUSED: crosses the compression driver at 600 Hz', {**_ECONOWAVE, 'crossover_hz': 600}),
}


def preset_inputs(name):
    """A new dict with the inputs of a preset."""
    if not isinstance(name, str) or name not in PRESETS:
        raise CdHornError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return dict(PRESETS[name][1])


def list_presets():
    """Every preset and whether it is refused."""
    result = []
    for name, (description, values) in PRESETS.items():
        try:
            validate(values)
            refused = False
        except CdHornError:
            refused = True
        result.append({'name': name, 'refused': refused, 'description': description})
    return result


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    """A report for people."""
    inputs = report['inputs']
    lines = [f"{report['name']}: {report['verdict']}",
             f"  Coverage            {inputs['nominal_h_deg']:g} x {inputs['nominal_v_deg']:g} degrees, "
             f"Q {report['directivity_factor']:.2f}, DI {report['directivity_index_db']:.2f} dB"]
    for label, axis in (('Horizontal', 'h'), ('Vertical', 'v')):
        held = report['horizontal_control_at_crossover' if axis == 'h' else 'vertical_control_at_crossover']
        lines.append(f"  {label + ' control':<19} above {report[f'pattern_control_{axis}_hz']:.0f} Hz, "
                     f"{'held' if held else 'NOT held'} at the {inputs['crossover_hz']:g} Hz crossover")
    lines += [f"  Mass rolloff        {report['rolloff_db']:.2f} dB from {inputs['mass_breakpoint_hz']:g} to "
              f"{inputs['upper_target_hz']:g} Hz",
              f"  CD Lowshelf         {report['cd_shelf_cut_db']:.2f} dB at {inputs['mass_breakpoint_hz']:g} Hz, "
              f"Q {inputs['shelf_q']:g}, {report['uncompensated_rolloff_db']:.2f} dB of rolloff left",
              f"  Predicted hump      {report['residual_peak_db']:+.2f} dB near {report['residual_peak_hz']:.0f} Hz, "
              'measure before adding a cut',
              f"  Horn after shelf    {report['effective_horn_sens_db']:.2f} dB, woofer "
              f"{inputs['woofer_sens_db_1w1m']:.2f} dB, margin {report['sensitivity_margin_db']:+.2f} dB",
              f"  Level-match pad     {report['level_match_pad_db']:.2f} dB",
              f"  Limiter             {inputs['limiter_db']:g} dBFS on every output",
              f"  Flags               {report['flags'][0]}",
              *(f"{'':22}{flag}" for flag in report['flags'][1:]),
              f"  dsp_linter          {report['lint']['verdict']}, {len(report['lint']['violations'])} violations, "
              f"{len(report['lint']['warnings'])} warnings",
              report['safety_note']]
    return '\n'.join(lines)


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.cd_horn_waveguide_engine', allow_abbrev=False,
        description='Pattern control, directivity and cut-only mass-rolloff EQ of a CD horn. Read-only.',
        epilog='Exit status: 0 analysed, also with warnings; 2 refused, unusable or unknown preset.')
    parser.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    parser.add_argument('--list-presets', action='store_true', help='list the presets')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    group = parser.add_argument_group('inputs', 'Alone, or to change a value of --preset.')
    for field, text in NUMBERS.items():
        group.add_argument('--' + field.replace('_', '-'), type=float, metavar='X', help=text)
    group.add_argument('--allow-positive-cd-boost', action='store_true', default=None, help='always refused')
    return parser


def _run(argv):
    parser = _parser()
    options = parser.parse_args(argv)
    given = {field: getattr(options, field) for field in FIELDS if getattr(options, field) is not None}
    if options.list_presets:
        if options.preset is not None or given or options.emit_yaml:
            parser.error('--list-presets goes only with --json')
        found = list_presets()
        print(json.dumps({'schema_version': SCHEMA_VERSION, 'presets': found}, indent=2) if options.json else
              '\n'.join(f"{item['name']:<42} {item['description']}" for item in found))
        return 0
    if options.preset is None and not given:
        parser.error('one of --preset, --list-presets or the inputs is required')
    try:
        values = {**(preset_inputs(options.preset) if options.preset is not None else {}), **given}
        name = options.preset if options.preset is not None else 'custom'
        report = analyze(values, f'{name}_modified' if options.preset is not None and given else name)
    except CdHornError as error:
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
    """Run the command line. 0 is a finished analysis, 2 a refused or unusable input."""
    try:
        code = _run(argv)
        sys.stdout.flush()
        return code
    except BrokenPipeError:                 # the reader left, as with ``| head``
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


if __name__ == '__main__':
    sys.exit(main())
