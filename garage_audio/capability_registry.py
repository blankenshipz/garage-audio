"""The one list of everything an agent can do with Garage Audio (stdlib only).

Every tool is declared once, here. MCP descriptors, LLM function-calling schemas, the system
prompt summary and the dashboard operations are all generated from ``REGISTRY``, so they cannot
drift apart. ``control_bridge.ControlBridge`` executes the tools.

Policy: the agent can just make changes. No tool needs a host ``sudo`` approval record or a
confirmation step. What stays fixed are the speaker-safety limits in ``BOUNDS``, which are taken
from the modules that enforce them, plus the device worker's own limits behind them (cut-only
EQ, protection limiter, ``PLAY_CAP_SECONDS``). No tool can raise a limit or extend the play cap.
"""
import copy
import hashlib
import json
from dataclasses import dataclass, field

from .audio_config import (ALIGNMENT_LIMITS, BIAMP_CROSSOVER_LIMITS, CROSSOVER_LIMITS, CROSSOVER_TYPES, EQ_LIMITS,
                           FILTER_TYPES, LAYOUTS, SHELF_LIMITS, SPEC, SUB_FEEDS)
from .audio_container import MAX_PLAY
from .audio_measure import IDENTIFY_MAIN_HZ, IDENTIFY_MAX_DBFS, IDENTIFY_SUB_HZ
from .audio_tuning import MEASUREMENT_HARD_CAP_DBFS, MEASUREMENT_MIN_DBFS
from .ops_mcp.errors import OpsError
from .ops_mcp.schema import validate

PLAY_CAP_SECONDS = MAX_PLAY  # 4 hours, enforced by the device worker; readback only

