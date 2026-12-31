#!/usr/bin/env python3
"""How long does a garage ring, how many DIY panels fix it, and which cut-only DSP goes with it?

Read-only and standard library only: no network, no file writes, no audio, and nothing is applied.

  python3 examples/acoustic-panel-kit/estimate_garage_rt60.py                       # every safe sample
  python3 examples/acoustic-panel-kit/estimate_garage_rt60.py --list
  python3 examples/acoustic-panel-kit/estimate_garage_rt60.py --sample bare_concrete_two_car_garage --json
  python3 examples/acoustic-panel-kit/estimate_garage_rt60.py --length-m 6 --width-m 5.5 --height-m 2.6 \\
      --material ceiling=painted_drywall --target-rt60-s 0.5
  python3 examples/acoustic-panel-kit/estimate_garage_rt60.py --sample drywall_epoxy_workshop_bay --emit-safe-yaml

Coefficients are typical published values, rounded, and not lab data. Air absorption, furniture, cars and people are
ignored, so a full garage rings less than the estimate. Measure before and after.

Exit status: 0 for an estimate; 2 for a refused DSP request, an invalid value or a wrong option.
"""
import argparse
import json
import math
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))
from garage_audio import dsp_linter  # noqa: E402

SAMPLES = HERE / 'sample_garages.json'
SCHEMA_VERSION = 1
BANDS = (125, 250, 500, 1000, 2000, 4000)
ABSORPTION = {
    'bare_concrete': (0.01, 0.01, 0.015, 0.02, 0.02, 0.02),
    'epoxy_floor': (0.01, 0.01, 0.01, 0.01, 0.02, 0.02),
    'painted_drywall': (0.29, 0.10, 0.05, 0.04, 0.07, 0.09),
    'bare_cmu_block': (0.10, 0.05, 0.06, 0.07, 0.09, 0.08),             # dense, smooth face; open-pored: far more
    'insulated_steel_door': (0.20, 0.15, 0.10, 0.08, 0.06, 0.05),
    'uninsulated_steel_door': (0.12, 0.10, 0.07, 0.05, 0.04, 0.04),
    'timber_rafters': (0.15, 0.11, 0.10, 0.07, 0.06, 0.07),
    'insulated_timber_rafters': (0.35, 0.50, 0.55, 0.50, 0.45, 0.40),   # batts behind an open facing
    'mineral_wool_panel_2in': (0.20, 0.65, 0.95, 1.00, 0.98, 0.95),
    'mineral_wool_panel_4in': (0.55, 0.95, 1.00, 1.00, 0.98, 0.95),
    'corner_superchunk_trap_6in': (0.85, 1.00, 1.00, 0.95, 0.92, 0.90),
}
PANELS = ('mineral_wool_panel_2in', 'mineral_wool_panel_4in')
TRAP = 'corner_superchunk_trap_6in'
SURFACE_MATERIALS = tuple(name for name in ABSORPTION if name not in (*PANELS, TRAP))
PANEL_AREA_M2 = 0.6 * 1.2
TRAP_FACE_M, TRAP_HEIGHT_M, MAX_TRAPS = 0.6, 2.4, 4
WALLS = ('front_wall', 'back_wall', 'left_wall', 'right_wall')
LOCATIONS = ('floor', 'ceiling', *WALLS)

SABINE = 0.161
SPEED_OF_SOUND_MPS = 343.0
LIMITS_M = {'length': (2.0, 30.0), 'width': (2.0, 30.0), 'height': (2.0, 8.0)}
AREA_TOLERANCE = 0.02
TARGET_S, TARGET_LIMITS_S, TARGET_TOLERANCE_S = 0.45, (0.2, 1.5), 0.05
WALL_SHARE_MAX = 0.7                            # doors, shelves and tools need the rest
FLUTTER_LEVELS = ('low', 'mild', 'moderate', 'severe')
FLUTTER_REFLECTED = (0.45, 0.65, 0.80)          # the share left after one round trip, for mild, moderate, severe
FLUTTER_MIN_SPACING_M = 3.0
EAR_HEIGHT_M = 1.2

SHELF_Q_MAX = 0.7071
SHELF_FREQ_HZ = (1000.0, 16000.0)
SHELF_GAIN_MIN_DB = -12.0
LIMITER_DBFS = (-12.0, -0.1)
DEFAULT_LIMITER_DBFS = -1.0


class InputError(ValueError):
    """A value that cannot be used."""


