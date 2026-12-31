"""Speaker wiring impedance and 70 V / 100 V transformer tap safety for several zones (stdlib only).

``evaluate(mode, ...)`` judges one amplifier channel and returns a plain JSON dict, ``evaluate_preset(name)`` does it for
an entry of PRESETS, ``camilladsp_config(result)`` and ``camilladsp_yaml(result)`` give the cut-only protection chain.
Every invalid or unsafe request raises ``MultizoneImpedanceTapError``, a ``ValueError``; the command exits with 2.

Mode ``low_z``: ordinary speakers on a 2 to 8 ohm amplifier. Z_i are the nominal impedances.

* parallel:         z_nom_eq = 1 / sum(1 / Z_i)
* series:           z_nom_eq = sum(Z_i)
* series_parallel:  the first n/2 speakers in series are branch A, the last n/2 are branch B, and the branches are
  parallel: z_nom_eq = 1 / (1 / sum(A) + 1 / sum(B)). n must be even and at least 4. Branches with different sums are
  refused, because they would share the current unevenly.
* z_min_eq = z_nom_eq * z_min_ratio. This takes all dips to be at the same frequency, which is the worst case.
* P_total = min(P_amp, P_amp * amp_min_load / z_nom_eq). The amplifier is taken as a constant voltage source that
  reaches P_amp at amp_min_load, so a higher load takes less power. The cap is there because a load below the minimum
  does not get more than the rated power: supply and protection limit it.
* Share of speaker i: parallel P_total * (1 / Z_i) / sum(1 / Z); series P_total * Z_i / sum(Z); series_parallel
  P_total / 2 * Z_i / sum(Z of its branch).
* amp_load_safe = z_nom_eq >= amp_min_load and z_min_eq >= 0.75 * amp_min_load
* Otherwise trim_db = min(0, 10 log10(z_nom_eq / amp_min_load), 10 log10(z_min_eq / (0.75 * amp_min_load))). The second
  term counts when the nominal load is low, the third when the dip is. This brings the *power* into the load back to
  the rating. The current stays above that of the minimum load by up to sqrt(amp_min_load / z_nom_eq), so the trim only
  lowers the stress. Rewiring is the repair, and is advised with it.

Mode ``constant_voltage``: transformer speakers on a 70 V or 100 V line.

* total_tap = sum(taps)
* safe_tap_budget = amp_rated * headroom_limit_fraction            (0.80 keeps 20 % for the transformers)
* utilization_pct = 100 * total_tap / amp_rated
* equivalent_line_impedance = line_voltage^2 / total_tap
* if safe_tap_budget < total_tap <= amp_rated: trim_db = 10 log10(safe_tap_budget / total_tap)
* The flux in the core is proportional to voltage / frequency, so a high-pass of at least 60 Hz is mandatory.

Results are rounded to 6 decimals, the trim downwards, so that it never cuts too little. Comparisons with a limit
forgive a relative error of 1e-9, which is only the rounding of floating point.

The chain is Highpass (second-order Butterworth), Gain if a trim is needed, Limiter last, the same on both outputs. It is
given out only if garage_audio.dsp_linter finds no violation and no warning.

Read-only: nothing here plays sound, writes a file or applies a setting. It calculates from stated values and measures
nothing.
"""
import argparse
import copy
import json
import math
import sys

from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
MODES = ('low_z', 'constant_voltage')
TOPOLOGIES = ('parallel', 'series', 'series_parallel')
LINE_VOLTAGES_V = (70.0, 100.0)

SHORT_CIRCUIT_FLOOR_OHM = 1.5
DIP_ALLOWANCE = 0.75                        # an amplifier for 4 ohm accepts the dips of a 4 ohm speaker, to 3 ohm
MIN_LOW_Z_HPF_HZ = 18.0
MIN_TRANSFORMER_HPF_HZ = 60.0
MAX_HPF_HZ = 1000.0
MAX_HEADROOM_FRACTION = 0.85
LIMITER_RANGE_DB = (-12.0, -0.1)
SMALLEST, LARGEST, MAX_SPEAKERS = 0.01, 1e6, 256
SAMPLE_RATE_HZ = 48000
TOLERANCE = 1e-9

