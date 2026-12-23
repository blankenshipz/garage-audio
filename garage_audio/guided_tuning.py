"""Guided room tuning: a resumable session from preflight to a saved, cut-only correction.

Standard library only. This module opens no sound device, no socket and no other file of the
state directory. Whatever touches hardware is a callback of an ``Adapter`` that the caller supplies;
the default adapter does nothing, so every step also works offline on imported measurements.

Phases (each name is the step that runs next):

    preflight -> baseline_measure -> analyze_room -> propose_correction -> ab_audition -> committed

``rollback_session`` and ``cancel_session`` end an open session as ``rolled_back`` or ``cancelled``.
A terminal session stays readable until ``start_session`` replaces it; the replaced record is kept
once, as ``guided-tuning-session.previous.json``.

Every operation takes the state directory first and returns a JSON-ready dict: the status of
``get_status`` and, for a change, ``result``. A refusal raises ``GuidedTuningError`` with ``code``,
``message``, ``requirements`` and ``payload()``. ``SafetyError`` is the subclass for a safety limit.
Without a session ``get_status`` returns phase ``none`` and does not raise.

Safety, checked when a value is recorded, when it is read back and before it is applied:
  - correction is cut-only; stimulus and identify levels stay at or below the measurement caps;
  - a tweeter high-pass stays at or above the policy floor; the protection limiter is always on;
  - the baseline is saved before a candidate can exist, and a candidate keeps its routing;
  - the switch to be made is saved before it is made, so an interrupted one is known afterwards.
This module cannot change the 4-hour play cap: nothing here refers to it except the readback.
"""
import copy
import fcntl
import json
import math
import os
import re
import stat
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from . import audio_config, audio_device, dsp_model, measurement, measurement_diagnostics, private_records
from . import measurement_stimulus, target_curve
from .audio_measure import HARD_CAP_DBFS, IDENTIFY_MAX_DBFS
from .capability_registry import PLAY_CAP_SECONDS, CapabilityError

SCHEMA = 1
SESSION_FILE = 'guided-tuning-session.json'
PREVIOUS_FILE = 'guided-tuning-session.previous.json'
PROFILE_DIRECTORY = 'guided-tuning-profiles'
MAX_BYTES = 2 * 1024 * 1024
MAX_POINTS, MAX_POSITIONS, MAX_EVENTS = 2000, 5, 100
NONE = 'none'
STEPS = ('preflight', 'baseline_measure', 'analyze_room', 'propose_correction', 'ab_audition')
TERMINAL = ('committed', 'rolled_back', 'cancelled')
SLOTS = ('baseline', 'candidate')
CHANNELS = ('left', 'right', 'sub')
CHECKS = ('hardware', 'dac', 'microphone')
SOURCES = ('measured', 'synthetic', 'unspecified')
DEFAULT_LEVEL_DBFS = -30.0  # as control_bridge.DEFAULT_LEVEL_DBFS
MODAL_MAX_HZ = 300
PROFILE_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,59}')
FIELDS = {'schema', 'session_id', 'phase', 'created_unix', 'updated_unix', 'completed_steps', 'target_curve',
          'profile_name', 'measurement_level_dbfs', 'identify_level_dbfs', 'adapter', 'baseline', 'checks',
          'measurement', 'analysis', 'candidate', 'active_slot', 'pending_slot', 'auditioned', 'events',
          'discarded', 'profile'}
INPUTS = {'baseline_measure': {'measurement'}, 'analyze_room': {'analysis'}, 'propose_correction': {'candidate'}}
NEXT = {
    NONE: ('start_session', 'garage-audio tune start', 'Start a session.'),
    'preflight': ('advance_step', 'garage-audio tune next', 'Check the preflight results, then continue.'),
    'baseline_measure': ('advance_step', 'garage-audio tune next --input FILE',
                         'Supply the measurement of the room with the baseline active.'),
    'analyze_room': ('advance_step', 'garage-audio tune next', 'Analyse the measurement.'),
    'propose_correction': ('advance_step', 'garage-audio tune next', 'Build the cut-only candidate.'),
    'ab_audition': ('set_ab_slot', 'garage-audio tune ab candidate',
                    'Compare baseline and candidate, then commit or roll back.'),
    **dict.fromkeys(TERMINAL, ('start_session', 'garage-audio tune start',
                               'This session is finished. Start another one when needed.')),
}


class GuidedTuningError(CapabilityError):
    """A refusal with a stable ``code``; see docs/guided-room-tuning.md for the list."""


class SafetyError(GuidedTuningError):
    """A value outside a safety limit. Nothing was recorded or applied."""


class Adapter:
    """The caller's hardware, as callbacks. Without callbacks: offline, nothing is touched.

    preflight(context) -> {'hardware' | 'dac' | 'microphone': True, False, None or {'ok', 'detail'}}
    capture_baseline() -> {'configuration', 'protection'} in effect now
    measure(context)   -> a measurement, as ``advance_step`` takes it
    apply(state, context) -> {'ok': True, 'zero_pop': True, False or None}; it must have applied
                          ``state`` completely, by a muted or ramped change, before it says ok

    ``live=True`` says that ``apply`` changes a real system. It then needs ``capture_baseline`` and
    ``apply``, and a check it cannot confirm fails the preflight.
    """

    def __init__(self, name='offline', live=False, preflight=None, capture_baseline=None, measure=None, apply=None):
        if live and not (callable(capture_baseline) and callable(apply)):
            raise GuidedTuningError('adapter_invalid', 'A live adapter needs capture_baseline and apply')
        self.name, self.live = str(name)[:60], bool(live)
        self.preflight, self.capture_baseline, self.measure = preflight, capture_baseline, measure
        self.apply = apply or (lambda state, context: {'ok': True, 'zero_pop': None})


OFFLINE = Adapter()


# ---- safety ------------------------------------------------------------------------------------
def _number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:  # an integer beyond the float range
        return False


def _invalid(message, *requirements):
    return GuidedTuningError('invalid_arguments', message, requirements)