class SafetyRefusal(InputError):
    """A DSP request that could harm speakers or ears. It is refused, never clamped."""


def number(value, field, low, high, error=InputError, unit=''):
    if type(value) not in (int, float) or not low <= value <= high:     # NaN fails every comparison
        raise error(f'{field} must be a number from {low:g} to {high:g}{unit}')
    return float(value)


# ---- rooms ---------------------------------------------------------------------------------------
def location_area(dimensions, location):
    length, width, height = (dimensions[key] for key in ('length', 'width', 'height'))
    if location in ('floor', 'ceiling'):
        return length * width
    return (width if location in ('front_wall', 'back_wall') else length) * height


def treatment_area(kind, height):
    """The face of one treatment in m2."""
    return TRAP_FACE_M * min(TRAP_HEIGHT_M, height) if kind == TRAP else PANEL_AREA_M2


def _object(value, field, required, optional=()):
    if not isinstance(value, dict) or not set(required) <= set(value) <= {*required, *optional}:
        raise InputError(f"{field} must be an object with {', '.join(required)}"
                         + (f" and optionally {', '.join(optional)}" if optional else ''))
    return value


def _list(value, field):
    if not isinstance(value, list):
        raise InputError(f'{field} must be a list')
    return value


def check_room(room):
    """Raise InputError unless the room is complete and its areas fit its dimensions."""
    _object(room, 'room', ('name', 'dimensions_m', 'surfaces', 'treatments'), ('expected', 'description', 'dsp'))
    if not isinstance(room['name'], str) or not room['name'].isidentifier():
        raise InputError('a room name has letters, digits and underscores only')
    dimensions = _object(room['dimensions_m'], 'dimensions_m', tuple(LIMITS_M))
    for key, (low, high) in LIMITS_M.items():
        number(dimensions[key], key, low, high, unit=' m')
    areas = dict.fromkeys(LOCATIONS, 0.0)
    for surface in _list(room['surfaces'], 'surfaces'):
        _object(surface, 'surface', ('location', 'material', 'area_m2'))
        if surface['location'] not in LOCATIONS:
            raise InputError(f"unknown location {surface['location']!r}; use one of {', '.join(LOCATIONS)}")
        if surface['material'] not in SURFACE_MATERIALS:
            raise InputError(f"unknown material {surface['material']!r}; use one of {', '.join(SURFACE_MATERIALS)}")
        areas[surface['location']] += number(surface['area_m2'], 'area_m2', 0.01, 1000.0, unit=' m2')
    for location, area in areas.items():
        expected = location_area(dimensions, location)
        if abs(area - expected) > AREA_TOLERANCE * expected:
            raise InputError(f'{location}: the surfaces add up to {area:.2f} m2, but the dimensions give '
                             f'{expected:.2f} m2')
    traps, covered = 0, dict.fromkeys(LOCATIONS, 0.0)
    for item in _list(room['treatments'], 'treatments'):
        _object(item, 'treatment', ('type', 'location', 'count'))
        if type(item['count']) is not int or not 1 <= item['count'] <= 500:
            raise InputError('a treatment count must be a whole number from 1 to 500')
        if item['type'] == TRAP and item['location'] == 'corners':
            traps += item['count']
        elif item['type'] in PANELS and item['location'] in LOCATIONS and item['location'] != 'floor':
            covered[item['location']] += item['count'] * PANEL_AREA_M2
        else:
            raise InputError(f"a treatment is {' or '.join(PANELS)} on a wall or the ceiling, or {TRAP} in corners")
    if traps > MAX_TRAPS:
        raise InputError(f'a room has {MAX_TRAPS} vertical corners, so at most {MAX_TRAPS} corner traps')
    for location, area in covered.items():
        if area > areas[location]:
            raise InputError(f'{location}: the panels are larger than the surface')
    return room


def _no_constant(text):
    raise InputError(f'{text} is not a number')


def load_samples(path=SAMPLES):
    """{name: room} in the order of the file."""
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'), parse_constant=_no_constant)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise InputError(f'cannot read the samples: {error}') from None
    if not isinstance(data, dict) or data.get('schema_version') != SCHEMA_VERSION:
        raise InputError(f'the samples need schema_version {SCHEMA_VERSION}')
    return {check_room(room)['name']: room for room in _list(data.get('rooms'), 'rooms')}


