"""Acoustic diffuser designer and audit advisor: 1D QRD and 2D skyline panels (stdlib only).

``design_qrd_diffuser`` works out a 1D quadratic residue diffuser: wells of different depths between thin fins.
``design_skyline_diffuser`` works out a 2D skyline diffuser: square blocks of different heights on a backing board.
``audit_diffuser_plan`` checks a result of these two against its inputs and never raises.

Every function takes one dict. ``None`` stands for a value that is not given, and an unknown field is refused.

Both, with the prime N = ``order_n``, f0 = ``design_frequency_hz`` and the speed of sound c:

* c is ``speed_of_sound_m_s`` (343), or 331.3 * sqrt(1 + T / 273.15) for ``temperature_c``.
* One step of depth or height is c / (2 * N * f0), and a residue s gives s steps.
* The upper limit is c / (2 * width) of one well or block: above it the width is more than half a wavelength.
* The listener should be at least 3 wavelengths of f0 away: 3 * c / f0.

QRD: s = n^2 mod N for n = 0 .. N - 1, repeated ``periods`` times.

* A fin stands on each side of every well, and neighbours share one: wells + 1 fins.
* Panel width = wells * well width + fins * fin thickness. Panel depth = deepest well + back.
* The band is taken from 0.5 * f0 to the upper limit.
* Volume of the material: back + fins + two end caps, which cover the ends of wells and back.

Skyline: s = (i^2 + j^2) mod N for i, j = 0 .. N - 1. A residue of 0 needs no block.

* The band is taken from f0 to the upper limit.
* The blocks are cut from square stock; the length that is needed is the sum of all heights, without the saw kerf.

Weight = volume * density. It leaves out what the volume leaves out: the floors of the shallow wells and what holds them
up, frame, glue, screws and paint. The finished panel is heavier, so weigh it before it is mounted.

This is ideal theory: hard and tight surfaces, fins that are thin and wells that are narrow against the wavelength, and
plane waves. Not judged: absorption in narrow wells, the lobes of repeated periods, the frequency N * f0 and its
multiples, where all depths are whole half wavelengths and the panel reflects like a flat one, and the strength of
fasteners, wall and ceiling.

Read-only: nothing here reads a sensor, plays sound, writes a file, uses the network or applies a setting. The values
are taken as stated; the figures are for planning and do not replace a measurement of the finished panel in the room.
"""
import json
import math

SCHEMA_VERSION = 1
SEVERITIES = ('ok', 'warn', 'action_required')
VERDICTS = {'ok': 'suitable', 'warn': 'improve', 'action_required': 'do_not_use_as_is'}
QRD_ORDERS, SKYLINE_ORDERS = (7, 11, 13, 17, 19, 23), (5, 7, 11, 13)
MOUNTINGS = ('wall', 'ceiling')
MATERIAL_KG_M3 = {'plywood': 600.0, 'mdf': 750.0, 'pine': 450.0, 'oak': 700.0, 'birch_plywood': 680.0}

# Limits of the input values.
DESIGN_HZ, WIDTH_M, PERIODS = (50.0, 10_000.0), (0.005, 0.5), (1, 10)
SOUND_M_S, TEMPERATURE_C = (300.0, 380.0), (-20.0, 60.0)
FIN_M, CAP_M, BOARD_M, HEIGHT_M = (0.0, 0.05), (0.0, 0.05), (0.003, 0.05), (0.1, 4.0)
DENSITY_KG_M3, DISTANCE_M, LOAD_KG = (100.0, 2000.0), (0.1, 50.0), (0.5, 100.0)

# Defaults.
DEFAULT_SOUND_M_S, DEFAULT_MATERIAL, DEFAULT_MOUNTING = 343.0, 'plywood', 'wall'
DEFAULT_FIN_M, DEFAULT_BACK_M, DEFAULT_CAP_M, DEFAULT_HEIGHT_M = 0.006, 0.012, 0.012, 1.2
DEFAULT_BACKING_M = 0.018
DEFAULT_DRYWALL_KG, DEFAULT_CEILING_KG = 10.0, 5.0

# Physics.
SOUND_0C_M_S, KELVIN = 331.3, 273.15