def check_level(value, identify=False):
    """A stimulus level as float, or SafetyError above the cap that applies."""
    cap = IDENTIFY_MAX_DBFS if identify else HARD_CAP_DBFS
    what = 'identify' if identify else 'measurement'
    if not _number(value) or value > cap:
        raise SafetyError(what + '_level_refused', f'The {what} level must be a finite number at or below {cap:g} dBFS',
                          ['Choose a lower level; no option raises this limit'], maximum_dbfs=cap)
    if value < measurement_stimulus.MIN_LEVEL_DBFS:
        raise _invalid(f'The {what} level must be at least {measurement_stimulus.MIN_LEVEL_DBFS:g} dBFS')
    return float(value)


def check_filters(channel, filters):
    """The filters as the worker takes them, or SafetyError. Anything but a finite cut is refused."""
    if isinstance(filters, list):
        for index, item in enumerate(filters):
            gain = item.get('gain') if isinstance(item, dict) else None
            if not _number(gain) or gain > 0:
                raise SafetyError('eq_boost_refused', f'{channel} filter {index}: the gain must be a finite number '
                                  'at or below 0 dB', ['Use cuts only; a dip in the response is not filled'])
    checked, problems = dsp_model.check_filters(channel, filters)
    if problems:
        raise SafetyError('unsafe_configuration', '; '.join(p['reason'] for p in problems[:3]))
    return checked


def tweeter_floor(protection):
    return max(audio_config.TWEETER_HIGHPASS_MIN_HZ, protection.get('tweeter_highpass_hz', 0))


def check_dsp_state(state, baseline=None):
    """A checked copy of ``{'configuration', 'protection', 'limiter_enabled'}``, or SafetyError.

    With ``baseline`` the state is a candidate: it may not move an output, raise the headroom gain
    or change the protection. The limiter is confirmed on the compiled graph, not only on the input.
    """
    if not isinstance(state, dict) or not {'configuration', 'protection'} <= set(state) \
            or set(state) - {'configuration', 'protection', 'limiter_enabled'} \
            or not isinstance(state['configuration'], dict) or not isinstance(state['protection'], dict):
        raise SafetyError('unsafe_configuration', 'Exactly a configuration and its protection settings are required')
    spec, protection = state['configuration'], state['protection']
    limiter, limits = protection.get('limiter_db'), audio_device.LIMITER_DB
    if state.get('limiter_enabled', True) is not True or not _number(limiter) or not limits[0] <= limiter <= limits[1]:
        raise SafetyError('limiter_required', 'The protection limiter must stay enabled, at '
                          f'{limits[0]:g} to {limits[1]:g} dBFS', ['Keep the limiter of the baseline'])
    try:
        protection = audio_config.validate_protection(protection)
        if isinstance(spec.get('correction'), dict):
            for channel, filters in spec['correction'].items():
                check_filters(channel, filters)
        if spec.get('layout') == 'bi-amp':
            crossover, floor = spec.get('crossover'), tweeter_floor(protection)
            corner = crossover.get('tweeter_highpass_hz') if isinstance(crossover, dict) else None
            if not _number(corner) or corner < floor:
                raise SafetyError('tweeter_highpass_refused', 'The tweeter high-pass is missing or below the '
                                  f'protection floor of {floor:g} Hz', ['Raise the tweeter high-pass'],
                                  minimum_hz=floor)
        spec = audio_config.validate_spec(spec, audio_config.MAX_CHANNELS)
        outputs = audio_config.routed_outputs(spec)
        graph = audio_config.compile_graph(spec, 'VALIDATION_ONLY', protection, audio_config.MAX_CHANNELS)
        if not audio_device._protected(graph, [output - 1 for output in outputs]):
            raise SafetyError('limiter_required', 'The limiter is not the last step on every routed output')
    except (ValueError, TypeError, AttributeError) as error:
        raise SafetyError('unsafe_configuration', f'The configuration is not valid: {error}') from None
    if baseline is not None:
        before = baseline['configuration']
        if protection != baseline['protection']:
            raise SafetyError('protection_change_refused', 'A candidate cannot change the protection settings')
        if (dsp_model._layout(spec), audio_config.output_roles(spec)) != \
                (dsp_model._layout(before), audio_config.output_roles(before)):
            raise SafetyError('routing_change_refused', 'A candidate cannot change the layout or an output')
        if spec['headroom_db'] > before['headroom_db']:
            raise SafetyError('eq_boost_refused', 'A candidate cannot raise the headroom gain of the baseline')
    return {'configuration': spec, 'protection': protection, 'limiter_enabled': True}


def _as_state(value, protection):
    """A bare configuration gets the given protection; a complete state is passed on as it is."""
    if isinstance(value, dict) and 'configuration' in value:
        return {'protection': protection, **value}
    return {'configuration': value, 'protection': protection}


# ---- storage -----------------------------------------------------------------------------------
def _storage_failed(error):
    return GuidedTuningError('storage_failed', 'The session could not be saved',
                             ['Check the free space of the state directory, then read the status before a retry'],
                             reason=type(error).__name__)


@contextmanager
def _directory(state_dir, create=False):
    """The private state directory, or None when it does not exist."""
    try:
        fd = private_records.open_root(state_dir, create=create)
    except FileNotFoundError:
        fd = None
    except (OSError, ValueError):
        raise GuidedTuningError('state_dir_unusable', 'The state directory cannot be used',
                                ['Use a directory of this user with mode 700, reached without symbolic links']) from None
    try:
        yield fd
    finally:
        if fd is not None: os.close(fd)


@contextmanager
def _exclusive(state_dir, create=False):
    """The directory, locked against other operations of this module, and without stale temporary files."""
    with _directory(state_dir, create) as fd:
        if fd is None: raise _no_session()
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # on the directory itself: no lock file is left behind
        except OSError:
            raise GuidedTuningError('session_busy', 'Another operation is using this session', ['Try again']) from None
        _clean(fd)
        yield fd


def _clean(fd):
    """Remove what an interrupted _write left: only our own names, only regular files. Needs the lock."""
    pattern = re.compile(r'\.guided-tuning-[0-9a-f]{32}\.tmp')  # no other writer of the directory uses it
    for name in os.listdir(fd):
        if pattern.fullmatch(name) and stat.S_ISREG(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode):
            os.unlink(name, dir_fd=fd)


def _refuse_constant(value):
    raise ValueError('not a finite number: ' + value)


