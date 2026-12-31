"""Speaker dispersion, toe-in and the listening window of a workshop (stdlib only).

``analyze(...)`` compares the left/right balance at three spots, the workbench, the centre and the car bay, searches for
the toe-in that keeps it best, checks the woofer at the crossover, and returns a plain dict with a cut-only CamillaDSP
configuration in ``yaml``. ``analyze_preset``, ``solve_toe_in``, ``evaluate_spot``, ``off_axis_db``, ``ka``,
``beaming_frequency_hz``, ``glare_shelf``, ``build_camilladsp_config`` and ``emit_camilladsp_yaml`` are the parts.

Everything that is unsafe or unusable raises ``ToeInError``, a ``ValueError``. The command line turns it into exit status 2.

Coordinates, seen from above, in metres:

* The speakers are on the line y = 0: left at (-spacing / 2, 0), right at (+spacing / 2, 0).
* The listening row is at y = listener_distance_m. The spots are center (x = 0), left_workbench (x = -lateral_walk_m) and
  right_car_bay (x = +lateral_walk_m).
* toe_in_deg turns both speakers inward: the left one toward +x, the right one toward -x. 0 is straight ahead, along +y.

Geometry of a spot (x, D) with the spacing S and the toe-in t:

* d_L = hypot(x + S/2, D), d_R = hypot(x - S/2, D).
* theta_L = |atan2(S/2 + x, D) - t|, theta_R = |atan2(S/2 - x, D) - t|, in degrees: the absolute angle between the axis
  of a speaker and the direction from it to the spot.

Level:

* raw = -6 * (theta / (waveguide_horizontal_deg / 2))^2 dB, so -6 dB at half the beamwidth.
* off_axis_db = raw down to -18 dB. Below it, off_axis_db = -18 - 6 * (1 - exp(-(-raw - 18) / 6)). This joins with the same
  value and slope, and approaches -24 dB without ever going below it.
* level = off_axis_db - 20 * log10(d / d_ref), with d_ref = 1 m: relative to one speaker on its axis at 1 m.
* lr_imbalance_db = |level_L - level_R|; arrival_delta_ms = |d_L - d_R| / 343 * 1000.
* Worst off-center imbalance = the larger one of left_workbench and right_car_bay.

Toe-in solver: 0 to 55 degrees in steps of 1. Of the angles with max(|off_axis_db|) <= 3.0 dB at the center, it takes the
one with the smallest worst off-center imbalance, and the smallest angle of equal ones. If no angle satisfies the
center, recommended_toe_in_deg is None.

Woofer: ka = 2 * pi * crossover_hz / 343 * (diameter_mm / 2000). ka = 1 is at f_beam_hz = 343 / (pi * diameter_mm / 1000).
Above ka = 2.2 the woofer is much narrower than the tweeter that takes over.

Glare trim: with theta_center <= 5 degrees and a beamwidth <= 70 degrees, a high shelf cuts
1 + 2 * (70 - beamwidth) / 40 dB, which is 1 dB at 70 degrees and 3 dB at 30. Its corner is where the tweeter has ka = 1,
within 3000 to 8000 Hz and not below the crossover. Otherwise there is no shelf. No gain is ever above 0 dB.

Subsonic high-pass: fourth-order Butterworth at 18 Hz or higher, and for a ported box at max(18, 0.75 * fb_hz) or higher.
Not given, it is 20 Hz for a sealed box and that floor for a ported one.

The model is one broadband number per angle, in a free field. It has no reflections, no height and no frequency. It
says which way to turn the speakers and does not replace listening and measuring. Toe-in changes levels and never
arrival times. Read-only: nothing here opens a device or a connection, plays sound or applies a setting.
"""
import argparse
import json
import math
import os
import sys

from .dsp_linter import lint_dsp_config
from .multi_seat_eq_consensus_engine import parse_emitted_yaml, to_yaml

SCHEMA_VERSION = 1
KIND = 'speaker_toe_in_dispersion'
SPEED_OF_SOUND_MPS, REFERENCE_DISTANCE_M = 343.0, 1.0

