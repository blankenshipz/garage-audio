"""Speaker directivity, toe-in and early-reflection comb filtering for a garage workbench (stdlib only).

``evaluate(preset=None, **values)`` judges one stereo setup. It takes the fields of ``DEFAULTS`` and returns a plain JSON
dict. Nothing is played, applied or written: the CamillaDSP configuration in the result is a proposal.

Coordinates, in m: the speakers stand at x = -S/2 and x = +S/2 on the line y = 0 and the workbench listener at (0, L).
Toe-in is the rotation of a speaker from straight ahead towards the centre line. The near sidewall is outside of each
speaker, at ``sidewall_distance_m`` from it.

* Speed of sound: c = 331.3 + 0.606 T.
* Beaming starts at ka = 1, that is f = c / (pi d).
* Directivity of a rigid circular piston in a baffle: D = 2 J1(ka sin(theta)) / (ka sin(theta)), for the front half-space.
  An angle of more than 90 degrees counts as 90.
* Reflections use the mirror image of the speaker. With the polarity kept, which a hard wall does, the reflection cancels
  at (2n - 1) c / (2 delta_d) and adds at n c / delta_d.

A null and the off-axis roll-off are never boosted. The only filter is a cut-only Highshelf, with a Limiter last. A value
that breaks a safety limit raises ``DirectivitySafetyError``; an unusable one raises ``DirectivityError``.
"""
import argparse
import json
import math
import sys

from garage_audio.dsp_linter import lint_dsp_config

MAX_SHELF_Q = 0.7071
MIN_SHELF_GAIN_DB = -12.0
LIMITER_RANGE_DBFS = (-12.0, -0.1)
LEVEL_FLOOR_DB = -60.0
HALF_LEVEL_ARGUMENT = 2.2150894            # 2 J1(x) / x = 0.5, the -6 dB point
STANDARD_ANGLES_DEG = (0, 15, 30, 45, 60)
STANDARD_FREQUENCIES_HZ = (500, 1000, 2000, 4000, 8000, 10000, 16000)
POSITION_FREQUENCIES_HZ = (8000, 10000)
COMB_ORDERS = 5
MATCH_ANGLE_DEG = 45.0
MATCHED_DB, MODERATE_DB = 2.0, 6.0         # directivity mismatch at the crossover
WELL_AIMED_DEG = 2.0
BEAMING_ADVISORY_DB = -3.0                 # tweeter at 10 kHz, workbench
NEAR_SIDEWALL_M = 0.6
NEAR_CEILING_M = 0.5
GLARE_BACK_OFF_PER_DB = 0.025
MAX_GLARE_BACK_OFF = 0.15
SIDEWALL_BACK_OFF = 0.05

DEFAULTS = {
    'woofer_diameter_mm': 165.0, 'tweeter_diameter_mm': 25.0, 'crossover_hz': 2000.0,
    'speaker_spacing_m': 2.2, 'listening_distance_m': 2.0, 'current_toe_in_deg': 0.0, 'secondary_offset_m': 2.7,
    'sidewall_distance_m': 1.2, 'ceiling_height_m': 2.7, 'speaker_height_m': 1.2, 'listener_height_m': 1.2,
    'temperature_c': 20.0, 'hf_glare_db': 0.0, 'shelf_freq_hz': 7000.0, 'shelf_q': MAX_SHELF_Q,
    'highshelf_gain_db': None, 'limiter_db': -1.0, 'comb_null_boost_db': 0.0, 'off_axis_boost_db': 0.0}
# What the model is meant for. Safety limits are checked apart from these.
LIMITS = {
    'woofer_diameter_mm': (20.0, 600.0), 'tweeter_diameter_mm': (5.0, 500.0), 'crossover_hz': (100.0, 20000.0),
    'speaker_spacing_m': (0.1, 30.0), 'listening_distance_m': (0.1, 50.0), 'current_toe_in_deg': (0.0, 60.0),
    'secondary_offset_m': (0.0, 30.0), 'sidewall_distance_m': (0.01, 30.0), 'ceiling_height_m': (1.0, 20.0),
    'speaker_height_m': (0.01, 20.0), 'listener_height_m': (0.01, 20.0), 'temperature_c': (-40.0, 60.0),
    'hf_glare_db': (0.0, 40.0), 'shelf_freq_hz': (6000.0, 8000.0), 'shelf_q': (0.1, math.inf)}