def _write(fd, name, record):
    try:
        data = json.dumps(record, indent=1, allow_nan=False).encode()
        if len(data) > MAX_BYTES:
            raise GuidedTuningError('storage_limit', 'The record is too large',
                                    ['Export the measurement with fewer points'])
        temporary = f'.guided-tuning-{uuid.uuid4().hex}.tmp'
        handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
        try:
            with os.fdopen(handle, 'wb') as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, name, src_dir_fd=fd, dst_dir_fd=fd)
        except BaseException:
            os.unlink(temporary, dir_fd=fd)
            raise
        os.fsync(fd)
    except (OSError, ValueError, TypeError) as error:
        raise _storage_failed(error) from None


def _read(fd, name):
    """The JSON object in a private file, or None if there is no such file."""
    try:
        handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(handle, 'rb') as stream:
            private_records.check(os.fstat(stream.fileno()))
            data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES: raise ValueError('too large')
        record = json.loads(data, parse_constant=_refuse_constant)
        if not isinstance(record, dict): raise ValueError('not an object')
        return record
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError):
        raise _unreadable() from None


def _unreadable(reason='it is damaged, not private or not JSON'):
    return GuidedTuningError('session_unreadable', f'The session record cannot be used: {reason}. It was left as it is',
                             [f'Check that the sound configuration is the intended one, then move {SESSION_FILE} away'])


def _no_session():
    return GuidedTuningError('no_session', 'There is no tuning session', ['Start one with start_session'])


# ---- the session record ------------------------------------------------------------------------
def _snapshot(state, source):
    return {'snapshot_id': uuid.uuid4().hex, 'captured_unix': time.time(), 'source': source,
            'state': state, 'sha256': audio_config.digest(state)}


def _check_snapshot(record, baseline=None):
    if not isinstance(record, dict) or set(record) != {'snapshot_id', 'captured_unix', 'source', 'state', 'sha256'}:
        raise _unreadable('a DSP snapshot in it is incomplete')
    state = check_dsp_state(record['state'], baseline)
    if audio_config.digest(state) != record['sha256']:
        raise GuidedTuningError('session_tampered', 'A saved DSP snapshot does not match its checksum',
                                ['Check the sound configuration by hand; nothing was applied'])


def _check_core(session):
    """What is needed to get back to the baseline: identity, phase, slots and the baseline itself."""
    if session.get('schema') != SCHEMA or type(session.get('schema')) is not int:
        raise _unreadable('its schema is unknown')
    if set(session) != FIELDS: raise _unreadable('its fields are not the expected ones')
    adapter, steps = session['adapter'], session['completed_steps']
    if (not isinstance(session['session_id'], str) or not re.fullmatch('[0-9a-f]{32}', session['session_id'])
            or session['phase'] not in STEPS + TERMINAL or session['active_slot'] not in SLOTS
            or session['pending_slot'] not in (None, *SLOTS) or type(session['auditioned']) is not bool
            or not isinstance(adapter, dict) or set(adapter) != {'name', 'live'} or type(adapter['live']) is not bool
            or not isinstance(steps, list) or steps != list(STEPS[:len(steps)])
            or (session['phase'] in STEPS and len(steps) != STEPS.index(session['phase']))
            or not isinstance(session['events'], list) or not isinstance(session['checks'], list)):
        raise _unreadable('a value in it is not valid')
    _check_snapshot(session['baseline'])


def _check_details(session):
    check_level(session['measurement_level_dbfs'])
    check_level(session['identify_level_dbfs'], identify=True)
    _check_target(session['target_curve'])
    _check_profile_name(session['profile_name'])
    baseline, phase = session['baseline']['state'], session['phase']
    if session['measurement'] is not None: check_measurement(session['measurement'], baseline['configuration'])
    if session['analysis'] is not None:
        filters = session['analysis'].get('recommended_filters') if isinstance(session['analysis'], dict) else None
        if not isinstance(filters, dict) or set(filters) - set(CHANNELS):
            raise _unreadable('its analysis is not valid')
        for channel, items in filters.items(): check_filters(channel, items)
    if session['candidate'] is not None: _check_snapshot(session['candidate'], baseline)
    order = STEPS.index(phase) if phase in STEPS else len(STEPS) if phase == 'committed' else 0
    for key, needed in (('measurement', 2), ('analysis', 3), ('candidate', 4)):
        if order >= needed and session[key] is None: raise _unreadable(f'its {key} is missing')
    if 'candidate' in (session['active_slot'], session['pending_slot']) and (session['candidate'] is None or order < 4):
        raise _unreadable('the candidate is selected but was never proposed')


def _load(fd, leaving=False):
    """The checked session, or None. ``leaving``: a bad candidate must not block the way back to the
    baseline, so it is dropped (and never applied) as long as the baseline itself is intact."""
    session = _read(fd, SESSION_FILE)
    if session is None: return None
    _check_core(session)
    try:
        _check_details(session)
    except GuidedTuningError as error:
        if not leaving: raise
        session.update(measurement=None, analysis=None, candidate=None, target_curve=None, profile_name=None,
                       measurement_level_dbfs=DEFAULT_LEVEL_DBFS, identify_level_dbfs=DEFAULT_LEVEL_DBFS,
                       discarded=error.code)
    return session


def _open(fd, leaving=False):
    session = _load(fd, leaving)
    if session is None: raise _no_session()
    if session['phase'] in TERMINAL:
        raise GuidedTuningError('session_finished', f"This session is {session['phase']}", ['Start a new session'],
                                phase=session['phase'])
    return session


def _save(fd, session):
    session['updated_unix'] = time.time()
    session['events'] = session['events'][-MAX_EVENTS:]
    _write(fd, SESSION_FILE, session)


def _event(session, kind, **details):
    session['events'].append({'time_unix': time.time(), 'event': kind, **details})


def _step(session, phase):
    _event(session, 'phase', previous=session['phase'], phase=phase)
    if phase in STEPS: session['completed_steps'] = list(STEPS[:STEPS.index(phase)])
    elif phase == 'committed': session['completed_steps'] = list(STEPS)
    session['phase'] = phase


def _check_target(target):
    try:
        return None if target is None else target_curve.validate(target)
    except target_curve.TargetError as error:
        raise _invalid(f'The target curve is not valid: {error}') from None


