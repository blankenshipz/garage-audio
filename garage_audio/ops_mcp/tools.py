"""Tool registry and the server-side permission gate.

Gate model (documented in docs/ops-mcp.md): every tool is always *listed* so the
agent can see what exists, but disabled tools are marked in their description and
annotations and are refused by ``call`` before any handler or client runs.

Access levels:
- ``read``     observes only; always allowed.
- ``local``    writes only the server's private state directory (measurement history,
               proposals); never touches the audio system; always allowed.
- ``write``    changes the running system (recovery, DSP, pause/stop); needs allow_write.
- ``playback`` starts/changes audible playback or volume in Music Assistant; needs
               allow_write AND allow_playback.
- ``measure``  plays measurement signals through the stack / records the measurement
               microphone; needs allow_write AND allow_measure.
- ``delegate`` agent_ask: the on-platform agent can use every dashboard tool, so it needs all three
               allow_* flags and no require_approval (it would get around a tightened server).
- ``stop``     measure_abort: only stops what this server started; always allowed.

All flags are on by default: the agent can just make changes. They are the operator's switches to
tighten this server; ``require_approval`` adds a root-held approval record for audible measurements
and DSP changes (approval.py). The speaker-safety limits (safety.py) hold with any setting.

``TOOLS`` is the one list. ``TOOL_COUNT`` and ``registry()`` describe it, including which tool of the
canonical MCP server (capability_registry) does the same job, so nothing has to hardcode a number.
"""
import logging
from dataclasses import dataclass
from typing import Callable

from .. import (acoustic_history, amp_matching, audit_report, bom_advisor, cabling_advisor, coverage_advisor, crossover_advisor,
               diffuser_advisor, dsp_linter, enclosure_advisor, environment_advisor, fleet_profiles, gain_staging, imaging_advisor, limiter_advisor, listening_test_advisor,
               loudness_planner, maintenance_advisor, measurement_qa, multisub_optimizer, noise_floor_advisor,
               passive_crossover_advisor, phase_advisor, placement_advisor, power_grounding_advisor, profile_diff_advisor,
               rack_thermal_advisor, room_acoustics, room_decay, source_routing,
               target_curves, treatment_planner, zone_sync)
from ..agent_runtime import RUN_SECONDS
from ..audio_config import CROSSOVER_TYPES, FILTER_TYPES
from ..capability_registry import BOUNDS, REGISTRY, CapabilityError
from . import (acoustics_ops, amp_matching_ops, approval, automation_ops, bom_linter_ops, bundles, diagnostics, discovery, dsp,
               enclosure_ops, field_advisor_ops, guided_tuning, health, history_ops, limiter_ops, loudness_ops,
               maintenance_cabling_ops, measure, measure_cal, measure_session,
               measurement_qa_ops, music, placement_ops, power_ops, recovery, room, room_model, room_multisub_ops, scenes,
               spatial_advisor_ops, sync_gain_ops, thermal_xover_diffuser_ops, treatment_ops, worker_dsp)
from .config import CHANNELS, MEASURE_CHANNELS, SMOOTHING
from .errors import OpsError
from .schema import validate

LOG = logging.getLogger('garage_audio.ops_mcp')

READ, LOCAL, WRITE, PLAYBACK, MEASURE, STOP, DELEGATE = ACCESS_LEVELS = (
    'read', 'local', 'write', 'playback', 'measure', 'stop', 'delegate')
ACTING = (WRITE, PLAYBACK, MEASURE, STOP, DELEGATE)


@dataclass(frozen=True)
class Tool:
    name: str
    access: str
    description: str
    schema: dict
    handler: Callable


def obj(properties=None, required=(), **extra):
    return {'type': 'object', 'properties': properties or {}, 'required': list(required),
            'additionalProperties': False, **extra}


NUM = {'type': 'number'}
REASON = {'type': 'string', 'maxLength': 200, 'description': 'Short reason, stored with the automatic backup (legacy '
          'mode; the worker keeps none).'}
PLAYER = {'type': 'string', 'minLength': 1, 'maxLength': 256, 'description': 'Music Assistant player_id.'}
CHANNEL = {'type': 'string', 'enum': list(CHANNELS)}
# Room proposals also take the worker's speaker roles (2.2, bi-amp); refused outside worker mode.
SPEAKERS = tuple(CHANNELS) + room.ROLES
SPEAKER = {'type': 'string', 'enum': list(SPEAKERS),
           'description': 'left, right or sub; worker mode also takes one speaker role of the active layout.'}


def _bound(name, unit):
    """A number whose range is in the text only: a value outside it is refused as ``safety_limit``."""
    low, high = BOUNDS[name]
    return {'type': 'number', 'description': f'{low:g} to {high:g} {unit}.'}


EQ_ITEM = obj({'type': {'type': 'string', 'enum': list(FILTER_TYPES)}, 'freq': NUM, 'q': NUM, 'gain': NUM},
              ['freq', 'q', 'gain'])
EQ_LIMITS_TEXT = REGISTRY.get('dsp_eq_set').safety_notes.split('Applied at once')[0].strip()
SNAPSHOT_ID = {'type': 'string', 'pattern': '^[a-f0-9]{32}$', 'description': 'id from dsp_snapshot_list.'}
APPLIED = ('Applies at once and stays; it stops playback and takes effect at the next Play. room_revert_correction '
           'with the returned worker_proposal_id undoes it. With require_approval it first returns awaiting_human_approval '
           'with the command for the user.')
WORKER_ONLY = 'Worker mode only. '
PER_CHANNEL = lambda low, high: obj({c: {'type': 'number', 'minimum': low, 'maximum': high} for c in SPEAKERS},  # noqa: E731
                                    minProperties=2)
ID = {'type': 'string', 'pattern': r'^[0-9]{8}T[0-9]{6}\.[0-9]{6}Z-[0-9a-f]{8}$'}
WORKER_ID = {'type': 'string', 'pattern': r'^[0-9a-f]{64}$',
             'description': 'worker_proposal_id returned by room_apply_correction (64 hex characters).'}
TARGET = obj({'tilt_db_per_octave': {'type': 'number', 'minimum': -3, 'maximum': 3},
              'bass_shelf_db': {'type': 'number', 'minimum': -12, 'maximum': 12},
              'bass_shelf_hz': {'type': 'number', 'minimum': 20, 'maximum': 500}})
CORRECTION = {'measurement_id': ID,
              'target': TARGET,
              'freq_min_hz': {'type': 'number', 'minimum': 20, 'maximum': 20000},
              'freq_max_hz': {'type': 'number', 'minimum': 20, 'maximum': 20000},
              'smoothing_octaves': {'type': 'number', 'minimum': 0, 'maximum': 1},
              'tolerance_db': {'type': 'number', 'minimum': 0.1, 'maximum': 10}}
MCHANNEL = {'type': 'string', 'enum': list(MEASURE_CHANNELS)}
UNITS = {'type': 'string', 'enum': list(room_model.UNITS), 'description': 'Length unit of the values (default m).'}
LEN = {'type': 'number', 'minimum': 0, 'maximum': 5000}  # any unit; metric bounds are checked after conversion
POINT = obj({'x': LEN, 'y': LEN, 'z': LEN})
DIMS = obj({'length': LEN, 'width': LEN, 'height': LEN})
LISTEN_NAMES = ('main',) + tuple(f'seat{i}' for i in range(2, 9))
LISTEN = {'type': 'string', 'enum': list(LISTEN_NAMES)}
TEXT = {'type': 'string', 'maxLength': 500}
PROFILE = obj({
    'dimensions_m': DIMS,
    'shape': TEXT, 'notes': {'type': 'string', 'maxLength': 2000},
    'speakers': obj({name: POINT for name in room_model.SPEAKERS}),
    'listening_positions': obj({name: obj({'x': LEN, 'y': LEN, 'ear_height': LEN, 'label': TEXT})
                                for name in LISTEN_NAMES}),
    'seating': obj({'width': LEN, 'depth': LEN}),
    'obstacles': {'type': 'array', 'items': TEXT, 'maxItems': 20}})
AVERAGE = {'type': 'string', 'enum': ['power', 'vector']}
MIC_MODEL = {'type': 'string', 'pattern': r'^[A-Za-z0-9][A-Za-z0-9 ._-]{0,39}$',
             'description': 'Microphone model, e.g. UMIK-1 or UMIK-2 (other models: provider "url" or an import).'}
MIC_SERIAL = {'type': 'string', 'pattern': measure_cal.SERIAL_PATTERN,
              'description': 'Serial number printed on the microphone, XXX-XXXX (7 digits).'}
PLAN = {'positions': {'type': 'integer', 'minimum': 4, 'maximum': 8},
        'radius_m': {'type': 'number', 'minimum': 0.1, 'maximum': 1.5},
        'ear_height_m': {'type': 'number', 'minimum': 0.3, 'maximum': 2.5},
        'listening_position': LISTEN, 'mic_orientation': {'type': 'string', 'enum': ['90', '0']}}

def agent_ask(ctx, args):
    """One request to the on-platform agent, which runs in the dashboard application."""
    client = getattr(ctx.clients, 'worker', None)
    if not ctx.config.worker_mode or client is None:
        raise OpsError('worker_not_configured', 'agent_ask runs in the dashboard application: set worker.url and '
                       'worker.token_file in the ops server configuration')
    reply = client.envelope('agent_ask', args, timeout=RUN_SECONDS + 30)
    if reply['ok']:
        if 'result' not in reply:
            raise OpsError('agent_failed', 'the on-platform agent answered without a result')
        return reply['result']
    # The reply comes from another process: use only the parts that have the expected type.
    error = reply.get('error') if isinstance(reply.get('error'), dict) else {}
    code, message, requirements, details = (error.get(k) for k in ('code', 'message', 'requirements', 'details'))
    refusal = OpsError(code if isinstance(code, str) and code else 'agent_failed',
                       message if isinstance(message, str) and message else 'the on-platform agent failed',
                       requirements=requirements if isinstance(requirements, list) else [])
    if isinstance(details, dict):  # not as keyword arguments: any key may occur
        refusal.details.update((k, v) for k, v in details.items() if k not in ('code', 'message', 'requirements'))
    raise refusal


def _scene(name, access, handler, note=''):
    """A scene tool with the schema and the text of the registry, in the tool names of this server."""
    spec = REGISTRY.get(name)
    prefix = WORKER_ONLY if name in scenes.WORKER_ONLY else ''
    return Tool(name, access, prefix + worker_dsp.advice(spec.full_description) + note, spec.input_schema, handler)


TUNING_PROFILE = {'type': 'string', 'pattern': '^[A-Za-z0-9][A-Za-z0-9_-]{0,59}$',
                  'description': 'Name for the saved profile: letters, digits, "-" and "_".'}
TUNING_NOTE = (' Offline: plays nothing, contacts nothing and does not change the live sound; writes only the private '
               'state of this server.')
BUNDLE = {'type': 'object', 'description': 'The whole bundle document, unchanged: "bundle" from a bundle_export result.'}
BUNDLE_MODE = {'type': 'string', 'enum': list(bundles.MODES), 'description': 'merge (default) adds and updates; replace '
               'also deletes the stored records that the bundle does not have.'}
BUNDLE_NOTE = (' Only records in the state directory of this server: plays nothing, contacts nothing and does not '
               'change the live sound. In worker mode the scenes and snapshots of the dashboard are not among them.')


def _range(limits, unit):
    """Like ``_bound``: the range is only text, so that the engine refuses the value as a safety limit."""
    return f'{limits[0]:g} to {limits[1]:g} {unit}.'


HHMM = {'type': 'string', 'pattern': f'^{source_routing.HHMM.pattern}$', 'description': 'HH:MM, 00:00 to 23:59.'}
DAY = {'type': 'string', 'enum': list(source_routing.DAYS)}
SOURCE = {'type': 'string', 'enum': list(source_routing.CANONICAL_SOURCES)}
RULE_ID = {'type': 'string', 'pattern': f'^{source_routing.RULE_ID.pattern}$'}
RULE = {
    'id': RULE_ID,
    'name': {'type': 'string', 'minLength': 1, 'maxLength': source_routing.MAX_NAME},
    'enabled': {'type': 'boolean', 'description': 'Default true.'},
    'priority': {'type': 'integer', 'minimum': source_routing.PRIORITY[0], 'maximum': source_routing.PRIORITY[1],
                 'description': f'The lowest number wins (default {source_routing.DEFAULT_PRIORITY}).'},
    'source': SOURCE,
    'window': {**obj({'start_hhmm': HHMM, 'end_hhmm': HHMM,
                      'days': {'type': ['array', 'null'], 'items': DAY, 'minItems': 1, 'uniqueItems': True,
                               'description': 'Days on which the window starts; null for every day.'}}),
               'type': ['object', 'null'],
               'description': 'Local wall-clock time; may run past midnight. null: the rule always applies.'},
    'actions': obj({
        'scene_id': {'type': ['string', 'null'], 'pattern': f'^{source_routing.SCENE_ID.pattern}$'},
        **{name: {'type': [kind, 'null'], 'description': _range(automation_ops.RULE_LIMITS[name], unit)}
           for name, kind, unit in (('max_volume_pct', 'integer', '%'),
                                    ('default_volume_pct', 'integer', '%, not above max_volume_pct'),
                                    ('max_play_minutes', 'integer', 'minutes'),
                                    ('cut_only_trim_db', 'number', 'dB; it can only cut'))},
        'notes': {'type': ['string', 'null'], 'minLength': 1, 'maxLength': source_routing.MAX_NOTES}},
        minProperties=1)}
TARGET_ID = {'type': 'string', 'pattern': f'^{fleet_profiles.TARGET_ID_PATTERN}$'}
FLEET_TAG = {'type': 'string', 'minLength': 1, 'maxLength': fleet_profiles.MAX_TAG_CHARS}
FLEET_TARGET = obj({
    'target_id': TARGET_ID,
    'name': {'type': 'string', 'minLength': 1, 'maxLength': fleet_profiles.MAX_NAME_CHARS},
    'topology': {'type': 'string', 'enum': list(fleet_profiles.TOPOLOGIES)},
    'has_subwoofer': {'type': 'boolean', 'description': 'Default: follows the topology.'},
    'tweeter_hpf_floor_hz': {'type': ['number', 'null'],
                             'description': 'Lowest tweeter high-pass a bundle may have for this target: '
                                            + _range(fleet_profiles.TWEETER_FLOOR_HZ, 'Hz')},
    'tags': {'type': 'array', 'maxItems': fleet_profiles.MAX_TAGS, 'items': FLEET_TAG},
    'notes': {'type': 'string', 'maxLength': fleet_profiles.MAX_NOTES_CHARS},
    'current_bundle_digest': {'type': ['string', 'null'], 'pattern': f'^{fleet_profiles.DIGEST_PATTERN}$'},
    'last_drift_status': {'type': ['string', 'null'], 'enum': [*fleet_profiles.DRIFT_STATUSES, None]}}, ['target_id'])
ROUTING_NOTE = (' Rules are stored data in the state directory of this server: nothing plays, no volume is set and no '
                'scene is applied.')
FLEET_NOTE = ' Contacts no target and imports no bundle.'


def _within(limits, unit, text=''):
    """A number whose range the schema enforces. For a safety limit use ``_range`` instead."""
    return {'type': 'number', 'minimum': limits[0], 'maximum': limits[1],
            'description': f'{limits[0]:g} to {limits[1]:g} {unit}.{text}'}


CURVE_ID = {'type': 'string', 'minLength': 1, 'maxLength': 64}
CURVE_POINT = obj({'freq_hz': _within(target_curves.FREQ_HZ, 'Hz'), 'db': _within(target_curves.TARGET_DB, 'dB')},
                  ['freq_hz', 'db'])
CURVE = obj({
    'id': {**CURVE_ID, 'description': 'Lower-case letters, digits, "_" or "-", starting with a letter or digit.'},
    'name': {'type': 'string', 'minLength': 1, 'maxLength': target_curves.MAX_NAME},
    'description': {'type': 'string', 'maxLength': target_curves.MAX_DESCRIPTION},
    'points': {'type': 'array', 'items': CURVE_POINT, 'minItems': 2, 'maxItems': target_curves.MAX_POINTS,
               'description': 'Frequencies must strictly increase. Linear in log frequency between the points, level '
                              'outside them.'}}, ['id', 'name', 'points'])
# The engine limits the length: a maxItems this large is slow to test and tells a client nothing.
LEVELS = {'type': 'array', 'items': NUM, 'minItems': 3}
MEASURED = {
    'measurement': {**obj({
        'freqs_hz': LEVELS, 'db': LEVELS,
        'bands': {'type': 'array', 'minItems': 3, 'items': obj({'freq_hz': NUM, 'db': NUM}, ['freq_hz', 'db'])}}),
        'description': 'Either freqs_hz and db, or bands. Instead of the top-level freqs_hz and db.'},
    'freqs_hz': {**LEVELS, 'description': f'Strictly increasing, 3 to {target_curves.MAX_MEASUREMENT_POINTS} points.'},
    'db': {**LEVELS, 'description': 'One level for each frequency.'}}
SPEED = _within(room_acoustics.SPEED_MPS, 'm/s', f' Default {room_acoustics.SPEED_OF_SOUND_MPS:g}.')
ROOM_SIZE = {name: _within(room_acoustics.ROOM_M, 'm') for name in acoustics_ops.ROOM}
ROOM_OPTIONS = {'rt60_s': _within(room_acoustics.RT60_S, 's', f' Default {room_acoustics.DEFAULT_RT60_S:g}, an estimate; '
                                  'sets the Schroeder frequency.'),
                'max_freq_hz': _within(room_acoustics.MAX_FREQ_HZ, 'Hz', ' Default 300.')}
WALL_DISTANCES = {name: _within(room_acoustics.BOUNDARY_M, 'm') for name in acoustics_ops.WALLS}
# Parts of the two analyses that the classification reads; it ignores the others.
ROOM_ANALYSIS = {
    'type': 'object', 'required': ['modes', 'schroeder'], 'description': 'room_analysis from room_modes_analyze, instead '
    'of the room dimensions.', 'properties': {
        'modes': {'type': 'array', 'items': {
            'type': 'object', 'required': ['label', 'kind', 'axis', 'frequency_hz'], 'properties': {
                'label': {'type': 'string', 'minLength': 1, 'maxLength': 40},
                'kind': {'type': 'string', 'enum': list(room_acoustics.KINDS.values())},
                'axis': {'type': ['string', 'null'], 'enum': [*room_acoustics.DIMENSIONS, None]},
                'frequency_hz': NUM}}},
        'schroeder': {'type': 'object', 'required': ['frequency_hz'], 'properties': {'frequency_hz': NUM}}}}
SBIR_ANALYSIS = {
    'type': 'object', 'required': ['boundaries'], 'description': 'sbir_analysis from room_sbir_analyze, instead of the '
    'boundary distances.', 'properties': {
        'boundaries': {'type': 'array', 'maxItems': len(acoustics_ops.WALLS), 'items': {
            'type': 'object', 'required': ['boundary', 'distance_m', 'null_hz', 'reinforcement_hz'], 'properties': {
                'boundary': {'type': 'string', 'enum': [name[:-2] for name in acoustics_ops.WALLS]},
                'distance_m': NUM, 'null_hz': NUM, 'reinforcement_hz': NUM}}}}}


def _driver(role):
    """A preset name or the specs of one driver; the advisor checks the ranges."""
    kind = crossover_advisor.ROLE_KIND[role]
    presets = [name for name, preset in crossover_advisor.DRIVER_PRESETS.items() if preset['kind'] == kind]
    specs = {'name': {'type': 'string', 'minLength': 1, 'maxLength': crossover_advisor.MAX_NAME},
             'fs_hz': {**NUM, 'description': 'Resonance frequency from the data sheet.'},
             'sensitivity_db': NUM, 'f_low_hz': NUM, 'f_high_hz': NUM}
    if role == 'sub':
        specs.update(enclosure={'type': 'string', 'enum': ['sealed', 'ported']},
                     port_tuning_hz={**NUM, 'description': 'Required for a ported enclosure.'})
    return {'anyOf': [{'type': 'string', 'enum': presets}, obj(specs, ['enclosure'] if role == 'sub' else ())],
            'description': f'Preset name or specs (default {crossover_advisor.ROLE_DEFAULT[role]}).'}


PLAN_NOTE = ' Only a plan: applies nothing, plays nothing and contacts nothing.'
CURVE_NOTE = (' Curves are stored data in the state directory of this server: nothing plays and the live sound does not '
              'change.')
HISTORY_NOTE = (' Snapshots are stored data in the state directory of this server: nothing plays and the live sound does not '
                'change.')
HISTORY_ID = {'type': 'string', 'minLength': 1, 'maxLength': 64}  # the handler checks the form and says what it should be


def _short(limit, text=''):
    return {'type': 'string', 'minLength': 1, 'maxLength': limit, **({'description': text} if text else {})}


# Room decay. The engine checks the values inside the open objects and says what is wrong.
ROOM_TYPE = {'type': 'string', 'enum': list(room_decay.ROOM_TYPES),
             'description': f'Sets the target limits. Default {room_decay.DEFAULT_ROOM_TYPE}.'}
SURFACE = {'anyOf': [{'type': 'string', 'enum': list(room_decay.SURFACES)},
                     {'type': 'number', 'minimum': room_decay.UNIFORM_ABSORPTION[0],
                      'maximum': room_decay.UNIFORM_ABSORPTION[1]}],
           'description': 'Surfaces of the room, or one absorption coefficient for all of them. Default: typical for '
                          'room_type. Only with the room dimensions.'}
BAND_DECAY = {'anyOf': [NUM, {'type': 'object'}]}
DECAY_FIELDS = ('RT60 in seconds, or an object with rt60_s and optional ' + ', '.join(
    name for name in (*room_decay.BAND_FIELDS, *room_decay.CLARITY_FIELDS) if name != 'rt60_s') + '.')
DECAY_SIDE = ('profile from room_decay_analyze, or its input as an object: bands with optional broadband, samples with '
              'sample_rate_hz, or length_m, width_m and height_m with optional surface.')
# Multiple subwoofers. Safety limits are only text, so that a value outside them is refused as unsafe.
METRES_3 = {'type': 'array', 'items': NUM, 'minItems': 3, 'maxItems': 3}
SUB_RATE = {'type': 'integer', 'minimum': multisub_optimizer.SAMPLE_RATE_HZ[0],
            'maximum': multisub_optimizer.SAMPLE_RATE_HZ[1],
            'description': f'Default {multisub_optimizer.DEFAULT_SAMPLE_RATE_HZ}.'}
SUB_TUNING = {'anyOf': [NUM, {'type': 'array', 'items': {'type': ['number', 'null']},
                              'minItems': multisub_optimizer.SUB_COUNT[0], 'maxItems': multisub_optimizer.SUB_COUNT[1]},
                        {'type': 'object'}],
              'description': 'Port tuning of the ported subs: ' + _range(multisub_optimizer.PORT_TUNING_HZ, 'Hz')
                             + ' One value for all subs, a list with one value or null per sub, or an object by sub name. '
                             'Always give it for a ported sub: it needs a subsonic high-pass.'}
SUB_SYSTEM = {
    'responses': {**obj({
        'freqs_hz': {**LEVELS, 'description': 'Strictly increasing; the points from 20 to 120 Hz are used.'},
        'responses': {'type': 'array', 'minItems': multisub_optimizer.SUB_COUNT[0],
                      'maxItems': multisub_optimizer.SUB_COUNT[1],
                      'items': {'type': 'array', 'minItems': multisub_optimizer.SEAT_COUNT[0],
                                'maxItems': multisub_optimizer.SEAT_COUNT[1], 'items': {'type': 'object'}},
                      'description': 'For each sub, for each seat: an object with the lists mag_db and phase_deg, or re '
                                     'and im, one value per frequency.'},
        'sub_names': {'type': 'array', 'items': _short(multisub_optimizer.MAX_NAME)},
        'seat_names': {'type': 'array', 'items': _short(multisub_optimizer.MAX_NAME)}}, ['freqs_hz', 'responses']),
        'description': 'Measured responses, each sub alone at each seat, with one shared timing reference. Instead of a '
                       'room.'},
    'preset': {'type': 'string', 'enum': list(multisub_optimizer.ROOM_PRESETS),
               'description': 'Calculate a room with these positions; dimensions_m may change its size.'},
    'dimensions_m': {**METRES_3, 'description': 'Length, width and height of the room to calculate.'},
    'subs_m': {'type': 'array', 'items': METRES_3, 'minItems': multisub_optimizer.SUB_COUNT[0],
               'maxItems': multisub_optimizer.SUB_COUNT[1],
               'description': 'Position [x, y, z] of each sub from one floor corner. Not with preset.'},
    'seats_m': {'type': 'array', 'items': METRES_3, 'minItems': multisub_optimizer.SEAT_COUNT[0],
                'maxItems': multisub_optimizer.SEAT_COUNT[1],
                'description': 'Position [x, y, z] of each seat, at ear height. Not with preset.'},
    'rt60_s': _within(multisub_optimizer.RT60_S, 's', f' Decay of the calculated room. Default '
                                                      f'{multisub_optimizer.DEFAULT_RT60_S:g}.'),
    'freqs_hz': {**LEVELS, 'description': 'Frequencies for the calculated room, 20 to 120 Hz. Default: 24 per octave.'}}
SUB_LIMITS = (f'delay_ms {_range(multisub_optimizer.DELAY_MS, "ms")[:-1]}, trim_db '
              f'{_range(multisub_optimizer.TRIM_DB, "dB")[:-1]}, polarity normal or inverted')
SUB_PEQ = (f'At most {multisub_optimizer.MAX_PEQ} bands with freq_hz, gain_db ('
           f'{_range(multisub_optimizer.PEQ_GAIN_DB, "dB")[:-1]}) and q.')
