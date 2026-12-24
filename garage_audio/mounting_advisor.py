"""Structural safety advisor for speaker wall mounts, ceiling rigging and floor stands (stdlib only).

``evaluate_wall_mount(payload)`` checks the pull-out and the shear of the fasteners of a wall bracket.
``evaluate_ceiling_mount(payload)`` checks the hang points, the safety cable and the clearances of a hung speaker.
``evaluate_stand_stability(payload)`` checks how easily a speaker on a floor stand or a tripod tips over.
``audit_mounting_plan(inputs, result)`` checks a result of these three against its inputs and never raises.

The first three take one dict. ``None`` stands for a value that is not given, and an unknown field is refused.
g = 9.80665 m/s2, and W is the weight of everything that is held: mass * g.

Wall mount, with the lever arm a, the vertical bolt spacing s, n_top fasteners in the top row and n in total:

* Pull-out per top fastener Ft = W * a / (s * n_top). The bracket pivots on its bottom row, and the top row alone
  resists. Shear per fastener Fv = W / n.
* Tension SF = pull-out capacity / Ft. Shear SF = shear capacity / Fv.
* A top fastener carries both at once, so the linear interaction counts: combined SF = 1 / (Ft / pull-out capacity +
  Fv / shear capacity). It is never above the smaller of the two, and it is the governing SF.

Ceiling mount, with n hang points and slings at the angle theta from the vertical:

* Sling tension per point T = W / (n * cos(theta)). SF = ultimate load of a point / T. All points share equally.

Stand, with the combined centre of gravity at the height h and the base radius R:

* Lever arm r: R / 2 for a tripod (from the centre to the line between two feet, R * cos(60 deg)); R for a round
  plate; and R for a square plate, where R is HALF THE SIDE, from the centre to the middle of an edge.
* Static tilt angle = atan(r / h). Tip-over SF = W * r / (bump force * height of the speaker's centre of gravity).

Capacities are ULTIMATE (breaking) loads, not working loads: the safety factor is applied here. A minimum of 5:1 and a
recommended 10:1 above people follow the usual baseline of overhead rigging practice (AVIXA and ANSI guidance).

Boundaries: a limit itself counts as the better side wherever something must be AT LEAST that much. An SF of exactly
5 does not fail and exactly 10 does not warn. Mass limits are exceeded only ABOVE them: exactly 3 kg on hollow drywall
is not refused outright, exactly 5 kg needs no tether, and exactly 15 kg without one warns only. The door clearance is
the exception: exactly 0.05 m fails and exactly 0.15 m warns. Safety factors and angles are judged as reported, rounded
to 6 decimals, so that a rounding error of the arithmetic does not decide.

What it cannot know: whether a fastener really hit the stud, pilot holes, the depth of the thread, edge distances, the
state of the wood, the block or the joist, prying and the strength of the bracket itself, uneven load sharing between
points, vibration, corrosion, fatigue, earthquakes, or a person hanging on the speaker. A bump is a steady force here,
and a stand is taken to be level with the speaker centred on it.

Read-only: nothing here reads a file or a sensor, uses the network or applies a setting. The values are taken as
stated. This does not replace the instructions of the maker, the building code or a structural engineer.
"""
import json
import math

SCHEMA_VERSION = 1
GRAVITY_M_S2 = 9.80665

# Limits of the input values. SMALLEST stands for "above 0" and keeps every quotient finite.
SMALLEST = 0.001
MASS_KG, EXTRA_MASS_KG = (SMALLEST, 500.0), (0.0, 500.0)
LENGTH_M, CG_HEIGHT_M, CLEARANCE_M = (SMALLEST, 20.0), (0.0, 20.0), (-20.0, 20.0)
FORCE_N = (SMALLEST, 1e6)
TOP_FASTENERS, TOTAL_FASTENERS, HANG_POINTS = (1, 64), (2, 64), (1, 64)
BRIDLE_LIMIT_DEG = 60.0                     # must be below it: the tension is twice the load there

DEFAULT_BRACKET_MASS_KG = 1.5
DEFAULT_OVERHEAD_WALKWAY = True
DEFAULT_BUMP_FORCE_N = 45.0

# Judgements of the wall and the ceiling.
MIN_SAFETY_FACTOR, TARGET_SAFETY_FACTOR = 5.0, 10.0
MAX_DRYWALL_SPEAKER_KG = 3.0
TETHER_WARN_KG, TETHER_FAIL_KG = 5.0, 15.0
DOOR_COLLISION_M, DOOR_CLOSE_M = 0.05, 0.15
MIN_HEAD_CLEARANCE_M = 2.1

