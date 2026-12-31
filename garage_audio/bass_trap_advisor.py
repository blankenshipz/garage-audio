"""Garage bass trap and low-frequency absorber designer and audit advisor (stdlib only).

``design_corner_bass_trap`` works out a porous trap in a 90 degree corner: a ``superchunk`` or a ``straddling_panel``.
``design_tuned_bass_trap`` works out a resonant trap: a ``membrane`` or a ``helmholtz_slat`` absorber.
``audit_bass_trap_plan`` checks a result of these two against its inputs and never raises.

Each design function takes one dict. ``None`` stands for a value that is not given, and an unknown field is refused.
The speed of sound c is ``speed_of_sound_m_s`` (343), or 331.3 * sqrt(1 + T / 273.15) for ``temperature_c``.

Corner geometry, with the face width w (from wall to wall across the corner):

* Leg along each wall = w / sqrt(2). Measured along a wall, the triangle behind the face is at most one leg deep (in the
  corner) and half a leg, w / (2 * sqrt(2)), on average. Square to the face, its deepest point is w / 2.
* A superchunk fills this triangle with porous material. A straddling panel leaves it as air and adds its own thickness
  t in front. ``air_gap_m`` (g) moves either one away from the corner, square to the face.
* A wave that meets the face squarely is reflected by both walls, and its way from the face to the walls and back out
  is w, wherever it enters. So the trap acts like a flat layer on a wall of ``layer_depth_m`` = w / 2 + g + t (t = 0 for
  a superchunk). ``effective_depth_m`` is this whole way in and out: 2 * layer_depth_m = w + 2 * g + 2 * t.

Low-frequency limit and absorption of a corner trap:

* ``quarter_wave_hz`` = c / (4 * layer_depth_m): the layer is a quarter wavelength deep and absorbs best from here on.
* ``uncorrected_cutoff_hz`` = c / (4 * effective_depth_m): the layer is 1/8 of a wavelength deep, where a well matched
  porous layer still absorbs about 0.8. This is the lower end of useful absorption, not a sharp edge.
* Normalized flow resistance R = sigma * d / 413, with the flow resistivity sigma (Pa*s/m2), the average depth d of the
  material alone (half a leg, or t; air has no resistance) and 413 Pa*s/m for the impedance rho0 * c of air. About 1 to
  4 is best. Above 6 is a warning, and above 8 the material is too dense for its depth: it reflects bass from its front
  surface instead of absorbing it. ``cutoff_hz`` is then the uncorrected one * sqrt(R / 8), at most doubled.
* Absorption at f, with u = f / cutoff_hz: 1.2 * M * u^2 / (u^2 + 0.5). The match M is 4 * R / (1 + R)^2 for R < 1, then
  1 up to R = 4, then 4 * (R / 4) / (1 + R / 4)^2. The factor 1.2 is for the exposed edges, which let measured
  coefficients exceed 1. This is an estimate, not a measurement.

Tuned traps, with the cavity depth d:

* Membrane: f0 = 60 / sqrt(m * d) for the surface density m in kg/m2. The 60 is for air at room temperature, so the
  speed of sound does not change it. The stiffness of the panel is left out; it raises the real f0.
* Slats: f0 = c / (2 * pi) * sqrt(p / (d * (t + delta))), with the open area p = slot / (slot + slat).
  delta = -(2 * slot / pi) * ln(sin(pi * p / 2)) is the end correction of both sides of the slot together; each side has
  half of it. It is that of a regular row of slots with free air on both sides.
* Q is assumed, not computed: 4 (membrane) or 3 (slats) with porous fill, 12 or 15 without. The -3 dB bandwidth is
  f0 / Q, between f0 * (sqrt(1 + 1 / (4 * Q^2)) -+ 1 / (2 * Q)).
* Weight = that of the front alone, without frame, back, fill and fasteners.

Read-only: nothing here reads a sensor, plays sound, writes a file, uses the network or applies a setting. The values
are taken as stated; the figures are for planning and do not replace a measurement in the room, a fire test certificate
or the local fire code.
"""
import json
import math

SCHEMA_VERSION = 1
SEVERITIES = ('ok', 'warn', 'action_required')
VERDICTS = {'ok': 'suitable', 'warn': 'improve', 'action_required': 'do_not_use_as_is'}
GEOMETRIES, TRAP_TYPES = ('superchunk', 'straddling_panel'), ('membrane', 'helmholtz_slat')

# Typical gas flow resistivity in Pa*s/m2. Products and batches differ; a data sheet is better.
MATERIAL_FLOW_RESISTIVITY = {
    'mineral_wool': 15_000.0, 'rockwool_rockboard_60': 25_000.0, 'oc703': 25_000.0, 'oc705': 50_000.0,
    'light_fiberglass': 8_000.0, 'fiberglass_r19': 5_000.0, 'polyester_fiber': 5_000.0, 'open_cell_foam': 10_000.0,
    'melamine_foam': 10_000.0}
FOAMS = ('open_cell_foam', 'melamine_foam')
COMBUSTIBLE_FIBERS = ('polyester_fiber',)
MINERAL_FIBERS = ('mineral_wool', 'rockwool_rockboard_60', 'oc703', 'oc705', 'light_fiberglass', 'fiberglass_r19')
FACINGS = ('none', 'fabric_class_a', 'fabric_untreated', 'plastic_film', 'kraft_paper', 'wood_slats')
COMBUSTIBLE_FACINGS = ('fabric_untreated', 'plastic_film', 'kraft_paper', 'wood_slats')
ENCAPSULATIONS = ('none', 'breathable_fabric', 'thin_membrane')
FRAMES = ('none', 'untreated_wood', 'treated_wood', 'metal', 'plastic')
MOUNTINGS = ('studs', 'drywall_anchors', 'adhesive', 'freestanding')
CAVITY_FILLS = ('none', *MATERIAL_FLOW_RESISTIVITY)
KEY_BANDS_HZ = (63, 80, 100, 125, 160, 200, 250)
VERTICAL_CORNERS, TRI_CORNERS = 4, 8        # of a rectangular room

# Limits of the input values.
SOUND_M_S, TEMPERATURE_C = (300.0, 380.0), (-20.0, 60.0)
FACE_M, LEG_M, THICKNESS_M, GAP_M = (0.1, 2.2), (0.1, 1.5), (0.01, 0.5), (0.0, 0.5)
RESISTIVITY, ROOM_HEIGHT_M, TREATED_M = (500.0, 200_000.0), (1.5, 10.0), (0.1, 10.0)
MODE_HZ, MAX_MODES, CLEARANCE_MM = (15.0, 400.0), 32, (0.0, 3000.0)
SURFACE_KG_M2, CAVITY_M, PANEL_M = (0.2, 60.0), (0.01, 1.0), (0.1, 4.0)
SLAT_M, SLOT_M, SLAT_WIDTH_M = (0.002, 0.1), (0.0005, 0.1), (0.01, 0.5)
DENSITY_KG_M3, LOAD_KG = (100.0, 3000.0), (0.5, 100.0)