DEFAULT_LIMITER_DB = -1.0
DEFAULT_Z_MIN_RATIO = 0.75
DEFAULT_HEADROOM_FRACTION = 0.80
DEFAULT_TRANSFORMER_HPF_HZ = 70.0

IMPEDANCE_LOAD_SAFE = 'IMPEDANCE_LOAD_SAFE'
LOW_Z_CAPPED = 'LOW_Z_BELOW_AMP_MIN_LOAD_CAPPED'
HEADROOM_SAFE = 'CONSTANT_VOLTAGE_HEADROOM_SAFE'
HEADROOM_CAPPED = 'CONSTANT_VOLTAGE_HEADROOM_CAPPED'
HPF_ACTIVE = 'TRANSFORMER_CORE_SATURATION_HPF_ACTIVE'
SERIES_NOTE = 'SERIES_WIRING_DAMPING_NOTE'
VERIFIED = 'NO_POSITIVE_GAIN_OR_UNSAFE_LOAD_VERIFIED'

PRESETS = {
    'two_8ohm_parallel_4ohm_amp_safe': {
        'description': 'Two 8 ohm garage speakers in parallel on a 4 ohm stable amplifier',
        'inputs': {'mode': 'low_z', 'wiring_topology': 'parallel', 'speaker_impedances_ohm': [8.0, 8.0],
                   'amp_min_load_ohm': 4.0, 'amp_power_at_min_load_w': 150.0}},
    'four_8ohm_series_parallel_8ohm_safe': {
        'description': 'Four 8 ohm speakers in series-parallel, 8 ohm in total',
        'inputs': {'mode': 'low_z', 'wiring_topology': 'series_parallel',
                   'speaker_impedances_ohm': [8.0, 8.0, 8.0, 8.0],
                   'amp_min_load_ohm': 4.0, 'amp_power_at_min_load_w': 150.0}},
    'two_8ohm_parallel_8ohm_amp_capped': {
        'description': 'Two 8 ohm speakers in parallel on an amplifier that needs 8 ohm: rewire, trim until then',
        'inputs': {'mode': 'low_z', 'wiring_topology': 'parallel', 'speaker_impedances_ohm': [8.0, 8.0],
                   'amp_min_load_ohm': 8.0, 'amp_power_at_min_load_w': 100.0}},
    'patio_70v_six_ceiling_speakers_safe': {
        'description': 'Six 15 W taps on a 120 W 70 V amplifier, 75 % of its rating',
        'inputs': {'mode': 'constant_voltage', 'line_voltage_v': 70.0, 'speaker_taps_w': [15.0] * 6,
                   'amp_rated_w': 120.0}},
    'patio_70v_90pct_headroom_capped': {
        'description': 'Six 15 W taps on a 100 W 70 V amplifier, 90 % of its rating: trimmed to 80 %',
        'inputs': {'mode': 'constant_voltage', 'line_voltage_v': 70.0, 'speaker_taps_w': [15.0] * 6,
                   'amp_rated_w': 100.0}},
    'unsafe_two_4ohm_parallel_short_circuit': {
        'description': 'REFUSED: two 4 ohm speakers in parallel that dip to 1.4 ohm',
        'inputs': {'mode': 'low_z', 'wiring_topology': 'parallel', 'speaker_impedances_ohm': [4.0, 4.0],
                   'z_min_ratio': 0.70, 'amp_min_load_ohm': 4.0, 'amp_power_at_min_load_w': 150.0}},
    'unsafe_70v_25hz_transformer_saturation': {
        'description': 'REFUSED: a 70 V line with a high-pass at only 25 Hz',
        'inputs': {'mode': 'constant_voltage', 'line_voltage_v': 70.0, 'speaker_taps_w': [15.0] * 6,
                   'amp_rated_w': 120.0, 'transformer_hpf_hz': 25.0}},
}


