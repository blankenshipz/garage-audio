"""Speaker sensitivity, critical distance, amplifier power and garage SPL planner. Offline and deterministic.

``analyze_plan`` judges one plan, ``required_power`` sizes the amplifier for a target level,
``critical_distance_report`` gives the critical distance and ``build_camilladsp_config`` a cut-only CamillaDSP
configuration with limiters sized to protect the speaker. Nothing is played, applied or written.
The results are estimates, not measurements.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import select
import sys

from .dsp_linter import DspLinterError, lint_dsp_config

SCHEMA_VERSION = 1
PROG = 'python3 -m garage_audio.speaker_sensitivity_spl_planner'
SABINE_CONSTANT = 0.057
IMPEDANCES_OHM = (4, 6, 8)
SENSITIVITY_REFS = ('1w1m', '2.83v')
LAYOUTS = {'mono': 1, 'stereo': 2, 'pair+sub': 2}               # number of main speakers
PLACEMENTS = {'free-space': 0.0, 'wall': 3.0, 'corner': 6.0}    # boundary gain in dB
ENVIRONMENTS = ('room', 'free-field')
DSP_LAYOUTS = ('stereo', '2.1', 'biamp')
SAMPLE_RATES_HZ = (44100, 48000, 88200, 96000, 176400, 192000)
NIOSH_LEVEL_DBA, NIOSH_HOURS, NIOSH_EXCHANGE_DB = 85.0, 8.0, 3.0
REFUSE_ABOVE_DBA = 94.0
THIN_MARGIN_DB = 3.0
TOLERANCE = 1e-9
SUB_MIXER_GAIN_DB = -6.1                                        # two of them sum to less than 0 dBFS
SUBSONIC_FLOOR_HZ = 18.0
SUBSONIC_SHARE = 0.7
STATUSES = ('pass', 'warn', 'fail')

# Inclusive numeric bounds (lowest, highest, unit). A lowest value of None means "above zero".
LIMITS = {
    'sensitivity_db': (70.0, 115.0, 'dB'), 'rated_power_w': (None, 5000.0, 'W'), 'amp_rms_w': (None, 20000.0, 'W'),
    'room_volume_m3': (5.0, 10000.0, 'm3'), 'rt60_s': (0.1, 10.0, 's'), 'directivity_q': (1.0, 30.0, ''),
    'distance_m': (0.1, 100.0, 'm'), 'crest_factor_db': (10.0, 20.0, 'dB'), 'target_spl_db': (40.0, 130.0, 'dB'),
    'play_minutes': (1.0, 240.0, 'min'), 'sweep_level_dbfs': (-60.0, -12.0, 'dBFS'),
    'identify_level_dbfs': (-60.0, -20.0, 'dBFS'), 'limiter_dbfs': (-12.0, -0.1, 'dBFS'),
    'eq_freq_hz': (20.0, 20000.0, 'Hz'), 'eq_q': (0.1, 10.0, ''), 'eq_gain_db': (-12.0, 0.0, 'dB'),
    'shelf_freq_hz': (20.0, 20000.0, 'Hz'), 'shelf_q': (0.1, 0.7071, ''), 'shelf_gain_db': (-12.0, 0.0, 'dB'),
    'tweeter_hpf_hz': (800.0, 10000.0, 'Hz'), 'tweeter_rated_w': (None, 5000.0, 'W'),
    'tweeter_amp_rms_w': (None, 20000.0, 'W'), 'sub_rated_w': (None, 5000.0, 'W'),
    'sub_amp_rms_w': (None, 20000.0, 'W'), 'sub_crossover_hz': (40.0, 200.0, 'Hz'), 'sub_delay_ms': (0.0, 20.0, 'ms'),
    'port_tuning_hz': (15.0, 100.0, 'Hz'), 'subsonic_hz': (SUBSONIC_FLOOR_HZ, 100.0, 'Hz'),
}
CHOICES = {'sensitivity_ref': SENSITIVITY_REFS, 'impedance_ohm': IMPEDANCES_OHM, 'layout': tuple(LAYOUTS),
           'placement': tuple(PLACEMENTS), 'environment': ENVIRONMENTS, 'dsp_layout': DSP_LAYOUTS,
           'sample_rate_hz': SAMPLE_RATES_HZ}
DEFAULTS = {
    'sensitivity_db': None, 'sensitivity_ref': '1w1m', 'impedance_ohm': None, 'rated_power_w': None,
    'amp_rms_w': None, 'layout': 'stereo', 'placement': 'free-space', 'environment': 'room', 'room_volume_m3': None,
    'rt60_s': None, 'directivity_q': None, 'distance_m': None, 'crest_factor_db': 14.0, 'target_spl_db': None,
    'play_minutes': 60.0, 'sweep_level_dbfs': -12.0, 'identify_level_dbfs': -20.0, 'limiter_dbfs': None,
    'eq_freq_hz': None, 'eq_q': None, 'eq_gain_db': None, 'shelf_freq_hz': None, 'shelf_q': None,
    'shelf_gain_db': None, 'dsp_layout': 'stereo', 'sample_rate_hz': 48000, 'tweeter_hpf_hz': None,
    'tweeter_rated_w': None, 'tweeter_amp_rms_w': None, 'sub_rated_w': None, 'sub_amp_rms_w': None,
    'sub_crossover_hz': 80.0, 'sub_delay_ms': 0.0, 'port_tuning_hz': None, 'subsonic_hz': None,
}


def _preset_values(description, **values):
    return {'description': description, **values}


PRESETS = {
    'high-eff-pa-two-car-bay': _preset_values(
        'Efficient PA pair on the wall of a two-car bay', sensitivity_db=97.0, rated_power_w=300.0, amp_rms_w=200.0,
        placement='wall', room_volume_m3=110.0, rt60_s=0.9, directivity_q=6.0, distance_m=4.0, target_spl_db=84.0),
    'bookshelf-workbench-nearfield': _preset_values(
        'Small bookshelf pair close to a workbench', sensitivity_db=86.0, sensitivity_ref='2.83v', impedance_ohm=8,
        rated_power_w=80.0, amp_rms_w=50.0, placement='wall', room_volume_m3=60.0, rt60_s=0.6, directivity_q=3.0,
        distance_m=0.8, target_spl_db=78.0),
    'low-sens-4ohm-amp-warn': _preset_values(
        'Insensitive 4 ohm pair that leaves a small amplifier little headroom', sensitivity_db=84.0,
        sensitivity_ref='2.83v', impedance_ohm=4, rated_power_w=120.0, amp_rms_w=60.0, room_volume_m3=80.0,
        rt60_s=0.5, directivity_q=2.0, distance_m=3.0, crest_factor_db=15.0, target_spl_db=85.0),
    'driveway-12m-freefield-warn': _preset_values(
        'Outdoor pair heard 12 m down the driveway', sensitivity_db=98.0, rated_power_w=400.0, amp_rms_w=500.0,
        placement='wall', environment='free-field', directivity_q=8.0, distance_m=12.0, crest_factor_db=12.0,
        target_spl_db=88.0),
    'reverberant-concrete-dc-check': _preset_values(
        'Bare concrete garage, listening beyond the critical distance', sensitivity_db=90.0, rated_power_w=150.0,
        amp_rms_w=100.0, placement='wall', room_volume_m3=90.0, rt60_s=2.8, directivity_q=3.0, distance_m=3.0,
        target_spl_db=80.0),
    'home-gym-90dba-exposure-warn': _preset_values(
        'Home gym pair with a sub, played loud for 90 minutes', sensitivity_db=92.0, rated_power_w=200.0,
        amp_rms_w=250.0, layout='pair+sub', placement='corner', room_volume_m3=75.0, rt60_s=0.7, directivity_q=4.0,
        distance_m=2.5, crest_factor_db=10.0, target_spl_db=90.0, play_minutes=90.0),
    'underpowered-clip-overload-fail': _preset_values(
        'One small speaker and amplifier asked to fill a large bay', sensitivity_db=82.0, sensitivity_ref='2.83v',
        impedance_ohm=8, rated_power_w=10.0, amp_rms_w=15.0, layout='mono', room_volume_m3=120.0, rt60_s=0.4,
        directivity_q=2.0, distance_m=5.0, crest_factor_db=12.0, target_spl_db=94.0),
    'unsafe-positive-eq-fail': _preset_values(
        'A bass boost, which is refused', sensitivity_db=86.0, sensitivity_ref='2.83v', impedance_ohm=8,
        rated_power_w=80.0, amp_rms_w=50.0, placement='wall', room_volume_m3=60.0, rt60_s=0.6, directivity_q=3.0,
        distance_m=1.0, target_spl_db=78.0, eq_freq_hz=80.0, eq_gain_db=3.0),
}

# The DSP fields that only one layout uses, and the fields that no configuration uses.
LAYOUT_FIELDS = {'biamp': ('tweeter_hpf_hz', 'tweeter_rated_w', 'tweeter_amp_rms_w'),
                 '2.1': ('sub_rated_w', 'sub_amp_rms_w', 'sub_crossover_hz', 'sub_delay_ms')}
NOT_IN_CONFIG = ('play_minutes', 'sweep_level_dbfs', 'identify_level_dbfs')
_HIGHPASS_HELP = '; dsp-config high-passes the speakers (stereo), the woofers (biamp) or the sub (2.1)'
FIELD_HELP = {
    'rated_power_w': '; with --dsp-layout biamp, of the woofer alone',
    'amp_rms_w': "; with --dsp-layout biamp, of the woofer's amplifier alone",
    'port_tuning_hz': _HIGHPASS_HELP, 'subsonic_hz': _HIGHPASS_HELP,
    **{name: f'; dsp-config takes it only with --dsp-layout {layout}'
       for layout, names in LAYOUT_FIELDS.items() for name in names},
    **dict.fromkeys(NOT_IN_CONFIG, '; refused by dsp-config'),
}

ASSUMPTIONS = (
    'Sensitivity is on the listening axis. From 2.83 V it is converted with the nominal impedance.',
    'Boundary gain (free space 0, wall +3, corner +6 dB) is added once, to the source level; the direct and the '
    'reverberant field both follow from it. Q is the directivity of the speaker itself, without the wall.',
    'Main speakers are summed as uncorrelated (+3 dB for a pair) at the same distance. A sub adds nothing to the '
    'level.',
    'The amplifier RMS rating is taken as the most it can give on a signal peak, so peak power is continuous power '
    'times the crest factor. Speaker heating is judged on continuous power.',
    'The computed unweighted level is compared with the NIOSH limits as if it were dBA.',
)
SAFETY_NOTE = ('Read-only: nothing was changed and no sound was played. This is an estimate; measure before relying on '
               'it.')
CONFIG_HEADER = ('# Offline proposal: this configuration was not applied. Replace both device placeholders, and check '
                 'the channel order with the amplifiers off.\n'
                 '# The limiters assume that a 0 dBFS sine gives each amplifier exactly its stated RMS power.')


class SpeakerPlanError(ValueError):
    def __init__(self, message, code='invalid_value'):
        super().__init__(message)
        self.code, self.message = code, message


class SpeakerSafetyError(SpeakerPlanError):
    def __init__(self, message):
        super().__init__(message, 'safety_bound')


# ---- input ---------------------------------------------------------------------------------------
def _label(value):
    return ascii(str(value))[1:-1][:60]


def _number(value, name):
    low, high, unit = LIMITS[name]
    if type(value) not in (int, float):
        raise SpeakerPlanError(f'{name}: must be a number')
    if type(value) is float and not math.isfinite(value):
        raise SpeakerPlanError(f'{name}: must be a finite number')
    safety = name in ('limiter_dbfs', 'sweep_level_dbfs', 'identify_level_dbfs', 'eq_gain_db', 'shelf_gain_db',
                      'shelf_q', 'tweeter_hpf_hz', 'sub_delay_ms', 'subsonic_hz', 'play_minutes')
    if (value <= 0 if low is None else value < low) or value > high:
        bounds = f'above 0 and at most {high:g}' if low is None else f'from {low:g} to {high:g}'
        message = f'{name}: must be {bounds}{" " + unit if unit else ""}'
        raise SpeakerSafetyError(message) if safety else SpeakerPlanError(message)
    return float(value)


def _choice(value, name):
    allowed = CHOICES[name]
    if isinstance(value, bool) or value not in allowed:
        raise SpeakerPlanError(f'{name}: must be one of {", ".join(map(str, allowed))}')
    return allowed[allowed.index(value)]


def _preset(name):
    if not isinstance(name, str) or name not in PRESETS:
        raise SpeakerPlanError(f'preset: unknown preset {_label(name)}', 'unknown_preset')
    return PRESETS[name]


def _require(setup, *names):
    for name in names:
        if setup[name] is None:
            raise SpeakerPlanError(f'{name}: is required', 'missing_field')


def _setup(preset, values):
    """All fields, validated. Which of them are required is up to the caller."""
    setup = dict(DEFAULTS)
    if preset is not None:
        setup.update({key: value for key, value in _preset(preset).items() if key != 'description'})
    for name, value in values.items():
        if name not in DEFAULTS:
            raise SpeakerPlanError(f'{_label(name)}: is not a known field', 'unknown_field')
        if value is not None:
            setup[name] = value
    for name, value in setup.items():
        if value is not None:
            setup[name] = _choice(value, name) if name in CHOICES else _number(value, name)
    for prefix in ('eq', 'shelf'):
        freq, gain, q = (setup[f'{prefix}_{part}'] for part in ('freq_hz', 'gain_db', 'q'))
        if (freq is None) != (gain is None) or (q is not None and gain is None):
            raise SpeakerPlanError(f'{prefix}: needs both {prefix}_freq_hz and {prefix}_gain_db')
    if setup['environment'] == 'free-field' and (setup['room_volume_m3'], setup['rt60_s']) != (None, None):
        raise SpeakerPlanError('environment: free-field has no room volume or RT60', 'conflict')
    floor = _subsonic_floor(setup)
    if setup['subsonic_hz'] is not None and setup['subsonic_hz'] < floor - TOLERANCE:
        raise SpeakerSafetyError(f'subsonic_hz: must be at least {floor:g} Hz for a port tuned to '
                                 f"{setup['port_tuning_hz']:g} Hz")
    return setup


def _subsonic_floor(setup):
    return max(SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE * (setup['port_tuning_hz'] or 0.0))


# ---- physics -------------------------------------------------------------------------------------
def sensitivity_1w_db(sensitivity_db, sensitivity_ref='1w1m', impedance_ohm=None):
    """The sensitivity at 1 W and 1 m. 2.83 V into Z ohm is 2.83^2 / Z watts."""
    value = _number(sensitivity_db, 'sensitivity_db')
    if _choice(sensitivity_ref, 'sensitivity_ref') == '1w1m':
        return value
    if impedance_ohm is None:
        raise SpeakerPlanError('impedance_ohm: is required for a sensitivity at 2.83 V', 'missing_field')
    return value - 10 * math.log10(2.83 ** 2 / _choice(impedance_ohm, 'impedance_ohm'))


def critical_distance_m(directivity_q, room_volume_m3, rt60_s):
    """0.057 * sqrt(Q V / RT60), metric."""
    return SABINE_CONSTANT * math.sqrt(_number(directivity_q, 'directivity_q')
                                       * _number(room_volume_m3, 'room_volume_m3') / _number(rt60_s, 'rt60_s'))


def niosh_allowed_minutes(level_dba):
    return 60 * NIOSH_HOURS / 2 ** ((level_dba - NIOSH_LEVEL_DBA) / NIOSH_EXCHANGE_DB)


def _room_distance(setup):
    if setup['environment'] == 'free-field':
        return None
    _require(setup, 'directivity_q', 'room_volume_m3', 'rt60_s')
    return critical_distance_m(setup['directivity_q'], setup['room_volume_m3'], setup['rt60_s'])


def _db_sum(*levels):
    return 10 * math.log10(sum(10 ** (level / 10) for level in levels if level is not None))


def _solve(setup):
    """The levels and powers of a plan, unrounded."""
    _require(setup, 'sensitivity_db', 'rated_power_w', 'distance_m')
    dc = _room_distance(setup)
    s1 = sensitivity_1w_db(setup['sensitivity_db'], setup['sensitivity_ref'], setup['impedance_ohm'])
    # The levels of all main speakers together at 1 W each.
    source = s1 + PLACEMENTS[setup['placement']] + 10 * math.log10(LAYOUTS[setup['layout']])
    direct = source - 20 * math.log10(setup['distance_m'])
    reverberant = None if dc is None else source - 20 * math.log10(dc)
    combined = _db_sum(direct, reverberant)
    ratio = 10 ** (setup['crest_factor_db'] / 10)
    amp, rated, target = setup['amp_rms_w'], setup['rated_power_w'], setup['target_spl_db']
    if target is None:
        _require(setup, 'amp_rms_w')                    # the plan is then the amplifier played up to its peaks
        watts = amp / ratio
    else:
        watts = 10 ** ((target - combined) / 10)
    gain = 10 * math.log10(watts)
    level = combined + gain if target is None else target
    clean = min(rated, rated if amp is None else amp / ratio)
    return {'sensitivity_1w_db': s1, 'critical_distance_m': dc, 'direct_spl_db': direct + gain,
            'reverberant_spl_db': None if reverberant is None else reverberant + gain, 'combined_spl_db': level,
            'peak_spl_db': level + setup['crest_factor_db'], 'continuous_w': watts, 'required_amp_w': watts * ratio,
            'amp_margin_db': None if amp is None else 10 * math.log10(amp / (watts * ratio)),
            'speaker_margin_db': 10 * math.log10(rated / watts),
            'max_clean_spl_db': None if amp is None else combined + 10 * math.log10(clean)}


def _finding(status, code, message):
    return {'status': status, 'code': code, 'message': message}


def _findings(setup, solved):
    found = []
    level = solved['combined_spl_db']
    if level > REFUSE_ABOVE_DBA + TOLERANCE:
        found.append(_finding('fail', 'SPL_REFUSED', f'{level:.1f} dB is above {REFUSE_ABOVE_DBA:g} dBA; refused.'))
    elif level > NIOSH_LEVEL_DBA + TOLERANCE:
        found.append(_finding('warn', 'SPL_ABOVE_NIOSH', f'{level:.1f} dB is above {NIOSH_LEVEL_DBA:g} dBA: NIOSH '
                              f'allows {niosh_allowed_minutes(level):.0f} minutes a day.'))
    amp = solved['amp_margin_db']
    if amp is not None and amp < -TOLERANCE:
        found.append(_finding('fail', 'AMP_CLIPPING', f'The amplifier clips: peaks need {-amp:.2f} dB more than '
                              'its RMS rating.'))
    elif amp is not None and setup['target_spl_db'] is not None and amp < THIN_MARGIN_DB - TOLERANCE:
        found.append(_finding('warn', 'AMP_HEADROOM_THIN', f'Only {max(amp, 0):.2f} dB of amplifier headroom; keep '
                              f'{THIN_MARGIN_DB:g} dB.'))
    speaker = solved['speaker_margin_db']
    if speaker < -TOLERANCE:
        found.append(_finding('fail', 'SPEAKER_OVERLOAD', f'The speaker overheats: continuous power is '
                              f'{-speaker:.2f} dB over its rating.'))
    elif speaker < THIN_MARGIN_DB - TOLERANCE:
        found.append(_finding('warn', 'SPEAKER_HEADROOM_THIN', f'Only {max(speaker, 0):.2f} dB of speaker power '
                              f'headroom; keep {THIN_MARGIN_DB:g} dB.'))
    return found


def _verdict(statuses):
    return max(statuses, key=STATUSES.index, default='pass')


def _tidy(value):
    return None if value is None else round(value, 3) + 0.0


def _round_up(value):
    """Up to 4 significant digits, so that an amplifier of this size is never too small."""
    step = 10.0 ** (math.floor(math.log10(value)) - 3)
    return float(f'{math.ceil(value / step - 1e-6) * step:.4g}')


def _report(setup, solved):
    findings = _findings(setup, solved)
    verdict = _verdict([item['status'] for item in findings])
    level = solved['combined_spl_db']
    report = {'schema_version': SCHEMA_VERSION, 'verdict': verdict, 'ok': verdict != 'fail',
              'inputs': {key: value for key, value in setup.items() if value is not None}}
    report.update({key: _tidy(value) for key, value in solved.items()
                   if key not in ('continuous_w', 'required_amp_w')})
    report.update(
        continuous_w=float(f"{solved['continuous_w']:.4g}"), required_amp_w=_round_up(solved['required_amp_w']),
        exposure={'play_minutes': setup['play_minutes'], 'allowed_minutes': _tidy(niosh_allowed_minutes(level)),
                  'dose_pct': _tidy(100 * setup['play_minutes'] / niosh_allowed_minutes(level))},
        findings=findings, assumptions=list(ASSUMPTIONS), safety_note=SAFETY_NOTE)
    return report


def analyze_plan(preset=None, **values):
    """Judge one plan. Without ``target_spl_db`` it is the amplifier played until its peaks reach its rating."""
    setup = _setup(preset, values)
    _require(setup, 'amp_rms_w')
    return _report(setup, _solve(setup))


def required_power(preset=None, **values):
    """The amplifier power for ``target_spl_db`` plus its crest headroom. ``amp_rms_w`` is optional."""
    setup = _setup(preset, values)
    _require(setup, 'target_spl_db')
    return _report(setup, _solve(setup))


def critical_distance_report(preset=None, **values):
    setup = _setup(preset, values)
    dc = _room_distance(setup)
    distance = setup['distance_m']
    over = None if dc is None or distance is None else 20 * math.log10(distance / dc)
    return {'schema_version': SCHEMA_VERSION, 'verdict': 'pass', 'ok': True, 'environment': setup['environment'],
            'critical_distance_m': _tidy(dc), 'distance_m': distance, 'reverberant_minus_direct_db': _tidy(over),
            'safety_note': SAFETY_NOTE}


def compare_plans(names, **values):
    """The presets, best first. A refused one is listed as failed with its reason."""
    rows = []
    for name in names:
        _preset(name)
        try:
            report = analyze_plan(name, **values)
        except SpeakerSafetyError as error:
            rows.append({'preset': name, 'verdict': 'fail', 'combined_spl_db': None, 'amp_margin_db': None,
                         'speaker_margin_db': None, 'reasons': [error.message]})
            continue
        rows.append({'preset': name, 'verdict': report['verdict'], 'combined_spl_db': report['combined_spl_db'],
                     'amp_margin_db': report['amp_margin_db'], 'speaker_margin_db': report['speaker_margin_db'],
                     'reasons': [item['message'] for item in report['findings']]})
    rows.sort(key=lambda row: (STATUSES.index(row['verdict']), row['amp_margin_db'] is None,
                               -(row['amp_margin_db'] or 0.0), row['preset']))
    verdict = _verdict([row['verdict'] for row in rows])
    return {'schema_version': SCHEMA_VERSION, 'verdict': verdict, 'ok': verdict != 'fail', 'plans': rows,
            'safety_note': SAFETY_NOTE}


def thresholds():
    return {'niosh': {'level_dba': NIOSH_LEVEL_DBA, 'hours': NIOSH_HOURS, 'exchange_db': NIOSH_EXCHANGE_DB},
            'warn_above_dba': NIOSH_LEVEL_DBA, 'fail_above_dba': REFUSE_ABOVE_DBA, 'thin_margin_db': THIN_MARGIN_DB,
            'subsonic_min_hz': SUBSONIC_FLOOR_HZ, 'subsonic_share_of_port_tuning': SUBSONIC_SHARE,
            'limits': {name: {'min': low, 'max': high, 'unit': unit} for name, (low, high, unit) in LIMITS.items()}}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def limiter_threshold_dbfs(rated_power_w, amp_rms_w):
    """The highest limiter threshold that keeps a fully clipped (square) signal within the speaker rating.

    A 0 dBFS sine gives the amplifier's RMS power, and a square wave of the same peak twice that. Raises
    SpeakerSafetyError if less than -12 dBFS would be needed.
    """
    needed = 10 * math.log10(_number(rated_power_w, 'rated_power_w') / (2 * _number(amp_rms_w, 'amp_rms_w')))
    low, high, _ = LIMITS['limiter_dbfs']
    if needed < low - TOLERANCE:
        raise SpeakerSafetyError(f'limiter: {needed:.2f} dBFS would be needed to protect the speaker, below '
                                 f'{low:g} dBFS; use a smaller amplifier')
    return max(low, min(high, math.floor(needed * 100 + 1e-7) / 100))


def _biquad(kind, freq, q, gain):
    return {'type': 'Biquad', 'parameters': {'type': kind, 'freq': freq, 'q': q, 'gain': gain}}


def _combo(kind, freq, order):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': order}}


def _lint_options(outputs, port_tuning_hz):
    options = {'speaker_mode': 'biamp', 'tweeter_channels': [2, 3]} if outputs == 4 else {}
    if port_tuning_hz is not None:
        # The ported drivers are the sub if there is one, else the speakers or woofers.
        options.setdefault('speaker_mode', '2.1' if outputs == 3 else 'stereo')
        options.update(ported_sub_channels=[2] if outputs == 3 else [0, 1], port_tuning_hz=port_tuning_hz)
    return options


def _assert_config_safe(config, port_tuning_hz=None):
    """Refuse any boost, processor, unsafe limiter or delay, unprotected tweeter or linter finding."""
    if set(config) - {'title', 'devices', 'filters', 'mixers', 'pipeline'}:
        raise SpeakerSafetyError('config: processors and other sections are refused')
    for mixer in config.get('mixers', {}).values():
        for target in mixer['mapping']:
            gains = [source.get('gain', 0.0) for source in target['sources']]
            if any(gain > 0 for gain in gains) or sum(10 ** (gain / 20) for gain in gains) > 1 + TOLERANCE:
                raise SpeakerSafetyError('config: a mixer would boost or sum above 0 dBFS')
    for name, item in config['filters'].items():
        kind, parameters = item['type'], item['parameters']
        if kind not in ('Biquad', 'BiquadCombo', 'Delay', 'Limiter') or parameters.get('gain', 0) > 0:
            raise SpeakerSafetyError(f'config: filter {_label(name)} is refused (a boost or an unexpected type)')
        if kind == 'Limiter':
            _number(parameters['clip_limit'], 'limiter_dbfs')
        if kind == 'Delay':
            _number(parameters['delay'], 'sub_delay_ms')
    outputs = config['devices']['playback']['channels']
    try:
        lint = lint_dsp_config(config, **_lint_options(outputs, port_tuning_hz))
    except DspLinterError as error:
        raise SpeakerSafetyError(f'config: {error}') from None
    if lint['verdict'] != 'pass' or lint['warnings']:
        raise SpeakerSafetyError('config: ' + ' '.join(lint['violations'] + lint['warnings']))


def _refuse_unused(setup, values):
    """Refuse a given value that would have no effect on the configuration. Values of a preset are not "given"."""
    layout = setup['dsp_layout']
    unused = {name for other, names in LAYOUT_FIELDS.items() if other != layout for name in names}
    unused.update(NOT_IN_CONFIG)
    if setup['sensitivity_ref'] == '1w1m':
        unused.add('impedance_ohm')
    if setup['environment'] == 'free-field':
        unused.add('directivity_q')
    given = [name for name in DEFAULTS if name in unused and values.get(name) is not None]
    if given:
        raise SpeakerPlanError(f'{", ".join(given)}: not used by dsp-config with the {layout} layout and these '
                               'inputs; leave it out', 'unused_field')


def _plan_for_config(preset, values):
    """(setup, report) of a plan that may have a configuration. A failed plan is refused with all its reasons."""
    setup = _setup(preset, values)
    _refuse_unused(setup, values)
    _require(setup, 'amp_rms_w')
    report = _report(setup, _solve(setup))
    if report['verdict'] == 'fail':
        reasons = [item['message'] for item in report['findings'] if item['status'] == 'fail']
        raise SpeakerSafetyError('refused plan: ' + ' '.join(reasons))
    return setup, report


def _subsonic_hz(setup):
    return setup['subsonic_hz'] or max(20.0, _subsonic_floor(setup))


def _config(setup):
    layout = setup['dsp_layout']
    biamp, sub = layout == 'biamp', layout == '2.1'
    needed = {'main': limiter_threshold_dbfs(setup['rated_power_w'], setup['amp_rms_w'])}
    if biamp:
        _require(setup, 'tweeter_hpf_hz', 'tweeter_rated_w')
        needed['tweeter'] = limiter_threshold_dbfs(setup['tweeter_rated_w'],
                                                   setup['tweeter_amp_rms_w'] or setup['amp_rms_w'])
    if sub:
        _require(setup, 'sub_rated_w')
        needed['sub'] = limiter_threshold_dbfs(setup['sub_rated_w'], setup['sub_amp_rms_w'] or setup['amp_rms_w'])
    asked = setup['limiter_dbfs']
    if asked is not None:
        if asked > min(needed.values()):
            raise SpeakerSafetyError(f'limiter_dbfs: {asked:g} dBFS would not protect the speaker; at most '
                                     f'{min(needed.values()):g} dBFS')
        needed = dict.fromkeys(needed, asked)

    filters, mains, low = {}, [], []
    if setup['shelf_gain_db'] is not None:
        filters['cut_shelf'] = _biquad('Lowshelf', setup['shelf_freq_hz'], setup['shelf_q'] or 0.7071,
                                       setup['shelf_gain_db'])
        mains.append('cut_shelf')
    if setup['eq_gain_db'] is not None:
        filters['cut_eq'] = _biquad('Peaking', setup['eq_freq_hz'], setup['eq_q'] or 1.0, setup['eq_gain_db'])
        mains.append('cut_eq')
    # The sub always has a subsonic high-pass; speakers and woofers have one if a port or a corner was given.
    if sub or setup['port_tuning_hz'] is not None or setup['subsonic_hz'] is not None:
        subsonic = _subsonic_hz(setup)
        upper = setup['sub_crossover_hz'] if sub else setup['tweeter_hpf_hz'] if biamp else None
        if upper is not None and subsonic >= upper:
            raise SpeakerSafetyError(f'subsonic_hz: {subsonic:g} Hz is not below the {"sub" if sub else "woofer"} '
                                     f'crossover of {upper:g} Hz')
        filters['subsonic_highpass'] = _combo('ButterworthHighpass', subsonic, 4)
        if not sub:
            mains.append('subsonic_highpass')
    if sub:
        crossover = setup['sub_crossover_hz']
        filters['mains_highpass'] = _combo('LinkwitzRileyHighpass', crossover, 4)
        filters['sub_lowpass'] = _combo('LinkwitzRileyLowpass', crossover, 4)
        filters['sub_delay'] = {'type': 'Delay', 'parameters': {'delay': setup['sub_delay_ms'], 'unit': 'ms',
                                                                'subsample': False}}
        mains.append('mains_highpass')
        low = ['subsonic_highpass', 'sub_lowpass', 'sub_delay']
    if biamp:
        filters['woofer_lowpass'] = _combo('LinkwitzRileyLowpass', setup['tweeter_hpf_hz'], 4)
        filters['tweeter_highpass'] = _combo('LinkwitzRileyHighpass', setup['tweeter_hpf_hz'], 4)
        mains.append('woofer_lowpass')
    for name, threshold in needed.items():
        filters[f'limiter_{name}'] = {'type': 'Limiter', 'parameters': {'clip_limit': threshold, 'soft_clip': False}}

    outputs = 4 if biamp else 3 if sub else 2
    config = {
        'title': 'Speaker protection, cut-only',
        'devices': {
            'samplerate': setup['sample_rate_hz'], 'chunksize': 1024,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': outputs, 'device': 'hw:PLAYBACK_PLACEHOLDER',
                         'format': 'S32_LE'}},
        'filters': filters}
    steps = []
    if outputs > 2:
        routes = [[(0, 0.0)], [(1, 0.0)]] * (1 + biamp)
        if sub:
            routes.append([(0, SUB_MIXER_GAIN_DB), (1, SUB_MIXER_GAIN_DB)])
        config['mixers'] = {'outputs': {
            'channels': {'in': 2, 'out': outputs},
            'mapping': [{'dest': dest, 'sources': [{'channel': channel, 'gain': gain, 'inverted': False}
                                                   for channel, gain in sources]}
                        for dest, sources in enumerate(routes)]}}
        steps.append({'type': 'Mixer', 'name': 'outputs'})
    steps.append({'type': 'Filter', 'channels': [0, 1], 'names': [*mains, 'limiter_main']})
    if biamp:
        # The cuts are for the woofers only.
        steps.append({'type': 'Filter', 'channels': [2, 3], 'names': ['tweeter_highpass', 'limiter_tweeter']})
    if sub:
        steps.append({'type': 'Filter', 'channels': [2], 'names': [*low, 'limiter_sub']})
    config['pipeline'] = steps
    return config


def build_camilladsp_config(preset=None, **values):
    """A CamillaDSP configuration as a dict, with no linter violation or warning.

    Outputs: 0 and 1 are the speakers (woofers if bi-amped); then the tweeters 2 and 3, or the sub 2. A plan that
    fails, or whose speaker a limiter from -12 dBFS up cannot protect, raises SpeakerSafetyError.
    """
    setup, _ = _plan_for_config(preset, values)
    config = _config(setup)
    _assert_config_safe(config, setup['port_tuning_hz'])
    return config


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


def render_yaml(config, port_tuning_hz=None):
    """The YAML text, with a header saying it was not applied. An unsafe configuration is refused."""
    try:
        _assert_config_safe(config, port_tuning_hz)
        return '\n'.join([CONFIG_HEADER, *_yaml_lines(config, 0)]) + '\n'
    except (KeyError, TypeError, AttributeError):
        raise SpeakerPlanError('config: is not a configuration of build_camilladsp_config') from None


# ---- command line --------------------------------------------------------------------------------
def _json(value):
    return json.dumps(value, indent=2, allow_nan=False)


def _emit(text, stream='stdout'):
    """Print. A reader that left changes neither the exit status nor what is on stderr. False if it left."""
    file = getattr(sys, stream)
    if file is None:
        return True
    try:
        print(text, file=file, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)         # for the flush of the interpreter at its end
        os.dup2(sink, file.fileno())
        os.close(sink)
        return False
    return True


def _reader_left():
    """Whether stdout is a pipe that nobody reads any more, found out without writing to it."""
    try:
        poll = select.poll()
        poll.register(sys.stdout.fileno(), 0)
        return any(event & (select.POLLERR | select.POLLHUP) for _, event in poll.poll(0))
    except (AttributeError, OSError, ValueError):
        return False


def _fail(error, as_json):
    payload = {'verdict': 'fail', 'ok': False, 'code': error.code, 'message': error.message}
    left = as_json and not _emit(_json(payload))
    if not left and not _reader_left():
        _emit(f'error: {error.message}', 'stderr')
    return 2


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise SpeakerPlanError(' '.join(message.split()), 'usage')

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


_COMMANDS = (('analyze', 'judge one plan'), ('distance', 'show the critical distance'),
             ('watts', 'size the amplifier for a target level'), ('compare', 'rank presets'),
             ('dsp-config', 'print a CamillaDSP configuration'), ('presets', 'print the presets'),
             ('thresholds', 'print the limits'))


def _parser():
    parser = _Parser(prog=PROG, allow_abbrev=False,
                     description='Speaker sensitivity, critical distance, amplifier power and SPL. Read-only.',
                     epilog='Exit status: 0 pass, 1 warn, 2 fail, refused or wrong arguments.')
    commands = parser.add_subparsers(dest='command', metavar='COMMAND', required=True)
    for name, text in _COMMANDS:
        command = commands.add_parser(name, allow_abbrev=False, help=text, description=text.capitalize() + '.')
        command.add_argument('--json', action='store_true', help='print JSON')
        if name == 'thresholds':
            continue
        command.add_argument('--preset', metavar='NAME', action='append', default=[],
                             help='a preset' + ('; can be repeated' if name in ('compare', 'presets') else ''))
        if name == 'compare':
            command.add_argument('--all', action='store_true', help='all presets')
        if name == 'presets':
            continue
        for field in DEFAULTS:
            allowed = CHOICES.get(field)
            command.add_argument('--' + field.replace('_', '-'), metavar='VALUE',
                                 help='one of ' + ', '.join(map(str, allowed)) if allowed else
                                 'a number' + (f' in {LIMITS[field][2]}' if LIMITS[field][2] else '')
                                 + FIELD_HELP.get(field, ''))
    return parser


def _fields(options):
    values = {}
    for name in DEFAULTS:
        text = getattr(options, name)
        if text is None:
            continue
        if name in CHOICES:
            values[name] = next((item for item in CHOICES[name] if str(item) == text), text)
        else:
            try:
                values[name] = float(text)
            except ValueError:
                raise SpeakerPlanError(f'{name}: must be a number') from None
    return values


def _line(label, text):
    return f'  {label:<21} {text}'


def _optional(value, pattern, missing):
    return missing if value is None else pattern.format(value)


def _report_text(report, title):
    free = 'none (free field)'
    lines = [f"{title}: {report['verdict'].upper()}",
             _line('Sensitivity 1W/1m', f"{report['sensitivity_1w_db']:.2f} dB"),
             _line('Critical distance', _optional(report['critical_distance_m'], '{:.2f} m', free)),
             _line('Direct SPL', f"{report['direct_spl_db']:.1f} dB"),
             _line('Reverberant SPL', _optional(report['reverberant_spl_db'], '{:.1f} dB', free)),
             _line('Continuous SPL', f"{report['combined_spl_db']:.1f} dB"),
             _line('Peak SPL', f"{report['peak_spl_db']:.1f} dB"),
             _line('Power per speaker', f"{report['continuous_w']:.4g} W continuous"),
             _line('Required amplifier', f"{report['required_amp_w']:.4g} W RMS per speaker"),
             _line('Amplifier headroom', _optional(report['amp_margin_db'], '{:+.2f} dB', 'no amplifier given')),
             _line('Speaker headroom', f"{report['speaker_margin_db']:+.2f} dB"),
             _line('Most clean level', _optional(report['max_clean_spl_db'], '{:.1f} dB', 'no amplifier given')),
             _line('NIOSH daily dose', f"{report['exposure']['dose_pct']:.1f} % in "
                   f"{report['exposure']['play_minutes']:g} min")]
    lines += [f"  [{item['status']}] {item['code']}: {item['message']}" for item in report['findings']]
    return '\n'.join([*lines, report['safety_note']])


def _distance_text(report):
    lines = ['Critical distance']
    if report['critical_distance_m'] is None:
        lines.append('  None in a free field: there is no reverberant sound.')
    else:
        lines.append(_line('Critical distance', f"{report['critical_distance_m']:.2f} m"))
        if report['reverberant_minus_direct_db'] is not None:
            lines.append(_line(f"At {report['distance_m']:g} m",
                               f"reverberant minus direct is {report['reverberant_minus_direct_db']:+.1f} dB"))
    return '\n'.join([*lines, report['safety_note']])


def _compare_text(report):
    lines = [f"Plans, the best first: {report['verdict'].upper()}"]
    for row in report['plans']:
        detail = ('refused' if row['combined_spl_db'] is None else
                  f"{row['combined_spl_db']:.1f} dB, amplifier {row['amp_margin_db']:+.1f} dB, "
                  f"speaker {row['speaker_margin_db']:+.1f} dB")
        lines.append(f"  [{row['verdict']}] {row['preset']}: {detail}")
        lines += [f'         {reason}' for reason in row['reasons']]
    return '\n'.join([*lines, report['safety_note']])


def _thresholds_text(values):
    lines = [f"Warn above {values['warn_above_dba']:g} dBA, refuse above {values['fail_above_dba']:g} dBA "
             '(NIOSH: 85 dBA for 8 h, 3 dB exchange).', 'Limits (inclusive):']
    for name, item in values['limits'].items():
        low = 'above 0' if item['min'] is None else f"from {item['min']:g}"
        lines.append(f"  {name:<20} {low} to {item['max']:g} {item['unit']}".rstrip())
    lines.append(f"Subsonic high-pass: at least max({values['subsonic_min_hz']:g}, "
                 f"{values['subsonic_share_of_port_tuning']:g} x port tuning) Hz.")
    return '\n'.join(lines)


def _run(options):
    """(text, exit status) of one command."""
    command = options.command
    if command == 'thresholds':
        return (_json if options.json else _thresholds_text)(thresholds()), 0
    if command == 'presets':
        chosen = {name: _preset(name) for name in options.preset} or PRESETS
        if options.json:
            return _json(chosen), 0
        if options.preset:
            return '\n'.join(line for name, values in chosen.items() for line in
                             [name, *(f'  {key}: {value}' for key, value in values.items())]), 0
        return '\n'.join(f"{name:<32} {values['description']}" for name, values in chosen.items()), 0
    values = _fields(options)
    if command == 'compare':
        if options.all == bool(options.preset):
            raise SpeakerPlanError('compare: give either --all or --preset', 'usage')
        report = compare_plans(list(PRESETS) if options.all else options.preset, **values)
        return (_json if options.json else _compare_text)(report), STATUSES.index(report['verdict'])
    if len(options.preset) > 1:
        raise SpeakerPlanError('preset: can be given once here', 'usage')
    preset = options.preset[0] if options.preset else None
    if command == 'distance':
        report = critical_distance_report(preset, **values)
        return (_json if options.json else _distance_text)(report), 0
    if command == 'dsp-config':
        setup, report = _plan_for_config(preset, values)
        config = build_camilladsp_config(preset, **values)
        text = render_yaml(config, setup['port_tuning_hz'])
        notes = [item['message'] for item in report['findings']]
        if setup['dsp_layout'] == '2.1' and setup['port_tuning_hz'] is None:
            source = 'the default' if setup['subsonic_hz'] is None else 'as given'
            notes.append(f'The sub high-pass is at {_subsonic_hz(setup):g} Hz, {source}, and was not checked against '
                         'a port. For a ported sub give --port-tuning-hz.')
        status = STATUSES.index(report['verdict'])
        if options.json:
            return _json({'verdict': report['verdict'], 'ok': True, 'applied': False, 'notes': notes,
                          'config': config, 'yaml': text}), status
        return ''.join(f'# NOTE: {note}\n' for note in notes) + text.rstrip('\n'), status
    report = (analyze_plan if command == 'analyze' else required_power)(preset, **values)
    title = 'Speaker plan' if command == 'analyze' else 'Amplifier sizing'
    text = _json(report) if options.json else _report_text(report, title)
    return text, STATUSES.index(report['verdict'])


def main(argv=None):
    """Run one command and return the exit status: 0 pass, 1 warn, 2 fail, refused or wrong arguments."""
    argv = sys.argv[1:] if argv is None else list(argv)
    try:
        text, status = _run(_parser().parse_args(argv))
    except SystemExit as stop:              # --help
        return stop.code or 0
    except SpeakerPlanError as error:
        return _fail(error, '--json' in argv)
    _emit(text)
    return status


if __name__ == '__main__':
    sys.exit(main())