OVERRIDES = {
    'allow_positive_eq': 'positive EQ gain is never allowed; the engine only cuts',
    'allow_comb_null_boost': 'a comb-filter null cannot be filled by EQ: the reflection gets the same boost',
    'bypass_limiter': 'the output limiter is mandatory and last in the pipeline'}
PRESETS = {
    'workbench_nearfield_6in_dome_ideal_toe': {
        'summary': '6.5 inch 2-way with a 25 mm dome, 2.2 m apart, 2.0 m away, aimed at the bench',
        'values': {'crossover_hz': 1800.0, 'current_toe_in_deg': 28.8}},
    'concrete_sidewall_bright_glare_trimmed': {
        'summary': '0.35 m from bare concrete, 4.5 dB of on-axis glare cut by a Highshelf',
        'values': {'speaker_spacing_m': 2.4, 'listening_distance_m': 2.2, 'current_toe_in_deg': 20.0,
                   'sidewall_distance_m': 0.35, 'hf_glare_db': 4.5}},
    'wide_two_bay_off_axis_beaming_advisory': {
        'summary': '4.8 m apart without toe-in, so the listener is 35 degrees off axis of a 34 mm tweeter',
        'values': {'tweeter_diameter_mm': 34.0, 'speaker_spacing_m': 4.8, 'listening_distance_m': 3.4275,
                   'ceiling_height_m': 3.0}},
    'low_ceiling_comb_filter_advisory': {
        'summary': 'speaker at 2.15 m under a 2.4 m ceiling',
        'values': {'current_toe_in_deg': 28.0, 'ceiling_height_m': 2.4, 'speaker_height_m': 2.15}},
    'unsafe_boost_comb_filter_null': {
        'summary': 'REFUSED: asks for +6 dB at a comb-filter null',
        'values': {'sidewall_distance_m': 0.35, 'comb_null_boost_db': 6.0}},
    'unsafe_boost_off_axis_beaming': {
        'summary': 'REFUSED: asks for +5 dB to undo the off-axis roll-off',
        'values': {'speaker_spacing_m': 4.8, 'listening_distance_m': 3.4275, 'off_axis_boost_db': 5.0}},
    'unsafe_highshelf_q_overshoot': {
        'summary': 'REFUSED: asks for a Highshelf with Q 1.4, which overshoots above 0 dB',
        'values': {'hf_glare_db': 4.0, 'shelf_q': 1.4}}}
UNSAFE_PRESETS = tuple(name for name in PRESETS if name.startswith('unsafe_'))
SAFE_PRESETS = tuple(name for name in PRESETS if name not in UNSAFE_PRESETS)


class DirectivityError(ValueError):
    """An unusable value or an unknown name."""
    code = 'invalid_input'


class DirectivitySafetyError(DirectivityError):
    """A usable value that asks for something unsafe."""
    code = 'safety_refusal'


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name, low=-math.inf, high=math.inf):
    if type(value) not in (int, float):
        raise DirectivityError(f'{name}: must be a number, not {type(value).__name__}')
    try:
        value = float(value)
    except OverflowError:
        value = math.inf
    if not math.isfinite(value):
        raise DirectivityError(f'{name}: must be finite')
    if not low <= value <= high:
        span = f'{low:g} or more' if high == math.inf else f'from {low:g} to {high:g}'
        raise DirectivityError(f'{name}: must be {span}, got {value:g}')
    return value


def _positive(value, name):
    value = _number(value, name)
    if value <= 0:
        raise DirectivityError(f'{name}: must be more than 0, got {value:g}')
    return value


def _check_shelf_gain(value, name='highshelf_gain_db'):
    value = _number(value, name)
    if value > 0:
        raise DirectivitySafetyError(f'{name}: {value:+g} dB is a boost; only cuts (0 dB or less) are allowed')
    if value < MIN_SHELF_GAIN_DB:
        raise DirectivitySafetyError(f'{name}: {value:g} dB is a deeper cut than {MIN_SHELF_GAIN_DB:g} dB')
    return value