# Hard limits, both ends allowed.
LIMITS = {
    'speaker_spacing_m': (1.0, 12.0, 'm'), 'listener_distance_m': (1.0, 12.0, 'm'), 'lateral_walk_m': (0.0, 6.0, 'm'),
    'toe_in_deg': (0.0, 60.0, 'degrees'), 'waveguide_horizontal_deg': (30.0, 160.0, 'degrees'),
    'tweeter_diameter_mm': (12.0, 75.0, 'mm'), 'woofer_diameter_mm': (75.0, 380.0, 'mm'),
    'crossover_hz': (800.0, 5000.0, 'Hz'), 'limiter_db': (-12.0, -0.1, 'dBFS'),
    'fb_hz': (10.0, 120.0, 'Hz'), 'sub_hpf_hz': (18.0, 120.0, 'Hz')}
MIN_SHELF_Q, MAX_SHELF_Q = 0.1, 0.7071              # the lower one is excluded
ENCLOSURES = ('sealed', 'ported')
DEFAULTS = {
    'speaker_spacing_m': 3.0, 'listener_distance_m': 2.5, 'lateral_walk_m': 1.5, 'toe_in_deg': 0.0,
    'waveguide_horizontal_deg': 90.0, 'tweeter_diameter_mm': 25.4, 'woofer_diameter_mm': 165.0, 'crossover_hz': 1800.0,
    'limiter_db': -1.0, 'enclosure_type': 'sealed', 'fb_hz': None, 'sub_hpf_hz': None, 'shelf_q': MAX_SHELF_Q,
    'boost_off_axis_treble': False}

HALF_BEAM_DB, KNEE_DB, FLOOR_DB = 6.0, 18.0, -24.0
SOLVER_ANGLES_DEG, CENTER_ROLLOFF_LIMIT_DB, TIE_DB = range(56), 3.0, 1e-9
UNIFORM_DB, COLLAPSE_DB, TRADING_GAIN_DB = 3.0, 4.5, 1.0
KA_LIMIT = 2.2
ON_AXIS_DEG, NARROW_DEG = 5.0, 70.0
SHELF_FREQ_HZ = (3000.0, 8000.0)
SUBSONIC_FLOOR_HZ, PORT_RATIO, SEALED_HPF_HZ, HPF_ORDER = 18.0, 0.75, 20.0, 4
SAMPLE_RATE_HZ = 48000
SPOTS = ('left_workbench', 'center', 'right_car_bay')

FLAG_TEXT = {
    'WORKSHOP_COVERAGE_UNIFORM': 'Left and right stay within 3 dB from the workbench to the car bay.',
    'TIME_INTENSITY_TRADING_ACTIVE': 'This toe-in improves the worst off-center balance by 1 dB or more over 0 degrees.',
    'OFF_CENTER_STEREO_COLLAPSE_WARN': 'Off center, one speaker is more than 4.5 dB louder: the stereo image collapses.',
    'WOOFER_BEAMING_DIRECTIVITY_MISMATCH_WARN':
        'The woofer beams at the crossover (ka above 2.2). Cross lower if the tweeter allows it, or use a smaller woofer.',
    'ON_AXIS_BRIGHTNESS_TRIMMED': 'A cut-only high shelf softens the on-axis glare of a narrow speaker.',
    'NO_POSITIVE_OFF_AXIS_BOOST_VERIFIED': 'No filter of the configuration has a gain above 0 dB.'}
SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied. An estimate, not a measurement.'