# Defaults.
DEFAULT_SOUND_M_S, DEFAULT_PANEL_WIDTH_M, DEFAULT_PANEL_HEIGHT_M = 343.0, 0.6, 1.2
DEFAULT_SLAT_DENSITY, DEFAULT_WALL_KG = 500.0, 10.0

# Physics.
SOUND_0C_M_S, KELVIN, AIR_IMPEDANCE, MEMBRANE_CONSTANT = 331.3, 273.15, 413.0, 60.0

# Judgements.
FLOW_LOW, FLOW_BEST_HIGH, FLOW_HIGH, FLOW_TOO_HIGH = 1.0, 4.0, 6.0, 8.0
MAX_CUTOFF_CORRECTION, EDGE_FACTOR, HALF_POINT = 2.0, 1.2, 0.5
MIN_COVERAGE, MIN_CLEARANCE_MM = 0.25, 12.0
Q_FILLED, Q_EMPTY = {'membrane': 4.0, 'helmholtz_slat': 3.0}, {'membrane': 12.0, 'helmholtz_slat': 15.0}
OPEN_AREA, TYPICAL_TARGET_HZ, MAX_SPAN_RATIO = (0.005, 0.30), (35.0, 160.0), 50.0
MAX_CAVITY_PHASE = 1.0                      # 2 * pi * f0 * d / c; above it the cavity is no simple spring

RELATIVE_TOLERANCE = 1e-9                   # for a number that went through JSON
MAX_DEPTH, MAX_INPUT_NODES, MAX_NODES, MAX_TEXT, MAX_KEY = 12, 1000, 4000, 8192, 64
MAX_INT_BITS, MAX_BYTES = 64, 1024 * 1024
MAX_LISTED = 5                              # per check

AUDIT_CHECKS = ('structure', 'read_only', 'figures', 'verdict')
SAFETY_NOTE = ('Read-only: nothing was changed and no sound was played. This judges stated values only. Keep traps '
               'away from sparks, heaters and hot lamps, wear a respirator and gloves when cutting mineral wool or '
               'fiberglass, and fasten heavy traps to the framing.')


class BassTrapAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a BassTrapAdvisorError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _walk(root, name, max_nodes):
    """[(path, key, value)] of everything inside. Refuses what is too large, too deep, endless or not plain JSON."""
    found, stack = [], [(name, None, root, 1)]
    while stack:
        path, key, value, depth = stack.pop()
        found.append((path, key, value))
        if type(value) in (dict, list, tuple):
            if depth > MAX_DEPTH:
                raise BassTrapAdvisorError(f'{name}: is nested deeper than {MAX_DEPTH} levels', 'too_large')
            if len(found) + len(stack) + len(value) > max_nodes:
                raise BassTrapAdvisorError(f'{name}: has more than {max_nodes} values', 'too_large')
            if type(value) is dict:
                for field, item in value.items():
                    if type(field) is not str or len(field) > MAX_KEY or not field.isprintable():
                        raise BassTrapAdvisorError(f'{name}: has a field name that is no short text')
                    stack.append((f'{path}.{field}', field, item, depth + 1))
            else:
                stack.extend((f'{path}[{index}]', key, item, depth + 1) for index, item in enumerate(value))
        elif type(value) is str:
            if len(value) > MAX_TEXT:
                raise BassTrapAdvisorError(f'{name}: has a text of more than {MAX_TEXT} characters', 'too_large')
        elif type(value) is float:
            if not math.isfinite(value):
                raise BassTrapAdvisorError(f'{path}: is a NaN or an infinity')
        elif type(value) is int:
            if value.bit_length() > MAX_INT_BITS:
                raise BassTrapAdvisorError(f'{path}: is a number of more than {MAX_INT_BITS} bits', 'too_large')
        elif value is not None and type(value) is not bool:
            raise BassTrapAdvisorError(f'{path}: is not plain JSON')
    if len(json.dumps(root)) > MAX_BYTES:   # the walk has bounded the work; the output is ASCII
        raise BassTrapAdvisorError(f'{name}: is larger than {MAX_BYTES} bytes', 'too_large')
    return found


def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise BassTrapAdvisorError(f'{field}: must be a number from {limits[0]:.10g} to {limits[1]:.10g}{unit}')
    return float(value) + 0.0  # no -0.0


def _count(value, field, limits):
    if type(value) is not int or not limits[0] <= value <= limits[1]:
        raise BassTrapAdvisorError(f'{field}: must be a whole number from {limits[0]} to {limits[1]}')
    return value


def _boolean(value, field):
    if type(value) is not bool:
        raise BassTrapAdvisorError(f'{field}: must be true or false')
    return value


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise BassTrapAdvisorError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _object(value, field, allowed):
    """The given values of a dict. None stands for a value that is not known; an unknown name is refused."""
    if not isinstance(value, dict):
        raise BassTrapAdvisorError(f'{field}: must be an object')
    for key in value:
        if key not in allowed:
            raise BassTrapAdvisorError(f"{field}.{key[:40]}: unknown field; allowed: {', '.join(allowed)}",
                                       'unknown_field')
    return {key: item for key, item in value.items() if item is not None}


def _required(given, name, field):
    if name not in given:
        raise BassTrapAdvisorError(f'{field}.{name}: is required', 'missing_field')
    return given[name]


def _optional_number(given, name, limits, unit='', field='payload', default=None):
    return _number(given[name], f'{field}.{name}', limits, unit) if name in given else default


def _tidy(value, digits=6):
    return round(value, digits) + 0.0  # no -0.0


class _Findings:
    """The checks of one report."""

    def __init__(self):
        self.checks, self.violations, self.warnings, self.recommendations = [], [], [], []

    def add(self, name, found, message):
        """One check. ``found`` lists its troubles as (status, message, recommendation); ``message`` is for none."""
        status = 'fail' if any(item[0] == 'fail' for item in found) else 'warn' if found else 'pass'
        self.checks.append({'name': name, 'status': status,
                            'message': ' '.join(item[1] for item in found) or message})
        for level, text, advice in found:
            (self.violations if level == 'fail' else self.warnings).append(text)
            self.advise(advice)

    def judge(self, name, level, message, advice=None):
        """One check with one message, whatever its status is."""
        self.add(name, [] if level == 'pass' else [(level, message, advice)], message)

    def advise(self, advice):
        if advice and advice not in self.recommendations:
            self.recommendations.append(advice)

    def skip(self, name, message):
        self.checks.append({'name': name, 'status': 'skipped', 'message': message})

    def status(self):
        return 'fail' if self.violations else 'warn' if self.warnings else 'pass'