# Judgements.
QRD_LOW_RATIO, SKYLINE_LOW_RATIO = 0.5, 1.0  # start of the band / design frequency
MIN_DISTANCE_WAVELENGTHS = 3.0
HEAVY_OVERHEAD_KG = 50.0

RELATIVE_TOLERANCE = 1e-9                   # for a number that went through JSON
MAX_DEPTH, MAX_INPUT_NODES, MAX_NODES, MAX_TEXT, MAX_KEY = 12, 1000, 4000, 8192, 64
MAX_INT_BITS, MAX_BYTES = 64, 1024 * 1024
MAX_LISTED = 5                              # per check

AUDIT_CHECKS = ('structure', 'read_only', 'figures', 'verdict')
SAFETY_NOTE = ('Read-only: nothing was changed and no sound was played. This judges stated values only. Weigh the '
               'finished panel, fasten it to the framing with hardware rated for several times that weight, and never '
               'hang a panel over people on drywall anchors or glue alone.')


class DiffuserAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a DiffuserAdvisorError."""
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
                raise DiffuserAdvisorError(f'{name}: is nested deeper than {MAX_DEPTH} levels', 'too_large')
            if len(found) + len(stack) + len(value) > max_nodes:
                raise DiffuserAdvisorError(f'{name}: has more than {max_nodes} values', 'too_large')
            if type(value) is dict:
                for field, item in value.items():
                    if type(field) is not str or len(field) > MAX_KEY or not field.isprintable():
                        raise DiffuserAdvisorError(f'{name}: has a field name that is no short text')
                    stack.append((f'{path}.{field}', field, item, depth + 1))
            else:
                stack.extend((f'{path}[{index}]', key, item, depth + 1) for index, item in enumerate(value))
        elif type(value) is str:
            if len(value) > MAX_TEXT:
                raise DiffuserAdvisorError(f'{name}: has a text of more than {MAX_TEXT} characters', 'too_large')
        elif type(value) is float:
            if not math.isfinite(value):
                raise DiffuserAdvisorError(f'{path}: is a NaN or an infinity')
        elif type(value) is int:
            if value.bit_length() > MAX_INT_BITS:
                raise DiffuserAdvisorError(f'{path}: is a number of more than {MAX_INT_BITS} bits', 'too_large')
        elif value is not None and type(value) is not bool:
            raise DiffuserAdvisorError(f'{path}: is not plain JSON')
    if len(json.dumps(root)) > MAX_BYTES:   # the walk has bounded the work; the output is ASCII
        raise DiffuserAdvisorError(f'{name}: is larger than {MAX_BYTES} bytes', 'too_large')
    return found


def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise DiffuserAdvisorError(f'{field}: must be a number from {limits[0]:.10g} to {limits[1]:.10g}{unit}')
    return float(value) + 0.0  # no -0.0


def _count(value, field, limits):
    if type(value) is not int or not limits[0] <= value <= limits[1]:
        raise DiffuserAdvisorError(f'{field}: must be a whole number from {limits[0]} to {limits[1]}')
    return value


def _boolean(value, field):
    if type(value) is not bool:
        raise DiffuserAdvisorError(f'{field}: must be true or false')
    return value


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise DiffuserAdvisorError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _object(value, field, allowed):
    """The given values of a dict. None stands for a value that is not known; an unknown name is refused."""
    if not isinstance(value, dict):
        raise DiffuserAdvisorError(f'{field}: must be an object')
    for key in value:
        if key not in allowed:
            raise DiffuserAdvisorError(f"{field}.{key[:40]}: unknown field; allowed: {', '.join(allowed)}",
                                       'unknown_field')
    return {key: item for key, item in value.items() if item is not None}


def _required(given, name, field):
    if name not in given:
        raise DiffuserAdvisorError(f'{field}.{name}: is required', 'missing_field')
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
_COMMON_FIELDS = ('speed_of_sound_m_s', 'temperature_c', 'material', 'material_density_kg_m3', 'listener_distance_m',
                  'mounting', 'joist_lag_bolts', 'drywall_anchor_limit_kg', 'ceiling_unsupported_limit_kg')


def _order(given, allowed):
    value = _required(given, 'order_n', 'payload')
    if type(value) is not int or value not in allowed:
        raise DiffuserAdvisorError('payload.order_n: must be a whole prime number, one of '
                                   f"{', '.join(map(str, allowed))}")
    return value


def _required_number(given, name, limits, unit):
    return _number(_required(given, name, 'payload'), f'payload.{name}', limits, unit)


def _common_inputs(given):
    """The validated fields that both designs have. Of two that exclude each other, the one not in use is None."""
    for pair in (('speed_of_sound_m_s', 'temperature_c'), ('material', 'material_density_kg_m3')):
        if all(name in given for name in pair):
            raise DiffuserAdvisorError(f'payload: only one of {pair[0]} and {pair[1]} may be given',
                                       'conflicting_fields')
    return {'speed_of_sound_m_s': _optional_number(given, 'speed_of_sound_m_s', SOUND_M_S, ' m/s', default=None
                                                   if 'temperature_c' in given else DEFAULT_SOUND_M_S),
            'temperature_c': _optional_number(given, 'temperature_c', TEMPERATURE_C, ' C'),
            'material': (None if 'material_density_kg_m3' in given else
                         _choice(given.get('material', DEFAULT_MATERIAL), 'payload.material', tuple(MATERIAL_KG_M3))),
            'material_density_kg_m3': _optional_number(given, 'material_density_kg_m3', DENSITY_KG_M3, ' kg/m3'),
            'listener_distance_m': _optional_number(given, 'listener_distance_m', DISTANCE_M, ' m'),
            'mounting': _choice(given.get('mounting', DEFAULT_MOUNTING), 'payload.mounting', MOUNTINGS),
            'joist_lag_bolts': _boolean(given.get('joist_lag_bolts', False), 'payload.joist_lag_bolts'),
            'drywall_anchor_limit_kg': _optional_number(given, 'drywall_anchor_limit_kg', LOAD_KG, ' kg',
                                                        default=DEFAULT_DRYWALL_KG),
            'ceiling_unsupported_limit_kg': _optional_number(given, 'ceiling_unsupported_limit_kg', LOAD_KG, ' kg',
                                                             default=DEFAULT_CEILING_KG)}


def _speed_of_sound(inputs):
    temperature = inputs['temperature_c']
    return (inputs['speed_of_sound_m_s'] if temperature is None
            else SOUND_0C_M_S * math.sqrt(1 + temperature / KELVIN))


def _density(inputs):
    density = inputs['material_density_kg_m3']
    return MATERIAL_KG_M3[inputs['material']] if density is None else density


def _judge_band(low, high, design, part, findings, flags, warn_below_design=False):
    found = []
    if high <= low:
        flags.append('band_inverted')
        found.append(('fail', f'The {part}s are too wide for this design frequency: they work up to {high:.1f} Hz '
                      f'only, and the band would start at {low:.1f} Hz.',
                      f'Use narrower {part}s, or a lower design frequency.'))
    if warn_below_design and high < design:
        flags.append('upper_limit_below_design')
        found.append(('warn', f'The upper limit of {high:.1f} Hz is below the design frequency of {design:g} Hz.',
                      f'Use narrower {part}s, or a lower design frequency.'))
    findings.add('diffusion_band', found, f'The panel diffuses from about {low:.1f} Hz to {high:.1f} Hz.')


def _judge_distance(distance, needed, findings, flags):
    if distance is None:
        findings.skip('listening_distance', f'The distance of the listener is not known; at least {needed:.2f} m are '
                      'needed.')
        findings.advise('Give listener_distance_m to check whether the listener is far enough away.')
        return
    near = distance < needed
    if near:
        flags.append('near_field_lobing_risk')
    findings.judge('listening_distance', 'warn' if near else 'pass', f'The listener is {distance:g} m away; at least '
                   f'{needed:.2f} m are needed for an even sound field.',
                   'Move the panel or the listener further away, use a higher design frequency, or use absorption '
                   'there instead.')


def _judge_mounting(inputs, weight, findings, flags):
    """The two mounting fields of the report. Each says the same as the flag of its name."""
    ceiling, framed = inputs['mounting'] == 'ceiling', inputs['joist_lag_bolts']
    limit = inputs['ceiling_unsupported_limit_kg' if ceiling else 'drywall_anchor_limit_kg']
    over = not framed and weight > limit
    if over and ceiling:
        flags.append('ceiling_mounting_unsafe')
        findings.judge('mounting', 'fail', f'The panel weighs about {weight:.1f} kg, and without bolts into the joists '
                       f'no more than {limit:g} kg may hang from the ceiling: it could fall on people.',
                       'Fasten the panel to the ceiling joists with lag bolts and add a safety cable, or put it on a '
                       'wall.')
    elif over:
        flags.append('stud_mounting_required')
        findings.judge('mounting', 'warn', f'The panel weighs about {weight:.1f} kg, more than the {limit:g} kg that '
                       'drywall anchors may carry.', 'Screw the panel or a French cleat into the wall studs.')
    elif ceiling and weight > HEAVY_OVERHEAD_KG:
        flags.append('heavy_overhead_panel')
        findings.judge('mounting', 'warn', f'The panel weighs about {weight:.1f} kg, which is a lot overhead; more '
                       f'than {HEAVY_OVERHEAD_KG:g} kg need special care.',
                       'Split the panel into lighter ones, or have joists and fasteners checked by a professional.')
    else:
        findings.judge('mounting', 'pass', f'The panel weighs about {weight:.1f} kg and is '
                       + ('fastened to the framing.' if framed else f'within the limit of {limit:g} kg.'))
    if ceiling:
        findings.advise('Add a safety cable from the panel to a joist, whatever its weight is.')
    findings.advise('Weigh the finished panel before mounting it: the estimate leaves out frame, glue, screws and the '
                    'floors of shallow wells.')
    return {'stud_mounting_required': over and not ceiling, 'ceiling_mounting_unsafe': over and ceiling}


# ---- QRD -----------------------------------------------------------------------------------------
_QRD_FIELDS = ('order_n', 'design_frequency_hz', 'well_width_m', 'fin_thickness_m', 'periods', 'panel_height_m',
               'back_thickness_m', 'end_cap_thickness_m', *_COMMON_FIELDS)


def _qrd_inputs(payload):
    """The validated payload with every field; giving it to the function again changes nothing."""
    _walk(payload, 'payload', MAX_INPUT_NODES)
    given = _object(payload, 'payload', _QRD_FIELDS)
    return {'order_n': _order(given, QRD_ORDERS),
            'design_frequency_hz': _required_number(given, 'design_frequency_hz', DESIGN_HZ, ' Hz'),
            'well_width_m': _required_number(given, 'well_width_m', WIDTH_M, ' m'),
            'fin_thickness_m': _optional_number(given, 'fin_thickness_m', FIN_M, ' m', default=DEFAULT_FIN_M),
            'periods': _count(given.get('periods', 1), 'payload.periods', PERIODS),
            'panel_height_m': _optional_number(given, 'panel_height_m', HEIGHT_M, ' m', default=DEFAULT_HEIGHT_M),
            'back_thickness_m': _optional_number(given, 'back_thickness_m', BOARD_M, ' m', default=DEFAULT_BACK_M),
            'end_cap_thickness_m': _optional_number(given, 'end_cap_thickness_m', CAP_M, ' m', default=DEFAULT_CAP_M),
            **_common_inputs(given)}


def design_qrd_diffuser(payload):
    """A 1D quadratic residue diffuser with its cut list, weight and mounting.

    Required are ``order_n`` (7, 11, 13, 17, 19 or 23), ``design_frequency_hz`` and ``well_width_m``. Optional are:

    * ``periods`` (1), ``fin_thickness_m`` (0.006), ``panel_height_m`` (1.2), ``back_thickness_m`` (0.012) and
      ``end_cap_thickness_m`` (0.012; 0 for no end caps).
    * ``speed_of_sound_m_s`` (343) or ``temperature_c``.
    * ``material`` (``plywood``, ``mdf``, ``pine``, ``oak`` or ``birch_plywood``) or ``material_density_kg_m3``.
    * ``listener_distance_m``, ``mounting`` (``wall`` or ``ceiling``) and ``joist_lag_bolts`` (false), which says that
      the panel is bolted to studs or joists.
    * ``drywall_anchor_limit_kg`` (10) and ``ceiling_unsupported_limit_kg`` (5): the most that may hang without that.

    ``flags`` may have:

    * ``band_inverted``: the wells are so wide that no band is left.
    * ``ceiling_mounting_unsafe``: too heavy for a ceiling without bolts into the joists.
    * ``upper_limit_below_design``: the wells are too wide to reach the design frequency.
    * ``near_field_lobing_risk``: the listener is too close.
    * ``stud_mounting_required``: too heavy for drywall anchors.
    * ``heavy_overhead_panel``: more than 50 kg on a ceiling, even if that is within the limits.

    The first two make ``ok`` false, the others are warnings. The figures are worked out in any case.
    """
    inputs, findings, flags = _qrd_inputs(payload), _Findings(), []
    order, design, well_width, fin, periods, height, back, cap = (inputs[name] for name in (
        'order_n', 'design_frequency_hz', 'well_width_m', 'fin_thickness_m', 'periods', 'panel_height_m',
        'back_thickness_m', 'end_cap_thickness_m'))
    speed, density = _speed_of_sound(inputs), _density(inputs)
    sequence = [n * n % order for n in range(order)] * periods
    wells, fins, step = len(sequence), len(sequence) + 1, speed / (2 * order * design)
    deepest = max(sequence) * step
    width, depth = wells * well_width + fins * fin, deepest + back
    volume = width * height * back + fins * fin * deepest * height + 2 * width * depth * cap

    # The judgements use the rounded figures, so that they agree with what the report shows.
    low, high = _tidy(QRD_LOW_RATIO * design), _tidy(speed / (2 * well_width))
    distance, weight = _tidy(MIN_DISTANCE_WAVELENGTHS * speed / design), _tidy(volume * density)
    _judge_band(low, high, design, 'well', findings, flags, warn_below_design=True)
    _judge_distance(inputs['listener_distance_m'], distance, findings, flags)
    mounting = _judge_mounting(inputs, weight, findings, flags)

    cut_list = {'wells': [{'residue': residue, 'depth_m': _tidy(residue * step), 'count': sequence.count(residue)}
                          for residue in sorted(set(sequence))],
                'divider_fins': {'count': fins, 'depth_m': _tidy(deepest), 'height_m': height, 'thickness_m': fin},
                'back_panel': {'width_m': _tidy(width), 'height_m': height, 'thickness_m': back},
                'end_caps': {'count': 2 if cap > 0 else 0, 'width_m': _tidy(width), 'depth_m': _tidy(depth),
                             'thickness_m': cap}}
    return _judged_report(
        'qrd_diffuser', findings, flags=flags, order_n=order, periods=periods, design_frequency_hz=design,
        speed_of_sound_m_s=_tidy(speed), sequence=sequence, sequence_length=wells, well_count=wells, fin_count=fins,
        depth_step_m=_tidy(step), well_depths_m=[_tidy(residue * step) for residue in sequence],
        max_well_depth_m=_tidy(deepest), panel_width_m=_tidy(width), panel_height_m=height,
        panel_depth_m=_tidy(depth), upper_frequency_hz=high, diffusion_band_low_hz=low, diffusion_band_high_hz=high,
        min_listening_distance_m=distance, cut_list=cut_list, material_volume_m3=_tidy(volume),
        material_density_kg_m3=density, estimated_weight_kg=weight, **mounting, inputs=inputs)


# ---- skyline -------------------------------------------------------------------------------------
_SKYLINE_FIELDS = ('order_n', 'design_frequency_hz', 'block_width_m', 'backing_thickness_m', 'backing_density_kg_m3',
                   *_COMMON_FIELDS)


def _skyline_inputs(payload):
    """The validated payload with every field; giving it to the function again changes nothing."""
    _walk(payload, 'payload', MAX_INPUT_NODES)
    given = _object(payload, 'payload', _SKYLINE_FIELDS)
    return {'order_n': _order(given, SKYLINE_ORDERS),
            'design_frequency_hz': _required_number(given, 'design_frequency_hz', DESIGN_HZ, ' Hz'),
            'block_width_m': _required_number(given, 'block_width_m', WIDTH_M, ' m'),
            'backing_thickness_m': _optional_number(given, 'backing_thickness_m', BOARD_M, ' m',
                                                    default=DEFAULT_BACKING_M),
            'backing_density_kg_m3': _optional_number(given, 'backing_density_kg_m3', DENSITY_KG_M3, ' kg/m3'),
            **_common_inputs(given)}


def design_skyline_diffuser(payload):
    """A 2D skyline diffuser with its cut list, weight and mounting.

    Required are ``order_n`` (5, 7, 11 or 13), ``design_frequency_hz`` and ``block_width_m``. Optional are
    ``backing_thickness_m`` (0.018), ``backing_density_kg_m3`` (that of the blocks), and the fields for the speed of
    sound, material, listener and mounting of ``design_qrd_diffuser``.

    ``residue_matrix`` and ``height_matrix_m`` have one row for each i and one column for each j. ``blocks_present`` is
    the number of blocks to cut, as a residue of 0 is bare backing. ``total_lumber_length_m`` is the length of square
    stock with sides of ``stock_cross_section_m``.

    ``flags`` may have those of ``design_qrd_diffuser`` except ``upper_limit_below_design``: here the band starts at the
    design frequency, so blocks that are too wide to reach it are ``band_inverted``.
    """
    inputs, findings, flags = _skyline_inputs(payload), _Findings(), []
    order, design, block, backing = (inputs[name] for name in ('order_n', 'design_frequency_hz', 'block_width_m',
                                                               'backing_thickness_m'))
    speed, density, backing_density = _speed_of_sound(inputs), _density(inputs), inputs['backing_density_kg_m3']
    if backing_density is None:
        backing_density = density
    matrix = [[(i * i + j * j) % order for j in range(order)] for i in range(order)]
    residues = [residue for row in matrix for residue in row if residue > 0]
    side, step = order * block, speed / (2 * order * design)
    highest, length = max(residues) * step, sum(residues) * step
    block_volume, backing_volume = block ** 2 * length, side ** 2 * backing
    blocks_weight, backing_weight = block_volume * density, backing_volume * backing_density

    # The judgements use the rounded figures, so that they agree with what the report shows.
    low, high = _tidy(SKYLINE_LOW_RATIO * design), _tidy(speed / (2 * block))
    distance, weight = _tidy(MIN_DISTANCE_WAVELENGTHS * speed / design), _tidy(blocks_weight + backing_weight)
    _judge_band(low, high, design, 'block', findings, flags)
    _judge_distance(inputs['listener_distance_m'], distance, findings, flags)
    mounting = _judge_mounting(inputs, weight, findings, flags)

    cut_list = {'blocks': [{'residue': residue, 'height_m': _tidy(residue * step), 'count': residues.count(residue)}
                           for residue in sorted(set(residues))],
                'backing': {'width_m': _tidy(side), 'length_m': _tidy(side), 'thickness_m': backing}}
    return _judged_report(
        'skyline_diffuser', findings, flags=flags, order_n=order, design_frequency_hz=design,
        speed_of_sound_m_s=_tidy(speed), residue_matrix=matrix, height_step_m=_tidy(step),
        height_matrix_m=[[_tidy(residue * step) for residue in row] for row in matrix], block_count=order ** 2,
        blocks_present=len(residues), max_block_height_m=_tidy(highest), panel_width_m=_tidy(side),
        panel_length_m=_tidy(side), panel_depth_m=_tidy(highest + backing), footprint_m2=_tidy(side ** 2),
        upper_frequency_hz=high, diffusion_band_low_hz=low, diffusion_band_high_hz=high,
        min_listening_distance_m=distance, total_lumber_length_m=_tidy(length), stock_cross_section_m=block,
        cut_list=cut_list, block_volume_m3=_tidy(block_volume), backing_volume_m3=_tidy(backing_volume),
        material_density_kg_m3=density, backing_density_kg_m3=backing_density, blocks_weight_kg=_tidy(blocks_weight),
        backing_weight_kg=_tidy(backing_weight), estimated_weight_kg=weight, **mounting, inputs=inputs)


# ---- audit ---------------------------------------------------------------------------------------
_KINDS = {'qrd_diffuser': design_qrd_diffuser, 'skyline_diffuser': design_skyline_diffuser}
_FLAGS = ('applied', 'live_sound_changed')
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


def _hidden_risks(expected, claimed):
    """A claimed severity that is better than what the inputs give."""
    severity = claimed.get('severity')
    rank = SEVERITIES.index(severity) if isinstance(severity, str) and severity in SEVERITIES else -1
    if rank < SEVERITIES.index(expected['severity']):
        risks = ' '.join(expected['violations'] or expected['warnings'])
        yield f"the inputs give the severity {expected['severity']}, which the result does not state. {risks}".rstrip()


def _audit(payload, findings, facts):
    if type(payload) is not dict:
        raise DiffuserAdvisorError("the audit payload: must be an object with 'inputs' and 'result'")
    nodes = _walk(payload, 'payload', MAX_NODES)
    given = _object(payload, 'payload', ('inputs', 'result', 'function'))
    inputs, result = (_required(given, name, 'payload') for name in ('inputs', 'result'))
    if type(result) is not dict or not result:
        raise DiffuserAdvisorError('the result: must be an object from one of the functions of this module')
    findings.add('read_only', [
        ('fail', f'{path[:200]}: must be false; this advisor never changes anything.',
         'Find out what was changed, and go back to the last safe configuration.')
        for path in [*(f'payload.result.{flag}' for flag in _FLAGS if flag not in result),
                     *(path for path, key, value in nodes if key in _FLAGS and value is not False)]
    ][:MAX_LISTED], 'The result states that nothing was applied.')

    kind = _choice(result.get('kind'), 'kind', tuple(_KINDS))
    facts['audited_kind'] = kind
    if given.get('function', _KINDS[kind].__name__) != _KINDS[kind].__name__:
        raise DiffuserAdvisorError(f'payload.function: a result of the kind {kind} is from '
                                   f'{_KINDS[kind].__name__}')
    expected = _KINDS[kind](inputs)
    facts['recomputed_severity'], facts['recomputed_verdict'] = expected['severity'], expected['verdict']

    texts = {'structure': [], 'figures': [], 'verdict': list(_hidden_risks(expected, result))}
    if any(key not in expected for key in result):
        texts['structure'].append('result: has an unknown field.')
    for key, value in expected.items():
        if key in _FLAGS:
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


def audit_diffuser_plan(payload):
    """Check a result of ``design_qrd_diffuser`` or ``design_skyline_diffuser``.

    The payload is ``{'inputs': <the payload of that function>, 'result': <its result>}``, optionally with the name of
    the function as ``function``. The whole result is worked out again from ``inputs``. A field that is missing, unknown
    or different fails, and so does a result that says anywhere that something was applied.

    ``ok`` says that the result is genuine, **not** that the panel is safe: an honest result that refuses a heavy panel
    on a ceiling is ``ok`` with warnings. ``recomputed_severity`` and ``recomputed_verdict`` are those of the design
    itself, or None if they could not be worked out.

    This never raises: what cannot be read is a violation, and the checks that could not be made are ``skipped``.
    """
    findings = _Findings()
    facts = {'audited_kind': None, 'recomputed_severity': None, 'recomputed_verdict': None}
    try:
        _audit(payload, findings, facts)
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        reason = (error.message if isinstance(error, DiffuserAdvisorError)
                  else f'the result could not be read completely ({type(error).__name__})')
        done = {check['name'] for check in findings.checks}
        if 'structure' in done:             # a check broke off halfway; start again with the reason alone
            findings, done = _Findings(), set()
        findings.add('structure', [('fail', reason, _REDO)], '')
        for name in AUDIT_CHECKS[1:]:
            if name not in done:
                findings.skip(name, 'The result could not be evaluated.')
    findings.checks.sort(key=lambda check: AUDIT_CHECKS.index(check['name']))
    return _report('audit', findings, **facts)