# Loudness and the SPL budget.
LOUDNESS_CONTOUR = {
    'listening_spl_db': _within(loudness_planner.LISTENING_SPL_DB, 'dB SPL', ' Average level at the seat. Default '
                                                                            f'{loudness_planner.DEFAULT_LISTENING_SPL_DB:g}.'),
    'reference_spl_db': _within(loudness_planner.REFERENCE_SPL_DB, 'dB SPL', ' Level whose tonal balance is kept. '
                                                                            'Default 80.'),
    'strength': {'type': 'number', 'minimum': loudness_planner.STRENGTH[0], 'maximum': loudness_planner.STRENGTH[1],
                 'description': 'Share of the full compensation, 0 to 1. Default 0.75.'},
    'max_cut_db': _within(loudness_planner.MAX_CUT_DB, 'dB', ' Deepest cut. Default -12.'),
    'sample_rate_hz': {'type': 'integer', 'minimum': loudness_planner.SAMPLE_RATE_HZ[0],
                       'maximum': loudness_planner.SAMPLE_RATE_HZ[1],
                       'description': f'Default {loudness_planner.DEFAULT_SAMPLE_RATE_HZ}.'}}


def _above_zero(limit, unit, text):
    return {'type': 'number', 'exclusiveMinimum': 0, 'maximum': limit,
            'description': f'Above 0, at most {limit:g} {unit}. {text}'}


SPL_BUDGET = {
    'sensitivity_db_1w1m': _within(loudness_planner.SENSITIVITY_DB, 'dB SPL', ' One speaker, 1 W at 1 m. Default 88.'),
    'amp_power_watts': _above_zero(loudness_planner.AMP_WATTS, 'W', 'Rated power per speaker. Default 100.'),
    'distance_m': _above_zero(loudness_planner.DISTANCE_M, 'm', 'Speakers to the seat. Default 3.'),
    'speaker_count': {'type': 'integer', 'enum': list(loudness_planner.SPEAKER_COUNTS), 'description': 'Default 2.'},
    'boundary_gain_db': {'type': 'number', 'enum': list(loudness_planner.BOUNDARY_GAINS_DB),
                         'description': 'Gain in dB from walls near the speakers. Default 0.'},
    'crest_factor_db': _within(loudness_planner.CREST_FACTOR_DB, 'dB', ' Peak above average of the music. Default 12.'),
    'target_avg_spl_db': _within(loudness_planner.TARGET_SPL_DB, 'dB SPL', ' Average level wanted at the seat. '
                                                                          'Default 78.'),
    'thermal_power_limit_watts': _above_zero(loudness_planner.AMP_WATTS, 'W', 'What one speaker takes continuously. '
                                                                              'Without it, thermal overload is not checked.'),
    'pre_attenuation_db': _within(loudness_planner.PRE_ATTENUATION_DB, 'dB', ' Digital level already given up before the '
                                                                            'amplifier. Default 0.')}
# Multi-zone sync and gain staging. The engines check what is inside the open objects and say what is wrong.
SYNC_RATE = _within(zone_sync.SAMPLE_RATE_HZ, 'Hz', f' Default {zone_sync.DEFAULT_SAMPLE_RATE_HZ}.')
SYNC_ZONE = (
    f'{zone_sync.MIN_ZONES} to {zone_sync.MAX_ZONES} zones. Each: zone_id (required), optional preset ('
    + ', '.join(zone_sync.TRANSPORT_PRESETS) + '), and what wins over it: network_jitter_ms, snapcast_buffer_ms, '
    f'camilladsp_chunk_ms and dac_latency_ms (each {_range(zone_sync.LATENCY_MS, "ms")[:-1]}), chunksize and fir_taps '
    f'(whole samples, 0 to {zone_sync.MAX_SAMPLES}), acoustic_distance_m ({_range(zone_sync.DISTANCE_M, "m")[:-1]}), '
    'sample_rate_hz, and adjacent_to: a list of objects with zone_id and doorway_distance_m. A latency that is not given '
    'counts as 0.')
GAIN_ANALYSIS = {
    'dac_preset': {'type': 'string', 'enum': list(gain_staging.DAC_PRESETS),
                   'description': 'Class of the DAC: output level and dynamic range. Default '
                                  f'{gain_staging.DEFAULT_PRESET}, if no level is given.'},
    'dac_max_vrms': _within(gain_staging.VOLTAGE_VRMS, 'Vrms', ' Output at 0 dBFS; wins over the preset.'),
    'dac_max_dbu': _within(gain_staging.LEVEL_DBU, 'dBu', ' The same as dac_max_vrms in dBu; give only one of them.'),
    'dac_dynamic_range_db': _above_zero(gain_staging.MAX_DYNAMIC_RANGE_DB, 'dB', 'Default: that of the preset, or else '
                                        f'{gain_staging.DEFAULT_DYNAMIC_RANGE_DB:g}.'),
    'digital_trim_db': _within(gain_staging.CUT_DB, 'dB', ' Digital cut before the limiter. Default 0.'),
    'limiter_ceiling_db': _within(gain_staging.CUT_DB, 'dBFS', ' Default -1.'),
    'analog_pad_db': _within(gain_staging.CUT_DB, 'dB', ' Analog cut between DAC and amplifier. Default 0.'),
    'amp_input_sensitivity_vrms': _within(gain_staging.VOLTAGE_VRMS, 'Vrms', ' Input for the rated power. Default 1.4.'),
    'amp_gain_db': _within(gain_staging.AMP_GAIN_DB, 'dB', ' Voltage gain of the amplifier. Default 26.'),
    'speaker_sensitivity_db_1w1m': _above_zero(gain_staging.MAX_SENSITIVITY_DB, 'dB SPL', '1 W at 1 m. Default 88.'),
    'speaker_impedance_ohm': _above_zero(gain_staging.MAX_IMPEDANCE_OHM, 'ohm', 'Default 8.'),
    'distance_m': _above_zero(gain_staging.MAX_DISTANCE_M, 'm', 'Speaker to the listener. Default 2.5.')}
MATRIX_ROLES = 'Roles: ' + '; '.join(
    f"{name}: {', '.join(roles or ('zone1_left', 'zone1_right', 'zone2_left and so on'))}"
    for name, roles in gain_staging.TOPOLOGY_ROLES.items()) + '.'

# Measurement quality. The engine judges the values, so a bad level is a result with safe false, not a refusal.
QA_NOTE = ' Uses only its arguments: reads no files and accepts no paths.' + PLAN_NOTE
QA_CAL_TEXT = {'type': 'string', 'description': 'Full text of a REW, UMIK-1 or generic calibration file, with its line '
                                                'breaks. Not a path or file name.'}
QA_ORIENTATION = {'type': 'string', 'enum': list(measurement_qa.ORIENTATIONS),
                  'description': 'Orientation the calibration has to be for: 0deg points at the speaker, 90deg at the '
                                 'ceiling. Default: not checked.'}
QA_BANDS = ('by band (' + ', '.join(f'{name} {low:g}-{high:g} Hz' for name, (low, high) in
                                    measurement_qa.BAND_RANGES_HZ.items())
            + '), each an object with signal_db and noise_db together, snr_db or level_db.')
QA_SWEEP = {
    'playback_level_dbfs': {**NUM, 'description': 'Level the sweep was played at. Required without sweep. Above '
                                                  f'{measurement_qa.MAX_PLAYBACK_LEVEL_DBFS:g} dBFS always fails.'},
    'peak_input_dbfs': {**NUM, 'description': 'Highest level at the microphone input. Required without sweep.'},
    'noise_floor_dbfs': {**NUM, 'description': 'Noise level at the microphone input.'},
    'loopback_drift_ms': {**NUM, 'description': 'Drift of the loopback reference.'},
    'timing_jitter_ms': {**NUM, 'description': 'Timing jitter.'},
    'thd_pct': {**NUM, 'description': 'Distortion in percent, 0 or more.'},
    'bands': {'type': 'object', 'description': 'Levels ' + QA_BANDS},
    'label': _short(measurement_qa.MAX_LABEL_LENGTH, 'Name of the sweep, printable text.')}


ASK, ANALYZE, REMEDIATE = (REGISTRY.get(name) for name in ('agent_ask', 'diagnostics_analyze', 'diagnostics_remediate'))
# Plain objects: the engine checks every field and names the wrong one.
PLACEMENT_ROOM = {'type': 'object', 'description': 'length_m and width_m ({:g} to {:g}), height_m ({:g} to {:g}).'.format(
    *placement_advisor.FLOOR_PLAN_M, *placement_advisor.HEIGHT_M)}
PLACEMENT_ANGLE = _within(placement_advisor.PREFERRED_ANGLE_DEG, 'degrees',
                          f' Stereo angle at the seat to aim for, default {placement_advisor.IDEAL_ANGLE_DEG:g}.')
PLACEMENT_RT60 = _within(room_acoustics.RT60_S, 's', ' Adds an estimate of direct to reverberant sound to the result.')
PLACEMENT_AXES = ('x_m from the left wall, y_m from the front wall (behind the speakers) and z_m above the floor, in metres, '
                  'seen from the seat facing the speakers')
# Speaker protection. The engine checks what is inside a plan and which values fit together.
LIMITER_DESIGN = {
    'driver_preset': {'type': 'string', 'enum': list(limiter_advisor.DRIVER_PRESETS),
                      'description': 'Class of the driver; every other argument wins over it. limiter_design with '
                                     'list_presets shows the values.'},
    'driver_type': {'type': 'string', 'enum': list(limiter_advisor.DRIVER_TYPES),
                    'description': 'Required without driver_preset.'},
    'enclosure': {'type': 'string', 'enum': list(limiter_advisor.ENCLOSURES),
                  'description': 'Default: that of the preset, otherwise sealed. A tweeter cannot be ported.'},
    'rms_power_w': _within(limiter_advisor.POWER_W, 'W', ' Continuous (AES or RMS) rating of the driver, not peak or music '
                                                         'power. Required without driver_preset.'),
    'impedance_ohms': _within(limiter_advisor.IMPEDANCE_OHMS, 'ohm', ' Nominal. Required without driver_preset.'),
    'sensitivity_db': _within(limiter_advisor.SENSITIVITY_DB, 'dB SPL', ' 1 W at 1 m. Only for sound levels.'),
    'ported_tuning_hz': _within(limiter_advisor.PORT_TUNING_HZ, 'Hz', ' Required for a ported enclosure, refused for the '
                                                                      'others.'),
    'amp_power_w': _within(limiter_advisor.POWER_W, 'W', ' Amplifier power into the impedance of this driver.'),
    'amp_gain_db': _within(limiter_advisor.AMP_GAIN_DB, 'dB', ' Voltage gain of the amplifier. The most important value: '
                           f'without it, at least {limiter_advisor.ASSUMED_AMP_GAIN_DB:g} dB is assumed, with a warning.'),
    'amp_max_vrms': _within(limiter_advisor.AMP_VRMS, 'Vrms', ' Largest output of the amplifier. At least one of the three '
                                                              'amp values is required.'),
    'dac_preset': {'type': 'string', 'enum': list(gain_staging.DAC_PRESETS),
                   'description': f'Class of the DAC. Default {gain_staging.DEFAULT_PRESET}.'},
    'dac_max_vrms': _within(gain_staging.VOLTAGE_VRMS, 'Vrms', ' DAC output at 0 dBFS; wins over dac_preset.'),
    'crest_factor_db': _within(limiter_advisor.CREST_FACTOR_DB, 'dB', ' How far short peaks may exceed the RMS limit. '
                                                                      'Default: depends on the driver type.'),
    'safety_margin_db': _within(limiter_advisor.SAFETY_MARGIN_DB, 'dB', ' Ceiling below the limit of the driver. Default '
                                f'{limiter_advisor.DEFAULT_MARGIN_DB:g}.'),
    'tweeter_hpf_hz': _within(gain_staging.TWEETER_HPF_HZ, 'Hz', ' High-pass of a tweeter; required for one without '
                                                                 'driver_preset.'),
    'subsonic_hpf_hz': _within(limiter_advisor.SUBSONIC_HPF_HZ, 'Hz', ' High-pass of any other driver. For a ported '
                               f'enclosure at least {limiter_advisor.SUBSONIC_FACTOR:g} times the port tuning, and added '
                               'if not given.')}
LIMITER_DRIVE = _within(limiter_advisor.LEVEL_DBFS, 'dBFS', ' Level of a sine before the limiter.')


def _amp_number(limits, unit, text=''):
    """A number whose range is only text, so that the engine refuses it like the values inside the open objects."""
    return {**NUM, 'description': _range(limits, unit) + text}


# Amplifier matching. The handler checks the names inside the open objects, the engine their values.
AMP_AMPLIFIER = {'type': 'object', 'description': (
    'Ratings of one amplifier channel. Required: min_rated_impedance_ohm ({:g} to {:g}) and rated_power_8ohm_w, '
    'rated_power_4ohm_w or both ({:g} to {:g}). Optional: name, and either damping_factor with damping_reference_ohm '
    '(default {:g}) or output_impedance_ohm.').format(*amp_matching.AMP_MIN_IMPEDANCE_OHM, *amp_matching.POWER_W,
                                                      amp_matching.DEFAULT_DAMPING_REFERENCE_OHM)}
AMP_SPEAKERS = {'type': 'array', 'items': {'type': 'object'}, 'description': (
    f'1 to {amp_matching.MAX_SPEAKER_ENTRIES} entries, in wiring order. Required in each: nominal_impedance_ohm, rms_power_w '
    'and either sensitivity_db_1w1m or sensitivity_db_2v83_1m. Optional: min_impedance_ohm (without it, '
    f'{amp_matching.MIN_IMPEDANCE_RATIO:g} times the nominal one is assumed), max_impedance_ohm, peak_power_w, name and count '
    f'(default 1, at most {amp_matching.MAX_SPEAKERS} speakers in total).')}
AMP_CABLE = {'type': 'object', 'description': (
    'One run that carries the whole load. Required: awg and length. Optional: length_unit, conductor_material, target_loss_db '
    'and target_resistance_pct. All as in amp_match_cable_loss. Without cable, its loss is not checked.')}
# Speaker enclosures. The engine checks what is inside the open objects, and every range.
ENCLOSURE_DESIGN = {
    'preset': {'type': 'string', 'enum': list(enclosure_advisor.DRIVER_PRESETS),
               'description': 'Generic driver. Required without driver; a value in driver wins over it.'},
    'driver': {'type': 'object', 'description': (
        'Data sheet values. Without preset, all of these are required: '
        f"{', '.join(enclosure_advisor.REQUIRED_DRIVER_FIELDS)}. Optional: name, qes, qms and le_mh. xmax_mm is one way.")},
    'alignment': {'type': 'string', 'enum': list(enclosure_advisor.ALIGNMENTS),
                  'description': f'Default: that of the preset, otherwise {enclosure_advisor.DEFAULT_ALIGNMENT}.'},
    'vb_liters': _amp_number(enclosure_advisor.VB_LITERS, 'liters', ' Net inside volume. Default: calculated from the '
                                                                    'driver.'),
    'target_qtc': _amp_number(enclosure_advisor.TARGET_QTC, 'as Qtc', ' Only for a sealed cabinet, instead of vb_liters. '
                              f'Default {enclosure_advisor.DEFAULT_QTC:g}.'),
    'fb_hz': _amp_number(enclosure_advisor.FB_HZ, 'Hz', ' Tuning, only for a ported cabinet. Default: from port_length_mm if '
                                                        'given, otherwise from the driver.'),
    'port': {'type': 'object', 'description': (
        'Only for a ported cabinet. Either port_diameter_mm, or port_width_mm and port_height_mm for a slot. Optional: '
        f'port_count ({enclosure_advisor.PORT_COUNT[0]} to {enclosure_advisor.PORT_COUNT[1]}, default 1), flared (default '
        'false) and port_length_mm, the length that is really built. Default: standard tubes that stay quiet and fit.')},
    'input_power_watts': _amp_number(enclosure_advisor.INPUT_POWER_W, 'W', ' Power for excursion and port air velocity. '
                                     f'Default {enclosure_advisor.DEFAULT_POWER_RATIO:g} times pe_watts.'),
    'subsonic_hpf_hz': _amp_number(enclosure_advisor.SUBSONIC_HPF_HZ, 'Hz', ' High-pass filter below the bass. A ported '
                                   f'cabinet always gets one, by default at {enclosure_advisor.SUBSONIC_FACTOR:g} times '
                                   'fb_hz.'),
    'subsonic_hpf_type': {'type': 'string', 'enum': list(enclosure_advisor.HPF_TYPES),
                          'description': f'24 dB per octave. Default {enclosure_advisor.HPF_TYPES[0]}. Only with a filter.'}}
# Room treatment. The engine checks the room and what is inside a panel or a trap, and every range.
_TREATMENT_COMMON = (
    'Required in each: either area_m2, or width_m and height_m, of one piece. Optional: name, count (1 to '
    f"{treatment_planner.MAX_COUNT}, default 1), placement ({', '.join(treatment_planner.PLACEMENTS)}), and true or false for "
    'fire_rated, blocks_egress, blocks_ventilation, blocks_electrical and near_heat_source. ')
TREATMENT_POROUS = {
    'thickness_mm': _amp_number(treatment_planner.THICKNESS_MM, 'mm', ' Without the air gap.'),
    'preset': {'type': 'string', 'enum': list(treatment_planner.MATERIAL_PRESETS),
               'description': 'Typical material. Give either this or flow_resistivity_pa_s_m2.'},
    'flow_resistivity_pa_s_m2': _amp_number(treatment_planner.FLOW_RESISTIVITY, 'Pa s/m2', ' From the data sheet, instead of '
                                                                                          'preset.'),
    'air_gap_mm': _amp_number(treatment_planner.AIR_GAP_MM, 'mm', ' Between the panel and the wall. Default 0.'),
    'frequencies_hz': {'type': 'array', 'items': NUM, 'description': (
        f'1 to {treatment_planner.MAX_FREQUENCIES} frequencies, each {_range(treatment_planner.FREQUENCY_HZ, "Hz")} Default: '
        'third octaves from {:g} to {:g} Hz.'.format(treatment_planner.THIRD_OCTAVES_HZ[0],
                                                     treatment_planner.THIRD_OCTAVES_HZ[-1]))}}
TREATMENT_PLAN = {
    'room_dimensions_m': {'anyOf': [{'type': 'object'}, {'type': 'array', 'items': NUM}], 'description': (
        '[length, width, height], or an object with length_m, width_m and height_m. Each '
        + _range(room_acoustics.ROOM_M, 'm'))},
    'baseline_rt60_s': _amp_number(treatment_planner.BASELINE_RT60_S, 's', ' Measured RT60 at 500 and 1000 Hz. Default: '
                                                                           'estimated from surface_preset.'),
    'target_rt60_s': _amp_number(treatment_planner.TARGET_RT60_S, 's', ' RT60 wanted at 500 and 1000 Hz.'),
    'surface_preset': {'type': 'string', 'enum': list(treatment_planner.SURFACE_PRESETS),
                       'description': f'Surfaces of the untreated room. Default {treatment_planner.DEFAULT_SURFACE}.'},
    'panels': {'type': 'array', 'items': {'type': 'object'}, 'description': (
        f'Up to {treatment_planner.MAX_ENTRIES} kinds of porous panel. ' + _TREATMENT_COMMON
        + 'Also required: thickness_mm, and either preset or flow_resistivity_pa_s_m2. Also optional: air_gap_mm. These as in '
          'treatment_porous.')},
    'bass_traps': {'type': 'array', 'items': {'type': 'object'}, 'description': (
        f'Up to {treatment_planner.MAX_ENTRIES} kinds of bass trap. ' + _TREATMENT_COMMON
        + 'Also optional: target_hz (default target_mode_hz, required without it), trap_type (membrane, the default, or '
          'helmholtz) and depth_mm; for membrane panel_mass_kg_m2; for helmholtz perforation_pct, hole_diameter_mm and '
          'panel_thickness_mm. A missing size is worked out for target_hz.')},
    'target_mode_hz': _amp_number(treatment_planner.TRAP_HZ, 'Hz', ' Room mode that the treatment should absorb.')}
# Power and hum. The engine checks what is inside a load or a proposed fix, and every range.
POWER_BUDGET = {
    'loads': {'type': 'array', 'items': {'type': 'object'}, 'description': (
        f'1 to {power_grounding_advisor.MAX_LOADS} kinds of load, each for one unit. Required in each: preset '
        f"({', '.join(power_grounding_advisor.LOAD_PRESETS)}), or else name, category "
        f"({', '.join(power_grounding_advisor.CATEGORIES)}) and continuous_watts. Optional, also on top of a preset: name, "
        f'quantity (1 to {power_grounding_advisor.MAX_QUANTITY}, default 1), continuous_watts, peak_watts, inrush_multiplier '
        '(starting over running current), power_factor, and true or false for continuous_duty (runs three hours or more) and '
        'gfci_sensitive. Use the nameplate values if they are known.')},
    'circuit': {'type': 'string', 'enum': list(power_grounding_advisor.CIRCUIT_PRESETS),
                'description': f'Default {power_grounding_advisor.DEFAULT_CIRCUIT}. Not together with voltage_v and '
                               'breaker_amps.'},
    'voltage_v': _amp_number(power_grounding_advisor.VOLTAGE_V, 'V', ' Only with breaker_amps, instead of circuit.'),
    'breaker_amps': _amp_number(power_grounding_advisor.BREAKER_AMPS, 'A', ' Only with voltage_v, instead of circuit.'),
    'length_m': _amp_number(power_grounding_advisor.LENGTH_M, 'm', ' One way, from the panel to the outlets. Default '
                                                                  f'{power_grounding_advisor.DEFAULT_LENGTH_M:g}.'),
    'wire_awg': {'type': 'integer', 'enum': list(power_grounding_advisor.COPPER_OHM_PER_M),
                 'description': 'Copper wire in the wall. Default 14 up to 15 A, otherwise 12.'},
    'gfci': {'type': 'boolean', 'description': 'Whether a GFCI or RCD protects the circuit. Default true.'}}
GROUND_LOOP = {
    'interconnect': {'type': 'string', 'enum': list(power_grounding_advisor.INTERCONNECTS),
                     'description': 'Signal connection between the audio devices.'},
    'symptom': {'type': 'string', 'enum': list(power_grounding_advisor.SYMPTOMS),
                'description': 'What is heard. Required unless observed_hz is once or twice mains_hz.'},
    'observed_hz': _amp_number(power_grounding_advisor.OBSERVED_HZ, 'Hz', ' Measured frequency of the hum.'),
    'mains_hz': {'type': 'integer', 'enum': list(power_grounding_advisor.MAINS_HZ), 'description': 'Default 60.'},
    'ac_circuits': {'type': 'integer', 'description': (
        'Circuits, outlets or subpanels that feed the audio gear, {} to {}. Default 1.').format(
            *power_grounding_advisor.AC_CIRCUITS)},
    'usb_connection': {'type': 'string', 'enum': list(power_grounding_advisor.USB_CONNECTIONS),
                       'description': 'Between the computer and the DAC. Default none.'},
    'cable_tv_or_antenna_connected': {'type': 'boolean', 'description': 'Default false.'},
    'parallel_power_cable_run_m': _amp_number(power_grounding_advisor.PARALLEL_RUN_M, 'm', ' How far signal and power cables '
                                                                                          'lie side by side. Default 0.'),
    'proposed_fixes': {'type': 'array', 'items': {'anyOf': [{'type': 'string'}, {'type': 'object'}]}, 'description': (
        f'Up to {power_grounding_advisor.MAX_FIXES} actions to screen before anyone does them, in English: texts, or objects '
        f'with action and optionally target and description, each up to {power_grounding_advisor.MAX_FIX_TEXT} characters.')}}
# Blind listening tests, climate and shop noise. The engines check what is inside the open objects, and every range.
ABX_TYPE = {'type': 'string', 'enum': list(listening_test_advisor.TEST_TYPES), 'description': (
    'abx: is X the same as A or B? ab_preference: which of two is preferred? abc_hr: which of three matches the hidden '
    'reference? Default abx.')}
ABX_ALPHA = {**NUM, 'description': 'Significance level, above 0 and below 0.5. Default '
                                   f'{listening_test_advisor.DEFAULT_ALPHA:g}.'}
ABX_PLAN = {
    'test_type': ABX_TYPE,
    'trials': {'type': 'integer', 'description': f'1 to {listening_test_advisor.MAX_PLAN_TRIALS}. Default 16.'},
    'alpha': ABX_ALPHA,
    'target_power': {**NUM, 'description': 'Wanted probability of finding a real difference, above 0 and below 1. Default '
                                           f'{listening_test_advisor.DEFAULT_POWER:g}.'},
    'expected_accuracy': {**NUM, 'description': (
        'Share of right answers expected if the difference is audible, above chance (1/2, for abc_hr 1/3) and at most 1. '
        f'Default {listening_test_advisor.DEFAULT_ACCURACY:g}.')},
    'seed': {'type': 'integer', 'description': 'Of the hidden schedule, 0 or more. Give one that the listener does not know; '
                                               'without it the schedule is always the same.'},
    'listening_spl_dba': _amp_number(listening_test_advisor.LISTENING_SPL_DBA, 'dBA', ' Default 78.'),
    'clip_seconds': _amp_number(listening_test_advisor.CLIP_SECONDS, 's', ' Length of one clip. Default 30.'),
    'rest_seconds': _amp_number(listening_test_advisor.REST_SECONDS, 's', ' Pause per trial. Default 10.'),
    'configs': {'type': 'array', 'items': {'type': 'object'}, 'description': (
        f'{listening_test_advisor.MIN_CONFIGS} to {listening_test_advisor.MAX_CONFIGS} configurations to match in loudness, by '
        'cuts only. Required in each: id (unique), label, and either measured_spl_db or measured_lufs, the same one for all. '
        'Without configs the plan warns that the levels are not verified.')}}
ABX_SCORE = {
    'test_type': ABX_TYPE,
    'trials': {'type': 'integer', 'description': f'Trials done, 1 to {listening_test_advisor.MAX_TRIALS}.'},
    'correct': {'type': 'integer', 'description': 'Right answers. Required for abx and abc_hr, not for ab_preference.'},
    'prefer_a': {'type': 'integer', 'description': 'Answers for A. Required for ab_preference only.'},
    'prefer_b': {'type': 'integer', 'description': 'Answers for B. Required for ab_preference only. What is missing from '
                                                   'trials is a tie.'},
    'alpha': ABX_ALPHA}
