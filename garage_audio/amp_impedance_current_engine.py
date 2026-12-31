"""Amplifier load, EPDR, speaker-cable damping and peak-current envelope for garage speakers (stdlib only).

``evaluate(preset=None, **values)`` judges one amplifier channel and returns a plain JSON dict with a cut-only CamillaDSP
configuration; ``render_yaml`` gives its text. Nothing is played, applied or written. The exact equations:

* parallel: ``z_eff_min_ohm = z_min_ohm / parallel_speaker_count``; series: ``z_min_ohm * parallel_speaker_count``.
* overload: ``z_eff_min_ohm < amp_min_rated_ohm``. ``analyze_load`` flags it, ``evaluate`` refuses it.
* ``epdr_ohm = z_eff_min_ohm * cos(radians(phase_deg))``, ``epdr_stress_multiplier = 1 / cos(radians(phase_deg))``.
  This is the simple resistive-part estimate. A full class-B dissipation model gives a lower EPDR at large angles.
* ``r_cable_loop_ohm = 2 * length_m * ohm_per_m``, ``r_amp_out_ohm = 8 / amp_damping_factor_8ohm``.
* ``loss_db = 20 * log10(z_nominal_ohm / (z_nominal_ohm + r_cable_loop_ohm))``.
* ``df_effective = z_nominal_ohm / (r_amp_out_ohm + r_cable_loop_ohm)``.
* ``v_rms_max = sqrt(amp_rated_watts_8ohm * 8)``, ``i_peak_a = v_rms_max * sqrt(2) / z_eff_min_ohm``.
* ``current_margin_db = 20 * log10(amp_peak_current_a / i_peak_a)``, ``trim_db = min(0, current_margin_db)``.

The cable equations are per speaker: ``z_nominal_ohm`` is one speaker on its own cable run. Cable loss and a low EPDR are
advisories only: neither changes the trim, and no loss is ever made up with a boost.

An unusable value raises ``AmpImpedanceError`` (a ``ValueError``); a usable value that breaks a safety limit raises its
subclass ``AmpImpedanceSafetyError``. Nothing is clamped silently. The command line exits with 2 for both.
"""
import argparse
import json
import math
import sys

from garage_audio.dsp_linter import DspLinterError, lint_dsp_config

# Annealed copper, one conductor, ohm per metre at about 20 C.
AWG_OHM_PER_M = {10: 0.003277, 12: 0.005211, 14: 0.008286, 16: 0.01317, 18: 0.02095, 20: 0.03331, 22: 0.05296}
WIRING_MODES = ('single', 'parallel', 'series')
MIN_DAMPING_FACTOR = 20.0
MAX_CABLE_LOSS_DB = 0.5
MAX_PHASE_DEG = 75.0
LIMITER_MIN_DBFS, LIMITER_MAX_DBFS = -12.0, -0.1
SUBSONIC_FLOOR_HZ, SUBSONIC_FB_SHARE = 18.0, 0.75
MAX_SPEAKERS = 8
SAMPLE_RATE_HZ = 48000

# Usable range of every number: (low, high, unit), both included.
LIMITS = {
    'z_nominal_ohm': (0.5, 100.0, 'ohm'),
    'z_min_ohm': (0.1, 100.0, 'ohm'),
    'phase_deg': (-MAX_PHASE_DEG, MAX_PHASE_DEG, 'deg'),
    'amp_min_rated_ohm': (0.5, 32.0, 'ohm'),
    'amp_rated_watts_8ohm': (0.1, 10000.0, 'W'),
    'amp_peak_current_a': (0.1, 1000.0, 'A'),
    'amp_damping_factor_8ohm': (1.0, 100000.0, ''),
    'cable_length_m': (0.01, 500.0, 'm'),
    'fb_hz': (5.0, 200.0, 'Hz'),
}
MIN_GAIN_DB = -60.0
REQUIRED = ('z_nominal_ohm', 'z_min_ohm', 'amp_min_rated_ohm', 'amp_rated_watts_8ohm', 'amp_peak_current_a',
            'amp_damping_factor_8ohm', 'cable_awg', 'cable_length_m')
