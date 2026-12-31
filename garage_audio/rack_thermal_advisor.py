"""Amplifier rack and cabinet thermal ventilation advisor (stdlib only).

``evaluate_rack_heat_load`` says how much heat the devices of a rack give off, and whether the bare cabinet can lose it.
``plan_cabinet_ventilation`` says how much air a cabinet needs, how warm it gets with the planned vents, fans and
filter, and whether that is safe. ``audit_rack_thermal_plan`` checks a result of these two against its inputs and never
raises.

Every function takes one dict. ``None`` stands for a value that is not given, and an unknown field is refused.

Heat of a device, times ``count``:

* Amplifiers: idle_w + rated_output_w * duty_cycle * (1 / efficiency - 1). The part that reaches the speakers is no heat
  in the rack. ``duty_cycle`` is the average output as a fraction of the rated one: 1/8 to 1/3 for music.
* Power supplies: idle_w + load_w * duty_cycle * (1 / efficiency - 1), ``load_w`` being the DC power delivered.
* Everything else turns all it draws into heat: idle_w + (load_w - idle_w) * duty_cycle.
* A measured ``heat_w`` of one device replaces the model.
* The efficiency counts at the average output, not at full power. A class AB output stage at the fraction d of its rated
  power reaches at best about pi / 4 * sqrt(d), which is 0.28 at 1/8. The default for class AB is therefore that limit
  at the duty cycle of the device, and never more than 0.55: about 0.278 at 1/8 and 0.45 at 1/3. A fixed 0.55 would
  state only about a third of the heat at music levels. A stated ``efficiency`` is taken as it is; a report that
  rests on one above the limit says so in its advice.

Cabinet:

* The surface is that of all six sides, or of a cube if only the volume is known, which is the smallest a box can have.
  Give ``cabinet_surface_m2`` instead if sides are blocked by a wall or a floor.
* The surface loses surface * h * rise. h covers natural convection and radiation: 5 W/m2K for sheet steel, 4 for wood
  and 3 for plastic, which are cautious values for still air.
* Air: CFM = 1.76 * W / rise in degrees C, the same as 3.16 * W / rise in degrees F, for air at sea level.
* A filter lets through this fraction of the free-air flow: none 1.00, coarse mesh 0.90, MERV 8 0.75, MERV 11 0.60 and
  HEPA 0.35. These are rules of thumb; the fan curve and the data sheet of the filter are better.

Layouts, all in the steady state and with the air well mixed:

* ``active_exhaust`` and ``push_pull``: rise = 1.76 * W / effective CFM. The surface is left out, on the safe side.
  Effective CFM = fan_cfm * fan_count * filter fraction. With ``push_pull``, ``fan_count`` is the number of fans of
  **one** side: the fans opposite move the same air again.
* ``sealed``: no airflow. rise = W / (surface * h).
* ``passive_vents``: rise = W / (surface * h + CFM / 1.76), CFM being that of the stack effect:
  Q = 0.6 * A * sqrt(2 * g * H * dT / T) in m3/s. A is half of ``vent_area_cm2``, one half being low for the intake and
  one high for the exhaust; H is 0.7 times the cabinet height, or 0.5 m; T is the ambient in K. dT is taken as 5 degrees
  C, or as the permitted rise if that is less, so that the flow is never overstated for a cabinet at its target. The
  filter fraction applies here as well. What is not known, surface or vents, counts as nothing.

Not judged: hot spots, dust, sunlight, altitude, a neighbour that is hot itself, and the ratings of the devices.

Read-only: nothing here reads a sensor, switches a fan, plays sound, writes a file, uses the network or applies a
setting. The values are taken as stated; the figures are for planning and do not replace a thermometer in the rack.
"""
import json
import math

SCHEMA_VERSION = 1
SEVERITIES = ('ok', 'warn', 'action_required')
VERDICTS = {'ok': 'suitable', 'warn': 'improve', 'action_required': 'do_not_use_as_is'}
AMPLIFIERS = ('amp_class_ab', 'amp_class_d', 'sub_plate_amp')
DEVICE_KINDS = ('amp_class_ab', 'amp_class_d', 'dsp_dac', 'sbc_host', 'sub_plate_amp', 'power_supply', 'custom')
SUB_CLASSES = ('class_ab', 'class_d')

# Limits of the input values.
MAX_DEVICES, DEVICE_COUNT, MAX_NAME = 64, (1, 32), 80
RATED_W, HEAT_W, TOTAL_HEAT_W = (0.001, 100_000.0), (0.0, 100_000.0), (0.0, 1e6)
DUTY_CYCLE, EFFICIENCY = (0.0, 1.0), (0.01, 0.99)
AMBIENT_C, AMBIENT_F, TARGET_C = (-20.0, 60.0), (-4.0, 140.0), (25.0, 50.0)
CABINET_MM, CABINET_L, CABINET_M2 = (10.0, 10_000.0), (0.1, 1e6), (0.001, 1000.0)
VENT_CM2, FAN_CFM, FAN_COUNT, FAN_DBA = (0.1, 100_000.0), (0.1, 100_000.0), (1, 64), (0.0, 120.0)