CLIMATE = {
    'ambient_temp_c': _amp_number(environment_advisor.TEMPERATURE_C, 'degrees C', ' Air in the garage now.'),
    'relative_humidity_pct': _amp_number(environment_advisor.HUMIDITY_PCT, '%', ' Now.'),
    'baseline_temp_c': _amp_number(environment_advisor.TEMPERATURE_C, 'degrees C', ' When the system was tuned. Default '
                                   f'{environment_advisor.DEFAULT_TEMPERATURE_C:g}.'),
    'baseline_humidity_pct': _amp_number(environment_advisor.HUMIDITY_PCT, '%', ' When the system was tuned. Default '
                                         f'{environment_advisor.DEFAULT_HUMIDITY_PCT:g}.'),
    'pressure_kpa': _amp_number(environment_advisor.PRESSURE_KPA, 'kPa', ' Default '
                                f'{environment_advisor.DEFAULT_PRESSURE_KPA:g}.'),
    'distance_m': _amp_number(environment_advisor.DISTANCE_M, 'm', ' From the speaker to the listener. Default '
                              f'{environment_advisor.DEFAULT_DISTANCE_M:g}.')}
ENDURANCE = {
    **CLIMATE,
    'equipment_surface_temp_c': _amp_number(environment_advisor.TEMPERATURE_C, 'degrees C', ' Coldest surface of the '
                                            'equipment. Without it, it is taken to be as warm as the air.'),
    'amp_max_ambient_c': _amp_number(environment_advisor.AMP_MAX_AMBIENT_C, 'degrees C', ' From the data sheet. Default '
                                     f'{environment_advisor.DEFAULT_AMP_MAX_C:g}.'),
    'amp_min_operating_c': _amp_number(environment_advisor.AMP_MIN_OPERATING_C, 'degrees C', ' From the data sheet. Default '
                                       f'{environment_advisor.DEFAULT_AMP_MIN_C:g}.'),
    'amp_topology': {'type': 'string', 'enum': list(environment_advisor.AMP_TOPOLOGIES), 'description': 'Amplifier class.'},
    'enclosure_type': {'type': 'string', 'enum': list(environment_advisor.ENCLOSURE_TYPES),
                       'description': 'Speaker cabinet.'},
    'surround_material': {'type': 'string', 'enum': list(environment_advisor.SURROUNDS),
                          'description': 'Surround of the woofer. Unknown counts as rubber.'},
    'dust_class': {'type': 'string', 'enum': list(environment_advisor.DUST_CLASSES), 'description': 'Default clean.'},
    'equipment_ip_rating': {'type': 'string', 'description': "Like 'IP20' or 'IP5X'. Unknown counts as unsealed."},
    'has_fan_or_filter': {'type': 'boolean', 'description': 'Whether the equipment has a fan or a filter.'},
    'ventilation_clearance_cm': _amp_number(environment_advisor.CLEARANCE_CM, 'cm', ' Free space around the heatsinks.'),
    'duty_hours': _amp_number(environment_advisor.DUTY_HOURS, 'hours', ' In use per day.')}


def _climate(text):
    return {'type': 'object', 'description': (
        f'{text} Required: ambient_temp_c and relative_humidity_pct. Optional: {", ".join(list(ENDURANCE)[2:])}, as in '
        'environment_endurance_assess.')}


ENVIRONMENT_DRIFT = {
    **CLIMATE,
    'room_modes_hz': {'type': 'array', 'items': NUM, 'description': (
        f'1 to {environment_advisor.MAX_MODES} room modes in the baseline or first climate, each '
        + _range(environment_advisor.FREQUENCY_HZ, 'Hz'))},
    'port_tuning_hz': _amp_number(environment_advisor.FREQUENCY_HZ, 'Hz', ' Port tuning in the baseline or first climate.'),
    'winter': _climate('First climate, together with summer.'),
    'summer': _climate('Second climate, together with winter.'),
    'baseline': _climate('First climate, together with current.'),
    'current': _climate('Second climate, together with baseline.')}
_OCTAVE_BANDS = ('unweighted levels in dB, {:g} to {:g}, with all of the keys '.format(*noise_floor_advisor.LEVEL_DB)
                 + ', '.join(map(str, noise_floor_advisor.OCTAVE_BANDS_HZ)))
NOISE_FLOOR = {
    'preset': {'type': 'string', 'enum': list(noise_floor_advisor.NOISE_PRESETS), 'description': (
        'Typical noise, an estimate. Give exactly one of preset, octave_bands_db and ambient_dba.')},
    'octave_bands_db': {'type': 'object', 'description': f'Measured noise per octave band: {_OCTAVE_BANDS} (Hz).'},
    'ambient_dba': _amp_number(noise_floor_advisor.LEVEL_DB, 'dBA', ' Measured noise without music.'),
    'ambient_dbc': _amp_number(noise_floor_advisor.LEVEL_DB, 'dBC', ' The same noise C-weighted; not with preset.'),
    'target_listening_dba': _amp_number(noise_floor_advisor.TARGET_DBA, 'dBA', ' Music at the ear. Default '
                                        f'{noise_floor_advisor.DEFAULT_TARGET_DBA:g}.'),
    'session_minutes': {**NUM, 'description': f'Above 0, at most {noise_floor_advisor.MAX_SESSION_MINUTES}. Default '
                                              f'{noise_floor_advisor.DEFAULT_SESSION_MINUTES:g}.'},
    'safe_ceiling_dba': _amp_number(noise_floor_advisor.SAFE_CEILING_DBA, 'dBA', ' Highest level of noise and music '
                                    'together. Can only be lowered; default '
                                    f'{noise_floor_advisor.SAFE_CEILING_DBA[1]:g}.')}
NOISE_EXPOSURE = {
    'segments': {'type': 'array', 'items': {'type': 'object'}, 'description': (
        f'1 to {noise_floor_advisor.MAX_SEGMENTS} parts of one day, together at most {noise_floor_advisor.MAX_TOTAL_MINUTES} '
        f'minutes, of which {noise_floor_advisor.MAX_SESSION_MINUTES} with music. Required in each: minutes, and exactly one '
        f"of level_dba (noise in dBA), preset ({', '.join(noise_floor_advisor.NOISE_PRESETS)}) and octave_bands_db "
        f'({_OCTAVE_BANDS}). Optional: label, music_dba (added to the noise) and hearing_protection_nrr.')},
    'target_spl_dba': _amp_number(noise_floor_advisor.TARGET_DBA, 'dBA', ' Level at the ear for the time that remains. '
                                  f'Default {noise_floor_advisor.DEFAULT_TARGET_DBA:g}.'),
    'hearing_protection_nrr': _amp_number(noise_floor_advisor.NRR_DB, 'dB', ' Noise reduction rating on the label, for '
                                          'segments without their own.')}
# Speaker coverage, stereo imaging and phase. The engines check what is inside the open objects, and every range.
COVERAGE_ROOM = {'type': 'object', 'description': (
    'Required: length_m and width_m ({:g} to {:g}) and height_m ({:g} to {:g}). Optional: either rt60_s, measured, or '
    'surface_class ({}). Without both, bare concrete is assumed, with a warning.').format(
        *coverage_advisor.SIDE_M, *coverage_advisor.HEIGHT_M, ', '.join(coverage_advisor.SURFACE_CLASSES))}
COVERAGE_SPEAKERS = {'type': 'array', 'items': {'type': 'object'}, 'description': (
    f'1 to {coverage_advisor.MAX_SPEAKERS} speakers. Required in each: name (unique), type '
    f"({', '.join(coverage_advisor.SPEAKER_TYPES)}), x_m along the length, y_m along the width, z_m above the floor, "
    'azimuth_deg (0 looks along x, 90 along y) and elevation_deg (negative is tilted down). A piston also needs '
    'woofer_diameter_mm, tweeter_diameter_mm and crossover_hz; a waveguide or horn needs horizontal_deg and vertical_deg '
    '(full nominal angles) and either di_db or q, optionally pattern_control_hz. Optional for all: level_db '
    '({:g} to {:g}, cuts only) and delay_ms ({:g} to {:g}).'.format(*coverage_advisor.LEVEL_DB,
                                                                    *coverage_advisor.DELAY_MS))}


def _coverage_zones(text=''):
    return {'type': 'array', 'items': {'type': 'object'}, 'description': (
        f'1 to {coverage_advisor.MAX_ZONES} places where people listen. Required in each: name (unique), x_m, y_m and '
        'ear_height_m ({:g} to {:g}). Optional: primary (true or false); if no zone is primary, all are.{}'.format(
            *coverage_advisor.EAR_HEIGHT_M, text))}


COVERAGE = {'room': COVERAGE_ROOM, 'speakers': COVERAGE_SPEAKERS, 'zones': _coverage_zones()}


def _grid_cells(side):
    return {'type': 'integer', 'description': '{} to {} cells along the {}. Default {}.'.format(
        *coverage_advisor.GRID_CELLS, side, coverage_advisor.DEFAULT_GRID)}


COVERAGE_MAP = {
    'room': COVERAGE_ROOM, 'speakers': COVERAGE_SPEAKERS,
    'zones': _coverage_zones(' Here they are only located on the grid and checked for clearance to the speakers.'),
    'grid_x': _grid_cells('length'), 'grid_y': _grid_cells('width'),
    'listener_height_m': _amp_number(coverage_advisor.EAR_HEIGHT_M, 'm', ' Below the ceiling. Default '
                                     f'{coverage_advisor.DEFAULT_LISTENER_M:g}.')}
IMAGING = {
    'room': {'type': 'object', 'description': (
        'Required: length_m and width_m ({:g} to {:g}) and height_m ({:g} to {:g}).').format(
            *imaging_advisor.FLOOR_PLAN_M, *imaging_advisor.HEIGHT_M)},
    'speakers': {'type': 'object', 'description': (
        'Required: left and right, each with x_m from the left wall, y_m from the front wall (behind the speakers) and z_m '
        'above the floor, of the acoustic centre. Left has the smaller x_m, seen from the seat.')},
    'listener': {'type': 'object', 'description': (
        'Middle of the head at ear height. Required: x_m, y_m and z_m, as for speakers; y_m is larger than theirs.')},
    'absorption': {'type': 'object', 'description': (
        f"Energy absorption, 0 to 1, by surface. Optional: {', '.join(imaging_advisor.DEFAULT_ABSORPTION)}. A surface that is "
        'not given counts as that of a bare garage.')},
    'speed_of_sound_mps': _amp_number(imaging_advisor.SPEED_MPS, 'm/s', ' Default '
                                      f'{imaging_advisor.SPEED_OF_SOUND_MPS:g}.')}
IMAGING_REFLECTIONS = {
    **IMAGING, 'workbench_height_m': {**NUM, 'description': (
        'Height of a workbench between the speakers and the seat, to add its reflection. '
        f'{imaging_advisor.MIN_BOUNDARY_M:g} m or more from the floor and the ceiling.')}}
POLARITY = {'type': 'string', 'enum': list(phase_advisor.POLARITIES)}
PHASE_ALIGN = {
    'pair': {'type': 'string', 'enum': list(phase_advisor.PAIRS), 'description': (
        'The two channels a and b: stereo (left, right), sub_main (sub, main) or biamp (woofer, tweeter).')},
    'crossover_topology': {'type': 'string', 'enum': list(phase_advisor.TOPOLOGIES), 'description': (
        'a gets the low-pass, b the high-pass. Required for sub_main and biamp; without effect for stereo.')},
    'crossover_hz': _amp_number(phase_advisor.CROSSOVER_LIMITS, 'Hz', ' Required with a crossover, otherwise an optional '
                                'reference frequency.'),
    'delay_ms': _amp_number(phase_advisor.DELAY_LIMITS, 'ms', ' How much later b arrives than a. Default 0. If b arrives '
                            'first, use measured_phase_difference instead.'),
    'polarity_a': {**POLARITY, 'description': 'Default normal.'},
    'polarity_b': {**POLARITY, 'description': 'Default normal.'},
    'level_a_db': _amp_number(phase_advisor.LEVEL_LIMITS, 'dB', ' Trim, cuts only. Default 0.'),
    'level_b_db': _amp_number(phase_advisor.LEVEL_LIMITS, 'dB', ' Trim, cuts only. Default 0.'),
    'tweeter_hpf_hz': _amp_number((phase_advisor.TWEETER_HPF_FLOOR_HZ, phase_advisor.CROSSOVER_LIMITS[1]), 'Hz',
                                  ' Tweeter high-pass, for biamp only. Default crossover_hz.'),
    'measured_phase_difference': {'type': 'array', 'items': {'type': 'object'}, 'description': (
        f'1 to {phase_advisor.MAX_MEASURED} points with ascending freq_hz, and phase_deg: phase of b minus phase of a, measured '
        'with the filters, delay and polarity above in place. Replaces the modelled phase.')}}
PHASE_DELAY = {
    'sections': {'type': 'array', 'items': {'type': 'object'}, 'description': (
        f'Up to {phase_advisor.MAX_SECTIONS} filters in series, each with type: highpass or lowpass (topology '
        f"{', '.join(phase_advisor.TOPOLOGIES[:-1])}, and freq_hz), sealed (fc_hz, qtc), ported (fb_hz, optional ql) or "
        'allpass (order 1 or 2, freq_hz, and q for order 2 only). Give sections, measured or both.')},
    'freq_min_hz': _amp_number(phase_advisor.FREQ_LIMITS, 'Hz', ' Start of the grid. Default 20.'),
    'freq_max_hz': _amp_number(phase_advisor.FREQ_LIMITS, 'Hz', ' End of the grid. Default 20000.'),
    'points': {'type': 'integer', 'description': '{} to {} grid points. Default 121.'.format(*phase_advisor.POINT_LIMITS)},
    'measured': {'type': 'array', 'items': {'type': 'object'}, 'description': (
        f'{phase_advisor.MIN_MEASURED} to {phase_advisor.MAX_MEASURED} measured points, to say of each dip whether it is a '
        'cancellation. Required in each: freq_hz (ascending), magnitude_db, and phase_deg or excess_phase_deg, the same one '
        'for all.')}}
# Hardware lists, DSP configurations and level matching. The engines check what is inside the open objects, and every range.
BOM_TOPOLOGY = {'type': 'string', 'enum': list(bom_advisor.TOPOLOGIES), 'description': (
    '2.0 and 2.1 have main speakers; biamp and biamp_sub drive woofer and tweeter from channels of their own.')}
BOM_CHAIN = {
    'topology': BOM_TOPOLOGY,
    'dac': {'type': 'object', 'description': (
        'All required: channels ({} to {}), output_type (balanced or unbalanced), max_output_vrms ({:g} to {:g} V) and '
        'sample_rate_hz ({} to {}).').format(*bom_advisor.CHANNELS, *bom_advisor.VOLTAGE_VRMS, *bom_advisor.SAMPLE_RATE_HZ)},
    'amps': {'type': 'array', 'items': {'type': 'object'}, 'description': (
        f'1 to {bom_advisor.MAX_AMPS} amplifiers. All required in each: name, channels, rated_watts_8ohm, rated_watts_4ohm, '
        'min_load_ohm, input_sensitivity_vrms and input_type (balanced or unbalanced). Speakers, grouped by role, take their '
        'channels in this order.')},
    'speakers': {'type': 'array', 'items': {'type': 'object'}, 'description': (
        f'1 to {bom_advisor.MAX_SPEAKERS} speakers, each on an amplifier channel of its own. All required in each: name, role '
        f"({', '.join(bom_advisor.ROLES)}), nominal_ohm, rms_watts and sensitivity_db_1w1m.")},
    'cables': {'type': 'object', 'description': (
        f'Optional: interconnect_length_m (default {bom_advisor.DEFAULT_INTERCONNECT_M:g}), interconnect_type (balanced or '
        f'unbalanced), speaker_run_m (one way, default {bom_advisor.DEFAULT_SPEAKER_RUN_M:g}) and speaker_awg '
        '({} to {}, default {}).'.format(*bom_advisor.AWG, bom_advisor.DEFAULT_SPEAKER_AWG))},
    'bringup_accessories': {'type': 'object', 'description': (
        'What is there for the first power-up. Optional: tweeter_protection_cap_uf (series capacitor of each tweeter), '
        'measurement_mic (true or false) and gfci_circuit (true or false: ground-fault protection).')},
    'distance_m': _amp_number(bom_advisor.DISTANCE_M, 'm', ' From the speakers to the listener. Default '
                              f'{bom_advisor.DEFAULT_DISTANCE_M:g}.'),
    'f_protect_hz': _amp_number(bom_advisor.PROTECT_HZ, 'Hz', ' Corner of the tweeter protection capacitor. Default '
                                f'{bom_advisor.DEFAULT_PROTECT_HZ:g}.')}
BOM_BUDGET = {
    'items': {'type': 'array', 'items': {'type': 'object'}, 'description': (
        f"1 to {bom_advisor.MAX_ITEMS} items. Required in each: category ({', '.join(bom_advisor.CATEGORIES)}), name, qty and "
        'unit_price_usd (0 for something that is already there). Optional: required (default true; false for what can be '
        'dropped).')},
    'budget_usd': _amp_number(bom_advisor.BUDGET_USD, 'USD'),
    'topology': BOM_TOPOLOGY,
    'measurement_mic': {'type': 'boolean', 'description': 'Whether a measurement microphone is there without being listed.'},
    'tweeter_protection_cap': {'type': 'boolean', 'description': (
        'Whether tweeter protection capacitors are there without being listed. False always wins over the list.')}}
DSP_CONFIG = {'type': 'object', 'description': (
    'A whole CamillaDSP configuration as JSON: devices, filters, mixers and pipeline; or an object with it under config.')}
DSP_SAMPLE_RATE = {'type': 'integer', 'description': (
    '{} to {} Hz, for a configuration without devices.samplerate, which otherwise wins. Default {}.'.format(
        *dsp_linter.SAMPLE_RATE_HZ, dsp_linter.DEFAULT_SAMPLE_RATE_HZ))}


def _dsp_outputs(text):
    return {'type': 'array', 'items': {'type': ['integer', 'string']}, 'description': (
        f'{text} 1 to {dsp_linter.MAX_CHANNELS} outputs, each its index from 0 or its label in the last mixer.')}


DSP_LINT_OPTIONS = {
    'sample_rate_hz': DSP_SAMPLE_RATE,
    'speaker_mode': {'type': 'string', 'enum': list(dsp_linter.SPEAKER_MODES), 'description': (
        'With biamp and without tweeter_channels, the tweeters are guessed from the filters.')},
    'tweeter_channels': _dsp_outputs('Outputs that feed a tweeter alone, which need a high-pass.'),
    'tweeter_hpf_floor_hz': _amp_number(dsp_linter.TWEETER_FLOOR_HZ, 'Hz', ' Lowest allowed high-pass of a tweeter. Default '
                                        f'{dsp_linter.DEFAULT_TWEETER_HPF_FLOOR_HZ:g}.'),
    'ported_sub_channels': _dsp_outputs('Outputs that feed a ported subwoofer, which need a subsonic high-pass and '
                                        'port_tuning_hz.'),
    'port_tuning_hz': _amp_number(dsp_linter.PORT_TUNING_HZ, 'Hz', ' Tuning of the port.'),
    'max_gain_db': _amp_number(dsp_linter.MAX_GAIN_DB, 'dB', ' Highest gain allowed at any frequency. Default 0; above 0 the '
                               'chain is not checked to be cut-only.')}
ABX_MATCH = {
    'configs': {'type': 'array', 'items': {'type': 'object'}, 'description': (
        f'{listening_test_advisor.MIN_CONFIGS} to {listening_test_advisor.MAX_CONFIGS} configurations. Required in each: id '
        '(unique), label, and either measured_spl_db or measured_lufs, the same one for all.')},
    'tolerance_db': _amp_number(listening_test_advisor.TOLERANCE_DB, 'dB', ' Largest difference left after the trims. Default '
                                f'{listening_test_advisor.MATCH_TOLERANCE_DB:g}.'),
    'max_cut_db': _amp_number(listening_test_advisor.MAX_CUT_DB, 'dB', ' Largest cut that is accepted. Default 24.')}

# Maintenance, cables and profile comparisons. The engines check what is inside the open objects, and every range.


def _checkup(text):
    return {'type': 'object', 'description': (
        f'{text} At least one metric must be in both checkups: spl_db (0 to 160, of the reference tone), thd_pct (0 to 100), '
        'noise_floor_dbfs (-200 to 0), channel_balance_db (-60 to 60, left minus right), crossover_phase_shift_deg (-360 to '
        '360) and usb_xruns_per_hour (0 to 1000000).')}


def _days(task, interval):
    return _amp_number((0, maintenance_advisor.MAX_DAYS), 'days', f' Since {task}; due after {interval}. Without it the task '
                       'counts as due now.')


MAINTENANCE_DRIFT = {'baseline': _checkup('The checkup of the healthy system.'),
                     'current': _checkup('The checkup of today, measured in the same way.')}
MAINTENANCE_SCHEDULE = {
    'days_since_amp_dust_clean': _days('the amplifier vents were cleaned', '180, or less in a garage without climate control'),
    'days_since_terminal_check': _days('the speaker terminals were checked', '180, or less in a garage without climate control'),
    'days_since_gfci_test': _days('the GFCI outlet was tested, a safety task', '30'),
    'days_since_baseline_sweep': _days('the baseline sweep', '365, or less in a garage without climate control'),
    'days_since_config_backup': _days('the configuration was backed up, a safety task', '90'),
    'environment_class': {'type': 'string', 'enum': list(maintenance_advisor.ENVIRONMENTS), 'description': (
        'The garage. The cleaning, terminal and sweep intervals are 75 % as long for unconditioned_mild and 50 % for '
        f'unconditioned_dusty_humid. Default {maintenance_advisor.ENVIRONMENTS[0]}.')}}
CABLE_LENGTH = {
    'length_m': _amp_number(cabling_advisor.LENGTH_M, 'm', ' One way, along the path of the cable. Give either this or '
                            'length_ft.'),
    'length_ft': _amp_number(cabling_advisor.LENGTH_FT, 'ft', ' One way, instead of length_m.')}
CABLING_SPEAKER = {
    'awg': {'type': 'integer', 'description': '{} to {} AWG. A higher number is a thinner wire.'.format(*cabling_advisor.AWG)},
    **CABLE_LENGTH,
    'nominal_impedance_ohm': _amp_number(cabling_advisor.NOMINAL_OHM, 'ohm', ' Of the speaker.'),
    'min_impedance_ohm': _amp_number(cabling_advisor.MIN_OHM, 'ohm', ' Lowest impedance of the speaker, not above the nominal '
                                     'one. The gauge is judged at it if it is given.'),
    'conductor': {'type': 'string', 'enum': list(cabling_advisor.CONDUCTORS), 'description': (
        f'cca is copper-clad aluminum. Default {cabling_advisor.CONDUCTORS[0]}.')},
    'amp_damping_factor': _amp_number(cabling_advisor.DAMPING_FACTOR, 'as a ratio', ' From the data sheet of the amplifier. '
                                      f'Default {cabling_advisor.DEFAULT_DAMPING_FACTOR:g}.'),
    'continuous_power_w': _amp_number(cabling_advisor.WATTS, 'W', ' Only for the heat in the cable, cable_loss_w.'),
    'routing': {'type': 'string', 'enum': list(cabling_advisor.ROUTINGS), 'description': (
        f"{' and '.join(cabling_advisor.CONCEALED_ROUTINGS)} count as concealed. Default {cabling_advisor.ROUTINGS[0]}.")},
    'jacket_rating': {'type': 'string', 'enum': list(cabling_advisor.JACKET_RATINGS), 'description': (
        'Fire rating printed on the cable. A concealed run needs cl2 or cl3; cmr and plenum are accepted too. Default '
        f'{cabling_advisor.JACKET_RATINGS[0]}.')}}
CABLING_INTERCONNECT = {
    'topology': {'type': 'string', 'enum': list(cabling_advisor.TOPOLOGIES), 'description': 'Kind of line and connector.'},
    **CABLE_LENGTH,
    'source_impedance_ohm': _amp_number(cabling_advisor.SOURCE_OHM, 'ohm', ' Output impedance of the source.'),
    'load_impedance_ohm': _amp_number(cabling_advisor.LOAD_OHM, 'ohm', ' Input impedance of the next device. Default '
                                      f'{cabling_advisor.DEFAULT_LOAD_OHM:.10g}.'),
    'capacitance_pf_per_m': _amp_number(cabling_advisor.CAPACITANCE_PF_PER_M, 'pF per metre', ' From the data sheet of the '
                                        'cable; a value per foot times 3.281.'),
    'parallel_ac_exposure': {'type': 'string', 'enum': list(cabling_advisor.AC_EXPOSURES), 'description': (
        'The worst AC wiring or device alongside the cable. There is no default: look before you say none.')}}


def _audio_profile(text):
    def span(limits):
        return f'{limits[0]:.10g} to {limits[1]:.10g}'

    engine = profile_diff_advisor
    level, frequency = span(engine.LEVEL_DBFS), span(engine.FREQUENCY_HZ)
    return {'type': 'object', 'description': (
        f"{text} All optional: name (up to {engine.MAX_NAME} characters), topology ({', '.join(engine.TOPOLOGIES)}), "
        f'limiter_ceiling_dbfs ({level}), tweeter_highpass_hz ({frequency}), tweeter_highpass_slope_db_per_oct '
        f'({span(engine.SLOPE_DB)}), sub_ported (true or false), subsonic_highpass_hz ({frequency}), port_tuning_hz '
        f'({span(engine.PORT_TUNING_HZ)}), peq_bands (up to {engine.MAX_BANDS}, each with freq_hz, {span(engine.BAND_HZ)}, '
        f'gain_db, {span(engine.BAND_GAIN_DB)}, and q, {span(engine.BAND_Q)}), delays_ms (an object of milliseconds by '
        f'channel, up to {engine.MAX_CHANNELS}, {span(engine.DELAY_MS)}), playback_cap_minutes ({span(engine.MINUTES)}), '
        f'measurement_ceiling_dbfs ({level}), target_curve_tilt_db_per_oct ({span(engine.TILT_DB)}), driver_notes and '
        f'room_notes (up to {engine.MAX_NOTES} characters). The ranges are wide because a dangerous value, such as a boost, '
        'is reported and not refused.')}


