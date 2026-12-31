"""Open garage door, driveway coverage and neighbor spill advisor (stdlib only).

``evaluate_open_door_coverage(...)`` predicts the level on the driveway when the bay door is open, and whether the
amplifier has the headroom to reach a target there.
``evaluate_driveway_spill(...)`` predicts the level at a neighbor, with or without a fence, against a noise limit.
``audit_open_door_plan(inputs, result)`` checks a result of these two against its inputs and never raises.

Coverage model:

* The garage is semi-reverberant, so the indoor level is taken to hold up to the open bay. Outside, the bay radiates
  into a hemisphere and the level falls by 20 * log10(d / d_ref), with d_ref = 1 m in front of the bay. Nearer than
  d_ref the distance is clamped to d_ref, so the loss is 0 dB and never a gain.
* Aim loss: 0 dB for speakers that face the open bay, 5 dB from a side wall, 9 dB if they face inward. These are
  typical A-weighted figures; bass is nearly omnidirectional and loses less.
* The open door removes part of a wall that reinforced the bass below about 100 Hz. The loss is
  3 + 3 * (door area / area of the door wall) dB, so 3 to 6 dB. It is a separate figure and not part of the dBA level.

Spill model:

* Free field: 20 * log10(d_neighbor / d_ref), where d_ref is the distance at which the source level was measured.
* Thin barrier: delta = (source to top edge) + (top edge to receiver) - (direct path), N = 2 * delta / wavelength, and
  the Kurze-Anderson form of Maekawa's curve, IL = 5 + 20 * log10(x / tanh(x)) with x = sqrt(2 * pi * N).
  Grazing (N = 0) gives 5 dB. If the receiver sees the source over the edge (N < 0), NO loss is credited; the real
  one is 0 to 5 dB, so this errs on the loud side. Every loss is capped at 20 dB, the practical limit of a thin barrier.
* The dBA level uses the loss at 1000 Hz. The low-frequency level uses the smaller loss of 63 and 80 Hz: the wavelength
  is 4 to 5 m there, so bass bends over a 1.8 m fence nearly unhindered.

Not judged: wind, temperature gradients, ground effect, reflections from houses, gaps in the fence, ambient noise, and
local law. An ordinance may measure in dBC, in octave bands or at the property line; the default limits are only
typical.

Read-only: nothing here plays sound, reads a sensor, writes a file, uses the network or applies a setting. No advice
ever asks for an EQ boost: every trim is 0 dB or a cut.
"""
import math
import re

SCHEMA_VERSION = 1

# Limits of the input values.
ROOM_M, DOOR_M = (1.0, 50.0), (0.5, 50.0)
SPL_DBA, TARGET_DBA = (30.0, 140.0), (30.0, 130.0)
DISTANCE_M, HEADROOM_DB = (0.1, 1000.0), (0.0, 60.0)
BASS_OFFSET_DB, LIMIT_DBA = (0.0, 40.0), (20.0, 120.0)
REFERENCE_M, BARRIER_M, HEIGHT_M = (0.1, 100.0), (0.1, 30.0), (0.0, 30.0)

# Coverage.
BAY_REFERENCE_M = 1.0
AIM_LOSS_DB = {'facing_outward': 0.0, 'side_wall': 5.0, 'facing_inward': 9.0}
BASS_LOSS_DB = (3.0, 6.0)                   # for a door that opens none and all of its wall
BASS_BELOW_HZ = 100.0
SMALL_MARGIN_DB = 3.0
HEARING_DBA = 85.0

# Spill.
SPEED_OF_SOUND = 343.0
MID_HZ, LOW_HZ = 1000.0, (63.0, 80.0)
GRAZING_LOSS_DB, MAX_BARRIER_LOSS_DB = 5.0, 20.0
ORDINANCE_DBA = {'daytime': 60.0, 'evening': 55.0, 'quiet_hours': 45.0}
LOW_FREQUENCY_ALLOWANCE_DB = 10.0           # planning value: dBC at the neighbor up to the dBA limit + 10
BASS_DOMINATED_DB = 15.0                    # dBC - dBA from which the neighbor hears mostly bass
TIGHT_MARGIN_DB = 3.0
SPILL_HIGH_PASS_HZ = 40.0