# Judgements of the stand.
MIN_TIP_FACTOR, TARGET_TIP_FACTOR = 1.5, 2.5
MIN_TILT_DEG = 10.0
LEVER_SHARE = {'tripod': 0.5, 'square_plate': 1.0, 'round_plate': 1.0}  # of base_radius_m

SUBSTRATES = ('wood_stud', 'concrete_cmu', 'hollow_drywall', 'metal_stud')
# Cautious planning values, (ultimate pull-out, ultimate shear) in N per fastener. They are estimates below typical
# published figures and not the rating of any product. They assume: lag screws with a pilot hole and at least 38 mm of
# thread in the centre of a sound softwood stud; sleeve anchors in hollow block, the weaker case; 12.7 mm (1/2 in)
# drywall; and a toggle through a thin (25 gauge) steel stud. Any combination that is not here is refused.
FASTENER_CAPACITY_N = {
    'wood_stud': {'lag_1/4': (2500.0, 1800.0), 'lag_5/16': (3300.0, 2400.0), 'lag_3/8': (4000.0, 3000.0)},
    'concrete_cmu': {'anchor_1/4_sleeve': (1800.0, 2500.0), 'anchor_3/8_sleeve': (3000.0, 4500.0)},
    'hollow_drywall': {'toggle_3/16': (300.0, 400.0), 'toggle_1/4': (400.0, 500.0)},
    'metal_stud': {'metal_toggle_1/4': (800.0, 1000.0)}}

MAX_DEPTH, MAX_KEY, MAX_INT_BITS, MAX_TEXT = 12, 64, 64, 10000
MAX_INPUT_NODES, MAX_NODES, MAX_BYTES = 1000, 5000, 1024 * 1024
MAX_LISTED = 5                              # per check

AUDIT_CHECKS = ('structure', 'read_only', 'figures', 'verdict')
SAFETY_NOTE = ('Read-only: nothing was changed. This judges stated values only and is no structural approval. Follow '
               'the instructions of the mount and fastener makers, keep people out from under the load while you work, '
               'and ask a qualified rigger or structural engineer if anything is in doubt.')


class MountingAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a MountingAdvisorError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _walk(root, name, max_nodes, finite=True):
    """[(path, key, value)] of everything inside. Refuses what is too large, too deep, endless or not plain JSON."""
    found, stack = [], [(name, None, root, 1)]
    while stack:
        path, key, value, depth = stack.pop()
        found.append((path, key, value))
        if type(value) in (dict, list, tuple):
            if depth > MAX_DEPTH:
                raise MountingAdvisorError(f'{name}: is nested deeper than {MAX_DEPTH} levels', 'too_large')
            if len(found) + len(stack) + len(value) > max_nodes:
                raise MountingAdvisorError(f'{name}: has more than {max_nodes} values', 'too_large')
            if type(value) is dict:
                for field, item in value.items():
                    if type(field) is not str or len(field) > MAX_KEY or not field.isprintable():
                        raise MountingAdvisorError(f'{name}: has a field name that is no short text')
                    stack.append((f'{path}.{field}', field, item, depth + 1))
            else:
                stack.extend((f'{path}[{index}]', key, item, depth + 1) for index, item in enumerate(value))
        elif type(value) is str:
            if len(value) > MAX_TEXT:
                raise MountingAdvisorError(f'{name}: has a text of more than {MAX_TEXT} characters', 'too_large')
        elif type(value) is float:
            if finite and not math.isfinite(value):
                raise MountingAdvisorError(f'{path}: is a NaN or an infinity')
        elif type(value) is int:
            if value.bit_length() > MAX_INT_BITS:
                raise MountingAdvisorError(f'{path}: is a number of more than {MAX_INT_BITS} bits', 'too_large')
        elif value is not None and type(value) is not bool:
            raise MountingAdvisorError(f'{path}: is not plain JSON')
    if len(json.dumps(root)) > MAX_BYTES:   # the walk has bounded the work; the output is ASCII
        raise MountingAdvisorError(f'{name}: is larger than {MAX_BYTES} bytes', 'too_large')
    return found


def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise MountingAdvisorError(f'{field}: must be a number from {limits[0]:.10g} to {limits[1]:.10g}{unit}')
    return float(value) + 0.0  # no -0.0