def _check_shelf_q(value, name='shelf_q'):
    value = _number(value, name)
    if value > MAX_SHELF_Q:
        raise DirectivitySafetyError(f'{name}: {value:g} is above {MAX_SHELF_Q}; the shelf would overshoot into a boost')
    return _number(value, name, *LIMITS['shelf_q'])


def _check_limiter(value, name='limiter_db'):
    value = _number(value, name)
    low, high = LIMITER_RANGE_DBFS
    if not low <= value <= high:
        raise DirectivitySafetyError(f'{name}: {value:g} dBFS is outside [{low:g}, {high:g}] dBFS')
    return value


def _setup(preset, values):
    values = dict(values)
    for name, reason in OVERRIDES.items():
        asked = values.pop(name, False)
        if type(asked) is not bool:
            raise DirectivityError(f'{name}: must be true or false')
        if asked:
            raise DirectivitySafetyError(f'{name}: refused; {reason}')
    if preset is not None and (type(preset) is not str or preset not in PRESETS):
        raise DirectivityError(f'preset: unknown {preset!r}; one of {", ".join(PRESETS)}')
    unknown = sorted(set(values) - set(DEFAULTS))
    if unknown:
        raise DirectivityError(f'{unknown[0]}: unknown parameter')
    setup = {**DEFAULTS, **(PRESETS[preset]['values'] if preset else {}), **values}
    for name, reason in (('comb_null_boost_db', OVERRIDES['allow_comb_null_boost']),
                         ('off_axis_boost_db', 'beaming is the geometry of the driver; a boost overloads the tweeter '
                                               'and is too bright on axis. Turn the speaker instead')):
        setup[name] = _number(setup[name], name)
        if setup[name] > 0:
            raise DirectivitySafetyError(f'{name}: {setup[name]:+g} dB refused; {reason}')
        if setup[name] < 0:
            raise DirectivityError(f'{name}: must be 0')
    setup['shelf_q'] = _check_shelf_q(setup['shelf_q'])
    setup['limiter_db'] = _check_limiter(setup['limiter_db'])
    if setup['highshelf_gain_db'] is not None:
        setup['highshelf_gain_db'] = _check_shelf_gain(setup['highshelf_gain_db'])
    for name, limits in LIMITS.items():
        setup[name] = _number(setup[name], name, *limits)
    for name in ('speaker_height_m', 'listener_height_m'):
        if setup[name] >= setup['ceiling_height_m']:
            raise DirectivityError(f'{name}: must be below ceiling_height_m')
    return setup


# ---- physics -------------------------------------------------------------------------------------
def speed_of_sound_mps(temperature_c=20.0):
    return 331.3 + 0.606 * _number(temperature_c, 'temperature_c', *LIMITS['temperature_c'])