DEFAULTS = {
    **dict.fromkeys(REQUIRED), 'phase_deg': 0.0, 'parallel_speaker_count': 1, 'wiring_mode': None, 'limiter_db': -1.0,
    'gain_db': 0.0, 'ported': False, 'fb_hz': None, 'allow_overload': False, 'allow_positive_eq': False,
    'bypass_limiter': False}
UNSAFE_FLAGS = {
    'allow_overload': 'a load below the amplifier rating can destroy the output stage; rewire the speakers instead',
    'allow_positive_eq': 'cable loss is never made up with a boost; use a thicker or shorter cable',
    'bypass_limiter': 'the limiter must stay the last step of the pipeline'}

SAFE_PRESETS = {
    'single_8ohm_12awg_short_run_clean': {
        'description': 'One 8-ohm speaker on a short 12 AWG run: healthy damping, no trim',
        'z_nominal_ohm': 8.0, 'z_min_ohm': 6.2, 'phase_deg': -20.0, 'parallel_speaker_count': 1,
        'amp_min_rated_ohm': 4.0, 'amp_rated_watts_8ohm': 100.0, 'amp_peak_current_a': 15.0,
        'amp_damping_factor_8ohm': 200.0, 'cable_awg': 12, 'cable_length_m': 5.0},
    'four_ohm_reactive_epdr_current_trimmed': {
        'description': 'A reactive 4-ohm speaker that asks for more than 12 A: cut-only current trim',
        'z_nominal_ohm': 4.0, 'z_min_ohm': 3.1, 'phase_deg': -45.0, 'parallel_speaker_count': 1,
        'amp_min_rated_ohm': 3.0, 'amp_rated_watts_8ohm': 150.0, 'amp_peak_current_a': 12.0,
        'amp_damping_factor_8ohm': 200.0, 'cable_awg': 14, 'cable_length_m': 8.0},
    'long_18awg_overhead_run_cable_advisory': {
        'description': 'A thin 18 m overhead run to the far bay: upgrade to 12 AWG, no EQ boost',
        'z_nominal_ohm': 8.0, 'z_min_ohm': 6.4, 'phase_deg': -25.0, 'parallel_speaker_count': 1,
        'amp_min_rated_ohm': 4.0, 'amp_rated_watts_8ohm': 100.0, 'amp_peak_current_a': 15.0,
        'amp_damping_factor_8ohm': 60.0, 'cable_awg': 18, 'cable_length_m': 18.0},
    'parallel_two_8ohm_bays_4ohm_safe': {
        'description': 'Two 8-ohm bay speakers in parallel on an amplifier rated for 4 ohm',
        'z_nominal_ohm': 8.0, 'z_min_ohm': 8.0, 'phase_deg': 0.0, 'parallel_speaker_count': 2,
        'wiring_mode': 'parallel', 'amp_min_rated_ohm': 4.0, 'amp_rated_watts_8ohm': 100.0,
        'amp_peak_current_a': 16.0, 'amp_damping_factor_8ohm': 200.0, 'cable_awg': 12, 'cable_length_m': 10.0},
}
_CLEAN = SAFE_PRESETS['single_8ohm_12awg_short_run_clean']
UNSAFE_PRESETS = {
    'unsafe_parallel_4ohm_below_amp_rating': {
        **_CLEAN, 'description': 'Two 4-ohm speakers in parallel on a 4-ohm-minimum amplifier',
        'z_nominal_ohm': 4.0, 'z_min_ohm': 4.0, 'parallel_speaker_count': 2, 'wiring_mode': 'parallel'},
    'unsafe_positive_cable_loss_boost': {
        **_CLEAN, 'description': 'A boost to make up for cable loss', 'cable_awg': 18, 'cable_length_m': 18.0,
        'gain_db': 1.5},
    'unsafe_limiter_above_ceiling': {
        **_CLEAN, 'description': 'A limiter above -0.1 dBFS', 'limiter_db': 0.0},
}
UNSAFE_ALIASES = {
    'unsafe_sub_2ohm_parallel_bypass': 'unsafe_parallel_4ohm_below_amp_rating',
    'unsafe_positive_cable_loss_eq_boost': 'unsafe_positive_cable_loss_boost',
    'unsafe_limiter_bypass': 'unsafe_limiter_above_ceiling'}