MAX_DEPTH, MAX_NODES, MAX_TEXT, MAX_KEY, MAX_INT_BITS = 8, 1000, 2048, 64, 64
MAX_LISTED = 20

SAFETY_NOTE = ('Read-only: nothing was changed and no sound was played. This is a planning estimate from stated '
               'values; measure at the driveway and at the property line, and check the local noise rules.')


class OpenDoorAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of an OpenDoorAdvisorError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise OpenDoorAdvisorError(f'{field}: must be a number from {limits[0]:.10g} to {limits[1]:.10g}{unit}')
    return float(value) + 0.0  # no -0.0


def _choice(value, field, allowed):
    if type(value) is not str or value not in allowed:
        raise OpenDoorAdvisorError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _walk(root, name):
    """[(path, value)] of everything inside. Refuses what is too large, too deep, endless or not plain JSON."""
    found, stack = [], [(name, root, 1)]
    while stack:
        path, value, depth = stack.pop()
        found.append((path, value))
        kind = type(value)
        if kind in (dict, list):
            if depth > MAX_DEPTH:
                raise OpenDoorAdvisorError(f'{name}: is nested deeper than {MAX_DEPTH} levels', 'too_large')
            if len(found) + len(stack) + len(value) > MAX_NODES:
                raise OpenDoorAdvisorError(f'{name}: has more than {MAX_NODES} values', 'too_large')
            if kind is list:
                stack.extend((f'{path}[{index}]', item, depth + 1) for index, item in enumerate(value))
                continue
            for key, item in value.items():
                if type(key) is not str or len(key) > MAX_KEY or not key.isprintable():
                    raise OpenDoorAdvisorError(f'{name}: has a field name that is no short text')
                stack.append((f'{path}.{key}', item, depth + 1))
        elif kind is str:
            if len(value) > MAX_TEXT:
                raise OpenDoorAdvisorError(f'{path}: is a text of more than {MAX_TEXT} characters', 'too_large')
        elif kind is float:
            if not math.isfinite(value):
                raise OpenDoorAdvisorError(f'{path}: is a NaN or an infinity')
        elif kind is int:
            if value.bit_length() > MAX_INT_BITS:
                raise OpenDoorAdvisorError(f'{path}: is a number of more than {MAX_INT_BITS} bits', 'too_large')
        elif value is not None and kind is not bool:
            raise OpenDoorAdvisorError(f'{path}: is not plain JSON')
    return found


# ---- shared --------------------------------------------------------------------------------------
def _tidy(value, digits=6):
    return round(value, digits) + 0.0  # no -0.0


def _distance_loss(distance, reference):
    """Inverse-square loss in dB; 0 at the reference distance and nearer."""
    return 20 * math.log10(max(distance, reference) / reference)


def _cut(excess):
    """A trim in dB, never positive, that takes away at least ``excess``: rounded to 0.1 dB on the safe side."""
    return -math.ceil(_tidy(max(0.0, excess) * 10)) / 10 + 0.0


def _report(kind, violations, warnings, recommendations, **parts):
    status = 'fail' if violations else 'warn' if warnings else 'pass'
    return {'schema_version': SCHEMA_VERSION, 'kind': kind, 'applied': False, 'live_sound_changed': False,
            'ok': not violations, 'status': status, **parts, 'recommendations': recommendations,
            'warnings': [*violations, *warnings], 'safety_note': SAFETY_NOTE}