# name: (description, values that differ from DEFAULTS)
PRESETS = {
    'cross_axis_45deg_time_intensity_workshop': (
        'Wide 90 degree speakers crossed in front of the center.',
        {'toe_in_deg': 45.0, 'woofer_diameter_mm': 130.0}),
    'straight_ahead_0deg_stereo_collapse_warn': (
        'The same speakers straight ahead: the image collapses at the bench.',
        {'toe_in_deg': 0.0, 'woofer_diameter_mm': 130.0}),
    'narrow_60deg_horn_on_axis_trimmed': (
        'Narrow 60 degree horns aimed at the center seat.',
        {'speaker_spacing_m': 3.5, 'listener_distance_m': 3.0, 'lateral_walk_m': 1.0, 'toe_in_deg': 30.0,
         'waveguide_horizontal_deg': 60.0, 'crossover_hz': 1400.0}),
    'large_10in_woofer_beaming_mismatch_warn': (
        'A 10-inch woofer crossed too high into a 1-inch dome.',
        {'toe_in_deg': 45.0, 'woofer_diameter_mm': 254.0, 'crossover_hz': 2500.0}),
    'ported_35hz_cross_axis_two_car_garage': (
        'Ported speakers, tuned to 35 Hz, across a two-car garage.',
        {'speaker_spacing_m': 4.0, 'listener_distance_m': 3.5, 'lateral_walk_m': 2.0, 'toe_in_deg': 45.0,
         'crossover_hz': 1400.0, 'enclosure_type': 'ported', 'fb_hz': 35.0}),
    'unsafe_boost_off_axis_treble': (
        'UNSAFE, always refused: asks to boost the treble off the axis.', {'boost_off_axis_treble': True}),
    'unsafe_500hz_crossover_tweeter_risk': (
        'UNSAFE, always refused: a 500 Hz crossover can destroy the tweeter.', {'crossover_hz': 500.0})}


class ToeInError(ValueError):
    """A refusal with a stable ``code``. The message starts with the name of the value."""

    def __init__(self, message, code='invalid_value'):
        super().__init__(message)
        self.message, self.code = message, code


# ---- values --------------------------------------------------------------------------------------
def _finite(value, name):
    try:
        if type(value) in (int, float) and math.isfinite(value):
            return float(value) + 0.0       # no -0.0
    except OverflowError:                   # an int that is too large for a float
        pass
    raise ToeInError(f'{name}: must be a finite number')


def _number(value, name):
    number, (low, high, unit) = _finite(value, name), LIMITS[name]
    if not low <= number <= high:
        reason = '; the 800 Hz floor protects the tweeter' if name == 'crossover_hz' and number < low else ''
        raise ToeInError(f'{name}: must be from {low:g} to {high:g} {unit}{reason}', 'out_of_range')
    return number


def subsonic_floor_hz(enclosure_type, fb_hz=None):
    """The lowest high-pass that is accepted: 18 Hz, and max(18, 0.75 * fb_hz) for a ported box."""
    if not isinstance(enclosure_type, str) or enclosure_type not in ENCLOSURES:
        raise ToeInError(f"enclosure_type: must be one of {', '.join(ENCLOSURES)}")
    if enclosure_type == 'sealed':
        if fb_hz is not None:
            raise ToeInError('fb_hz: a sealed box has no port tuning')
        return SUBSONIC_FLOOR_HZ
    if fb_hz is None:
        raise ToeInError('fb_hz: a ported box needs its port tuning')
    return max(SUBSONIC_FLOOR_HZ, PORT_RATIO * _number(fb_hz, 'fb_hz'))


def _shelf_q(value):
    number = _finite(value, 'shelf_q')
    if not MIN_SHELF_Q < number <= MAX_SHELF_Q:
        raise ToeInError(f'shelf_q: must be above {MIN_SHELF_Q:g} and at most {MAX_SHELF_Q:g}', 'out_of_range')
    return number


def _inputs(given):
    unknown = sorted(set(given) - set(DEFAULTS))
    if unknown:
        raise ToeInError(f"{unknown[0]}: is not an input of this engine")
    values = {**DEFAULTS, **given}
    boost = values['boost_off_axis_treble']
    if type(boost) is not bool:
        raise ToeInError('boost_off_axis_treble: must be true or false')
    if boost:
        raise ToeInError('boost_off_axis_treble: boosting is never allowed. It overheats the tweeter and makes the '
                         'axis harsh. Turn the speakers instead.', 'unsafe_boost')
    for name in LIMITS:
        if name not in ('fb_hz', 'sub_hpf_hz'):
            values[name] = _number(values[name], name)
    values['shelf_q'] = _shelf_q(values['shelf_q'])
    floor = subsonic_floor_hz(values['enclosure_type'], values['fb_hz'])
    if values['fb_hz'] is not None:
        values['fb_hz'] = float(values['fb_hz'])
    if values['sub_hpf_hz'] is None:
        values['sub_hpf_hz'] = max(floor, SEALED_HPF_HZ) if values['enclosure_type'] == 'sealed' else floor
    else:
        values['sub_hpf_hz'] = _number(values['sub_hpf_hz'], 'sub_hpf_hz')
        if values['sub_hpf_hz'] < floor:
            raise ToeInError(f'sub_hpf_hz: must be {floor:g} Hz or higher for this box', 'out_of_range')
    return values