def bessel_j1(x):
    """J1(x): the Taylor series up to 12, and above, where its terms cancel badly, the asymptotic Hankel expansion."""
    x = _number(x, 'x')
    if x < 0:
        return -bessel_j1(-x)
    if x <= 12.0:
        term = total = x / 2
        k = 0
        while abs(term) > 1e-18 * abs(total) and k < 100:
            k += 1
            term *= -(x / 2) ** 2 / (k * (k + 1))
            total += term
        return total
    parts, term = [1.0, 0.0], 1.0
    for k in range(1, 40):
        following = term * (4 - (2 * k - 1) ** 2) / (8 * k * x)
        if abs(following) >= abs(term) or abs(following) < 1e-18:
            break
        term = following
        parts[k % 2] += term * (-1) ** (k // 2)
    phase = x - 3 * math.pi / 4
    return math.sqrt(2 / (math.pi * x)) * (parts[0] * math.cos(phase) - parts[1] * math.sin(phase))


def beaming_frequency_hz(diameter_mm, c=None):
    """Where ka = 1: c / (pi d)."""
    return _c(c) / (math.pi * _positive(diameter_mm, 'diameter_mm') / 1000)


def _c(c):
    return speed_of_sound_mps() if c is None else _positive(c, 'c')


def ka(freq_hz, diameter_mm, c=None):
    """The circumference of the piston in wavelengths."""
    return math.pi * _positive(freq_hz, 'freq_hz') * _positive(diameter_mm, 'diameter_mm') / 1000 / _c(c)


def piston_directivity(freq_hz, diameter_mm, angle_deg, c=None):
    """D(theta), 1 on axis. Negative in every second side lobe."""
    angle = min(abs(_number(angle_deg, 'angle_deg', -180.0, 180.0)), 90.0)
    x = ka(freq_hz, diameter_mm, c) * math.sin(math.radians(angle))
    return 1.0 if x < 1e-8 else 2 * bessel_j1(x) / x


def off_axis_level_db(freq_hz, diameter_mm, angle_deg, c=None):
    """20 log10 |D|, but not below LEVEL_FLOOR_DB."""
    level = abs(piston_directivity(freq_hz, diameter_mm, angle_deg, c))
    return max(LEVEL_FLOOR_DB, 20 * math.log10(level)) if level > 0 else LEVEL_FLOOR_DB


def beamwidth_deg(freq_hz, diameter_mm, c=None):
    """The full -6 dB angle, or None if the level does not fall by 6 dB anywhere in front."""
    sine = HALF_LEVEL_ARGUMENT / ka(freq_hz, diameter_mm, c)
    return None if sine > 1 else 2 * math.degrees(math.asin(sine))


def directivity_match(crossover_hz, woofer_diameter_mm, tweeter_diameter_mm, c=None):
    """Tweeter minus woofer level, 45 degrees off axis at the crossover."""
    levels = [off_axis_level_db(crossover_hz, d, MATCH_ANGLE_DEG, c) for d in (woofer_diameter_mm, tweeter_diameter_mm)]
    mismatch = abs(levels[1] - levels[0])
    return {'crossover_hz': float(crossover_hz), 'compared_at_deg': MATCH_ANGLE_DEG,
            'woofer_ka': ka(crossover_hz, woofer_diameter_mm, c),
            'tweeter_ka': ka(crossover_hz, tweeter_diameter_mm, c),
            'woofer_beamwidth_deg': beamwidth_deg(crossover_hz, woofer_diameter_mm, c),
            'tweeter_beamwidth_deg': beamwidth_deg(crossover_hz, tweeter_diameter_mm, c),
            'woofer_level_db': levels[0], 'tweeter_level_db': levels[1], 'mismatch_db': mismatch,
            'verdict': 'matched' if mismatch <= MATCHED_DB else 'moderate' if mismatch <= MODERATE_DB else 'severe'}


def directivity_table(woofer_diameter_mm, tweeter_diameter_mm, c=None):
    """Level in dB for each driver, frequency and angle. Each driver is listed over the full range, without a crossover."""
    return [{'driver': driver, 'freq_hz': freq,
             'levels_db': {str(angle): off_axis_level_db(freq, diameter, angle, c) for angle in STANDARD_ANGLES_DEG}}
            for driver, diameter in (('woofer', woofer_diameter_mm), ('tweeter', tweeter_diameter_mm))
            for freq in STANDARD_FREQUENCIES_HZ]


def aim_angle_deg(speaker_spacing_m, listening_distance_m):
    """The toe-in that points both speakers exactly at the listener."""
    return math.degrees(math.atan(_positive(speaker_spacing_m, 'speaker_spacing_m') / 2
                                  / _positive(listening_distance_m, 'listening_distance_m')))


def toe_in_back_off(hf_glare_db=0.0, sidewall_distance_m=math.inf):
    """The share of the aim angle to leave out: 2.5 % per dB of glare up to 15 %, and 5 % for a sidewall nearer than 0.6 m."""
    glare = min(MAX_GLARE_BACK_OFF, GLARE_BACK_OFF_PER_DB * _number(hf_glare_db, 'hf_glare_db', *LIMITS['hf_glare_db']))
    return glare + (SIDEWALL_BACK_OFF if sidewall_distance_m < NEAR_SIDEWALL_M else 0.0)


def secondary_angles_deg(speaker_spacing_m, listening_distance_m, toe_in_deg, offset_m):
    """(near speaker, far speaker) off-axis angle at a position beside the bench, offset_m from the centre line."""
    half = speaker_spacing_m / 2
    near = math.degrees(math.atan((half - offset_m) / listening_distance_m))
    far = math.degrees(math.atan((half + offset_m) / listening_distance_m))
    return abs(near - toe_in_deg), abs(far - toe_in_deg)


def comb_filter(direct_m, reflected_m, c=None):
    """Delay, notches and peaks of one reflection."""
    c = _c(c)
    delta = _positive(reflected_m, 'reflected_m') - _positive(direct_m, 'direct_m')
    if delta <= 0:
        raise DirectivityError('reflected_m: must be longer than direct_m')
    orders = range(1, COMB_ORDERS + 1)
    return {'direct_m': direct_m, 'reflected_m': reflected_m, 'delta_m': delta, 'delay_ms': 1000 * delta / c,
            'spreading_loss_db': 20 * math.log10(direct_m / reflected_m),
            'notches_hz': [(2 * n - 1) * c / (2 * delta) for n in orders],
            'peaks_hz': [n * c / delta for n in orders]}


def reflection_paths_m(setup):
    """(direct, by the near sidewall, by the ceiling), with the mirror image of the speaker behind each surface.

    Sidewall: the image is at x = S/2 + 2 w, so reflected^2 = direct^2 + 4 w (w + S/2).
    Ceiling: the image is at the height 2 H - speaker height.
    """
    half, distance = setup['speaker_spacing_m'] / 2, setup['listening_distance_m']
    rise = setup['speaker_height_m'] - setup['listener_height_m']
    image_rise = 2 * setup['ceiling_height_m'] - setup['speaker_height_m'] - setup['listener_height_m']
    return (math.hypot(half, distance, rise),
            math.hypot(half + 2 * setup['sidewall_distance_m'], distance, rise),
            math.hypot(half, distance, image_rise))


# ---- configuration -------------------------------------------------------------------------------
def assert_config_safe(config):
    """Refuse any boost, a steep shelf, a missing or misplaced limiter, or a linter finding. Returns the linter report."""
    try:
        filters, pipeline = config['filters'], config['pipeline']
        outputs = set(range(config['devices']['playback']['channels']))
        for name, item in filters.items():
            parameters = item['parameters']
            if item['type'] == 'Limiter':
                _check_limiter(parameters['clip_limit'], f'{name}.clip_limit')
            elif item['type'] == 'Biquad' and parameters['type'] == 'Highshelf':
                _check_shelf_gain(parameters['gain'], f'{name}.gain')
                _check_shelf_q(parameters['q'], f'{name}.q')
            else:
                raise DirectivitySafetyError(f'{name}: only a Highshelf and a Limiter are allowed')
        last = pipeline[-1] if pipeline else {}
        if (not last or last.get('bypassed') or filters[last['names'][-1]]['type'] != 'Limiter'
                or set(last['channels']) != outputs):
            raise DirectivitySafetyError('pipeline: a Limiter must be last on every output')
    except (KeyError, TypeError, IndexError, AttributeError):
        raise DirectivityError('config: is not a configuration of this engine') from None
    lint = lint_dsp_config(config)
    if lint['violations'] or lint['warnings']:
        raise DirectivitySafetyError('config: ' + ' '.join(map(str, lint['violations'] + lint['warnings'])))
    return lint


def build_config(shelf, limiter_db):
    """A stereo CamillaDSP configuration. The device names are placeholders."""
    filters = {}
    if shelf:
        filters['hf_glare_cut'] = {'type': 'Biquad', 'parameters': {
            'type': 'Highshelf', 'freq': shelf['freq_hz'], 'q': shelf['q'], 'gain': shelf['gain_db']}}
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': limiter_db, 'soft_clip': False}}
    return {
        'title': 'Speaker directivity and toe-in, cut-only',
        'devices': {
            'samplerate': 48000, 'chunksize': 1024,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': 2, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}},
        'filters': filters,
        'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': list(filters)}]}