def custom_room(length, width, height, materials=()):
    """An empty room of bare concrete, except for ``materials``, a list of LOCATION=MATERIAL."""
    chosen = dict.fromkeys(LOCATIONS, 'bare_concrete')
    for text in materials:
        location, _, material = text.partition('=')
        targets = WALLS if location == 'walls' else (location,)
        if not set(targets) <= set(LOCATIONS) or material not in SURFACE_MATERIALS:
            raise InputError(f"--material {text!r}: use LOCATION=MATERIAL with a location of walls, "
                             f"{', '.join(LOCATIONS)} and a material of {', '.join(SURFACE_MATERIALS)}")
        chosen.update(dict.fromkeys(targets, material))
    dimensions = {'length': length, 'width': width, 'height': height}
    for key, value in dimensions.items():
        number(value, key, *LIMITS_M[key], unit=' m')
    return check_room({
        'name': 'custom', 'dimensions_m': dimensions, 'treatments': [],
        'surfaces': [{'location': location, 'material': material, 'area_m2': location_area(dimensions, location)}
                     for location, material in chosen.items()]})


# ---- acoustics -----------------------------------------------------------------------------------
def geometry(room):
    """(volume in m3, inner surface in m2)"""
    dimensions = room['dimensions_m']
    return (math.prod(dimensions.values()),
            math.fsum(location_area(dimensions, location) for location in LOCATIONS))


def mean_alpha(room, location=None):
    """Area-weighted coefficients per band of one location, or of all walls together."""
    chosen = [item for item in room['surfaces'] if item['location'] in ((location,) if location else WALLS)]
    area = math.fsum(item['area_m2'] for item in chosen)
    return [math.fsum(item['area_m2'] * ABSORPTION[item['material']][band] for item in chosen) / area
            for band in range(len(BANDS))]


def net_absorption(room, item):
    """What one treatment entry adds per band: its face, minus the equal area of the surface behind it."""
    behind = mean_alpha(room, None if item['location'] == 'corners' else item['location'])
    area = item['count'] * treatment_area(item['type'], room['dimensions_m']['height'])
    return [area * (new - old) for new, old in zip(ABSORPTION[item['type']], behind)]


def equivalent_absorption(room, extra=()):
    """A(f) in m2 (metric Sabins) of the surfaces and treatments, plus ``extra`` treatment entries."""
    added = [net_absorption(room, item) for item in (*room['treatments'], *extra)]
    return [math.fsum([*(item['area_m2'] * ABSORPTION[item['material']][band] for item in room['surfaces']),
                       *(row[band] for row in added)]) for band in range(len(BANDS))]


def sabine_rt60(volume, absorption):
    if not absorption > 0:
        raise InputError('the absorption must be above zero')
    return SABINE * volume / absorption


def eyring_rt60(volume, surface, absorption):
    """0 for a mean coefficient of 1 or more: nothing comes back from the walls."""
    if not absorption > 0:
        raise InputError('the absorption must be above zero')
    mean = absorption / surface
    return 0.0 if mean >= 1 else SABINE * volume / (-surface * math.log1p(-mean))


def midband(values):
    """The mean of the 500 Hz and 1000 Hz bands."""
    return (values[BANDS.index(500)] + values[BANDS.index(1000)]) / 2


def midband_sabine(room, extra=()):
    volume = geometry(room)[0]
    return midband([sabine_rt60(volume, value) for value in equivalent_absorption(room, extra)])


def schroeder_hz(rt60_500, volume):
    return 2000 * math.sqrt(rt60_500 / volume)


def flutter_severity(reflected, spacing):
    """A level from the share left after one round trip; one level lower for facing surfaces closer than 3 m."""
    level = sum(reflected >= limit for limit in FLUTTER_REFLECTED)
    return FLUTTER_LEVELS[max(0, level - (spacing < FLUTTER_MIN_SPACING_M))]


def flutter_echo(room):
    """Every pair of facing surfaces, with the mean coefficient of 500 to 4000 Hz, panels included."""
    dimensions, pairs = room['dimensions_m'], []
    for one, two, axis in (('front_wall', 'back_wall', 'length'), ('left_wall', 'right_wall', 'width'),
                           ('floor', 'ceiling', 'height')):
        reflected = 1.0
        for location in (one, two):
            alpha = mean_alpha(room, location)
            for item in room['treatments']:
                if item['location'] == location:
                    alpha = [old + new / location_area(dimensions, location)
                             for old, new in zip(alpha, net_absorption(room, item))]
            reflected *= 1 - math.fsum(alpha[2:]) / len(alpha[2:])
        spacing = dimensions[axis]
        pairs.append({'pair': f'{one}/{two}', 'spacing_m': spacing, 'reflected_share': round(reflected, 3),
                      'repeat_ms': round(2000 * spacing / SPEED_OF_SOUND_MPS, 1),
                      'severity': flutter_severity(reflected, spacing)})
    return {'severity': max((pair['severity'] for pair in pairs), key=FLUTTER_LEVELS.index), 'pairs': pairs}