# ---- coverage ------------------------------------------------------------------------------------
_AIM_ADVICE = {
    'facing_outward': 'Keep the speakers aimed at the open bay, near the opening and clear of cars and shelving.',
    'side_wall': 'Turn the speakers from the side wall so that they face the open bay.',
    'facing_inward': 'Turn the speakers around so that they face the open bay; now they play into the garage.'}


def evaluate_open_door_coverage(length_m, width_m, height_m, door_width_m, door_height_m, indoor_spl_dba,
                                driveway_distance_m, target_driveway_spl_dba, headroom_db,
                                speaker_orientation='facing_outward'):
    """The level on the driveway in front of an open garage door, and the gain that a target there would take.

    * ``length_m``, ``width_m``, ``height_m``: the inside of the garage, 1 to 50 m. The door is in the wall of
      ``width_m`` by ``height_m``, and ``door_width_m`` by ``door_height_m`` must fit into it.
    * ``indoor_spl_dba``: the level inside, 30 to 140 dBA, taken to hold up to the open bay.
    * ``driveway_distance_m``: from the open bay to the listener, 0.1 to 1000 m.
    * ``target_driveway_spl_dba``: 30 to 130 dBA. ``headroom_db``: what the amplifier and speakers have left, 0 to 60.
    * ``speaker_orientation``: ``facing_outward`` (0 dB aim loss), ``side_wall`` (5 dB) or ``facing_inward`` (9 dB).

    predicted = indoor level - 20 * log10(max(d, 1 m) / 1 m) - aim loss
    required gain = max(0, target - predicted), and headroom margin = headroom - required gain

    ``bass_boundary_loss_db`` = 3 + 3 * ``door_opening_fraction`` is the drop below about 100 Hz when the door opens.
    It is reported on its own, and is not to be made up for with EQ.

    ``safety_flags`` has a boolean for each of these:

    * ``amp_clipping_and_excursion_risk``: the required gain exceeds the headroom. The result is not ``ok``. This flag
      is also given at the top level.
    * ``low_headroom_margin``: gain is required and fits, but leaves less than 3 dB. A warning.
    * ``hearing_exposure_risk``: the level inside, with the required gain, is 85 dBA or more. A warning.
    * ``near_field_estimate``: the listener is nearer than the longer side of the door, where the level falls more
      slowly than the model says. A warning.

    ``required_gain_db`` is a finding and not a setting to apply: the advice is always to aim and move first.
    """
    inputs = {'length_m': _number(length_m, 'length_m', ROOM_M, ' m'),
              'width_m': _number(width_m, 'width_m', ROOM_M, ' m'),
              'height_m': _number(height_m, 'height_m', ROOM_M, ' m'),
              'door_width_m': _number(door_width_m, 'door_width_m', DOOR_M, ' m'),
              'door_height_m': _number(door_height_m, 'door_height_m', DOOR_M, ' m'),
              'indoor_spl_dba': _number(indoor_spl_dba, 'indoor_spl_dba', SPL_DBA, ' dBA'),
              'driveway_distance_m': _number(driveway_distance_m, 'driveway_distance_m', DISTANCE_M, ' m'),
              'target_driveway_spl_dba': _number(target_driveway_spl_dba, 'target_driveway_spl_dba', TARGET_DBA,
                                                 ' dBA'),
              'headroom_db': _number(headroom_db, 'headroom_db', HEADROOM_DB, ' dB'),
              'speaker_orientation': _choice(speaker_orientation, 'speaker_orientation', tuple(AIM_LOSS_DB))}
    for side in ('width_m', 'height_m'):
        if inputs[f'door_{side}'] > inputs[side]:
            raise OpenDoorAdvisorError(f'door_{side}: the door must fit into the garage, whose {side} is '
                                       f'{inputs[side]:g}', 'conflicting_fields')
    distance, target, headroom = (inputs[name] for name in (
        'driveway_distance_m', 'target_driveway_spl_dba', 'headroom_db'))
    door_width, door_height = inputs['door_width_m'], inputs['door_height_m']

    # The judgements use the rounded figures, so that they agree with what the report shows.
    aim_loss = AIM_LOSS_DB[inputs['speaker_orientation']]
    distance_loss = _tidy(_distance_loss(distance, BAY_REFERENCE_M))
    predicted = _tidy(inputs['indoor_spl_dba'] - distance_loss - aim_loss)
    fraction = _tidy(door_width * door_height / (inputs['width_m'] * inputs['height_m']))
    bass_loss = _tidy(BASS_LOSS_DB[0] + (BASS_LOSS_DB[1] - BASS_LOSS_DB[0]) * fraction)
    required = _tidy(max(0.0, target - predicted))
    margin = _tidy(headroom - required)
    indoor_after = _tidy(inputs['indoor_spl_dba'] + required)
    risk = required > headroom
    flags = {'amp_clipping_and_excursion_risk': risk,
             'low_headroom_margin': required > 0 and 0 <= margin < SMALL_MARGIN_DB,
             'hearing_exposure_risk': indoor_after >= HEARING_DBA,
             'near_field_estimate': distance < max(door_width, door_height)}

    violations, warnings = [], []
    if risk:
        violations.append(f'The target needs {required:.1f} dB more level but only {headroom:.1f} dB of headroom is '
                          'left: the amplifier would clip and the woofers could exceed their excursion.')
    if flags['low_headroom_margin']:
        warnings.append(f'The target would leave only {margin:.1f} dB of headroom, so peaks may clip.')
    if flags['hearing_exposure_risk']:
        warnings.append(f'At the target the level inside the garage is {indoor_after:.1f} dBA; from {HEARING_DBA:g} '
                        'dBA long exposure can harm hearing.')
    if flags['near_field_estimate']:
        warnings.append('The listener is nearer than the longer side of the door, where the level falls more slowly '
                        'than estimated; the real level may be higher.')
    warnings.append(f'With the door open, expect about {bass_loss:.1f} dB less bass below {BASS_BELOW_HZ:g} Hz, as '
                    f'{fraction * 100:.0f} % of the door wall is gone.')

    advice = [_AIM_ADVICE[inputs['speaker_orientation']],
              'Move the listening position closer to the open bay, or the speakers closer to the listeners: each '
              'halving of the distance outside recovers about 6 dB without any load on the amplifier.']
    if risk:
        advice.append('Do not turn the system up to reach this target; accept a lower level on the driveway or use a '
                      'speaker that is placed outside near the listeners.')
    elif required > 0:
        advice.append('Aim and move the speakers first, and measure on the driveway before changing any level.')
    advice.append('Leave the bass EQ flat or cut: do not make up for the open wall with EQ. Put the subwoofer near a '
                  'remaining solid wall or corner instead.')
    advice.append('Check the level at the neighbors with evaluate_driveway_spill before playing with the door open.')

    return _report(
        'open_door_coverage', violations, warnings, advice, inputs=inputs, bay_reference_distance_m=BAY_REFERENCE_M,
        distance_loss_db=distance_loss, aim_loss_db=aim_loss, predicted_driveway_spl_dba=predicted,
        door_opening_fraction=fraction, bass_boundary_loss_db=bass_loss, bass_loss_below_hz=BASS_BELOW_HZ,
        required_gain_db=required, headroom_margin_db=margin, target_reached=required == 0,
        indoor_spl_at_target_dba=indoor_after, amp_clipping_and_excursion_risk=risk, safety_flags=flags)