# ---- dispersion ----------------------------------------------------------------------------------
def off_axis_db(theta_deg, waveguide_horizontal_deg):
    """The loss at an angle to the axis, from 0 to -24 dB."""
    theta = abs(_finite(theta_deg, 'theta_deg'))
    loss = HALF_BEAM_DB * (theta / (_number(waveguide_horizontal_deg, 'waveguide_horizontal_deg') / 2)) ** 2
    if loss > KNEE_DB:
        room = -FLOOR_DB - KNEE_DB
        loss = KNEE_DB + room * (1 - math.exp(-(loss - KNEE_DB) / room))
    return 0.0 - loss


def ka(freq_hz, diameter_mm):
    """The circumference of a round cone or dome in wavelengths."""
    return 2 * math.pi * freq_hz / SPEED_OF_SOUND_MPS * (diameter_mm / 2000)


def beaming_frequency_hz(diameter_mm):
    """Where ka = 1."""
    return SPEED_OF_SOUND_MPS / (math.pi * diameter_mm / 1000)


def evaluate_spot(x_m, speaker_spacing_m, listener_distance_m, toe_in_deg, waveguide_horizontal_deg):
    """Distances, angles, levels, balance and arrival times at (x_m, listener_distance_m)."""
    x, half = _finite(x_m, 'x_m'), _number(speaker_spacing_m, 'speaker_spacing_m') / 2
    distance, toe = _number(listener_distance_m, 'listener_distance_m'), _number(toe_in_deg, 'toe_in_deg')
    result = {'x_m': x}
    for side, across in (('left', half + x), ('right', half - x)):
        away = math.hypot(across, distance)
        theta = abs(math.degrees(math.atan2(across, distance)) - toe)
        loss = off_axis_db(theta, waveguide_horizontal_deg)
        result[side] = {'distance_m': away, 'off_axis_deg': theta, 'off_axis_db': loss,
                        'level_db': loss - 20 * math.log10(away / REFERENCE_DISTANCE_M)}
    left, right = result['left'], result['right']
    difference = left['level_db'] - right['level_db']
    return {**result, 'lr_imbalance_db': abs(difference),
            'louder_speaker': 'equal' if abs(difference) < TIE_DB else 'left' if difference > 0 else 'right',
            'arrival_delta_ms': abs(left['distance_m'] - right['distance_m']) / SPEED_OF_SOUND_MPS * 1000}


def _window(spacing, distance, walk, toe, beam):
    """(the three spots, worst off-center imbalance, rolloff at the center)"""
    spots = {name: evaluate_spot(x + 0.0, spacing, distance, toe, beam) for name, x in zip(SPOTS, (-walk, 0.0, walk))}
    worst = max(spots[name]['lr_imbalance_db'] for name in ('left_workbench', 'right_car_bay'))
    return spots, worst, max(abs(spots['center'][side]['off_axis_db']) for side in ('left', 'right'))


def solve_toe_in(speaker_spacing_m, listener_distance_m, lateral_walk_m, waveguide_horizontal_deg):
    """The toe-in with the best off-center balance that keeps the center within 3 dB of the axis."""
    walk = _number(lateral_walk_m, 'lateral_walk_m')
    best, allowed, straight = None, [], None
    for angle in SOLVER_ANGLES_DEG:
        _, worst, rolloff = _window(speaker_spacing_m, listener_distance_m, walk, float(angle), waveguide_horizontal_deg)
        if angle == 0:
            straight = worst
        if rolloff <= CENTER_ROLLOFF_LIMIT_DB:
            allowed.append(angle)
            if best is None or worst < best[1] - TIE_DB:
                best = angle, worst, rolloff
    return {'recommended_toe_in_deg': best and best[0], 'best_worst_imbalance_db': best and best[1],
            'center_rolloff_db': best and best[2], 'straight_ahead_worst_imbalance_db': straight,
            'allowed_from_deg': allowed[0] if allowed else None, 'allowed_to_deg': allowed[-1] if allowed else None,
            'center_rolloff_limit_db': CENTER_ROLLOFF_LIMIT_DB, 'angles_tested': len(SOLVER_ANGLES_DEG)}