def _check_profile_name(name):
    if name is not None and (not isinstance(name, str) or not PROFILE_NAME.fullmatch(name)):
        raise _invalid('A profile name has 1 to 60 letters, digits, hyphens or underscores and starts with a '
                       'letter or digit')
    return name


# ---- status ------------------------------------------------------------------------------------
def _guardrails(session):
    level = session and session['measurement_level_dbfs']
    protection = session['baseline']['state']['protection'] if session else audio_config.DEFAULT_PROTECTION
    return {'status': 'enforced', 'eq_gain_max_db': 0.0,
            'measurement_level_max_dbfs': HARD_CAP_DBFS, 'measurement_level_dbfs': level,
            'identify_level_max_dbfs': IDENTIFY_MAX_DBFS, 'tweeter_highpass_min_hz': tweeter_floor(protection),
            'limiter_enabled': True, 'limiter_db': protection['limiter_db'],
            'play_cap_seconds': PLAY_CAP_SECONDS, 'baseline_captured': bool(session)}


def _status(session, **extra):
    phase = session['phase'] if session else NONE
    action, command, description = NEXT[phase]
    status = {'ok': True, 'schema': SCHEMA, 'session_id': None, 'phase': phase, 'terminal': phase in TERMINAL,
              'completed_steps': [], 'next_action': {'operation': action, 'command': command,
                                                     'description': description},
              'guardrails': _guardrails(session), 'ab': None, 'adapter': None, 'baseline': None, 'checks': [],
              'target_curve': None, 'profile_name': None, 'analysis': None, 'candidate': None, 'profile': None,
              'discarded': None, 'acoustic_improvement_verified': False}
    if session:
        for key in ('session_id', 'completed_steps', 'adapter', 'checks', 'target_curve', 'profile_name', 'analysis',
                    'profile', 'discarded', 'created_unix', 'updated_unix'):
            status[key] = session[key]
        base, candidate = session['baseline'], session['candidate']
        status['ab'] = {'active_slot': session['active_slot'], 'pending_slot': session['pending_slot'],
                        'candidate_ready': phase == 'ab_audition', 'auditioned': session['auditioned']}
        status['baseline'] = {key: base[key] for key in ('snapshot_id', 'source', 'sha256')}
        if candidate:
            status['candidate'] = {
                'snapshot_id': candidate['snapshot_id'], 'source': candidate['source'],
                'configuration': candidate['state']['configuration'],
                'diff': dsp_model.diff_specs(base['state']['configuration'], candidate['state']['configuration'])}
        if session['pending_slot']:
            status['next_action'] = {
                'operation': 'cancel_session', 'command': 'garage-audio tune cancel', 'description':
                    'A switch was interrupted, so the configuration in effect is not certain. Select a slot again, '
                    'or cancel to restore the baseline.'}
    return copy.deepcopy({**status, **extra})


def get_status(state_dir):
    """The session as it is. Reads only; phase ``none`` when there is no session."""
    with _directory(state_dir) as fd:
        return _status(None if fd is None else _load(fd))


def format_status(status):
    """The status for a terminal."""
    if status['session_id'] is None:
        return f"No tuning session.\nNext: {status['next_action']['command']}"
    rails, ab = status['guardrails'], status['ab']
    lines = [f"Session {status['session_id'][:8]}: {status['phase']}",
             f"Completed: {', '.join(status['completed_steps']) or 'nothing yet'}",
             f"Active slot: {ab['active_slot']}" + (' (not certain: a switch was interrupted)' if ab['pending_slot'] else ''),
             f"Baseline: {status['baseline']['source']}"
             + (' (a neutral stereo stand-in, not your configuration)' if status['baseline']['source'] == 'placeholder' else ''),
             f"Limits: cut-only EQ, measurement at {rails['measurement_level_dbfs']:g} dBFS (at most "
             f"{rails['measurement_level_max_dbfs']:g}), identify at most {rails['identify_level_max_dbfs']:g} dBFS, "
             f"tweeter high-pass from {rails['tweeter_highpass_min_hz']:g} Hz, limiter on"]
    if status['phase'] == 'preflight':
        lines += [f"  {check['status']:11} {check['check']}: {check['detail']}" for check in status['checks']]
    if status['analysis']:
        lines += ['Findings:'] + [f"  {finding['message']}" for finding in status['analysis']['findings']]
        lines += [f"  {name}: cut {-item['gain']:g} dB at {item['freq']:g} Hz, Q {item['q']:g}"
                  for name, filters in status['analysis']['recommended_filters'].items() for item in filters]
        crossover, delay = status['analysis']['crossover'], status['analysis']['delay']
        if crossover['available']: lines.append(f"  crossover {crossover['crossover_hz']:g} Hz: {crossover['reason']}")
        if delay['available']:
            lines.append('  delay ' + ', '.join(f'{name} {ms:g} ms' for name, ms in delay['delay_ms'].items())
                         + ': ' + delay['reason'])
    if status['profile']: lines.append(f"Saved: {status['profile']['profile']}")
    if not status['adapter']['live']: lines.append('Offline session: the live sound configuration is not changed.')
    lines.append(f"Next: {status['next_action']['command']}  ({status['next_action']['description']})")
    return '\n'.join(lines)


# ---- start -------------------------------------------------------------------------------------
def _preflight(session, adapter):
    """The checks as a list. A callback that fails, or a live check without an answer, is a failed check."""
    found, problem = {}, None
    if adapter.preflight:
        try:
            found = adapter.preflight(_context(session))
            if not isinstance(found, dict): raise TypeError('the preflight result is not an object')
        except Exception as error:  # a caller's callback: it may raise anything
            found, problem = {}, f'the preflight callback failed: {type(error).__name__}'
    checks = []
    for name in CHECKS:
        value = found.get(name)
        ok, detail = (value.get('ok'), value.get('detail')) if isinstance(value, dict) else (value, None)
        status = 'pass' if ok is True else 'fail' if ok is not None or problem or adapter.live else 'not_checked'
        checks.append({'check': name, 'status': status,
                       'detail': str(detail or problem or {'pass': 'confirmed by the adapter', 'fail': 'not confirmed',
                                                           'not_checked': 'offline: nothing was contacted'}[status])[:200]})
    level = session['measurement_level_dbfs']
    checks.append({'check': 'level', 'status': 'pass', 'detail': f'{level:g} dBFS, at or below {HARD_CAP_DBFS:g} dBFS'})
    corrected = any((session['baseline']['state']['configuration'].get('correction') or {}).values())
    checks.append({'check': 'baseline_uncorrected', 'status': 'warn' if corrected else 'pass',
                   'detail': 'the baseline already has a correction; an automatic proposal needs one without'
                   if corrected else 'the baseline has no correction'})
    return checks