def _count(value, field, limits):
    if type(value) is not int or not limits[0] <= value <= limits[1]:
        raise MountingAdvisorError(f'{field}: must be a whole number from {limits[0]} to {limits[1]}')
    return value


def _flag(value, field):
    if type(value) is not bool:
        raise MountingAdvisorError(f'{field}: must be true or false')
    return value


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise MountingAdvisorError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _object(value, field, allowed):
    """The given values of a dict. None stands for a value that is not known; an unknown name is refused."""
    if not isinstance(value, dict):
        raise MountingAdvisorError(f'{field}: must be an object')
    for key in value:
        if key not in allowed:
            raise MountingAdvisorError(f"{field}.{key[:40]}: unknown field; allowed: {', '.join(allowed)}",
                                       'unknown_field')
    return {key: item for key, item in value.items() if item is not None}


def _required(given, name, field='payload'):
    if name not in given:
        raise MountingAdvisorError(f'{field}.{name}: is required', 'missing_field')
    return given[name]


def _required_number(given, name, limits, unit=''):
    return _number(_required(given, name), f'payload.{name}', limits, unit)


def _required_count(given, name, limits):
    return _count(_required(given, name), f'payload.{name}', limits)


def _required_flag(given, name):
    return _flag(_required(given, name), f'payload.{name}')


def _optional_number(given, name, limits, unit=''):
    return _number(given[name], f'payload.{name}', limits, unit) if name in given else None


def _tidy(value, digits=6):
    return round(value, digits) + 0.0  # no -0.0


def _cut(value):
    """The number for a message, cut and not rounded: 4.999 must not read as 5.00."""
    return f'{math.floor(value * 100) / 100:.2f}'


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


# ---- wall mount ----------------------------------------------------------------------------------
_WALL_FIELDS = ('speaker_mass_kg', 'bracket_mass_kg', 'cantilever_arm_m', 'bolt_vertical_spacing_m',
                'top_fastener_count', 'total_fastener_count', 'substrate', 'fastener_size',
                'fastener_ultimate_pullout_n', 'fastener_ultimate_shear_n', 'has_safety_tether', 'overhead_walkway')


def _wall_inputs(payload):
    """The validated payload with every field; giving it to the function again changes nothing."""
    _walk(payload, 'payload', MAX_INPUT_NODES)
    given = _object(payload, 'payload', _WALL_FIELDS)
    inputs = {
        'speaker_mass_kg': _required_number(given, 'speaker_mass_kg', MASS_KG, ' kg'),
        'bracket_mass_kg': _number(given.get('bracket_mass_kg', DEFAULT_BRACKET_MASS_KG), 'payload.bracket_mass_kg',
                                   EXTRA_MASS_KG, ' kg'),
        'cantilever_arm_m': _required_number(given, 'cantilever_arm_m', LENGTH_M, ' m'),
        'bolt_vertical_spacing_m': _required_number(given, 'bolt_vertical_spacing_m', LENGTH_M, ' m'),
        'top_fastener_count': _required_count(given, 'top_fastener_count', TOP_FASTENERS),
        'total_fastener_count': _required_count(given, 'total_fastener_count', TOTAL_FASTENERS),
        'substrate': _choice(_required(given, 'substrate'), 'payload.substrate', SUBSTRATES),
        'fastener_size': given.get('fastener_size'),
        'fastener_ultimate_pullout_n': _optional_number(given, 'fastener_ultimate_pullout_n', FORCE_N, ' N'),
        'fastener_ultimate_shear_n': _optional_number(given, 'fastener_ultimate_shear_n', FORCE_N, ' N'),
        'has_safety_tether': _required_flag(given, 'has_safety_tether'),
        'overhead_walkway': _flag(given.get('overhead_walkway', DEFAULT_OVERHEAD_WALKWAY),
                                  'payload.overhead_walkway')}
    if inputs['top_fastener_count'] > inputs['total_fastener_count']:
        raise MountingAdvisorError('payload.total_fastener_count: must be at least top_fastener_count')
    known = FASTENER_CAPACITY_N[inputs['substrate']]
    if inputs['fastener_size'] is not None:
        if type(inputs['fastener_size']) is not str or inputs['fastener_size'] not in known:
            raise MountingAdvisorError(
                f"payload.fastener_size: is not known for {inputs['substrate']}; known: {', '.join(known)}. For "
                'another fastener leave it out, and state both ultimate capacities of its maker', 'unknown_fastener')
    elif inputs['fastener_ultimate_pullout_n'] is None or inputs['fastener_ultimate_shear_n'] is None:
        raise MountingAdvisorError(
            'payload: without fastener_size, both fastener_ultimate_pullout_n and fastener_ultimate_shear_n are '
            'required; a capacity is never assumed', 'missing_field')
    return inputs