def glare_shelf(theta_center_deg, waveguide_horizontal_deg, tweeter_diameter_mm=25.4, crossover_hz=1800.0,
                shelf_q=MAX_SHELF_Q):
    """The cut-only high shelf for a narrow speaker aimed at the center, or None."""
    theta, beam = _finite(theta_center_deg, 'theta_center_deg'), _number(waveguide_horizontal_deg, 'waveguide_horizontal_deg')
    dome, crossover = _number(tweeter_diameter_mm, 'tweeter_diameter_mm'), _number(crossover_hz, 'crossover_hz')
    q = _shelf_q(shelf_q)
    if abs(theta) > ON_AXIS_DEG or beam > NARROW_DEG:
        return None
    low, high = SHELF_FREQ_HZ
    corner = max(crossover, min(high, max(low, beaming_frequency_hz(dome))))
    return {'type': 'Highshelf', 'freq_hz': round(corner, 1), 'q': q, 'gain_db': -round(1 + 2 * (NARROW_DEG - beam) / 40, 2)}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_camilladsp_config(sub_hpf_hz, limiter_db, shelf=None):
    """A stereo configuration as a dict: high-pass, optional cut-only shelf, and the limiter last on both outputs."""
    filters = {'subsonic_highpass': {'type': 'BiquadCombo', 'parameters': {
        'type': 'ButterworthHighpass', 'freq': _number(sub_hpf_hz, 'sub_hpf_hz'), 'order': HPF_ORDER}}}
    if shelf is not None:
        if _finite(shelf['gain_db'], 'shelf gain') > 0:
            raise ToeInError('shelf gain: must be 0 dB or below', 'unsafe_boost')
        filters['glare_trim'] = {'type': 'Biquad', 'parameters': {
            'type': 'Highshelf', 'freq': _finite(shelf['freq_hz'], 'shelf freq'), 'q': _shelf_q(shelf['q']),
            'gain': float(shelf['gain_db'])}}
    filters['limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': _number(limiter_db, 'limiter_db'), 'soft_clip': False}}
    device = {'type': 'Alsa', 'format': 'S32_LE', 'channels': 2}
    return {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024, 'volume_limit': 0.0,
                        'capture': {**device, 'device': 'hw:CAPTURE_PLACEHOLDER'},
                        'playback': {**device, 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
            'filters': filters,
            'pipeline': [{'type': 'Filter', 'channels': [index], 'names': list(filters)} for index in (0, 1)]}


def emit_camilladsp_yaml(config, name='custom', fb_hz=None):
    """(YAML text, lint result) of a configuration. Any violation, warning or gain above 0 dB is a refusal."""
    ported = {} if fb_hz is None else {'ported_sub_channels': [0, 1], 'port_tuning_hz': fb_hz}
    report = lint_dsp_config(config, speaker_mode='stereo', **ported)
    lint = {key: report[key] for key in ('verdict', 'violations', 'warnings')}
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        raise ToeInError('configuration: refused by dsp_linter. ' + ' '.join(lint['violations'] + lint['warnings']),
                         'lint_failed')
    if any(item['parameters'].get('gain', 0.0) > 0 for item in config['filters'].values()):
        raise ToeInError('configuration: a filter boosts', 'unsafe_boost')
    notes = (f'Cut-only toe-in configuration: {name}', 'Outputs: 0 left, 1 right, full range into the crossover of the speaker.',
             'Replace both device names, and set the format and channel counts of your interface.',
             'Never boost, and never remove the limiter.')
    text = '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(config), ''])
    if parse_emitted_yaml(text) != config:
        raise ToeInError('configuration: the YAML differs from what was checked', 'lint_failed')
    return text, lint


# ---- report --------------------------------------------------------------------------------------
def _rounded(value):
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_rounded(item) for item in value]
    return round(value, 4) + 0.0 if type(value) is float else value