def _capture(adapter, baseline, floor):
    if adapter.live and baseline is not None:
        raise _invalid('A live adapter captures the baseline itself; do not supply one')
    source = 'supplied' if baseline is not None else 'placeholder'
    if baseline is None and adapter.capture_baseline:
        source = 'adapter'
        try:
            baseline = adapter.capture_baseline()
            if not isinstance(baseline, dict) or not {'configuration', 'protection'} <= set(baseline):
                raise TypeError('configuration and protection required')
        except Exception as error:  # a caller's callback
            raise GuidedTuningError('baseline_capture_failed', 'The current DSP configuration could not be captured, '
                                    'so no session was started', reason=type(error).__name__) from None
    if baseline is None: baseline = audio_config.DEFAULT
    state = _as_state(baseline, audio_config.DEFAULT_PROTECTION)
    if floor is not None:
        if not _number(floor): raise _invalid('The tweeter floor must be a finite number')
        if isinstance(state['protection'], dict):
            own = state['protection'].get('tweeter_highpass_hz', audio_config.TWEETER_HIGHPASS_MIN_HZ)
            state['protection'] = {**state['protection'], 'tweeter_highpass_hz': max(floor, own) if _number(own) else own}
    return _snapshot(check_dsp_state(state), source)


def start_session(state_dir, target_curve=None, profile_name=None, measurement_level_dbfs=None,
                  identify_level_dbfs=None, baseline=None, tweeter_floor_hz=None, adapter=None):
    """Check the levels, capture the baseline, run the preflight checks and save a new session.

    ``baseline`` is a configuration or ``{'configuration', 'protection'}``; without it the adapter
    captures one, and the offline adapter records a neutral stereo placeholder. ``tweeter_floor_hz``
    can only raise the floor. A failed check does not prevent the start; ``advance_step`` repeats it.
    """
    adapter = adapter or OFFLINE
    level = check_level(DEFAULT_LEVEL_DBFS if measurement_level_dbfs is None else measurement_level_dbfs)
    identify = check_level(DEFAULT_LEVEL_DBFS if identify_level_dbfs is None else identify_level_dbfs, identify=True)
    target, name = _check_target(target_curve), _check_profile_name(profile_name)
    with _exclusive(state_dir, create=True) as fd:
        existing = _load(fd, leaving=True)
        if existing and existing['phase'] not in TERMINAL:
            raise GuidedTuningError('session_active', 'A tuning session is already open',
                                    ['Continue it, or end it with rollback or cancel'],
                                    session_id=existing['session_id'], phase=existing['phase'])
        now = time.time()
        session = {'schema': SCHEMA, 'session_id': uuid.uuid4().hex, 'phase': 'preflight', 'created_unix': now,
                   'updated_unix': now, 'completed_steps': [], 'target_curve': target, 'profile_name': name,
                   'measurement_level_dbfs': level, 'identify_level_dbfs': identify,
                   'adapter': {'name': adapter.name, 'live': adapter.live},
                   'baseline': _capture(adapter, baseline, tweeter_floor_hz), 'checks': [], 'measurement': None,
                   'analysis': None, 'candidate': None, 'active_slot': 'baseline', 'pending_slot': None,
                   'auditioned': False, 'events': [], 'discarded': None, 'profile': None}
        session['checks'] = _preflight(session, adapter)
        _event(session, 'started', baseline=session['baseline']['snapshot_id'])
        if existing: _write(fd, PREVIOUS_FILE, existing)
        _save(fd, session)
        return _status(session, result={'started': True, 'baseline_source': session['baseline']['source']})


# ---- measurement and analysis ------------------------------------------------------------------
def check_measurement(value, configuration):
    """A measurement in its saved form; that form is accepted unchanged.

    ``channels`` maps left, right and sub to a list of points, or to {position: points}. A point is
    [hz, db] or {'frequency_hz', 'db'}. Optional: level_dbfs and identify_level_dbfs (as played),
    source, sample_rate, calibration_applied, and arrival_ms {channel: ms} against one common clock.
    """
    optional = {'level_dbfs', 'identify_level_dbfs', 'source', 'sample_rate', 'calibration_applied', 'arrival_ms'}
    if not isinstance(value, dict) or 'channels' not in value or set(value) - optional - {'channels'}:
        raise _invalid('A measurement needs channels; allowed besides: ' + ', '.join(sorted(optional)))
    out = {'level_dbfs': None, 'identify_level_dbfs': None, 'source': value.get('source', 'unspecified'),
           'sample_rate': value.get('sample_rate', 48000), 'calibration_applied': value.get('calibration_applied', False),
           'arrival_ms': value.get('arrival_ms'), 'channels': {}}
    for key in ('level_dbfs', 'identify_level_dbfs'):
        if value.get(key) is not None: out[key] = check_level(value[key], identify=key.startswith('identify'))
    if out['source'] not in SOURCES or type(out['calibration_applied']) is not bool \
            or type(out['sample_rate']) is not int or not 8000 <= out['sample_rate'] <= 768000:
        raise _invalid('The measurement has an invalid source, sample_rate or calibration_applied')
    channels = value['channels']
    if not isinstance(channels, dict) or not channels or set(channels) - set(CHANNELS):
        raise _invalid('Measured channels are left, right and sub')
    for name in (name for name in CHANNELS if name in channels):
        if not dsp_model.speakers(configuration, name):
            raise GuidedTuningError('channel_not_routed', f'The baseline drives no {name} speaker',
                                    ['Measure only channels that the baseline routes'])
        curves = channels[name] if isinstance(channels[name], dict) else {'seat': channels[name]}
        if not 1 <= len(curves) <= MAX_POSITIONS or not all(isinstance(p, str) and 1 <= len(p) <= 60 for p in curves):
            raise _invalid(f'{name}: 1 to {MAX_POSITIONS} named positions are required')
        out['channels'][name] = {position: _check_points(name, points) for position, points in curves.items()}
    if len({frozenset(curves) for curves in out['channels'].values()}) != 1:
        raise _invalid('Every channel must be measured at the same positions')
    arrival = out['arrival_ms']
    if arrival is not None and (not isinstance(arrival, dict) or set(arrival) - set(out['channels'])
                                or not all(_number(ms) and 0 <= ms <= 1000 for ms in arrival.values())):
        raise _invalid('arrival_ms maps measured channels to 0..1000 ms')
    return out