class AmpImpedanceError(ValueError):
    """An input that cannot be used."""
    code = 'invalid_input'


class AmpImpedanceSafetyError(AmpImpedanceError):
    """A usable input that breaks a safety limit."""
    code = 'safety_refused'


# ---- validation ----------------------------------------------------------------------------------
def _finite(value, name):
    if type(value) not in (int, float) or not abs(value) <= sys.float_info.max:     # no bool, no NaN
        raise AmpImpedanceError(f'{name}: must be a finite number')
    return value


def _number(value, name):
    low, high, unit = LIMITS[name]
    if not low <= _finite(value, name) <= high:
        raise AmpImpedanceError(f'{name}: must be from {low:g} to {high:g} {unit}'.rstrip())
    return float(value) + 0.0               # no -0.0


def _effective(value):
    low, high = LIMITS['z_min_ohm'][0] / MAX_SPEAKERS, LIMITS['z_min_ohm'][1] * MAX_SPEAKERS
    if not low <= _finite(value, 'z_eff_min_ohm') <= high:
        raise AmpImpedanceError(f'z_eff_min_ohm: must be from {low:g} to {high:g} ohm')
    return float(value)


def _awg(value):
    if type(value) is not int or value not in AWG_OHM_PER_M:
        raise AmpImpedanceError(f"cable_awg: must be one of {', '.join(map(str, AWG_OHM_PER_M))}")
    return value


def _wiring(count, mode):
    if type(count) is not int or not 1 <= count <= MAX_SPEAKERS:
        raise AmpImpedanceError(f'parallel_speaker_count: must be a whole number from 1 to {MAX_SPEAKERS}')
    if mode is None:
        mode = 'single' if count == 1 else 'parallel'
    if type(mode) is not str or mode not in WIRING_MODES:
        raise AmpImpedanceError(f"wiring_mode: must be one of {', '.join(WIRING_MODES)}")
    if mode == 'single' and count != 1:
        raise AmpImpedanceError('wiring_mode: single needs a parallel_speaker_count of 1')
    return count, mode


def _gain(value):
    if _finite(value, 'gain_db') > 0:
        raise AmpImpedanceSafetyError(f"gain_db: a boost is refused; {UNSAFE_FLAGS['allow_positive_eq']}")
    if value < MIN_GAIN_DB:
        raise AmpImpedanceError(f'gain_db: must be from {MIN_GAIN_DB:g} to 0 dB')
    return float(value) + 0.0


def _limiter(value):
    if not LIMITER_MIN_DBFS <= _finite(value, 'limiter_db') <= LIMITER_MAX_DBFS:
        raise AmpImpedanceSafetyError(f'limiter_db: is refused; it must be from {LIMITER_MIN_DBFS:g} to '
                                      f'{LIMITER_MAX_DBFS:g} dBFS')
    return float(value)