def _report(kind, findings, **parts):
    status = findings.status()
    return {'schema_version': SCHEMA_VERSION, 'kind': kind, 'applied': False, 'live_sound_changed': False,
            'ok': status != 'fail', 'status': status, **parts, 'checks': findings.checks,
            'recommendations': findings.recommendations, 'warnings': findings.warnings,
            'violations': findings.violations, 'safety_note': SAFETY_NOTE}


def _judged_report(kind, findings, **parts):
    severity = SEVERITIES[('pass', 'warn', 'fail').index(findings.status())]
    return _report(kind, findings, severity=severity, verdict=VERDICTS[severity], **parts)


# ---- common parts --------------------------------------------------------------------------------
_COMMON_FIELDS = ('speed_of_sound_m_s', 'temperature_c', 'facing', 'fire_rating_class_a', 'near_sparks_or_heaters',
                  'encapsulation', 'frame_material', 'slab_clearance_mm', 'moisture_barrier', 'slab_damp')


def _required_number(given, name, limits, unit):
    return _number(_required(given, name, 'payload'), f'payload.{name}', limits, unit)


def _optional_choice(given, name, allowed):
    return _choice(given[name], f'payload.{name}', allowed) if name in given else None


def _optional_boolean(given, name):
    return _boolean(given[name], f'payload.{name}') if name in given else None


def _exclusive(given, first, second):
    if first in given and second in given:
        raise BassTrapAdvisorError(f'payload: only one of {first} and {second} may be given', 'conflicting_fields')


def _variant(payload, name, allowed):
    """The checked discriminator of a payload, which decides about the other fields."""
    _walk(payload, 'payload', MAX_INPUT_NODES)
    if type(payload) is not dict:
        raise BassTrapAdvisorError('payload: must be an object')
    if payload.get(name) is None:
        raise BassTrapAdvisorError(f'payload.{name}: is required', 'missing_field')
    return _choice(payload[name], f'payload.{name}', allowed)


def _common_inputs(given):
    """The validated fields that all traps have; what is not given is None."""
    _exclusive(given, 'speed_of_sound_m_s', 'temperature_c')
    return {'speed_of_sound_m_s': _optional_number(given, 'speed_of_sound_m_s', SOUND_M_S, ' m/s', default=None
                                                   if 'temperature_c' in given else DEFAULT_SOUND_M_S),
            'temperature_c': _optional_number(given, 'temperature_c', TEMPERATURE_C, ' C'),
            'facing': _optional_choice(given, 'facing', FACINGS),
            'fire_rating_class_a': _optional_boolean(given, 'fire_rating_class_a'),
            'near_sparks_or_heaters': _optional_boolean(given, 'near_sparks_or_heaters'),
            'encapsulation': _optional_choice(given, 'encapsulation', ENCAPSULATIONS),
            'frame_material': _optional_choice(given, 'frame_material', FRAMES),
            'slab_clearance_mm': _optional_number(given, 'slab_clearance_mm', CLEARANCE_MM, ' mm'),
            'moisture_barrier': _optional_boolean(given, 'moisture_barrier'),
            'slab_damp': _optional_boolean(given, 'slab_damp')}


def _speed_of_sound(inputs):
    temperature = inputs['temperature_c']
    return (inputs['speed_of_sound_m_s'] if temperature is None
            else SOUND_0C_M_S * math.sqrt(1 + temperature / KELVIN))


def _judge_fire(inputs, material, front, findings, flags):
    """``material`` is the porous one, None if it is not known. ``front`` names a front of unknown rating, if any."""
    facing, rated, near = (inputs[name] for name in ('facing', 'fire_rating_class_a', 'near_sparks_or_heaters'))
    found, unsafe, advice = [], 'fail' if near else 'warn', (
        'Use mineral wool or fiberglass behind a facing with an ASTM E84 Class A certificate, and keep the trap away '
        'from grinding, welding and heaters.')
    where = ' near sparks or heaters' if near else ''
    if rated is True:
        if facing == 'fabric_untreated':
            found.append((unsafe, f'Untreated fabric{where} contradicts the stated ASTM E84 Class A rating.', advice))
    else:
        if material in FOAMS:
            found.append(('fail', f'The foam ({material}) has no stated ASTM E84 Class A rating{where}: it can burn '
                          'fast with toxic smoke.', advice))
        elif material in COMBUSTIBLE_FIBERS:
            found.append((unsafe, f'The {material}{where} is combustible and has no stated ASTM E84 Class A rating.',
                          advice))
        if facing in COMBUSTIBLE_FACINGS:
            found.append((unsafe, f'The facing {facing}{where} is combustible and has no stated ASTM E84 Class A '
                          'rating.', advice))
        if front:
            found.append((unsafe, f'The {front}{where} has no stated ASTM E84 Class A rating.', advice))
        if not found and rated is False:
            found.append((unsafe, f'The trap{where} is stated not to be ASTM E84 Class A.', advice))
        if not found and near and facing in (None, 'none'):
            found.append(('warn', 'Bare insulation, or a facing that is not stated, is near sparks or heaters: paper '
                          'backing, binder and shop dust can catch fire.', advice))
    if found:
        flags.append('fire_rating_missing_or_unsafe')
    elif rated is None and facing is None:
        findings.skip('fire_rating', 'Neither the facing nor its fire rating is known.')
        findings.advise('Give facing and fire_rating_class_a, and use only an ASTM E84 Class A facing.')
        return
    findings.add('fire_rating', found, 'No combustible or unrated part is stated.')
    findings.advise('Keep the fire test certificate of the facing; washing or painting can void a fabric treatment.')
    if facing == 'fabric_class_a':
        findings.advise('Class A fabric can itself contain glass or treated fibers, and its rating says nothing about '
                        'shedding: do not cut or sand it in place.')