def _check_points(name, points):
    if not isinstance(points, list) or not 3 <= len(points) <= MAX_POINTS:
        raise _invalid(f'{name}: 3 to {MAX_POINTS} points are required')
    out = []
    for point in points:
        pair = [point.get('frequency_hz'), point.get('db')] if isinstance(point, dict) else point
        if not isinstance(pair, list) or len(pair) != 2 or not all(map(_number, pair)) or abs(pair[1]) > 300 \
                or not 0 < pair[0] <= 400000 or (out and pair[0] <= out[-1][0]):
            raise _invalid(f'{name}: points need finite values and increasing, positive frequencies')
        out.append([float(pair[0]), float(pair[1])])
    return out


def _curves(taken):
    """The measurement through measurement.analyze: common grid, median level removed, spatial spread."""
    positions, rate = list(next(iter(taken['channels'].values()))), taken['sample_rate']
    # The provenance fields below only satisfy the shape analyze() wants. Its provenance claims are not
    # passed on: the session reports the caller's own source and calibration_applied.
    files = [{'id': f'{channel}-{index}', 'format': 'rew-response', 'sha256': '',
              'points': [{'frequency_hz': hz, 'db': db} for hz, db in taken['channels'][channel][position]],
              'metadata': {'source': 'synthetic', 'channel': channel, 'position': position, 'sample_rate': rate,
                           'orientation': '', 'calibration_sha256': '', 'calibration_applied': True,
                           'timing_reference': 'none', 'timing_quality': 'unverified'}}
             for channel in taken['channels'] for index, position in enumerate(positions)]
    return measurement.analyze({'plan': {'positions': positions, 'channels': list(taken['channels']),
                                         'sample_rate': rate, 'orientation': ''}, 'files': files})


def _crossover(curves, configuration):
    """Whether the mains reach the crossover in use. A starting point, never applied by itself.

    The mains were measured with their crossover high-pass in place: its own slope puts the -3 dB
    point about a quarter above the corner, so only a clearly higher point says something about them.
    """
    if not dsp_model.speakers(configuration, 'sub'):
        return {'available': False, 'reason': 'the baseline routes no sub'}
    if not {'left', 'right'} & set(curves):
        return {'available': False, 'reason': 'no main speaker was measured'}
    current = configuration.get('crossover', {}).get(
        'mains_highpass_hz', configuration.get('crossover_hz', audio_config.DEFAULT['crossover_hz']))
    corners = [measurement_diagnostics.find_rolloff(curves[name]['points'])['minus_3_db_hz'] or 0
               for name in ('left', 'right') if name in curves]
    corner, high = max(corners), audio_config.CROSSOVER_LIMITS['mains_highpass_hz'][1]
    change = corner > 1.5 * current and current < high
    return {'available': True, 'applied': False, 'change': change, 'current_hz': current,
            'crossover_hz': round(min(high, 1.25 * corner)) if change else current,
            'mains_minus_3_db_hz': corner or None,
            'reason': 'the mains fall off well above the current crossover; try a higher one and measure again'
            if change else 'no roll-off of the mains clearly above the current crossover was found'}


def _delays(taken, state):
    """Delays that make the arrivals coincide; the delays already set are taken out of the arrivals first."""
    arrival = taken['arrival_ms']
    if not arrival or len(arrival) < 2:
        return {'available': False, 'reason': 'a magnitude response carries no timing; supply arrival_ms per channel'}
    existing = dsp_model.channel_delays(state['configuration'])
    raw = {name: ms - existing[name] for name, ms in arrival.items()}
    wanted = {name: round(max(raw.values()) - ms, 3) for name, ms in raw.items()}
    converted = dsp_model.alignment_to_worker_spec(wanted, None, state['configuration'], state['protection'])
    if not converted['ok']:
        return {'available': False, 'reason': converted['incompatibilities'][0]['reason']}
    return {'available': True, 'delay_ms': wanted, 'applied': False,
            'reason': 'from the supplied arrival times; check the sum of sub and mains with a new measurement'}


def _analyze(session, supplied):
    """Findings and recommended cuts. ``supplied`` filters replace the fitted ones and are checked alike."""
    taken, state, target = session['measurement'], session['baseline']['state'], session['target_curve']
    if supplied is not None:
        if not isinstance(supplied, dict) or set(supplied) != {'filters'} or not isinstance(supplied['filters'], dict) \
                or set(supplied['filters']) - set(CHANNELS):
            raise _invalid('A supplied analysis is {"filters": {"left" | "right" | "sub": [...]}}')
        supplied = {name: check_filters(name, filters) for name, filters in supplied['filters'].items()}
    try:
        analysis = _curves(taken)
        fitted = measurement.propose(analysis, taken['sample_rate'], target) if supplied is None else None
    except (ValueError, ArithmeticError) as error:  # TargetError is a ValueError
        raise GuidedTuningError('analysis_failed', f'The measurement could not be analysed: {error}',
                                ['Cancel, then measure again over a wider range or change the target']) from None
    channels, findings, filters = {}, [], supplied or {}
    for name, curve in analysis['channels'].items():
        points = curve['points'] if target is None else target_curve.residual(curve['points'], target)
        if fitted: filters[name] = check_filters(name, fitted['channels'][name]['peq'])
        cuts = filters.get(name, [])
        # A supplied shelf has no peaking response, so no change is predicted for it.
        plain = all(item.get('type', 'Peaking') == 'Peaking' for item in cuts)
        peaks = measurement_diagnostics.find_peaks(
            points, (lambda hz: measurement.peq_db(cuts, hz, taken['sample_rate'])) if plain else None)
        peaks = [peak for peak in peaks if peak['frequency_hz'] <= MODAL_MAX_HZ]
        nulls = measurement_diagnostics.find_nulls(points)
        channels[name] = {'modal_peaks': peaks, 'nulls': nulls,
                          'fit_rms_db': {when: round(fitted['channels'][name]['target_fit'][when]['aggregate_rms_db'], 3)
                                         for when in ('before', 'after')} if fitted else None}
        for peak in peaks:
            findings.append({'code': 'modal_peak', 'channel': name, 'frequency_hz': peak['frequency_hz'], 'message':
                             f"{name}: {peak['height_db']:+.1f} dB at {peak['frequency_hz']:.0f} Hz, "
                             + measurement_diagnostics.REASONS[peak['reason']]})
        for null in nulls:
            findings.append({'code': 'null', 'channel': name, 'frequency_hz': null['frequency_hz'], 'message':
                             f"{name}: a {null['depth_db']:.1f} dB dip at {null['frequency_hz']:.0f} Hz; do not "
                             'equalise it, move the speaker or the seat'})
    if not any(filters.values()):
        findings.append({'code': 'no_useful_cut', 'channel': None, 'frequency_hz': None,
                         'message': 'No useful cut was found; leaving the baseline as it is is a valid result'})
    if not taken['calibration_applied']:
        findings.append({'code': 'calibration_unconfirmed', 'channel': None, 'frequency_hz': None,
                         'message': 'The measurement does not say that a microphone calibration was applied'})
    return {'channels': channels, 'recommended_filters': filters, 'findings': findings,
            'filter_source': 'fitted' if fitted else 'supplied', 'measurement_source': taken['source'],
            'crossover': _crossover(analysis['channels'], state['configuration']),
            'delay': _delays(taken, state)}