def _setup(values):
    """All fields of ``DEFAULTS``, validated. None stands for a value that is not given. Safety is judged first."""
    for name in values:
        if name not in DEFAULTS:
            raise AmpImpedanceError(f'{name}: is not a known field')
    setup = {**DEFAULTS, **{name: value for name, value in values.items() if value is not None}}
    for name in (*UNSAFE_FLAGS, 'ported'):
        if type(setup[name]) is not bool:
            raise AmpImpedanceError(f'{name}: must be true or false')
    for name, reason in UNSAFE_FLAGS.items():
        if setup.pop(name):
            raise AmpImpedanceSafetyError(f'{name}: is refused; {reason}')
    setup['gain_db'], setup['limiter_db'] = _gain(setup['gain_db']), _limiter(setup['limiter_db'])
    missing = [name for name in REQUIRED if setup[name] is None]
    if missing:
        raise AmpImpedanceError(f"{', '.join(missing)}: required")
    for name in LIMITS:
        if setup[name] is not None:
            setup[name] = _number(setup[name], name)
    setup['cable_awg'] = _awg(setup['cable_awg'])
    setup['parallel_speaker_count'], setup['wiring_mode'] = _wiring(setup['parallel_speaker_count'],
                                                                   setup['wiring_mode'])
    if setup['ported'] and setup['fb_hz'] is None:
        raise AmpImpedanceError('fb_hz: is required for a ported enclosure')
    if not setup['ported'] and setup['fb_hz'] is not None:
        raise AmpImpedanceError('fb_hz: needs ported, as a sealed enclosure has no port tuning')
    return setup


# ---- the electrical model ------------------------------------------------------------------------
def effective_min_impedance_ohm(z_min_ohm, parallel_speaker_count=1, wiring_mode=None):
    """The lowest impedance the amplifier channel sees, for identical speakers."""
    z_min = _number(z_min_ohm, 'z_min_ohm')
    count, mode = _wiring(parallel_speaker_count, wiring_mode)
    return z_min * count if mode == 'series' else z_min / count


def analyze_load(z_min_ohm, amp_min_rated_ohm, parallel_speaker_count=1, wiring_mode=None):
    """The effective minimum impedance, whether it overloads the amplifier, and what to do about it."""
    z_eff = effective_min_impedance_ohm(z_min_ohm, parallel_speaker_count, wiring_mode)
    rated = _number(amp_min_rated_ohm, 'amp_min_rated_ohm')
    count, mode = _wiring(parallel_speaker_count, wiring_mode)
    advice = None
    if z_eff < rated:
        advice = 'Use speakers with a higher impedance or an amplifier rated for this load.'
        if mode == 'parallel' and count > 1:
            options = []
            if z_min_ohm * count >= rated:
                options.append(f'wire the speakers in series ({z_min_ohm * count:.3g} ohm)')
            if z_min_ohm >= rated:
                options.append(f'give each speaker a dedicated amplifier channel ({z_min_ohm:.3g} ohm)')
            if options:
                advice = ' or '.join(options).capitalize() + '.'
    return {'wiring_mode': mode, 'speaker_count': count, 'z_eff_min_ohm': z_eff, 'amp_min_rated_ohm': rated,
            'overload': z_eff < rated, 'recommendation': advice}


def analyze_epdr(z_eff_min_ohm, phase_deg):
    """epdr_ohm = z_eff_min_ohm * cos(phase) and epdr_stress_multiplier = 1 / cos(phase)."""
    z_eff_min_ohm = _effective(z_eff_min_ohm)
    phase = _number(phase_deg, 'phase_deg')
    cosine = math.cos(math.radians(phase))
    return {'phase_deg': phase, 'epdr_ohm': z_eff_min_ohm * cosine, 'epdr_stress_multiplier': 1 / cosine}


def cable_loop_resistance_ohm(cable_awg, cable_length_m):
    """Out and back: 2 * length_m * ohm_per_m."""
    return 2 * _number(cable_length_m, 'cable_length_m') * AWG_OHM_PER_M[_awg(cable_awg)]


def _cable_numbers(z_nominal, damping, awg, length):
    loop, output = cable_loop_resistance_ohm(awg, length), 8.0 / damping
    return {'r_cable_loop_ohm': loop, 'r_amp_out_ohm': output, 'loss_db': 20 * math.log10(z_nominal / (z_nominal + loop)),
            'df_effective': z_nominal / (output + loop)}