def _yaml_scalar(value):
    if isinstance(value, list):
        return f"[{', '.join(map(_yaml_scalar, value))}]"
    if isinstance(value, str) and value.replace('_', '').isalnum() and value[0].isalpha():
        return value
    return json.dumps(value, allow_nan=False)


def _yaml_lines(value, indent=0):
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
    """The YAML text of a configuration of ``build_config``. One that was made unsafe is refused."""
    assert_config_safe(config)
    return '\n'.join(_yaml_lines(config)) + '\n'


# ---- evaluation ----------------------------------------------------------------------------------
def _tidy(value):
    if isinstance(value, dict):
        return {key: _tidy(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_tidy(item) for item in value]
    return round(value, 6) + 0.0 if isinstance(value, float) else value


def _shelf(setup):
    """(the shelf or None, whether the cut was limited to -12 dB). An explicit gain replaces the one from the glare."""
    gain, limited = setup['highshelf_gain_db'], False
    if gain is None:
        gain = max(MIN_SHELF_GAIN_DB, -setup['hf_glare_db'])
        limited = setup['hf_glare_db'] > -MIN_SHELF_GAIN_DB
    if gain == 0:
        return None, False
    return {'type': 'Highshelf', 'freq_hz': setup['shelf_freq_hz'], 'q': setup['shelf_q'], 'gain_db': gain}, limited


def _toe_in(setup, c):
    spacing, distance = setup['speaker_spacing_m'], setup['listening_distance_m']
    current, tweeter = setup['current_toe_in_deg'], setup['tweeter_diameter_mm']
    aim = aim_angle_deg(spacing, distance)
    back_off = toe_in_back_off(setup['hf_glare_db'], setup['sidewall_distance_m'])
    recommended = aim * (1 - back_off)
    near, far = secondary_angles_deg(spacing, distance, current, setup['secondary_offset_m'])

    def levels(angle):
        return {str(freq): off_axis_level_db(freq, tweeter, angle, c) for freq in POSITION_FREQUENCIES_HZ}
    bench = abs(aim - current)
    return {'aim_angle_deg': aim, 'current_deg': current, 'back_off_fraction': back_off,
            'recommended_deg': recommended, 'adjustment_deg': recommended - current,
            'workbench': {'off_axis_deg': bench, 'tweeter_level_db': levels(bench),
                          'tweeter_level_at_recommended_db': levels(abs(aim - recommended))},
            'secondary': {'offset_m': setup['secondary_offset_m'],
                          'near_speaker_off_axis_deg': near, 'near_speaker_tweeter_level_db': levels(near),
                          'far_speaker_off_axis_deg': far, 'far_speaker_tweeter_level_db': levels(far)}}


def _advice(setup, match, toe, combs, shelf, limited):
    """(flags, recommendations)."""
    found = []
    if abs(toe['aim_angle_deg'] - toe['current_deg']) <= WELL_AIMED_DEG:
        found.append(('WELL_AIMED', 'The speakers already point at the workbench.'))
    if abs(toe['adjustment_deg']) > WELL_AIMED_DEG:
        way = 'inwards' if toe['adjustment_deg'] > 0 else 'outwards'
        found.append(('TOE_IN_ADJUSTMENT', f"Turn each speaker {abs(toe['adjustment_deg']):.1f} degrees {way}, "
                                           f"to {toe['recommended_deg']:.1f} degrees of toe-in."))
    if toe['workbench']['tweeter_level_db']['10000'] <= BEAMING_ADVISORY_DB:
        found.append(('HF_BEAMING_OFF_AXIS',
                      f"The bench is {toe['workbench']['off_axis_deg']:.1f} degrees off axis and loses "
                      f"{-toe['workbench']['tweeter_level_db']['10000']:.1f} dB at 10 kHz. Turn the speakers; "
                      'do not boost the treble.'))
    if match['verdict'] != 'matched':
        found.append(('DIRECTIVITY_MISMATCH',
                      f"Woofer and tweeter differ by {match['mismatch_db']:.1f} dB at 45 degrees at the crossover "
                      f"({match['verdict']}). A lower crossover or a waveguide narrows this; EQ does not."))
    if setup['sidewall_distance_m'] < NEAR_SIDEWALL_M:
        found.append(('NEAR_SIDEWALL_COMB',
                      f"The sidewall reflection has its first notch at {combs['sidewall']['notches_hz'][0]:.0f} Hz. Move "
                      'the speaker away from the wall or put an absorber at the reflection point; do not boost the notch.'))
    if setup['ceiling_height_m'] - setup['speaker_height_m'] < NEAR_CEILING_M:
        drop = setup['speaker_height_m'] - setup['listener_height_m']
        flat = math.hypot(setup['speaker_spacing_m'] / 2, setup['listening_distance_m'])
        tilt = math.degrees(math.atan(drop / flat))
        aim = f'Tilt the speaker {tilt:.1f} degrees down to the listener' if tilt > 0 else 'Keep the speaker level'
        found.append(('LOW_CEILING_COMB',
                      f"The ceiling reflection has its first notch at {combs['ceiling']['notches_hz'][0]:.0f} Hz. {aim}, "
                      'mount it lower or put an absorber on the ceiling; do not boost the notch.'))
    if shelf:
        found.append(('HF_SHELF_CUT', f"Cut the treble by {-shelf['gain_db']:g} dB with the Highshelf."))
    if limited:
        found.append(('HF_SHELF_CUT_LIMITED', 'The glare is more than the deepest allowed cut of 12 dB; '
                                              'treat the room or the speaker for the rest.'))
    return [flag for flag, _ in found], [text for _, text in found]


def evaluate(preset=None, **values):
    """Judge one setup and return a JSON dict. ``values`` replace those of the preset."""
    setup = _setup(preset, values)
    c = speed_of_sound_mps(setup['temperature_c'])
    woofer, tweeter = setup['woofer_diameter_mm'], setup['tweeter_diameter_mm']
    direct, sidewall, ceiling = reflection_paths_m(setup)
    combs = {'sidewall': comb_filter(direct, sidewall, c), 'ceiling': comb_filter(direct, ceiling, c)}
    match = directivity_match(setup['crossover_hz'], woofer, tweeter, c)
    toe = _toe_in(setup, c)
    shelf, limited = _shelf(setup)
    config = build_config(shelf, setup['limiter_db'])
    lint = assert_config_safe(config)
    flags, recommendations = _advice(setup, match, toe, combs, shelf, limited)
    return {
        'preset': preset, 'inputs': setup, 'speed_of_sound_mps': _tidy(c),
        'beaming': _tidy({'woofer_hz': beaming_frequency_hz(woofer, c), 'tweeter_hz': beaming_frequency_hz(tweeter, c)}),
        'directivity_match': _tidy(match), 'directivity_table': _tidy(directivity_table(woofer, tweeter, c)),
        'toe_in': _tidy(toe), 'comb_filters': _tidy(combs), 'shelf': shelf,
        'limiter': {'type': 'Limiter', 'clip_limit_dbfs': setup['limiter_db'], 'last_in_pipeline': True},
        'flags': flags, 'recommendations': recommendations,
        'lint': {'verdict': lint['verdict'], 'violations': len(lint['violations']), 'warnings': len(lint['warnings'])},
        'camilladsp_config': config}


# ---- command line --------------------------------------------------------------------------------
def _hz(values):
    return ', '.join(f'{value:.0f}' for value in values) + ' Hz'


def report_text(result):
    toe, match, beaming = result['toe_in'], result['directivity_match'], result['beaming']
    bench, side = toe['workbench'], toe['secondary']
    lines = [
        f"== {result['preset'] or 'custom setup'} ==",
        f"speed of sound   {result['speed_of_sound_mps']:.2f} m/s",
        f"beaming from     woofer {beaming['woofer_hz']:.0f} Hz, tweeter {beaming['tweeter_hz']:.0f} Hz",
        f"crossover match  {match['mismatch_db']:.1f} dB at 45 deg, {match['crossover_hz']:.0f} Hz: {match['verdict']}",
        f"toe-in           current {toe['current_deg']:.1f}, exact aim {toe['aim_angle_deg']:.1f}, "
        f"recommended {toe['recommended_deg']:.1f}, adjust {toe['adjustment_deg']:+.1f} deg"]
    for label, angle, levels in (
            ('workbench', bench['off_axis_deg'], bench['tweeter_level_db']),
            ('bay, near spk', side['near_speaker_off_axis_deg'], side['near_speaker_tweeter_level_db']),
            ('bay, far spk', side['far_speaker_off_axis_deg'], side['far_speaker_tweeter_level_db'])):
        lines.append(f"{label:<16} {angle:.1f} deg off axis, tweeter {levels['8000']:z.1f} dB at 8 kHz, "
                     f"{levels['10000']:z.1f} dB at 10 kHz")
    for name, comb in result['comb_filters'].items():
        lines += [f"{name:<16} {comb['delta_m']:.3f} m longer, {comb['delay_ms']:.2f} ms later",
                  f"  notches        {_hz(comb['notches_hz'])}", f"  peaks          {_hz(comb['peaks_hz'])}"]
    shelf, lint = result['shelf'], result['lint']
    lines += ['shelf            ' + (f"Highshelf {shelf['freq_hz']:.0f} Hz, {shelf['gain_db']:g} dB, Q {shelf['q']:g}"
                                     if shelf else 'none'),
              f"limiter          {result['limiter']['clip_limit_dbfs']:g} dBFS, last in the pipeline",
              f"dsp_linter       {lint['verdict']}, {lint['violations']} violations, {lint['warnings']} warnings",
              f"flags            {', '.join(result['flags']) or 'none'}"]
    return '\n'.join(lines + [f'- {text}' for text in result['recommendations']])


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.speaker_directivity_toe_in_engine', allow_abbrev=False,
        description='Speaker beaming, toe-in and comb filtering. Read-only. Without arguments: all safe presets.',
        epilog='Exit status: 0 evaluated, 2 refused as unsafe or invalid.')
    which = parser.add_mutually_exclusive_group()
    which.add_argument('--preset', metavar='NAME')
    which.add_argument('--list-presets', action='store_true')
    which.add_argument('--all-presets', action='store_true', help='evaluate every safe preset')
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--emit-yaml', action='store_true', help='print the CamillaDSP configuration')
    for name in DEFAULTS:
        parser.add_argument('--' + name.replace('_', '-'), type=float, metavar='X')
    for name in OVERRIDES:
        parser.add_argument('--' + name.replace('_', '-'), action='store_true', help='always refused')
    return parser