def _propose(session, supplied):
    base = session['baseline']['state']
    if supplied is not None:
        state, source = _as_state(supplied, base['protection']), 'supplied'
    else:
        spec, source = base['configuration'], 'analysis'
        if any((spec.get('correction') or {}).values()):
            raise GuidedTuningError('uncorrected_baseline_required', 'The baseline already has a correction, which the '
                                    'new filters would replace although it was active in the measurement',
                                    ['Cancel, remove the correction and start again, or supply a complete candidate'])
        for channel, filters in session['analysis']['recommended_filters'].items():
            if not filters: continue
            converted = dsp_model.peq_to_worker_spec(channel, filters, spec, base['protection'])
            if not converted['ok']:
                raise GuidedTuningError('candidate_not_supported',
                                        '; '.join(p['reason'] for p in converted['incompatibilities'][:3]))
            spec = converted['spec']
        state = {'configuration': spec, 'protection': base['protection']}
    state = check_dsp_state(state, base)
    if state['configuration'] == base['configuration']:
        raise GuidedTuningError('no_useful_cut', 'The candidate would not differ from the baseline',
                                ['Cancel to keep the baseline, or supply a candidate'])
    return _snapshot(state, source)


def advance_step(state_dir, inputs=None, adapter=None):
    """Run the current step and move on. A refusal leaves the saved session at the same phase.

    ``inputs`` may hold only what the current phase takes: ``measurement`` in baseline_measure
    (otherwise ``adapter.measure`` is called), ``analysis`` in analyze_room and ``candidate`` in
    propose_correction. The last two are optional: without them the step computes its result.
    """
    adapter, inputs = adapter or OFFLINE, {} if inputs is None else inputs
    with _exclusive(state_dir) as fd:
        session = _open(fd)
        phase = session['phase']
        if phase == 'ab_audition':
            raise GuidedTuningError('decision_required', 'The audition ends with a decision, not with a next step',
                                    ['Commit the candidate, or roll back or cancel'])
        if not isinstance(inputs, dict) or set(inputs) - INPUTS.get(phase, set()):
            raise _invalid(f'The {phase} step takes ' + (', '.join(INPUTS.get(phase, ())) or 'no input'))
        if phase == 'preflight':
            _same_adapter(session, adapter)
            session['checks'] = result = _preflight(session, adapter)
            failed = [check['check'] for check in result if check['status'] == 'fail']
            if failed:
                _save(fd, session)
                raise GuidedTuningError('preflight_failed', 'Preflight failed: ' + ', '.join(failed),
                                        ['Correct the failed checks, then repeat this step'], checks=result)
            result = {'checks': result}
        elif phase == 'baseline_measure':
            taken = inputs.get('measurement')
            if taken is None and adapter.measure:
                _same_adapter(session, adapter)
                try:
                    taken = adapter.measure(_context(session))
                except GuidedTuningError:
                    raise
                except Exception as error:  # a caller's callback
                    raise GuidedTuningError('measurement_failed', 'The measurement did not finish',
                                            ['Repeat this step'], reason=type(error).__name__) from None
            if taken is None:
                raise GuidedTuningError('measurement_required', 'This step needs a measurement of the baseline',
                                        ['Supply inputs {"measurement": {"channels": {...}}}'])
            taken = session['measurement'] = check_measurement(taken, session['baseline']['state']['configuration'])
            result = {'channels': list(taken['channels']), 'positions': list(next(iter(taken['channels'].values()))),
                      'source': taken['source']}
        elif phase == 'analyze_room':
            result = session['analysis'] = _analyze(session, inputs.get('analysis'))
        else:
            session['candidate'] = _propose(session, inputs.get('candidate'))
            result = {'candidate': session['candidate']['snapshot_id'], 'active_slot': session['active_slot']}
        _step(session, STEPS[STEPS.index(phase) + 1])
        _save(fd, session)
        return _status(session, result=result)


# ---- A/B and the ends of a session ---------------------------------------------------------------
def _context(session, **extra):
    """What a callback gets to know; a copy, so it cannot change the session."""
    return copy.deepcopy({'session_id': session['session_id'], 'phase': session['phase'],
                          'measurement_level_dbfs': session['measurement_level_dbfs'],
                          'identify_level_dbfs': session['identify_level_dbfs'],
                          'configuration': session['baseline']['state']['configuration'], **extra})


def _same_adapter(session, adapter):
    """An offline caller cannot restore a live system, and must not record that it did."""
    if session['adapter'] != {'name': adapter.name, 'live': adapter.live}:
        raise GuidedTuningError('adapter_mismatch', f"This session belongs to the {session['adapter']['name']} adapter",
                                ['Use the same adapter that started the session'])