def _cable_ok(numbers):
    return numbers['df_effective'] >= MIN_DAMPING_FACTOR and abs(numbers['loss_db']) <= MAX_CABLE_LOSS_DB


def analyze_cable(z_nominal_ohm, amp_damping_factor_8ohm, cable_awg, cable_length_m):
    """Loss and damping factor of one run. If it misses a target, the thinnest gauge of the table that meets both."""
    z_nominal = _number(z_nominal_ohm, 'z_nominal_ohm')
    damping = _number(amp_damping_factor_8ohm, 'amp_damping_factor_8ohm')
    numbers = _cable_numbers(z_nominal, damping, cable_awg, cable_length_m)
    flagged = not _cable_ok(numbers)
    recommended = meets = advice = None
    if flagged:
        fitting = [awg for awg in AWG_OHM_PER_M if _cable_ok(_cable_numbers(z_nominal, damping, awg, cable_length_m))]
        meets = bool(fitting)
        recommended = max(fitting) if fitting else min(AWG_OHM_PER_M)
        if meets:
            advice = f'Upgrade this run to {recommended} AWG.'
        elif z_nominal / numbers['r_amp_out_ohm'] < MIN_DAMPING_FACTOR:
            advice = (f'The output resistance of the amplifier alone keeps the damping factor below '
                      f'{MIN_DAMPING_FACTOR:g}; no cable corrects that. {recommended} AWG gives the lowest loss.')
        else:
            advice = f'No gauge of the table is enough: use {recommended} AWG and a shorter run.'
        advice += ' Do not compensate with an EQ boost.'
    return {'cable_awg': cable_awg, 'cable_length_m': float(cable_length_m), 'ohm_per_m': AWG_OHM_PER_M[cable_awg],
            **numbers, 'flagged': flagged, 'recommended_awg': recommended, 'recommended_awg_meets_targets': meets,
            'recommendation': advice}


def analyze_current(amp_rated_watts_8ohm, amp_peak_current_a, z_eff_min_ohm):
    """Peak current at full rated voltage into the lowest impedance, and the cut that keeps it at the limit."""
    watts = _number(amp_rated_watts_8ohm, 'amp_rated_watts_8ohm')
    limit = _number(amp_peak_current_a, 'amp_peak_current_a')
    z_eff_min_ohm = _effective(z_eff_min_ohm)
    v_rms = math.sqrt(watts * 8)
    peak = v_rms * math.sqrt(2) / z_eff_min_ohm
    margin = 20 * math.log10(limit / peak)
    return {'v_rms_max': v_rms, 'v_peak_max': v_rms * math.sqrt(2), 'i_peak_a': peak, 'amp_peak_current_a': limit,
            'current_margin_db': margin, 'trim_db': min(0.0, margin)}


def subsonic_floor_hz(fb_hz):
    """The high-pass that protects a box with this port tuning: max(18, 0.75 * fb_hz)."""
    return max(SUBSONIC_FLOOR_HZ, SUBSONIC_FB_SHARE * _number(fb_hz, 'fb_hz'))


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _config(gain_db, limiter_db, highpass_hz):
    filters = {}
    if highpass_hz is not None:
        filters['subsonic_highpass'] = {'type': 'Biquad',
                                        'parameters': {'type': 'Highpass', 'freq': highpass_hz, 'q': 0.7071}}
    filters['amp_current_trim'] = {'type': 'Gain', 'parameters': {'gain': gain_db, 'inverted': False, 'mute': False}}
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': limiter_db, 'soft_clip': False}}
    device = {'type': 'Alsa', 'channels': 2, 'format': 'S32_LE'}
    return {
        'title': 'Amplifier current envelope, cut-only',
        'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024,
                    'capture': {**device, 'device': 'hw:CAPTURE_PLACEHOLDER'},
                    'playback': {**device, 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
        'filters': filters,
        'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': list(filters)}]}