# ---- spill ---------------------------------------------------------------------------------------
_BARRIER_FIELDS = ('barrier_height_m', 'source_height_m', 'receiver_height_m', 'source_to_barrier_m')


def _barrier_loss(delta, blocked, frequency):
    """(Fresnel number, insertion loss in dB) of a thin barrier; the number is negative in line of sight."""
    fresnel = 2 * delta * frequency / SPEED_OF_SOUND
    if not blocked:
        return -fresnel + 0.0, 0.0
    x = math.sqrt(2 * math.pi * fresnel)
    loss = GRAZING_LOSS_DB + (20 * math.log10(x / math.tanh(x)) if x > 0 else 0.0)
    return fresnel, min(max(loss, 0.0), MAX_BARRIER_LOSS_DB)


def _barrier(distance, height, source, receiver, near):
    """The barrier block of a report. All sizes in m; ``near`` is the distance from the source to the barrier."""
    sight = _tidy(source + (receiver - source) * near / distance, 9)  # height of the direct path at the barrier
    blocked = height >= sight
    delta = max(0.0, math.hypot(near, height - source) + math.hypot(distance - near, height - receiver)
                - math.hypot(distance, receiver - source))
    bands = []
    for frequency in (*LOW_HZ, MID_HZ):
        fresnel, loss = _barrier_loss(delta, blocked, frequency)
        bands.append({'frequency_hz': frequency, 'fresnel_number': _tidy(fresnel), 'insertion_loss_db': _tidy(loss)})
    return {'line_of_sight_blocked': blocked, 'sight_line_height_m': _tidy(sight),
            'path_difference_m': _tidy(delta if blocked else -delta),
            'insertion_loss_dba_db': bands[-1]['insertion_loss_db'],
            'insertion_loss_low_frequency_db': min(band['insertion_loss_db'] for band in bands[:-1]),
            'max_insertion_loss_db': MAX_BARRIER_LOSS_DB, 'bands': bands}