def _switch(fd, session, adapter, slot, reason):
    """Apply one slot: check, save the intent, apply, save the outcome."""
    _same_adapter(session, adapter)
    base = session['baseline']['state']
    state = check_dsp_state(session[slot]['state'], None if slot == 'baseline' else base)
    session['pending_slot'] = slot
    _save(fd, session)
    failure = None
    try:
        outcome = adapter.apply(copy.deepcopy(state), _context(session, slot=slot, reason=reason,
                                                               previous_slot=session['active_slot'], zero_pop=True))
        if not isinstance(outcome, dict) or outcome.get('ok') is not True: failure = 'not_confirmed'
        elif slot == 'candidate' and outcome.get('zero_pop') is False: failure = 'pop_reported'
    except Exception as error:  # a caller's callback
        failure = type(error).__name__
    if failure:
        _event(session, 'switch_failed', slot=slot, reason=reason, failure=failure)
        restored = False
        if slot == 'candidate':
            try:
                _switch(fd, session, adapter, 'baseline', 'recovery')
                restored = True
            except GuidedTuningError:
                pass  # pending_slot stays set; the status says that the state is uncertain
        else:
            _save(fd, session)
        raise GuidedTuningError('apply_failed', f'The {slot} could not be applied; '
                                + ('the baseline is active' if restored else 'the active configuration is not certain'),
                                ['Read the status; cancel to restore the baseline'], failure=failure,
                                baseline_restored=restored)
    switch = {'slot': slot, 'applied_live': adapter.live, 'safety_verified': True,
              'zero_pop': outcome.get('zero_pop') if type(outcome.get('zero_pop')) is bool else None}
    session.update(active_slot=slot, pending_slot=None)
    if (slot, reason) == ('candidate', 'audition'): session['auditioned'] = True
    _event(session, 'switched', reason=reason, **switch)
    _save(fd, session)
    return switch


def set_ab_slot(state_dir, slot, adapter=None):
    """Make the baseline or the candidate the active one. Only during the audition."""
    if slot not in SLOTS: raise _invalid('The slot is baseline or candidate')
    with _exclusive(state_dir) as fd:
        session = _open(fd)
        if session['phase'] != 'ab_audition':
            raise GuidedTuningError('invalid_transition', f"A/B needs the ab_audition phase, not {session['phase']}",
                                    ['Continue with advance_step until the candidate exists'], phase=session['phase'])
        if session['active_slot'] == slot and session['pending_slot'] is None:
            return _status(session, result={'slot': slot, 'changed': False})
        switch = _switch(fd, session, adapter or OFFLINE, slot, 'audition')
        return _status(session, result={**switch, 'changed': True})


def commit_session(state_dir, profile_name=None, adapter=None):
    """Make the candidate active if it is not, save it as a profile with a snapshot, end the session."""
    given = _check_profile_name(profile_name)
    with _exclusive(state_dir) as fd:
        session = _open(fd)
        if session['phase'] != 'ab_audition':
            raise GuidedTuningError('invalid_transition', f"Commit needs the ab_audition phase, not {session['phase']}",
                                    ['Continue with advance_step until the candidate exists'], phase=session['phase'])
        _same_adapter(session, adapter or OFFLINE)
        name = given or session['profile_name'] or 'guided-' + session['session_id'][:8]
        identifier, candidate = session['session_id'], session['candidate']
        with _profiles(fd) as profiles:
            existing = _read(profiles, name + '.json')
            # A record of this session is what an interrupted commit left: it is written again.
            if existing is not None and existing.get('session_id') != identifier:
                raise GuidedTuningError('profile_exists', 'A profile with this name exists already',
                                        ['Choose another name'], profile_name=name)
            if session['active_slot'] != 'candidate' or session['pending_slot']:
                _switch(fd, session, adapter or OFFLINE, 'candidate', 'commit')
            now, files = time.time(), {'snapshot': name + '.snapshot.json', 'profile': name + '.json'}
            _write(profiles, files['snapshot'], {'schema': SCHEMA, 'kind': 'guided-tuning-snapshot', 'name': name,
                                                 'session_id': identifier, **candidate})
            _write(profiles, files['profile'], {
                'schema': SCHEMA, 'kind': 'guided-tuning-profile', 'name': name, 'session_id': identifier,
                'committed_unix': now, 'snapshot_id': candidate['snapshot_id'], 'state': candidate['state'],
                'baseline': session['baseline'], 'target_curve': session['target_curve'],
                'applied_live': session['adapter']['live'], 'auditioned': session['auditioned'],
                'measurement_source': session['measurement']['source'], 'acoustic_improvement_verified': False})
        session['profile_name'] = name
        session['profile'] = {key: f'{PROFILE_DIRECTORY}/{file}' for key, file in files.items()}
        _step(session, 'committed')
        _save(fd, session)
        return _status(session, result={'committed': True, 'profile_name': name, **session['profile']})


@contextmanager
def _profiles(fd):
    child = None
    try:
        try:
            os.mkdir(PROFILE_DIRECTORY, 0o700, dir_fd=fd)
            os.fsync(fd)
        except FileExistsError:
            pass
        child = os.open(PROFILE_DIRECTORY, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
        private_records.check(os.fstat(child), True)
        _clean(child)
    except (OSError, ValueError) as error:
        if child is not None: os.close(child)
        raise _storage_failed(error) from None
    try:
        yield child
    finally:
        os.close(child)


def rollback_session(state_dir, adapter=None):
    """Apply the captured baseline again, whatever is active, and end the session."""
    with _exclusive(state_dir) as fd:
        session = _open(fd, leaving=True)
        switch = _switch(fd, session, adapter or OFFLINE, 'baseline', 'rollback')
        _step(session, 'rolled_back')
        _save(fd, session)
        return _status(session, result={'baseline_restored': True, **switch})


def cancel_session(state_dir, adapter=None):
    """End the session. The baseline is applied first if the candidate is, or may be, active."""
    with _exclusive(state_dir) as fd:
        session = _open(fd, leaving=True)
        needed = session['active_slot'] == 'candidate' or session['pending_slot'] is not None
        switch = _switch(fd, session, adapter or OFFLINE, 'baseline', 'cancel') if needed else {}
        _step(session, 'cancelled')
        _save(fd, session)
        return _status(session, result={'baseline_restored': needed, **switch})