def _judge_tether(findings, mass, tether, overhead):
    if tether:
        level, message = 'pass', 'A safety tether is fitted.'
    elif not overhead or mass <= TETHER_WARN_KG:
        level, message = 'pass', ('There is no safety tether; it is demanded only above people and for a speaker of '
                                  f'more than {TETHER_WARN_KG:g} kg.')
        findings.advise('Fit a safety tether anyway; it is cheap and catches a failed bracket.')
    else:
        level = 'fail' if mass > TETHER_FAIL_KG else 'warn'
        message = f'A speaker of {mass:.10g} kg hangs above people without a safety tether.'
    findings.judge('safety_tether', level, message,
                   'Fit a rated steel safety tether to its own anchor in the structure, not to the bracket.')


def evaluate_wall_mount(payload):
    """evaluate_wall_mount(payload: dict) -> dict: the safety factors of the fasteners of a wall bracket.

    Required:

    * ``speaker_mass_kg``; ``cantilever_arm_m``, from the wall to the centre of gravity of speaker and bracket; and
      ``bolt_vertical_spacing_m``, from the top row of fasteners to the bottom row or contact.
    * ``top_fastener_count`` (from 1) and ``total_fastener_count`` (from 2, and at least the top ones).
    * ``substrate``: ``wood_stud``, ``concrete_cmu``, ``hollow_drywall`` or ``metal_stud``.
    * ``has_safety_tether``: true or false.

    Optional are ``bracket_mass_kg`` (1.5) and ``overhead_walkway`` (true: people can be below).

    The ultimate capacities per fastener are ``fastener_ultimate_pullout_n`` and ``fastener_ultimate_shear_n``. One that
    is not given comes from FASTENER_CAPACITY_N by ``substrate`` and ``fastener_size``. Without a size both are needed,
    and a size that is not in the table for the substrate is refused, also if both capacities are given. The report
    says for each capacity whether it is ``stated`` or from the ``lookup``.

    ``governing_safety_factor`` is the combined one, 1 / (Ft / pull-out + Fv / shear), which is never above the tension
    or the shear one. Below 5 it fails. From 5 to below 10 it warns if there is an overhead walkway, and else is only
    noted in the recommendations. A speaker above 3 kg on hollow drywall always fails, whatever the safety factor is.
    With an overhead walkway, a missing tether warns above 5 kg and fails above 15 kg of ``speaker_mass_kg``.
    """
    inputs, findings = _wall_inputs(payload), _Findings()
    (mass, bracket, arm, spacing, top_count, count, substrate, size, stated_pullout, stated_shear, tether,
     overhead) = inputs.values()
    lookup = FASTENER_CAPACITY_N[substrate][size] if size is not None else (None, None)
    pullout = lookup[0] if stated_pullout is None else stated_pullout
    shear = lookup[1] if stated_shear is None else stated_shear
    weight = (mass + bracket) * GRAVITY_M_S2
    tension_load = weight * arm / (spacing * top_count)
    shear_load = weight / count
    tension_factor, shear_factor = pullout / tension_load, shear / shear_load
    combined = 1 / (tension_load / pullout + shear_load / shear)
    governing = _tidy(min(combined, tension_factor, shear_factor))  # the combined one, but for rounding errors

    drywall = substrate == 'hollow_drywall'
    findings.judge('substrate', 'fail' if drywall and mass > MAX_DRYWALL_SPEAKER_KG else 'pass',
                   f'Hollow drywall must not carry a speaker of {mass:.10g} kg; the limit is '
                   f'{MAX_DRYWALL_SPEAKER_KG:g} kg, whatever the safety factor is.'
                   if drywall and mass > MAX_DRYWALL_SPEAKER_KG else
                   f'The substrate {substrate} is allowed for a speaker of {mass:.10g} kg.',
                   'Fasten the bracket to a wood stud, to solid blocking between studs, or to concrete or block.')
    stronger = ('Use larger lags or anchors in solid structure, more top fasteners, a taller bracket or a shorter arm, '
                'and check again.')
    message = (f'The governing safety factor is {_cut(governing)} (tension {_cut(tension_factor)}, shear '
               f'{_cut(shear_factor)}, combined by linear interaction)')
    if governing < MIN_SAFETY_FACTOR:
        level, message = 'fail', f'{message}, below the minimum of {MIN_SAFETY_FACTOR:g}.'
    elif governing < TARGET_SAFETY_FACTOR:
        level = 'warn' if overhead else 'pass'
        message += (f'; at least {TARGET_SAFETY_FACTOR:g} is recommended' + (' above people.' if overhead else '.'))
        stronger = f'Aim for a safety factor of {TARGET_SAFETY_FACTOR:g} or more. {stronger}'
        findings.advise(stronger)
    else:
        level, message = 'pass', message + '.'
    findings.judge('safety_factor', level, message, stronger)
    _judge_tether(findings, mass, tether, overhead)
    if stated_pullout is None or stated_shear is None:
        findings.advise('A capacity comes from a cautious table and not from the data of your fastener; check the '
                        "maker's ultimate loads for this wall and the depth of the thread.")

    return _report(
        'wall_mount', findings, total_mass_kg=_tidy(mass + bracket), total_weight_n=_tidy(weight),
        overturning_moment_nm=_tidy(weight * arm), tension_per_top_fastener_n=_tidy(tension_load),
        shear_per_fastener_n=_tidy(shear_load), pullout_capacity_n=pullout,
        pullout_capacity_source='lookup' if stated_pullout is None else 'stated', shear_capacity_n=shear,
        shear_capacity_source='lookup' if stated_shear is None else 'stated',
        tension_safety_factor=_tidy(tension_factor), shear_safety_factor=_tidy(shear_factor),
        combined_safety_factor=governing, governing_safety_factor=governing, minimum_safety_factor=MIN_SAFETY_FACTOR,
        target_safety_factor=TARGET_SAFETY_FACTOR, inputs=inputs)