def first_reflections(room):
    """Mirror points for an assumed setup: speakers 0.6 m from the front wall at 1/4 and 3/4 of the width, the
    listener on the centre line 0.38 of the length further back, everything 1.2 m above the floor."""
    length, width, height = (room['dimensions_m'][key] for key in ('length', 'width', 'height'))
    along, speaker, listener, above = 0.38 * length, width / 4, width / 2, height - EAR_HEIGHT_M
    direct = math.hypot(along, listener - speaker)

    def delay(path):
        return round(1000 * (path - direct) / SPEED_OF_SOUND_MPS, 2)
    return {'side_wall_from_front_m': round(0.6 + along * speaker / (speaker + listener), 2),
            'side_wall_delay_ms': delay(math.hypot(along, speaker + listener)),
            'ceiling_from_front_m': round(0.6 + along / 2, 2),
            'ceiling_delay_ms': delay(math.hypot(direct, 2 * above))}


def size_treatment(room, target=TARGET_S):
    """The fewest 4-inch panels after free corners get a trap. A room inside the window needs nothing more."""
    number(target, 'target RT60', *TARGET_LIMITS_S, unit=' s')
    dimensions = room['dimensions_m']
    placed = room['treatments']
    traps = panels = 0

    def reached():
        extra = [{'type': kind, 'location': where, 'count': count} for kind, where, count in
                 ((TRAP, 'corners', traps), (PANELS[1], 'walls', panels)) if count]
        # A new panel goes on any wall, so it covers the average wall, exactly like a trap does.
        return midband_sabine(room, [{**item, 'location': 'corners'} for item in extra])

    before = result = reached()
    walls = math.fsum(location_area(dimensions, location) for location in WALLS)
    used = math.fsum(item['count'] * PANEL_AREA_M2 for item in placed if item['location'] in WALLS)
    free_corners = MAX_TRAPS - sum(item['count'] for item in placed if item['type'] == TRAP)
    room_for = max(0, math.floor((WALL_SHARE_MAX * walls - used) / PANEL_AREA_M2))
    if before > target + TARGET_TOLERANCE_S:
        while result > target and traps < free_corners:
            traps += 1
            result = reached()
        while result > target and panels < room_for:
            panels += 1
            result = reached()
    return {'target_rt60_s': target, 'window_s': [round(target - TARGET_TOLERANCE_S, 3),
                                                  round(target + TARGET_TOLERANCE_S, 3)],
            'midband_before_s': round(before, 3), 'midband_after_s': round(result, 3),
            'add_panels_4in': panels, 'add_corner_traps': traps,
            'add_panel_area_m2': round(panels * PANEL_AREA_M2, 2),
            'wall_share_panels': round((used + panels * PANEL_AREA_M2) / walls, 3),
            'reachable': result <= target + TARGET_TOLERANCE_S}


# ---- DSP -----------------------------------------------------------------------------------------
def suggested_shelf_db(midband_s):
    """0 dB up to 0.6 s, then from -1.0 dB down to -4.0 dB, in steps of 0.5 dB. A starting point for the ear."""
    return 0.0 if midband_s <= 0.6 else -min(4.0, round(2 * (1 + 2 * (midband_s - 0.6))) / 2)