def _judge_fibers(inputs, material, enclosed, findings, flags):
    """``enclosed`` says that the material is inside a closed box."""
    encapsulation = inputs['encapsulation']
    if material != 'unknown' and material not in MINERAL_FIBERS:
        findings.judge('fiber_encapsulation', 'pass', 'There is no mineral wool or fiberglass that could shed fibers.')
    elif encapsulation in ('breathable_fabric', 'thin_membrane') or enclosed:
        findings.judge('fiber_encapsulation', 'pass', 'The porous material is enclosed.')
    else:
        flags.append('fiber_encapsulation_required')
        text = ('The porous material may shed fibers, and what it is made of is not known' if material == 'unknown'
                else f'The {material} sheds fibers and collects shop dust')
        bare = encapsulation == 'none' and material != 'unknown'
        findings.judge('fiber_encapsulation', 'fail' if bare else 'warn', text + (
            ', and it is not encapsulated.' if encapsulation == 'none' else ', and its encapsulation is not stated.'),
            'Wrap all sides in breathable fabric or a thin plastic or kraft membrane; a facing covers the front only, '
            'and a thin membrane hardly affects bass.')


def _judge_moisture(inputs, findings, flags):
    clearance, barrier, damp, frame = (inputs[name] for name in ('slab_clearance_mm', 'moisture_barrier', 'slab_damp',
                                                                 'frame_material'))
    raised = clearance is not None and clearance >= MIN_CLEARANCE_MM
    if barrier or raised:
        findings.judge('moisture', 'pass', 'The trap is kept off the concrete.')
    elif clearance is None and not damp:
        findings.skip('moisture', 'It is not known whether the trap rests on the concrete slab.')
        findings.advise('Give slab_clearance_mm, moisture_barrier and slab_damp to check for moisture.')
    else:
        flags.append('moisture_wicking_risk')
        state = 'damp concrete' if damp else 'concrete' + ('' if damp is False else ' that may be damp')
        findings.judge('moisture', 'fail' if damp and clearance is not None else 'warn', (
            f'The trap may touch {state}; its clearance is not stated.' if clearance is None else
            f'The trap is only {clearance:g} mm above {state} without a moisture barrier.')
            + (' Its untreated wood can rot.' if frame == 'untreated_wood' else ' It can wick water and grow mold.'),
            f'Raise the trap by at least {MIN_CLEARANCE_MM:g} mm on plastic or metal feet, or put a moisture barrier '
            'under it.')


# ---- corner trap ---------------------------------------------------------------------------------
_CORNER_FIELDS = ('geometry', 'face_width_m', 'air_gap_m', 'material', 'flow_resistivity_pa_s_m2', 'room_height_m',
                  'treated_height_m', 'dihedral_corners_treated', 'tri_corners_treated', 'target_modes_hz',
                  *_COMMON_FIELDS)
_GEOMETRY_FIELDS = {'superchunk': ('leg_depth_m',), 'straddling_panel': ('thickness_m',)}


def _corner_inputs(payload):
    """The validated payload with every field; giving it to the function again changes nothing."""
    geometry = _variant(payload, 'geometry', GEOMETRIES)
    given = _object(payload, 'payload', (*_CORNER_FIELDS, *_GEOMETRY_FIELDS[geometry]))
    if geometry == 'superchunk':
        _exclusive(given, 'face_width_m', 'leg_depth_m')
        if 'face_width_m' not in given and 'leg_depth_m' not in given:
            raise BassTrapAdvisorError('payload: face_width_m or leg_depth_m is required', 'missing_field')
        size = {'face_width_m': _optional_number(given, 'face_width_m', FACE_M, ' m'),
                'leg_depth_m': _optional_number(given, 'leg_depth_m', LEG_M, ' m')}
    else:
        size = {'face_width_m': _required_number(given, 'face_width_m', FACE_M, ' m'),
                'thickness_m': _required_number(given, 'thickness_m', THICKNESS_M, ' m')}
    _exclusive(given, 'material', 'flow_resistivity_pa_s_m2')
    if 'material' not in given and 'flow_resistivity_pa_s_m2' not in given:
        raise BassTrapAdvisorError('payload: material or flow_resistivity_pa_s_m2 is required', 'missing_field')
    room = _optional_number(given, 'room_height_m', ROOM_HEIGHT_M, ' m')
    treated = _optional_number(given, 'treated_height_m', TREATED_M, ' m')
    if room is not None and treated is not None and treated > room:
        raise BassTrapAdvisorError('payload.treated_height_m: must not be more than room_height_m')
    modes = given.get('target_modes_hz')
    if modes is not None:
        if type(modes) not in (list, tuple) or not 1 <= len(modes) <= MAX_MODES:
            raise BassTrapAdvisorError(f'payload.target_modes_hz: must be a list of 1 to {MAX_MODES} frequencies')
        modes = [_number(mode, f'payload.target_modes_hz[{index}]', MODE_HZ, ' Hz')
                 for index, mode in enumerate(modes)]
    corners = {name: _count(given[name], f'payload.{name}', (0, most)) if name in given else None
               for name, most in (('dihedral_corners_treated', VERTICAL_CORNERS), ('tri_corners_treated', TRI_CORNERS))}
    return {'geometry': geometry, **size, 'air_gap_m': _optional_number(given, 'air_gap_m', GAP_M, ' m', default=0.0),
            'material': _optional_choice(given, 'material', tuple(MATERIAL_FLOW_RESISTIVITY)),
            'flow_resistivity_pa_s_m2': _optional_number(given, 'flow_resistivity_pa_s_m2', RESISTIVITY, ' Pa*s/m2'),
            'room_height_m': room, 'treated_height_m': treated, **corners, 'target_modes_hz': modes,
            **_common_inputs(given)}


def _absorption(frequency, cutoff, resistance):
    """The estimate of the module docstring: from 0 to 1.2, and never falling with the frequency."""
    ratio = (resistance if resistance < FLOW_LOW else 1.0 if resistance <= FLOW_BEST_HIGH
             else resistance / FLOW_BEST_HIGH)
    match, square = 4 * ratio / (1 + ratio) ** 2, (frequency / cutoff) ** 2
    return _tidy(EDGE_FACTOR * match * square / (square + HALF_POINT), 3)


def _judge_flow(resistance, findings, flags):
    level, advice = 'pass', None
    text = f'The normalized flow resistance is {resistance:.2f}; about 1 to 4 is best.'
    if resistance > FLOW_TOO_HIGH:
        flags.append('flow_resistivity_too_high_for_depth')
        level, text = 'warn', text + (' The material is too dense for this depth: it reflects bass from its front '
                                      'surface instead of absorbing deep bass.')
        advice = 'Use a lighter material, such as light fiberglass, for a trap this deep.'
    elif resistance > FLOW_HIGH:
        flags.append('flow_resistance_high')
        level, text = 'warn', text + ' That is high: some of the bass is reflected from the front surface.'
        advice = 'Consider a lighter material, or a thinner panel with more air behind it.'
    elif resistance < FLOW_LOW:
        flags.append('flow_resistance_low')
        level, text = 'warn', text + ' That is low: the sound passes through without losing much energy.'
        advice = 'Use a denser or thicker material.'
    findings.judge('flow_resistance', level, text, advice)