PROFILE_DIFF = {
    'before': _audio_profile('The profile in use now.'),
    'after': _audio_profile('The new profile. It needs at least one value, and a protection that it leaves out counts as lost.'),
    'max_safe_ceiling_dbfs': _amp_number(profile_diff_advisor.SAFE_CEILING_DBFS, 'dBFS', ' Highest limiter ceiling that the '
                                         'speakers stand. Default: only 0 dBFS is checked.'),
    'notes': {'type': 'string', 'description': (
        f'Free text of 1 to {profile_diff_advisor.MAX_NOTES} printable characters. It never changes the verdict.')}}


def _advisor_result(first, second, kinds):
    return {'plan': {'type': 'object', 'description': (
        f'Whole result of one of the two tools, or the {first} or {second} in it, unchanged; or an object with inputs (the '
        f"arguments) and result (the inner object, of kind {kinds}).")}}


# Rack heat, passive crossovers and diffusers. The engines check what is inside the open objects, and every range.


def _default(limits, unit, default, text=''):
    return _amp_number(limits, unit, f'{text} Default {default:.10g}.')


def _rack_devices(text):
    engine = rack_thermal_advisor
    return {'type': 'array', 'items': {'type': 'object'}, 'description': (
        f"{text} 1 to {engine.MAX_DEVICES} entries, each with kind ({', '.join(engine.DEVICE_KINDS)}) and optionally name and "
        f"count ({engine.DEVICE_COUNT[0]} to {engine.DEVICE_COUNT[1]}, default 1). {', '.join(engine.AMPLIFIERS)} need "
        f'rated_output_w, all channels together; the other kinds need load_w or idle_w. Optional: idle_w, duty_cycle (0 to 1, '
        f'the average output or load as a fraction; default {engine.DEFAULT_AMP_DUTY:g} for amplifiers and '
        f'{engine.DEFAULT_LOAD_DUTY:g} for the rest), efficiency (0.01 to 0.99, for amplifiers and power_supply), sub_class '
        f"({' or '.join(engine.SUB_CLASSES)}, for sub_plate_amp). heat_w, the measured heat of one device, replaces all that.")}


RACK_PLACE = {
    'ambient_c': _default(rack_thermal_advisor.AMBIENT_C, 'degrees C', rack_thermal_advisor.DEFAULT_AMBIENT_C,
                          ' The room on its hottest day. Give either this or ambient_f.'),
    'ambient_f': _amp_number(rack_thermal_advisor.AMBIENT_F, 'degrees F', ' Instead of ambient_c.'),
    'cabinet_width_mm': _amp_number(rack_thermal_advisor.CABINET_MM, 'mm', ' Width, height and depth belong together.'),
    'cabinet_height_mm': _amp_number(rack_thermal_advisor.CABINET_MM, 'mm'),
    'cabinet_depth_mm': _amp_number(rack_thermal_advisor.CABINET_MM, 'mm'),
    'cabinet_volume_l': _amp_number(rack_thermal_advisor.CABINET_L, 'litres', ' Instead of the three dimensions.'),
    'cabinet_surface_m2': _amp_number(rack_thermal_advisor.CABINET_M2, 'm2', ' Surface that is free to give off heat. Give it '
                                      'if a wall or the floor blocks sides; it replaces the calculated one.'),
    'cabinet_material': {'type': 'string', 'enum': list(rack_thermal_advisor.SURFACE_W_PER_M2K),
                         'description': 'Default steel_sheet.'}}
RACK_HEAT_LOAD = {'devices': _rack_devices('Everything in the rack that gives off heat.'), **RACK_PLACE}
RACK_VENTILATION = {
    'total_heat_w': _amp_number(rack_thermal_advisor.TOTAL_HEAT_W, 'W', ' Such as heat_load.total_heat_w. Give either this or '
                                'devices.'),
    'devices': _rack_devices('Instead of total_heat_w.'), **RACK_PLACE,
    'target_max_internal_c': _default(rack_thermal_advisor.TARGET_C, 'degrees C', rack_thermal_advisor.DEFAULT_TARGET_C,
                                      ' Highest temperature permitted in the cabinet.'),
    'dust_filter_class': {'type': 'string', 'enum': list(rack_thermal_advisor.FILTER_FACTORS), 'description': (
        'Dust filter in the way of the air. Default none.')},
    'intake_exhaust_layout': {'type': 'string', 'enum': list(rack_thermal_advisor.LAYOUTS), 'description': (
        'Default passive_vents, which counts vent_area_cm2 only; active_exhaust and push_pull count the fans only.')},
    'vent_area_cm2': _amp_number(rack_thermal_advisor.VENT_CM2, 'cm2', ' Free area of intake and exhaust vents together.'),
    'fan_cfm': _amp_number(rack_thermal_advisor.FAN_CFM, 'CFM', ' Of one fan, in free air.'),
    'fan_count': {'type': 'integer', 'description': (
        '{} to {}. With push_pull only the fans of one side. Default 1.'.format(*rack_thermal_advisor.FAN_COUNT))},
    'fan_dba_at_1m': _amp_number(rack_thermal_advisor.FAN_DBA, 'dBA', ' Noise of one fan at 1 m.')}
TWEETER_CAP = {
    'tweeter_impedance_ohm': _amp_number(passive_crossover_advisor.IMPEDANCE_OHM, 'ohm', ' Best measured at the crossover. One '
                                         'of the three impedance fields is needed; they mean the same.'),
    'tweeter_re_ohm': _amp_number(passive_crossover_advisor.IMPEDANCE_OHM, 'ohm', ' Instead of tweeter_impedance_ohm.'),
    'tweeter_z_at_crossover_ohm': _amp_number(passive_crossover_advisor.IMPEDANCE_OHM, 'ohm', ' Instead of '
                                              'tweeter_impedance_ohm.'),
    'dsp_crossover_hz': _amp_number(passive_crossover_advisor.CROSSOVER_HZ, 'Hz', ' High-pass of the tweeter in the DSP. Below '
                                    f'{passive_crossover_advisor.TWEETER_FLOOR_HZ:g} is reported as unsafe.'),
    'cap_corner_ratio': _default(passive_crossover_advisor.CORNER_RATIO, 'as a ratio',
                                 passive_crossover_advisor.DEFAULT_CORNER_RATIO, ' Corner of the capacitor divided by '
                                 'dsp_crossover_hz. Give either this or target_corner_hz.'),
    'target_corner_hz': _amp_number(passive_crossover_advisor.CORNER_HZ, 'Hz', ' Instead of cap_corner_ratio; below '
                                    'dsp_crossover_hz.'),
    'amp_rated_w': _amp_number(passive_crossover_advisor.AMP_W, 'W', ' Into the tweeter. Without it the voltage that the '
                               'capacitor must stand is not worked out.'),
    'cap_type': {'type': 'string', 'enum': list(passive_crossover_advisor.CAP_TYPES), 'description': (
        f'{passive_crossover_advisor.POLARIZED_CAP} is reported as unsafe. Without it the type is not checked.')},
    'cap_voltage_rating_v': _amp_number(passive_crossover_advisor.CAP_V, 'V', ' Printed on the capacitor.'),
    'e_series': {'type': 'integer', 'enum': sorted(passive_crossover_advisor.E_SERIES), 'description': (
        f'Series of standard values. Default {passive_crossover_advisor.DEFAULT_E_SERIES}.')}}
PASSIVE_NETWORK = {
    'crossover_hz': _amp_number(passive_crossover_advisor.CROSSOVER_HZ, 'Hz', ' Below '
                                f'{passive_crossover_advisor.TWEETER_FLOOR_HZ:g} is reported as unsafe.'),
    'topology': {'type': 'string', 'enum': list(passive_crossover_advisor.TOPOLOGIES), 'description': (
        'Butterworth of first or second order, or Linkwitz-Riley of second order.')},
    'woofer_impedance_ohm': _amp_number(passive_crossover_advisor.IMPEDANCE_OHM, 'ohm', ' At the crossover.'),
    'tweeter_impedance_ohm': _amp_number(passive_crossover_advisor.IMPEDANCE_OHM, 'ohm', ' At the crossover.'),
    'tweeter_attenuation_db': _default(passive_crossover_advisor.ATTENUATION_DB, 'dB', 0, ' Level of the tweeter through an '
                                       'L-pad: a cut is negative, and a boost is reported as unsafe.'),
    'attenuation_db': _amp_number(passive_crossover_advisor.ATTENUATION_DB, 'dB', ' The same with the other sign, where a cut is '
                                  'positive. Give only one of the two.'),
    'woofer_re_ohm': _amp_number(passive_crossover_advisor.IMPEDANCE_OHM, 'ohm', ' For a Zobel network, together with '
                                 'woofer_le_mh.'),
    'woofer_le_mh': _amp_number(passive_crossover_advisor.INDUCTANCE_MH, 'mH', ' Voice coil inductance, together with '
                                'woofer_re_ohm.'),
    'amp_rated_w': _amp_number(passive_crossover_advisor.AMP_W, 'W', ' Without it no voltage and power ratings are worked out.'),
    'inductor_dcr_ohm': _amp_number(passive_crossover_advisor.DCR_OHM, 'ohm', ' DC resistance of the woofer inductor.')}
DIFFUSER_COMMON = {
    'speed_of_sound_m_s': _default(diffuser_advisor.SOUND_M_S, 'm/s', diffuser_advisor.DEFAULT_SOUND_M_S,
                                   ' Give either this or temperature_c.'),
    'temperature_c': _amp_number(diffuser_advisor.TEMPERATURE_C, 'degrees C', ' Instead of speed_of_sound_m_s.'),
    'material': {'type': 'string', 'enum': list(diffuser_advisor.MATERIAL_KG_M3), 'description': (
        f'Default {diffuser_advisor.DEFAULT_MATERIAL}. Give either this or material_density_kg_m3.')},
    'material_density_kg_m3': _amp_number(diffuser_advisor.DENSITY_KG_M3, 'kg/m3', ' Instead of material.'),
    'listener_distance_m': _amp_number(diffuser_advisor.DISTANCE_M, 'm', ' From the panel. Without it the distance is not '
                                       'checked.'),
    'mounting': {'type': 'string', 'enum': list(diffuser_advisor.MOUNTINGS), 'description': (
        f'Where the panel hangs. Default {diffuser_advisor.DEFAULT_MOUNTING}: say so if it is a ceiling.')},
    'joist_lag_bolts': {'type': 'boolean', 'description': (
        'Whether the panel is bolted to studs or joists. Default false; say true only if it is.')},
    'drywall_anchor_limit_kg': _default(diffuser_advisor.LOAD_KG, 'kg', diffuser_advisor.DEFAULT_DRYWALL_KG,
                                        ' Most that may hang on a wall without studs.'),
    'ceiling_unsupported_limit_kg': _default(diffuser_advisor.LOAD_KG, 'kg', diffuser_advisor.DEFAULT_CEILING_KG,
                                             ' Most that may hang from a ceiling without bolts into the joists.')}


def _diffuser_order(orders):
    return {'type': 'integer', 'enum': list(orders), 'description': 'Prime number of the sequence.'}


DIFFUSER_HZ = _amp_number(diffuser_advisor.DESIGN_HZ, 'Hz', ' Design frequency. A lower one makes a deeper and heavier panel.')
DIFFUSER_QRD = {
    'order_n': _diffuser_order(diffuser_advisor.QRD_ORDERS), 'design_frequency_hz': DIFFUSER_HZ,
    'well_width_m': _amp_number(diffuser_advisor.WIDTH_M, 'm', ' Of one well, without the fins.'),
    'fin_thickness_m': _default(diffuser_advisor.FIN_M, 'm', diffuser_advisor.DEFAULT_FIN_M),
    'periods': {'type': 'integer', 'description': (
        '{} to {} repetitions of the sequence. Default 1.'.format(*diffuser_advisor.PERIODS))},
    'panel_height_m': _default(diffuser_advisor.HEIGHT_M, 'm', diffuser_advisor.DEFAULT_HEIGHT_M),
    'back_thickness_m': _default(diffuser_advisor.BOARD_M, 'm', diffuser_advisor.DEFAULT_BACK_M),
    'end_cap_thickness_m': _default(diffuser_advisor.CAP_M, 'm', diffuser_advisor.DEFAULT_CAP_M, ' 0 for no end caps.'),
    **DIFFUSER_COMMON}
DIFFUSER_SKYLINE = {
    'order_n': _diffuser_order(diffuser_advisor.SKYLINE_ORDERS), 'design_frequency_hz': DIFFUSER_HZ,
    'block_width_m': _amp_number(diffuser_advisor.WIDTH_M, 'm', ' Side of the square blocks.'),
    'backing_thickness_m': _default(diffuser_advisor.BOARD_M, 'm', diffuser_advisor.DEFAULT_BACKING_M),
    'backing_density_kg_m3': _amp_number(diffuser_advisor.DENSITY_KG_M3, 'kg/m3', ' Default: that of the blocks.'),
    **DIFFUSER_COMMON}