def check_dsp(request, midband_s=0.0):
    """The complete DSP values. What is unsafe raises SafetyRefusal; nothing is ever clamped."""
    _object(request, 'dsp', (), ('highshelf', 'limiter_dbfs'))
    shelf = {'freq_hz': 4000.0, 'q': 0.7, 'gain_db': suggested_shelf_db(midband_s),
             **_object(request.get('highshelf', {}), 'highshelf', (), ('freq_hz', 'q', 'gain_db'))}
    gain = shelf['gain_db']
    if type(gain) in (int, float) and gain > 0:
        raise SafetyRefusal(f'positive EQ gain of {gain:+.1f} dB. EQ here only cuts, 0 dB at most: a boost cannot '
                            'undo absorption, and it costs headroom and heats the tweeters')
    limiter = request.get('limiter_dbfs', DEFAULT_LIMITER_DBFS)
    return {'freq_hz': number(shelf['freq_hz'], 'the shelf frequency', *SHELF_FREQ_HZ, SafetyRefusal, ' Hz'),
            'q': number(shelf['q'], 'the shelf Q', 0.1, SHELF_Q_MAX, SafetyRefusal),
            'gain_db': number(gain, 'the shelf gain', SHELF_GAIN_MIN_DB, 0.0, SafetyRefusal, ' dB') + 0.0,
            'limiter_dbfs': number(limiter, 'the limiter clip limit', *LIMITER_DBFS, SafetyRefusal,
                                   ' dBFS; the limiter cannot be bypassed')}


def build_config(dsp):
    """A stereo CamillaDSP configuration with placeholder devices."""
    device = {'type': 'Alsa', 'channels': 2, 'device': 'hw:AudioInterface,0', 'format': 'S32_LE'}
    return {
        'devices': {'samplerate': 48000, 'chunksize': 1024, 'capture': dict(device), 'playback': dict(device)},
        'filters': {
            'garage_brightness_shelf': {'type': 'Biquad', 'parameters': {
                'type': 'Highshelf', 'freq': dsp['freq_hz'], 'q': dsp['q'], 'gain': dsp['gain_db']}},
            'output_limiter': {'type': 'Limiter', 'parameters': {
                'clip_limit': dsp['limiter_dbfs'], 'soft_clip': True}}},
        'pipeline': [{'type': 'Filter', 'channels': [channel],
                      'names': ['garage_brightness_shelf', 'output_limiter']} for channel in (0, 1)]}


def lint(config):
    """The linter's report. Anything but a clean pass is refused."""
    report = dsp_linter.lint_dsp_config(config, speaker_mode='stereo')
    if report['verdict'] != 'pass' or report['violations'] or report['warnings']:
        raise SafetyRefusal('the DSP linter found: ' + ' '.join(report['violations'] + report['warnings']))
    return report


def _scalar(value):
    if isinstance(value, list):
        return '[' + ', '.join(map(_scalar, value)) + ']'
    return json.dumps(value) if isinstance(value, str) and not value.replace('_', '').isalnum() else (
        value if isinstance(value, str) else json.dumps(value))


def _yaml(value, indent=0):
    """Block YAML for the dictionaries, lists and plain values of build_config."""
    for key, item in value.items():
        if isinstance(item, dict):
            yield f"{' ' * indent}{key}:"
            yield from _yaml(item, indent + 2)
        elif isinstance(item, list) and item and isinstance(item[0], dict):
            yield f"{' ' * indent}{key}:"
            for entry in item:
                first, *rest = _yaml(entry, indent + 4)
                yield f"{' ' * (indent + 2)}- {first.lstrip()}"
                yield from rest
        else:
            yield f"{' ' * indent}{key}: {_scalar(item)}"


def render_yaml(name, config):
    return '\n'.join((
        f'# CamillaDSP starter for: {name}',
        '# PLACEHOLDERS: replace the device names, formats and channel counts in a copy outside the repository.',
        '# Cut-only: the shelf stays at 0 dB or below. The limiter stays last on every output, -12.0 to -0.1 dBFS.',
        '# Nothing was measured or applied. Lint again after every edit, and start with the amplifiers turned down.',
        '---', *_yaml(config), ''))


# ---- report --------------------------------------------------------------------------------------
PLACEMENT = (
    'Side walls: seated at the listening spot, have a helper slide a mirror along the wall at tweeter height. Where you '
    'see a tweeter, centre a panel. Repeat for each speaker and wall.',
    'Ceiling: do the same with the mirror flat overhead, clear of the door, its tracks and the opener.',
    'Then treat one of each pair of bare facing walls, and put the traps in free vertical corners.')
FIRE_SAFETY = (
    'Use mineral wool rated non-combustible (ASTM E136 or Euroclass A1). Never use bare acoustic foam in a shop.',
    'Wrap it in fabric with a fire test report (ASTM E84 Class A or NFPA 701), and close the back.',
    'Keep panels out of the spark path of grinders and welders, and away from heaters, flues and electrical panels. '
    'Vacuum the dust off.')