def evaluate_driveway_spill(source_spl_dba, neighbor_distance_m, bass_offset_dbc_minus_dba=10.0, time_of_day='daytime',
                            ordinance_limit_dba=None, source_reference_distance_m=1.0, barrier_height_m=None,
                            source_height_m=None, receiver_height_m=None, source_to_barrier_m=None):
    """The level at a neighbor from sound that leaves the open garage, against a noise limit.

    * ``source_spl_dba``: 30 to 140 dBA, measured outside at ``source_reference_distance_m`` (1 m).
    * ``neighbor_distance_m``: horizontal, from the source to the receiver, at least the reference distance.
    * ``bass_offset_dbc_minus_dba``: how much more the source reads in dBC than in dBA, 0 to 40 dB.
    * ``time_of_day``: ``daytime`` (60 dBA), ``evening`` (55) or ``quiet_hours`` (45); ``ordinance_limit_dba`` replaces
      that limit.
    * ``barrier_height_m``, ``source_height_m``, ``receiver_height_m`` and ``source_to_barrier_m``: a thin fence or
      wall between the two on level ground. Give all four or none.

    neighbor level = source level - distance attenuation - barrier loss, for dBA with the loss at 1000 Hz, and for the
    dBC-like low-frequency level with the smaller loss of 63 and 80 Hz.

    ``compliance`` has the limit, ``margin_db`` (limit - level), ``compliant`` (margin of 0 or more) and
    ``required_cut_db`` (0 or more). It judges the dBA level only. The low-frequency level is compared with the limit
    + 10 dB, which is a planning value and not a law.

    ``dsp_cuts`` has trims of 0 dB or less: ``master_trim_db`` meets the dBA limit, ``sub_trim_db`` takes what the
    low-frequency level then still exceeds, and ``high_pass_hz`` is 40 Hz if either is needed and else None.
    """
    inputs = {'source_spl_dba': _number(source_spl_dba, 'source_spl_dba', SPL_DBA, ' dBA'),
              'neighbor_distance_m': _number(neighbor_distance_m, 'neighbor_distance_m', DISTANCE_M, ' m'),
              'bass_offset_dbc_minus_dba': _number(bass_offset_dbc_minus_dba, 'bass_offset_dbc_minus_dba',
                                                   BASS_OFFSET_DB, ' dB'),
              'time_of_day': _choice(time_of_day, 'time_of_day', tuple(ORDINANCE_DBA)),
              'ordinance_limit_dba': None if ordinance_limit_dba is None else _number(
                  ordinance_limit_dba, 'ordinance_limit_dba', LIMIT_DBA, ' dBA'),
              'source_reference_distance_m': _number(source_reference_distance_m, 'source_reference_distance_m',
                                                     REFERENCE_M, ' m')}
    sizes = (barrier_height_m, source_height_m, receiver_height_m, source_to_barrier_m)
    missing = [name for name, value in zip(_BARRIER_FIELDS, sizes) if value is None]
    if 0 < len(missing) < len(sizes):
        raise OpenDoorAdvisorError(f"{', '.join(missing)}: a barrier needs all of {', '.join(_BARRIER_FIELDS)}",
                                   'missing_field')
    for name, value, limits in zip(_BARRIER_FIELDS, sizes, (BARRIER_M, HEIGHT_M, HEIGHT_M, DISTANCE_M)):
        inputs[name] = None if missing else _number(value, name, limits, ' m')
    level, distance, offset = (inputs[name] for name in (
        'source_spl_dba', 'neighbor_distance_m', 'bass_offset_dbc_minus_dba'))
    if distance < inputs['source_reference_distance_m']:
        raise OpenDoorAdvisorError('neighbor_distance_m: must not be less than source_reference_distance_m',
                                   'conflicting_fields')
    if not missing and inputs['source_to_barrier_m'] >= distance:
        raise OpenDoorAdvisorError('source_to_barrier_m: the barrier must be nearer than the neighbor',
                                   'conflicting_fields')

    barrier = None if missing else _barrier(distance, *(inputs[name] for name in _BARRIER_FIELDS))
    mid_loss = barrier['insertion_loss_dba_db'] if barrier else 0.0
    low_loss = barrier['insertion_loss_low_frequency_db'] if barrier else 0.0
    attenuation = _tidy(_distance_loss(distance, inputs['source_reference_distance_m']))
    neighbor = _tidy(level - attenuation - mid_loss)
    neighbor_low = _tidy(level + offset - attenuation - low_loss)
    custom = inputs['ordinance_limit_dba'] is not None
    limit = inputs['ordinance_limit_dba'] if custom else ORDINANCE_DBA[inputs['time_of_day']]
    margin = _tidy(limit - neighbor)
    compliant, required_cut = margin >= 0, _tidy(max(0.0, -margin))
    low_limit = _tidy(limit + LOW_FREQUENCY_ALLOWANCE_DB)
    low_excess = _tidy(max(0.0, neighbor_low - low_limit))
    master = _cut(required_cut)
    sub = _cut(low_excess + master)         # what the master trim leaves over
    high_pass = SPILL_HIGH_PASS_HZ if master < 0 or sub < 0 else None
    flags = {'exceeds_limit': not compliant, 'tight_margin': 0 <= margin < TIGHT_MARGIN_DB,
             'low_frequency_excess': low_excess > 0,
             'bass_dominated_at_neighbor': _tidy(neighbor_low - neighbor) >= BASS_DOMINATED_DB,
             'barrier_ineffective': barrier is not None and not barrier['line_of_sight_blocked']}

    violations, warnings = [], []
    if not compliant:
        violations.append(f'The neighbor would get {neighbor:.1f} dBA, {required_cut:.1f} dB above the limit of '
                          f'{limit:g} dBA.')
    if flags['tight_margin']:
        warnings.append(f'Only {margin:.1f} dB below the limit; the estimate is not that exact.')
    if flags['low_frequency_excess']:
        warnings.append(f'The low-frequency level at the neighbor, about {neighbor_low:.1f} dBC, is above the planning '
                        f'value of {low_limit:g} dBC.')
    if flags['bass_dominated_at_neighbor']:
        warnings.append('The neighbor would hear mostly bass, which annoys at levels that a dBA limit still allows.')
    if flags['barrier_ineffective']:
        warnings.append('The neighbor can see the source over the barrier, so no barrier loss is counted.')
    elif barrier:
        warnings.append(f'The barrier takes {mid_loss:.1f} dB at {MID_HZ:g} Hz but only {low_loss:.1f} dB of the bass, '
                        'which bends over it.')
    if not custom:
        warnings.append(f'The limit of {limit:g} dBA is a typical value; check the local ordinance.')

    advice = []
    if master < 0:
        advice.append(f'Set the master trim to {master:.1f} dB or lower.')
    if sub < 0:
        advice.append(f'Set the subwoofer trim to {sub:.1f} dB or lower'
                      + (', in addition to the master trim.' if master < 0 else '.'))
    if high_pass is not None:
        advice.append(f'Set a high-pass filter at {high_pass:g} Hz or above, to keep the deepest bass from the '
                      'neighbor.')
        advice.append('Aim the speakers away from the neighbor, or close the garage door.')
    else:
        advice.append('No cut is needed; keep every trim at 0 dB or lower.')
    if barrier and flags['low_frequency_excess']:
        advice.append('Do not rely on the fence against bass; lower the subwoofer or move it further from the '
                      'neighbor.')
    advice.append('Measure at the property line in dBA and dBC, and play less late in the evening.')

    return _report(
        'driveway_spill', violations, warnings, advice, inputs=inputs, distance_attenuation_db=attenuation,
        barrier_loss_db=mid_loss, low_frequency_barrier_loss_db=low_loss,
        total_attenuation_db=_tidy(attenuation + mid_loss), barrier=barrier, neighbor_spl_dba=neighbor,
        neighbor_low_frequency_spl_dbc=neighbor_low,
        compliance={'limit_dba': limit, 'limit_source': 'given' if custom else 'default',
                    'time_of_day': inputs['time_of_day'], 'compliant': compliant, 'margin_db': margin,
                    'required_cut_db': required_cut},
        low_frequency={'planning_limit_dbc': low_limit, 'excess_db': low_excess},
        dsp_cuts={'master_trim_db': master, 'sub_trim_db': sub, 'high_pass_hz': high_pass}, safety_flags=flags)