TOOLS = [
    # 1 Health -----------------------------------------------------------------------
    Tool('get_status', READ, 'Overall stack status: owner recovery state (audio_recovery status), service-manager unit '
         'state, container states, Music Assistant and CamillaDSP reachability, and whether writes are enabled.',
         obj(), lambda ctx, a: health.overall_status(ctx)),
    Tool('get_supervisor_state', READ, 'Owner (supervisor) recovery record plus the service manager unit state.',
         obj(), lambda ctx, a: {'recovery': health.recovery_status(ctx), 'unit': health.unit_state(ctx)}),
    Tool('get_heartbeat', READ, 'Guard heartbeat age and tolerance for the newest generation (diagnostic only).',
         obj(), lambda ctx, a: health.heartbeat(ctx)),
    Tool('get_containers', READ, 'Read-only container states (docker ps/inspect) for the configured label/names.',
         obj(), lambda ctx, a: health.containers(ctx)),
    Tool('check_music_assistant', READ, 'Is the Music Assistant server reachable at the configured URL?',
         obj(), lambda ctx, a: health.ma_reachability(ctx)),
    Tool('get_recent_logs', READ, 'Recent log lines (bounded, credential-redacted) from the owner unit or a '
         'configured unit/container. errors_only keeps error-like lines.',
         obj({'source': {'type': 'string', 'maxLength': 140, 'description': '"owner" (default) or a configured '
                         'logs.units / logs.containers name.'},
              'lines': {'type': 'integer', 'minimum': 1, 'maximum': 2000},
              'since': {'type': 'string', 'maxLength': 40, 'description': 'e.g. "10 min ago", "today".'},
              'errors_only': {'type': 'boolean'}}),
         health.recent_logs),
    Tool('diagnose', READ, 'Plain-words diagnosis of the stack with suggested next steps, built from the read-only '
         'probes.', obj(), lambda ctx, a: health.diagnose(ctx)),
    Tool('get_ops_config', READ, 'Effective ops-server configuration and safety limits (no credential values).',
         obj(), lambda ctx, a: ctx.config.public()),
    Tool('system_capabilities', READ, 'What this server can do now: every tool by domain, with access, parameters, '
         'whether the configuration enables it and whether it works in the current mode, plus the mode and the hard '
         'speaker-safety limits. Contacts nothing. domain returns one domain only.',
         obj({'domain': {'type': 'string', 'enum': list(discovery.DOMAINS)}}), discovery.capabilities),
    Tool(ANALYZE.name, READ, ANALYZE.description + ' Works in both modes; without a device worker or dashboard it uses '
         'the readings of this server. ops_tool names the tool here for each recommended action.',
         ANALYZE.input_schema, diagnostics.analyze),
    # 2 Recovery ---------------------------------------------------------------------
    Tool('plan_recovery', READ, 'Dry run: what recover_audio_stack would do now and whether it would be refused.',
         obj({'action': {'type': 'string', 'enum': ['auto', 'start', 'restart']}, 'force': {'type': 'boolean'}}),
         lambda ctx, a: recovery.plan(ctx, a.get('action', 'auto'), a.get('force', False))),
    Tool('recover_audio_stack', WRITE, "Start or restart the owner unit through the service manager (the supervisor's "
         'sanctioned recovery path; never touches containers). Refused during backoff/waiting_for_dhcp/starting, '
         'an in-progress job or terminal/exhausted (fix the cause first) unless force=true; rate-limited even with force.',
         obj({'action': {'type': 'string', 'enum': ['auto', 'start', 'restart']}, 'force': {'type': 'boolean'}}),
         recovery.recover),
    Tool(REMEDIATE.name, WRITE, REMEDIATE.full_description + ' Unmuting also needs allow_playback: without it, worker '
         'mode accepts only dry_run, and local mode skips that fix.', REMEDIATE.input_schema, diagnostics.remediate),
    # 3 Music Assistant --------------------------------------------------------------
    Tool('ma_list_players', READ, 'Music Assistant players with state, volume and current media.', obj(),
         music.players),
    Tool('ma_get_queue', READ, 'Queue of a player (current item and upcoming items).',
         obj({'player_id': PLAYER, 'limit': {'type': 'integer', 'minimum': 1, 'maximum': 100},
              'offset': {'type': 'integer', 'minimum': 0, 'maximum': 100000}}, ['player_id']), music.queue),
    Tool('ma_search', READ, 'Search the Music Assistant library and providers.',
         obj({'query': {'type': 'string', 'minLength': 1, 'maxLength': 200},
              'media_types': {'type': 'array', 'items': {'type': 'string', 'enum': list(music.MEDIA_TYPES)},
                              'maxItems': 5, 'uniqueItems': True},
              'limit': {'type': 'integer', 'minimum': 1, 'maximum': 50}, 'library_only': {'type': 'boolean'}},
             ['query']), music.search),
    Tool('ma_play_media', PLAYBACK, 'Play a media URI (from ma_search) on a player. Starts audible playback.',
         obj({'player_id': PLAYER, 'uri': {'type': 'string', 'minLength': 1, 'maxLength': 1024},
              'option': {'type': 'string', 'enum': ['play', 'replace', 'next', 'add', 'replace_next']},
              'radio_mode': {'type': 'boolean'}}, ['player_id', 'uri']), music.play_media),
    Tool('ma_player_command', PLAYBACK, 'Resume, skip to next or previous track on a player.',
         obj({'player_id': PLAYER, 'command': {'type': 'string', 'enum': ['play', 'next', 'previous']}},
             ['player_id', 'command']), music.transport),
    Tool('ma_stop_playback', WRITE, 'Pause or stop a player (reduces output; needs allow_write only).',
         obj({'player_id': PLAYER, 'command': {'type': 'string', 'enum': ['pause', 'stop']}},
             ['player_id', 'command']), music.transport),
    Tool('ma_set_volume', PLAYBACK, 'Set a player volume 0-100, capped at limits.ma_volume_max.',
         obj({'player_id': PLAYER, 'level': {'type': 'integer', 'minimum': 0, 'maximum': 100}},
             ['player_id', 'level']), music.set_volume),
    Tool('ma_set_mute', PLAYBACK, 'Mute or unmute a player.',
         obj({'player_id': PLAYER, 'muted': {'type': 'boolean'}}, ['player_id', 'muted']), music.set_mute),
    Tool('ma_group_players', PLAYBACK, 'Group (sync) member players to a target player.',
         obj({'target_player_id': PLAYER, 'member_player_ids': {'type': 'array', 'items': PLAYER, 'minItems': 1,
                                                                'maxItems': 16, 'uniqueItems': True}},
             ['target_player_id', 'member_player_ids']), music.group),
    Tool('ma_ungroup_player', PLAYBACK, 'Remove a player from its group.', obj({'player_id': PLAYER}, ['player_id']),
         music.ungroup),
    # 4 CamillaDSP -------------------------------------------------------------------
    Tool('dsp_get_config', READ, 'Active CamillaDSP configuration and any existing limit violations. Worker mode: '
         'the websocket is private_by_design; returns the worker\'s accepted configuration instead.', obj(),
         dsp.active_config),
    Tool('dsp_get_filters', READ, 'CamillaDSP filters, mixers and pipeline summary with the left/right/sub channel '
         'map. Worker mode: private_by_design; returns the worker\'s accepted configuration.',
         obj(), dsp.filters_and_pipeline),
    Tool('dsp_get_levels', READ, 'Signal levels (dBFS), peaks, clipped-sample count, load, main volume and mute. '
         'Worker mode: private_by_design; returns the worker status.',
         obj(), dsp.levels),
    Tool('dsp_set_main_volume', WRITE, 'LEGACY websocket path (refused in worker mode). Set CamillaDSP main volume '
         'in dB (never above limits.volume_ceiling_db). Backs up first.', obj({'volume_db': {'type': 'number', 'minimum': -100, 'maximum': 0},
                                          'reason': REASON}, ['volume_db']), dsp.set_main_volume),
    Tool('dsp_set_mute', WRITE, 'LEGACY websocket path (refused in worker mode). Mute or unmute CamillaDSP main '
         'output. Muting needs allow_write only; unmuting also needs allow_playback (it can make sound). '
         'Backs up first.',
         obj({'muted': {'type': 'boolean'}, 'reason': REASON}, ['muted']), dsp.set_main_mute),
    Tool('dsp_confirm_change', WRITE, 'LEGACY websocket path. Keep the unconfirmed DSP configuration change(s). '
         'Only needed when the operator set require_approval: then every configuration write is a trial, and '
         'without this call within limits.confirm_seconds the configuration from before it is restored.',
         obj(), dsp.confirm_change),
    Tool('dsp_update_peq', WRITE, 'Change, add or replace EQ filters. Worker mode: filter names one filter as '
         '<speaker>_correction_<number> (e.g. left_correction_0) and changes only the values given; channel with freq, '
         'q and gain adds a filter; channel with filters replaces its whole EQ (an empty list removes it). type is '
         f'Peaking (default), Lowshelf or Highshelf. {EQ_LIMITS_TEXT} {APPLIED} Legacy mode: changes freq/Q/gain of a '
         'Biquad Peaking filter, or creates one on a mapped channel; filter is required. Cut-only, validated against '
         'hard and configured limits; backup first.',
         obj({'filter': {'type': 'string', 'pattern': r'^[A-Za-z0-9_-]{1,64}$'}, 'channel': SPEAKER,
              'type': {'type': 'string', 'enum': list(FILTER_TYPES), 'description': 'Worker mode only.'},
              'freq': NUM, 'q': NUM, 'gain': NUM,
              'filters': {'type': 'array', 'maxItems': 10, 'items': EQ_ITEM,
                          'description': 'Worker mode only: the complete new list for channel.'},
              'reason': REASON}, minProperties=1), dsp.update_peq),
    Tool('dsp_set_channel_delay', WRITE, 'Set the delay (ms) of one channel. Worker mode: '
         f"{BOUNDS['speaker_delay_ms'][0]:g} to {BOUNDS['speaker_delay_ms'][1]:g} ms, absolute; other speakers keep "
         f'theirs. {APPLIED} Legacy mode: an ops_<channel>_delay filter on left/right/sub; backup first.',
         obj({'channel': SPEAKER, 'delay_ms': NUM, 'reason': REASON}, ['channel', 'delay_ms']), dsp.set_delay),
    Tool('dsp_set_channel_gain', WRITE, 'Set the level trim (dB) of one channel. Cut-only. Worker mode: '
         f"{BOUNDS['speaker_trim_db'][0]:g} to {BOUNDS['speaker_trim_db'][1]:g} dB, absolute; other speakers keep "
         f'theirs. {APPLIED} Legacy mode: an ops_<channel>_gain filter on left/right/sub; backup first.',
         obj({'channel': SPEAKER, 'gain_db': NUM, 'reason': REASON}, ['channel', 'gain_db']), dsp.set_channel_gain),
    Tool('dsp_set_crossover', WRITE, WORKER_ONLY + 'Set the crossover of the active layout. Mains and subwoofer: '
         'frequency_hz for one shared corner, or mains_highpass_hz and/or sub_lowpass_hz for a split one (slope fixed '
         'at LR4). Bi-amp: tweeter_highpass_hz, woofer_lowpass_hz and/or crossover_type (slope). What is not given '
         'stays as it is. The tweeter high-pass is never below the floor in the owner protection policy: too low a '
         f'corner can destroy a tweeter, so ask the user for the corner its maker allows and never guess it. {APPLIED}',
         obj({'frequency_hz': _bound('crossover_hz', 'Hz'), 'mains_highpass_hz': _bound('mains_highpass_hz', 'Hz'),
              'sub_lowpass_hz': _bound('sub_lowpass_hz', 'Hz'),
              'tweeter_highpass_hz': _bound('tweeter_highpass_hz', 'Hz, and at or above the policy floor'),
              'woofer_lowpass_hz': _bound('woofer_lowpass_hz', 'Hz'),
              'crossover_type': {'type': 'string', 'enum': list(CROSSOVER_TYPES),
                                 'description': 'LR4 and BW4: 24 dB/octave; BW2: 12 dB/octave.'}}, minProperties=1),
         worker_dsp.set_crossover),
    Tool('dsp_snapshot_list', READ, WORKER_ONLY + 'Saved DSP snapshots: id, name, note, time, layout, whether each one '
         'matches the active configuration and whether it is compatible with the present speaker setup.', obj(),
         worker_dsp.snapshot_list),
    Tool('dsp_snapshot_save', WRITE, WORKER_ONLY + 'Save the active DSP configuration under a new name on the '
         'dashboard. Changes no sound. A name that exists is refused; nothing is deleted when the store is full.',
         REGISTRY.get('dsp_snapshot_save').input_schema, worker_dsp.snapshot_save),
    Tool('dsp_snapshot_restore', WRITE, WORKER_ONLY + 'Make a saved snapshot the active DSP configuration again. Refused '
         'when it would change the layout, outputs, polarity or a bi-amp tweeter high-pass. Applies at once and stays; it '
         'stops playback and takes effect at the next Play. room_revert_correction with the returned worker_proposal_id '
         'undoes it. Refused with require_approval.', obj({'id': SNAPSHOT_ID}, ['id']), worker_dsp.snapshot_restore),
    Tool('dsp_snapshot_delete', WRITE, WORKER_ONLY + 'Delete one saved DSP snapshot for good. Changes no sound.',
         obj({'id': SNAPSHOT_ID}, ['id']), worker_dsp.snapshot_delete),
    Tool('dsp_preset_list', READ, WORKER_ONLY + 'Presets that dsp_preset_apply accepts: the built-in listening presets '
         '(kind builtin, with their filters) and the saved profiles (kind saved).', obj(), worker_dsp.preset_list),
    Tool('dsp_preset_apply', WRITE, WORKER_ONLY + 'Apply a preset from dsp_preset_list. A built-in one ("builtin:*") '
         'replaces only the correction EQ, also a measured one; "flat" removes it. A saved profile also sets levels, '
         f'delays and the subwoofer crossover. One the device cannot reproduce exactly is refused. {APPLIED}',
         obj({'preset': {'type': 'string', 'minLength': 1, 'maxLength': 32, 'description': 'id from dsp_preset_list.'}},
             ['preset']), worker_dsp.preset_apply),
    Tool('dsp_ab_compare', WRITE, WORKER_ONLY + 'Compare the configuration before the last DSP change (A) with the changed '
         'one (B). action: start opens the comparison and changes no sound; toggle makes the other one active; keep ends '
         'it with the active one; revert ends it with A. A switch stops playback and takes effect at the next Play. '
         'Levels are not loudness-matched. Any other DSP change ends the comparison. With require_approval every switch '
         'needs approval.',
         obj({'action': {'type': 'string', 'enum': ['start', 'toggle', 'keep', 'revert']}}, ['action']),
         worker_dsp.ab_compare),
    Tool('dsp_identify_speaker', MEASURE, WORKER_ONLY + 'AUDIBLE: three short tones on one speaker, to check the wiring. '
         'Tell the user first and ask afterwards which speaker they heard. speaker is a role of the active layout. The '
         f"worker picks a frequency that is safe for it. Level {BOUNDS['identify_level_dbfs'][0]:g} to "
         f"{BOUNDS['identify_level_dbfs'][1]:g} dBFS (default -30); the operator and the owner policy can only lower that "
         'ceiling. Refused while music plays and with require_approval. Changes no configuration.',
         obj({'speaker': {'type': 'string', 'enum': list(room.ROLES)},
              'level_dbfs': _bound('identify_level_dbfs', 'dBFS')}, ['speaker']), worker_dsp.identify_speaker),
    Tool('dsp_list_backups', READ, 'Automatic DSP backups (newest first).',
         obj({'limit': {'type': 'integer', 'minimum': 1, 'maximum': 200}}), dsp.list_backups),
    Tool('dsp_restore_backup', WRITE, 'LEGACY websocket path (refused in worker mode). Restore a DSP backup. The restore is validated against limits and itself backed '
         'up first; a backup with unbounded filters, processors or pipeline steps, or values outside '
         'the hard caps, or without the active protection limiter, is refused. '
         'restore_volume also restores main volume/mute (ceiling enforced; an unmuted '
         'backup is only unmuted when allow_playback is on).',
         obj({'backup_id': ID, 'restore_volume': {'type': 'boolean'}}, ['backup_id']), dsp.restore_backup),
    # 5 Room correction --------------------------------------------------------------
    Tool('room_import_measurement', LOCAL, 'Import a REW frequency-response text export (File > Export > Measurement '
         'as text) for a channel into the measurement history.',
         obj({'text': {'type': 'string', 'minLength': 1, 'maxLength': 262144}, 'channel': CHANNEL,
              'label': {'type': 'string', 'maxLength': 100}, 'distance_m': {'type': 'number', 'minimum': 0.1,
                                                                            'maximum': 30},
              'notes': {'type': 'string', 'maxLength': 500}}, ['text', 'channel']), room.import_measurement),
    Tool('room_list_measurements', READ, 'Measurement history (newest first).',
         obj({'limit': {'type': 'integer', 'minimum': 1, 'maximum': 500}}), room.list_measurements),
    Tool('room_compare_to_target', READ, 'Compare a measurement to a target curve (flat by default; optional tilt and '
         'bass shelf). Returns the deviation curve and worst deviations.',
         obj(CORRECTION, ['measurement_id']), room.compare_to_target),
    Tool('room_propose_peq', LOCAL, 'Propose cut-biased PEQ filters for a measurement (bounded boost, filter count and '
         'range). Stored as a proposal; does not change DSP. Worker mode: fitted inside the worker limits (cut-only, '
         'at most 6 filters per channel, gain -12..0 dB, Q 0.5-10, 20-1000 Hz, sub up to 300 Hz); a max_boost_db '
         'above 0 or more than 6 filters is refused there.',
         obj({**CORRECTION, 'channel': {'type': 'string', 'enum': list(SPEAKERS)}, 'max_filters': {'type': 'integer', 'minimum': 1, 'maximum': 10},
              'max_boost_db': {'type': 'number', 'minimum': 0, 'maximum': 6}}, ['measurement_id']), room.propose_peq),
    Tool('room_propose_alignment', LOCAL, 'Propose mains+sub delay and level alignment from measure_sweep results '
         '(measurement_ids: arrival times, DSP delays active while measuring removed), distances, impulse peak '
         'times and/or measured levels. Stored as a proposal; does not change DSP. Worker mode: every speaker '
         'gets its own cut-only trim and delay; name roles (e.g. sub_1, high_left) to set the speakers of a 2.2 or '
         'bi-amp layout apart.',
         obj({'measurement_ids': {'type': 'array', 'items': ID, 'minItems': 2, 'maxItems': 3, 'uniqueItems': True},
              'distances_m': PER_CHANNEL(0.1, 30), 'impulse_peaks_ms': PER_CHANNEL(-1000, 1000),
              'levels_db': PER_CHANNEL(-200, 200)}), room.propose_alignment),
    Tool('room_preview_yaml', READ, 'CamillaDSP YAML fragment for a proposal (filters and pipeline steps).',
         obj({'proposal_id': ID}, ['proposal_id']), room.preview_yaml),
    Tool('room_apply_correction', WRITE, 'Apply a stored proposal. Worker mode: sends the accepted configuration '
         'with this change to the device worker (propose, validate, apply). Cut-only; refused if the proposal '
         'was fitted on a measurement taken with the correction active. The change applies at once and stays; '
         'room_revert_correction undoes it. Apply and revert stop playback; press Play again. '
         'Legacy mode: writes to CamillaDSP (re-validated; backup first; replaces earlier ops_rc_* filters for '
         'that channel). Only if the operator set require_approval: status "awaiting_human_approval" carries the '
         'exact command for the user, call again after they ran it, and the change is a trial.',
         obj({'proposal_id': ID}, ['proposal_id']), room.apply),
    Tool('room_confirm_correction', WRITE, 'Worker mode: keep the configuration that is on trial '
         '(audio.config.confirm). Only needed with require_approval; direct changes already stay. Call it after listening / a verification sweep, with the user\'s agreement.',
         obj({'proposal_id': WORKER_ID}, ['proposal_id']), room.confirm_correction),
    Tool('room_revert_correction', WRITE, 'Worker mode: return to the configuration before the last apply '
         '(audio.config.revert), once after an apply. Playback is halted '
         'and the earlier configuration loads at the next Play.',
         obj({'proposal_id': WORKER_ID}, ['proposal_id']), room.revert_correction),
    Tool('tuning_status', READ, 'What may be changed now: mode (worker/legacy), whether DSP changes and measurement '
         'are allowed, the owner policy, the active protection (limiter, high-passes), a configuration trial and '
         'its remaining time, and the running measurement. With require_approval also the proposals awaiting '
         'human approval with the exact command, and the valid approval grants.', obj(), room.tuning_status),
    # 6 Room model and measurement plan ---------------------------------------------
    Tool('room_profile_get', READ, 'The stored room profile (dimensions, speakers, listening positions, seating, '
         'obstacles, notes; metres) and which fields are still missing.', obj(), room_model.get_profile),
    Tool('room_profile_update', LOCAL, 'Partially update the room profile: objects in "set" are merged (send only '
         'what changed), lists/text replace; "remove" deletes fields (e.g. "speakers.sub2"). Lengths in "units". '
         'x from the left side wall, y from the front (speaker) wall, z / ear_height from the floor.',
         obj({'set': PROFILE, 'remove': {'type': 'array', 'maxItems': 20,
                                         'items': {'type': 'string', 'pattern': r'^[a-z_]{1,32}(\.[a-z0-9_]{1,32})?$'}},
              'units': UNITS}), room_model.update_profile),
    Tool('room_modes', READ, 'Axial room modes, expected problem frequencies (stacked modes, gaps), how strongly each '
         'mode couples at the seat and the sub, and simple placement advice. Uses the stored profile; '
         'dimensions_m overrides it for a what-if.',
         obj({'dimensions_m': DIMS, 'units': UNITS, 'max_hz': {'type': 'number', 'minimum': 50, 'maximum': 500},
              'listening_position': LISTEN}), room_model.modes_tool),
    Tool('measure_plan', READ, 'Preview the microphone plan: main seat plus 4-8 nearby positions around it at ear '
         'height, each described in plain words (metric and imperial), with the mic orientation.',
         obj(PLAN), measure_session.plan_tool),
    # 7 Measurement ------------------------------------------------------------------
    Tool('measure_status', READ, 'Measurement readiness: measurement extra installed, backend, player/recorder '
         'configured, channels, loopback/timing reference, level limits, confirmed levels, running measurement. '
         'Also the microphone (measurement.mic): kind (usb_calibrated / interface_input), capture_channels and '
         'mic_channel, the calibration active per orientation (0 / 90 degrees), whether SPL is estimated '
         '(spl_basis) and, when a required calibration is missing, the next tool to call.',
         obj(), measure.status),
    Tool('measure_list_devices', READ, 'List capture devices via the configured read-only commands (e.g. arecord -l, '
         'pw-record --list-targets).', obj(), measure.list_devices),
    Tool('measure_import_calibration', LOCAL, 'Import a microphone calibration file (UMIK/miniDSP text with "Sens '
         'Factor" header, or generic "freq dB" lines; 0- or 90-degree variant). Give exactly one of: text (the file '
         'contents), path (a file name inside the operator-configured measurement.calibration.import_dir; nothing '
         'else on the server is readable), or calibration_id + orientation (activate a stored calibration). A '
         'calibration with a known orientation becomes the active one for it (activate=false to only store it) and '
         'is then applied automatically to measurements with the mic in that orientation. A UMIK-style mic has '
         'two files (0 and 90 degrees): import both and measure with the one matching how the mic points.',
         obj({'text': {'type': 'string', 'minLength': 1, 'maxLength': 262144},
              'path': {'type': 'string', 'minLength': 1, 'maxLength': 255},
              'calibration_id': ID,
              'name': {'type': 'string', 'minLength': 1, 'maxLength': 100},
              'orientation': {'type': 'string', 'enum': ['0', '90']},
              'model': MIC_MODEL, 'serial': MIC_SERIAL, 'activate': {'type': 'boolean'}}),
         measure.import_calibration),
    Tool('measure_list_calibrations', READ, 'Stored microphone calibrations (newest first) with model, serial, '
         'provider and which orientation each is active for.', obj(), measure.list_calibrations),
    Tool('measure_calibration_status', READ, 'Which microphone calibration is active for 0 and 90 degrees (with its '
         'provenance), whether the active measurement session uses the calibration matching its mic orientation, '
         'which download providers are enabled, and the next step when none is installed.', obj(),
         measure_cal.status),
    Tool('measure_mic_detect', READ, 'Detect the measurement microphone (read-only: USB device strings in /sys, '
         'ALSA cards in /proc/asound, the configured device listing). Reports the model (UMIK-1 / UMIK-2 / unknown) '
         'and a USB serial only as a candidate to confirm with the user; otherwise asks for the serial printed on '
         'the mic.', obj({'include_device_listing': {'type': 'boolean'}}), measure_cal.detect),
    Tool('measure_calibration_fetch', WRITE, 'Download the per-serial calibration file for the user\'s microphone '
         'and install it (validated, stored with provenance, activated per orientation). provider "minidsp" '
         '(UMIK-1/UMIK-2; default for those models) submits miniDSP\'s public serial form once; its success reply is '
         'UNVERIFIED against a real serial. provider "url" (operator-enabled hosts only) downloads one https file. '
         'One request per call, no retries, rate-limited. Needs allow_write (not allow_measure). If it fails or is '
         'disabled, follow the returned manual_steps and use measure_import_calibration.',
         obj({'model': MIC_MODEL, 'serial': MIC_SERIAL,
              'orientation': {'type': 'string', 'enum': ['0', '90', 'both']},
              'provider': {'type': 'string', 'enum': sorted(measure_cal.PROVIDERS)},
              'url': {'type': 'string', 'minLength': 9, 'maxLength': 2048, 'pattern': r'^https://\S+$'},
              'activate': {'type': 'boolean'}}, ['model']), measure_cal.fetch),
    Tool('measure_get', READ, 'One stored measurement: settings, timing (source/confidence), quality, octave '
         'summary, decay times and harmonic distortion (built-in sweeps), plot metadata, exported files (.frd, '
         'REW .txt, impulse WAV); include_points for the full curve.',
         obj({'measurement_id': ID, 'include_points': {'type': 'boolean'}}, ['measurement_id']),
         measure.get_measurement),
    Tool('measure_noise_check', MEASURE, 'Record ~3 s of background noise from the measurement mic (plays nothing) '
         'and judge it: ok / too_noisy / suspiciously_silent. With session_id it advances the session; '
         'accept_noisy=true only if the user accepts a noisy room.',
         obj({'session_id': ID, 'seconds': {'type': 'number', 'minimum': 1, 'maximum': 10},
              'accept_noisy': {'type': 'boolean'}}), measure_session.noise_check_tool),
    Tool('measure_level_check', MEASURE, 'AUDIBLE: short test tones on one channel, starting gentle and rising in '
         'capped steps until the target SNR or the mic headroom is reached (never above the level cap). The '
         'confirmed level expires (limits.level_ttl_seconds) and is bound to the main volume, mute, routing, '
         'capture device and calibration_id (default: the session\'s). Tell the user first. '
         'With require_approval it returns approval_required with the command for the user. A usb_calibrated microphone is refused with '
         'calibration_required until the calibration file for the mic orientation in use is installed (see '
         'measure_calibration_status; a session started without one must be restarted with '
         'measure_session_start replace=true). With an SPL estimate the steps stop at measurement.mic.max_spl_db '
         '(reason max_spl); that estimate is nominal_unverified, not a calibrated sound level.',
         obj({'channel': MCHANNEL, 'session_id': ID,
              'start_level_dbfs': {'type': 'number', 'minimum': -90, 'maximum': 0},
              'calibration_id': ID}, ['channel']),
         measure_session.level_check_tool),
    Tool('measure_sweep', MEASURE, 'AUDIBLE: one log sweep on one channel through the stack (CamillaDSP limits '
         'apply), analysed (response, phase, group delay, arrival time, SNR, clipping, decay times, harmonic '
         'distortion), quality-checked and stored with REW-importable exports. '
         'Level is limited to the level-check result. Tell the user first. '
         'With require_approval it returns approval_required with the command for the user. Worker mode: the '
         'device worker plays the sweep; bypass_correction=true (default) measures without the correction '
         'filters and is the only valid basis for a new correction, false measures the corrected system for '
         'verification. A usb_calibrated microphone is refused with calibration_required without the '
         'calibration for its orientation. Stored points are relative dB; exports are shifted to estimated SPL '
         'only when an SPL basis exists (nominal_unverified). A USB mic and the DAC run on separate clocks: '
         'magnitude is valid, phase and timing are low confidence.',
         obj({'channel': MCHANNEL, 'session_id': ID, 'bypass_correction': {'type': 'boolean'},
              'level_dbfs': {'type': 'number', 'minimum': -90, 'maximum': 0},
              'freq_min_hz': {'type': 'number', 'minimum': 5, 'maximum': 24000},
              'freq_max_hz': {'type': 'number', 'minimum': 5, 'maximum': 24000},
              'sweep_seconds': {'type': 'number', 'minimum': 1, 'maximum': 60},
              'smoothing': {'type': 'string', 'enum': list(SMOOTHING)},
              'calibration_id': ID, 'label': {'type': 'string', 'maxLength': 100}},
             ['channel']), measure_session.sweep_tool),
    Tool('measure_abort', STOP, 'Stop the running measurement now (only the player/recorder this server started; '
         'in worker mode also the worker\'s measurement run, never music). Always allowed.', obj(), measure.abort),
    Tool('measure_average', LOCAL, 'Average 2-16 stored measurements (power = level average, position independent; '
         'vector = complex average of peak-referenced phase; refused unless every input has high-confidence '
         'loopback timing, or allow_low_confidence=true, which flags the result) into a new history measurement.',
         obj({'measurement_ids': {'type': 'array', 'items': ID, 'minItems': 2, 'maxItems': 16, 'uniqueItems': True},
              'method': AVERAGE, 'channel': MCHANNEL, 'label': {'type': 'string', 'maxLength': 100},
              'allow_low_confidence': {'type': 'boolean'}},
             ['measurement_ids']), measure_session.average_tool),
    # 8 Guided measurement session ---------------------------------------------------
    Tool('measure_session_start', LOCAL, 'Start a guided multi-position measurement session from the room profile '
         '(resumable; persisted). Returns the plan and the first step. Plays nothing.',
         obj({**PLAN, 'channels': {'type': 'array', 'items': MCHANNEL, 'minItems': 1, 'maxItems': 4,
                                   'uniqueItems': True},
              'calibration_id': ID, 'average': AVERAGE, 'replace': {'type': 'boolean'}}),
         measure_session.start),
    Tool('measure_session_status', READ, 'Progress of a measurement session (default: the active or latest one) '
         'and the exact next step.', obj({'session_id': ID, 'include_plan': {'type': 'boolean'}}),
         measure_session.status),
    Tool('measure_session_confirm_placement', LOCAL, 'Record that the USER confirmed the mic is placed at the '
         'current position. Call only after the user said so.',
         obj({'session_id': ID, 'position_id': {'type': 'string', 'pattern': r'^P[0-9]$'}},
             ['session_id', 'position_id']), measure_session.confirm_placement),
    Tool('measure_session_advance', LOCAL, 'After the quality check: next position, redo one channel, redo the '
         'position, or skip a nearby position.',
         obj({'session_id': ID, 'action': {'type': 'string',
                                           'enum': ['next', 'redo_channel', 'redo_position', 'skip_position']},
              'channel': MCHANNEL, 'accept_quality': {'type': 'boolean'}}, ['session_id', 'action']),
         measure_session.advance),
    Tool('measure_session_finish', LOCAL, 'Average the completed positions per channel (power or vector), store '
         'the averages in the measurement history and hand off to room_compare_to_target / room_propose_peq.',
         obj({'session_id': ID, 'method': AVERAGE, 'allow_partial': {'type': 'boolean'},
              'allow_low_confidence': {'type': 'boolean'}}, ['session_id']),
         measure_session.finish),
    Tool('measure_session_cancel', LOCAL, 'Cancel a session (aborts its running measurement; keeps stored '
         'measurements).', obj({'session_id': ID}, ['session_id']), measure_session.cancel),
    # 9 Listening scenes -------------------------------------------------------------
    _scene('scene_list', READ, scenes.scene_list, ' Local mode lists the built-in scenes and those saved on this server; '
           'none can be active there.'),
    _scene('scene_preview', READ, scenes.preview),
    _scene('scene_save', WRITE, scenes.save, ' Worker mode saves on the dashboard, local mode on this server.'),
    _scene('scene_delete', WRITE, scenes.delete),
    _scene('scene_apply', WRITE, scenes.apply, ' Refused with require_approval.'),
    _scene('scene_revert', WRITE, scenes.revert, ' Refused with require_approval.'),
    # 10 Guided room tuning ----------------------------------------------------------
    Tool('guided_tuning_start', WRITE, 'Start a guided room-tuning session: records the baseline configuration and runs '
         'the preflight checks. Phases: preflight, baseline_measure, analyze_room, propose_correction, ab_audition. One '
         'session can be open at a time.' + TUNING_NOTE,
         obj({'target_curve': obj({'low_hz': NUM, 'high_hz': NUM, 'tilt_db': NUM}, ['low_hz', 'high_hz', 'tilt_db']),
              'profile_name': TUNING_PROFILE,
              'measurement_level_dbfs': _bound('measurement_dbfs', 'dBFS (default -30)'),
              'identify_level_dbfs': _bound('identify_level_dbfs', 'dBFS (default -30)'),
              'baseline': {'type': 'object', 'description': 'The configuration in use (worker form), or {"configuration", '
                           '"protection"}, for example from dsp_get_config in worker mode. Without it the session uses a '
                           'neutral stereo stand-in.'}}), guided_tuning.start),
    Tool('guided_tuning_status', READ, 'The guided room-tuning session: phase, checks, findings, candidate, active slot, '
         'guardrails and the next step. Without a session the phase is none. Writes nothing.', obj(),
         guided_tuning.status),
    Tool('guided_tuning_next', WRITE, 'Run the current step of the guided room-tuning session and move on. input holds '
         'only what the phase takes: measurement in baseline_measure (required), analysis in analyze_room and candidate '
         'in propose_correction (both optional). The correction is cut-only and keeps the limiter, routing and tweeter '
         'floor; a refused step leaves the session where it was.' + TUNING_NOTE,
         obj({'input': obj({
             'measurement': {'type': 'object', 'description': '{"channels": {"left": [[hz, db], ...], ...}}; optional '
                             'level_dbfs, identify_level_dbfs, source, sample_rate, calibration_applied, arrival_ms.'},
             'analysis': {'type': 'object', 'description': '{"filters": {"left": [{"freq", "q", "gain"}], ...}} replaces '
                          'the fitted cuts.'},
             'candidate': {'type': 'object', 'description': 'A complete configuration, or {"configuration", '
                           '"protection"}.'}}, maxProperties=1)}), guided_tuning.advance),
    Tool('guided_tuning_ab', WRITE, 'Select the baseline or the candidate during the audition of the guided room-tuning '
         'session.' + TUNING_NOTE,
         obj({'slot': {'type': 'string', 'enum': list(guided_tuning.SLOTS)}}, ['slot']), guided_tuning.select),
    Tool('guided_tuning_commit', WRITE, 'Save the candidate of the guided room-tuning session as a profile on this '
         'server and end the session. A profile name that exists is refused.' + TUNING_NOTE,
         obj({'profile_name': TUNING_PROFILE}), guided_tuning.commit),
    Tool('guided_tuning_rollback', WRITE, 'End the guided room-tuning session with its baseline selected; nothing is saved '
         'as a profile.' + TUNING_NOTE, obj(), guided_tuning.rollback),
    Tool('guided_tuning_cancel', WRITE, 'Cancel the guided room-tuning session in any phase, with its baseline '
         'selected.' + TUNING_NOTE, obj(), guided_tuning.cancel),
    # 11 Profile bundles --------------------------------------------------------------
    Tool('bundle_export', READ, 'Collect the stored listening scenes, DSP snapshots, room profiles and tuning profiles '
         'as one portable bundle without host-specific values. removed and omitted list what was left out. Profiles '
         'saved by guided_tuning_commit are kept elsewhere and not included. Writes nothing.' + BUNDLE_NOTE,
         obj({'bundle_name': {'type': 'string', 'minLength': 1, 'maxLength': bundles.MAX_NAME,
                              'description': 'Name inside the bundle, without host-specific values.'}}),
         bundles.export_bundle),
    Tool('bundle_validate', READ, 'Check a bundle: format, checksum, safety limits and host-specific values. An invalid '
         'one is a normal result with valid false and the errors. Reads and writes no stored record.',
         obj({'bundle': BUNDLE}, ['bundle']), bundles.validate_bundle),
    Tool('bundle_diff', READ, 'Dry run of bundle_import: what is added, updated, unchanged or deleted, per section. '
         'Writes nothing.' + BUNDLE_NOTE, obj({'bundle': BUNDLE, 'mode': BUNDLE_MODE}, ['bundle']), bundles.diff_bundle),
    Tool('bundle_import', WRITE, 'Store the records of a bundle after saving the previous files. backup_id in the '
         'result undoes it with bundle_rollback. A bundle that breaks one safety limit is refused as a whole. Run bundle_diff '
         'first.' + BUNDLE_NOTE, obj({'bundle': BUNDLE, 'mode': BUNDLE_MODE}, ['bundle']), bundles.import_bundle),
    Tool('bundle_rollback', WRITE, 'Put back the files that a bundle_import changed. Later changes to those files are '
         'lost; undo_backup_id in the result brings them back.' + BUNDLE_NOTE,
         obj({'backup_id': {'type': 'string', 'minLength': 1, 'maxLength': 64,
                            'description': 'backup_id from bundle_import, or undo_backup_id from bundle_rollback.'}},
             ['backup_id']), bundles.rollback_bundle),
    # 12 Source routing, fleet and audit ----------------------------------------------
    Tool('routing_rules_list', READ, 'The stored source routing rules in order of priority, the built-in templates, '
         'conflicts between rules, and rules that name an unknown scene (scene_warnings; null in worker mode, where the '
         'dashboard keeps the scenes).' + ROUTING_NOTE, obj(), automation_ops.rules_list),
    Tool('routing_rule_save', WRITE, 'Create a source routing rule, or replace the one with the same id as a whole. Give '
         'either rule, or template (an id from routing_rules_list) with optional overrides, whose window and actions are '
         'merged by field. previous in the result is the replaced rule. Volume, play time and level can only be '
         'limited.' + ROUTING_NOTE,
         obj({'rule': obj(RULE, ['id', 'name', 'source', 'actions']), 'template': RULE_ID,
              'overrides': obj(RULE)}), automation_ops.rule_save),
    Tool('routing_rule_delete', WRITE, 'Delete one source routing rule. The result has the deleted rule, which '
         'routing_rule_save can store again.' + ROUTING_NOTE, obj({'rule_id': RULE_ID}, ['rule_id']),
         automation_ops.rule_delete),
    Tool('routing_simulate', READ, 'Dry run of the source routing rules: which rule wins for a source at a time, and '
         'with what limits. Without now, time and day it uses the present. matrix evaluates several sources and times of '
         'one day. Never starts playback and changes nothing.',
         obj({'source': {**SOURCE, 'description': 'Required without matrix.'},
              'now': {'type': 'string', 'maxLength': 40,
                      'description': 'ISO 8601 date and time instead of time and day. With a UTC offset it is converted '
                                     'to timezone; without one it is wall-clock time there.'},
              'timezone': {'type': 'string', 'minLength': 1, 'maxLength': 64,
                           'description': 'IANA name, e.g. Europe/Berlin (default: the time zone of this server).'},
              'time': HHMM, 'day': DAY,
              'matrix': {'type': 'boolean'},
              'sources': {'type': 'array', 'items': SOURCE, 'minItems': 1, 'uniqueItems': True,
                          'description': 'With matrix; default: every source.'},
              'times': {'type': 'array', 'items': HHMM, 'minItems': 1, 'maxItems': 48, 'uniqueItems': True,
                        'description': f'With matrix; default: {", ".join(source_routing.DEFAULT_TIMES)}, or the '
                                       'time of now.'}}), automation_ops.simulate),
    Tool('fleet_targets_list', READ, 'The registered audio systems with topology, current bundle, drift status and the '
         'outcome of the last recorded sync. include_history adds the sync log, newest first.' + FLEET_NOTE,
         obj({'tag': FLEET_TAG, 'include_history': {'type': 'boolean'},
              'history_limit': {'type': 'integer', 'minimum': 1, 'maximum': automation_ops.MAX_HISTORY,
                                'description': f'Default {fleet_profiles.DEFAULT_HISTORY_LIMIT}.'}}),
         automation_ops.targets_list),
    Tool('fleet_target_upsert', WRITE, 'Register an audio system, or change the given fields of the one with this id; '
         'the other fields stay. A new one needs name and topology. Addresses, host names, paths and secrets are '
         'refused.' + FLEET_NOTE, obj({'target': FLEET_TARGET}, ['target']), automation_ops.target_upsert),
    Tool('fleet_sync_plan', READ, 'Dry run: for each registered system, whether a profile bundle is compatible, '
         'needs_review or incompatible, with the reasons. Do not import a bundle into a needs_review system before a '
         'person has settled the reasons.' + FLEET_NOTE,
         obj({'bundle': BUNDLE, 'target_ids': {'type': 'array', 'items': TARGET_ID, 'minItems': 1,
                                               'maxItems': fleet_profiles.MAX_TARGETS, 'uniqueItems': True,
                                               'description': 'Default: every target.'}}, ['bundle']),
         automation_ops.sync_plan),
    Tool('audit_report_generate', READ, 'Audit the records in the state directory of this server against the '
         'speaker-safety limits, with acoustic drift and routing conflicts. Private values are masked; share_safe says '
         'whether the report may be shared. Writes no file. Status, score and counts always cover every domain.',
         obj({'domains': {'type': 'array', 'items': {'type': 'string', 'enum': list(audit_report.DOMAINS)}, 'minItems': 1,
                          'uniqueItems': True, 'description': 'Return only these domains and their findings.'},
              'include_markdown': {'type': 'boolean', 'description': 'Add the report as Markdown (default false). Not '
                                                                     'with domains.'}}), automation_ops.audit_generate),
    # 13 Acoustics --------------------------------------------------------------------
    Tool('target_curves_list', READ, 'The built-in reference target curves and the stored custom ones, with their '
         'points.' + CURVE_NOTE,
         obj({'kind': {'type': 'string', 'enum': list(acoustics_ops.KINDS), 'description': 'Default all.'}}),
         acoustics_ops.curves_list),
    Tool('target_curve_save', WRITE, 'Save a custom target curve, or replace the one with the same id as a whole. Applies '
         'at once; previous in the result is the replaced curve. The id of a built-in curve, and addresses, paths and '
         'secrets, are refused.' + CURVE_NOTE, obj({'curve': CURVE}, ['curve']), acoustics_ops.curve_save),
    Tool('target_curve_delete', WRITE, 'Delete one custom target curve at once. The result has the deleted curve, which '
         'target_curve_save can store again. Built-in curves cannot be deleted.' + CURVE_NOTE,
         obj({'curve_id': CURVE_ID}, ['curve_id']), acoustics_ops.curve_delete),
    Tool('target_peq_synthesize', READ, 'Compare a measurement with a target curve and plan peaking filters that lower the '
         'peaks, with a CamillaDSP preview and the predicted response. Cut-only: a dip is never filled. For the tweeter '
         'output of a bi-amp system give tweeter_floor_hz; no filter is placed below it. Give either target_id or '
         'target_curve, and either measurement or freqs_hz and db.' + PLAN_NOTE,
         obj({**MEASURED,
              'target_id': {**CURVE_ID, 'description': 'id from target_curves_list.'},
              'target_curve': {**CURVE, 'description': 'A curve that is used without being stored.'},
              'max_bands': {'type': 'integer', 'minimum': 0, 'maximum': target_curves.MAX_BANDS,
                            'description': 'Default 8.'},
              'min_freq_hz': _within(target_curves.FREQ_HZ, 'Hz', ' Default 30.'),
              'max_freq_hz': _within(target_curves.FREQ_HZ, 'Hz', ' Default 16000.'),
              'max_cut_db': {**NUM, 'description': 'Deepest cut, below 0: ' + _range(target_curves.GAIN_DB, 'dB')
                                                   + ' Default -12.'},
              'min_peak_db': _within(target_curves.MIN_PEAK_DB, 'dB', ' Smaller peaks are left alone. Default 1.5.'),
              'q_range': {'type': 'array', 'items': {**NUM, 'minimum': target_curves.Q[0], 'maximum': target_curves.Q[1]}, 'minItems': 2,
                          'maxItems': 2, 'description': 'Lowest and highest Q. Default [0.7, 8].'},
              'sample_rate_hz': {'type': 'integer', 'minimum': target_curves.SAMPLE_RATE_HZ[0],
                                 'maximum': target_curves.SAMPLE_RATE_HZ[1], 'description': 'Default 48000.'},
              'reference_level_db': {**NUM, 'description': 'Measured level that counts as 0 dB of the target. Default: '
                                                           'aligned from 200 to 2000 Hz.'},
              'tweeter_floor_hz': {**NUM, 'description': 'Tweeter protection floor: ' + _range(
                  (target_curves.TWEETER_FLOOR_HZ, target_curves.FREQ_HZ[1]), 'Hz')}}),
         acoustics_ops.peq_synthesize),
    Tool('crossover_plan_generate', READ, 'Design crossovers, trims, polarity and a CamillaDSP preview for a speaker '
         'topology. A bi-amp plan always has a tweeter high-pass at or above 800 Hz and twice the tweeter resonance; a '
         'lower request is raised, see safety_enforced. Trims only cut. main_distance_m with sub_distance_m adds '
         'subwoofer delay and polarity, never a negative delay.' + PLAN_NOTE,
         obj({'topology': {'type': 'string', 'enum': list(crossover_advisor.TOPOLOGIES)},
              'main_driver': _driver('main'), 'tweeter_driver': _driver('tweeter'), 'sub_driver': _driver('sub'),
              'requested_main_sub_hz': {**NUM, 'description': 'Default 80, moved into the range both drivers can play.'},
              'requested_tweeter_hz': {**NUM, 'description': 'Default: chosen from the ranges of the drivers.'},
              'slope': {'type': 'string', 'enum': list(crossover_advisor.SLOPES), 'description': 'Default LR4.'},
              'sample_rate_hz': {'type': 'integer', 'minimum': crossover_advisor.SAMPLE_RATE_RANGE_HZ[0],
                                 'maximum': crossover_advisor.SAMPLE_RATE_RANGE_HZ[1], 'description': 'Default 48000.'},
              'main_distance_m': {**NUM, 'description': 'Main speaker to listener, above 0 to 100 m.'},
              'sub_distance_m': {**NUM, 'description': 'Subwoofer to listener, above 0 to 100 m.'},
              'speed_of_sound_mps': SPEED,
              'measured_phase_diff_deg': {**NUM, 'description': 'Phase of the sub relative to the main speaker at the '
                                                                'crossover, without flight time; positive: the sub '
                                                                'leads.'}}, ['topology']),
         acoustics_ops.crossover_generate),
    Tool('crossover_plan_audit', READ, 'Check any crossover plan, also a hand-made one: tweeter high-pass, cut-only trims, '
         'delays, subsonic protection of a ported sub, polarity and level limits. An unsafe plan is a normal result with '
         'safe false and the violations.' + PLAN_NOTE,
         obj({'plan': {'type': 'object', 'description': 'plan from crossover_plan_generate, or one of the same shape.'}},
             ['plan']), acoustics_ops.crossover_audit),
    Tool('room_modes_analyze', READ, 'Predict the axial, tangential and oblique modes of a rectangular room from its size, '
         'with the Schroeder frequency, the Bonello check and the proportions. A wall or listener distance, or sub_count, '
         'adds placement advice. room_modes instead uses the stored room profile.' + PLAN_NOTE,
         obj({**ROOM_SIZE, **ROOM_OPTIONS, 'speed_of_sound_mps': SPEED,
              'front_wall_m': _within(room_acoustics.BOUNDARY_M, 'm', ' Speaker to the wall behind it.'),
              'side_wall_m': _within(room_acoustics.BOUNDARY_M, 'm', ' Speaker to the nearest side wall.'),
              'listener_from_front_m': _within(room_acoustics.BOUNDARY_M, 'm', ' Listener to the front wall.'),
              'sub_count': {'type': 'integer', 'minimum': 1, 'maximum': room_acoustics.MAX_SUBS,
                            'description': 'Default 1.'}}, acoustics_ops.ROOM), acoustics_ops.modes_analyze),
    Tool('room_sbir_analyze', READ, 'Predict the nulls caused by reflections from the walls, floor and ceiling near a '
         'speaker (SBIR), and warn when two distances coincide. Such a null is fixed by moving the speaker and must never '
         'be boosted.' + PLAN_NOTE,
         obj({**WALL_DISTANCES, 'speed_of_sound_mps': SPEED}, ['front_wall_m']), acoustics_ops.sbir_analyze),
    Tool('room_response_classify', READ, 'Find the clear peaks and dips of a measurement from 10 Hz to 2 kHz and their '
         'probable cause: a peak of a room mode is a candidate for a cut, a null must be fixed by moving something and '
         'never boosted. Matching needs the room dimensions or room_analysis, and the boundary distances or '
         'sbir_analysis. Give either measurement or freqs_hz and db.' + PLAN_NOTE,
         obj({**MEASURED, **ROOM_SIZE, **ROOM_OPTIONS, **WALL_DISTANCES, 'speed_of_sound_mps': SPEED,
              'room_analysis': ROOM_ANALYSIS, 'sbir_analysis': SBIR_ANALYSIS,
              'peak_threshold_db': _within(room_acoustics.PEAK_DB, 'dB', ' Default 3.'),
              'dip_threshold_db': _within(room_acoustics.DIP_DB, 'dB', ' Default -4.')}),
         acoustics_ops.response_classify),
    Tool('room_decay_analyze', READ, 'How long the room keeps a sound: EDT, T20, T30 and RT60, clarity (C50, C80, D50), '
         'slap and flutter echoes, and how each octave band fits the target of the room type. Give one kind of input: an '
         'impulse response (samples with sample_rate_hz), known RT60 values (bands), or the room dimensions for a Sabine and '
         'Eyring estimate. Only an impulse response shows echoes. Decay is fixed in the room, never with an EQ boost.'
         + PLAN_NOTE,
         obj({'samples': {'type': 'array', 'items': NUM, 'minItems': 1,
                          'description': f'Impulse response, at most {room_decay.MAX_SAMPLES} samples.'},
              'sample_rate_hz': _within(room_decay.SAMPLE_RATE_HZ, 'Hz', ' Required with samples.'),
              'bands': {**obj({str(center): BAND_DECAY for center in room_decay.OCTAVE_BANDS_HZ}, minProperties=1),
                        'description': 'For each octave band in Hz: ' + DECAY_FIELDS},
              'broadband': {**BAND_DECAY, 'description': 'With bands: ' + DECAY_FIELDS + ' Default: the mean of 500 and '
                                                         '1000 Hz.'},
              **ROOM_SIZE, 'surface': SURFACE, 'room_type': ROOM_TYPE}), room_multisub_ops.decay_analyze),
    Tool('room_decay_compare', READ, 'What a treatment changed: RT60 per octave band, clarity, bass and treble ratio and '
         'target score before and after, with a verdict. Every change is after minus before.' + PLAN_NOTE,
         obj({'before': {'type': 'object', 'description': DECAY_SIDE}, 'after': {'type': 'object', 'description': DECAY_SIDE},
              'room_type': {**ROOM_TYPE, 'description': 'Judge both for this type. Default: that of before, or else '
                                                        f'{room_decay.DEFAULT_ROOM_TYPE}.'}}, ['before', 'after']),
         room_multisub_ops.decay_compare),
    Tool('room_decay_treatment', READ, 'What to change in the room, the most serious first: bass traps, panels, ceiling cloud, '
         'diffusion, with placement. The room dimensions add areas and the estimated Sabine and Eyring RT60 after each step. '
         'What EQ may do is listed apart and is only ever a cut. Give profile, the room dimensions or both.' + PLAN_NOTE,
         obj({'profile': {'type': 'object', 'description': 'profile from room_decay_analyze, or an object with bands, or '
                                                           'with samples and sample_rate_hz.'},
              **ROOM_SIZE, 'surface': SURFACE, 'room_type': {**ROOM_TYPE, 'description': 'Sets the target limits. Default: '
                                                             f'that of profile, or else {room_decay.DEFAULT_ROOM_TYPE}.'}}),
         room_multisub_ops.decay_treatment),
    Tool('multisub_optimize', READ, 'Find the delay, polarity and trim of 2 to 4 subwoofers that make the bass most alike at 1 '
         'to 6 seats, with optional shared EQ cuts and a CamillaDSP preview. Never a boost, a negative delay or one above 25 '
         'ms. Every sub with a port tuning gets a subsonic high-pass at 15 Hz or higher. Can take several seconds. Give '
         'responses, or a room: preset, or dimensions_m with subs_m and seats_m.' + PLAN_NOTE,
         obj({**SUB_SYSTEM,
              'max_peq': {'type': 'integer', 'minimum': 0, 'maximum': multisub_optimizer.MAX_PEQ,
                          'description': 'Most EQ cuts, the same for all subs. Default 0.'},
              'ported_tuning_hz': SUB_TUNING, 'sample_rate_hz': SUB_RATE}), room_multisub_ops.multisub_optimize),
    Tool('multisub_simulate', READ, 'The summed level of 2 to 4 subwoofers at each seat from 20 to 120 Hz and how even it is, '
         'with or without an alignment. An alignment outside the safety limits is refused. Give responses, or a room: preset, '
         'or dimensions_m with subs_m and seats_m.' + PLAN_NOTE,
         obj({**SUB_SYSTEM,
              'alignment': {'anyOf': [{'type': 'array', 'items': {'type': 'object'}}, {'type': 'object'}],
                            'description': 'plan from multisub_optimize, or a list with one object per sub: '
                                           f'{SUB_LIMITS}, optional subsonic_hpf and peq. What is left out is neutral. '
                                           'Default: nothing aligned.'},
              'shared_peq': {'type': 'array', 'items': {'type': 'object'},
                             'description': 'EQ cuts for all subs, not together with a whole plan. ' + SUB_PEQ},
              'sample_rate_hz': SUB_RATE}), room_multisub_ops.multisub_simulate),
    Tool('multisub_audit', READ, 'Check any multi-subwoofer plan, also a hand-made one: delays, cut-only trims and EQ, '
         'polarity, the subsonic high-pass of ported subs, and whether the CamillaDSP preview matches. An unsafe plan is a '
         'normal result with safe false and the violations.' + PLAN_NOTE,
         obj({'plan': {'type': 'object', 'description': 'plan from multisub_optimize, or an object with subwoofers and '
                                                        f'optional shared_peq. Each sub: {SUB_LIMITS}, optional subsonic_hpf '
                                                        'and peq.'},
              'ported_tuning_hz': {**SUB_TUNING, 'description': SUB_TUNING['description'] + ' Counts whatever the plan '
                                                                'says.'}}, ['plan']), room_multisub_ops.multisub_audit),
    Tool('loudness_contour_plan', READ, 'Keep the tonal balance of a louder reference level at a low listening level, by the '
         'ISO 226:2003 equal-loudness contours: the compensation curve, the filters that follow it and a CamillaDSP preview. '
         'Cuts only: the midrange gets quieter, the bass is never boosted.' + PLAN_NOTE,
         obj(LOUDNESS_CONTOUR), loudness_ops.contour_plan),
    Tool('spl_headroom_budget', READ, 'Whether the amplifier and speakers reach a level at the seat: highest continuous and peak '
         'SPL, average and peak watts needed, headroom, clipping and thermal overload risk, and the recommended digital limiter '
         'threshold and highest volume, never above 0 dBFS. Calculated from the arguments, not measured.' + PLAN_NOTE,
         obj(SPL_BUDGET), loudness_ops.headroom_budget),
    Tool('safe_listening_plan', READ, 'Cut-only loudness compensation, SPL and headroom budget and safety audit in one plan, for '
         'a preset or your own values. If the system cannot play the target cleanly, safe is false and the guidance of the '
         'budget says what to lower.' + PLAN_NOTE,
         obj({'preset': {'type': 'string', 'enum': list(loudness_planner.LISTENING_PRESETS),
                         'description': 'Sets the levels, strength and crest factor; other arguments win over it. Default: '
                                        'none.'},
              **LOUDNESS_CONTOUR, **SPL_BUDGET,
              'target_avg_spl_db': {**SPL_BUDGET['target_avg_spl_db'], 'description': _range(
                  loudness_planner.TARGET_SPL_DB, 'dB SPL') + ' Average level wanted at the seat. Default: that of the '
                                                              'preset, or else listening_spl_db.'}}),
         loudness_ops.listening_plan),
    Tool('loudness_plan_audit', READ, 'Check any loudness and SPL plan, also a hand-made one: boosts, Q, shelf overshoot, limiter '
         'and volume ceilings, clipping and thermal risk, and that nothing is marked as applied. The budget is calculated again '
         'from its inputs. An unsafe plan is a normal result with safe false and the violations.' + PLAN_NOTE,
         obj({'plan': {'type': 'object', 'description': 'plan from safe_listening_plan, or an object with loudness (contour '
                                                        'from loudness_contour_plan) and budget (from spl_headroom_budget).'}},
             ['plan']), loudness_ops.plan_audit),
    Tool('zone_sync_plan', READ, 'The delay that makes each of 2 to 16 zones play together with the slowest one, from their '
         'buffers, filters and distances, with the sound through open doorways and CamillaDSP and Snapcast previews. Delays '
         f'only, 0 to {zone_sync.MAX_DELAY_MS:g} ms, never a boost; zones further apart are refused. Give either zones or '
         'preset_demo.' + PLAN_NOTE,
         obj({'zones': {'type': 'array', 'items': {'type': 'object'}, 'description': SYNC_ZONE},
              'preset_demo': {'type': 'boolean', 'description': 'true: plan three example zones. Not together with zones.'},
              'mode': {'type': 'string', 'enum': list(zone_sync.SYNC_MODES),
                       'description': 'Sets the group latency that gets a warning: ' + ', '.join(
                           f'{mode} above {limit:g} ms' for mode, limit in zone_sync.GROUP_LATENCY_LIMIT_MS.items())
                                      + '. Default music.'},
              'adjacent_pairs': {'type': 'array', 'items': {'type': 'object'},
                                 'description': 'Zones joined by a doorway: objects with zone_a, zone_b and '
                                                f'doorway_distance_m ({_range(zone_sync.DISTANCE_M, "m")[:-1]}).'},
              'sample_rate_hz': {**SYNC_RATE, 'description': SYNC_RATE['description'] + ' For the zones without their '
                                                                                       'own.'}}),
         sync_gain_ops.sync_plan),
    Tool('zone_sync_calibrate', READ, 'The delay of each zone from measured arrival times: the median without outliers, how '
         'repeatable the trials are, and warnings for clock drift or too few trials. The latest zone gets no delay, the '
         f'others 0 to {zone_sync.MAX_DELAY_MS:g} ms. Measures nothing itself.' + PLAN_NOTE,
         obj({'reference_zone': _short(zone_sync.MAX_NAME, 'zone_id the offsets are relative to. Not in measurements.'),
              'measurements': {'anyOf': [{'type': 'object'}, {'type': 'array', 'items': {'type': 'object'}}],
                               'description': f'{zone_sync.MIN_ZONES - 1} to {zone_sync.MAX_ZONES - 1} zones: an object with '
                                              'a list of offsets by zone_id, or a list of objects with zone_id and one of '
                                              'offsets_ms, offsets_samples or offsets (in unit). An offset says how much '
                                              'later than the reference the zone is heard, '
                                              f'{_range(zone_sync.OFFSET_MS, "ms")[:-1]}; negative is earlier. 1 to '
                                              f'{zone_sync.MAX_TRIALS} offsets per zone, best 3 or more.'},
              'unit': {'type': 'string', 'enum': list(zone_sync.UNITS), 'description': 'Of the offsets. Default ms.'},
              'sample_rate_hz': SYNC_RATE}, ['reference_zone', 'measurements']), sync_gain_ops.sync_calibrate),
    Tool('zone_sync_audit', READ, 'Check any zone sync plan or calibration, also a hand-made one: delays from 0 to '
         f'{zone_sync.MAX_DELAY_MS:g} ms, the slowest zone without a delay, no gain above 0 dB, matching previews, and that '
         'nothing is marked as applied. An unsafe plan is a normal result with safe false and the errors in audit.'
         + PLAN_NOTE,
         obj({'plan': {'type': 'object', 'description': 'plan from zone_sync_plan, calibration from zone_sync_calibrate, or '
                                                        'an object with applied false, max_gain_db and zones, each with '
                                                        'zone_id, sample_rate_hz and compensation_delay_ms.'}}, ['plan']),
         sync_gain_ops.sync_audit),
    Tool('gain_staging_analyze', READ, 'Whether a DAC overdrives or under-drives an amplifier, and how loud its hiss is at the '
         'listener: levels after trim, pad and limiter, clip point, noise, and the recommended trim and limiter ceiling, '
         'never above 0 dB. Clipping is a normal result with warnings. Calculated, not measured.' + PLAN_NOTE,
         obj(GAIN_ANALYSIS), sync_gain_ops.gain_analyze),
    Tool('dac_channel_matrix', READ, 'Give every speaker driver its own DAC channel, with a CamillaDSP mixer preview. Cuts '
         'only: a mono subwoofer sum is lowered by 6.02 dB per input. Tweeter channels are marked as needing a high-pass of '
         f'at least {gain_staging.TWEETER_HPF_HZ[0]:g} Hz, which the preview does not contain.' + PLAN_NOTE,
         obj({'topology': {'type': 'string', 'enum': list(gain_staging.TOPOLOGIES), 'description': 'Default stereo.'},
              'dac_channels': {'type': 'integer', 'minimum': gain_staging.DAC_CHANNELS[0],
                               'maximum': gain_staging.DAC_CHANNELS[1],
                               'description': 'Output channels of the DAC, {} to {}. Default 2.'.format(
                                   *gain_staging.DAC_CHANNELS)},
              'channel_map': {'type': 'object', 'description': 'DAC channel for every role, each used once, counted from '
                                                               'index_base. Default: the first channels in this order. '
                                                               + MATRIX_ROLES},
              'channel_trims_db': {'type': 'object', 'description': 'Trim by role, '
                                                                    + _range(gain_staging.CUT_DB, 'dB') + ' Default 0.'},
              'index_base': {'type': 'integer', 'enum': [0, 1], 'description': 'What channel_map counts from. The result '
                                                                               'counts from 0. Default 0.'},
              'multi_zone_count': {'type': 'integer', 'minimum': gain_staging.MIN_ZONES,
                                   'maximum': gain_staging.DAC_CHANNELS[1] // 2,
                                   'description': f'{gain_staging.MIN_ZONES} to {gain_staging.DAC_CHANNELS[1] // 2} stereo '
                                                  'zones, only for multi_zone. Default 2.'},
              'tweeter_hpf_hz': _within(gain_staging.TWEETER_HPF_HZ, 'Hz', ' States the tweeter high-pass you use; it is '
                                                                           'not added to the preview.')}),
         sync_gain_ops.channel_matrix),
    Tool('gain_staging_audit', READ, 'Check any gain staging analysis or DAC channel matrix, also a hand-made one: boosts, '
         'limiter ceiling, amplifier clipping, channels used twice, mono sums, tweeters without a high-pass, and that nothing '
         'is marked as applied. An unsafe plan is a normal result with safe false and the violations in audit.' + PLAN_NOTE,
         obj({'plan': {'type': 'object', 'description': 'analysis from gain_staging_analyze, matrix from dac_channel_matrix, '
                                                        'or an object with both as analysis and matrix.'}}, ['plan']),
         sync_gain_ops.gain_audit),
    Tool('mic_calibration_audit', READ, 'Whether a microphone calibration is complete and plausible: Sens Factor, '
         'orientation, number of points, 20 Hz to 20 kHz coverage, rising frequencies, offsets and steps. Give either '
         'calibration_text or points. A failing calibration is a normal result with safe false.' + QA_NOTE,
         obj({'calibration_text': QA_CAL_TEXT,
              'points': {'type': 'array', 'items': {'anyOf': [{'type': 'object'}, {'type': 'array', 'items': NUM}]},
                         'description': 'Calibration points in rising frequency: objects with freq_hz, offset_db and '
                                        'optional phase_deg, or lists of these numbers in this order.'},
              'expected_orientation': QA_ORIENTATION,
              'source_name': _short(measurement_qa.MAX_LABEL_LENGTH, 'Label repeated in the result, printable text. Never '
                                                                     'opened as a file.')}),
         measurement_qa_ops.calibration_audit),
    Tool('sweep_quality_audit', READ, 'Whether one measured sweep is clean enough: playback level, input clipping or too '
         'little level, signal-to-noise ratio, timing and distortion. Give either sweep or the single values. A sweep played '
         f'above {measurement_qa.MAX_PLAYBACK_LEVEL_DBFS:g} dBFS is a normal result with safe false and safety_violation '
         'true. Measures nothing itself.' + QA_NOTE,
         obj({'sweep': {'type': 'object', 'description': 'All values as one object, with the names of the other arguments. '
                                                         'Not together with them.'}, **QA_SWEEP}),
         measurement_qa_ops.sweep_audit),
    Tool('measurement_session_audit', READ, 'Whether repeated sweeps of one setup are clean and agree well enough for PEQ '
         '(ready_for_peq): every sweep by itself, the standard deviation per band, outliers, and optionally the microphone '
         'calibration. Outliers and failures are normal results with safe false.' + QA_NOTE,
         obj({'sweeps': {'type': 'array', 'items': {'type': 'object'},
                         'description': '{} to {} sweeps. Each: '.format(*measurement_qa.SWEEP_COUNT)
                                        + 'playback_level_dbfs and peak_input_dbfs (required), optional '
                                        + ', '.join(name for name in list(QA_SWEEP)[2:] if name != 'bands')
                                        + ' and bands: levels ' + QA_BANDS},
              'calibration_report': {'type': 'object', 'description': 'Result of mic_calibration_audit, or the report in it. '
                                                                      'Not together with calibration_text.'},
              'calibration_text': QA_CAL_TEXT,
              'expected_orientation': {**QA_ORIENTATION, 'description': QA_ORIENTATION['description'] + ' Only with '
                                                                                                        'calibration_text.'},
              'max_std_db': {**NUM, 'description': 'Fixed limit of the standard deviation: only '
                                                   f'{measurement_qa.SPREAD_DB[1]:g} dB is accepted.'},
              'outlier_db': {**NUM, 'description': 'Fixed limit of the distance from the median: only '
                                                   f'{measurement_qa.SPREAD_DB[1]:g} dB is accepted.'}}, ['sweeps']),
         measurement_qa_ops.session_audit),
    Tool('placement_evaluate', READ, 'How good one placement of two speakers and the listening seat is: stereo triangle and '
         'toe-in, boundary nulls (SBIR) and whether they fall together, room modes at the seat, a score from 0 to 100 and '
         'what to move where. A poor placement is a normal result with warnings.' + PLAN_NOTE,
         obj({'room': PLACEMENT_ROOM,
              'speakers': {'type': 'object', 'description': f'left and right, each with {PLACEMENT_AXES}. Optional: '
                                                            'toe_in_deg, speaker_depth_m, and subwoofer (one position) or '
                                                            f'subwoofers (a list of at most {placement_advisor.MAX_SUBS}).'},
              'listener': {'type': 'object', 'description': 'Position of the ears: x_m, y_m and z_m as for the speakers.'},
              'rt60_s': PLACEMENT_RT60, 'preferred_angle_deg': PLACEMENT_ANGLE}, ['room', 'speakers', 'listener']),
         placement_ops.evaluate),
    Tool('placement_optimize', READ, 'The best symmetric placements of two speakers and the listening seat in a room, best '
         'first, each with coordinates, the full evaluation and setup notes. The same arguments always give the same '
         'result.' + PLAN_NOTE,
         obj({'room': PLACEMENT_ROOM,
              'min_wall_clearance_m': _within(placement_advisor.WALL_CLEARANCE_M, 'm', ' Of the speakers and the seat, default '
                                              f'{placement_advisor.DEFAULT_WALL_CLEARANCE_M:g}.'),
              'max_front_wall_m': _within(placement_advisor.FRONT_WALL_M, 'm', ' Largest distance of the speakers from the '
                                          f'front wall, default {placement_advisor.DEFAULT_MAX_FRONT_WALL_M:g}.'),
              'ear_height_m': _within(placement_advisor.MOUNT_HEIGHT_M, 'm', ' Below the ceiling by as much as the minimum, '
                                      f'default {placement_advisor.DEFAULT_EAR_HEIGHT_M:g}.'),
              'speaker_height_m': _within(placement_advisor.MOUNT_HEIGHT_M, 'm', ' Of the acoustic centre, default '
                                          f'{placement_advisor.DEFAULT_SPEAKER_HEIGHT_M:g}.'),
              'preferred_angle_deg': PLACEMENT_ANGLE, 'rt60_s': PLACEMENT_RT60,
              'max_candidates': {'type': 'integer', 'minimum': placement_advisor.MAX_CANDIDATES[0],
                                 'maximum': placement_advisor.MAX_CANDIDATES[1],
                                 'description': 'Largest number of placements to compare, default '
                                                f'{placement_advisor.DEFAULT_MAX_CANDIDATES}.'},
              'top_n': {'type': 'integer', 'minimum': placement_advisor.TOP_N[0], 'maximum': placement_advisor.TOP_N[1],
                        'description': f'Placements to return, default {placement_advisor.DEFAULT_TOP_N}.'}}, ['room']),
         placement_ops.optimize),
    Tool('placement_audit', READ, 'Check any placement plan, also a hand-made one: finite coordinates inside the room, '
         'clearances, overlapping positions, speaker separation, no boosts, no fields that play or apply something, and that '
         'nothing is marked as applied. An unsafe plan is a normal result with safe false and the violations in '
         'audit.' + PLAN_NOTE,
         obj({'plan': {'type': 'object', 'description': 'Result of placement_evaluate or placement_optimize, the evaluation or '
                                                        'optimization in it, or an object with room, speakers, listener and '
                                                        'applied: false.'}}, ['plan']),
         placement_ops.audit),
    Tool('limiter_design', READ, 'Protection limiter and high-pass filters for one speaker driver, from the ratings of the '
         'driver, the amplifier and the DAC: ceiling in dBFS, timing, thermal, peak and amplifier limits, a CamillaDSP '
         'preview, warnings and the safety audit. A ported box always gets a subsonic high-pass, a tweeter one of at least '
         f'{limiter_advisor.TWEETER_FLOOR_HZ:g} Hz, and nothing is ever boosted.' + PLAN_NOTE,
         obj({**LIMITER_DESIGN,
              'list_presets': {'type': 'boolean', 'description': 'Return the driver presets with their values. Without other '
                                                                 'arguments, nothing is designed.'}}),
         limiter_ops.design),
    Tool('limiter_simulate', READ, 'What a steady sine of one level does to a driver behind its limiter: gain reduction, '
         'heat, peaks, amplifier clipping and excursion risk per frequency. Give either plan or the driver arguments, and '
         'either digital_drive_dbfs or target_spl_db. An overloaded driver is a normal result with safe false.' + PLAN_NOTE,
         obj({'plan': {'type': 'object', 'description': 'Result of limiter_design, the plan in it, or a hand-made plan with '
                                                        'the same fields. Not together with driver arguments.'},
              **LIMITER_DESIGN, 'digital_drive_dbfs': LIMITER_DRIVE,
              'target_spl_db': _within(limiter_advisor.TARGET_SPL_DB, 'dB SPL', ' Level wanted at distance_m, instead of '
                                       'digital_drive_dbfs. Needs distance_m and the sensitivity.'),
              'distance_m': _within(limiter_advisor.DISTANCE_M, 'm', ' Speaker to the listener. Default 1 with '
                                                                     'digital_drive_dbfs.'),
              'test_frequencies_hz': {'type': 'array', 'items': NUM, 'description': (
                  f'1 to {limiter_advisor.MAX_FREQUENCIES} frequencies to check, each '
                  f'{_range(limiter_advisor.FREQUENCY_HZ, "Hz")[:-1]}. Default: '
                  f'{len(limiter_advisor.DEFAULT_FREQUENCIES_HZ)} from 20 to 8000 Hz.')}}),
         limiter_ops.simulate),
    Tool('limiter_audit', READ, 'Check any limiter plan, also a hand-made one: limiter on and its ceiling below what the '
         'driver takes, subsonic and tweeter high-pass filters, no boosts, only finite numbers, and that nothing is marked '
         'as applied. An unsafe plan is a normal result with safe false and the violations in audit.' + PLAN_NOTE,
         obj({'plan': {'type': 'object', 'description': 'Result of limiter_design, the plan in it, or a hand-made plan.'},
              'digital_drive_dbfs': LIMITER_DRIVE}, ['plan']),
         limiter_ops.audit),
    Tool('amp_match_evaluate', READ, 'Whether one amplifier channel suits its speakers and their cable: impedance of the '
         'wired load against the minimum of the amplifier, power for each speaker, level at the listener, headroom and cable '
         'loss, with warnings and recommendations. An overload or a near short circuit is a normal result with safe false and '
         'the verdict fail.' + PLAN_NOTE,
         obj({'amplifier': AMP_AMPLIFIER, 'speakers': AMP_SPEAKERS,
              'wiring': {'type': 'string', 'enum': list(amp_matching.WIRING_MODES),
                         'description': 'Default parallel. series_parallel: strings of speakers in series, the strings in '
                                        'parallel.'},
              'speakers_per_string': {'type': 'integer', 'description': (
                  f'Only for series_parallel: 2 to {amp_matching.MAX_SPEAKERS // 2} speakers in series in each string, '
                  f'default {amp_matching.DEFAULT_SPEAKERS_PER_STRING}. At least two full strings.')},
              'cable': AMP_CABLE,
              'distance_m': _amp_number(amp_matching.DISTANCE_M, 'm', ' Speakers to the listener. Default '
                                        f'{amp_matching.DEFAULT_DISTANCE_M:g}.'),
              'target_spl_db': _amp_number(amp_matching.TARGET_SPL_DB, 'dB SPL', ' Average level wanted at the listener. '
                                           'Without it, the headroom is not checked.'),
              'crest_factor_db': _amp_number(amp_matching.CREST_FACTOR_DB, 'dB', ' Peaks above the average level. Default '
                                             f'{amp_matching.DEFAULT_CREST_FACTOR_DB:g}.'),
              'room_gain_db': _amp_number(amp_matching.ROOM_GAIN_DB, 'dB', ' Level that the room adds at the listener. '
                                                                           'Default 0.')},
             ['amplifier', 'speakers']),
         amp_matching_ops.evaluate),
    Tool('amp_match_cable_loss', READ, 'What one speaker cable takes away: resistance, level and power loss, effective damping '
         'factor, change of the frequency response, the thinnest gauge that is good enough and the longest run of this one. A '
         'cable that is far too thin is a normal result with safe false and the verdict fail.' + PLAN_NOTE,
         obj({'awg': {'type': 'integer', 'description': '{} to {}, whole numbers. A smaller number is a thicker '
                                                        'cable.'.format(*amp_matching.AWG)},
              'length': {**NUM, 'description': 'One way, in length_unit: above 0 and at most '
                                               f'{amp_matching.MAX_LENGTH_M:g} m or {amp_matching.MAX_LENGTH:g} ft.'},
              'length_unit': {'type': 'string', 'enum': list(amp_matching.LENGTH_UNITS), 'description': 'Default m.'},
              'conductor_material': {'type': 'string', 'enum': list(amp_matching.CONDUCTOR_MATERIALS),
                                     'description': 'Default copper. cca is copper-clad aluminium.'},
              'load_impedance_ohm': _amp_number(amp_matching.IMPEDANCE_OHM, 'ohm', ' Nominal, of the whole load. Default 8.'),
              'load_min_impedance_ohm': _amp_number(amp_matching.IMPEDANCE_OHM, 'ohm', ' Default '
                                                    f'{amp_matching.MIN_IMPEDANCE_RATIO:g} times load_impedance_ohm.'),
              'load_max_impedance_ohm': _amp_number(amp_matching.IMPEDANCE_OHM, 'ohm', ' Default '
                                                    f'{amp_matching.MAX_IMPEDANCE_RATIO:g} times load_impedance_ohm.'),
              'amp_damping_factor': _amp_number(amp_matching.DAMPING_FACTOR, 'at damping_reference_ohm', ' Default '
                                                f'{amp_matching.DEFAULT_DAMPING_FACTOR:g}.'),
              'damping_reference_ohm': _amp_number(amp_matching.IMPEDANCE_OHM, 'ohm', ' Only with amp_damping_factor. Default '
                                                   f'{amp_matching.DEFAULT_DAMPING_REFERENCE_OHM:g}.'),
              'amp_output_impedance_ohm': _amp_number(amp_matching.OUTPUT_IMPEDANCE_OHM, 'ohm', ' Instead of '
                                                                                                'amp_damping_factor.'),
              'target_loss_db': _amp_number(amp_matching.TARGET_LOSS_DB, 'dB', ' Largest loss that is good enough. Default '
                                            f'{amp_matching.DEFAULT_TARGET_LOSS_DB:g}.'),
              'target_resistance_pct': _amp_number(amp_matching.RESISTANCE_PCT, '% of the load', ' Largest cable resistance '
                                                   'that is good enough. Default '
                                                   f'{amp_matching.DEFAULT_TARGET_RESISTANCE_PCT:g}.')},
             ['awg', 'length']),
         amp_matching_ops.cable_loss),
    Tool('amp_match_audit', READ, 'Check any plan for an amplifier, its speakers and their cable, also a hand-made one. '
         'Everything is worked out again: a load below the minimum of the amplifier, too much power, a changed result, a plan '
         'marked as applied and one that cannot be read all fail. An unsafe plan is a normal result with safe false and the '
         'violations in audit.' + PLAN_NOTE,
         obj({'plan': {'type': 'object', 'description': 'The evaluation in the result of amp_match_evaluate, or an object with '
                                                        'the arguments of that tool.'}}, ['plan']),
         amp_matching_ops.audit),
    Tool('enclosure_design', READ, 'Design one sealed or ported speaker cabinet for a driver: volume, tuning, port length, '
         'inside dimensions, response, cone excursion, port air velocity, power limits and the subsonic high-pass filter that '
         'a ported cabinet needs. An unsafe cabinet is a normal result with safe false and the verdict fail.' + PLAN_NOTE,
         obj(ENCLOSURE_DESIGN), enclosure_ops.design),
    Tool('enclosure_compare', READ, 'Compare speaker cabinets side by side: bass extension, volume, maximum level, port air '
         'velocity, subsonic filter and verdict, ranked for a goal. An unsafe candidate is ranked last and is never the best '
         'one.' + PLAN_NOTE,
         obj({'candidates': {'type': 'array', 'items': {'type': 'object'}, 'description': (
                  f'{enclosure_advisor.CANDIDATES[0]} to {enclosure_advisor.CANDIDATES[1]} objects, each with the arguments of '
                  'enclosure_design and, optionally, a unique name.')},
              'goal': {'type': 'string', 'enum': list(enclosure_advisor.GOALS), 'description': 'Default balanced.'}},
             ['candidates']),
         enclosure_ops.compare),
    Tool('enclosure_audit', READ, 'Check any plan for a speaker cabinet, also a hand-made one. Everything is worked out again: '
         'a ported cabinet without a subsonic filter, too much excursion, heat or port air velocity, a port that cannot be '
         'built, a changed result, a missing value and a plan marked as applied all fail. An unsafe plan is a normal result '
         'with safe false and the violations in audit.' + PLAN_NOTE,
         obj({'plan': {'type': 'object', 'description': (
             'Result of enclosure_design, the design or the inputs in it, or an object with arguments of that tool. Nothing is '
             'filled in: preset or driver, alignment, vb_liters and input_power_watts are required, and for a ported cabinet '
             'also fb_hz, port and subsonic_hpf_hz.')}}, ['plan']),
         enclosure_ops.audit),
    Tool('treatment_porous', READ, 'Sound absorption of one porous panel with an optional air gap in front of a hard wall, per '
         'frequency: for sound that arrives straight (Miki model) and from everywhere (Paris formula), with the NRC and the '
         'frequency from which it works best. An estimate, not a laboratory value.' + PLAN_NOTE,
         obj(TREATMENT_POROUS, ['thickness_mm']), treatment_ops.porous),
    Tool('treatment_plan', READ, 'Reverberation (RT60, Sabine and Eyring) of a room before and after adding porous panels and '
         'membrane or Helmholtz bass traps, per octave band, with checks of coverage, fire safety, clearance, over-damping, bass '
         'balance, the target RT60 and a room mode. An unsafe treatment is a normal result with safe false and the verdict '
         'fail. Clearance that is not stated is skipped, not passed.' + PLAN_NOTE,
         obj(TREATMENT_PLAN, ['room_dimensions_m']), treatment_ops.plan),
    Tool('treatment_audit', READ, 'Check any plan for room treatment, also a hand-made one. Everything is worked out again: a '
         'blocked exit, vent or electrical panel, unrated material near a heat source, treatment that does not fit, a changed '
         'result, a plan marked as applied and one that cannot be read all fail. An unsafe plan is a normal result with safe '
         'false and the violations in audit.' + PLAN_NOTE,
         obj({'plan': {'type': 'object', 'description': (
             'The plan in the result of treatment_plan, the inputs in it, or an object with the arguments of that tool. It needs '
             'room_dimensions_m, and panels or bass_traps.')}}, ['plan']),
         treatment_ops.audit),
    Tool('power_circuit_budget', READ, 'What shares one AC branch circuit in a garage: continuous and peak load against the '
         'breaker and the 80 % rule of the NEC, starting current of motors and amplifiers, voltage drop, GFCI nuisance trips, '
         'and the order for switching everything on and off without a thump in the speakers. An overloaded circuit is a normal '
         'result with safe false and the verdict fail. An estimate, not an inspection.' + PLAN_NOTE,
         obj(POWER_BUDGET, ['loads']), power_ops.budget),
    Tool('ground_loop_diagnose', READ, 'Likely causes of hum, buzz, digital whine or a switch-on thump, ranked, with safe '
         'remedies in order of priority. Also screens proposed fixes: one that lifts the safety earth (cheater plug, cut ground '
         'pin) or bypasses a GFCI gives safe false, the verdict fail and a critical violation; never carry it out. not_flagged '
         'does not prove that a fix is safe.' + PLAN_NOTE,
         obj(GROUND_LOOP, ['interconnect']), power_ops.diagnose),
    Tool('power_plan_audit', READ, 'Check a result of power_circuit_budget or ground_loop_diagnose. Everything is worked out '
         'again from its inputs: a changed or missing result, a wrong verdict, a plan marked as applied, and any text that '
         'suggests lifting the safety earth or bypassing a GFCI all fail. An unsafe plan is a normal result with safe false and '
         'the violations in audit.' + PLAN_NOTE,
         obj({'plan': {'type': 'object', 'description': (
             'Whole result of one of the two tools, or the budget or diagnosis in it, with its inputs and all results. '
             'Optional: claimed_status (pass, warn or fail).')}}, ['plan']),
         power_ops.audit),
    Tool('abx_test_plan', READ, 'Plan a blind listening test: number of trials and statistical power, balanced hidden '
         'schedule, worksheet for the listener, loudness matching by cuts only, and the sound exposure of the session. '
         'schedule, seed and inputs reveal the answers: show the listener only the worksheet. A session that is too loud or '
         'too long is a normal result with safe false and the violations in plan.' + PLAN_NOTE,
         obj(ABX_PLAN), field_advisor_ops.abx_plan),
    Tool('abx_test_score', READ, 'What the answers of a finished blind listening test show: exact p-value, confidence interval '
         'and the verdict statistically_significant, inconclusive or underpowered. safe true does not mean that a difference '
         'was heard: read the verdict. It cannot tell whether the levels were matched.' + PLAN_NOTE,
         obj(ABX_SCORE, ['trials']), field_advisor_ops.abx_score),
    Tool('abx_test_audit', READ, 'Check a result of abx_test_plan, abx_test_score or abx_level_match. Everything is worked out '
         'again from its inputs: a changed or missing value, a false claim of significance, a boost, an unsafe exposure and a result marked '
         'as applied all fail. An unsafe plan is a normal result with safe false and the violations in audit.' + PLAN_NOTE,
         obj({'plan': {'type': 'object', 'description': (
             'Whole result of one of the three tools, or the plan, evaluation or level_match in it, unchanged and with its '
             'inputs.')}},
             ['plan']),
         field_advisor_ops.abx_audit),
    Tool('environment_drift_analyze', READ, 'How temperature and humidity move the speed of sound, room modes, port tuning and '
         'treble absorption. Give either ambient_temp_c and relative_humidity_pct, for now against the baseline of the tuning, '
         'or two climates (winter and summer, or baseline and current), which also says whether seasonal profiles are worth it '
         'and whether the equipment is safe in each. explanation says which was done.' + PLAN_NOTE,
         obj(ENVIRONMENT_DRIFT), field_advisor_ops.environment_drift),
    Tool('environment_endurance_assess', READ, 'Whether the climate and dust of a garage are safe for amplifiers and speakers: '
         'condensation, cold surrounds with warm-up time, heat derating, dust and humidity, with the cut to hold the level '
         'back. If the equipment must stay off, that is a normal result with safe and power_on_allowed false.' + PLAN_NOTE,
         obj(ENDURANCE, ['ambient_temp_c', 'relative_humidity_pct']), field_advisor_ops.environment_endurance),
    Tool('environment_plan_audit', READ, 'Check a result of environment_drift_analyze or environment_endurance_assess. '
         'Everything is worked out again from its inputs: a changed or missing value, a hidden risk, a boost and a result '
         'marked as applied all fail. safe is true only if the result is genuine and the climate in it has no failed check; '
         'audit.ok alone only says that it is genuine.' + PLAN_NOTE,
         obj({'plan': {'type': 'object', 'description': (
             'Whole result of one of the two tools, or the drift or environment in it, unchanged and with its inputs.')}},
             ['plan']),
         field_advisor_ops.environment_audit),
    Tool('noise_floor_assess', READ, 'Background noise of the shop: NC rating, rumble, which bands of the music it masks, the '
         'range left below the safe ceiling, and the daily noise dose (NIOSH) of listening over it. Never advises playing '
         'louder. Loud tools or too high a dose are a normal result with safe false and the violations in noise. An estimate, '
         'not a workplace noise assessment.' + PLAN_NOTE,
         obj(NOISE_FLOOR), field_advisor_ops.noise_floor),
    Tool('noise_exposure_plan', READ, 'Noise dose (NIOSH) of a day made of several segments of tools and music, with and '
         'without hearing protection, and how long music may still play. Too high a dose or unprotected tool noise is a normal '
         'result with safe false and the violations in exposure. An estimate, not medical advice.' + PLAN_NOTE,
         obj(NOISE_EXPOSURE, ['segments']), field_advisor_ops.noise_exposure),
    Tool('noise_plan_audit', READ, 'Check a result of noise_floor_assess or noise_exposure_plan. Everything is worked out again '
         'from its inputs: a changed or missing value, a hidden risk, a boost and a result marked as applied all fail. safe is '
         'true only if the result is genuine and the noise in it has no failed check; audit.ok alone only says that it is '
         'genuine.' + PLAN_NOTE,
         obj({'plan': {'type': 'object', 'description': (
             'Whole result of one of the two tools, or the noise or exposure in it, unchanged and with its inputs.')}},
             ['plan']),
         field_advisor_ops.noise_audit),
    Tool('coverage_evaluate', READ, 'Where aimed speakers can be heard clearly in a garage: per work zone the level, treble lost '
         'off the axis, direct to reverberant sound, speech clarity and comb filtering between speakers, with how to turn, tilt, '
         'move or delay each speaker. A layout that is mounted dangerously or fails a primary zone is a normal result with safe '
         'false and the violations in coverage.' + PLAN_NOTE,
         obj(COVERAGE, ['room', 'speakers', 'zones']), spatial_advisor_ops.coverage_evaluate),
    Tool('coverage_map', READ, 'Level, treble and direct sound of aimed speakers on a grid over the whole floor, with the dead '
         'and the hot spots. Those are warnings, never a reason to boost; safe false means a dangerously mounted speaker, with '
         'the violations in map. coverage_plan_audit does not take a map.' + PLAN_NOTE,
         obj(COVERAGE_MAP, ['room', 'speakers']), spatial_advisor_ops.coverage_map),
    Tool('coverage_plan_audit', READ, 'Check a speaker coverage plan or a result of coverage_evaluate. The layout is worked out '
         'again: a claim that differs, an EQ boost, a dangerous mounting, a failed primary zone and a plan marked as applied all '
         'fail. An unsafe plan is a normal result with safe false and the violations in audit.' + PLAN_NOTE,
         obj({'plan': {'type': 'object', 'description': (
             'Whole result of coverage_evaluate or the coverage in it, unchanged; or room, speakers and zones as there, with '
             'optional adjustments (as suggested there; made first), eq (list of freq_hz, gain_db, optional q and speaker) and '
             'claimed (parts of a coverage result).')}}, ['plan']),
         spatial_advisor_ops.coverage_audit),
    Tool('imaging_mirror_points', READ, 'First reflection of a stereo pair at every surface: mirror point for a panel, delay, '
         'level, comb filter null and Haas zone, with what to treat first. Strong reflections within 5 ms are a normal result '
         'with safe false, as in most bare garages. Never boost a null: move or treat something.' + PLAN_NOTE,
         obj(IMAGING_REFLECTIONS, ['room', 'speakers', 'listener']), spatial_advisor_ops.imaging_mirror_points),
    Tool('imaging_comb_filter', READ, 'How alike the left and right channel are at the seat: arrival and level difference, side '
         'wall reflections, stereo angle and shift of the phantom centre, with how far to move the seat, or instead a delay and '
         'a cut. Clearly different channels are a normal result with safe false. For the comb filter nulls of single '
         'reflections use imaging_mirror_points.' + PLAN_NOTE,
         obj(IMAGING, ['room', 'speakers', 'listener']), spatial_advisor_ops.imaging_comb_filter),
    Tool('imaging_plan_audit', READ, 'Check a result of imaging_mirror_points or imaging_comb_filter. Everything is worked out '
         'again from its inputs: a changed or missing value, a boost, a negative delay and a result marked as applied all fail. '
         'safe only says that the result is genuine, not that the room sounds good: read its verdict.' + PLAN_NOTE,
         obj({'plan': {'type': 'object', 'description': (
             'Whole result of one of the two tools, or the reflections or symmetry in it, unchanged and with its inputs.')}},
             ['plan']),
         spatial_advisor_ops.imaging_audit),
    Tool('phase_crossover_align', READ, 'How two channels (left and right, sub and main, or woofer and tweeter) add up around the '
         'crossover: null depth, ripple, phase difference, and the best polarity and added delay. A cancellation or a tweeter '
         'without a high-pass is a normal result with safe false; safe is about the values given, not about '
         'summation.recommended. Never fill a cancellation with a boost.' + PLAN_NOTE,
         obj(PHASE_ALIGN, ['pair']), spatial_advisor_ops.phase_crossover_align),
    Tool('phase_group_delay', READ, 'Group delay of crossovers, speaker boxes and all-passes against audibility, and whether '
         'measured dips are cancellations that no EQ can repair. Needs sections, measured or both. Audible group delay or a '
         'cancellation is a normal result with safe false. No dip is ever a reason to boost.' + PLAN_NOTE,
         obj(PHASE_DELAY), spatial_advisor_ops.phase_group_delay),
    Tool('phase_plan_audit', READ, 'Check a result of phase_crossover_align or phase_group_delay, or a plan with both. Everything '
         'is worked out again from its inputs: a changed value, a boost, a negative delay, a tweeter without a high-pass, a '
         'cancellation that is left after the recommended change and a result marked as applied all fail, with safe false and '
         'the violations in audit. Audible group delay does not fail it.' + PLAN_NOTE,
         obj({'plan': {'type': 'object', 'description': (
             'Whole result of one of the two tools, or the summation or group_delay in it, unchanged; or an object with '
             'summation, group_delay or both (each the inner object, or only its inputs) and optional eq (list of freq_hz, '
             'gain_db of 0 or less, and q).')}}, ['plan']),
         spatial_advisor_ops.phase_audit),
    Tool('bom_check_compatibility', READ, 'Whether a DAC, amplifiers, speakers and cables fit together: channels, load '
         'impedance, power, line level, cable loss, tweeter protection and reachable level. Parts that do not fit are a normal '
         'result with safe false and the violations in compatibility. safe is also false while a needed tweeter protection '
         'capacitor is missing or wrong, or the circuit is stated to have no ground-fault protection, although '
         'compatibility.compatible can be true.' + PLAN_NOTE,
         obj(BOM_CHAIN, ['topology', 'dac', 'amps', 'speakers']), bom_linter_ops.bom_compatibility),
    Tool('bom_budget_plan', READ, 'What a hardware shopping list costs against a budget, what is missing from it, which '
         'categories are out of proportion and which optional items to drop first. A list that is incomplete, too dear even '
         'without its optional items, or without needed tweeter protection is a normal result with safe false: read violations '
         'and warnings in budget. It looks up no prices and buys nothing.' + PLAN_NOTE,
         obj(BOM_BUDGET, ['items', 'budget_usd', 'topology']), bom_linter_ops.bom_budget),
    Tool('bom_audit', READ, 'Check a result of bom_check_compatibility or bom_budget_plan. Everything is worked out again from '
         'its inputs: a changed or missing value, a hidden risk and a result marked as applied all fail. audit.ok only says '
         'that the result is genuine; safe also needs the plan in it to be safe.' + PLAN_NOTE,
         obj({'plan': {'type': 'object', 'description': (
             'Whole result of one of the two tools, or the compatibility or budget in it, unchanged; or an object with kind '
             f"({' or '.join(bom_advisor.KINDS)}), inputs (the arguments) and result (the inner object).")}}, ['plan']),
         bom_linter_ops.bom_audit),
    Tool('dsp_lint_check', READ, 'Check a CamillaDSP configuration given as an argument, not the active one: stable filters, '
         'no boost at any frequency, a limiter on every output, and high-pass filters for tweeters and ported subwoofers. '
         'Tweeters and subwoofers are only checked if you say which outputs feed them; see the skipped checks. A dangerous or '
         'unreadable configuration is a normal result with safe false and the violations in lint.' + PLAN_NOTE,
         obj({'config': DSP_CONFIG, **DSP_LINT_OPTIONS}, ['config']), bom_linter_ops.dsp_lint),
    Tool('dsp_lint_chain_response', READ, 'Magnitude and phase of every output of a CamillaDSP configuration given as an '
         'argument, with its peak, minimum and octave bands; calculated, not measured. safe only says that everything could be '
         'evaluated and no output is above 0 dB: limiters and driver protection are not looked at, use dsp_lint_check for '
         'these. A configuration that is not valid is refused.' + PLAN_NOTE,
         obj({'config': DSP_CONFIG, 'sample_rate_hz': DSP_SAMPLE_RATE,
              'frequencies_hz': {'type': 'array', 'items': NUM, 'description': (
                  f'1 to {dsp_linter.MAX_FREQUENCIES} frequencies, each from {dsp_linter.FREQUENCY_HZ[0]:g} Hz to half the '
                  'sample rate. Default: third octaves.')}}, ['config']), bom_linter_ops.dsp_response),
    Tool('dsp_lint_diff', READ, 'What changes between two CamillaDSP configurations given as arguments: level and limiter per '
         'output, filters, and new and resolved violations. safe is about the new configuration, checked as in dsp_lint_check; '
         'diff.safer_or_equal says whether it is also no louder and no worse than the old one.' + PLAN_NOTE,
         obj({'before_config': {**DSP_CONFIG, 'description': 'The old one. ' + DSP_CONFIG['description']},
              'after_config': {**DSP_CONFIG, 'description': 'The new one. ' + DSP_CONFIG['description']},
              **DSP_LINT_OPTIONS}, ['before_config', 'after_config']), bom_linter_ops.dsp_diff),
    Tool('abx_level_match', READ, 'The cuts that make 2 to 6 measured configurations equally loud before a listening test. The '
         'quietest is the target; no trim is ever a boost. Levels too far apart are a normal result with safe false and the '
         'violations in level_match. abx_test_audit checks the result; abx_test_plan does this matching itself if it gets the '
         'configs.' + PLAN_NOTE,
         obj(ABX_MATCH, ['configs']), field_advisor_ops.abx_level_match),
    Tool('maintenance_drift', READ, 'How far a checkup of today drifted from the baseline: level, distortion, noise floor, '
         'channel balance, phase at the crossover and USB dropouts, with likely causes and an inspection checklist. A system '
         'that needs an inspection is a normal result with safe false and the violations in drift. safe true can still have '
         'warnings. It measures nothing itself.' + PLAN_NOTE,
         obj(MAINTENANCE_DRIFT, ['baseline', 'current']), maintenance_cabling_ops.maintenance_drift),
    Tool('maintenance_schedule', READ, 'Which maintenance task is due now or soon, from the days since each was last done. Give '
         'at least one value; a task without a record counts as due now. safe is false while the GFCI test or the '
         'configuration backup is due; other due tasks are warnings in schedule. It stores no dates.' + PLAN_NOTE,
         obj(MAINTENANCE_SCHEDULE), maintenance_cabling_ops.maintenance_schedule),
    Tool('maintenance_audit', READ, 'Check a result of maintenance_drift or maintenance_schedule. Everything is worked out again '
         'from its inputs: a changed or missing value, a hidden risk and a result marked as applied all fail. audit.ok only '
         'says that the result is genuine; safe also needs the result in it to be safe.' + PLAN_NOTE,
         obj(_advisor_result('drift', 'schedule', 'acoustic_drift or maintenance_schedule'), ['plan']),
         maintenance_cabling_ops.maintenance_audit),
    Tool('cabling_speaker_run', READ, 'What a run of speaker cable costs in level, damping and heat, whether gauge, conductor '
         'and jacket suit it, and which copper gauge does. Needs one of length_m and length_ft. A cable that must not be used '
         'as it is, is a normal result with safe false and the violations in speaker_run. safe true can still have warnings: '
         'read flags. Never use a cable with the flag unrated_concealed_cable, whatever safe says.' + PLAN_NOTE,
         obj(CABLING_SPEAKER, ['awg', 'nominal_impedance_ohm']), maintenance_cabling_ops.cabling_speaker_run),
    Tool('cabling_interconnect_run', READ, 'The treble loss of a signal cable, and its hum risk from AC wiring alongside and from '
         'the length of the line, with cures for ground loops. Needs one of length_m and length_ft. A cable that '
         'must not be used as it is, is a normal result with safe false and the violations in interconnect_run. safe true can still have warnings.' + PLAN_NOTE,
         obj(CABLING_INTERCONNECT, ['topology', 'source_impedance_ohm', 'capacitance_pf_per_m', 'parallel_ac_exposure']),
         maintenance_cabling_ops.cabling_interconnect_run),
    Tool('cabling_audit', READ, 'Check a result of cabling_speaker_run or cabling_interconnect_run. Everything is worked out '
         'again from its inputs: a changed or missing value, a hidden risk and a result marked as applied all fail. audit.ok '
         'only says that the result is genuine; safe also needs the cable in it to be safe.' + PLAN_NOTE,
         obj(_advisor_result('speaker_run', 'interconnect_run', 'speaker_run or interconnect_run'), ['plan']),
         maintenance_cabling_ops.cabling_audit),
    Tool('profile_diff_compare', READ, 'What differs between two audio profiles given as arguments, not the active one, and '
         'whether the new one protects the speakers less: high-pass filters, limiter, EQ boosts, playback cap and delays. A '
         'lost protection is a normal result with safe false and the fixes in diff.blocking_regressions. safe true can still '
         'have warnings to review.' + PLAN_NOTE,
         obj(PROFILE_DIFF, ['before', 'after']), maintenance_cabling_ops.profile_diff_compare),
    Tool('profile_diff_migration_plan', READ, 'An ordered checklist for a person to go from one audio profile to another, with a '
         'snapshot first and protection before anything else. If a protection would be lost, the migration is blocked: a '
         'normal result with safe false, no steps and the fixes in migration.blocking_regressions.' + PLAN_NOTE,
         obj(PROFILE_DIFF, ['before', 'after']), maintenance_cabling_ops.profile_diff_migration_plan),
    Tool('profile_diff_audit', READ, 'Check a result of profile_diff_compare or profile_diff_migration_plan. Everything is '
         'worked out again from its inputs: a changed or missing value, a hidden risk, a result marked as applied and text '
         'that tells to weaken a protection all fail. audit.ok only says that the result is genuine; safe also needs the '
         'migration in it to be safe.' + PLAN_NOTE,
         obj(_advisor_result('diff', 'migration', 'profile_diff or migration_plan'), ['plan']),
         maintenance_cabling_ops.profile_diff_audit),
    Tool('rack_thermal_heat_load', READ, 'How much heat the devices of a rack give off, and whether the closed cabinet loses it '
         'without a fan. A cabinet that does not, or a room that is too hot, is a normal result with safe false and the '
         'violations in heat_load. safe true can still have warnings: without a cabinet, cooling_needed is unknown and nothing '
         'says that the rack stays cool. It reads no sensor.' + PLAN_NOTE,
         obj(RACK_HEAT_LOAD, ['devices']), thermal_xover_diffuser_ops.rack_thermal_heat_load),
    Tool('rack_thermal_ventilation', READ, 'How much air a cabinet needs, and how warm it gets with the vents, fans and dust '
         'filter that are planned. Needs one of total_heat_w and devices. Too little air or too much heat is a normal result '
         'with safe false and the violations in ventilation. safe true can still have warnings: if effective_cfm or internal_c '
         'is null, that value is unknown and not fine. It switches no fan.' + PLAN_NOTE,
         obj(RACK_VENTILATION), thermal_xover_diffuser_ops.rack_thermal_ventilation),
    Tool('rack_thermal_audit', READ, 'Check a result of rack_thermal_heat_load or rack_thermal_ventilation. Everything is worked out again '
         'from its inputs: a changed or missing value, a hidden risk and a result marked as applied all fail. audit.ok only '
         'says that the result is genuine; safe also needs the rack in it to be safe.' + PLAN_NOTE,
         obj(_advisor_result('heat_load', 'ventilation', 'rack_heat_load or cabinet_ventilation'), ['plan']),
         thermal_xover_diffuser_ops.rack_thermal_audit),
    Tool('passive_crossover_tweeter_cap', READ, 'The series capacitor that protects a tweeter behind an active DSP crossover: '
         'standard value, corner, voltage rating, and what it does to level and phase. A crossover below 800 Hz, a polarized '
         'capacitor or too low a voltage rating is a normal result with safe false and the violations in tweeter_cap. safe true '
         'can still have warnings, and says nothing about a cap_type or amp_rated_w that was not given. The capacitor never '
         'replaces the DSP high-pass.' + PLAN_NOTE,
         obj(TWEETER_CAP, ['dsp_crossover_hz']), thermal_xover_diffuser_ops.passive_crossover_tweeter_cap),
    Tool('passive_crossover_network', READ, 'The parts of a passive two-way crossover, with L-pad and Zobel network if asked for, '
         'and their ratings. A crossover below 800 Hz or a boost of the tweeter is a normal result with safe false, the '
         'violations in network and no parts. safe true can still have warnings. For the active crossover in the DSP use '
         'crossover_plan_generate.' + PLAN_NOTE,
         obj(PASSIVE_NETWORK, ['crossover_hz', 'topology', 'woofer_impedance_ohm', 'tweeter_impedance_ohm']),
         thermal_xover_diffuser_ops.passive_crossover_network),
    Tool('passive_crossover_audit', READ, 'Check a result of passive_crossover_tweeter_cap or passive_crossover_network. Everything is worked out again '
         'from its inputs: a changed or missing value, a hidden risk and a result marked as applied all fail. audit.ok only '
         'says that the result is genuine; safe also needs the circuit in it to be safe.' + PLAN_NOTE,
         obj(_advisor_result('tweeter_cap', 'network', 'tweeter_protection_cap or passive_network'), ['plan']),
         thermal_xover_diffuser_ops.passive_crossover_audit),
    Tool('diffuser_qrd_design', READ, 'A 1D quadratic residue diffuser: well depths, band, cut list, weight, listening distance and '
         'how it must be fastened. Wells too wide for any band, or a panel too heavy for a ceiling without bolts into the '
         'joists, is a normal result with safe false and the violations in qrd. safe true can still have warnings: with '
         'stud_mounting_required the panel is too heavy for drywall anchors.' + PLAN_NOTE,
         obj(DIFFUSER_QRD, ['order_n', 'design_frequency_hz', 'well_width_m']),
         thermal_xover_diffuser_ops.diffuser_qrd_design),
    Tool('diffuser_skyline_design', READ, 'A 2D skyline diffuser of square blocks on a board: block heights, band, cut list, '
         'weight, listening distance and how it must be fastened. Blocks too wide for the design frequency, or a panel too '
         'heavy for a ceiling without bolts into the joists, is a normal result with safe false and the violations in skyline. '
         'safe true can still have warnings: with stud_mounting_required the panel is too heavy for drywall anchors.' + PLAN_NOTE,
         obj(DIFFUSER_SKYLINE, ['order_n', 'design_frequency_hz', 'block_width_m']),
         thermal_xover_diffuser_ops.diffuser_skyline_design),
    Tool('diffuser_audit', READ, 'Check a result of diffuser_qrd_design or diffuser_skyline_design. Everything is worked out again '
         'from its inputs: a changed or missing value, a hidden risk and a result marked as applied all fail. audit.ok only '
         'says that the result is genuine; safe also needs the panel in it to be safe.' + PLAN_NOTE,
         obj(_advisor_result('qrd', 'skyline', 'qrd_diffuser or skyline_diffuser'), ['plan']),
         thermal_xover_diffuser_ops.diffuser_audit),
    # 14 Measurement history ----------------------------------------------------------
    Tool('acoustic_history_list', READ, 'Recorded measurement snapshots, newest first, with their metrics but without the '
         'frequency response. total counts the whole history, matching those that fit the filters.' + HISTORY_NOTE,
         obj({'tag': _short(acoustic_history.MAX_TAG_CHARS, 'Only snapshots with this tag.'),
              'source': _short(acoustic_history.MAX_FIELD_CHARS, 'Only snapshots with this source; case is ignored.'),
              'limit': {'type': 'integer', 'minimum': 1, 'maximum': acoustic_history.DEFAULT_MAX_SNAPSHOTS,
                        'description': f'Default {history_ops.DEFAULT_LIMIT}.'}}), history_ops.history_list),
    Tool('acoustic_history_get', READ, 'One measurement snapshot with every band of its frequency response, its metrics '
         'and its notes.' + HISTORY_NOTE,
         obj({'snapshot_id': {**HISTORY_ID, 'description': 'id from acoustic_history_list.'}}, ['snapshot_id']),
         history_ops.history_get),
    Tool('acoustic_history_record', WRITE, 'Record a measurement that was already made as a new snapshot. Applies at once; '
         'it does not measure. Addresses, host names, paths and secrets are refused in every text and in dsp_summary. A '
         'full history drops the snapshot recorded first, see dropped_snapshot_ids.' + HISTORY_NOTE,
         obj({'label': _short(acoustic_history.MAX_LABEL_CHARS),
              'bands': {'type': 'array', 'minItems': 1, 'items': obj({'freq_hz': NUM, 'db': NUM}, ['freq_hz', 'db']),
                        'description': f'The measured response, 1 to {acoustic_history.MAX_BANDS} bands. freq_hz above 0, '
                                       f'db within +/-{acoustic_history.MAX_ABS_DB:g}.'},
              'tags': {'type': 'array', 'maxItems': acoustic_history.MAX_TAGS,
                       'items': _short(acoustic_history.MAX_TAG_CHARS), 'description': 'Stored in lower case.'},
              'notes': {'type': 'string', 'maxLength': acoustic_history.MAX_NOTES_CHARS},
              'source': _short(acoustic_history.MAX_FIELD_CHARS, 'Where the numbers come from. Default manual.'),
              'topology': _short(acoustic_history.MAX_FIELD_CHARS, 'Speaker layout. Default 2.0.'),
              'active_scene': _short(acoustic_history.MAX_SCENE_CHARS, 'Listening scene during the measurement.'),
              'metrics': {**obj({name: NUM for name in acoustic_history.METRICS}),
                          'description': 'Known values. Missing ones are calculated from the bands, except '
                                         + ', '.join(acoustic_history.OPTIONAL_METRICS) + '.'},
              'dsp_summary': {'type': 'object', 'description': 'The DSP settings during the measurement, at most '
                                                               f'{acoustic_history.MAX_SUMMARY_BYTES} bytes of JSON.'},
              'recorded_at': _short(40, 'ISO 8601 time of the measurement, UTC without an offset. Default now.')},
             ['label', 'bands']), history_ops.history_record),
    Tool('acoustic_history_compare', READ, 'What changed from one snapshot to another: the level difference at each '
         'frequency, aligned on a logarithmic frequency scale, smoothness, balance, headroom and a verdict. Every delta is '
         'after minus before. Guidance is a cut or repositioning, never a boost.' + HISTORY_NOTE,
         obj({'before_id': {**HISTORY_ID, 'description': 'id of the earlier snapshot.'},
              'after_id': {**HISTORY_ID, 'description': 'id of the later snapshot.'}}, ['before_id', 'after_id']),
         history_ops.history_compare),
    Tool('acoustic_history_drift', READ, 'Whether the room or the system has moved away from a reference measurement, with '
         'severity, findings, affected bands and guidance. Guidance is a cut, repositioning or a check of the setup, never '
         'a boost.' + HISTORY_NOTE,
         obj({'snapshot_id': {**HISTORY_ID, 'description': 'Snapshot to check. Default: the newest.'},
              'reference_id': {**HISTORY_ID, 'description': 'Snapshot to check against. Default: the pinned reference, or '
                                                            'else the earliest.'},
              'thresholds': {**obj({name: {'type': 'number', 'exclusiveMinimum': 0, 'maximum': acoustic_history.MAX_ABS_DB,
                                           'description': f'Default {value:g}.'}
                                    for name, value in acoustic_history.DEFAULT_THRESHOLDS.items()}),
                             'description': 'Smallest changes that count, for this call only.'}}),
         history_ops.history_drift),
    # 15 Delegation -------------------------------------------------------------------
    Tool(ASK.name, DELEGATE, ASK.full_description, ASK.input_schema, agent_ask),
]
BY_NAME = {tool.name: tool for tool in TOOLS}
TOOL_NAMES = tuple(BY_NAME)
TOOL_COUNT = len(TOOLS)
assert len(BY_NAME) == TOOL_COUNT
# Tools of the canonical MCP server that do the same job under another name. Names and aliases that
# the capability registry knows itself are found without an entry here.
CANONICAL = {
    'get_status': 'system_status', 'ma_play_media': 'playback_play', 'ma_get_queue': 'playback_queue_get',
    'ma_set_volume': 'audio_volume_set', 'ma_set_mute': 'audio_mute_set', 'dsp_update_peq': 'dsp_eq_set',
    'room_apply_correction': 'room_correction_apply', 'room_propose_peq': 'room_correction_propose',
    'room_revert_correction': 'dsp_revert', 'tuning_status': 'dsp_status', 'measure_sweep': 'measurement_start',
    'measure_status': 'measurement_status', 'dsp_set_channel_delay': 'audio_speaker_align_set',
    'dsp_set_channel_gain': 'audio_speaker_align_set', 'dsp_set_crossover': 'audio_crossover_set',
    'dsp_preset_list': 'audio_preset_list', 'dsp_preset_apply': 'audio_preset_apply',
    'dsp_ab_compare': 'audio_ab_compare', 'dsp_identify_speaker': 'speaker_identify',
}
OPEN_WORLD = frozenset({'measure_calibration_fetch'})  # the only tool that talks to the internet