# ---- ceiling mount -------------------------------------------------------------------------------
_CEILING_FIELDS = ('speaker_mass_kg', 'hardware_mass_kg', 'hang_point_count', 'bridle_angle_deg',
                   'point_ultimate_load_n', 'has_secondary_safety_cable', 'ceiling_height_m',
                   'speaker_bottom_height_m', 'garage_door_open_clearance_m')


def _ceiling_inputs(payload):
    """The validated payload with every field; giving it to the function again changes nothing."""
    _walk(payload, 'payload', MAX_INPUT_NODES)
    given = _object(payload, 'payload', _CEILING_FIELDS)
    inputs = {
        'speaker_mass_kg': _required_number(given, 'speaker_mass_kg', MASS_KG, ' kg'),
        'hardware_mass_kg': _required_number(given, 'hardware_mass_kg', EXTRA_MASS_KG, ' kg'),
        'hang_point_count': _required_count(given, 'hang_point_count', HANG_POINTS),
        'bridle_angle_deg': _required_number(given, 'bridle_angle_deg', (0.0, BRIDLE_LIMIT_DEG), ' degrees'),
        'point_ultimate_load_n': _required_number(given, 'point_ultimate_load_n', FORCE_N, ' N'),
        'has_secondary_safety_cable': _required_flag(given, 'has_secondary_safety_cable'),
        'ceiling_height_m': _required_number(given, 'ceiling_height_m', LENGTH_M, ' m'),
        'speaker_bottom_height_m': _required_number(given, 'speaker_bottom_height_m', LENGTH_M, ' m'),
        'garage_door_open_clearance_m': _optional_number(given, 'garage_door_open_clearance_m', CLEARANCE_M, ' m')}
    if inputs['bridle_angle_deg'] >= BRIDLE_LIMIT_DEG:
        raise MountingAdvisorError(f'payload.bridle_angle_deg: must be below {BRIDLE_LIMIT_DEG:g} degrees from the '
                                   'vertical')
    if inputs['speaker_bottom_height_m'] >= inputs['ceiling_height_m']:
        raise MountingAdvisorError('payload.speaker_bottom_height_m: must be below ceiling_height_m')
    return inputs