def _flags(worst, straight, woofer_ka, shelf):
    found = {
        'WORKSHOP_COVERAGE_UNIFORM': worst <= UNIFORM_DB,
        'TIME_INTENSITY_TRADING_ACTIVE': straight - worst >= TRADING_GAIN_DB,
        'OFF_CENTER_STEREO_COLLAPSE_WARN': worst > COLLAPSE_DB,
        'WOOFER_BEAMING_DIRECTIVITY_MISMATCH_WARN': woofer_ka > KA_LIMIT,
        'ON_AXIS_BRIGHTNESS_TRIMMED': shelf is not None,
        'NO_POSITIVE_OFF_AXIS_BOOST_VERIFIED': True}     # emit_camilladsp_yaml has refused everything else
    return [name for name, present in found.items() if present]


def _analyze(name, given):
    values = _inputs(given)
    room = [values[key] for key in ('speaker_spacing_m', 'listener_distance_m', 'lateral_walk_m')]
    beam, woofer, crossover = (values[key] for key in ('waveguide_horizontal_deg', 'woofer_diameter_mm', 'crossover_hz'))
    spots, worst, rolloff = _window(*room, values['toe_in_deg'], beam)
    solver = solve_toe_in(*room, beam)
    theta = max(spots['center'][side]['off_axis_deg'] for side in ('left', 'right'))
    shelf = glare_shelf(theta, beam, values['tweeter_diameter_mm'], crossover, values['shelf_q'])
    text, lint = emit_camilladsp_yaml(
        build_camilladsp_config(values['sub_hpf_hz'], values['limiter_db'], shelf), name, values['fb_hz'])
    straight, woofer_ka = solver['straight_ahead_worst_imbalance_db'], ka(crossover, woofer)
    flags = _flags(worst, straight, woofer_ka, shelf)
    report = _rounded({
        'schema_version': SCHEMA_VERSION, 'kind': KIND, 'name': name, 'ok': True,
        'verdict': 'warn' if any(flag.endswith('_WARN') for flag in flags) else 'pass',
        'applied': False, 'live_sound_changed': False, 'inputs': values, 'd_ref_m': REFERENCE_DISTANCE_M,
        'spots': spots, 'worst_off_center_imbalance_db': worst, 'improvement_over_straight_ahead_db': straight - worst,
        'theta_center_deg': theta, 'center_rolloff_db': rolloff,
        'ka_woofer': woofer_ka, 'f_beam_hz': beaming_frequency_hz(woofer),
        'recommended_toe_in_deg': solver['recommended_toe_in_deg'], 'solver': solver,
        'shelf': shelf, 'flags': flags, 'lint': lint, 'safety_note': SAFETY_NOTE})
    return {**report, 'yaml': text}


def analyze(**given):
    """The report for the inputs of DEFAULTS; what is not given has its default."""
    return _analyze('custom', given)


def preset_inputs(name):
    if not isinstance(name, str) or name not in PRESETS:
        raise ToeInError(f"preset: unknown. Choose one of {', '.join(PRESETS)}", 'unknown_preset')
    return dict(PRESETS[name][1])


def analyze_preset(name, **changes):
    """The report of a preset, with ``changes`` in place of its own values."""
    return _analyze(name, {**preset_inputs(name), **changes})


def list_presets():
    return [{'name': name, 'refused': name.startswith('unsafe_'), 'description': description}
            for name, (description, _) in PRESETS.items()]