def enabled(config, tool):
    if tool.access in (READ, LOCAL, STOP):
        return True
    if tool.access == WRITE:
        return config.allow_write
    if tool.access == DELEGATE:
        return (config.allow_write and config.allow_playback and config.allow_measure
                and not config.require_approval)
    if tool.access == MEASURE:
        return config.allow_write and config.allow_measure
    return config.allow_write and config.allow_playback


def registry(config=None):
    """The live tool list as data; ``enabled`` only with a configuration."""
    out = []
    for tool in TOOLS:
        try:
            canonical = REGISTRY.get(CANONICAL.get(tool.name, tool.name)).name
        except CapabilityError:
            canonical = None
        item = {'name': tool.name, 'access': tool.access, 'canonical': canonical}
        out.append(item if config is None else {**item, 'enabled': enabled(config, tool)})
    return out


def gate_message(tool):
    if tool.access == DELEGATE:
        return ('disabled: the on-platform agent can use every tool, so it needs allow_write, allow_playback and '
                'allow_measure set to true and require_approval set to false in the ops server configuration')
    if tool.access == PLAYBACK:
        return 'disabled: needs allow_write=true and allow_playback=true in the ops server configuration'
    if tool.access == MEASURE:
        return 'disabled: needs allow_write=true and allow_measure=true in the ops server configuration'
    return 'disabled: needs allow_write=true in the ops server configuration'