# ---- audit ---------------------------------------------------------------------------------------
# Per kind: the function, its required and its optional fields.
_KINDS = {
    'open_door_coverage': (
        evaluate_open_door_coverage,
        ('length_m', 'width_m', 'height_m', 'door_width_m', 'door_height_m', 'indoor_spl_dba', 'driveway_distance_m',
         'target_driveway_spl_dba', 'headroom_db'),
        ('speaker_orientation',)),
    'driveway_spill': (
        evaluate_driveway_spill, ('source_spl_dba', 'neighbor_distance_m'),
        ('bass_offset_dbc_minus_dba', 'time_of_day', 'ordinance_limit_dba', 'source_reference_distance_m',
         *_BARRIER_FIELDS))}
_FLAGS = ('applied', 'live_sound_changed')
_BOOST_TEXT = re.compile(r'\+\s*\d|\bboost', re.IGNORECASE)


def _recompute(inputs):
    """(kind, genuine result) of audit inputs. Without ``kind``, the kind is the one that has all the given fields."""
    if type(inputs) is not dict:
        raise OpenDoorAdvisorError('inputs: must be an object')
    _walk(inputs, 'inputs')
    given = dict(inputs)
    if 'kind' in given:
        kind = _choice(given.pop('kind'), 'inputs.kind', tuple(_KINDS))
    else:
        kinds = [name for name, (_, required, optional) in _KINDS.items()
                 if given and all(field in required + optional for field in given)]
        if len(kinds) != 1:
            raise OpenDoorAdvisorError('inputs: the fields do not belong to one kind of plan', 'unknown_field')
        kind = kinds[0]
    function, required, optional = _KINDS[kind]
    for field in given:
        if field not in required + optional:
            raise OpenDoorAdvisorError(f'inputs.{field}: unknown field', 'unknown_field')
    for field in required:
        if field not in given:
            raise OpenDoorAdvisorError(f'inputs.{field}: is required', 'missing_field')
    return kind, function(**given)