def evaluate_ceiling_mount(payload):
    """evaluate_ceiling_mount(payload: dict) -> dict: the hang points and the clearances of a hung speaker.

    Required are ``speaker_mass_kg``, ``hardware_mass_kg`` (from 0), ``hang_point_count`` (from 1),
    ``bridle_angle_deg`` (of the slings from the vertical, from 0 to below 60), ``point_ultimate_load_n`` (of the
    weakest part of one point), ``has_secondary_safety_cable`` (true or false), ``ceiling_height_m`` and
    ``speaker_bottom_height_m`` (below the ceiling).

    Optional is ``garage_door_open_clearance_m``: from the speaker or its hardware to the open door, its tracks or the
    opener rail. Zero or a negative value is an overlap. Without it the check is ``skipped``.

    * A safety factor below 5 fails, and from 5 to below 10 warns.
    * A missing secondary safety cable always fails.
    * A door clearance of 0.05 m or less fails, and up to and with 0.15 m warns.
    * A bottom of the speaker below 2.1 m warns.
    """
    inputs, findings = _ceiling_inputs(payload), _Findings()
    mass, hardware, points, angle, ultimate, cable, _, bottom, door = inputs.values()
    weight = (mass + hardware) * GRAVITY_M_S2
    tension = weight / (points * math.cos(math.radians(angle)))
    factor = _tidy(ultimate / tension)

    message = f'The safety factor of each hang point is {_cut(factor)}'
    if factor < MIN_SAFETY_FACTOR:
        level, message = 'fail', f'{message}, below the minimum of {MIN_SAFETY_FACTOR:g}.'
    elif factor < TARGET_SAFETY_FACTOR:
        level, message = 'warn', f'{message}; at least {TARGET_SAFETY_FACTOR:g} is recommended above people.'
    else:
        level, message = 'pass', message + '.'
    findings.judge('safety_factor', level, message,
                   f'Aim for a safety factor of {TARGET_SAFETY_FACTOR:g} or more: use stronger rated points in the '
                   'joists, more points, or slings closer to the vertical.')
    findings.judge('secondary_safety_cable', 'pass' if cable else 'fail',
                   'A secondary safety cable is fitted.' if cable else
                   'There is no secondary safety cable; a speaker must never hang overhead without one.',
                   'Fit a rated steel safety cable with little slack to a separate structural point.')
    if door is None:
        findings.skip('garage_door_clearance', 'The clearance to the open garage door is not given.')
        findings.advise('Open the garage door fully and measure the clearance to its panels, tracks and opener rail.')
    else:
        message = f'The clearance to the open garage door is {door:.10g} m'
        if door <= DOOR_COLLISION_M:
            level, message = 'fail', f'{message}; at {DOOR_COLLISION_M:g} m or less the door can hit the speaker.'
        elif door <= DOOR_CLOSE_M:
            level, message = 'warn', f'{message}; more than {DOOR_CLOSE_M:g} m is recommended.'
        else:
            level, message = 'pass', message + '.'
        findings.judge('garage_door_clearance', level, message,
                       'Move the speaker away from the path of the door, and do not run the opener until it is clear.')
    low = bottom < MIN_HEAD_CLEARANCE_M
    findings.judge('head_clearance', 'warn' if low else 'pass',
                   f'The bottom of the speaker is {bottom:.10g} m above the floor'
                   + (f', below the recommended {MIN_HEAD_CLEARANCE_M:g} m.' if low else '.'),
                   'Raise the speaker, or keep people from walking below it.')

    return _report(
        'ceiling_mount', findings, total_mass_kg=_tidy(mass + hardware), total_weight_n=_tidy(weight),
        tension_per_point_n=_tidy(tension), point_capacity_n=ultimate, governing_safety_factor=factor,
        minimum_safety_factor=MIN_SAFETY_FACTOR, target_safety_factor=TARGET_SAFETY_FACTOR, inputs=inputs)


# ---- stand ---------------------------------------------------------------------------------------
_STAND_FIELDS = ('speaker_mass_kg', 'stand_mass_kg', 'speaker_cg_height_m', 'stand_cg_height_m', 'base_radius_m',
                 'base_type', 'lateral_bump_force_n')


def _stand_inputs(payload):
    """The validated payload with every field; giving it to the function again changes nothing."""
    _walk(payload, 'payload', MAX_INPUT_NODES)
    given = _object(payload, 'payload', _STAND_FIELDS)
    return {'speaker_mass_kg': _required_number(given, 'speaker_mass_kg', MASS_KG, ' kg'),
            'stand_mass_kg': _required_number(given, 'stand_mass_kg', MASS_KG, ' kg'),
            'speaker_cg_height_m': _required_number(given, 'speaker_cg_height_m', LENGTH_M, ' m'),
            'stand_cg_height_m': _required_number(given, 'stand_cg_height_m', CG_HEIGHT_M, ' m'),
            'base_radius_m': _required_number(given, 'base_radius_m', LENGTH_M, ' m'),
            'base_type': _choice(_required(given, 'base_type'), 'payload.base_type', tuple(LEVER_SHARE)),
            'lateral_bump_force_n': _number(given.get('lateral_bump_force_n', DEFAULT_BUMP_FORCE_N),
                                            'payload.lateral_bump_force_n', FORCE_N, ' N')}