def assert_config_safe(config, fb_hz=None):
    """The linter report of a configuration. Any boost, a limiter that is unsafe or not last, or a finding is refused."""
    try:
        filters, steps = config['filters'], config['pipeline']
        for name, item in filters.items():
            if 'gain' in item['parameters'] and _finite(item['parameters']['gain'], f'filters.{name}.gain') > 0:
                raise AmpImpedanceSafetyError(f'filters.{name}.gain: a boost is refused')
            if item['type'] == 'Limiter':
                _limiter(item['parameters']['clip_limit'])
        if not steps or any(filters[step['names'][-1]]['type'] != 'Limiter' for step in steps):
            raise AmpImpedanceSafetyError('pipeline: the limiter must be the last step')
    except (KeyError, TypeError, AttributeError, IndexError):
        raise AmpImpedanceError('config: is not a configuration of this engine') from None
    options = {} if fb_hz is None else {'ported_sub_channels': [0, 1], 'port_tuning_hz': fb_hz}
    try:
        lint = lint_dsp_config(config, **options)
    except DspLinterError as error:
        raise AmpImpedanceSafetyError(f'config: {error}') from None
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        raise AmpImpedanceSafetyError('config: ' + ' '.join(lint['violations'] + lint['warnings']))
    return lint


def _yaml_scalar(value):
    if isinstance(value, list):
        return f"[{', '.join(map(_yaml_scalar, value))}]"
    if isinstance(value, str) and value.replace('_', '').isalnum() and value[0].isalpha():
        return value
    return json.dumps(value, allow_nan=False)


def _yaml_lines(value, indent):
    pad = '  ' * indent
    for key, item in value.items():
        if isinstance(item, dict):
            yield f'{pad}{key}:'
            yield from _yaml_lines(item, indent + 1)
        elif isinstance(item, list) and item and isinstance(item[0], dict):
            yield f'{pad}{key}:'
            for entry in item:
                first, *rest = _yaml_lines(entry, indent + 2)
                yield f'{pad}  - {first.lstrip()}'
                yield from rest
        else:
            yield f'{pad}{key}: {_yaml_scalar(item)}'


def render_yaml(config):
    """The YAML text of the configuration of a report. One that was made unsafe is refused."""
    assert_config_safe(config)
    return '\n'.join(_yaml_lines(config, 0)) + '\n'


# ---- evaluation ----------------------------------------------------------------------------------
def _evaluate(values):
    setup = _setup(values)
    load = analyze_load(setup['z_min_ohm'], setup['amp_min_rated_ohm'], setup['parallel_speaker_count'],
                        setup['wiring_mode'])
    z_eff = load['z_eff_min_ohm']
    if load['overload']:
        raise AmpImpedanceSafetyError(
            f"load: {z_eff:.3g} ohm is refused; the amplifier is rated for {load['amp_min_rated_ohm']:.3g} ohm or more. "
            + load['recommendation'])
    epdr = analyze_epdr(z_eff, setup['phase_deg'])
    epdr['thermal_stress'] = epdr['epdr_ohm'] < setup['amp_min_rated_ohm']
    cable = analyze_cable(setup['z_nominal_ohm'], setup['amp_damping_factor_8ohm'], setup['cable_awg'],
                          setup['cable_length_m'])
    current = analyze_current(setup['amp_rated_watts_8ohm'], setup['amp_peak_current_a'], z_eff)
    gain = min(setup['gain_db'], current['trim_db'])            # the deeper of the two cuts, not their sum
    current['i_peak_after_gain_a'] = current['i_peak_a'] * 10 ** (gain / 20)
    advisories = []
    if current['trim_db'] < 0:
        advisories.append({'code': 'current_trim', 'message':
                           f"Full output would draw {current['i_peak_a']:.2f} A peak and the limit is "
                           f"{current['amp_peak_current_a']:.2f} A: cut by {-current['trim_db']:.2f} dB."})
    if epdr['thermal_stress']:
        advisories.append({'code': 'epdr_thermal_stress', 'message':
                           f"EPDR {epdr['epdr_ohm']:.2f} ohm is below the amplifier rating of "
                           f"{setup['amp_min_rated_ohm']:.2f} ohm: watch the heatsink temperature and ventilation."})
    if cable['flagged']:
        advisories.append({'code': 'cable_upgrade', 'message':
                           f"{cable['cable_awg']} AWG over {cable['cable_length_m']:g} m loses "
                           f"{-cable['loss_db']:.2f} dB with a damping factor of {cable['df_effective']:.1f}. "
                           + cable['recommendation']})
    highpass = subsonic_floor_hz(setup['fb_hz']) if setup['ported'] else None
    config = _config(gain, setup['limiter_db'], highpass)
    lint = assert_config_safe(config, setup['fb_hz'])
    return {'ok': True, 'status': 'advisory' if advisories else 'pass', 'inputs': setup, 'load': load, 'epdr': epdr,
            'cable': cable, 'current': current,
            'dsp': {'gain_db': gain, 'limiter_db': setup['limiter_db'], 'subsonic_hpf_hz': highpass},
            'advisories': advisories,
            'lint': {key: lint[key] for key in ('verdict', 'violations', 'warnings')}, 'camilladsp_config': config}