def _coverage(inputs, face, findings, flags):
    room, treated, dihedral, tri = (inputs[name] for name in (
        'room_height_m', 'treated_height_m', 'dihedral_corners_treated', 'tri_corners_treated'))
    height = room if treated is None else treated
    length = None if dihedral is None or height is None else dihedral * height
    parts = {'dihedral_corner_fraction': None if dihedral is None else _tidy(dihedral / VERTICAL_CORNERS),
             'tri_corner_fraction': None if tri is None else _tidy(tri / TRI_CORNERS),
             'corner_length_fraction': (None if length is None or room is None
                                        else _tidy(length / (VERTICAL_CORNERS * room)))}
    # The length says more than the number of vertical corners, so it takes its place where it is known.
    vertical = parts['corner_length_fraction' if parts['corner_length_fraction'] is not None
                     else 'dihedral_corner_fraction']
    known = [part for part in (vertical, parts['tri_corner_fraction']) if part is not None]
    if not known:
        findings.skip('coverage', 'The number of treated corners is not known.')
        findings.advise('Give room_height_m, dihedral_corners_treated and tri_corners_treated to check the coverage.')
    else:
        low = max(known) < MIN_COVERAGE
        if low:
            flags.append('low_corner_coverage')
        findings.judge('coverage', 'warn' if low else 'pass', f'Up to {100 * max(known):.0f} % of the corners of one '
                       'type are treated.', 'Treat more corners, from floor to ceiling: the area counts as much as the '
                       'depth.')
    return {'vertical_corners_total': VERTICAL_CORNERS, 'tri_corners_total': TRI_CORNERS,
            'dihedral_corners_treated': dihedral, 'tri_corners_treated': tri, 'treated_height_m': height, **parts,
            'treated_corner_length_m': None if length is None else _tidy(length),
            'treated_face_area_m2': None if length is None else _tidy(length * face)}


def design_corner_bass_trap(payload):
    """A porous trap in a 90 degree corner with its low-frequency limit, absorption and shop safety.

    Required are ``geometry``, the size and the material:

    * ``superchunk``: ``face_width_m`` or ``leg_depth_m``. ``straddling_panel``: ``face_width_m`` and ``thickness_m``.
    * ``material`` (a name of MATERIAL_FLOW_RESISTIVITY) or ``flow_resistivity_pa_s_m2``.

    Optional are:

    * ``air_gap_m`` (0), and ``speed_of_sound_m_s`` (343) or ``temperature_c``.
    * ``room_height_m``, ``treated_height_m`` (the room height), ``dihedral_corners_treated`` (0 to 4 vertical corners)
      and ``tri_corners_treated`` (0 to 8).
    * ``target_modes_hz``: a list of room modes.
    * ``facing``, ``fire_rating_class_a`` (of the whole trap, material and facing), ``near_sparks_or_heaters``,
      ``encapsulation``, ``frame_material``, ``slab_clearance_mm``, ``moisture_barrier`` and ``slab_damp``.

    ``flags`` may have:

    * ``fire_rating_missing_or_unsafe``: fails for foam without a rating and for other combustible parts near sparks.
    * ``fiber_encapsulation_required``: fails if the fibers are stated to be bare, and warns if nothing is stated.
    * ``moisture_wicking_risk``: fails on concrete that is stated to be damp.
    * ``flow_resistivity_too_high_for_depth``, ``flow_resistance_high``, ``flow_resistance_low``,
      ``low_corner_coverage`` and ``target_modes_below_cutoff``: always warnings.

    Whatever fails makes ``ok`` false. The figures are worked out in any case.
    """
    inputs, findings, flags = _corner_inputs(payload), _Findings(), []
    geometry, gap, material, face = (inputs[name] for name in ('geometry', 'air_gap_m', 'material', 'face_width_m'))
    speed = _speed_of_sound(inputs)
    if face is None:
        face = inputs['leg_depth_m'] * math.sqrt(2)
    leg = face / math.sqrt(2)
    thickness = inputs['thickness_m'] if geometry == 'straddling_panel' else 0.0
    porous = thickness or leg / 2
    layer = face / 2 + gap + thickness
    resistivity = MATERIAL_FLOW_RESISTIVITY[material] if material else inputs['flow_resistivity_pa_s_m2']

    # The judgements use the rounded figures, so that they agree with what the report shows.
    resistance = _tidy(resistivity * porous / AIR_IMPEDANCE)
    uncorrected = speed / (4 * 2 * layer)
    correction = min(MAX_CUTOFF_CORRECTION, math.sqrt(max(1.0, resistance / FLOW_TOO_HIGH)))
    cutoff = _tidy(uncorrected * correction)
    _judge_flow(resistance, findings, flags)
    coverage = _coverage(inputs, face, findings, flags)

    modes = [{'mode_hz': mode, 'reached': cutoff <= mode, 'absorption': _absorption(mode, cutoff, resistance)}
             for mode in inputs['target_modes_hz'] or ()]
    missed = [f"{mode['mode_hz']:g}" for mode in modes if not mode['reached']]
    if missed:
        flags.append('target_modes_below_cutoff')
    if modes:
        findings.judge('target_modes', 'warn' if missed else 'pass', (
            f"The trap works from about {cutoff:.1f} Hz and does not reach the modes at {', '.join(missed)} Hz."
            if missed else f'The trap works from about {cutoff:.1f} Hz and reaches every target mode.'),
            'Make the trap deeper, or use a tuned trap for the modes that it does not reach.')
    else:
        findings.skip('target_modes', 'No target modes are given.')
    _judge_fire(inputs, material, None if material else 'porous material, which is not named,', findings, flags)
    _judge_fibers(inputs, material or 'unknown', False, findings, flags)
    _judge_moisture(inputs, findings, flags)

    triangle = {'max_depth_m': _tidy(leg), 'average_depth_m': _tidy(leg / 2), 'depth_square_to_face_m': _tidy(face / 2)}
    return _judged_report(
        'corner_bass_trap', findings, flags=flags, geometry=geometry, face_width_m=_tidy(face), leg_depth_m=_tidy(leg),
        triangle=triangle, triangle_filled_with='porous' if geometry == 'superchunk' else 'air', air_gap_m=gap,
        porous_depth_m=_tidy(porous), layer_depth_m=_tidy(layer), effective_depth_m=_tidy(2 * layer),
        speed_of_sound_m_s=_tidy(speed), quarter_wave_hz=_tidy(speed / (4 * layer)),
        uncorrected_cutoff_hz=_tidy(uncorrected), cutoff_correction=_tidy(correction), cutoff_hz=cutoff,
        flow_resistivity_pa_s_m2=resistivity, normalized_flow_resistance=resistance,
        absorption_by_band={str(band): _absorption(band, cutoff, resistance) for band in KEY_BANDS_HZ},
        absorption_is_estimate=True, coverage=coverage, target_modes=modes, inputs=inputs)


