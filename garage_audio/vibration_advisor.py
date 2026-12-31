"""Subwoofer and speaker vibration isolation and garage rattle advisor (stdlib only).

``design_isolation_mount(payload)`` works out how a loudspeaker behaves on elastic mounts: static deflection, natural
frequency, transmissibility per band, and whether the mounts bottom out or let the enclosure tip.
``evaluate_structure_rattle(payload)`` judges what rattles in a garage, and whether isolation mounts can help at all.
``audit_vibration_plan(inputs, result)`` checks a result of these two against its inputs and never raises.

The first two take one dict. ``None`` stands for a value that is not given, and an unknown field is refused.

Mounts, with g = 9.80665, the stiffness k of one mount and the damping ratio z:

* Load of one mount: m = enclosure mass / mounts, F = m * g. The load is taken as shared equally.
* Static deflection = F / k. Compression = deflection / unloaded height.
* Natural frequency fn = sqrt(k / m) / (2 * pi), about 15.76 / sqrt(deflection in mm).
* Transmissibility, with r = f / fn: T = sqrt((1 + (2 z r)^2) / ((1 - r^2)^2 + (2 z r)^2)).
  At resonance (r = 1) it is sqrt(1 + (2 z)^2) / (2 z).
* Isolation starts at fiso = sqrt(2) * fn, where T = 1 for every damping. Below it the mount AMPLIFIES vibration.
* ``transmissibility_db`` = 20 * log10(T): positive is amplification, negative is isolation. ``isolation_db`` is the
  same with the opposite sign.

So isolation from a frequency f upwards needs fn <= f / sqrt(2): a stiffness of AT MOST m * (2 pi f)^2 / 2, which is a
deflection of AT LEAST F / that stiffness. The compression limit sets the opposite bounds: a largest deflection and a
smallest stiffness. If the two contradict each other, the mount has to be taller.

This is a linear model with one degree of freedom on a rigid floor. Not judged: rocking, uneven load, creep, the higher
dynamic stiffness of elastomers (the real natural frequency is then higher than the one given here), and a floor that
is itself resilient, on which mounts isolate less.

Rattle: this is a table of rules, not a simulation. Bass reaches a loose object through the structure or through the
air, and mounts act on the structure only. No mount stops airborne bass of about 35 to 80 Hz from rattling a door.

Read-only: nothing here reads a sensor, plays sound, writes a file, uses the network or applies a setting. The values
are taken as stated; the figures are for planning and do not replace the data sheet of the mount or a measurement.
"""
import json
import math

SCHEMA_VERSION = 1
SEVERITIES = ('ok', 'warn', 'action_required')
VERDICTS = {'ok': 'suitable', 'warn': 'improve', 'action_required': 'do_not_use_as_is'}

# Per mount type: typical damping ratio and largest static compression in percent.
MOUNT_TYPES = {'elastomer_pad': (0.08, 20.0), 'neoprene_puck': (0.10, 25.0), 'sorbothane': (0.20, 20.0),
               'coil_spring': (0.02, 50.0)}

# Limits of the input values.
MASS_KG, MOUNTS, STIFFNESS_N_M, DEFLECTION_MM = (0.1, 2000.0), (1, 64), (1.0, 1e10), (0.001, 1000.0)
DAMPING, MOUNT_HEIGHT_MM, ENCLOSURE_MM = (0.0001, 1.0), (1.0, 1000.0), (10.0, 5000.0)
OPERATING_HZ, COMPRESSION_PCT = (1.0, 500.0), (0.1, 99.9)
SPL_DB, NATURAL_HZ, HIGH_PASS_HZ = (60.0, 140.0), (0.1, 500.0), (5.0, 200.0)

DEFAULT_MOUNTS = 4

# Physics.
GRAVITY = 9.80665
BANDS_HZ = (20.0, 25.0, 31.5, 40.0, 50.0, 63.0, 80.0, 100.0, 125.0)

