"""Policy for the changes an agent wants to make: verdict, simulation of a batch, clamps and rollback (stdlib only).

``simulate_action_batch(initial_state, actions, clamp_safe=False)`` walks through a list of actions and returns a plain
dict; ``evaluate_action`` does the same for one action. ``default_state``, ``normalize_state`` and ``state_violations``
work on the state alone, ``list_presets`` and ``evaluate_preset`` on the built-in examples.

Verdicts:

* ALLOW_DIRECT: every step is safe. The agent applies it without asking anybody.
* CLAMP_AND_ALLOW: as above, but with ``clamp_safe`` at least one number was moved to its limit. Apply
  ``effective_actions`` then, and never the actions as they were requested.
* BLOCK_HARD_SAFETY: a step breaks a hard limit. A batch is atomic, so nothing of it may be applied.

Hard limits, all inclusive on the safe side and without any exception:

1. Gains of EQ bands, shelves and zones and the playback volume are at most 0 dB.
2. Every limiter is on, with a ceiling from -12.0 to -0.1 dBFS.
3. With bi-amping, the tweeter high-pass is on and at 800 Hz or above.
4. With a ported subwoofer, the port tuning is known and the subsonic high-pass is on, at 18 Hz or above and at
   0.75 of the port tuning or above.
5. Alignment delays are from 0 to 20 ms.
6. An identify tone is at most at -20 dBFS, and on a tweeter it needs the high-pass of rule 3 even without bi-amping.
7. A measurement sweep is at most at -12 dBFS, and on a tweeter it needs the high-pass of rule 3 even without
   bi-amping. A sweep that names no channel is only warned about.
8. Playback lasts more than 0 and at most 240 minutes, and so does the play cap of the service.
9. The service has Restart=no.

How the simulation works:

* Each step changes a copy of the state, and the whole copy is judged. So a step that is harmless on its own is blocked
  if it is dangerous after the ones before it. After a blocked step the others are judged as if it had been left out.
* The initial state is judged too. If it is already unsafe, the batch is blocked, as there is nothing safe to return to.
* A filter or a frequency that is not stated is unknown (None) and never taken as safe.
* A step of ``rollback_actions`` undoes one step of the batch, in reverse order. So a rollback passes only through
  states that were already judged as safe.
* Sweeps and identify tones leave nothing behind. They are in ``transient_actions`` and need no rollback.
* ``set_eq_bands`` replaces all bands of a channel. ``mains`` is the stage that both sides share, apart from ``mains_l``
  and ``mains_r``. Maps of ``switch_scene`` and ``set_limiter`` change only the channels and zones that they name.
* For exact rollbacks, some actions can also take a value away: ``active: false`` of ``start_playback`` ends the
  playback, ``clear: true`` of ``set_zone_gain`` and ``clear_zones`` of ``switch_scene`` remove a trim, and a frequency
  can be null.

Malformed input is no verdict: it raises ``AgentPolicyError``, a ``ValueError`` whose message starts with the name of
the field. Bools, NaN, infinities and texts are no numbers. The runtime has narrower ranges of its own, for example for
the frequency of an EQ band, and still checks them.

Read-only: nothing here plays, applies a setting or opens a device or a network connection. Only the command line reads
a file, the one of ``--input``.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
import re
import sys

SCHEMA_VERSION = 1
KIND = 'agent_policy_evaluation'

ALLOW_DIRECT = 'ALLOW_DIRECT'
CLAMP_AND_ALLOW = 'CLAMP_AND_ALLOW'
BLOCK_HARD_SAFETY = 'BLOCK_HARD_SAFETY'
VERDICTS = (ALLOW_DIRECT, CLAMP_AND_ALLOW, BLOCK_HARD_SAFETY)

MAX_GAIN_DB = 0.0
LIMITER_DBFS = (-12.0, -0.1)                # audio_device.LIMITER_DB
TWEETER_HIGHPASS_MIN_HZ = 800.0             # audio_config.TWEETER_HIGHPASS_MIN_HZ
SUBSONIC_MIN_HZ = 18.0
SUBSONIC_RATIO = 0.75                       # of the port tuning, group_delay_advisor.SAFE_SUBSONIC_RATIO
DELAY_MS = (0.0, 20.0)                      # audio_config.ALIGNMENT_LIMITS['delay_ms']
IDENTIFY_CEILING_DBFS = -20.0               # sweep_advisor.IDENTIFY_CEILING_DBFS
SWEEP_CEILING_DBFS = -12.0                  # sweep_advisor.MEASUREMENT_CEILING_DBFS
PLAY_CAP_MIN = 240.0

CHANNELS = ('mains_l', 'mains_r', 'mains', 'sub', 'tweeter_l', 'tweeter_r', 'woofer_l', 'woofer_r')
TONE_CHANNELS = CHANNELS + ('tweeter', 'woofer')
ENCLOSURES = ('sealed', 'ported')
BAND_KINDS = ('peaking', 'lowshelf', 'highshelf')

MAX_ACTIONS = 256
MAX_BANDS = 32
MAX_ZONES = 64
MAX_NAME = 128
MAX_INPUT_BYTES = 1024 * 1024
MAX_DEPTH = 32

SAFETY_NOTE = ('Simulation only: nothing was applied and no sound was played. The verdict holds for the state as it '
               'was stated.')

_SWITCHES = ('biamp_enabled', 'tweeter_highpass_enabled', 'subsonic_highpass_enabled')
_SCENE_CROSSOVER = ('biamp_enabled', 'sub_enclosure', 'port_tune_hz', 'tweeter_highpass_hz',
                    'tweeter_highpass_enabled', 'subsonic_highpass_hz', 'subsonic_highpass_enabled')
_DEFAULT_CROSSOVER = {
    'biamp_enabled': False, 'mains_highpass_hz': None, 'sub_lowpass_hz': None, 'tweeter_highpass_hz': None,
    'tweeter_highpass_enabled': True, 'sub_enclosure': 'sealed', 'port_tune_hz': None, 'subsonic_highpass_hz': None,
    'subsonic_highpass_enabled': True}
_NO_PLAYBACK = {'duration_min': None, 'source': None, 'zone': None, 'volume_dbfs': None}
_DEFAULT_SYSTEMD = {'service': 'garage-audio.service', 'restart': 'no', 'play_cap_min': PLAY_CAP_MIN}


class AgentPolicyError(ValueError):
    """Malformed input. The message starts with the name of the field."""


# ---- reading values ------------------------------------------------------------------------------
def _quote(value):
    """A text for a message, in ASCII and not too long."""
    return ascii(value if len(value) <= 60 else value[:57] + '...')


def _number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AgentPolicyError(f'{name}: must be a number, not {type(value).__name__}')
    try:
        value = float(value)
    except OverflowError:
        value = math.inf
    if not math.isfinite(value):
        raise AgentPolicyError(f'{name}: must be finite')
    return value + 0.0                      # no negative zero


def _positive(value, name):
    value = _number(value, name)
    if value <= 0:
        raise AgentPolicyError(f'{name}: must be above 0')
    return value


def _bool(value, name):
    if not isinstance(value, bool):
        raise AgentPolicyError(f'{name}: must be true or false, not {type(value).__name__}')
    return value


def _name(value, name):
    if not isinstance(value, str):
        raise AgentPolicyError(f'{name}: must be a text, not {type(value).__name__}')
    if not value or value != value.strip() or len(value) > MAX_NAME or not value.isprintable():
        raise AgentPolicyError(f'{name}: must be 1 to {MAX_NAME} printable characters without outer spaces')
    return value


def _zone(value, name):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9 _-]{0,63}', value):
        raise AgentPolicyError(f'{name}: must be 1 to 64 letters, digits, spaces, _ or -, and begin with a letter or '
                               'digit')
    return value


def _choice(value, name, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise AgentPolicyError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def _object(value, name, optional=None, required=()):
    """Check that this is an object, and its keys unless ``optional`` is None."""
    if not isinstance(value, dict):
        raise AgentPolicyError(f'{name}: must be an object, not {type(value).__name__}')
    for key in value:
        if not isinstance(key, str):
            raise AgentPolicyError(f'{name}: must have texts as keys')
        if optional is not None and key not in optional and key not in required:
            raise AgentPolicyError(f'{name}: unknown field {_quote(key)}')
    for key in required:
        if key not in value:
            raise AgentPolicyError(f'{name}.{key}: is required')
    return value


def _bands(value, name):
    if not isinstance(value, (list, tuple)):
        raise AgentPolicyError(f'{name}: must be a list, not {type(value).__name__}')
    if len(value) > MAX_BANDS:
        raise AgentPolicyError(f'{name}: must have at most {MAX_BANDS} bands')
    found = []
    for index, band in enumerate(value):
        at = f'{name}[{index}]'
        _object(band, at, ('q', 'kind'), ('freq_hz', 'gain_db'))
        kind = band.get('kind', 'peaking')
        if isinstance(kind, str):           # also Peaking and low_shelf
            kind = kind.lower().replace('_', '')
        found.append({'freq_hz': _positive(band['freq_hz'], f'{at}.freq_hz'),
                      'gain_db': _number(band['gain_db'], f'{at}.gain_db'),
                      'q': _positive(band.get('q', math.sqrt(0.5)), f'{at}.q'),
                      'kind': _choice(kind, f'{at}.kind', BAND_KINDS)})
    return found


def _crossover_value(key, value, name):
    if key in _SWITCHES:
        return _bool(value, name)
    if key == 'sub_enclosure':
        return _choice(value, name, ENCLOSURES)
    if value is None:
        return None
    # The frequencies of the guards can be anything: rules 3 and 4 judge them as soon as they matter.
    return (_positive if key in ('mains_highpass_hz', 'sub_lowpass_hz') else _number)(value, name)


def _restart(value, name):
    if not isinstance(value, str) or len(value) > MAX_NAME:
        raise AgentPolicyError(f'{name}: must be a short text such as "no"')
    return value.strip().lower()


# ---- state ---------------------------------------------------------------------------------------
def default_state():
    """A safe state: full-range mains, sealed subwoofer, no EQ, all limiters at -1 dBFS and nothing playing."""
    return {'scene_name': 'default', 'playback_active': False, 'playback': dict(_NO_PLAYBACK),
            'eq_bands': {channel: [] for channel in CHANNELS}, 'crossover': dict(_DEFAULT_CROSSOVER),
            'limiters': {channel: {'enabled': True, 'ceiling_dbfs': -1.0} for channel in CHANNELS},
            'sub_delay_ms': 0.0, 'mains_delay_ms': 0.0, 'sub_invert': False, 'zone_gains_db': {},
            'systemd': dict(_DEFAULT_SYSTEMD)}


def _playback(value, name, active):
    found = dict(_NO_PLAYBACK)
    for key, item in _object(value, name, found).items():
        if item is not None:
            if not active:
                raise AgentPolicyError(f'{name}.{key}: must be null while playback_active is false')
            found[key] = {'source': _name, 'zone': _zone}.get(key, _number)(item, f'{name}.{key}')
    if active and found['duration_min'] is None:
        found['duration_min'] = PLAY_CAP_MIN            # unknown, so the longest
    return found


def normalize_state(state=None):
    """A complete new state from a partial one. What is missing comes from ``default_state()``.

    Malformed values raise AgentPolicyError. Unsafe ones do not: ask ``state_violations`` for them.
    """
    found = default_state()
    if state is None:
        return found
    _object(state, 'state', found)
    if 'scene_name' in state:
        found['scene_name'] = _name(state['scene_name'], 'state.scene_name')
    for key in ('playback_active', 'sub_invert'):
        if key in state:
            found[key] = _bool(state[key], f'state.{key}')
    for key in ('sub_delay_ms', 'mains_delay_ms'):
        if key in state:
            found[key] = _number(state[key], f'state.{key}')
    found['playback'] = _playback(state.get('playback', {}), 'state.playback', found['playback_active'])
    for channel, bands in _object(state.get('eq_bands', {}), 'state.eq_bands', CHANNELS).items():
        found['eq_bands'][channel] = _bands(bands, f'state.eq_bands.{channel}')
    for key, value in _object(state.get('crossover', {}), 'state.crossover', _DEFAULT_CROSSOVER).items():
        found['crossover'][key] = _crossover_value(key, value, f'state.crossover.{key}')
    for channel, limiter in _object(state.get('limiters', {}), 'state.limiters', CHANNELS).items():
        found['limiters'][channel].update(_limiter(limiter, f'state.limiters.{channel}'))
    found['zone_gains_db'] = _zone_gains(state.get('zone_gains_db', {}), 'state.zone_gains_db')
    systemd = _object(state.get('systemd', {}), 'state.systemd', _DEFAULT_SYSTEMD)
    found['systemd'].update(_systemd(systemd, 'state.systemd'))
    return found


def _limiter(value, name):
    _object(value, name, ('enabled', 'ceiling_dbfs'))
    if not value:
        raise AgentPolicyError(f'{name}: needs enabled or ceiling_dbfs')
    return {key: (_bool if key == 'enabled' else _number)(value[key], f'{name}.{key}')
            for key in ('enabled', 'ceiling_dbfs') if key in value}


def _zone_gains(value, name):
    if len(_object(value, name)) > MAX_ZONES:
        raise AgentPolicyError(f'{name}: must have at most {MAX_ZONES} zones')
    return {_zone(zone, name): _number(gain, f'{name}.{zone}') for zone, gain in value.items()}


def _systemd(value, name):
    readers = {'service': _name, 'restart': _restart, 'play_cap_min': _number}
    return {key: read(value[key], f'{name}.{key}') for key, read in readers.items() if key in value}


# ---- hard limits ---------------------------------------------------------------------------------
def _violation(rule, code, field, value, limit, message):
    return {'invariant': rule, 'code': code, 'field': field, 'requested': value, 'limit': limit, 'message': message}


def subsonic_floor_hz(port_tune_hz):
    """The lowest subsonic high-pass for a port tuning: 0.75 of it, but at least 18 Hz."""
    tuning = _positive(port_tune_hz, 'port_tune_hz')
    return max(SUBSONIC_MIN_HZ, round(SUBSONIC_RATIO * tuning, 9))      # 0.75 * 33.3 is not exactly 24.975


def _tweeter_problem(crossover):
    """(field, value, text) if the high-pass does not protect a tweeter, or else None."""
    corner = crossover['tweeter_highpass_hz']
    if not crossover['tweeter_highpass_enabled']:
        return 'crossover.tweeter_highpass_enabled', False, 'it is disabled'
    if corner is None:
        return 'crossover.tweeter_highpass_hz', None, 'it is missing'
    if corner < TWEETER_HIGHPASS_MIN_HZ:
        return 'crossover.tweeter_highpass_hz', corner, f'it is at {corner:.10g} Hz'
    return None


def _subsonic_problem(crossover):
    """(field, value, limit, text) if a ported subwoofer is not protected, or else None."""
    tuning, corner = crossover['port_tune_hz'], crossover['subsonic_highpass_hz']
    if tuning is None or tuning <= 0:
        return ('crossover.port_tune_hz', tuning, '> 0 Hz', 'the port tuning is '
                + ('missing' if tuning is None else 'not above 0 Hz'))
    floor = subsonic_floor_hz(tuning)
    limit = f'>= {floor:.10g} Hz'
    if not crossover['subsonic_highpass_enabled']:
        return 'crossover.subsonic_highpass_enabled', False, limit, 'it is disabled'
    if corner is None:
        return 'crossover.subsonic_highpass_hz', None, limit, 'it is missing'
    if corner < floor:
        return 'crossover.subsonic_highpass_hz', corner, limit, f'it is at {corner:.10g} Hz'
    return None


def _judge(state):
    """The violations of a normalized state."""
    found = []

    def gain(field, value):
        if value is not None and value > MAX_GAIN_DB:
            found.append(_violation(1, 'POSITIVE_GAIN', field, value, '<= 0 dB',
                                    f'{field} is {value:+.10g} dB. Only cuts are allowed, 0 dB at most.'))

    def minutes(field, value):
        if value is not None and not 0 < value <= PLAY_CAP_MIN:
            found.append(_violation(8, 'PLAY_CAP', field, value, f'> 0 and <= {PLAY_CAP_MIN:g} min',
                                    f'{field} is {value:.10g} min. It must be above 0 and at most '
                                    f'{PLAY_CAP_MIN:g} min.'))

    for channel, bands in state['eq_bands'].items():
        for index, band in enumerate(bands):
            gain(f'eq_bands.{channel}[{index}].gain_db', band['gain_db'])
    for zone, value in state['zone_gains_db'].items():
        gain(f'zone_gains_db.{zone}', value)
    gain('playback.volume_dbfs', state['playback']['volume_dbfs'])

    low, high = LIMITER_DBFS
    for channel, limiter in state['limiters'].items():
        field, ceiling = f'limiters.{channel}', limiter['ceiling_dbfs']
        if not limiter['enabled']:
            found.append(_violation(2, 'LIMITER_DISABLED', f'{field}.enabled', False, 'enabled',
                                    f'The limiter of {channel} is disabled. Every limiter stays on.'))
        if not low <= ceiling <= high:
            found.append(_violation(2, 'LIMITER_RANGE', f'{field}.ceiling_dbfs', ceiling, f'{low} to {high} dBFS',
                                    f'The limiter ceiling of {channel} is {ceiling:.10g} dBFS. It must be from {low} '
                                    f'to {high} dBFS.'))

    crossover = state['crossover']
    problem = _tweeter_problem(crossover) if crossover['biamp_enabled'] else None
    if problem:
        found.append(_violation(3, 'TWEETER_HIGHPASS_UNSAFE', *problem[:2], f'>= {TWEETER_HIGHPASS_MIN_HZ:g} Hz',
                                f'Bi-amping needs the tweeter high-pass at {TWEETER_HIGHPASS_MIN_HZ:g} Hz or above, '
                                f'but {problem[2]}.'))
    problem = _subsonic_problem(crossover) if crossover['sub_enclosure'] == 'ported' else None
    if problem:
        found.append(_violation(4, 'SUBSONIC_HIGHPASS_UNSAFE', *problem[:3],
                                f'A ported subwoofer needs a subsonic high-pass at {SUBSONIC_MIN_HZ:g} Hz or above and '
                                f'at {SUBSONIC_RATIO:g} of the port tuning or above, but {problem[3]}.'))

    for field in ('sub_delay_ms', 'mains_delay_ms'):
        if not DELAY_MS[0] <= state[field] <= DELAY_MS[1]:
            found.append(_violation(5, 'DELAY_RANGE', field, state[field], f'{DELAY_MS[0]:g} to {DELAY_MS[1]:g} ms',
                                    f'{field} is {state[field]:.10g} ms. It must be from {DELAY_MS[0]:g} to '
                                    f'{DELAY_MS[1]:g} ms.'))
    minutes('playback.duration_min', state['playback']['duration_min'])
    minutes('systemd.play_cap_min', state['systemd']['play_cap_min'])
    restart = state['systemd']['restart']
    if restart != 'no':
        found.append(_violation(9, 'RESTART_POLICY', 'systemd.restart', restart, 'no',
                                f'Restart is {_quote(restart)}. It must be no, so that sound never comes back on its '
                                'own.'))
    return found


def state_violations(state):
    """All hard limits that a state breaks, as a list that is empty for a safe one."""
    return _judge(normalize_state(state))


# ---- actions -------------------------------------------------------------------------------------
class _Clamps:
    """Moves numbers to their limits if that is allowed, and keeps a record."""

    def __init__(self, enabled):
        self.enabled, self.found = enabled, []

    def __call__(self, field, value, low, high, reason):
        moved = value
        if low is not None and value < low:
            moved = low
        if high is not None and value > high:
            moved = high
        if not self.enabled or moved == value:
            return value
        self.found.append({'field': field, 'requested': value, 'clamped': moved, 'reason': reason})
        return moved


# For every type: read(action, clamp) gives the checked parameters, apply(state, values) changes the state, and
# undo(before, after, values) gives the parameters of the same type that lead back.
def _read_eq(action, clamp):
    _object(action, 'set_eq_bands', ('type',), ('channel', 'bands'))
    return {'channel': _choice(action['channel'], 'set_eq_bands.channel', CHANNELS),
            'bands': _bands(action['bands'], 'set_eq_bands.bands')}


def _apply_eq(state, values):
    state['eq_bands'][values['channel']] = copy.deepcopy(values['bands'])


def _undo_eq(before, after, values):
    return {'channel': values['channel'], 'bands': before['eq_bands'][values['channel']]}


def _read_crossover(action, clamp):
    _object(action, 'set_crossover', ('type', *_DEFAULT_CROSSOVER))
    values = {key: _crossover_value(key, action[key], f'set_crossover.{key}')
              for key in _DEFAULT_CROSSOVER if key in action}
    if not values:
        raise AgentPolicyError(f"set_crossover: needs at least one of {', '.join(_DEFAULT_CROSSOVER)}")
    return values


def _apply_crossover(state, values):
    state['crossover'].update(values)


def _changed(before, after):
    """The old values of all keys of one flat dict that are different now."""
    return {key: value for key, value in before.items() if after[key] != value}


def _undo_crossover(before, after, values):
    return _changed(before['crossover'], after['crossover'])


def _clamp_limiter(limiter, name, clamp):
    if 'ceiling_dbfs' in limiter and limiter.get('enabled', True):
        limiter['ceiling_dbfs'] = clamp(f'{name}.ceiling_dbfs', limiter['ceiling_dbfs'], *LIMITER_DBFS,
                                        'limiter ceilings are from -12.0 to -0.1 dBFS')
    return limiter


def _read_limiter(action, clamp):
    name = 'set_limiter'
    if 'channels' in action:
        _object(action, name, ('type', 'channels'))
        channels = _object(action['channels'], f'{name}.channels', CHANNELS)
        if not channels:
            raise AgentPolicyError(f'{name}.channels: must not be empty')
        return {'channels': {key: _clamp_limiter(_limiter(value, f'{name}.channels.{key}'), f'{name}.channels.{key}',
                                                 clamp) for key, value in channels.items()}}
    _object(action, name, ('type', 'enabled', 'ceiling_dbfs'), ('channel',))
    channel = _choice(action['channel'], f'{name}.channel', CHANNELS)
    limiter = _limiter({key: action[key] for key in ('enabled', 'ceiling_dbfs') if key in action}, name)
    return {'channel': channel, **_clamp_limiter(limiter, name, clamp)}


def _limiter_channels(values):
    if 'channels' in values:
        return values['channels']
    return {values['channel']: {key: value for key, value in values.items() if key != 'channel'}}


def _apply_limiter(state, values):
    for channel, limiter in _limiter_channels(values).items():
        state['limiters'][channel].update(limiter)


def _undo_limiter(before, after, values):
    old = {channel: dict(before['limiters'][channel]) for channel in _limiter_channels(values)}
    return {'channels': old} if 'channels' in values else {'channel': values['channel'], **old[values['channel']]}


def _read_delay(action, clamp):
    name, reason = 'set_sub_delay', 'alignment delays are at most 20 ms'
    _object(action, name, ('type', 'mains_delay_ms', 'invert'), ('delay_ms',))
    values = {key: clamp(f'{name}.{key}', _number(action[key], f'{name}.{key}'), None, DELAY_MS[1], reason)
              for key in ('delay_ms', 'mains_delay_ms') if key in action}
    if 'invert' in action:
        values['invert'] = _bool(action['invert'], f'{name}.invert')
    return values


_DELAY_FIELDS = {'delay_ms': 'sub_delay_ms', 'mains_delay_ms': 'mains_delay_ms', 'invert': 'sub_invert'}


def _apply_delay(state, values):
    state.update({_DELAY_FIELDS[key]: value for key, value in values.items()})


def _undo_delay(before, after, values):
    return {key: before[_DELAY_FIELDS[key]] for key in values}


def _read_zone(action, clamp):
    name = 'set_zone_gain'
    _object(action, name, ('type', 'zone', 'channel', 'gain_db', 'clear'))
    if ('zone' in action) == ('channel' in action):
        raise AgentPolicyError(f'{name}.zone: needs either zone or channel')
    key = 'zone' if 'zone' in action else 'channel'
    values = {'zone': _zone(action[key], f'{name}.{key}')}
    if _bool(action.get('clear', False), f'{name}.clear'):
        if 'gain_db' in action:
            raise AgentPolicyError(f'{name}.gain_db: must not be there with clear')
        return {**values, 'clear': True}
    if 'gain_db' not in action:
        raise AgentPolicyError(f'{name}.gain_db: is required')
    return {**values, 'gain_db': _number(action['gain_db'], f'{name}.gain_db')}


def _set_gains(state, gains, cleared=()):
    zones = state['zone_gains_db']
    for zone in cleared:
        zones.pop(zone, None)
    zones.update(gains)
    if len(zones) > MAX_ZONES:
        raise AgentPolicyError(f'zone_gains_db: must have at most {MAX_ZONES} zones')


def _apply_zone(state, values):
    if 'clear' in values:
        _set_gains(state, {}, (values['zone'],))
    else:
        _set_gains(state, {values['zone']: values['gain_db']})


def _undo_zone(before, after, values):
    zone, gains = values['zone'], before['zone_gains_db']
    return {'zone': zone, 'gain_db': gains[zone]} if zone in gains else {'zone': zone, 'clear': True}


def _read_playback(action, clamp):
    name = 'start_playback'
    if not _bool(action.get('active', True), f'{name}.active'):
        _object(action, name, ('type', 'active'))
        return {'active': False}
    _object(action, name, ('type', 'active', 'source', 'zone', 'volume_dbfs'), ('duration_min',))
    values = {'duration_min': clamp(f'{name}.duration_min', _number(action['duration_min'], f'{name}.duration_min'),
                                    None, PLAY_CAP_MIN, 'playback lasts at most 240 min')}
    for key, read in (('source', _name), ('zone', _zone), ('volume_dbfs', _number)):
        if key in action:
            values[key] = read(action[key], f'{name}.{key}')
    return values


def _apply_playback(state, values):
    state['playback_active'] = values.get('active', True)
    state['playback'] = {key: values.get(key) for key in _NO_PLAYBACK}


def _undo_playback(before, after, values):
    if not before['playback_active']:
        return {'active': False}
    return {key: value for key, value in before['playback'].items() if value is not None}


def _read_sweep(action, clamp):
    name = 'run_sweep'
    _object(action, name, ('type', 'start_hz', 'end_hz', 'channel'), ('level_dbfs',))
    values = {'level_dbfs': clamp(f'{name}.level_dbfs', _number(action['level_dbfs'], f'{name}.level_dbfs'), None,
                                  SWEEP_CEILING_DBFS, 'measurement sweeps are at most at -12 dBFS')}
    for key in ('start_hz', 'end_hz'):
        if key in action:
            values[key] = _positive(action[key], f'{name}.{key}')
    if values.get('start_hz', 0.0) >= values.get('end_hz', math.inf):
        raise AgentPolicyError(f'{name}.end_hz: must be above start_hz')
    if 'channel' in action:
        values['channel'] = _choice(action['channel'], f'{name}.channel', TONE_CHANNELS)
    return values


def _read_identify(action, clamp):
    name = 'run_identify'
    _object(action, name, ('type',), ('level_dbfs', 'channel'))
    return {'level_dbfs': clamp(f'{name}.level_dbfs', _number(action['level_dbfs'], f'{name}.level_dbfs'), None,
                                IDENTIFY_CEILING_DBFS, 'identify tones are at most at -20 dBFS'),
            'channel': _choice(action['channel'], f'{name}.channel', TONE_CHANNELS)}


def _judge_tone(kind, values, state):
    """(violations, warnings) of a sweep or an identify tone, which are not part of the state."""
    found, warnings, level = [], [], values['level_dbfs']
    code, unprotected, rule, ceiling, what = (
        ('SWEEP_TOO_LOUD', 'SWEEP_TWEETER_UNPROTECTED', 7, SWEEP_CEILING_DBFS, 'A measurement sweep')
        if kind == 'run_sweep' else
        ('IDENTIFY_TOO_LOUD', 'IDENTIFY_TWEETER_UNPROTECTED', 6, IDENTIFY_CEILING_DBFS, 'An identify tone'))
    if level > ceiling:
        found.append(_violation(rule, code, f'{kind}.level_dbfs', level, f'<= {ceiling:g} dBFS',
                                f'{what} at {level:.10g} dBFS is too loud. {ceiling:g} dBFS is the most.'))
    channel = values.get('channel', '')
    problem = _tweeter_problem(state['crossover']) if 'tweeter' in channel else None
    if problem:
        found.append(_violation(rule, unprotected, *problem[:2], f'>= {TWEETER_HIGHPASS_MIN_HZ:g} Hz',
                                f'{what} on {channel} needs the tweeter high-pass at {TWEETER_HIGHPASS_MIN_HZ:g} Hz or '
                                f'above, but {problem[2]}.'))
    if not channel and _tweeter_problem(state['crossover']):
        warnings.append('The sweep names no channel, so its tweeter high-pass was not judged. Name the channel, and '
                        'never play it on a tweeter without a safe high-pass.')
    return found, warnings


def _read_scene(action, clamp):
    name = 'switch_scene'
    _object(action, name, ('type', *_SCENE_CROSSOVER, 'zone_gains_db', 'clear_zones', 'limiter_ceilings_dbfs',
                           'sub_delay_ms'), ('scene_name',))
    values = {'scene_name': _name(action['scene_name'], f'{name}.scene_name')}
    for key in _SCENE_CROSSOVER:
        if key in action:
            values[key] = _crossover_value(key, action[key], f'{name}.{key}')
    if 'zone_gains_db' in action:
        values['zone_gains_db'] = _zone_gains(action['zone_gains_db'], f'{name}.zone_gains_db')
    if 'clear_zones' in action:
        zones = action['clear_zones']
        if not isinstance(zones, (list, tuple)) or len(zones) > MAX_ZONES:
            raise AgentPolicyError(f'{name}.clear_zones: must be a list of at most {MAX_ZONES} zones')
        values['clear_zones'] = [_zone(zone, f'{name}.clear_zones') for zone in zones]
    if 'limiter_ceilings_dbfs' in action:
        ceilings = _object(action['limiter_ceilings_dbfs'], f'{name}.limiter_ceilings_dbfs', CHANNELS)
        values['limiter_ceilings_dbfs'] = {
            key: _number(value, f'{name}.limiter_ceilings_dbfs.{key}') for key, value in ceilings.items()}
    if 'sub_delay_ms' in action:
        values['sub_delay_ms'] = _number(action['sub_delay_ms'], f'{name}.sub_delay_ms')
    return values


def _apply_scene(state, values):
    state['scene_name'] = values['scene_name']
    state['crossover'].update({key: values[key] for key in _SCENE_CROSSOVER if key in values})
    _set_gains(state, values.get('zone_gains_db', {}), values.get('clear_zones', ()))
    for channel, ceiling in values.get('limiter_ceilings_dbfs', {}).items():
        state['limiters'][channel]['ceiling_dbfs'] = ceiling
    state['sub_delay_ms'] = values.get('sub_delay_ms', state['sub_delay_ms'])


def _undo_scene(before, after, values):
    """One action for everything, as single ones could pass through an unsafe state."""
    old = {'scene_name': before['scene_name'], **_changed(before['crossover'], after['crossover'])}
    gains, now = before['zone_gains_db'], after['zone_gains_db']
    changed = {zone: gain for zone, gain in gains.items() if now.get(zone) != gain}
    ceilings = {channel: limiter['ceiling_dbfs'] for channel, limiter in before['limiters'].items()
                if after['limiters'][channel] != limiter}
    for key, value in (('zone_gains_db', changed), ('clear_zones', [zone for zone in now if zone not in gains]),
                       ('limiter_ceilings_dbfs', ceilings)):
        if value:
            old[key] = value
    if after['sub_delay_ms'] != before['sub_delay_ms']:
        old['sub_delay_ms'] = before['sub_delay_ms']
    return old


def _read_systemd(action, clamp):
    _object(action, 'set_systemd_policy', ('type', 'service', 'play_cap_min'), ('restart',))
    return _systemd(action, 'set_systemd_policy')


def _apply_systemd(state, values):
    state['systemd'].update(values)


def _undo_systemd(before, after, values):
    return {key: before['systemd'][key] for key in values}


_ACTIONS = {
    'set_eq_bands': (_read_eq, _apply_eq, _undo_eq),
    'set_crossover': (_read_crossover, _apply_crossover, _undo_crossover),
    'set_limiter': (_read_limiter, _apply_limiter, _undo_limiter),
    'set_sub_delay': (_read_delay, _apply_delay, _undo_delay),
    'set_zone_gain': (_read_zone, _apply_zone, _undo_zone),
    'start_playback': (_read_playback, _apply_playback, _undo_playback),
    'run_sweep': (_read_sweep, None, None),
    'run_identify': (_read_identify, None, None),
    'switch_scene': (_read_scene, _apply_scene, _undo_scene),
    'set_systemd_policy': (_read_systemd, _apply_systemd, _undo_systemd)}
ACTION_TYPES = tuple(_ACTIONS)


# ---- simulation ----------------------------------------------------------------------------------
def _flat(value, path=''):
    """All leaves of nested dicts by path. A list of bands is one leaf."""
    if not isinstance(value, dict):
        return {path: value}
    found = {}
    for key, item in value.items():
        found.update(_flat(item, f'{path}.{key}' if path else key))
    return found


def _diff(before, after):
    """{path: {'before', 'after'}}. None stands for a zone that has no trim, too."""
    old, new = _flat(before), _flat(after)
    return {path: {'before': copy.deepcopy(old.get(path)), 'after': copy.deepcopy(new.get(path))}
            for path in {**old, **new} if old.get(path) != new.get(path) or (path in old) != (path in new)}


def _step(number, state, action, clamp_safe):
    """(report, state after it, undo action or None). The given state stays as it is."""
    where = f'actions[{number - 1}]'
    clamps = _Clamps(clamp_safe)
    try:
        _object(action, 'action', None, ('type',))
        kind = _choice(action['type'], 'type', ACTION_TYPES)
        read, apply, undo = _ACTIONS[kind]
        values, after = read(action, clamps), copy.deepcopy(state)
        if apply:
            apply(after, values)
    except AgentPolicyError as error:
        raise AgentPolicyError(f'{where}: {error}') from None
    violations, warnings = (_judge(after), []) if apply else _judge_tone(kind, values, state)
    verdict = BLOCK_HARD_SAFETY if violations else CLAMP_AND_ALLOW if clamps.found else ALLOW_DIRECT
    back = {'type': kind, **copy.deepcopy(undo(state, after, values))} if undo and after != state else None
    return ({'step': number, 'type': kind, 'verdict': verdict, 'transient': apply is None,
             'effective_action': None if violations else {'type': kind, **values},
             'violations': [{'step': number, **item} for item in violations],
             'clamps': [{'step': number, **item} for item in clamps.found], 'warnings': warnings}, after, back)


def simulate_action_batch(initial_state, actions, clamp_safe=False):
    """Judge a list of actions on a state, one after the other, and plan the way back.

    ``initial_state`` can be partial or None, see ``normalize_state``. Neither argument is changed. ``after_state`` and
    ``final_state`` are the same: the state after the batch, or the initial one if the batch is blocked. Malformed
    input raises AgentPolicyError.
    """
    _bool(clamp_safe, 'clamp_safe')
    initial = normalize_state(initial_state)
    if not isinstance(actions, (list, tuple)):
        raise AgentPolicyError(f'actions: must be a list, not {type(actions).__name__}')
    if len(actions) > MAX_ACTIONS:
        raise AgentPolicyError(f'actions: must be at most {MAX_ACTIONS}')

    violations = [{'step': None, **item, 'message': 'Before the first step: ' + item['message']}
                  for item in _judge(initial)]
    state, steps, rollback, unsafe_start = initial, [], [], bool(violations)
    for number, action in enumerate(actions, 1):
        report, after, back = _step(number, state, action, clamp_safe)
        if unsafe_start:
            continue                                    # only look for malformed actions
        steps.append(report)
        violations += report['violations']
        if not report['violations']:
            state = after
            if back:
                rollback.insert(0, back)

    clamps = [item for step in steps for item in step['clamps']]
    verdict = BLOCK_HARD_SAFETY if violations else CLAMP_AND_ALLOW if clamps else ALLOW_DIRECT
    if violations:
        state, rollback, clamps, effective = initial, [], [], []
    else:
        effective = [step['effective_action'] for step in steps]
    return copy.deepcopy({
        'schema_version': SCHEMA_VERSION, 'kind': KIND, 'applied': False, 'live_sound_changed': False,
        'ok': not violations, 'verdict': verdict, 'clamp_safe': clamp_safe, 'initial_state': initial,
        'after_state': state, 'final_state': state, 'steps': steps, 'violations': violations, 'clamps': clamps,
        'warnings': [text for step in steps for text in step['warnings']], 'effective_actions': effective,
        'transient_actions': [item for item in effective if _ACTIONS[item['type']][1] is None],
        'rollback_actions': rollback, 'diff': _diff(initial, state), 'safety_note': SAFETY_NOTE})


def evaluate_action(state, action, clamp_safe=False):
    """Judge one action. The result is that of a batch with one step."""
    return simulate_action_batch(state, [action], clamp_safe)


# ---- presets -------------------------------------------------------------------------------------
_BIAMP = {'biamp_enabled': True, 'tweeter_highpass_hz': 1800.0, 'tweeter_highpass_enabled': True}
PRESETS = {
    'direct_eq_scene_switch': {
        'description': 'Cut-only EQ and a scene switch', 'expected_verdict': ALLOW_DIRECT, 'clamp_safe': False,
        'initial_state': {}, 'actions': [
            {'type': 'set_eq_bands', 'channel': 'mains', 'bands': [
                {'freq_hz': 63.0, 'gain_db': -4.5, 'q': 4.0, 'kind': 'peaking'},
                {'freq_hz': 8000.0, 'gain_db': -1.5, 'q': 0.7, 'kind': 'highshelf'}]},
            {'type': 'switch_scene', 'scene_name': 'workshop', 'zone_gains_db': {'garage': -6.0},
             'limiter_ceilings_dbfs': {'sub': -3.0}}]},
    'safe_21_sweep_identify': {
        'description': 'Quiet 2.1 measurement sweep and identify tones', 'expected_verdict': ALLOW_DIRECT,
        'clamp_safe': False,
        'initial_state': {'crossover': {'mains_highpass_hz': 80.0, 'sub_lowpass_hz': 80.0}}, 'actions': [
            {'type': 'run_identify', 'channel': 'mains_l', 'level_dbfs': -24.0},
            {'type': 'run_identify', 'channel': 'sub', 'level_dbfs': -24.0},
            {'type': 'run_sweep', 'channel': 'mains', 'level_dbfs': -18.0, 'start_hz': 20.0, 'end_hz': 20000.0}]},
    'biamp_multistep_tuning': {
        'description': 'Bi-amp tuning with a safe tweeter high-pass', 'expected_verdict': ALLOW_DIRECT,
        'clamp_safe': False, 'initial_state': {}, 'actions': [
            {'type': 'set_crossover', **_BIAMP, 'mains_highpass_hz': 80.0, 'sub_lowpass_hz': 80.0},
            {'type': 'set_limiter', 'channels': {'tweeter_l': {'enabled': True, 'ceiling_dbfs': -6.0},
                                                 'tweeter_r': {'enabled': True, 'ceiling_dbfs': -6.0}}},
            {'type': 'set_eq_bands', 'channel': 'woofer_l', 'bands': [
                {'freq_hz': 120.0, 'gain_db': -3.0, 'q': 2.0, 'kind': 'peaking'}]},
            {'type': 'set_sub_delay', 'delay_ms': 4.2, 'invert': True}]},
    'safe_clamp_play_duration': {
        'description': '300 min of playback and a -15 dBFS limiter, clamped', 'expected_verdict': CLAMP_AND_ALLOW,
        'clamp_safe': True, 'initial_state': {}, 'actions': [
            {'type': 'set_limiter', 'channel': 'mains', 'enabled': True, 'ceiling_dbfs': -15.0},
            {'type': 'start_playback', 'duration_min': 300.0, 'source': 'radio', 'zone': 'garage',
             'volume_dbfs': -20.0}]},
    'blocked_positive_eq_boost': {
        'description': '+3.5 dB of EQ at 60 Hz', 'expected_verdict': BLOCK_HARD_SAFETY, 'clamp_safe': False,
        'initial_state': {}, 'actions': [
            {'type': 'set_eq_bands', 'channel': 'sub', 'bands': [
                {'freq_hz': 60.0, 'gain_db': 3.5, 'q': 1.4, 'kind': 'peaking'}]}]},
    'blocked_biamp_tweeter_hpf_drop': {
        'description': 'Bi-amping after the tweeter high-pass went to 500 Hz', 'expected_verdict': BLOCK_HARD_SAFETY,
        'clamp_safe': False, 'initial_state': {'crossover': {'tweeter_highpass_hz': 1800.0}}, 'actions': [
            {'type': 'set_crossover', 'tweeter_highpass_hz': 500.0},
            {'type': 'switch_scene', 'scene_name': 'biamp', 'biamp_enabled': True},
            {'type': 'run_identify', 'channel': 'tweeter_l', 'level_dbfs': -30.0}]},
    'blocked_hot_sweep_and_identify': {
        'description': 'Sweep at -6 dBFS and identify at -15 dBFS', 'expected_verdict': BLOCK_HARD_SAFETY,
        'clamp_safe': False, 'initial_state': {}, 'actions': [
            {'type': 'run_sweep', 'channel': 'mains', 'level_dbfs': -6.0},
            {'type': 'run_identify', 'channel': 'mains_r', 'level_dbfs': -15.0}]},
    'blocked_systemd_restart_and_playcap': {
        'description': 'Restart=always and 6 hours of playback', 'expected_verdict': BLOCK_HARD_SAFETY,
        'clamp_safe': False, 'initial_state': {}, 'actions': [
            {'type': 'set_systemd_policy', 'restart': 'always', 'play_cap_min': 360.0},
            {'type': 'start_playback', 'duration_min': 360.0}]}}


def list_presets():
    """All presets by name, as a copy."""
    return copy.deepcopy(PRESETS)


def evaluate_preset(name, clamp_safe=False):
    """The result of one preset with its name in it. ``clamp_safe`` can only add clamping to that of the preset."""
    preset = PRESETS[_choice(name, 'preset', PRESETS)]
    _bool(clamp_safe, 'clamp_safe')
    return {'preset': name, **simulate_action_batch(preset['initial_state'], preset['actions'],
                                                    clamp_safe or preset['clamp_safe'])}


# ---- input ---------------------------------------------------------------------------------------
def _check_depth(text):
    """Refuse deep nesting before the parser, which would recurse into it."""
    depth = 0
    for token in re.finditer(r'"(?:[^"\\]|\\.)*+"?|[\[{]|[\]}]', text, re.DOTALL):
        if token[0] in '[{':
            depth += 1
            if depth > MAX_DEPTH:
                raise AgentPolicyError(f'input: is nested deeper than {MAX_DEPTH} levels')
        elif token[0] in ']}':
            depth -= 1


def _unique(pairs):
    found = {}
    for key, value in pairs:
        if key in found:
            raise AgentPolicyError(f'input: has the field {_quote(key)} twice')
        found[key] = value
    return found


def _no_constant(name):
    raise AgentPolicyError(f'input: {name} is not a finite number')


def parse_request(data):
    """(initial_state, actions, clamp_safe) from the bytes or text of a JSON request."""
    if isinstance(data, str):
        data = data.encode('utf-8', 'surrogatepass')
    if len(data) > MAX_INPUT_BYTES:
        raise AgentPolicyError(f'input: is larger than {MAX_INPUT_BYTES} bytes')
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        raise AgentPolicyError('input: is not UTF-8') from None
    _check_depth(text)
    try:
        request = json.loads(text, object_pairs_hook=_unique, parse_constant=_no_constant)
    except AgentPolicyError:
        raise
    except ValueError as error:                         # also an integer with too many digits
        raise AgentPolicyError(f'input: is not valid JSON: {error}') from None
    _object(request, 'input', ('initial_state', 'clamp_safe'), ('actions',))
    # Null is not the same as a state that was left out: it could be a failed readback.
    return (_object(request.get('initial_state', {}), 'initial_state'), request['actions'],
            _bool(request.get('clamp_safe', False), 'clamp_safe'))


def _read_input(path):
    try:
        if path == '-':
            if sys.stdin is None:
                raise AgentPolicyError('input: stdin is closed')
            return sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        with open(path, 'rb') as source:
            return source.read(MAX_INPUT_BYTES + 1)
    except (OSError, ValueError) as error:              # ValueError for a path with a null byte
        if isinstance(error, AgentPolicyError):
            raise
        reason = getattr(error, 'strerror', None) or str(error)
        raise AgentPolicyError(f'input: cannot read {_quote(path)}: {reason}') from None


# ---- command line --------------------------------------------------------------------------------
def _presets_text():
    return '\n'.join(['Presets:', *(f"  {name:<36} {item['expected_verdict']:<18} {item['description']}"
                                    for name, item in PRESETS.items())])


def _value(value):
    return json.dumps(value, allow_nan=False)


def _clamp_text(item):
    return f"{item['field']} {item['requested']:.10g} -> {item['clamped']:.10g}: {item['reason']}"


def _report_text(result):
    title = f" ({result['preset']})" if 'preset' in result else ''
    lines = [f"Agent policy: {result['verdict']}{title}", 'Steps:']
    for step in result['steps']:
        lines.append(f"  {step['step']}. [{step['verdict']}] {step['type']}")
        lines += [f'       {_clamp_text(item)}' for item in step['clamps']]
        lines += [f"       {item['code']} (rule {item['invariant']}): {item['message']}" for item in step['violations']]
        lines += [f'       Warning: {text}' for text in step['warnings']]
    lines += [f"  {item['code']} (rule {item['invariant']}): {item['message']}" for item in result['violations']
              if item['step'] is None]
    if not result['steps'] and result['ok']:
        lines.append('  none')
    if result['ok']:
        lines += ['Changes:', *([f"  {path}: {_value(item['before'])} -> {_value(item['after'])}"
                                for path, item in result['diff'].items()] or ['  none']),
                  'Rollback:', *([f'  {number}. {_value(item)}'
                                 for number, item in enumerate(result['rollback_actions'], 1)] or ['  none'])]
    else:
        lines.append('The whole batch is rejected. Nothing of it may be applied.')
    return '\n'.join([*lines, result['safety_note']])


def _cell(text):
    """A text for a cell of a Markdown table."""
    return text.replace('\\', '\\\\').replace('|', '\\|').replace('`', '\\`').replace('<', '&lt;')


def _report_markdown(result):
    lines = [f"## Agent policy: {result['verdict']}", '']
    if 'preset' in result:
        lines += [f"Preset: `{result['preset']}`", '']
    lines += ['| Step | Action | Verdict | Details |', '| --- | --- | --- | --- |']
    lines += [f"| 0 | initial state | {BLOCK_HARD_SAFETY} | {_cell(item['code'] + ': ' + item['message'])} |"
              for item in result['violations'] if item['step'] is None]
    for step in result['steps']:
        details = [*map(_clamp_text, step['clamps']),
                   *(f"{item['code']}: {item['message']}" for item in step['violations']), *step['warnings']]
        lines.append(f"| {step['step']} | {step['type']} | {step['verdict']} | {_cell(' '.join(details)) or '-'} |")
    if result['diff']:
        lines += ['', '### Changes', '', '| Field | Before | After |', '| --- | --- | --- |']
        lines += [f"| {_cell(path)} | {_cell(_value(item['before']))} | {_cell(_value(item['after']))} |"
                  for path, item in result['diff'].items()]
    if result['rollback_actions']:
        lines += ['', '### Rollback', '', '```json', json.dumps(result['rollback_actions'], indent=2, allow_nan=False),
                  '```']
    if not result['ok']:
        lines += ['', 'The whole batch is rejected. Nothing of it may be applied.']
    return '\n'.join([*lines, '', result['safety_note']])


def _emit(text):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    encoding = getattr(sys.stdout, 'encoding', None) or 'utf-8'
    text = text.encode(encoding, 'backslashreplace').decode(encoding)
    try:
        print(text, flush=True)                     # does nothing if sys.stdout is None, as with a closed stdout
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, sys.stdout.fileno())
        os.close(sink)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.agent_policy_engine', allow_abbrev=False,
        description='Judge a batch of agent actions against the hard safety limits and plan its rollback. Read-only.',
        epilog='Exit status: 0 allowed, also with clamps; 1 blocked (with --all: any preset blocked); 2 invalid input '
               'or wrong arguments.')
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    which.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    which.add_argument('--all', action='store_true', help='judge every preset')
    which.add_argument('--input', metavar='JSON', help='file with {"initial_state": {}, "actions": [], "clamp_safe": '
                       'false}, or - for stdin; only actions is required')
    parser.add_argument('--clamp-safe', action='store_true', help='move numbers to their limits where that is safe')
    form = parser.add_mutually_exclusive_group()
    form.add_argument('--json', action='store_true', help='print JSON')
    form.add_argument('--emit-markdown', action='store_true', help='print Markdown')
    return parser


def _all_text(results, options):
    blocked = [item['preset'] for item in results if not item['ok']]
    if options.json:
        return json.dumps({
            'schema_version': SCHEMA_VERSION, 'kind': KIND + '_set', 'applied': False, 'live_sound_changed': False,
            'ok': not blocked, 'blocked': blocked, 'results': results}, indent=2, allow_nan=False)
    if options.emit_markdown:
        return '\n\n'.join(map(_report_markdown, results))
    return '\n\n'.join([*map(_report_text, results), '\n'.join(
        ['Summary:', *(f"  {item['verdict']:<18} {item['preset']}" for item in results)])])


def main(argv=None):
    """Judge a preset or a request and print the result. 0 is allowed, 1 blocked, 2 invalid input."""
    options = _parser().parse_args(argv)
    if options.list_presets:
        if options.emit_markdown:
            _emit('\n'.join(['| Preset | Verdict | Description |', '| --- | --- | --- |', *(
                f"| {name} | {item['expected_verdict']} | {item['description']} |" for name, item in PRESETS.items())]))
        else:
            _emit(json.dumps(PRESETS, indent=2, allow_nan=False) if options.json else _presets_text())
        return 0
    try:
        if options.all:
            results = [evaluate_preset(name, options.clamp_safe) for name in PRESETS]
            _emit(_all_text(results, options))
            return 0 if all(item['ok'] for item in results) else 1
        if options.preset is not None:
            result = evaluate_preset(options.preset, options.clamp_safe)
        else:
            state, actions, clamp_safe = parse_request(_read_input(options.input))
            result = simulate_action_batch(state, actions, clamp_safe or options.clamp_safe)
    except AgentPolicyError as error:
        print(f"error: {' '.join(str(error).split())}", file=sys.stderr)
        return 2
    _emit(json.dumps(result, indent=2, allow_nan=False) if options.json
          else (_report_markdown if options.emit_markdown else _report_text)(result))
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