# ---- tuned trap ----------------------------------------------------------------------------------
_TUNED_FIELDS = ('trap_type', 'd_cavity_m', 'target_mode_hz', 'sealed', 'cavity_fill', 'panel_width_m',
                 'panel_height_m', 'mounting', 'wall_load_limit_kg', *_COMMON_FIELDS)
_TYPE_FIELDS = {'membrane': ('m_surface_kg_m2',),
                'helmholtz_slat': ('t_slat_m', 'slot_width_m', 'slat_width_m', 'slat_density_kg_m3', 'slat_span_m')}


def _tuned_inputs(payload):
    """The validated payload with every field; giving it to the function again changes nothing."""
    trap = _variant(payload, 'trap_type', TRAP_TYPES)
    given = _object(payload, 'payload', (*_TUNED_FIELDS, *_TYPE_FIELDS[trap]))
    if trap == 'membrane':
        front = {'m_surface_kg_m2': _required_number(given, 'm_surface_kg_m2', SURFACE_KG_M2, ' kg/m2')}
    else:
        front = {'t_slat_m': _required_number(given, 't_slat_m', SLAT_M, ' m'),
                 'slot_width_m': _required_number(given, 'slot_width_m', SLOT_M, ' m'),
                 'slat_width_m': _required_number(given, 'slat_width_m', SLAT_WIDTH_M, ' m'),
                 'slat_density_kg_m3': _optional_number(given, 'slat_density_kg_m3', DENSITY_KG_M3, ' kg/m3',
                                                        default=DEFAULT_SLAT_DENSITY),
                 'slat_span_m': _optional_number(given, 'slat_span_m', PANEL_M, ' m')}
    return {'trap_type': trap, **front, 'd_cavity_m': _required_number(given, 'd_cavity_m', CAVITY_M, ' m'),
            'target_mode_hz': _optional_number(given, 'target_mode_hz', MODE_HZ, ' Hz'),
            'sealed': _optional_boolean(given, 'sealed'),
            'cavity_fill': _optional_choice(given, 'cavity_fill', CAVITY_FILLS),
            'panel_width_m': _optional_number(given, 'panel_width_m', PANEL_M, ' m', default=DEFAULT_PANEL_WIDTH_M),
            'panel_height_m': _optional_number(given, 'panel_height_m', PANEL_M, ' m', default=DEFAULT_PANEL_HEIGHT_M),
            'mounting': _optional_choice(given, 'mounting', MOUNTINGS),
            'wall_load_limit_kg': _optional_number(given, 'wall_load_limit_kg', LOAD_KG, ' kg',
                                                   default=DEFAULT_WALL_KG),
            **_common_inputs(given)}


def _judge_resonator(inputs, resonance, speed, findings, flags):
    """Seal, fill and cavity depth."""
    sealed, fill = inputs['sealed'], inputs['cavity_fill']
    advice = 'Seal every joint of the frame, back and perimeter with caulk or gasket.'
    if sealed is False:
        flags.append('cavity_not_sealed')
        findings.judge('airtight_seal', 'fail', 'The cavity is not airtight: the air spring leaks, and the trap has no '
                       'useful resonance.', advice)
    elif sealed is None:
        flags.append('cavity_seal_unknown')
        findings.judge('airtight_seal', 'warn', 'It is not stated whether the cavity is airtight; a leak removes the '
                       'resonance.', advice)
    else:
        findings.judge('airtight_seal', 'pass', 'The cavity is airtight.')
    if fill in (None, 'none'):
        flags.append('cavity_undamped')
    findings.judge('cavity_damping', 'warn' if fill in (None, 'none') else 'pass', (
        f"The cavity has no {'stated ' if fill is None else ''}porous fill: the resonance is narrow and can ring."
        if fill in (None, 'none') else f'The cavity is damped with {fill}.'),
        'Put 25 to 50 mm of porous material into the cavity, without touching a membrane.')
    deep = 2 * math.pi * resonance * inputs['d_cavity_m'] / speed > MAX_CAVITY_PHASE
    if deep:
        flags.append('cavity_too_deep_for_model')
    findings.judge('cavity_depth', 'warn' if deep else 'pass', (
        'The cavity is too deep for its frequency to act as a simple air spring, so the computed resonance is not '
        'reliable.' if deep else 'The cavity is shallow enough to act as an air spring.'),
        'Use a shallower cavity with a heavier membrane, or with narrower slots.')


def _judge_target(target, resonance, low, high, findings, flags):
    """The targeting part of the report, None without a target."""
    if target is None:
        findings.skip('target_mode', 'No target mode is given.')
        findings.advise('Measure the room modes and give target_mode_hz; a tuned trap helps at its own frequency only.')
        return None
    detuning, inside, found = _tidy(100 * (resonance / target - 1), 3), low <= target <= high, []
    if not inside:
        flags.append('target_outside_bandwidth')
        found.append(('warn', f'The target of {target:g} Hz is outside the bandwidth of {low:.1f} to {high:.1f} Hz '
                      f'(detuning {detuning:+.1f} %).', 'Change the cavity depth to cavity_depth_for_target_m, then '
                      'measure and fine-tune.'))
    if not TYPICAL_TARGET_HZ[0] <= target <= TYPICAL_TARGET_HZ[1]:
        flags.append('target_outside_typical_range')
        found.append(('warn', f'The target of {target:g} Hz is outside the {TYPICAL_TARGET_HZ[0]:g} to '
                      f'{TYPICAL_TARGET_HZ[1]:g} Hz that tuned traps are usually built for.',
                      'Use a porous trap above this range, and more subwoofers or other positions below it.'))
    findings.add('target_mode', found, f'The target of {target:g} Hz is within the bandwidth (detuning '
                 f'{detuning:+.1f} %).')
    return {'target_mode_hz': target, 'detuning_percent': detuning, 'within_bandwidth': inside}