def evaluate_stand_stability(payload):
    """evaluate_stand_stability(payload: dict) -> dict: how easily a speaker on a stand tips over.

    Required are ``speaker_mass_kg``, ``stand_mass_kg``, ``speaker_cg_height_m`` and ``stand_cg_height_m`` (from 0),
    both above the floor, ``base_type`` and ``base_radius_m``, which means:

    * ``tripod``: from the centre to a foot. The lever arm is half of it.
    * ``round_plate``: the radius of the plate, which is the lever arm.
    * ``square_plate``: HALF THE SIDE of the plate, from the centre to the middle of an edge, not to a corner. It is
      the lever arm.

    Optional is ``lateral_bump_force_n`` (45), a sideways push at the centre of gravity of the speaker.

    A tip-over safety factor below 1.5 fails, and from 1.5 to below 2.5 warns. A static tilt angle below 10 degrees
    warns.
    """
    inputs, findings = _stand_inputs(payload), _Findings()
    mass, stand, height, stand_height, radius, base, force = inputs.values()
    weight = (mass + stand) * GRAVITY_M_S2
    centre = (mass * height + stand * stand_height) / (mass + stand)
    lever = LEVER_SHARE[base] * radius
    tilt = _tidy(math.degrees(math.atan(lever / centre)))
    resisting, overturning = weight * lever, force * height
    factor = _tidy(resisting / overturning)

    steadier = 'Use a wider base, lower the speaker, or put ballast on the base. Keep people and cables clear of it.'
    message = f'The safety factor against tipping by a push of {force:.10g} N is {_cut(factor)}'
    if factor < MIN_TIP_FACTOR:
        level, message = 'fail', f'{message}, below the minimum of {MIN_TIP_FACTOR:g}.'
    elif factor < TARGET_TIP_FACTOR:
        level, message = 'warn', f'{message}; at least {TARGET_TIP_FACTOR:g} is recommended.'
    else:
        level, message = 'pass', message + '.'
    findings.judge('tip_over', level, message, steadier)
    shaky = tilt < MIN_TILT_DEG
    findings.judge('static_tilt', 'warn' if shaky else 'pass',
                   f'The stand tips over by itself when tilted by {_cut(tilt)} degrees'
                   + (f'; at least {MIN_TILT_DEG:g} is recommended.' if shaky else '.'), steadier)

    return _report(
        'stand_stability', findings, total_mass_kg=_tidy(mass + stand), total_weight_n=_tidy(weight),
        combined_cg_height_m=_tidy(centre), effective_lever_arm_m=_tidy(lever), static_tilt_angle_deg=tilt,
        resisting_moment_nm=_tidy(resisting), overturning_moment_nm=_tidy(overturning), tip_over_safety_factor=factor,
        minimum_safety_factor=MIN_TIP_FACTOR, target_safety_factor=TARGET_TIP_FACTOR, inputs=inputs)


# ---- audit ---------------------------------------------------------------------------------------
_FUNCTIONS = {'evaluate_wall_mount': evaluate_wall_mount, 'evaluate_ceiling_mount': evaluate_ceiling_mount,
              'evaluate_stand_stability': evaluate_stand_stability}
_FLAGS = ('applied', 'live_sound_changed')
_STRUCTURE_FIELDS = ('schema_version', 'kind', 'inputs', 'safety_note')
_VERDICT_FIELDS = ('ok', 'status', 'checks', 'recommendations', 'warnings', 'violations')
_REDO = 'Do not use this result; make a new one from the inputs.'


def _listed(texts, level, advice):
    """The troubles for one check, cut to the first few."""
    found = [(level, text, advice) for text in texts[:MAX_LISTED]]
    if len(texts) > MAX_LISTED:
        found.append((level, f'{len(texts) - MAX_LISTED} more of this kind.', advice))
    return found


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
    elif type(expected) in (int, float):    # JSON writers can turn 5.0 into 5; a bool is never a number
        if type(claimed) not in (int, float) or claimed != expected:
            yield f'{path}: does not match the recomputed {expected:.10g}.'
    elif type(claimed) is not type(expected) or claimed != expected:
        yield f'{path}: does not match what the inputs give.'