def describe(config):
    """Tool descriptors for list_tools. Disabled tools stay listed but say so."""
    out = []
    for tool in TOOLS:
        on = enabled(config, tool)
        prefix = {READ: '[read-only] ', LOCAL: '[local state only] ', WRITE: '[WRITE] ', PLAYBACK: '[PLAYBACK] ',
                  MEASURE: '[MEASURE] ', STOP: '[STOP] ', DELEGATE: '[DELEGATE] '}
        description = prefix[tool.access] + tool.description
        if not on:
            description += f' ({gate_message(tool)}; calls are refused server-side)'
        out.append({'name': tool.name, 'description': description, 'inputSchema': tool.schema,
                    'access': tool.access, 'enabled': on,
                    # LOCAL tools write this server's state directory, so they are not read-only.
                    'annotations': {'readOnlyHint': tool.access == READ,
                                    'destructiveHint': tool.access in (WRITE, PLAYBACK, MEASURE, DELEGATE),
                                    'idempotentHint': tool.access == READ,
                                    'openWorldHint': tool.name in OPEN_WORLD}})
    return out


def call(ctx, name, arguments):
    """Validate, gate and run one tool. Returns a JSON-serializable result or raises OpsError."""
    tool = BY_NAME.get(name)
    if tool is None:
        raise OpsError('unknown_tool', f'unknown tool {name!r}')
    args = {} if arguments is None else arguments
    if not enabled(ctx.config, tool):
        LOG.info('refused disabled tool %s', name)
        raise OpsError('write_disabled', f'{name} is {gate_message(tool)}', tool=name, access=tool.access)
    if name in scenes.WORKER_ONLY:  # like the switches: a tool this mode does not have is refused before its arguments
        scenes.require_worker(ctx, name)
    validate(tool.schema, args)
    try:
        result = tool.handler(ctx, args)
    except OpsError as error:
        if error.code == 'busy':
            error.details.setdefault('hint', 'measure_abort')  # the way out of a stuck or unwanted measurement
        if tool.access in ACTING:
            LOG.info('write tool %s failed: %s', name, error.code)
        raise
    except Exception as error:  # never leak raw exception text to the agent
        LOG.exception('tool %s failed unexpectedly', name)
        raise OpsError('internal', f'{name} failed unexpectedly ({type(error).__name__}); see the server log') from None
    if tool.access in ACTING:
        LOG.info('write tool %s ok', name)
    return result