def _judge_wall(inputs, weight, findings, flags):
    mounting, limit = inputs['mounting'], inputs['wall_load_limit_kg']
    heavy = weight > limit and mounting not in ('studs', 'freestanding')
    if heavy:
        flags.append('stud_mounting_required')
    findings.judge('mounting', ('warn' if mounting is None else 'fail') if heavy else 'pass', (
        f'The front alone weighs about {weight:.1f} kg, more than the {limit:g} kg that a wall may carry without '
        'studs, ' + ('and the mounting is not stated.' if mounting is None else f'and it is mounted with {mounting}.')
        if heavy else f'The front alone weighs about {weight:.1f} kg'
        + (', which the studs carry.' if mounting == 'studs' else ' and the trap stands on the floor.'
           if mounting == 'freestanding' else f', within the limit of {limit:g} kg.')),
        'Screw the frame or a French cleat into the wall studs.')
    if mounting == 'freestanding':
        findings.advise('Secure a freestanding trap against tipping over.')
    findings.advise('Weigh the finished trap before mounting it: the estimate leaves out frame, back, fill and '
                    'fasteners.')


def _judge_slats(inputs, open_area, findings, flags):
    outside = not OPEN_AREA[0] <= open_area <= OPEN_AREA[1]
    if outside:
        flags.append('open_area_out_of_range')
    findings.judge('open_area', 'warn' if outside else 'pass', f'The open area is {100 * open_area:.2f} %; '
                   f'{100 * OPEN_AREA[0]:g} to {100 * OPEN_AREA[1]:g} % are sensible.',
                   'Change the slot width or the slat width.')
    span, thickness = inputs['slat_span_m'], inputs['t_slat_m']
    if span is None:
        findings.skip('slat_span', 'The span of the slats between supports is not known.')
        return
    long = span / thickness > MAX_SPAN_RATIO
    if long:
        flags.append('slat_span_too_long')
    findings.judge('slat_span', 'warn' if long else 'pass', f'The slats span {span:g} m, which is '
                   f'{span / thickness:.0f} times their thickness; up to {MAX_SPAN_RATIO:g} is sensible.',
                   'Add a support behind the slats, so that they do not sag or rattle.')


def design_tuned_bass_trap(payload):
    """A resonant trap with its frequency, bandwidth, weight and shop safety.

    Required are ``trap_type``, ``d_cavity_m`` and the front:

    * ``membrane``: ``m_surface_kg_m2``.
    * ``helmholtz_slat``: ``t_slat_m``, ``slot_width_m`` and ``slat_width_m``; optional are ``slat_density_kg_m3`` (500)
      and ``slat_span_m``, the distance between supports.

    Optional are:

    * ``target_mode_hz``, ``sealed`` (the cavity is airtight apart from the slots) and ``cavity_fill`` (``none`` or a
      material name of ``design_corner_bass_trap``).
    * ``panel_width_m`` (0.6), ``panel_height_m`` (1.2), ``mounting`` (``studs``, ``drywall_anchors``, ``adhesive`` or
      ``freestanding``) and ``wall_load_limit_kg`` (10): the most that a wall may carry without studs.
    * The fields for the speed of sound, fire, fibers and moisture of ``design_corner_bass_trap``.

    ``flags`` may have ``fire_rating_missing_or_unsafe``, ``fiber_encapsulation_required`` and
    ``moisture_wicking_risk`` as there, and:

    * ``cavity_not_sealed``: fails, as there is no useful resonance.
    * ``stud_mounting_required``: fails if a wall mounting without studs is stated, else a warning.
    * ``cavity_seal_unknown``, ``cavity_undamped``, ``cavity_too_deep_for_model``, ``target_outside_bandwidth``,
      ``target_outside_typical_range``, ``open_area_out_of_range`` and ``slat_span_too_long``: always warnings.

    ``resonance_hz`` and the bandwidth are those of an airtight trap; ``resonance_usable`` is false if it leaks.
    """
    inputs, findings, flags = _tuned_inputs(payload), _Findings(), []
    trap, cavity, target, fill = (inputs[name] for name in ('trap_type', 'd_cavity_m', 'target_mode_hz', 'cavity_fill'))
    speed, area = _speed_of_sound(inputs), inputs['panel_width_m'] * inputs['panel_height_m']
    # Both resonances are strength / sqrt(cavity depth).
    if trap == 'membrane':
        surface = inputs['m_surface_kg_m2']
        strength, details = MEMBRANE_CONSTANT / math.sqrt(surface), {}
    else:
        slot, slat, thickness = inputs['slot_width_m'], inputs['slat_width_m'], inputs['t_slat_m']
        open_area = slot / (slot + slat)
        correction = -(2 * slot / math.pi) * math.log(math.sin(math.pi * open_area / 2))
        strength = speed / (2 * math.pi) * math.sqrt(open_area / (thickness + correction))
        surface = (1 - open_area) * thickness * inputs['slat_density_kg_m3']
        details = {'open_area_ratio': _tidy(open_area), 'end_correction_m': _tidy(correction, 9),
                   'effective_slot_depth_m': _tidy(thickness + correction, 9)}

    # The judgements use the rounded figures, so that they agree with what the report shows.
    resonance, weight = _tidy(strength / math.sqrt(cavity)), _tidy(area * surface)
    quality = (Q_EMPTY if fill in (None, 'none') else Q_FILLED)[trap]
    middle, half = math.sqrt(1 + 1 / (4 * quality ** 2)), 1 / (2 * quality)
    low, high = _tidy(resonance * (middle - half)), _tidy(resonance * (middle + half))
    _judge_resonator(inputs, resonance, speed, findings, flags)
    targeting = _judge_target(target, resonance, low, high, findings, flags)
    if trap == 'helmholtz_slat':
        _judge_slats(inputs, open_area, findings, flags)
    _judge_wall(inputs, weight, findings, flags)
    porous = None if fill == 'none' else fill
    _judge_fire(inputs, porous, 'membrane' if trap == 'membrane' else 'slat front', findings, flags)
    _judge_fibers(inputs, porous, trap == 'membrane' and inputs['sealed'] is True, findings, flags)
    _judge_moisture(inputs, findings, flags)
    return _judged_report(
        'tuned_bass_trap', findings, flags=flags, trap_type=trap, resonance_hz=resonance,
        resonance_usable=inputs['sealed'] is not False, q_estimate=quality, bandwidth_hz=_tidy(resonance / quality),
        band_low_hz=low, band_high_hz=high, targeting=targeting,
        cavity_depth_for_target_m=None if target is None else _tidy((strength / target) ** 2),
        speed_of_sound_m_s=_tidy(speed), d_cavity_m=cavity, **details, front_area_m2=_tidy(area),
        surface_density_kg_m2=_tidy(surface), front_weight_kg=weight, inputs=inputs)