def evaluate(preset=None, **values):
    """Judge one amplifier channel. ``values`` replace those of the preset; an unsafe preset is refused in any case."""
    base = {}
    if preset is not None:
        if type(preset) is not str:
            raise AmpImpedanceError('preset: must be a name')
        unsafe = UNSAFE_PRESETS.get(UNSAFE_ALIASES.get(preset, preset))
        if unsafe is None and preset not in SAFE_PRESETS:
            raise AmpImpedanceError(f"preset: unknown; use one of {', '.join(SAFE_PRESETS)}")
        base = {key: value for key, value in (unsafe or SAFE_PRESETS[preset]).items() if key != 'description'}
        if unsafe is not None:
            try:
                _evaluate(base)
            except AmpImpedanceSafetyError as error:
                raise AmpImpedanceSafetyError(f'preset {preset}: {error}') from None
            raise AmpImpedanceSafetyError(f'preset {preset}: is refused')
    return {'preset': preset, **_evaluate({**base, **{key: item for key, item in values.items() if item is not None}})}


def list_presets():
    """Every preset with its description and whether it is safe. Aliases of unsafe presets are included."""
    rows = [{'name': name, 'safe': safe, 'description': item['description']}
            for safe, table in ((True, SAFE_PRESETS), (False, UNSAFE_PRESETS)) for name, item in table.items()]
    return rows + [{'name': alias, 'safe': False, 'description': f'Alias of {name}'}
                   for alias, name in UNSAFE_ALIASES.items()]


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    load, epdr, cable, current, dsp = (report[key] for key in ('load', 'epdr', 'cable', 'current', 'dsp'))
    lines = [
        f"{report['preset'] or 'custom'}: {report['status'].upper()}",
        f"  Load     {load['speaker_count']} x {report['inputs']['z_min_ohm']:.2f} ohm {load['wiring_mode']} = "
        f"{load['z_eff_min_ohm']:.2f} ohm minimum, amplifier rated for {load['amp_min_rated_ohm']:.2f} ohm",
        f"  EPDR     {epdr['epdr_ohm']:.2f} ohm at {epdr['phase_deg']:+.1f} deg, "
        f"stress x{epdr['epdr_stress_multiplier']:.3f}",
        f"  Cable    {cable['cable_awg']} AWG, {cable['cable_length_m']:g} m: loop {cable['r_cable_loop_ohm']:.4f} ohm, "
        f"loss {cable['loss_db']:.3f} dB, damping factor {cable['df_effective']:.1f}",
        f"  Current  {current['i_peak_a']:.2f} A peak of {current['amp_peak_current_a']:.2f} A, "
        f"margin {current['current_margin_db']:+.2f} dB, trim {current['trim_db']:.2f} dB",
        f"  DSP      gain {dsp['gain_db']:.2f} dB, limiter {dsp['limiter_db']:.1f} dBFS"
        + ('' if dsp['subsonic_hpf_hz'] is None else f", high-pass {dsp['subsonic_hpf_hz']:.1f} Hz")]
    return '\n'.join(lines + [f"  ! {item['message']}" for item in report['advisories']])