def analyze(room, target=TARGET_S, dsp_override=None):
    """The complete report, with plain JSON types only."""
    check_room(room)
    request = room.get('dsp', {})
    check_dsp(request)              # an unsafe room is refused even if an option would replace the value
    volume, surface = geometry(room)
    absorption = equivalent_absorption(room)
    sabine = [sabine_rt60(volume, value) for value in absorption]
    eyring = [eyring_rt60(volume, surface, value) for value in absorption]
    override = dsp_override or {}
    merged = {**request, **override,
              'highshelf': {**request.get('highshelf', {}), **override.get('highshelf', {})}}
    dsp = check_dsp(merged, midband(sabine))
    config = build_config(dsp)
    report = lint(config)

    def bands(values, digits):
        return {str(band): round(value, digits) for band, value in zip(BANDS, values)}
    return {
        'schema_version': SCHEMA_VERSION, 'ok': True, 'applied': False, 'name': room['name'],
        'description': room.get('description', 'Custom room, empty.'), 'dimensions_m': room['dimensions_m'],
        'volume_m3': round(volume, 2), 'surface_m2': round(surface, 2),
        'absorption_m2': bands(absorption, 2),
        'sabine_rt60_s': bands(sabine, 3), 'eyring_rt60_s': bands(eyring, 3),
        'midband_sabine_s': round(midband(sabine), 3), 'midband_eyring_s': round(midband(eyring), 3),
        'schroeder_hz': round(schroeder_hz(sabine[BANDS.index(500)], volume), 1),
        'flutter_echo': flutter_echo(room), 'first_reflections': first_reflections(room),
        'treatment': size_treatment(room, target),
        'placement_notes': list(PLACEMENT), 'fire_safety_notes': list(FIRE_SAFETY),
        'dsp': dsp, 'camilladsp_config': config,
        'lint': {key: report[key] for key in ('verdict', 'violations', 'warnings')}}


def as_text(report):
    size, flutter, mirror = report['treatment'], report['flutter_echo'], report['first_reflections']
    worst = next(pair for pair in flutter['pairs'] if pair['severity'] == flutter['severity'])
    row = '  {:<14}' + '{:>8}' * len(BANDS)
    lines = [
        '{}: {length:g} x {width:g} x {height:g} m, '.format(report['name'], **report['dimensions_m'])
        + f"{report['volume_m3']:.1f} m3, {report['surface_m2']:.1f} m2",
        row.format('Hz', *BANDS),
        row.format('Absorption m2', *(f'{value:.1f}' for value in report['absorption_m2'].values())),
        row.format('Sabine s', *(f'{value:.2f}' for value in report['sabine_rt60_s'].values())),
        row.format('Eyring s', *(f'{value:.2f}' for value in report['eyring_rt60_s'].values())),
        f"  Midband RT60   {report['midband_sabine_s']:.2f} s Sabine, {report['midband_eyring_s']:.2f} s Eyring",
        f"  Schroeder      {report['schroeder_hz']:.0f} Hz",
        f"  Flutter echo   {flutter['severity']} ({worst['pair']}, {worst['spacing_m']:g} m apart, "
        f"repeats every {worst['repeat_ms']:g} ms)",
        f"  Mirror points  side walls {mirror['side_wall_from_front_m']:g} m from the front wall "
        f"(+{mirror['side_wall_delay_ms']:g} ms), ceiling {mirror['ceiling_from_front_m']:g} m "
        f"(+{mirror['ceiling_delay_ms']:g} ms)"]
    if not size['add_panels_4in'] and not size['add_corner_traps']:
        lines.append(f"  Treatment      none to add for a target of {size['target_rt60_s']:g} s")
    else:
        lines.append(f"  Treatment      add {size['add_panels_4in']} panels (0.6 x 1.2 m, 4 in) and "
                     f"{size['add_corner_traps']} corner traps: {size['midband_after_s']:.2f} s, "
                     f"target {size['target_rt60_s']:g} s, panels on {size['wall_share_panels']:.0%} of the walls")
    if not size['reachable']:
        lines.append(f'  NOT REACHED    {WALL_SHARE_MAX:.0%} of the walls is the limit here; '
                     'treat the ceiling too, or accept a longer target')
    dsp, checked = report['dsp'], report['lint']
    lines.append(f"  Cut-only DSP   high shelf {dsp['gain_db']:.1f} dB at {dsp['freq_hz']:g} Hz, limiter "
                 f"{dsp['limiter_dbfs']:.1f} dBFS; linter: {len(checked['violations'])} violations, "
                 f"{len(checked['warnings'])} warnings")
    return '\n'.join(lines)