# Judgements of the mount.
STIFFNESS_AGREEMENT = 0.01                  # relative, if stiffness and deflection are both given
TYPICAL_DAMPING = (0.02, 0.25)
TIP_ASPECT_RATIO, SOFT_DEFLECTION_MM, SOFT_COMPRESSION_PCT = 2.5, 3.0, 10.0
RIGID_DEFLECTION_MM = 1.0

# Judgements of the rattle.
RATTLE_BAND_HZ = (35.0, 80.0)
LOUD_DB, VERY_LOUD_DB, MANY_SOURCES = 100.0, 110.0, 3

RELATIVE_TOLERANCE = 1e-9                   # for a number that went through JSON
MAX_DEPTH, MAX_INPUT_NODES, MAX_NODES, MAX_TEXT, MAX_KEY = 12, 1000, 4000, 8192, 64
MAX_INT_BITS, MAX_BYTES = 64, 1024 * 1024
MAX_LISTED = 5                              # per check

AUDIT_CHECKS = ('structure', 'read_only', 'figures', 'verdict')
SAFETY_NOTE = ('Read-only: nothing was changed and no sound was played. This judges stated values only. Check the load '
               'rating of the mounts, lift heavy enclosures with enough people, and tether any tall or stacked '
               'enclosure so that it cannot tip or walk off its mounts.')


class VibrationAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a VibrationAdvisorError."""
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
                raise VibrationAdvisorError(f'{name}: is nested deeper than {MAX_DEPTH} levels', 'too_large')
            if len(found) + len(stack) + len(value) > max_nodes:
                raise VibrationAdvisorError(f'{name}: has more than {max_nodes} values', 'too_large')
            if type(value) is dict:
                for field, item in value.items():
                    if type(field) is not str or len(field) > MAX_KEY or not field.isprintable():
                        raise VibrationAdvisorError(f'{name}: has a field name that is no short text')
                    stack.append((f'{path}.{field}', field, item, depth + 1))
            else:
                stack.extend((f'{path}[{index}]', key, item, depth + 1) for index, item in enumerate(value))
        elif type(value) is str:
            if len(value) > MAX_TEXT:
                raise VibrationAdvisorError(f'{name}: has a text of more than {MAX_TEXT} characters', 'too_large')
        elif type(value) is float:
            if not math.isfinite(value):
                raise VibrationAdvisorError(f'{path}: is a NaN or an infinity')
        elif type(value) is int:
            if value.bit_length() > MAX_INT_BITS:
                raise VibrationAdvisorError(f'{path}: is a number of more than {MAX_INT_BITS} bits', 'too_large')
        elif value is not None and type(value) is not bool:
            raise VibrationAdvisorError(f'{path}: is not plain JSON')
    if len(json.dumps(root)) > MAX_BYTES:   # the walk has bounded the work; the output is ASCII
        raise VibrationAdvisorError(f'{name}: is larger than {MAX_BYTES} bytes', 'too_large')
    return found


def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise VibrationAdvisorError(f'{field}: must be a number from {limits[0]:.10g} to {limits[1]:.10g}{unit}')
    return float(value) + 0.0  # no -0.0


def _count(value, field, limits):
    if type(value) is not int or not limits[0] <= value <= limits[1]:
        raise VibrationAdvisorError(f'{field}: must be a whole number from {limits[0]} to {limits[1]}')
    return value


def _boolean(value, field):
    if type(value) is not bool:
        raise VibrationAdvisorError(f'{field}: must be true or false')
    return value


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise VibrationAdvisorError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _object(value, field, allowed):
    """The given values of a dict. None stands for a value that is not known; an unknown name is refused."""
    if not isinstance(value, dict):
        raise VibrationAdvisorError(f'{field}: must be an object')
    for key in value:
        if key not in allowed:
            raise VibrationAdvisorError(f"{field}.{key[:40]}: unknown field; allowed: {', '.join(allowed)}",
                                       'unknown_field')
    return {key: item for key, item in value.items() if item is not None}


def _required(given, name, field):
    if name not in given:
        raise VibrationAdvisorError(f'{field}.{name}: is required', 'missing_field')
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


def _required_number(given, name, limits, unit=''):
    return _number(_required(given, name, 'payload'), f'payload.{name}', limits, unit)


def _floor(value, digits=6):
    """Rounded down, for an upper bound that must still hold after rounding."""
    return math.floor(value * 10 ** digits) / 10 ** digits


def _ceil(value, digits=6):
    """Rounded up, for a lower bound that must still hold after rounding."""
    return math.ceil(value * 10 ** digits) / 10 ** digits


# ---- isolation mount -----------------------------------------------------------------------------
_MOUNT_FIELDS = ('enclosure_mass_kg', 'num_mounts', 'mount_type', 'stiffness_n_per_m', 'static_deflection_mm',
                 'damping_ratio', 'unloaded_height_mm', 'enclosure_height_mm', 'base_width_mm', 'min_operating_hz',
                 'max_compression_pct')


def _mount_inputs(payload):
    """The validated payload with every field; giving it to the function again changes nothing."""
    _walk(payload, 'payload', MAX_INPUT_NODES)
    given = _object(payload, 'payload', _MOUNT_FIELDS)
    mount_type = _choice(_required(given, 'mount_type', 'payload'), 'payload.mount_type', tuple(MOUNT_TYPES))
    damping, compression = MOUNT_TYPES[mount_type]
    inputs = {
        'enclosure_mass_kg': _required_number(given, 'enclosure_mass_kg', MASS_KG, ' kg'),
        'num_mounts': _count(given.get('num_mounts', DEFAULT_MOUNTS), 'payload.num_mounts', MOUNTS),
        'mount_type': mount_type,
        'stiffness_n_per_m': _optional_number(given, 'stiffness_n_per_m', STIFFNESS_N_M, ' N/m'),
        'static_deflection_mm': _optional_number(given, 'static_deflection_mm', DEFLECTION_MM, ' mm'),
        'damping_ratio': _optional_number(given, 'damping_ratio', DAMPING, default=damping),
        'unloaded_height_mm': _required_number(given, 'unloaded_height_mm', MOUNT_HEIGHT_MM, ' mm'),
        'enclosure_height_mm': _required_number(given, 'enclosure_height_mm', ENCLOSURE_MM, ' mm'),
        'base_width_mm': _required_number(given, 'base_width_mm', ENCLOSURE_MM, ' mm'),
        'min_operating_hz': _required_number(given, 'min_operating_hz', OPERATING_HZ, ' Hz'),
        'max_compression_pct': _optional_number(given, 'max_compression_pct', COMPRESSION_PCT, ' %',
                                                default=compression)}
    stiffness, deflection = inputs['stiffness_n_per_m'], inputs['static_deflection_mm']
    if stiffness is None and deflection is None:
        raise VibrationAdvisorError('payload: one of stiffness_n_per_m and static_deflection_mm is required',
                                    'missing_field')
    if stiffness is not None and deflection is not None:
        implied = 1000 * inputs['enclosure_mass_kg'] / inputs['num_mounts'] * GRAVITY / stiffness
        if abs(deflection - implied) > STIFFNESS_AGREEMENT * implied:
            raise VibrationAdvisorError(
                f'payload: static_deflection_mm {deflection:g} contradicts stiffness_n_per_m {stiffness:g}, which '
                f'gives {implied:.4g} mm under this load', 'conflicting_fields')
    return inputs


def _transmissibility(ratio, damping):
    term = (2 * damping * ratio) ** 2
    return math.sqrt((1 + term) / ((1 - ratio ** 2) ** 2 + term))


def _band(frequency, natural, damping):
    value = _transmissibility(frequency / natural, damping)
    level = _tidy(20 * math.log10(value))
    return {'frequency_hz': frequency, 'frequency_ratio': _tidy(frequency / natural), 'transmissibility': _tidy(value),
            'transmissibility_db': level, 'isolation_db': _tidy(-level), 'amplifies': level > 0}


def design_isolation_mount(payload):
    """design_isolation_mount(payload: dict) -> dict: a loudspeaker on ``num_mounts`` equal elastic mounts.

    Required are:

    * ``enclosure_mass_kg``, ``enclosure_height_mm`` and ``base_width_mm`` (the narrowest side of the base).
    * ``mount_type``: ``elastomer_pad``, ``neoprene_puck``, ``sorbothane`` or ``coil_spring``.
    * ``stiffness_n_per_m`` of one mount, or ``static_deflection_mm`` under this load. If both are given they must
      agree within 1 %, and the stiffness is used.
    * ``unloaded_height_mm`` of the mount and ``min_operating_hz``, the lowest frequency that is played.

    Optional are ``num_mounts`` (4), ``damping_ratio`` and ``max_compression_pct``. The defaults of the last two are:
    elastomer_pad 0.08 and 20 %, neoprene_puck 0.10 and 25 %, sorbothane 0.20 and 20 %, coil_spring 0.02 and 50 %.

    ``flags`` has a boolean for each of these:

    * ``resonance_amplification_in_passband``: isolation starts above ``min_operating_hz``. Action required.
    * ``pad_bottoming_out_risk``: compressed by more than ``max_compression_pct``. Action required.
    * ``tip_over_stability_risk``: height / base width is above 2.5 and the mount is soft, which means a deflection of
      at least 3 mm or a compression of at least 10 %. A warning.
    * ``underloaded_mount_stiff``: a deflection below 1 mm, so the mount is practically rigid. A warning.
    * ``damping_outside_typical_range``: ``damping_ratio`` is not within 0.02 to 0.25. A warning.

    ``max_stiffness_for_isolation_n_per_m`` and ``min_deflection_for_isolation_mm`` are the bounds for isolation from
    ``min_operating_hz`` upwards; ``min_stiffness_for_compression_n_per_m`` and ``max_deflection_for_compression_mm``
    those of the compression limit. ``min_unloaded_height_for_isolation_mm`` is the height that satisfies both.
    """
    inputs, findings = _mount_inputs(payload), _Findings()
    mounts, damping, height, lowest, limit = (inputs[name] for name in (
        'num_mounts', 'damping_ratio', 'unloaded_height_mm', 'min_operating_hz', 'max_compression_pct'))
    mass = inputs['enclosure_mass_kg'] / mounts
    force, stiffness = mass * GRAVITY, inputs['stiffness_n_per_m']
    if stiffness is None:
        stiffness = 1000 * force / inputs['static_deflection_mm']
    natural = math.sqrt(stiffness / mass) / (2 * math.pi)
    softest = mass * (2 * math.pi * lowest) ** 2 / 2  # the stiffness at which isolation starts at ``lowest``
    needed, allowed = 1000 * force / softest, height * limit / 100

    # The judgements use the rounded figures, so that they agree with what the report shows.
    deflection, start = _tidy(1000 * force / stiffness), _tidy(math.sqrt(2) * natural)
    compression = _tidy(1000 * force / stiffness / height * 100)
    aspect = _tidy(inputs['enclosure_height_mm'] / inputs['base_width_mm'])
    max_stiffness, min_deflection, min_height = _floor(softest), _ceil(needed), _ceil(needed / limit * 100)
    at_lowest = _band(lowest, natural, damping)
    soft = deflection >= SOFT_DEFLECTION_MM or compression >= SOFT_COMPRESSION_PCT
    flags = {'resonance_amplification_in_passband': start > lowest,
             'pad_bottoming_out_risk': compression > limit,
             'tip_over_stability_risk': aspect > TIP_ASPECT_RATIO and soft,
             'underloaded_mount_stiff': deflection < RIGID_DEFLECTION_MM,
             'damping_outside_typical_range': not TYPICAL_DAMPING[0] <= damping <= TYPICAL_DAMPING[1]}

    # In the text each bound is rounded to its safe side.
    advice = (f'Use softer mounts, at most {_floor(softest, 3):.10g} N/m each, that deflect at least '
              f'{_ceil(needed, 2):.2f} mm under this load; or raise the high-pass frequency, or place the enclosure '
              'elsewhere.')
    if needed > allowed:
        advice += (f' Within the compression limit of {limit:g} % that takes a mount at least '
                   f'{_ceil(needed / limit * 100, 1):.1f} mm tall.')
    findings.judge('isolation', 'fail' if flags['resonance_amplification_in_passband'] else 'pass',
                   f'The mounts resonate at {natural:.1f} Hz and isolate above {start:.1f} Hz only; at the lowest '
                   f"operating frequency of {lowest:g} Hz the level changes by {at_lowest['transmissibility_db']:+.1f} "
                   'dB.', advice)
    findings.judge('compression', 'fail' if flags['pad_bottoming_out_risk'] else 'pass',
                   f'The mounts are compressed by {deflection:.2f} mm, {compression:.1f} % of their height; the limit '
                   f'is {limit:g} %.',
                   'Use taller, harder or more mounts: a crushed mount no longer isolates. Harder or more mounts also '
                   'raise the natural frequency.')
    findings.judge('stability', 'warn' if flags['tip_over_stability_risk'] else 'pass',
                   f'The enclosure is {aspect:.2f} times as high as its base is wide, on '
                   f"{'soft' if soft else 'firm'} mounts.",
                   'Put the enclosure on a wider outrigger plinth with the mounts at its corners, and add anti-tip '
                   'straps or a wall tether.')
    findings.judge('loading', 'warn' if flags['underloaded_mount_stiff'] else 'pass',
                   f'Each mount carries {mass:.2f} kg and deflects by {deflection:.2f} mm'
                   + (': it is practically rigid at subwoofer frequencies.' if flags['underloaded_mount_stiff']
                      else '.'),
                   'Use fewer or softer mounts that are sized for this load, or accept them as pads against scratches '
                   'and creeping only.')
    findings.judge('damping', 'warn' if flags['damping_outside_typical_range'] else 'pass',
                   f'The damping ratio is {damping:g}; {TYPICAL_DAMPING[0]:g} to {TYPICAL_DAMPING[1]:g} is typical.',
                   'Check the damping ratio against the data sheet of the mount.')

    return _judged_report(
        'isolation_mount', findings, flags=flags, mass_per_mount_kg=_tidy(mass), force_per_mount_n=_tidy(force),
        stiffness_n_per_m=_tidy(stiffness), total_stiffness_n_per_m=_tidy(stiffness * mounts),
        static_deflection_mm=deflection, static_compression_pct=compression, natural_frequency_hz=_tidy(natural),
        isolation_start_hz=start, damping_ratio=damping,
        peak_transmissibility=_tidy(_transmissibility(1.0, damping)),
        peak_transmissibility_db=_tidy(20 * math.log10(_transmissibility(1.0, damping))),
        at_min_operating=at_lowest,
        bands=[_band(frequency, natural, damping) for frequency in sorted({*BANDS_HZ, lowest})],
        max_stiffness_for_isolation_n_per_m=max_stiffness, min_deflection_for_isolation_mm=min_deflection,
        min_stiffness_for_compression_n_per_m=_ceil(1000 * force / allowed),
        max_deflection_for_compression_mm=_floor(allowed), min_unloaded_height_for_isolation_mm=min_height,
        aspect_ratio=aspect, inputs=inputs)


# ---- structure and rattle ------------------------------------------------------------------------
_RATTLE_FIELDS = ('floor_structure', 'sub_peak_spl_db', 'rattle_sources', 'isolation_used', 'natural_frequency_hz',
                  'near_garage_door', 'high_pass_hz')

# Per floor: what mounts can do against vibration in the structure, and why.
FLOORS = {
    'concrete_slab_on_grade': ('low', 'A slab on the ground is heavy and damped, so little vibration travels in it. '
                               'Mounts mainly stop rocking, creeping and scratches, and what reaches adjacent rooms.'),
    'suspended_concrete': ('moderate', 'A suspended slab can resonate and carries bass to the rooms around it, so '
                           'mounts help.'),
    'wood_joist_above_garage': ('high', 'Joists are light and resonant, and shake what stands on them and hangs below, '
                                'so mounts help most here.'),
    'wood_frame_shop_floor': ('high', 'A framed wooden floor is light and resonant and shakes what stands on it, so '
                              'mounts help most here.')}

_AIR, _STRUCTURE, _BOTH = 'airborne', 'structure_borne', 'both'

# The dominant path per source, for the floors in the order of FLOORS.
_PATHS = {'garage_door_track': (_AIR, _AIR, _BOTH, _AIR),
          'tool_chest': (_AIR, _BOTH, _STRUCTURE, _STRUCTURE),
          'metal_shelving': (_AIR, _BOTH, _BOTH, _BOTH),
          'fluorescent_fixtures': (_AIR, _AIR, _BOTH, _AIR),
          'drywall_studs': (_AIR, _BOTH, _BOTH, _BOTH)}
RATTLE_SOURCES = tuple(_PATHS)

_MITIGATIONS = {
    'garage_door_track': ('Fit nylon rollers and tighten the bolts of tracks, brackets and hinges.',
                          'Renew the weatherstrip and adjust the track so that the closed door sits firmly; leave the '
                          'springs and their cables to a professional.',
                          'Move the subwoofer away from the door.'),
    'tool_chest': ('Line the drawers with felt or neoprene, and latch them.',
                   'Secure loose tools, handles and casters.'),
    'metal_shelving': ('Put felt or neoprene liners on the shelves and under loose items.',
                       'Tighten the shelf bolts and anchor the shelving to the wall.',
                       'Move the subwoofer away from the shelving.'),
    'fluorescent_fixtures': ('Switch the power off, then seat the tubes and fix the ballast covers and lenses.',
                             'Replace loose fixtures with enclosed LED ones, or pad their mounting points.'),
    'drywall_studs': ('Find the loose spots by hand while a slow sweep plays, and screw the drywall to the studs '
                      'there.', 'Fix loose outlet covers, pipes and trim on the wall.')}
_MOUNT_MITIGATION = 'Put the subwoofer on isolation mounts that isolate from its lowest frequency upwards.'


def _rattle_inputs(payload):
    """The validated payload with every field; giving it to the function again changes nothing."""
    _walk(payload, 'payload', MAX_INPUT_NODES)
    given = _object(payload, 'payload', _RATTLE_FIELDS)
    sources = _required(given, 'rattle_sources', 'payload')
    if type(sources) not in (list, tuple):
        raise VibrationAdvisorError('payload.rattle_sources: must be a list')
    sources = [_choice(source, f'payload.rattle_sources[{index}]', RATTLE_SOURCES)
               for index, source in enumerate(sources)]
    if len(set(sources)) != len(sources):
        raise VibrationAdvisorError('payload.rattle_sources: must not name a source twice')
    inputs = {'floor_structure': _choice(_required(given, 'floor_structure', 'payload'), 'payload.floor_structure',
                                         tuple(FLOORS)),
              'sub_peak_spl_db': _required_number(given, 'sub_peak_spl_db', SPL_DB, ' dB'),
              'rattle_sources': sources,
              'isolation_used': _boolean(given.get('isolation_used', False), 'payload.isolation_used'),
              'natural_frequency_hz': _optional_number(given, 'natural_frequency_hz', NATURAL_HZ, ' Hz'),
              'near_garage_door': _boolean(given.get('near_garage_door', False), 'payload.near_garage_door'),
              'high_pass_hz': _optional_number(given, 'high_pass_hz', HIGH_PASS_HZ, ' Hz')}
    if inputs['natural_frequency_hz'] is not None and not inputs['isolation_used']:
        raise VibrationAdvisorError('payload.natural_frequency_hz: is that of the mounts, so isolation_used must be '
                                    'true', 'conflicting_fields')
    return inputs


def evaluate_structure_rattle(payload):
    """evaluate_structure_rattle(payload: dict) -> dict: what rattles, through which path, and what helps against it.

    Required are:

    * ``floor_structure``: ``concrete_slab_on_grade``, ``suspended_concrete``, ``wood_joist_above_garage`` (the
      subwoofer stands above the garage) or ``wood_frame_shop_floor``.
    * ``sub_peak_spl_db``: the peak level of the subwoofer, 60 to 140 dB.
    * ``rattle_sources``: a list without repeats, which may be empty, of ``garage_door_track``, ``tool_chest``,
      ``metal_shelving``, ``fluorescent_fixtures`` and ``drywall_studs``.

    Optional are ``isolation_used`` (false), ``natural_frequency_hz`` (that of the mounts in use, as given by
    ``design_isolation_mount``), ``near_garage_door`` (false) and ``high_pass_hz``.

    The severity of a source is ok below 100 dB, warn from 100 dB and action_required from 110 dB, and one step higher
    for the door track if the subwoofer is near the door. The whole has the severity of its worst source, and one step
    more from 3 sources on. Without any source it is ok, or warn from 110 dB. These steps are rules of thumb.

    ``flags`` has a boolean for each of these:

    * ``high_spl`` (100 dB or more), ``very_high_spl`` (110 dB or more) and ``many_rattle_sources`` (3 or more).
    * ``airborne_path_present``: at least one source is excited through the air, which mounts cannot stop.
    * ``isolation_recommended``: a source is excited through the structure and no mounts are in use.
    * ``garage_door_proximity_risk``: the subwoofer is near the door and its track rattles.
    * ``mount_amplifies_rattle_band``: the mounts in use isolate above 35 Hz only, on a floor that carries vibration
      (any but the slab on grade). At least a warning.
    """
    inputs, findings = _rattle_inputs(payload), _Findings()
    floor, level, names, isolated, natural, near, high_pass = inputs.values()
    benefit, floor_note = FLOORS[floor]
    column = tuple(FLOORS).index(floor)
    loudness = 2 if level >= VERY_LOUD_DB else 1 if level >= LOUD_DB else 0

    sources, ranks = [], []
    for name in names:
        path = _PATHS[name][column]
        through_floor = path != _AIR
        rank = min(2, loudness + (near and name == 'garage_door_track'))
        mitigations = list(_MITIGATIONS[name])
        if through_floor and not isolated:
            mitigations.append(_MOUNT_MITIGATION)
        ranks.append(rank)
        sources.append({'source': name, 'dominant_path': path, 'isolation_helps': through_floor,
                        'severity': SEVERITIES[rank], 'mitigations': mitigations})
    many = len(names) >= MANY_SOURCES
    overall = min(2, max(ranks) + many) if ranks else int(loudness == 2)
    airborne = [item['source'] for item in sources if item['dominant_path'] != _STRUCTURE]
    structural = [item['source'] for item in sources if item['isolation_helps']]
    start = None if natural is None else _tidy(math.sqrt(2) * natural)
    flags = {'high_spl': loudness >= 1, 'very_high_spl': loudness == 2, 'many_rattle_sources': many,
             'airborne_path_present': bool(airborne), 'isolation_recommended': bool(structural) and not isolated,
             'garage_door_proximity_risk': near and 'garage_door_track' in names,
             'mount_amplifies_rattle_band': (start is not None and start > RATTLE_BAND_HZ[0]
                                             and floor != 'concrete_slab_on_grade')}

    findings.judge('rattle', ('pass', 'warn', 'fail')[overall],
                   f"A peak level of {level:g} dB acts on {len(names)} known rattle source{'s' * (len(names) != 1)}"
                   + (', and the subwoofer is near the garage door.' if near else '.'),
                   'Lower the level of the subwoofer until the loose parts are fixed.')
    if start is None:
        findings.skip('mount_tuning', 'The natural frequency of the mounts is not known.' if isolated
                      else 'No isolation mounts are in use.')
        if isolated:
            findings.advise('Give natural_frequency_hz to check whether the mounts amplify the rattle band.')
    else:
        findings.judge('mount_tuning', 'warn' if flags['mount_amplifies_rattle_band'] else 'pass',
                       f'The mounts isolate above {start:.1f} Hz; rattle is most likely from {RATTLE_BAND_HZ[0]:g} to '
                       f'{RATTLE_BAND_HZ[1]:g} Hz.', 'Use softer mounts, so that they do not amplify the rattle band.')
    for item in sources:
        for advice in item['mitigations']:
            findings.advise(advice)
    if airborne:
        findings.advise(f"Do not expect isolation mounts to stop the airborne part of: {', '.join(airborne)}. Fix the "
                        'loose parts, move the subwoofer or lower its level.')
        if high_pass is None or high_pass <= RATTLE_BAND_HZ[0]:
            findings.advise(f'A high-pass filter helps against airborne rattle only if it is set above '
                            f'{RATTLE_BAND_HZ[0]:g} Hz, which costs deep bass; otherwise lower the level.')
    if near and 'garage_door_track' not in names:
        findings.advise('Check the garage door for rattle too, as the subwoofer is near it.')

    return _judged_report(
        'structure_rattle', findings, flags=flags, floor_structure=floor, isolation_benefit=benefit,
        floor_note=floor_note, sub_peak_spl_db=level, source_count=len(names), sources=sources,
        airborne_sources=airborne, structure_borne_sources=structural, rattle_band_hz=list(RATTLE_BAND_HZ),
        mount_isolation_start_hz=start, inputs=inputs)


# ---- audit ---------------------------------------------------------------------------------------
_KINDS = {'isolation_mount': design_isolation_mount, 'structure_rattle': evaluate_structure_rattle}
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


def _audit(inputs, result, findings, facts):
    nodes = _walk({'inputs': inputs, 'result': result}, 'audit', MAX_NODES)
    if type(result) is not dict or not result:
        raise VibrationAdvisorError('the result: must be an object from one of the functions of this module')
    findings.add('read_only', [
        ('fail', f'{path[:200]}: must be false; this advisor never changes anything.',
         'Find out what was changed, and go back to the last safe configuration.')
        for path in [*(f'audit.result.{flag}' for flag in _FLAGS if flag not in result),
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


def audit_vibration_plan(inputs, result):
    """audit_vibration_plan(inputs: dict, result: dict) -> dict: check a result of this module against its inputs.

    ``inputs`` is the payload that was given to ``design_isolation_mount`` or ``evaluate_structure_rattle``, and
    ``result`` what it returned; ``kind`` of the result tells which one it was. The whole result is worked out again
    from ``inputs``. A field that is missing, unknown or different fails, and so does a result that says anywhere that
    something was applied. A boolean never counts as a number.

    ``ok`` says that the result is genuine, **not** that the design is safe: an honest result that reports mounts which
    bottom out is ``ok`` with warnings. ``recomputed_severity`` and ``recomputed_verdict`` are those of the design
    itself, or None if they could not be worked out.

    This never raises: what cannot be read is an error, and the checks that could not be made are ``skipped``.
    ``errors`` and ``violations`` have the same content; the latter is the name in the other reports.
    """
    findings = _Findings()
    facts = {'audited_kind': None, 'recomputed_severity': None, 'recomputed_verdict': None}
    try:
        _audit(inputs, result, findings, facts)
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        reason = (error.message if isinstance(error, VibrationAdvisorError)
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