def _audit(inputs, result, findings, facts):
    # The result comes first and may hold a NaN here, so that its flags are checked whatever the inputs are. A NaN
    # equals nothing, so the comparison below refuses it.
    nodes = _walk(result, 'result', MAX_NODES, finite=False)
    if type(result) is not dict or not result:
        raise MountingAdvisorError('the result: must be an object from one of the functions of this module')
    findings.add('read_only', _listed(
        [f'{path[:200]}: must be false; this advisor never changes anything.'
         for path in [*(f'result.{flag}' for flag in _FLAGS if flag not in result),
                      *(path for path, key, value in nodes if key in _FLAGS and value is not False)]],
        'fail', 'Find out what was changed, and check the mount by hand.'),
        'The result states that nothing was applied.')

    _walk(inputs, 'inputs', MAX_INPUT_NODES)
    given = _object(inputs, 'inputs', ('function', 'payload'))
    function = _choice(_required(given, 'function', 'inputs'), 'inputs.function', tuple(_FUNCTIONS))
    payload = _required(given, 'payload', 'inputs')
    if type(payload) is not dict:
        raise MountingAdvisorError('inputs.payload: must be an object')
    facts['audited_function'] = function
    expected = _FUNCTIONS[function](payload)
    facts['recomputed_ok'], facts['recomputed_status'] = expected['ok'], expected['status']

    texts = {'structure': [], 'figures': [], 'verdict': []}
    if any(key not in expected for key in result):
        texts['structure'].append('result: has an unknown field.')
    for key, value in expected.items():
        if key in _FLAGS:
            continue
        name = 'structure' if key in _STRUCTURE_FIELDS else 'verdict' if key in _VERDICT_FIELDS else 'figures'
        texts[name] += _differences(value, result[key], key) if key in result else [f'{key}: is missing.']
    found = {name: _listed(items, 'fail', _REDO) for name, items in texts.items()}
    # A stated risk is an honest result, so it is passed on as a warning.
    found['verdict'] += [('warn', f'Stated risk: {text}', None)
                         for text in (*expected['violations'], *expected['warnings'])]
    for name, message in (('structure', 'The result is complete and belongs to its inputs.'),
                          ('figures', 'The figures agree with the inputs.'),
                          ('verdict', 'The verdict and the advice agree with the inputs.')):
        findings.add(name, found[name], message)
    for advice in expected['recommendations']:
        findings.advise(advice)


def audit_mounting_plan(inputs, result):
    """audit_mounting_plan(inputs: dict, result: dict) -> dict: check a result of this module against its inputs.

    ``inputs`` is {``function``: the name of the function that made the result, ``payload``: what was given to it},
    and ``result`` is what it returned. The whole result is worked out again. A field that is missing, unknown or
    different fails, and so does anything that says that something was applied. A boolean never counts as a number.

    ``ok`` says that the result is genuine, **not** that the mount is safe: an honest result that reports a mount that
    fails is ``ok`` with warnings. ``recomputed_ok`` and ``recomputed_status`` are those of the mount itself, or None
    if they could not be worked out.

    This never raises: what cannot be read is an error, and the checks that could not be made are ``skipped``. The
    check ``read_only`` is made even if the inputs are refused, as long as the result itself can be read.
    ``errors`` and ``violations`` have the same content; the latter is the name in the other reports.
    """
    findings = _Findings()
    facts = {'audited_function': None, 'recomputed_ok': None, 'recomputed_status': None}
    try:
        _audit(inputs, result, findings, facts)
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        reason = (error.message if isinstance(error, MountingAdvisorError)
                  else f'the result could not be read completely ({type(error).__name__})')
        done = {check['name'] for check in findings.checks}
        if 'structure' in done:             # a check broke off halfway; start again with the reason alone
            findings, done = _Findings(), set()
        findings.add('structure', [('fail', reason, _REDO)], '')
        for name in AUDIT_CHECKS[1:]:
            if name not in done:
                findings.skip(name, 'The result could not be evaluated.')
    findings.checks.sort(key=lambda check: AUDIT_CHECKS.index(check['name']))
    return _report('audit', findings, errors=list(findings.violations), **facts)