def format_report(report):
    """A report for people."""
    values, solver, shelf = report['inputs'], report['solver'], report['shelf']
    lines = [f"{report['name']}: {report['verdict']}",
             f"  Toe-in {values['toe_in_deg']:g} deg, beamwidth {values['waveguide_horizontal_deg']:g} deg, spacing "
             f"{values['speaker_spacing_m']:g} m, distance {values['listener_distance_m']:g} m, walk +/-{values['lateral_walk_m']:g} m",
             '  Spot            d_L m  d_R m  off_L  off_R  lvl_L  lvl_R  L/R dB  louder  delta ms']
    for name in SPOTS:
        spot = report['spots'][name]
        left, right = spot['left'], spot['right']
        lines.append(f"  {name:<14} {left['distance_m']:>6.2f} {right['distance_m']:>6.2f} {left['off_axis_deg']:>6.1f} "
                     f"{right['off_axis_deg']:>6.1f} {left['level_db']:>6.1f} {right['level_db']:>6.1f} "
                     f"{spot['lr_imbalance_db']:>7.2f}  {spot['louder_speaker']:<6} {spot['arrival_delta_ms']:>9.2f}")
    lines.append(f"  Worst off-center imbalance {report['worst_off_center_imbalance_db']:.2f} dB, straight ahead "
                 f"{solver['straight_ahead_worst_imbalance_db']:.2f} dB")
    if solver['recommended_toe_in_deg'] is None:
        lines.append('  Recommended toe-in: none keeps the center within 3 dB')
    else:
        lines.append(f"  Recommended toe-in {solver['recommended_toe_in_deg']} deg: worst imbalance "
                     f"{solver['best_worst_imbalance_db']:.2f} dB, center rolloff {solver['center_rolloff_db']:.2f} dB")
    lines += [f"  Woofer ka {report['ka_woofer']:.2f} at {values['crossover_hz']:g} Hz, ka = 1 at {report['f_beam_hz']:.0f} Hz",
              '  Glare trim: ' + (f"{shelf['type']} {shelf['freq_hz']:g} Hz, Q {shelf['q']:g}, {shelf['gain_db']:+.2f} dB"
                                  if shelf else 'none'),
              f"  High-pass {values['sub_hpf_hz']:g} Hz, limiter {values['limiter_db']:g} dBFS",
              *(f'  {flag}: {FLAG_TEXT[flag]}' for flag in report['flags']),
              f"  dsp_linter: {report['lint']['verdict']}, {len(report['lint']['violations'])} violations, "
              f"{len(report['lint']['warnings'])} warnings",
              report['safety_note']]
    return '\n'.join(lines)


# ---- command line --------------------------------------------------------------------------------
OPTIONS = {
    '--spacing': 'speaker_spacing_m', '--distance': 'listener_distance_m', '--lateral-walk': 'lateral_walk_m',
    '--toe-in': 'toe_in_deg', '--waveguide': 'waveguide_horizontal_deg', '--tweeter-diameter': 'tweeter_diameter_mm',
    '--woofer-diameter': 'woofer_diameter_mm', '--crossover': 'crossover_hz', '--limiter': 'limiter_db',
    '--fb': 'fb_hz', '--sub-hpf': 'sub_hpf_hz'}


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.speaker_toe_in_dispersion_engine', allow_abbrev=False,
        description='Toe-in, dispersion and left/right balance across a workshop, with a cut-only configuration. Read-only.',
        epilog='Options replace the values of the preset, or the defaults. Exit status: 0 analysed, 2 refused or invalid.')
    parser.add_argument('--preset', metavar='NAME', help='start from a preset, see --list-presets')
    for flag, name in OPTIONS.items():
        low, high, unit = LIMITS[name]
        parser.add_argument(flag, dest=name, type=float, metavar='N', help=f'{name}, {low:g} to {high:g} {unit}')
    parser.add_argument('--enclosure', dest='enclosure_type', metavar='TYPE', help=' or '.join(ENCLOSURES))
    parser.add_argument('--shelf-q', dest='shelf_q', type=float, metavar='N', help='above 0.1, at most 0.7071')
    parser.add_argument('--boost-off-axis-treble', action='store_true', default=None, help='always refused')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    output.add_argument('--list-presets', action='store_true', help='list the presets')
    return parser


def _run(argv):
    options = _parser().parse_args(argv)
    if options.list_presets:
        print('\n'.join(f"{item['name']:<42} {item['description']}" for item in list_presets()))
        return 0
    given = {name: getattr(options, name) for name in DEFAULTS if getattr(options, name) is not None}
    try:
        report = analyze(**given) if options.preset is None else analyze_preset(options.preset, **given)
    except ToeInError as error:
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    if options.emit_yaml:
        print(report['yaml'], end='')
    else:
        print(json.dumps(report, indent=2, allow_nan=False) if options.json else format_report(report))
    return 0


def main(argv=None):
    """Run the command line. 0 is a finished analysis, 2 a refusal or an invalid value."""
    try:
        code = _run(argv)
        sys.stdout.flush()
        return code
    except BrokenPipeError:                 # the reader left, as with ``| head``
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


if __name__ == '__main__':
    sys.exit(main())