class MultizoneImpedanceTapError(ValueError):
    """An invalid or unsafe request. ``code`` is ``invalid_input``, ``unsafe_request`` or ``lint_failed``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message, self.code = message, code


def _unsafe(message):
    return MultizoneImpedanceTapError(message, 'unsafe_request')


# ---- values --------------------------------------------------------------------------------------
def _number(value, name):
    if value is None:
        raise MultizoneImpedanceTapError(f'{name} is required')
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MultizoneImpedanceTapError(f'{name} must be a number')
    try:
        value = float(value)
    except OverflowError:
        value = math.inf
    if not math.isfinite(value):
        raise MultizoneImpedanceTapError(f'{name} must be finite')
    return value


def _positive(value, name):
    value = _number(value, name)
    if not SMALLEST <= value <= LARGEST:
        raise MultizoneImpedanceTapError(f'{name} must be positive, from {SMALLEST:g} to {LARGEST:g}; got {value:g}')
    return value


def _positives(values, name):
    if not isinstance(values, (list, tuple)):
        raise MultizoneImpedanceTapError(f'{name} must be a list of numbers')
    if not 1 <= len(values) <= MAX_SPEAKERS:
        raise MultizoneImpedanceTapError(f'{name} must have 1 to {MAX_SPEAKERS} entries; got {len(values)}')
    return [_positive(value, f'{name}[{index}]') for index, value in enumerate(values)]


def _choice(value, name, choices):
    if not isinstance(value, str) or value not in choices:
        raise MultizoneImpedanceTapError(f"{name} must be one of {', '.join(choices)}; got {value!r}")
    return value


def _highpass(value, name, floor, reason):
    value = _number(value, name)
    if value < floor:
        raise _unsafe(f'{name} must be at least {floor:g} Hz: {reason}; got {value:g}')
    if value > MAX_HPF_HZ:
        raise MultizoneImpedanceTapError(f'{name} must be at most {MAX_HPF_HZ:g} Hz; got {value:g}')
    return value


def _limiter(value):
    value = _number(value, 'limiter_db')
    low, high = LIMITER_RANGE_DB
    if not low <= value <= high:
        raise _unsafe(f'limiter_db must be from {low:g} to {high:g} dBFS; got {value:g}')
    return value


def _below(value, limit):
    return value < limit * (1 - TOLERANCE)


def _tidy(value):
    return round(value, 6)


def _cut_db(ratio):
    """10 log10(ratio) as a cut, rounded downwards. Never above 0."""
    if ratio >= 1 - TOLERANCE:
        return 0.0
    return min(0.0, round(math.floor(10 * math.log10(ratio) * 1e6) / 1e6, 6))


# ---- low impedance -------------------------------------------------------------------------------
def equivalent_impedance_ohm(topology, impedances_ohm):
    """The nominal impedance of the whole wiring."""
    _choice(topology, 'wiring_topology', TOPOLOGIES)
    values = _positives(impedances_ohm, 'speaker_impedances_ohm')
    if topology == 'parallel':
        return 1 / math.fsum(1 / z for z in values)
    if topology == 'series':
        return math.fsum(values)
    if len(values) < 4 or len(values) % 2:
        raise _unsafe(f'series_parallel needs an even number of at least 4 speakers; got {len(values)}')
    half = len(values) // 2
    first, second = math.fsum(values[:half]), math.fsum(values[half:])
    if not math.isclose(first, second, rel_tol=TOLERANCE):
        raise _unsafe(f'series_parallel needs two equal branches; the first half has {first:g} ohm and the second '
                      f'{second:g} ohm, so they would share the current unevenly')
    return 1 / (1 / first + 1 / second)


def _power_shares(topology, values, total_w):
    if topology == 'parallel':
        weights = [1 / z for z in values]
        return [total_w * weight / math.fsum(weights) for weight in weights]
    if topology == 'series':
        return [total_w * z / math.fsum(values) for z in values]
    half = len(values) // 2
    return [total_w / 2 * z / math.fsum(branch) for branch in (values[:half], values[half:]) for z in branch]


def _load_safe(z_nom, z_ratio, amp_min):
    return not (_below(z_nom, amp_min) or _below(z_nom * z_ratio, DIP_ALLOWANCE * amp_min))


def _rewire(topology, values, z_ratio, amp_min):
    """The first wiring with a higher impedance that the amplifier accepts."""
    for other in {'parallel': ('series_parallel', 'series'), 'series_parallel': ('series',)}.get(topology, ()):
        try:
            z_nom = equivalent_impedance_ohm(other, values)
        except MultizoneImpedanceTapError:
            continue
        if len(values) > 1 and _load_safe(z_nom, z_ratio, amp_min):
            return {'topology': other, 'z_nom_eq_ohm': _tidy(z_nom),
                    'message': f'Rewire from {topology} to {other}: {z_nom:.4g} ohm nominal instead of '
                               f'{equivalent_impedance_ohm(topology, values):.4g} ohm.'}
    return {'topology': None, 'z_nom_eq_ohm': None,
            'message': 'No other wiring of these speakers suits this amplifier. Use speakers of a higher impedance, '
                       'fewer speakers per channel, or an amplifier rated for this load.'}


def _low_z(wiring_topology=None, speaker_impedances_ohm=None, z_min_ratio=DEFAULT_Z_MIN_RATIO, amp_min_load_ohm=None,
           amp_power_at_min_load_w=None, limiter_db=DEFAULT_LIMITER_DB, sub_hpf_hz=MIN_LOW_Z_HPF_HZ):
    topology = _choice(wiring_topology, 'wiring_topology', TOPOLOGIES)
    values = _positives(speaker_impedances_ohm, 'speaker_impedances_ohm')
    ratio = _number(z_min_ratio, 'z_min_ratio')
    if not 0 < ratio <= 1:
        raise MultizoneImpedanceTapError(f'z_min_ratio must be above 0 and at most 1; got {ratio:g}')
    amp_min = _positive(amp_min_load_ohm, 'amp_min_load_ohm')
    amp_power = _positive(amp_power_at_min_load_w, 'amp_power_at_min_load_w')
    limiter = _limiter(limiter_db)
    hpf = _highpass(sub_hpf_hz, 'sub_hpf_hz', MIN_LOW_Z_HPF_HZ, 'below that a speaker only moves and makes no sound')

    z_nom = equivalent_impedance_ohm(topology, values)
    z_min = z_nom * ratio
    for name, value in (('z_nom_eq_ohm', z_nom), ('z_min_eq_ohm', z_min)):
        if _below(value, SHORT_CIRCUIT_FLOOR_OHM):
            raise _unsafe(f'{name} is {value:.4g} ohm, below the short-circuit floor of {SHORT_CIRCUIT_FLOOR_OHM:g} '
                          'ohm: this load can destroy the amplifier. Rewire in series or use speakers of a higher '
                          'impedance')
    total = min(amp_power, amp_power * amp_min / z_nom)
    safe = _load_safe(z_nom, ratio, amp_min)
    trim = 0.0 if safe else _cut_db(min(z_nom / amp_min, z_min / (DIP_ALLOWANCE * amp_min)))
    flags = [IMPEDANCE_LOAD_SAFE if safe else LOW_Z_CAPPED]
    notes = []
    if not safe:
        notes.append('The trim lowers the stress on the amplifier. It does not raise the impedance: rewire.')
    if topology != 'parallel' and len(values) > 1:
        flags.append(SERIES_NOTE)
        notes.append('Speakers in series share their voice-coil impedance: each one sees the others between itself and '
                     'the amplifier, which reduces the damping, and an impedance peak of one changes the level of the '
                     'others. Use identical speakers in a series string.')
    return {
        'inputs': {'wiring_topology': topology, 'speaker_impedances_ohm': values, 'z_min_ratio': ratio,
                   'amp_min_load_ohm': amp_min, 'amp_power_at_min_load_w': amp_power, 'limiter_db': limiter,
                   'sub_hpf_hz': hpf},
        'computed': {'z_nom_eq_ohm': _tidy(z_nom), 'z_min_eq_ohm': _tidy(z_min), 'total_power_w': _tidy(total),
                     'speaker_power_w': [_tidy(share) for share in _power_shares(topology, values, total)],
                     'amp_load_safe': safe},
        'highpass_hz': hpf, 'limiter_db': limiter, 'trim_db': trim,
        'rewire_recommendation': None if safe else _rewire(topology, values, ratio, amp_min),
        'flags': flags, 'notes': notes}


# ---- constant voltage ----------------------------------------------------------------------------
def _constant_voltage(line_voltage_v=None, speaker_taps_w=None, amp_rated_w=None,
                      headroom_limit_fraction=DEFAULT_HEADROOM_FRACTION, transformer_hpf_hz=DEFAULT_TRANSFORMER_HPF_HZ,
                      limiter_db=DEFAULT_LIMITER_DB):
    voltage = _number(line_voltage_v, 'line_voltage_v')
    if voltage not in LINE_VOLTAGES_V:
        raise _unsafe(f'line_voltage_v must be 70 or 100; got {voltage:g}')
    taps = _positives(speaker_taps_w, 'speaker_taps_w')
    rated = _positive(amp_rated_w, 'amp_rated_w')
    fraction = _number(headroom_limit_fraction, 'headroom_limit_fraction')
    if not 0 < fraction <= MAX_HEADROOM_FRACTION:
        raise _unsafe(f'headroom_limit_fraction must be above 0 and at most {MAX_HEADROOM_FRACTION:g}; '
                      f'got {fraction:g}')
    hpf = _highpass(transformer_hpf_hz, 'transformer_hpf_hz', MIN_TRANSFORMER_HPF_HZ,
                    'lower bass saturates the iron cores of the transformers')
    limiter = _limiter(limiter_db)

    total = math.fsum(taps)
    if _below(rated, total):
        raise _unsafe(f'the taps add up to {total:g} W, more than the {rated:g} W of the amplifier. Choose lower taps, '
                      'fewer speakers or a larger amplifier')
    budget = rated * fraction
    capped = _below(budget, total)
    trim = _cut_db(budget / total) if capped else 0.0
    return {
        'inputs': {'line_voltage_v': voltage, 'speaker_taps_w': taps, 'amp_rated_w': rated,
                   'headroom_limit_fraction': fraction, 'transformer_hpf_hz': hpf, 'limiter_db': limiter},
        'computed': {'total_tap_w': _tidy(total), 'safe_tap_budget_w': _tidy(budget),
                     'utilization_pct': _tidy(100 * total / rated),
                     'equivalent_line_impedance_ohm': _tidy(voltage ** 2 / total)},
        'highpass_hz': hpf, 'limiter_db': limiter, 'trim_db': trim, 'rewire_recommendation': None,
        'flags': [HEADROOM_CAPPED if capped else HEADROOM_SAFE, HPF_ACTIVE],
        'notes': ['The taps are above the headroom budget. Lower taps or a larger amplifier are the lasting repair.']
                 if capped else []}


# ---- evaluation ----------------------------------------------------------------------------------
_FIELDS = {
    'low_z': (_low_z, ('wiring_topology', 'speaker_impedances_ohm', 'z_min_ratio', 'amp_min_load_ohm',
                       'amp_power_at_min_load_w', 'limiter_db', 'sub_hpf_hz')),
    'constant_voltage': (_constant_voltage, ('line_voltage_v', 'speaker_taps_w', 'amp_rated_w',
                                             'headroom_limit_fraction', 'transformer_hpf_hz', 'limiter_db')),
}


def evaluate(mode, *, allow_short_circuit_load=False, allow_transformer_saturation=False, **inputs):
    """Judge one amplifier channel. Raises MultizoneImpedanceTapError for what is invalid or unsafe.

    ``inputs`` are those of the mode; one that belongs to the other mode is refused, not ignored.
    """
    _choice(mode, 'mode', MODES)
    for name, value in (('allow_short_circuit_load', allow_short_circuit_load),
                        ('allow_transformer_saturation', allow_transformer_saturation)):
        if value is not False:
            raise _unsafe(f'{name} is refused: this protection cannot be switched off')
    judge, fields = _FIELDS[mode]
    if unknown := sorted(set(inputs) - set(fields)):
        raise MultizoneImpedanceTapError(f"not an input of mode {mode}: {', '.join(unknown)}")
    result = {'schema_version': SCHEMA_VERSION, 'mode': mode, **judge(**inputs)}
    result['flags'].append(VERIFIED)
    camilladsp_config(result)                 # no result without a chain that passes the linter
    return result


def _preset(name):
    if not isinstance(name, str) or name not in PRESETS:
        raise MultizoneImpedanceTapError(f"unknown preset {name!r}; known: {', '.join(PRESETS)}")
    return copy.deepcopy(PRESETS[name]['inputs'])


def evaluate_preset(name, **overrides):
    """``evaluate`` with the inputs of a preset, of which ``overrides`` replaces some."""
    return evaluate(**{**_preset(name), **overrides})


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _check_config(config):
    report = lint_dsp_config(config, speaker_mode='stereo')
    problems = [*report['violations'], *report['warnings']]
    if problems or not report['safe']:
        raise MultizoneImpedanceTapError(f'the configuration does not pass the DSP linter: {problems}', 'lint_failed')


def camilladsp_config(result):
    """The checked stereo configuration for a result, as a dict. Set the names of your devices."""
    filters = {'protection_highpass': {'type': 'Biquad', 'parameters': {
        'type': 'Highpass', 'freq': result['highpass_hz'], 'q': 0.7071}}}
    if result['trim_db'] > 0:
        raise _unsafe('trim_db must not be above 0')
    if result['trim_db'] < 0:
        filters['power_cap_trim'] = {'type': 'Gain', 'parameters': {'gain': result['trim_db'], 'scale': 'dB'}}
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': _limiter(result['limiter_db']), 'soft_clip': False}}
    config = {
        'devices': {
            'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024, 'volume_limit': 0.0,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:Loopback,1', 'format': 'S32LE'},
            'playback': {'type': 'Alsa', 'channels': 2, 'device': 'hw:0', 'format': 'S32LE'}},
        'filters': filters,
        'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': list(filters)}]}
    _check_config(config)
    return config


def _yaml_scalar(value):
    if type(value) is bool:
        return 'true' if value else 'false'
    if type(value) is float:                # never with an exponent, which YAML 1.1 can read as a text
        text = f'{value:.6f}'.rstrip('0')
        return text + '0' if text.endswith('.') else text
    if type(value) is list:
        return f"[{', '.join(map(_yaml_scalar, value))}]"
    return json.dumps(value) if type(value) is str and not value.isidentifier() else str(value)


def _yaml_lines(value, indent=0):
    lines, pad = [], ' ' * indent
    for key, item in value.items():
        if type(item) is dict:
            lines += [f'{pad}{key}:', *_yaml_lines(item, indent + 2)]
        else:
            lines.append(f'{pad}{key}: {_yaml_scalar(item)}')
    return lines


def camilladsp_yaml(result):
    """The configuration as YAML text."""
    config = camilladsp_config(result)
    lines = _yaml_lines({'devices': config['devices'], 'filters': config['filters']}) + ['pipeline:']
    for step in config['pipeline']:
        first, *rest = _yaml_lines(step, 4)
        lines += [f'  - {first.lstrip()}', *rest]
    return '\n'.join(lines) + '\n'


# ---- command line --------------------------------------------------------------------------------
def _text(result):
    lines = [f"Mode: {result['mode']}"]
    for name, value in result['computed'].items():
        shown = ', '.join(f'{item:g}' for item in value) if type(value) is list else (
            f'{value:g}' if type(value) is float else str(value).lower())
        lines.append(f'  {name}: {shown}')
    lines += [f"High-pass: {result['highpass_hz']:g} Hz", f"Trim: {result['trim_db']:.2f} dB",
              f"Limiter: {result['limiter_db']:g} dBFS"]
    if result['rewire_recommendation']:
        lines.append(f"Advice: {result['rewire_recommendation']['message']}")
    lines += [f'Note: {note}' for note in result['notes']]
    return '\n'.join([*lines, 'Flags:', *(f'  {flag}' for flag in result['flags'])])


def _number_list(text):
    try:
        return [float(part) for part in text.split(',')] if text.strip() else []
    except ValueError:
        raise argparse.ArgumentTypeError(f'{text!r} is not a list of numbers such as 8,8') from None


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.multizone_impedance_tap_engine', allow_abbrev=False,
        description='Check speaker wiring impedance and 70 V / 100 V transformer taps. Read-only.',
        epilog='Exit status: 0 safe, 2 refused or invalid. Inputs replace those of a preset.')
    parser.add_argument('--preset', metavar='NAME')
    parser.add_argument('--list-presets', action='store_true')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true')
    output.add_argument('--emit-yaml', action='store_true', help='print the CamillaDSP configuration')
    inputs = parser.add_argument_group('inputs', argument_default=argparse.SUPPRESS)
    inputs.add_argument('--mode', help=' or '.join(MODES))
    inputs.add_argument('--wiring-topology', help=', '.join(TOPOLOGIES))
    for name in ('speaker-impedances-ohm', 'speaker-taps-w'):
        inputs.add_argument(f'--{name}', type=_number_list, metavar='N,N,...')
    for name in ('z-min-ratio', 'amp-min-load-ohm', 'amp-power-at-min-load-w', 'sub-hpf-hz', 'line-voltage-v',
                 'amp-rated-w', 'headroom-limit-fraction', 'transformer-hpf-hz', 'limiter-db'):
        inputs.add_argument(f'--{name}', type=float, metavar='N')
    for name in ('allow-short-circuit-load', 'allow-transformer-saturation'):
        inputs.add_argument(f'--{name}', action='store_true', help='always refused')
    return parser


def _execute(options):
    preset, listing, as_json, as_yaml = (options.pop(name) for name in ('preset', 'list_presets', 'json', 'emit_yaml'))
    if listing:
        if as_json:
            return json.dumps({name: entry['description'] for name, entry in PRESETS.items()}, indent=2)
        return '\n'.join(f"{name}: {entry['description']}" for name, entry in PRESETS.items())
    if preset is None and 'mode' not in options:
        raise MultizoneImpedanceTapError('give --preset NAME or --mode with its inputs; see --help')
    result = evaluate(**options) if preset is None else evaluate_preset(preset, **options)
    if as_yaml:
        return camilladsp_yaml(result).rstrip('\n')
    if as_json:
        return json.dumps({'preset': preset, **result}, indent=2, allow_nan=False)
    return _text(result)


def main(argv=None):
    """Run the command. 0 is safe, 2 refused or invalid, with one line on stderr and nothing on stdout."""
    try:
        text = _execute(vars(_parser().parse_args(argv)))
    except MultizoneImpedanceTapError as error:
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    print(text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