def _differences(expected, claimed, path):
    """Yields what is wrong with ``claimed``. Types must be the same, so True is not 1 and 1 is not 1.0."""
    if type(claimed) is not type(expected):
        yield f'{path}: has the type {type(claimed).__name__} instead of {type(expected).__name__}.'
    elif type(expected) is dict:
        for key in claimed:
            if key not in expected:
                yield f'{path}.{key}: is an unknown field.'
        for key, value in expected.items():
            if key in claimed:
                yield from _differences(value, claimed[key], f'{path}.{key}')
            else:
                yield f'{path}.{key}: is missing.'
    elif type(expected) is list:
        if len(claimed) != len(expected):
            yield f'{path}: has {len(claimed)} entries instead of {len(expected)}.'
        for index, (value, item) in enumerate(zip(expected, claimed)):
            yield from _differences(value, item, f'{path}[{index}]')
    elif repr(claimed) != repr(expected):   # repr tells -0.0 from 0.0 and is exact for floats
        yield f'{path}: does not match what the inputs give.'


def _forgeries(nodes):
    """Yields what is unsafe in a result whatever its inputs are: a claim of a change, or an EQ boost."""
    for path, value in nodes:
        name = path.rpartition('.')[2]
        if name in _FLAGS and value is not False:
            yield f'{path}: must be false; this advisor never changes anything.'
        if not path.startswith(('result.recommendations', 'result.dsp_cuts')):
            continue
        if type(value) is str and _BOOST_TEXT.search(value):
            yield f'{path}: asks for a boost; only cuts are allowed.'
        elif type(value) in (int, float) and value > 0 and not name.endswith('_hz'):
            yield f'{path}: is a positive gain; only cuts are allowed.'