# ---- audit ---------------------------------------------------------------------------------------
_DESIGNS = {'geometry': ('corner_bass_trap', design_corner_bass_trap),
            'trap_type': ('tuned_bass_trap', design_tuned_bass_trap)}
_READ_ONLY_FIELDS = ('applied', 'live_sound_changed')
_STRUCTURE_FIELDS = ('schema_version', 'kind', 'inputs', 'safety_note')
_VERDICT_FIELDS = ('ok', 'status', 'severity', 'verdict', 'flags', 'checks', 'recommendations', 'warnings',
                   'violations')
_REDO = 'Do not use this result; make a new one from the inputs.'


def _differences(expected, claimed, path):
    """Yields what is wrong with ``claimed``."""
    if isinstance(expected, dict):
        if not isinstance(claimed, dict):
            yield f'{path}: is not an object.'
            return
        if any(key not in expected for key in claimed):
            yield f'{path}: has an unknown field.'
        for key, value in expected.items():
            if key in claimed:
                yield from _differences(value, claimed[key], f'{path}.{key}')
            else:
                yield f'{path}.{key}: is missing.'
    elif isinstance(expected, list):
        if not isinstance(claimed, (list, tuple)) or len(claimed) != len(expected):
            yield f'{path}: is not a list of {len(expected)} entries.'
            return
        for index, (value, item) in enumerate(zip(expected, claimed)):
            yield from _differences(value, item, f'{path}[{index}]')
    elif type(expected) is float:           # JSON writers can turn 85.0 into 85
        if type(claimed) not in (int, float) or not math.isclose(expected, claimed, rel_tol=RELATIVE_TOLERANCE):
            yield f'{path}: does not match the recomputed {expected:.6g}.'
    elif type(expected) is int:             # and 7 into 7.0; a bool is never a number
        if type(claimed) not in (int, float) or claimed != expected:
            yield f'{path}: does not match the recomputed {expected}.'
    elif type(claimed) is not type(expected) or claimed != expected:
        yield f'{path}: does not match what the inputs give.'


def _audit(inputs, result, findings, facts):
    if type(inputs) is not dict:
        raise BassTrapAdvisorError('the inputs: must be an object, the payload of a design function')
    if type(result) is not dict or not result:
        raise BassTrapAdvisorError('the result: must be an object from a design function of this module')
    _walk(inputs, 'inputs', MAX_INPUT_NODES)
    nodes = _walk(result, 'result', MAX_NODES)
    findings.add('read_only', [
        ('fail', f'{path[:200]}: must be false; this advisor never changes anything.',
         'Find out what was changed, and go back to the last safe configuration.')
        for path in [*(f'result.{name}' for name in _READ_ONLY_FIELDS if name not in result),
                     *(path for path, key, value in nodes if key in _READ_ONLY_FIELDS and value is not False)]
    ][:MAX_LISTED], 'The result states that nothing was applied.')

    named = [name for name in _DESIGNS if inputs.get(name) is not None]
    if len(named) != 1:
        raise BassTrapAdvisorError('the inputs: must have either geometry (a corner trap) or trap_type (a tuned trap)')
    facts['audited_kind'], design = _DESIGNS[named[0]]
    expected = design(inputs)
    facts['recomputed_severity'], facts['recomputed_verdict'] = expected['severity'], expected['verdict']

    texts = {'structure': [], 'figures': [], 'verdict': []}
    if any(key not in expected for key in result):
        texts['structure'].append('result: has an unknown field.')
    for key, value in expected.items():
        if key in _READ_ONLY_FIELDS:
            continue
        name = 'structure' if key in _STRUCTURE_FIELDS else 'verdict' if key in _VERDICT_FIELDS else 'figures'
        texts[name] += _differences(value, result[key], key) if key in result else [f'{key}: is missing.']
    found = {}
    for name, items in texts.items():
        found[name] = [('fail', text, _REDO) for text in items[:MAX_LISTED]]
        if len(items) > MAX_LISTED:
            found[name].append(('fail', f'{name}: {len(items) - MAX_LISTED} more differences.', _REDO))
    # A stated risk is an honest result, so it is passed on as a warning.
    found['verdict'] += [('warn', f'Stated risk: {text}', None)
                         for text in (*expected['violations'], *expected['warnings'])]
    for name, message in (('structure', 'The result is complete and belongs to its inputs.'),
                          ('figures', 'The figures agree with the inputs.'),
                          ('verdict', 'The verdict and the advice agree with the inputs.')):
        findings.add(name, found[name], message)
    for advice in expected['recommendations']:
        findings.advise(advice)


def audit_bass_trap_plan(inputs, result):
    """Check a ``result`` of ``design_corner_bass_trap`` or ``design_tuned_bass_trap`` against its ``inputs``.

    ``inputs`` is the payload of that function as it is, without a wrapper or a ``kind``: ``geometry`` in it stands for
    a corner trap and ``trap_type`` for a tuned one. The whole result is worked out again from it. A field that is
    missing, unknown or different is an error, and so is a result that says anywhere that something was applied.

    ``ok`` says that there are no ``errors`` and the result is genuine, **not** that the trap is safe: an honest result
    that refuses bare foam is ``ok`` with warnings. ``recomputed_severity`` and ``recomputed_verdict`` are those of the
    design itself, or None if they could not be worked out.

    This never raises: what cannot be read is an error, and the checks that could not be made are ``skipped``. Refused
    inputs give an error that starts with the code of the BassTrapAdvisorError in brackets.
    """
    findings = _Findings()
    facts = {'audited_kind': None, 'recomputed_severity': None, 'recomputed_verdict': None}
    try:
        _audit(inputs, result, findings, facts)
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        reason = (f'[{error.code}] {error.message}' if isinstance(error, BassTrapAdvisorError)
                  else f'[unreadable] the result could not be read completely ({type(error).__name__})')
        done = {check['name'] for check in findings.checks}
        if 'structure' in done:             # a check broke off halfway; start again with the reason alone
            findings, done = _Findings(), set()
        findings.add('structure', [('fail', reason, _REDO)], '')
        for name in AUDIT_CHECKS[1:]:
            if name not in done:
                findings.skip(name, 'The result could not be evaluated.')
    findings.checks.sort(key=lambda check: AUDIT_CHECKS.index(check['name']))
    report = _report('audit', findings, **facts)
    report['errors'] = report.pop('violations')
    return report