_CROSSOVER = SPEC['properties']['crossover_hz']
# Hard limits (inclusive). A value outside them is refused, never clamped.
BOUNDS = {
    'volume': (0, 100),
    # The worker graph is cut-only, so the sub cannot be trimmed above 0 dB.
    'sub_trim_db': (max(-12, ALIGNMENT_LIMITS['trim_db'][0]), ALIGNMENT_LIMITS['trim_db'][1]),
    'speaker_trim_db': ALIGNMENT_LIMITS['trim_db'],
    'speaker_delay_ms': ALIGNMENT_LIMITS['delay_ms'],
    'crossover_hz': (_CROSSOVER['minimum'], _CROSSOVER['maximum']),
    'mains_highpass_hz': CROSSOVER_LIMITS['mains_highpass_hz'],
    'sub_lowpass_hz': CROSSOVER_LIMITS['sub_lowpass_hz'],
    'tweeter_highpass_hz': BIAMP_CROSSOVER_LIMITS['tweeter_highpass_hz'],
    'woofer_lowpass_hz': BIAMP_CROSSOVER_LIMITS['woofer_lowpass_hz'],
    'eq_gain_db': EQ_LIMITS['gain'],
    'eq_q': EQ_LIMITS['q'],
    'eq_freq_hz': EQ_LIMITS['freq'],
    'measurement_dbfs': (MEASUREMENT_MIN_DBFS, MEASUREMENT_HARD_CAP_DBFS),
    'identify_level_dbfs': (MEASUREMENT_MIN_DBFS, IDENTIFY_MAX_DBFS),
    'sleep_minutes': (0, PLAY_CAP_SECONDS // 60),  # 0 cancels; a longer timer would never fire before the play cap
}

CATEGORIES = {
    'playback': 'Playback and transport',
    'live_audio': 'Volume, EQ and presets',
    'rooms': 'Rooms and listening profiles',
    'measurement': 'Measurement and room correction',
    'system': 'Hardware, health, recovery and setup',
    'agent': 'Delegation to the on-platform agent',
}
READ, SILENCE, CONTROL, PLAYBACK, TUNE, MEASURE, ADMIN, DELEGATE = ACCESS_LEVELS = (
    'read', 'silence', 'control', 'playback', 'tune', 'measure', 'admin', 'delegate')

# Handler key prefixes: ``bridge:<method>`` is ControlBridge.do_<method>; ``operation:<name>``
# forwards the arguments unchanged to that dashboard operation.
BRIDGE, OPERATION = 'bridge:', 'operation:'


class CapabilityError(Exception):
    """A refusal with a stable code, a plain message and what to do about it."""

    def __init__(self, code, message, requirements=(), **details):
        super().__init__(message)
        self.code, self.message = code, message
        self.requirements, self.details = list(requirements), details

    def payload(self):
        value = {'code': self.code, 'message': self.message, 'requirements': self.requirements}
        if self.details:
            value['details'] = self.details
        return value


@dataclass(frozen=True)
class ToolSpec:
    name: str
    category: str
    description: str
    input_schema: dict = field(hash=False)
    access_level: str
    handler_key: str
    safety_notes: str = ''
    aliases: tuple = ()

    @property
    def full_description(self):
        """The text every export uses."""
        return self.description + (f' Safety: {self.safety_notes}' if self.safety_notes else '')


Capability = ToolSpec


def obj(properties=None, required=(), **extra):
    return {'type': 'object', 'properties': properties or {}, 'required': list(required),
            'additionalProperties': False, **extra}


class CapabilityRegistry:
    def __init__(self, specs=()):
        self._specs, self._aliases = {}, {}
        for spec in specs:
            self.register(spec)

    def register(self, spec):
        if spec.category not in CATEGORIES or spec.access_level not in ACCESS_LEVELS:
            raise ValueError(f'{spec.name}: unknown category or access level')
        if not spec.handler_key.startswith((BRIDGE, OPERATION)):
            raise ValueError(f'{spec.name}: unknown handler key')
        if spec.input_schema.get('type') != 'object' or spec.input_schema.get('additionalProperties') is not False:
            raise ValueError(f'{spec.name}: closed object schema required')
        names = (spec.name, *spec.aliases)
        if len(set(names)) != len(names) or any(n in self._specs or n in self._aliases for n in names):
            raise ValueError(f'{spec.name}: duplicate tool name or alias')
        self._specs[spec.name] = spec
        self._aliases.update({alias: spec.name for alias in spec.aliases})

    def __iter__(self):
        return iter(self._specs.values())

    def __len__(self):
        return len(self._specs)

    def names(self):
        return list(self._specs)

    def get(self, name):
        """The spec for a tool name or alias."""
        spec = self._specs.get(self._aliases.get(name, name)) if isinstance(name, str) else None
        if spec is None:
            raise CapabilityError('unknown_tool', 'No such tool', ['List the tools and use an exact name'])
        return spec

    def validate(self, name, arguments):
        """(spec, arguments) or CapabilityError. Refuses; never coerces or clamps."""
        spec = self.get(name)
        try:
            return spec, validate(spec.input_schema, {} if arguments is None else arguments)
        except OpsError as error:
            limit = {'minimum', 'maximum'} & set(error.details)
            raise CapabilityError('out_of_range' if limit else 'invalid_arguments', error.message,
                                  [spec.safety_notes] if limit and spec.safety_notes else
                                  [f'Use the exact {spec.name} input schema'], **error.details) from None

    def select(self, audience='mcp', categories=None):
        """Tools offered to an audience: ``mcp`` (external clients) or ``agent`` (the on-platform
        agent, which must not be able to delegate to itself)."""
        if audience not in ('mcp', 'agent'):
            raise ValueError('audience must be mcp or agent')
        return [spec for spec in self if (audience == 'mcp' or spec.access_level != DELEGATE)
                and (categories is None or spec.category in categories)]

    # -- exports: every one is built from select() and full_description -------------------------
    def mcp_tools(self, audience='mcp', categories=None):
        """MCP tool descriptors (``Tool`` fields as plain dicts)."""
        return [{'name': s.name, 'description': s.full_description, 'inputSchema': copy.deepcopy(s.input_schema),
                 'annotations': {'readOnlyHint': s.access_level == READ,
                                 'destructiveHint': s.access_level in (TUNE, ADMIN),
                                 'openWorldHint': s.category == 'playback'},
                 '_meta': {'category': s.category, 'access_level': s.access_level, 'aliases': list(s.aliases)}}
                for s in self.select(audience, categories)]

    def openai_tools(self, audience='agent', categories=None, style='chat'):
        """OpenAI function tools: nested for Chat Completions, flat for ``style='responses'``.
        ``strict`` stays off: strict mode would turn every optional field into a required one."""
        if style not in ('chat', 'responses'):
            raise ValueError('style must be chat or responses')
        out = []
        for s in self.select(audience, categories):
            function = {'name': s.name, 'description': s.full_description,
                        'parameters': copy.deepcopy(s.input_schema), 'strict': False}
            out.append({'type': 'function', 'function': function} if style == 'chat'
                       else {'type': 'function', **function})
        return out

    def anthropic_tools(self, audience='agent', categories=None):
        """Anthropic Messages API tools."""
        return [{'name': s.name, 'description': s.full_description, 'input_schema': copy.deepcopy(s.input_schema)}
                for s in self.select(audience, categories)]

    def prompt_summary(self, audience='agent', categories=None):
        """The tool section of a system prompt: one line per tool, grouped by category."""
        specs, lines = self.select(audience, categories), []
        for category, title in CATEGORIES.items():
            group = [s for s in specs if s.category == category]
            if not group:
                continue
            lines += ['', f'## {title}'] if lines else [f'## {title}']
            for s in group:
                required = s.input_schema['required']
                arguments = ', '.join(name if name in required else name + '?' for name in s.input_schema['properties'])
                lines.append(f'- {s.name}({arguments}) [{s.access_level}]: {s.full_description}')
        return '\n'.join(lines)

    def fingerprint(self, audience='mcp', categories=None):
        """Identity of the exported surface, to detect a stale cached prompt or tool list."""
        return hashlib.sha256(json.dumps(self.mcp_tools(audience, categories), sort_keys=True).encode()).hexdigest()

    def operation_schemas(self):
        """Dashboard form: ({name: (required, optional)}, {name: input schema})."""
        fields, schemas = {}, {}
        for s in self:
            required = list(s.input_schema['required'])
            fields[s.name] = (required, [k for k in s.input_schema['properties'] if k not in required])
            schemas[s.name] = copy.deepcopy(s.input_schema)
        return fields, schemas


# ---- schemas -------------------------------------------------------------------------------
def _number(bound, kind='number', **extra):
    low, high = BOUNDS[bound]
    return {'type': kind, 'minimum': low, 'maximum': high, **extra}


def _text(maximum, minimum=1, **extra):
    return {'type': 'string', 'minLength': minimum, 'maxLength': maximum, **extra}


def _range(low, high, kind='number', **extra):
    return {'type': kind, 'minimum': low, 'maximum': high, **extra}


ID = {'type': 'string', 'pattern': '^[a-f0-9]{32}$'}
VERSION = {'type': 'integer', 'minimum': 1, 'description': 'Current record version; a stale one is refused.'}
NOTES = _text(2000, 0)
BOOL = {'type': 'boolean'}
CHANNELS = ('left', 'right', 'sub')
MEDIA_URI = _text(2048, description='Media URI from playback_search or playback_browse, or an HTTP(S) stream URL.')


def _to(limits):
    return f'{limits[0]:g} to {limits[1]:g}'


# One flat item for all filter types, so freq and q span the peaking and the shelf ranges. dsp_model
# refuses what is outside the range of the filter's own type. The gain maximum stays 0: cut-only.
EQ_FILTERS = {'type': 'array', 'maxItems': EQ_LIMITS['max_filters'], 'items': obj({
    'type': {'type': 'string', 'enum': list(FILTER_TYPES), 'description': 'Peaking when left out.'},
    'freq': _range(EQ_LIMITS['freq'][0], max(EQ_LIMITS['freq'][1], SHELF_LIMITS['high_freq'][1]),
                   description=f"Hz. Peaking {_to(EQ_LIMITS['freq'])}, Lowshelf {_to(SHELF_LIMITS['low_freq'])}, "
                               f"Highshelf {_to(SHELF_LIMITS['high_freq'])}; on a sub at most "
                               f"{EQ_LIMITS['sub_freq_max']}."),
    'q': _range(min(EQ_LIMITS['q'][0], SHELF_LIMITS['q'][0]), EQ_LIMITS['q'][1],
                description=f"Peaking {_to(EQ_LIMITS['q'])}, shelves {_to(SHELF_LIMITS['q'])}."),
    'gain': _number('eq_gain_db', description='dB, cut-only for every type.')}, ('freq', 'q', 'gain'))}
# Every speaker role of every layout, then the channel names too. Which of them exist depends on the active layout.
ROLES = tuple(dict.fromkeys(role for roles in LAYOUTS.values() for role in roles))
SPEAKERS = (*CHANNELS, *ROLES)
# Bi-amp corners. Numbers only, so that no argument can ask for a tweeter without a high-pass.
BIAMP_CROSSOVER = {'tweeter_highpass_hz': _number('tweeter_highpass_hz'),
                   'woofer_lowpass_hz': _number('woofer_lowpass_hz'),
                   'crossover_type': {'type': 'string', 'enum': list(CROSSOVER_TYPES)}}
_HEADROOM = SPEC['properties']['headroom_db']
ANNOTATIONS = {'type': 'array', 'maxItems': 32, 'items': obj({
    'id': ID, 'kind': {'type': 'string', 'enum': ['speaker', 'listening-area', 'fit', 'verify']},
    'label': _text(80), 'x': _range(0, 1), 'y': _range(0, 1), 'mic_height_m': _range(.1, 3),
    'orientation': {'type': 'string', 'enum': ['0', '90']}}, ('kind', 'label', 'x', 'y'))}
FIT = {'type': 'array', 'minItems': 1, 'maxItems': 8,
       'items': obj({'position_id': ID, 'weight': _range(0, 100, description='Above 0.')}, ('position_id', 'weight'))}
VERIFY = {'type': 'array', 'minItems': 1, 'maxItems': 8, 'uniqueItems': True, 'items': ID}
PROFILE_CHANNELS = {'type': 'array', 'minItems': 2, 'maxItems': 3, 'uniqueItems': True,
                    'items': {'type': 'string', 'enum': list(CHANNELS)},
                    'description': 'Channels to measure at every position; must include left and right. Default: '
                                   'all three. Use left and right on a system without a sub (2.0, bi-amp).'}
TARGET = obj({'low_hz': _range(20, 20000), 'high_hz': _range(20, 20000), 'tilt_db': _range(-12, 12)},
             ('low_hz', 'high_hz', 'tilt_db'))
METADATA = obj({**{k: _text(2000, 0) for k in ('room', 'position', 'profile', 'timing_reference', 'notes')},
                'channel': {'type': 'string', 'enum': ['left', 'right', 'sub', 'combined', 'unknown']},
                'orientation': {'type': 'string', 'enum': ['0', '90', 'unknown']},
                'sample_rate': {'type': 'integer', 'enum': [44100, 48000, 88200, 96000, 176400, 192000]},
                'source': {'type': 'string', 'enum': ['measured', 'synthetic']},
                'calibration_sha256': {'type': 'string', 'pattern': '^[a-f0-9]{64}$'},
                'calibration_applied': BOOL, 'microphone_serial': _text(120),
                'timing_quality': {'type': 'string', 'enum': ['unknown', 'unverified', 'verified']},
                'clock_drift_ppm': _range(-1000, 1000)})
# Listening scenes. listening_scenes imports this module, so its limits are repeated here; the parity test with
# control_schema.SCENE_TOOLS keeps the two copies equal.
SCENE_KEY = {'type': 'string', 'pattern': '^[a-z0-9][a-z0-9_-]{0,39}$', 'description': 'A scene id from scene_list.'}
SCENE_VOLUME, SCENE_MINUTES = (1, BOUNDS['volume'][1]), (1, PLAY_CAP_SECONDS // 60)
# Quiet hours and the stored sleep timer. playback_schedules imports this module too, so its limits are repeated here;
# the parity test with control_schema.SCHEDULE_TOOLS keeps the two copies equal.
RULE_KEY = {'type': 'string', 'pattern': '^[a-z0-9][a-z0-9_-]{0,39}$', 'description': 'A rule id from schedule_list.'}
CLOCK_TIME = {'type': 'string', 'pattern': '^([01][0-9]|2[0-3]):[0-5][0-9]$'}
SCHEDULE_DAYS = ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')
SCHEDULE_ACTIONS, TIMER_ACTIONS = ('cap_and_scene', 'stop_playback'), ('pause', 'stop')
MAX_RULES, MAX_REASON, TIMER_MINUTES = 32, 200, (1, PLAY_CAP_SECONDS // 60)
RECOVERY_ACTION = {'type': 'string', 'enum': ['auto', 'start', 'restart']}

# ---- safety notes --------------------------------------------------------------------------
CAP_NOTE = (f'The device worker stops playback after {PLAY_CAP_SECONDS // 3600} hours; no tool can raise or extend '
            'that cap.')
APPLY_NOTE = ('Applied at once with no approval step. It stops current playback and takes effect at the next Play; '
              'dsp_revert undoes it.')


def _span(bound, unit):
    low, high = BOUNDS[bound]
    return f'{low:g} to {high:g} {unit}'


EQ_NOTE = (f"Cut-only: gain {_span('eq_gain_db', 'dB')}, Q {_span('eq_q', '').strip()}, {_span('eq_freq_hz', 'Hz')} "
           f"(sub up to {EQ_LIMITS['sub_freq_max']} Hz), at most {EQ_LIMITS['max_filters']} filters per channel. "
           f"One Lowshelf ({_to(SHELF_LIMITS['low_freq'])} Hz) and one Highshelf ({_to(SHELF_LIMITS['high_freq'])} Hz) "
           f"per speaker are allowed among them, with gain {_to(SHELF_LIMITS['gain'])} dB and Q "
           f"{_to(SHELF_LIMITS['q'])}; a sub takes only a Lowshelf. "
           'The protection limiter always stays on. ')


TWEETER_NOTE = (f"Tweeter high-pass {_span('tweeter_highpass_hz', 'Hz')}, never below the floor in the owner's protection "
                'policy: too low a corner can destroy a tweeter, so use the lowest crossover its maker allows, or higher. ')

SCHEDULE_NOTE = 'Nothing runs by itself: a rule or timer acts only when schedule_evaluate is called with apply=true. '


def _spec(category, access, name, description, schema=None, handler=None, safety='', aliases=()):
    prefix_free = handler or BRIDGE + name
    return ToolSpec(name=name, category=category, description=description, input_schema=schema or obj(),
                    access_level=access, handler_key=prefix_free, safety_notes=safety, aliases=tuple(aliases))


def _build():
    def playback(*a, **k): return _spec('playback', *a, **k)
    def live(*a, **k): return _spec('live_audio', *a, **k)
    def rooms(*a, **k): return _spec('rooms', *a, **k)
    def measuring(*a, **k): return _spec('measurement', *a, **k)
    def system(*a, **k): return _spec('system', *a, **k)

    def room_op(access, name, operation, description, schema=None, aliases=()):
        return rooms(access, name, description, schema, OPERATION + operation, aliases=aliases)

    versioned = {'id': ID, 'expected_version': VERSION}
    session = obj({'id': ID}, ('id',))
    return [
        # ---- playback and transport ----
        playback(READ, 'playback_status', 'What is playing: the Music Assistant player, its current media and '
                 'volume, the device worker state and the play time left. Works even when Music Assistant is not '
                 'configured, and says what is missing.'),
        playback(PLAYBACK, 'playback_play', 'Resume playback, or play a media URI when uri is given. option: play '
                 '(insert and play now, default) or replace (replace the queue).',
                 obj({'uri': MEDIA_URI, 'option': {'type': 'string', 'enum': ['play', 'replace']}, 'radio_mode': BOOL}),
                 safety=CAP_NOTE),
        playback(SILENCE, 'playback_pause', 'Pause playback. Falls back to the device worker when Music Assistant '
                 'is not available (then playback stops and Play starts it again).'),
        playback(SILENCE, 'playback_stop', 'Stop all sound now: stops the device worker first, then the Music '
                 'Assistant player. Works without Music Assistant.'),
        playback(PLAYBACK, 'playback_next', 'Skip to the next track.', safety=CAP_NOTE),
        playback(PLAYBACK, 'playback_previous', 'Go back to the previous track.', safety=CAP_NOTE),
        playback(READ, 'playback_queue_get', 'The play queue: current item and upcoming items.',
                 obj({'limit': _range(1, 100, 'integer'), 'offset': _range(0, 100000, 'integer')})),
        playback(CONTROL, 'playback_queue_add', 'Add a media URI to the queue without starting playback. position: '
                 'end (default) or next.',
                 obj({'uri': MEDIA_URI, 'position': {'type': 'string', 'enum': ['end', 'next']}}, ('uri',))),
        playback(CONTROL, 'playback_queue_clear', 'Remove every item from the queue.'),
        playback(READ, 'playback_search', 'Search the music library and streaming providers.',
                 obj({'query': _text(200), 'media_types': {'type': 'array', 'maxItems': 5, 'uniqueItems': True,
                      'items': {'type': 'string', 'enum': ['track', 'album', 'artist', 'playlist', 'radio']}},
                      'limit': _range(1, 50, 'integer'), 'library_only': BOOL}, ('query',)), aliases=('ma_search',)),
        playback(READ, 'playback_browse', 'Browse music providers and folders. Omit path for the top level.',
                 obj({'path': _text(1024)})),
        playback(PLAYBACK, 'playback_source_switch', 'Switch the player to another input source (id or name). An '
                 'unknown source is refused with the list of available ones.',
                 obj({'source': _text(200)}, ('source',)), safety=CAP_NOTE),
        playback(READ, 'playback_players_list', 'Every Music Assistant player (room) with its id, name, availability, '
                 'state, volume and group. is_garage_player marks the one that feeds the garage speakers. '
                 'At most 50 players.'),
        playback(PLAYBACK, 'playback_group_set', 'Play in other rooms too: join these players (ids from '
                 'playback_players_list) to the garage player, so they play what the garage plays. Rooms that are '
                 'already in the group stay in it. An empty list takes every other room out. Does not start '
                 'playback; read playback_players_list afterwards to see which rooms joined. Refused while the garage '
                 'player itself follows another player.',
                 obj({'member_player_ids': {'type': 'array', 'maxItems': 8, 'uniqueItems': True,
                                            'items': _text(128)}}, ('member_player_ids',)),
                 safety=CAP_NOTE + ' Other rooms play at their own volume; set it per player in Music Assistant.'),
        playback(SILENCE, 'playback_sleep_timer_set', 'Stop playback after this many whole minutes, as playback_stop '
                 'does. A stop that fails is tried again a few times within a minute. 0 cancels the timer; a new value '
                 'replaces it. The timer is kept in memory: a restart of the '
                 'dashboard drops it.',
                 obj({'minutes': _number('sleep_minutes', 'integer')}, ('minutes',)),
                 safety=f"{_span('sleep_minutes', 'minutes')}. It can only stop playback sooner. {CAP_NOTE}"),
        playback(READ, 'playback_sleep_timer_get', 'The sleep timer: whether it is running, the time left, and how '
                 'the last one ended.'),
        # ---- live audio ----
        live(READ, 'audio_volume_get', 'Current listening volume (0-100) and mute state.'),
        live(CONTROL, 'audio_volume_set', 'Set the listening volume and read it back.',
             obj({'level': _number('volume', 'integer')}, ('level',)),
             safety=f"Level {BOUNDS['volume'][0]}-{BOUNDS['volume'][1]}; the DSP keeps its headroom and limiter at "
             'every level.'),
        live(CONTROL, 'audio_mute_set', 'Mute or unmute without stopping playback.',
             obj({'muted': BOOL}, ('muted',))),
        live(TUNE, 'audio_sub_trim_set', 'Set the subwoofer level trim (0 dB = no trim). Two subwoofers '
             'move together.',
             obj({'trim_db': _number('sub_trim_db')}, ('trim_db',)),
             safety=f"{_span('sub_trim_db', 'dB')}, cut-only. {APPLY_NOTE}"),
        live(TUNE, 'audio_speaker_align_set', 'Set the delay and/or level trim of single speakers, for example '
             '{"speakers": {"left": {"delay_ms": 0.4}}}. Values are absolute; everything not given stays as it is. '
             'Name a channel (left, right, sub) or one speaker role of the active layout from dsp_status. A channel '
             'that drives several speakers (two subwoofers, a bi-amp side) moves them together and keeps the '
             'differences between them: the least delayed or loudest one gets the value.',
             obj({'speakers': obj({name: obj({'delay_ms': _number('speaker_delay_ms'),
                                              'trim_db': _number('speaker_trim_db')}, minProperties=1)
                                   for name in SPEAKERS}, minProperties=1)}, ('speakers',)),
             safety=f"Cut-only trim {_span('speaker_trim_db', 'dB')}, delay {_span('speaker_delay_ms', 'ms')}. Polarity, "
             f'outputs, layout and a bi-amp tweeter high-pass are never changed. {APPLY_NOTE}'),
        live(TUNE, 'audio_crossover_set', 'Set the crossover between main speakers and subwoofer. Give '
             'frequency_hz for one shared corner, or mains_highpass_hz and/or sub_lowpass_hz for a split crossover.',
             obj({'frequency_hz': _number('crossover_hz'), 'mains_highpass_hz': _number('mains_highpass_hz'),
                  'sub_lowpass_hz': _number('sub_lowpass_hz')}, minProperties=1),
             safety=f"Shared corner and mains high-pass {_span('crossover_hz', 'Hz')}, sub low-pass "
             f"{_span('sub_lowpass_hz', 'Hz')}. {APPLY_NOTE}"),
        live(TUNE, 'audio_layout_apply', 'First-time speaker setup: make the speaker layout of the owner device policy '
             '(2.0, 2.1, 2.2 or bi-amp; policy_layout in dsp_status) the active configuration. Layout and outputs come '
             'from that policy and cannot be given. bi-amp: tweeter_highpass_hz is required and has no default, so ask '
             'the user for it; woofer_lowpass_hz (default: the same corner) and crossover_type (default LR4) are '
             'optional. 2.1 and 2.2: crossover_hz (default 80); 2.2 also sub_feed: mono (default) or stereo, one side '
             'per subwoofer. headroom_db stays as it is when not given. Delays, trims, EQ and, when not given, the '
             'subwoofer crossover and sub_feed are kept only when layout and outputs stay the same. Applying stops '
             'playback, also when it only rewrites an older configuration of the same layout as schema 2.',
             obj({**BIAMP_CROSSOVER, 'crossover_hz': _number('crossover_hz'),
                  'sub_feed': {'type': 'string', 'enum': list(SUB_FEEDS)},
                  'headroom_db': _range(_HEADROOM['minimum'], _HEADROOM['maximum'])}),
             safety=f"{TWEETER_NOTE}Headroom {_HEADROOM['minimum']:g} to {_HEADROOM['maximum']:g} dB. The protection "
             f'limiter always stays on. {APPLY_NOTE}'),
        live(TUNE, 'audio_biamp_crossover_set', 'Set the crossover between tweeters and woofers of an active bi-amp '
             'layout. Everything not given stays as it is. The result says whether the tweeter high-pass was lowered.',
             obj(BIAMP_CROSSOVER, minProperties=1),
             safety=f"{TWEETER_NOTE}Woofer low-pass {_span('woofer_lowpass_hz', 'Hz')}. {APPLY_NOTE}"),
        live(READ, 'audio_preset_list', 'Presets that audio_preset_apply accepts: the built-in listening presets '
             '(kind builtin, with their filters) and the saved profiles (kind saved).'),
        live(TUNE, 'audio_preset_apply', 'Apply any preset id from audio_preset_list. A built-in listening preset '
             '("builtin:warm-garage", "builtin:late-night", "builtin:vocal-clarity") replaces only the correction EQ, '
             'also a measured one; "flat" removes all correction EQ. A saved profile (32-character id) also sets '
             'levels, delays and crossover. A preset the device cannot reproduce exactly is refused with the '
             'reasons; nothing is silently dropped.',
             obj({'preset': _text(32, description='A built-in preset id ("builtin:*" or "flat"), or a '
                                               '32-character saved preset id.')}, ('preset',)),
             safety=EQ_NOTE + APPLY_NOTE),
        live(TUNE, 'audio_ab_compare', 'Compare the active DSP configuration with the previous one. action: status '
             'shows both and their differences; swap makes the previous one active (swap again to go back). Levels '
             'are not loudness-matched.',
             obj({'action': {'type': 'string', 'enum': ['status', 'swap']}}, ('action',)),
             safety='A swap stops current playback and takes effect at the next Play.'),
        live(READ, 'dsp_status', 'The accepted DSP configuration (layout, crossover, trim, EQ, headroom), the '
             'protection settings and any pending trial.', aliases=('dsp_get_config', 'dsp_get_filters')),
        live(TUNE, 'dsp_eq_set', 'Replace the parametric EQ of one channel ("mains" = left and right): peaking '
             'filters and shelves. An empty list removes it.',
             obj({'channel': {'type': 'string', 'enum': [*CHANNELS, 'mains']}, 'filters': EQ_FILTERS},
                 ('channel', 'filters')), safety=EQ_NOTE + APPLY_NOTE),
        live(TUNE, 'dsp_filters_apply', 'Replace the parametric EQ (peaking filters and shelves) of several channels in '
             'one change. Channels that are not given keep their filters.',
             obj({c: EQ_FILTERS for c in CHANNELS}, minProperties=1), safety=EQ_NOTE + APPLY_NOTE),
        live(TUNE, 'dsp_revert', 'Undo the last DSP change and return to the configuration before it (one step).',
             safety='Stops current playback; the earlier configuration loads at the next Play.'),
        live(READ, 'dsp_snapshot_list', 'The saved DSP snapshots: id, name, note, time, layout, whether each one '
             'matches the active configuration, and whether it is compatible with the present speaker setup.'),
        live(CONTROL, 'dsp_snapshot_save', 'Save the active DSP configuration under a name, to return to it later '
             'with dsp_snapshot_restore. Changes no sound. A name that exists is refused.',
             obj({'name': _text(60), 'note': _text(200, 0)}, ('name',))),
        live(TUNE, 'dsp_snapshot_restore', 'Make a saved DSP snapshot the active configuration again, however many '
             'changes ago it was saved.', obj({'id': ID}, ('id',)),
             safety='Refused when it would change the layout, outputs, polarity or a bi-amp tweeter high-pass. '
             + EQ_NOTE + APPLY_NOTE),
        live(CONTROL, 'dsp_snapshot_delete', 'Delete one saved DSP snapshot for good. Changes no sound.',
             obj({'id': ID}, ('id',))),
        # ---- rooms and listening profiles ----
        room_op(READ, 'room_list', 'rooms.list', 'List rooms, including archived ones.'),
        room_op(READ, 'room_get', 'rooms.get', 'Read one room with its map and version.', session, ('room_read',)),
        room_op(CONTROL, 'room_create', 'rooms.create', 'Create a room and return its id and version.',
                obj({'name': _text(120), 'notes': NOTES}, ('name',))),
        room_op(CONTROL, 'room_update', 'rooms.update', 'Rename a room or edit its notes.',
                obj({**versioned, 'name': _text(120), 'notes': NOTES}, versioned)),
        room_op(CONTROL, 'room_archive', 'rooms.archive', 'Archive a room; nothing is deleted.',
                obj(versioned, versioned)),
        room_op(CONTROL, 'room_annotate', 'rooms.annotate', 'Replace the room map: speakers, listening areas and '
                'microphone positions as normalized image coordinates (0-1), not distances.',
                obj({**versioned, 'annotations': ANNOTATIONS}, (*versioned, 'annotations'))),
        room_op(CONTROL, 'room_confirm', 'rooms.confirm', 'Mark the current room map as reviewed by the user.',
                obj(versioned, versioned)),
        room_op(READ, 'listening_profile_list', 'listening_profiles.list', 'List listening profiles, optionally of '
                'one room.', obj({'room_id': ID})),
        room_op(READ, 'listening_profile_get', 'listening_profiles.get', 'Read one listening profile.', session,
                ('listening_profile_read',)),
        room_op(CONTROL, 'listening_profile_create', 'listening_profiles.create', 'Create a listening profile: '
                'which microphone positions to fit and which to hold back for verification.',
                obj({'room_id': ID, 'name': _text(120),
                     'kind': {'type': 'string', 'enum': ['whole-room', 'seat', 'area', 'custom']},
                     'fit_positions': FIT, 'verify_positions': VERIFY, 'channels': PROFILE_CHANNELS,
                     'target': TARGET, 'notes': NOTES},
                    ('room_id', 'name', 'kind', 'fit_positions', 'verify_positions'))),
        room_op(CONTROL, 'listening_profile_update', 'listening_profiles.update', 'Edit a listening profile.',
                obj({**versioned, 'name': _text(120), 'fit_positions': FIT, 'verify_positions': VERIFY,
                     'channels': PROFILE_CHANNELS, 'target': TARGET, 'notes': NOTES}, versioned)),
        room_op(READ, 'listening_profile_guide', 'listening_profiles.guide', 'The next step to complete a listening '
                'profile.', session),
        rooms(TUNE, 'listening_profile_activate', 'Apply the room correction measured for a listening profile. The '
              'profile needs imported measurements bound to one session with a correction proposal; otherwise the '
              'next step is returned.', session, safety=EQ_NOTE + APPLY_NOTE),
        # ---- measurement and correction ----
        measuring(READ, 'measurement_status', 'Is a measurement signal playing, and how did the last one end?'),
        measuring(MEASURE, 'measurement_start', 'AUDIBLE: play one sweep or tone through the speakers now, so tell '
                  'the user first. The device worker plays it; recording needs a microphone on the host or in REW. '
                  'Refused while music plays. bypass_correction (default true) measures without the correction EQ.',
                  obj({'channel': {'type': 'string', 'enum': ['left', 'right', 'both', 'sub', 'all']},
                       'kind': {'type': 'string', 'enum': ['sweep', 'tone']}, 'level_dbfs': _number('measurement_dbfs'),
                       'start_hz': _range(10, 22000, description='Sweep start, or the tone frequency.'),
                       'end_hz': _range(10, 22000, description='Sweep end; not used for a tone.'),
                       'seconds': _range(1, 20), 'bypass_correction': BOOL}, ('channel',)),
                  safety=f"Peak level {_span('measurement_dbfs', 'dBFS')} (default -30); the owner's policy can only "
                  'lower that ceiling. Signals that reach the sub stay at or below 300 Hz.'),
        measuring(MEASURE, 'speaker_identify', 'AUDIBLE: three short tones on one driver, to check the wiring, so tell '
                  'the user first and ask afterwards which speaker they heard. speaker is a role of the active layout: '
                  'main_* and sub_* or, for bi-amp, high_* (tweeters) and low_* (woofers). Refused while music plays. '
                  'Changes no configuration. On a new bi-amp system call audio_layout_apply first.',
                  obj({'speaker': {'type': 'string', 'enum': list(ROLES)},
                       'level_dbfs': _number('identify_level_dbfs')}, ('speaker',)),
                  safety='The device worker picks the frequency and it cannot be given: '
                  f'{IDENTIFY_SUB_HZ:g} Hz for a sub; on every bi-amp role, woofers too, at least '
                  f"{BOUNDS['tweeter_highpass_hz'][0]:g} Hz and never below the tweeter floor in the owner's protection "
                  f'policy, so that a wrongly wired tweeter gets no bass; {IDENTIFY_MAIN_HZ:g} Hz for other mains. Level '
                  f"{_span('identify_level_dbfs', 'dBFS')} (default -30); the owner's policy can only lower that ceiling."),
        measuring(SILENCE, 'measurement_abort', 'Stop a running measurement signal. Never stops music.',
                  aliases=('measure_abort',)),
        measuring(READ, 'measurement_read', 'Read a measurement session with its imported responses and analysis.',
                  session, OPERATION + 'sessions.get'),
        measuring(CONTROL, 'measurement_import', 'Import a REW text export or a microphone calibration file into a '
                  'session. State in metadata whether the data is measured or synthetic.',
                  obj({'session_id': ID, 'filename': _text(120, pattern=r'^[\w .-]+$'),
                       'format': {'type': 'string', 'enum': ['rew-response', 'mic-calibration']},
                       'text': _text(262144, 0), 'metadata': METADATA}, ('session_id', 'filename', 'format', 'text')),
                  OPERATION + 'measurements.import', aliases=('calibration_import_response',)),
        measuring(READ, 'calibration_status', 'State of a calibration session: imports, analysis, proposal and '
                  'whether its correction is active.', session),
        measuring(CONTROL, 'calibration_start', 'Start a calibration session: a plan of positions and channels to '
                  'measure. Plays nothing. The default is all three channels; a system without a sub (2.0, bi-amp) plans '
                  '["left", "right"], or its correction cannot be applied.',
                  obj({'name': _text(120), 'positions': {'type': 'array', 'minItems': 1, 'maxItems': 8,
                       'uniqueItems': True, 'items': _text(80)},
                       'channels': {'type': 'array', 'minItems': 1, 'maxItems': 3, 'uniqueItems': True,
                                    'items': {'type': 'string', 'enum': list(CHANNELS)}},
                       'sample_rate': {'type': 'integer', 'enum': [44100, 48000, 96000]},
                       'orientation': {'type': 'string', 'enum': ['0', '90']},
                       'target': {'type': 'string', 'enum': ['server-umik-umc', 'laptop-rew']}}, ('name',)),
                  OPERATION + 'calibration.plan', aliases=('calibration_create_plan',)),
        measuring(TUNE, 'calibration_apply', 'Analyse a calibration session if needed, then apply its correction.',
                  session, safety=EQ_NOTE + APPLY_NOTE),
        measuring(CONTROL, 'room_correction_propose', 'Analyse a session\'s measurements and compute a cut-only '
                  'correction. Changes nothing audible.', session),
        measuring(TUNE, 'room_correction_apply', 'Apply the correction that room_correction_propose computed for '
                  'this session.', session, OPERATION + 'calibration.correction.apply_direct',
                  safety=EQ_NOTE + APPLY_NOTE),
        # ---- hardware, health, recovery and setup ----
        system(READ, 'system_status', 'Overall dashboard, device worker and playback status.', None,
               OPERATION + 'status', aliases=('garage_status',)),
        system(READ, 'system_capabilities', 'Every tool with its access level, the hard safety limits, and what is '
               'configured.'),
        system(READ, 'hardware_inspect', 'The DAC and output routing: is it present and open, which outputs feed '
               'which speaker, measurement hardware readiness. Never opens the device.'),
        system(READ, 'pipewire_status', 'State of the private PipeWire receiver as the device worker reports it.'),
        system(READ, 'alsa_status', 'Sound cards visible here and whether the device worker holds the DAC.'),
        system(READ, 'health_check', 'Plain-words diagnosis across the device worker, Music Assistant and stack '
               'recovery, with next steps.', aliases=('diagnose',)),
        system(READ, 'logs_read', 'Recent host log lines, bounded and with credentials removed. Needs the host '
               'service.', obj({'source': _text(140), 'lines': _range(1, 2000, 'integer'), 'since': _text(40),
                                'errors_only': BOOL}), aliases=('get_recent_logs',)),
        system(READ, 'recovery_status', 'Recovery state of the audio stack. In waiting_for_dhcp the stack is waiting '
               'for the router and retries by itself: do not restart it. In waiting_for_device the '
               'sound device is unplugged or off: ask the user to switch it on; the stack then resumes by itself.'),
        system(ADMIN, 'recovery_run', 'Start or restart the audio stack through its owner service. Refused while it '
               'is already recovering by itself (backoff, waiting_for_dhcp, starting) unless force is true.',
               obj({'action': RECOVERY_ACTION, 'force': BOOL}), aliases=('recover_audio_stack',),
               safety='Interrupts playback. Rate-limited, also with force.'),
        system(READ, 'setup_status', 'What is set up and what is still missing.', None, OPERATION + 'setup.status'),
        system(ADMIN, 'setup_configure', 'Change the display name of the system and/or the name shown in Spotify '
               'Connect. Never takes credentials.',
               obj({'display_name': _text(80), 'spotify_name': _text(60, pattern=r'^[A-Za-z0-9][A-Za-z0-9 ._-]*$')},
                   minProperties=1)),
        system(READ, 'spotify_setup_status', 'State of the Spotify Connect setup.', None,
               OPERATION + 'setup.spotify.status'),
        system(READ, 'ma_enrollment_status', 'Whether Music Assistant is connected and what is missing.'),
        system(READ, 'activity_list', 'What was changed through these tools, newest first: time, tool, whether it '
               'worked, and its numbers and flags, for example speakers.left.delay_ms. Text and lists are never '
               'recorded: no names, notes, media or player ids, and no EQ filter values. Reads and refused '
               'arguments are not listed.',
               obj({'limit': _range(1, 200, 'integer', description='Default 50.'),
                    'since_seconds': _range(60, 604800, 'integer', description='Only the last so many seconds.')})),
        # ---- delegation ----
        _spec('agent', DELEGATE, 'agent_ask', 'Ask the on-platform Garage Audio agent to handle a request in plain '
              'words. Pass session_id to continue a conversation.',
              obj({'message': _text(4000), 'session_id': ID}, ('message',)),
              safety='The agent has the same tools and the same hard limits.'),
        # ---- diagnostics: the same specs as control_schema.DIAGNOSTIC_TOOLS (tested), which cannot be imported
        # here because it imports this module. Last, so that control_schema.extend() keeps the order.
        system(READ, 'diagnostics_analyze', 'Find why there is no sound, in one call. Reads the device worker, DSP '
               'configuration, Music Assistant, sound cards, measurement and recovery state, and returns the root '
               'cause, the evidence and what to do. Use it first when the user says "no sound" or "playback is not '
               'working".',
               obj({'include_logs': {'type': 'boolean', 'description': 'Also look for known fault codes in recent host '
                                     'logs. Default true; needs the host service.'}})),
        system(CONTROL, 'diagnostics_remediate', 'Diagnose, apply only the known-safe fixes, then diagnose again. It '
               'can unmute, abort a measurement that blocks playback, revert a broken configuration trial and request '
               'one stack recovery. Returns before, after and every action taken or skipped.',
               obj({'dry_run': {'type': 'boolean', 'description': 'Only report what would be done. Default false.'}}),
               safety='Never sets a volume, starts playback, edits EQ or changes a limit. A recovery may restart the '
               'stack, only while nothing plays.'),
        # ---- listening scenes: the same specs as control_schema.SCENE_TOOLS (tested), here for the same reason.
        live(READ, 'scene_list', 'The listening scenes: built-in and custom ones with their settings, the active scene, '
             'and whether scene_revert has a snapshot to return to.'),
        live(READ, 'scene_preview', 'Dry run of scene_apply: the exact configuration differences, the volume ceiling, '
             'the safety checks, notes on what is limited or not used, and what would block it. Changes nothing.',
             obj({'id': SCENE_KEY}, ('id',))),
        live(CONTROL, 'scene_save', 'Create a custom listening scene, or replace the custom scene with this id as a '
             'whole. Changes no sound. Everything except id and name is optional; without filters the scene has no '
             'correction EQ.',
             obj({'id': {**SCENE_KEY, 'description': 'Lower-case id. The id of a built-in scene is refused.'},
                  'name': _text(60), 'description': _text(300, 0),
                  'filters': obj({'mains': EQ_FILTERS, 'sub': EQ_FILTERS}),
                  'sub_trim_db': _number('sub_trim_db', description='Highest subwoofer trim; a lower trim of the user '
                                                                    'is kept.'),
                  'max_volume_pct': _range(*SCENE_VOLUME, 'integer', description='scene_apply lowers a higher volume to '
                                           'this; it never raises one.'),
                  'duration_minutes': _range(*SCENE_MINUTES, 'integer', description='After this time scene_list reports '
                                             'the scene as expired. Nothing is changed or stopped by it.')},
                 ('id', 'name')),
             safety=EQ_NOTE + f'Volume ceiling {SCENE_VOLUME[0]} to {SCENE_VOLUME[1]}, duration {SCENE_MINUTES[0]} to '
             f'{SCENE_MINUTES[1]} minutes (the play cap).'),
        live(CONTROL, 'scene_delete', 'Delete a custom listening scene for good. Changes no sound. A built-in scene is '
             'refused.', obj({'id': SCENE_KEY}, ('id',))),
        live(TUNE, 'scene_apply', 'Apply a listening scene. It replaces the correction EQ, also a measured one, sets the '
             'subwoofer trim and lowers a volume above the ceiling of the scene. The state before it is kept for '
             'scene_revert.', obj({'id': SCENE_KEY}, ('id',)),
             safety='Never starts playback, raises a volume or changes a limit. Applied at once with no approval step. A '
             'change of the configuration stops current playback and takes effect at the next Play; scene_revert undoes '
             'it.'),
        live(TUNE, 'scene_revert', 'Return to the DSP configuration from before the last scene_apply (one step). Later '
             'DSP changes are undone too. The volume is not raised again.',
             safety='Never starts playback. Refused when it would change the layout, outputs, polarity or a bi-amp '
             'tweeter high-pass. ' + APPLY_NOTE),
        # ---- quiet hours and the stored sleep timer: the same specs as control_schema.SCHEDULE_TOOLS (tested), here
        # for the same reason.
        playback(READ, 'schedule_list', 'The quiet-hours rules and the stored sleep timer with the time left. '
                 'schedule_evaluate tells which rules apply now.'),
        playback(CONTROL, 'schedule_save', 'Create a quiet-hours rule, or replace the rule with this id as a whole. '
                 'Changes no sound. ' + SCHEDULE_NOTE + 'An end before the start means the next morning; that part '
                 'belongs to the day on which the window starts.',
                 obj({'id': {**RULE_KEY, 'description': 'Lower-case id.'}, 'name': _text(60),
                      'enabled': {'type': 'boolean', 'description': 'Default true.'},
                      'days': {'description': 'Days on which the window starts: "all" or a list.', 'anyOf': [
                          {'type': 'string', 'enum': ['all']},
                          {'type': 'array', 'minItems': 1, 'maxItems': 7, 'uniqueItems': True,
                           'items': {'type': 'string', 'enum': list(SCHEDULE_DAYS)}}]},
                      'start_hhmm': {**CLOCK_TIME, 'description': 'Local start time, HH:MM, included.'},
                      'end_hhmm': {**CLOCK_TIME, 'description': 'Local end time, HH:MM, not included. Not equal to the '
                                                                'start.'},
                      'max_volume_pct': _range(*SCENE_VOLUME, 'integer', description='A higher volume is lowered to '
                                               'this; it never raises one.'),
                      'scene_id': {**SCENE_KEY, 'description': 'Listening scene to apply; an id from scene_list.'},
                      'action': {'type': 'string', 'enum': list(SCHEDULE_ACTIONS),
                                 'description': 'Default cap_and_scene. stop_playback stops playback and applies no '
                                                'scene.'}},
                     ('id', 'name', 'days', 'start_hhmm', 'end_hhmm')),
                 safety=f'Volume ceiling {SCENE_VOLUME[0]} to {SCENE_VOLUME[1]}, at most {MAX_RULES} rules. A rule '
                 'never starts playback, raises a volume or changes a limit.'),
        playback(CONTROL, 'schedule_delete', 'Delete a quiet-hours rule for good. Changes no sound: a volume or scene '
                 'that the rule set stays.', obj({'id': RULE_KEY}, ('id',))),
        # The access level is that of the strongest effect, a scene; the default is a dry run.
        playback(TUNE, 'schedule_evaluate', 'Which rules apply now, whether the stored sleep timer has expired, and '
                 'the resulting volume ceiling, scene and stop or pause. A dry run by default; apply=true carries it out '
                 'and reports each action as done, unchanged or skipped with the reason. The lowest ceiling counts and a '
                 'stop wins.',
                 obj({'now': _text(64, description='Evaluate at this time instead of now: ISO 8601 with a UTC offset.'),
                      'apply': {'type': 'boolean', 'description': 'Carry it out. Default false.'},
                      'timezone': _text(64, description='IANA time zone of the rules. Default: the zone of the '
                                                        'host.')}),
                 safety='Never starts playback, raises a volume or changes a limit. A scene that changes the '
                 'configuration stops current playback and takes effect at the next Play. Nothing is restored when a '
                 'window ends.'),
        playback(CONTROL, 'sleep_timer_set', 'Store a one-time sleep timer, replacing the stored one. It survives a '
                 'restart. ' + SCHEDULE_NOTE + 'For a timer that stops playback by itself, use '
                 'playback_sleep_timer_set.',
                 obj({'duration_minutes': _range(*TIMER_MINUTES, 'integer'),
                      'action': {'type': 'string', 'enum': list(TIMER_ACTIONS), 'description': 'Default pause.'},
                      'reason': _text(MAX_REASON)}, ('duration_minutes',)),
                 safety=f'{TIMER_MINUTES[0]} to {TIMER_MINUTES[1]} minutes (the play cap, which it does not extend).'),
        playback(CONTROL, 'sleep_timer_cancel', 'Remove the stored sleep timer and report whether one was active. The '
                 'timer of playback_sleep_timer_set is another one and stays.'),
    ]


REGISTRY = CapabilityRegistry(_build())