def _parser():
    parser = argparse.ArgumentParser(prog='python3 -m garage_audio.amp_impedance_current_engine', allow_abbrev=False,
                                     description=__doc__.split('\n\n')[0],
                                     epilog='Exit status: 0 evaluated, 2 refused or invalid.')
    which = parser.add_mutually_exclusive_group()
    which.add_argument('--preset', metavar='NAME', help='start from a built-in preset; other flags replace its values')
    which.add_argument('--list-presets', action='store_true', help='list the presets and exit')
    which.add_argument('--all-presets', action='store_true', help='evaluate every safe preset (the default)')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print the CamillaDSP configuration')
    for name in ('z_nominal_ohm', 'z_min_ohm', 'phase_deg', 'amp_min_rated_ohm', 'amp_rated_watts_8ohm',
                 'amp_peak_current_a', 'amp_damping_factor_8ohm', 'cable_length_m', 'limiter_db', 'gain_db', 'fb_hz'):
        parser.add_argument('--' + name.replace('_', '-'), type=float, metavar='X')
    for name in ('parallel_speaker_count', 'cable_awg'):
        parser.add_argument('--' + name.replace('_', '-'), type=int, metavar='N')
    parser.add_argument('--wiring-mode', choices=WIRING_MODES)
    parser.add_argument('--ported', action='store_true', default=None, help='add a subsonic high-pass; needs --fb-hz')
    for name in UNSAFE_FLAGS:
        parser.add_argument('--' + name.replace('_', '-'), action='store_true', default=None, help='always refused')
    return parser


def main(argv=None):
    parser = _parser()
    args = vars(parser.parse_args(argv))
    preset, listing, everything = args.pop('preset'), args.pop('list_presets'), args.pop('all_presets')
    as_json, as_yaml = args.pop('json'), args.pop('emit_yaml')
    values = {name: value for name, value in args.items() if value is not None}
    try:
        for name in UNSAFE_FLAGS:
            if values.get(name):
                _setup({name: True})        # refused whatever else is asked for
        if (listing or everything) and values:
            parser.error('--list-presets and --all-presets take no electrical values')
        if listing:
            if as_yaml:
                parser.error('--list-presets has no YAML output')
            rows = list_presets()
            print(json.dumps(rows, indent=2) if as_json else '\n'.join(
                f"{'safe   ' if row['safe'] else 'REFUSED'}  {row['name']}: {row['description']}" for row in rows))
            return 0
        if preset is None and not values:
            everything = True
        reports = [evaluate(name) for name in SAFE_PRESETS] if everything else [evaluate(preset, **values)]
    except AmpImpedanceError as error:
        if as_json:
            print(json.dumps({'ok': False, 'code': error.code, 'message': str(error)}, indent=2))
        print(f"{'REFUSED' if isinstance(error, AmpImpedanceSafetyError) else 'error'}: {error}", file=sys.stderr)
        return 2
    if as_json:
        print(json.dumps(reports if everything else reports[0], indent=2, allow_nan=False))
    elif as_yaml:
        print('---\n'.join(f"# {report['preset'] or 'custom'}\n" + render_yaml(report['camilladsp_config'])
                           for report in reports), end='')
    else:
        print('\n\n'.join(map(format_report, reports)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