def parser():
    result = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                     allow_abbrev=False)
    what = result.add_mutually_exclusive_group()
    what.add_argument('--sample', metavar='NAME', help='one room of sample_garages.json')
    what.add_argument('--all', action='store_true', help='every safe sample (the default)')
    what.add_argument('--list', action='store_true', help='list the samples and stop')
    for key in LIMITS_M:
        result.add_argument(f'--{key}-m', type=float, metavar='M', help=f'{key} of your own room; needs all three')
    result.add_argument('--material', action='append', default=[], metavar='LOCATION=MATERIAL',
                        help='own room only, can be repeated; everything else is bare concrete')
    result.add_argument('--target-rt60-s', type=float, default=TARGET_S, metavar='S',
                        help='midband target (default: %(default)s)')
    result.add_argument('--highshelf-gain-db', type=float, metavar='DB', help='-12 to 0; replaces the suggestion')
    result.add_argument('--limiter-dbfs', type=float, metavar='DBFS', help='-12.0 to -0.1 (default: -1.0)')
    form = result.add_mutually_exclusive_group()
    form.add_argument('--json', action='store_true', help='print JSON')
    form.add_argument('--emit-safe-yaml', action='store_true',
                      help='print a CamillaDSP starter; one YAML document per room')
    result.add_argument('--allow-positive-eq', action='store_true', help='always refused')
    result.add_argument('--bypass-limiter', action='store_true', help='always refused')
    return result


def execute(args):
    if args.allow_positive_eq:
        raise SafetyRefusal('--allow-positive-eq: this kit never boosts, 0 dB is the highest gain')
    if args.bypass_limiter:
        raise SafetyRefusal('--bypass-limiter: the limiter stays last on every output')
    number(args.target_rt60_s, '--target-rt60-s', *TARGET_LIMITS_S, unit=' s')
    override = {}
    if args.highshelf_gain_db is not None:
        override['highshelf'] = {'gain_db': args.highshelf_gain_db}
    if args.limiter_dbfs is not None:
        override['limiter_dbfs'] = args.limiter_dbfs
    check_dsp(override)
    size = [getattr(args, f'{key}_m') for key in LIMITS_M]
    custom = any(value is not None for value in size)
    if custom and (args.sample is not None or args.all or args.list):
        raise InputError('use either a sample or your own dimensions')
    if custom and None in size:
        raise InputError('your own room needs --length-m, --width-m and --height-m')
    if args.material and not custom:
        raise InputError('--material needs your own dimensions')
    if custom:
        rooms = [custom_room(*size, args.material)]
    else:
        samples = load_samples()
        if args.list:
            if args.json:
                return json.dumps([{key: room.get(key) for key in ('name', 'expected', 'description')}
                                   for room in samples.values()], indent=2)
            return '\n'.join(f"{room['name']:<34}{room['expected']:<8}{room['description']}"
                             for room in samples.values())
        if args.sample is not None and args.sample not in samples:
            raise InputError(f"unknown sample {args.sample!r}; use one of {', '.join(samples)}")
        rooms = ([samples[args.sample]] if args.sample is not None
                 else [room for room in samples.values() if room['expected'] == 'safe'])
    reports = [analyze(room, args.target_rt60_s, override) for room in rooms]
    if args.json:
        single = custom or args.sample is not None
        return json.dumps(reports[0] if single else {'schema_version': SCHEMA_VERSION, 'ok': True, 'rooms': reports},
                          indent=2, allow_nan=False)
    if args.emit_safe_yaml:
        return '\n'.join(render_yaml(item['name'], item['camilladsp_config']) for item in reports).rstrip('\n')
    return '\n\n'.join([*map(as_text, reports),
                        'Planning estimates for empty rooms, not measurements. Nothing was played or changed.'])


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        output = execute(args)
    except InputError as error:
        refused = isinstance(error, SafetyRefusal)
        print(f"{'REFUSED' if refused else 'error'}: {error}", file=sys.stderr)
        if args.json:
            print(json.dumps({'schema_version': SCHEMA_VERSION, 'ok': False, 'refused': refused, 'error': str(error)}))
        return 2
    print(output)
    return 0


if __name__ == '__main__':
    sys.exit(main())