# Defaults.
DEFAULT_AMBIENT_C, DEFAULT_TARGET_C = 25.0, 45.0
DEFAULT_AMP_DUTY, DEFAULT_LOAD_DUTY = 0.125, 1.0
CLASS_EFFICIENCY, SUPPLY_EFFICIENCY = {'class_ab': 0.55, 'class_d': 0.85}, 0.85     # class AB: at most, see below
DEFAULT_IDLE_W = {'amp_class_ab': 15.0, 'amp_class_d': 8.0, 'sub_plate_amp': 10.0}     # 0 for the others

# Physics.
CFM_K_PER_W, M3H_PER_CFM = 1.76, 1.699
SURFACE_W_PER_M2K = {'steel_sheet': 5.0, 'wood': 4.0, 'plastic': 3.0}
FILTER_FACTORS = {'none': 1.0, 'coarse_mesh': 0.9, 'merv8': 0.75, 'merv11': 0.6, 'hepa': 0.35}
DENSE_FILTERS = ('merv11', 'hepa')
LAYOUTS = ('sealed', 'passive_vents', 'active_exhaust', 'push_pull')
ACTIVE_LAYOUTS = ('active_exhaust', 'push_pull')
VENT_DISCHARGE, GRAVITY, KELVIN = 0.6, 9.81, 273.15
STACK_FRACTION, DEFAULT_STACK_M, VENT_RISE_C = 0.7, 0.5, 5.0

# Judgements.
HARD_MAX_C = 50.0                           # no target may be higher, and no rack belongs in such a room
MAX_DENSITY_W_PER_L, MAX_FAN_DBA = 1.0, 35.0

RELATIVE_TOLERANCE = 1e-9                   # for a number that went through JSON
MAX_DEPTH, MAX_INPUT_NODES, MAX_NODES, MAX_TEXT, MAX_KEY = 12, 1000, 4000, 8192, 64
MAX_INT_BITS, MAX_BYTES = 64, 1024 * 1024
MAX_LISTED = 5                              # per check

AUDIT_CHECKS = ('structure', 'read_only', 'figures', 'verdict')
SAFETY_NOTE = ('Read-only: nothing was changed and no sound was played. This judges stated values only. Check the '
               'temperature in the closed rack with a thermometer, never cover the vents of a device, and leave mains '
               'wiring to an electrician.')


class RackThermalAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a RackThermalAdvisorError."""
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
                raise RackThermalAdvisorError(f'{name}: is nested deeper than {MAX_DEPTH} levels', 'too_large')
            if len(found) + len(stack) + len(value) > max_nodes:
                raise RackThermalAdvisorError(f'{name}: has more than {max_nodes} values', 'too_large')
            if type(value) is dict:
                for field, item in value.items():
                    if type(field) is not str or len(field) > MAX_KEY or not field.isprintable():
                        raise RackThermalAdvisorError(f'{name}: has a field name that is no short text')
                    stack.append((f'{path}.{field}', field, item, depth + 1))
            else:
                stack.extend((f'{path}[{index}]', key, item, depth + 1) for index, item in enumerate(value))
        elif type(value) is str:
            if len(value) > MAX_TEXT:
                raise RackThermalAdvisorError(f'{name}: has a text of more than {MAX_TEXT} characters', 'too_large')
        elif type(value) is float:
            if not math.isfinite(value):
                raise RackThermalAdvisorError(f'{path}: is a NaN or an infinity')
        elif type(value) is int:
            if value.bit_length() > MAX_INT_BITS:
                raise RackThermalAdvisorError(f'{path}: is a number of more than {MAX_INT_BITS} bits', 'too_large')
        elif value is not None and type(value) is not bool:
            raise RackThermalAdvisorError(f'{path}: is not plain JSON')
    if len(json.dumps(root)) > MAX_BYTES:   # the walk has bounded the work; the output is ASCII
        raise RackThermalAdvisorError(f'{name}: is larger than {MAX_BYTES} bytes', 'too_large')
    return found


def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise RackThermalAdvisorError(f'{field}: must be a number from {limits[0]:.10g} to {limits[1]:.10g}{unit}')
    return float(value) + 0.0  # no -0.0


def _count(value, field, limits):
    if type(value) is not int or not limits[0] <= value <= limits[1]:
        raise RackThermalAdvisorError(f'{field}: must be a whole number from {limits[0]} to {limits[1]}')
    return value


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise RackThermalAdvisorError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _label(value, field):
    if not isinstance(value, str) or not 1 <= len(value) <= MAX_NAME or not value.isprintable():
        raise RackThermalAdvisorError(f'{field}: must be a printable text of 1 to {MAX_NAME} characters')
    return value


def _object(value, field, allowed):
    """The given values of a dict. None stands for a value that is not known; an unknown name is refused."""
    if not isinstance(value, dict):
        raise RackThermalAdvisorError(f'{field}: must be an object')
    for key in value:
        if key not in allowed:
            raise RackThermalAdvisorError(f"{field}.{key[:40]}: unknown field; allowed: {', '.join(allowed)}",
                                          'unknown_field')
    return {key: item for key, item in value.items() if item is not None}


def _required(given, name, field):
    if name not in given:
        raise RackThermalAdvisorError(f'{field}.{name}: is required', 'missing_field')
    return given[name]


def _optional_number(given, name, limits, unit='', field='payload', default=None):
    return _number(given[name], f'{field}.{name}', limits, unit) if name in given else default


def _tidy(value, digits=6):
    return round(value, digits) + 0.0  # no -0.0


def _tidy_or_none(value):
    return None if value is None else _tidy(value)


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


# ---- devices -------------------------------------------------------------------------------------
_DEVICE_FIELDS = ('kind', 'name', 'count', 'sub_class', 'rated_output_w', 'load_w', 'idle_w', 'duty_cycle',
                  'efficiency', 'heat_w')


def _device_inputs(value, field):
    """One validated device with every field. The defaults of the model are filled in unless ``heat_w`` replaces it."""
    given = _object(value, field, _DEVICE_FIELDS)
    kind = _choice(_required(given, 'kind', field), f'{field}.kind', DEVICE_KINDS)
    amplifier = kind in AMPLIFIERS
    foreign = (('load_w',) if amplifier else ('rated_output_w',) if kind == 'power_supply'
               else ('rated_output_w', 'efficiency')) + (() if kind == 'sub_plate_amp' else ('sub_class',))
    for name in foreign:
        if name in given:
            raise RackThermalAdvisorError(f'{field}.{name}: does not apply to the kind {kind}')

    device = {'kind': kind, 'name': _label(given['name'], f'{field}.name') if 'name' in given else None,
              'count': _count(given.get('count', 1), f'{field}.count', DEVICE_COUNT),
              'sub_class': (_choice(given.get('sub_class', 'class_d'), f'{field}.sub_class', SUB_CLASSES)
                            if kind == 'sub_plate_amp' else None),
              'rated_output_w': _optional_number(given, 'rated_output_w', RATED_W, ' W', field),
              'load_w': _optional_number(given, 'load_w', HEAT_W, ' W', field),
              'idle_w': _optional_number(given, 'idle_w', HEAT_W, ' W', field),
              'duty_cycle': _optional_number(given, 'duty_cycle', DUTY_CYCLE, '', field),
              'efficiency': _optional_number(given, 'efficiency', EFFICIENCY, '', field),
              'heat_w': _optional_number(given, 'heat_w', HEAT_W, ' W', field)}
    if device['heat_w'] is not None:
        return device

    if amplifier:
        _required(given, 'rated_output_w', field)
        amp_class = device['sub_class'] or kind.removeprefix('amp_')
        duty = DEFAULT_AMP_DUTY if device['duty_cycle'] is None else device['duty_cycle']
        defaults = {'duty_cycle': duty, 'efficiency': _default_efficiency(amp_class, duty),
                    'idle_w': DEFAULT_IDLE_W[kind]}
    else:
        if device['idle_w'] is None:
            _required(given, 'load_w', field)
        supply = kind == 'power_supply'
        defaults = {'duty_cycle': DEFAULT_LOAD_DUTY, 'efficiency': SUPPLY_EFFICIENCY if supply else None,
                    'load_w': 0.0 if supply else device['idle_w'], 'idle_w': 0.0}
    for name, default in defaults.items():
        if device[name] is None:
            device[name] = default
    if not amplifier and not supply and device['load_w'] < device['idle_w']:
        raise RackThermalAdvisorError(f'{field}.load_w: must not be below idle_w')
    return device


def _class_ab_limit(duty_cycle):
    """The most that an ideal class B output stage reaches at this fraction of its rated power."""
    return math.pi / 4 * math.sqrt(duty_cycle)


def _default_efficiency(amp_class, duty_cycle):
    """The efficiency of an amplifier that states none. That of class AB falls with the output; it is rounded down."""
    efficiency = CLASS_EFFICIENCY[amp_class]
    if amp_class == 'class_ab':
        efficiency = min(efficiency, math.floor(_class_ab_limit(duty_cycle) * 1e6) / 1e6)
    return max(efficiency, EFFICIENCY[0])   # without output there are no losses to scale, whatever this is


def _devices_inputs(value):
    if not isinstance(value, (list, tuple)) or not 1 <= len(value) <= MAX_DEVICES:
        raise RackThermalAdvisorError(f'payload.devices: must be a list of 1 to {MAX_DEVICES} devices')
    return [_device_inputs(item, f'payload.devices[{index}]') for index, item in enumerate(value)]


def _heat(device):
    """The entry of one device in the breakdown; the powers are those of all ``count`` of them."""
    count, duty, efficiency = device['count'], device['duty_cycle'], device['efficiency']
    output = None
    if device['heat_w'] is not None:
        method, heat, duty, efficiency = 'measured', device['heat_w'], None, None
    elif efficiency is None:
        method = 'load_model'
        heat = device['idle_w'] + (device['load_w'] - device['idle_w']) * duty
    else:
        amplifier = device['kind'] in AMPLIFIERS
        method = 'amplifier_model' if amplifier else 'supply_loss_model'
        output = device['rated_output_w' if amplifier else 'load_w'] * duty
        heat = device['idle_w'] + output * (1 / efficiency - 1)
    return {'kind': device['kind'], 'name': device['name'], 'count': count,
            'output_w_avg': None if output is None else _tidy(count * output), 'heat_w': _tidy(count * heat),
            'efficiency': efficiency, 'duty_cycle': duty, 'method': method}


def _advise_devices(devices, findings):
    if any(device['heat_w'] is None and 'class_ab' in (device['sub_class'], device['kind'].removeprefix('amp_'))
           and device['efficiency'] > _class_ab_limit(device['duty_cycle']) for device in devices):
        findings.advise('The efficiency assumed for a class AB amplifier is higher than such an output '
                        'stage reaches at this average power, so its heat may be understated: measure it and give '
                        'heat_w, or give a lower efficiency (about 0.28 at 1/8 of the rated power).')


# ---- ambient and cabinet -------------------------------------------------------------------------
_AMBIENT_FIELDS = ('ambient_c', 'ambient_f')
_DIMENSIONS = ('cabinet_width_mm', 'cabinet_height_mm', 'cabinet_depth_mm')
_CABINET_FIELDS = (*_DIMENSIONS, 'cabinet_volume_l', 'cabinet_surface_m2', 'cabinet_material')


def _place_inputs(given):
    """The ambient and the cabinet fields, validated."""
    if all(name in given for name in _AMBIENT_FIELDS):
        raise RackThermalAdvisorError('payload: only one of ambient_c and ambient_f may be given')
    sides = [name for name in _DIMENSIONS if name in given]
    if sides and len(sides) != len(_DIMENSIONS):
        raise RackThermalAdvisorError(f"payload: {', '.join(_DIMENSIONS)} belong together", 'missing_field')
    if sides and 'cabinet_volume_l' in given:
        raise RackThermalAdvisorError('payload: give either the cabinet dimensions or cabinet_volume_l, not both')
    return {'ambient_c': _optional_number(given, 'ambient_c', AMBIENT_C, ' C',
                                          default=None if 'ambient_f' in given else DEFAULT_AMBIENT_C),
            'ambient_f': _optional_number(given, 'ambient_f', AMBIENT_F, ' F'),
            **{name: _optional_number(given, name, CABINET_MM, ' mm') for name in _DIMENSIONS},
            'cabinet_volume_l': _optional_number(given, 'cabinet_volume_l', CABINET_L, ' l'),
            'cabinet_surface_m2': _optional_number(given, 'cabinet_surface_m2', CABINET_M2, ' m2'),
            'cabinet_material': _choice(given.get('cabinet_material', 'steel_sheet'), 'payload.cabinet_material',
                                        tuple(SURFACE_W_PER_M2K))}


def _ambient(inputs):
    fahrenheit = inputs['ambient_f']
    return inputs['ambient_c'] if fahrenheit is None else (fahrenheit - 32) * 5 / 9


def _cabinet(inputs):
    """(volume in litres, surface in m2, surface conductance in W/K); None for what is not known."""
    volume, surface = inputs['cabinet_volume_l'], inputs['cabinet_surface_m2']
    if inputs['cabinet_width_mm'] is not None:
        width, height, depth = (inputs[name] / 1000 for name in _DIMENSIONS)
        volume = 1000 * width * height * depth
        surface = surface or 2 * (width * height + width * depth + height * depth)
    elif volume is not None:
        surface = surface or 6 * (volume / 1000) ** (2 / 3)
    return volume, surface, None if surface is None else surface * SURFACE_W_PER_M2K[inputs['cabinet_material']]


def _place(ambient, volume, surface):
    return {'ambient_c': _tidy(ambient), 'ambient_f': _tidy(ambient * 9 / 5 + 32),
            'cabinet_volume_l': _tidy_or_none(volume), 'cabinet_surface_m2': _tidy_or_none(surface)}


# ---- heat load -----------------------------------------------------------------------------------
_COOLER_PLACE = ('Move the rack to a cooler or air-conditioned place: air from this room cannot cool it '
                 'enough, whatever fans it has.')


def evaluate_rack_heat_load(payload):
    """How much heat the devices of a rack give off, and whether the closed cabinet loses it through its surface.

    Required is ``devices``, a list of 1 to 64 objects. Each has a ``kind`` and optionally ``name`` and ``count`` (1).

    * ``amp_class_ab``, ``amp_class_d`` and ``sub_plate_amp`` need ``rated_output_w``, all channels together. Optional
      are ``duty_cycle`` (0.125), ``efficiency`` (0.85 for class D; for class AB pi / 4 * sqrt(duty_cycle) and at most
      0.55, which is 0.278 at 0.125) and ``idle_w`` (15, 8 and 10 W).
      A ``sub_plate_amp`` may have the ``sub_class`` ``class_ab`` or ``class_d`` (``class_d``).
    * ``dsp_dac``, ``sbc_host``, ``custom`` and ``power_supply`` need ``load_w`` or ``idle_w``. ``duty_cycle`` is 1 and
      ``idle_w`` 0 unless given. A ``power_supply`` may have an ``efficiency`` (0.85).
    * ``heat_w``, the measured heat of one such device, replaces the model of any kind.

    Optional are ``ambient_c`` or ``ambient_f`` (25 degrees C), the cabinet as ``cabinet_width_mm``,
    ``cabinet_height_mm`` and ``cabinet_depth_mm`` or as ``cabinet_volume_l``, ``cabinet_surface_m2``, which replaces
    the calculated surface, and ``cabinet_material`` (``steel_sheet``).

    ``passive_capacity_w`` is the heat that the surface loses at 45 degrees C inside. It is None without a cabinet, and
    in a room that is as warm as that. ``cooling_needed`` is ``passive``, ``active`` or ``unknown``.

    ``flags`` may have ``ambient_too_hot`` (50 degrees C or more), ``passive_insufficient`` and ``high_heat_density``,
    which is a warning. ``ok`` is false if action is required; without a cabinet the result is a warning.
    """
    _walk(payload, 'payload', MAX_INPUT_NODES)
    given = _object(payload, 'payload', ('devices', *_AMBIENT_FIELDS, *_CABINET_FIELDS))
    inputs = {'devices': _devices_inputs(_required(given, 'devices', 'payload')), **_place_inputs(given)}
    findings, flags = _Findings(), []
    devices = [_heat(device) for device in inputs['devices']]
    total = _tidy(math.fsum(device['heat_w'] for device in devices))
    by_kind = {kind: _tidy(math.fsum(device['heat_w'] for device in devices if device['kind'] == kind))
               for kind in DEVICE_KINDS if any(device['kind'] == kind for device in devices)}
    ambient = _ambient(inputs)
    volume, surface, conductance = _cabinet(inputs)

    if ambient >= HARD_MAX_C:
        flags.append('ambient_too_hot')
        findings.judge('ambient', 'fail', f'The room has {ambient:.1f} C, and no rack may run at {HARD_MAX_C:g} C or '
                       'more.', _COOLER_PLACE)
    else:
        findings.judge('ambient', 'pass', f'The room has {ambient:.1f} C, below the hard limit of {HARD_MAX_C:g} C.')

    capacity, sufficient = None, None
    if ambient >= DEFAULT_TARGET_C:
        sufficient = False
        findings.judge('passive_cooling', 'fail', f'The room is not below {DEFAULT_TARGET_C:g} C, so the inside of the '
                       'cabinet cannot be either.', _COOLER_PLACE)
    elif conductance is None:
        findings.judge('passive_cooling', 'warn', f'The devices give off {total:.1f} W. Whether the '
                       'cabinet can lose that is unknown, as no cabinet was given.',
                       'Give the size of the cabinet, or plan its ventilation.')
    else:
        capacity = _tidy(conductance * (DEFAULT_TARGET_C - ambient))
        sufficient = capacity >= total
        findings.judge('passive_cooling', 'pass' if sufficient else 'fail',
                       f'The devices give off {total:.1f} W, and the closed cabinet loses up to {capacity:.1f} W at '
                       f'{DEFAULT_TARGET_C:g} C inside.', 'Ventilate the cabinet: plan vents or an exhaust '
                       'fan, or take devices out of it.')
    if sufficient is False:
        flags.append('passive_insufficient')

    density = None if volume is None else _tidy(total / volume)
    if density is None:
        findings.skip('heat_density', 'The volume of the cabinet is not known.')
    else:
        dense = density > MAX_DENSITY_W_PER_L
        if dense:
            flags.append('high_heat_density')
        findings.judge('heat_density', 'warn' if dense else 'pass', f'The cabinet has {density:.2f} W per litre; more '
                       f'than {MAX_DENSITY_W_PER_L:g} makes hot spots likely.',
                       'Leave a free rack unit above each amplifier, or use a larger cabinet.')
    _advise_devices(inputs['devices'], findings)
    if findings.status() == 'pass':
        findings.advise('The cabinet loses the heat without a fan. Keep its sides free, and check the temperature '
                        'after some hours of music.')
    return _judged_report(
        'rack_heat_load', findings, flags=flags, total_heat_w=total, devices=devices, heat_by_kind_w=by_kind,
        **_place(ambient, volume, surface), heat_density_w_per_l=density, passive_capacity_w=capacity,
        passive_sufficient=sufficient,
        cooling_needed='unknown' if sufficient is None else 'passive' if sufficient else 'active', inputs=inputs)


# ---- ventilation ---------------------------------------------------------------------------------
_PLAN_FIELDS = ('total_heat_w', 'devices', *_AMBIENT_FIELDS, 'target_max_internal_c', *_CABINET_FIELDS,
                'dust_filter_class', 'intake_exhaust_layout', 'vent_area_cm2', 'fan_cfm', 'fan_count', 'fan_dba_at_1m')


def _plan_inputs(payload):
    """The validated payload with every field; giving it to the function again changes nothing."""
    _walk(payload, 'payload', MAX_INPUT_NODES)
    given = _object(payload, 'payload', _PLAN_FIELDS)
    if ('total_heat_w' in given) == ('devices' in given):
        raise RackThermalAdvisorError('payload: exactly one of total_heat_w and devices is required',
                                      'invalid_argument' if 'devices' in given else 'missing_field')
    count = given.get('fan_count', 1 if 'fan_cfm' in given or 'fan_dba_at_1m' in given else None)
    return {'total_heat_w': _optional_number(given, 'total_heat_w', TOTAL_HEAT_W, ' W'),
            'devices': _devices_inputs(given['devices']) if 'devices' in given else None,
            **_place_inputs(given),
            'target_max_internal_c': _optional_number(given, 'target_max_internal_c', TARGET_C, ' C',
                                                      default=DEFAULT_TARGET_C),
            'dust_filter_class': _choice(given.get('dust_filter_class', 'none'), 'payload.dust_filter_class',
                                         tuple(FILTER_FACTORS)),
            'intake_exhaust_layout': _choice(given.get('intake_exhaust_layout', 'passive_vents'),
                                             'payload.intake_exhaust_layout', LAYOUTS),
            'vent_area_cm2': _optional_number(given, 'vent_area_cm2', VENT_CM2, ' cm2'),
            'fan_cfm': _optional_number(given, 'fan_cfm', FAN_CFM, ' CFM'),
            'fan_count': None if count is None else _count(count, 'payload.fan_count', FAN_COUNT),
            'fan_dba_at_1m': _optional_number(given, 'fan_dba_at_1m', FAN_DBA, ' dBA')}


def _free_airflow(inputs, ambient, allowed_rise):
    """The airflow in CFM before the filter, or None if it is not known."""
    layout = inputs['intake_exhaust_layout']
    if layout == 'sealed':
        return 0.0
    if layout in ACTIVE_LAYOUTS:
        return None if inputs['fan_cfm'] is None else inputs['fan_cfm'] * inputs['fan_count']
    if inputs['vent_area_cm2'] is None:
        return None
    height = inputs['cabinet_height_mm']
    stack = DEFAULT_STACK_M if height is None else STACK_FRACTION * height / 1000
    rise = min(VENT_RISE_C, allowed_rise) if allowed_rise > 0 else VENT_RISE_C
    speed = VENT_DISCHARGE * math.sqrt(2 * GRAVITY * stack * rise / (ambient + KELVIN))
    return inputs['vent_area_cm2'] / 2 * 1e-4 * speed * 3600 / M3H_PER_CFM


def plan_cabinet_ventilation(payload):
    """How much air a cabinet needs, and how warm it gets with the ventilation that is planned.

    Required is one of ``total_heat_w`` and ``devices``, as for ``evaluate_rack_heat_load``. Optional are the ambient
    and cabinet fields of that function, ``target_max_internal_c`` (45, at most 50), ``dust_filter_class`` (``none``),
    ``intake_exhaust_layout`` (``passive_vents``), ``vent_area_cm2`` (intake and exhaust together, for passive vents),
    ``fan_cfm`` (free-air, of one fan), ``fan_count`` (1; with ``push_pull`` the fans of one side) and
    ``fan_dba_at_1m``.

    ``required_cfm`` is the air that has to pass if it takes all the heat, and ``required_free_air_cfm`` the rating that
    fans need for that behind the filter. Both are None if the room is not cooler than the target. ``internal_c`` is
    None if it cannot be estimated. ``fan_noise_dba`` is the level of ``fan_count`` equal fans; with ``push_pull`` the
    fans opposite add up to 3 dB.

    ``flags`` may have:

    * ``ambient_exceeds_target``: the room is not cooler than the target.
    * ``insufficient_airflow``: less than ``required_cfm``, unless surface and vents together keep the target.
    * ``sealed_enclosure_overheat``: a sealed cabinet over the target, or one of unknown size.
    * ``thermal_shutdown_risk``: ``internal_c`` is over the target, which is never above 50 degrees C.
    * ``filter_choke_risk``: a MERV 11 or HEPA filter, or a filter that costs the airflow that was enough without it.
    * ``fan_noise_high``: more than 35 dBA at 1 m.

    The first four make ``ok`` false. The last two are only warnings: a filter that costs too much air also sets
    ``insufficient_airflow``. An airflow or a temperature that is not known is a warning, except in a sealed cabinet.
    """
    inputs, findings, flags = _plan_inputs(payload), _Findings(), []
    heat = inputs['total_heat_w']
    if heat is None:
        heat = math.fsum(_heat(device)['heat_w'] for device in inputs['devices'])
    ambient, target = _ambient(inputs), inputs['target_max_internal_c']
    layout, dust_filter = inputs['intake_exhaust_layout'], inputs['dust_filter_class']
    volume, surface, conductance = _cabinet(inputs)
    allowed, factor, active = target - ambient, FILTER_FACTORS[dust_filter], layout in ACTIVE_LAYOUTS

    # The judgements use the rounded figures, so that they agree with what the report shows.
    required = _tidy(CFM_K_PER_W * heat / allowed) if allowed > 0 else None
    rating = None if required is None else _tidy(required / factor)
    free = _free_airflow(inputs, ambient, allowed)
    effective = None if free is None else _tidy(free * factor)
    # W/K: fans are judged without the surface, and the rest by surface and vents together.
    watts_per_k = (0.0 if active or conductance is None else conductance) + (free or 0.0) * factor / CFM_K_PER_W
    internal = _tidy(ambient + heat / watts_per_k) if watts_per_k > 0 else None
    too_warm = internal is not None and internal > target
    short = (required is not None and effective is not None and effective < required
             and (active or internal is None or too_warm))
    choked = short and free * (1 + RELATIVE_TOLERANCE) >= required
    fan_advice = (_COOLER_PLACE if rating is None else
                  f'Use an exhaust fan high in the cabinet and an intake low in it, with a rating of at least '
                  f'{math.ceil(rating)} CFM in free air in total, and some reserve.')

    if required is None:
        flags.append('ambient_exceeds_target')
        findings.judge('ambient', 'fail', f'The room has {ambient:.1f} C and is not cooler than the '
                       f'target of {target:g} C: outside air cannot cool the cabinet to it.', _COOLER_PLACE)
    else:
        findings.judge('ambient', 'pass', f'The room has {ambient:.1f} C, which leaves a rise of {allowed:.1f} C.')

    if required is None:
        findings.skip('airflow', 'No airflow is enough in a room as warm as this.')
    elif effective is None:
        findings.judge('airflow', 'warn', f'{required:.1f} CFM are needed to carry {heat:.1f} W away; '
                       'the planned airflow is unknown.',
                       fan_advice if active else 'Give vent_area_cm2, the free area of all vents.')
    elif short:
        flags.append('insufficient_airflow')
        findings.judge('airflow', 'fail', f'{required:.1f} CFM are needed to carry {heat:.1f} W away, but only '
                       f'{effective:.1f} CFM pass.', fan_advice)
    else:
        findings.judge('airflow', 'pass', f'{effective:.1f} CFM pass; '
                       + (f'{required:.1f} CFM are needed.' if effective >= required else
                          'the surface of the cabinet loses the rest of the heat.'))

    if layout == 'sealed' and (internal is None or too_warm):
        flags.append('sealed_enclosure_overheat')
    if too_warm:
        flags.append('thermal_shutdown_risk')
    if internal is None:
        findings.judge('internal_temperature', 'fail' if layout == 'sealed' else 'warn',
                       'The temperature inside cannot be estimated without '
                       + ('the airflow of the fans.' if active else 'the size of the cabinet'
                          + ('; a sealed cabinet of unknown size counts as too hot.' if layout == 'sealed'
                             else ' or its vents.')),
                       'Give fan_cfm.' if active else 'Give the dimensions of the cabinet.')
    else:
        findings.judge('internal_temperature', 'fail' if too_warm else 'pass',
                       f'The inside settles at about {internal:.1f} C; the target is {target:g} C.', fan_advice)
    if too_warm or 'sealed_enclosure_overheat' in flags:
        if layout == 'sealed':
            findings.advise('Do not run amplifiers in this sealed cabinet: open it, add vents low and high, '
                            'or move them out of it.')
        elif layout == 'passive_vents':
            findings.advise('Add more free vent area, half of it low and half of it high in the cabinet.')

    if layout == 'sealed' or dust_filter == 'none':
        findings.judge('dust_filter', 'pass', 'No filter is in the way of the air.')
    else:
        choke = choked or dust_filter in DENSE_FILTERS
        if choke:
            flags.append('filter_choke_risk')
        findings.judge('dust_filter', 'warn' if choke else 'pass',
                       f'The {dust_filter} filter lets about {100 * factor:.0f} % of the free airflow '
                       'through, and less as it clogs.',
                       'Use a coarser filter, or a larger one with stronger fans, and clean it often.')

    unused = [name for name, idle in (('vent_area_cm2', layout != 'passive_vents'), ('fan_cfm', not active))
              if idle and inputs[name] is not None]
    if unused:
        findings.judge('unused_inputs', 'warn', f"Not counted with the layout {layout}: {', '.join(unused)}.",
                       'Choose the layout that matches the vents and fans of the cabinet.')

    noise = inputs['fan_dba_at_1m']
    if noise is None:
        findings.skip('fan_noise', 'The noise of the fans is not known.')
    else:
        noise = _tidy(noise + 10 * math.log10(inputs['fan_count']))
        loud = noise > MAX_FAN_DBA
        if loud:
            flags.append('fan_noise_high')
        findings.judge('fan_noise', 'warn' if loud else 'pass', f'The fans make {noise:.1f} dBA at 1 m; up to '
                       f'{MAX_FAN_DBA:g} dBA are fine.', 'Use larger fans that turn slower, or control their speed by '
                       'temperature.')

    if layout == 'push_pull' and (inputs['fan_count'] or 1) > 1:
        findings.advise('Count only the fans of one side in fan_count: the fans opposite move the same air again.')
    if inputs['devices'] is not None:
        _advise_devices(inputs['devices'], findings)
    if findings.status() == 'pass':
        findings.advise('The ventilation suits the heat. Keep intake and exhaust free, and check the temperature after '
                        'some hours of music.')
    return _judged_report(
        'cabinet_ventilation', findings, flags=flags, total_heat_w=_tidy(heat), **_place(ambient, volume, surface),
        target_max_internal_c=target, delta_t_c=_tidy(allowed), required_cfm=required,
        required_m3_per_hr=None if required is None else _tidy(required * M3H_PER_CFM), required_free_air_cfm=rating,
        filter_derating=factor, effective_cfm=effective,
        surface_capacity_w=_tidy(conductance * allowed) if conductance is not None and allowed > 0 else None,
        internal_c=internal, thermal_headroom_c=None if internal is None else _tidy(target - internal),
        fan_noise_dba=noise, inputs=inputs)


# ---- audit ---------------------------------------------------------------------------------------
_KINDS = {'rack_heat_load': evaluate_rack_heat_load, 'cabinet_ventilation': plan_cabinet_ventilation}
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
        raise RackThermalAdvisorError("the audit payload: must be an object with 'inputs' and 'result'")
    nodes = _walk(payload, 'payload', MAX_NODES)
    given = _object(payload, 'payload', ('inputs', 'result'))
    inputs, result = (_required(given, name, 'payload') for name in ('inputs', 'result'))
    if type(result) is not dict or not result:
        raise RackThermalAdvisorError('the result: must be an object from one of the functions of this module')
    findings.add('read_only', [
        ('fail', f'{path[:200]}: must be false; this advisor never changes anything.',
         'Find out what was changed, and go back to the last safe configuration.')
        for path in [*(f'payload.result.{flag}' for flag in _FLAGS if flag not in result),
                     *(path for path, key, value in nodes if key in _FLAGS and value is not False)]
    ][:MAX_LISTED], 'The result states that nothing was applied.')

    kind = _choice(result.get('kind'), 'kind', tuple(_KINDS))
    facts['audited_kind'] = kind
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


def audit_rack_thermal_plan(payload):
    """Check a result of ``evaluate_rack_heat_load`` or ``plan_cabinet_ventilation``.

    The payload is ``{'inputs': <the payload of that function>, 'result': <its result>}`` and nothing else. The whole
    result is worked out again from ``inputs``. A field that is missing, unknown or different fails, and so does a
    result that says anywhere that something was applied.

    ``ok`` says that the result is genuine, **not** that the rack stays cool: an honest result that requires action is
    ``ok`` with warnings. ``recomputed_severity`` and ``recomputed_verdict`` are those of the rack itself, or None if
    they could not be worked out.

    This never raises: what cannot be read is a violation, and the checks that could not be made are ``skipped``.
    """
    findings = _Findings()
    facts = {'audited_kind': None, 'recomputed_severity': None, 'recomputed_verdict': None}
    try:
        _audit(payload, findings, facts)
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        reason = (error.message if isinstance(error, RackThermalAdvisorError)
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