def audit_open_door_plan(inputs, result):
    """audit_open_door_plan(inputs: dict, result: dict) -> dict: check a result of this module against its inputs.

    ``inputs`` has the keyword arguments of the function that made the result, and optionally ``kind``, which is
    ``open_door_coverage`` or ``driveway_spill``. Without it the kind follows from the field names. The ``inputs`` of
    a result can be given as they are.

    The whole result is worked out again and must be the same in every field, type and digit.

    ``ok`` says that the result is genuine, **not** that the plan is good: an honest result that reports a clipping
    risk is ``ok``, and its warnings are passed on. ``recomputed_ok`` is that of the plan itself, or None if it could
    not be worked out.

    This never raises: whatever cannot be read is an error.
    """
    errors, warnings, kind, plan_ok = [], [], None, None
    try:
        kind, expected = _recompute(inputs)
        plan_ok = expected['ok']
        if type(result) is not dict:
            raise OpenDoorAdvisorError('result: must be an object')
        errors.extend(_forgeries(_walk(result, 'result')))
        errors.extend(_differences(expected, result, 'result'))
        warnings.extend(f'Stated by the plan: {text}' for text in expected['warnings'])
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        errors.append(error.message if type(error) is OpenDoorAdvisorError
                      else f'the plan could not be read completely ({type(error).__name__})')
    if len(errors) > MAX_LISTED:
        errors[MAX_LISTED:] = [f'{len(errors) - MAX_LISTED} more errors.']
    return {'schema_version': SCHEMA_VERSION, 'kind': 'audit', 'applied': False, 'live_sound_changed': False,
            'ok': not errors, 'status': 'fail' if errors else 'pass', 'audited_kind': kind, 'recomputed_ok': plan_ok,
            'errors': errors, 'warnings': warnings, 'safety_note': SAFETY_NOTE}