def _run(options):
    given = {name: getattr(options, name) for name in DEFAULTS if getattr(options, name) is not None}
    asked = {name: True for name in OVERRIDES if getattr(options, name)}
    if asked:
        _setup(None, asked)                 # raises
    if options.list_presets:
        rows = [{'name': name, 'safe': name in SAFE_PRESETS, 'summary': item['summary']}
                for name, item in PRESETS.items()]
        return (json.dumps({'presets': rows}, indent=2) if options.json
                else '\n'.join(f"{row['name']}\n    {row['summary']}" for row in rows))
    many = options.all_presets or not (options.preset is not None or given)
    if many and given:
        raise DirectivityError('--all-presets: takes no values of its own; use --preset')
    results = [evaluate(name) for name in SAFE_PRESETS] if many else [evaluate(options.preset, **given)]
    if options.json:
        if options.emit_yaml:
            for result in results:
                result['yaml'] = render_yaml(result['camilladsp_config'])
        return json.dumps({'results': results} if many else results[0], indent=2, allow_nan=False)
    if options.emit_yaml:
        return '\n---\n'.join(f"# {result['preset'] or 'custom setup'}: a proposal, replace the placeholder devices\n"
                              + render_yaml(result['camilladsp_config']).rstrip('\n') for result in results)
    return '\n\n'.join(map(report_text, results))


def main(argv=None):
    options = _parser().parse_args(argv)
    try:
        text = _run(options)
    except DirectivityError as error:
        label = 'REFUSED' if isinstance(error, DirectivitySafetyError) else 'INVALID'
        if options.json:
            print(json.dumps({'error': {'code': error.code, 'message': str(error)}}, indent=2))
        print(f'{label}: {error}', file=sys.stderr)
        return 2
    print(text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
