"""Runs the shared tools (capability_registry) against the Docker deployment (stdlib only).

Playback goes to Music Assistant (MA) over its JSON RPC. Sound settings go to the device
worker through the dashboard operations: propose, validate, ``audio.config.apply_direct``.
Nothing here needs a host approval record or a confirmation step. The hard limits are checked
twice: against the tool schema here, and by the worker, which alone owns the DAC and the
4-hour play cap.

Configuration (environment; an empty value counts as unset):
  GARAGE_MA_URL         Music Assistant base URL (falls back to MA_URL, then the Compose name)
  GARAGE_MA_TOKEN_FILE  private file with the MA token (falls back to MA_TOKEN_FILE)
  GARAGE_MA_TOKEN       the token itself; a file is preferred, the environment is easier to leak
  GARAGE_MA_PLAYER_ID   the one MA player that feeds the speakers; never a tool argument
  GARAGE_RECOVERY_STATUS_ROOT  optional: read-only mount of the recovery status directory
"""
import copy
import itertools
import json
import math
import os
import re
import secrets
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

from . import (audio_config, control_schema, dsp_model, listening_presets, listening_scenes, ma_enrollment,
               measurement_stimulus, playback_schedules, private_records, smart_diagnostics)
from .audio_recovery import collect_status
from .capability_registry import (ACCESS_LEVELS, BOUNDS, BRIDGE, CATEGORIES, CHANNELS, OPERATION, PLAY_CAP_SECONDS,
                                  READ, REGISTRY, CapabilityError)
from .dsp_snapshots import SnapshotStore
from .ops_mcp import health, music, recovery
from .ops_mcp.clients import MAClient
from .ops_mcp.errors import ConfigError, OpsError

DEFAULT_MA_URL = 'http://music-assistant:8095'
MA_TIMEOUT = 5.0
MAX_AUDIT_BYTES = 1024 * 1024
MAX_ACTIVITY_BYTES = 256 * 1024  # read per activity_list call, over both audit files
MAX_AUDIT_VALUES = 64  # numbers and flags kept per audit line
MAX_PLAYERS = 50
SLEEP_RETRY_SECONDS = (5, 15, 30)  # waits before each new try when the stop of the sleep timer fails
DEFAULT_LEVEL_DBFS = -30
SUB_MAX_HZ = audio_config.EQ_LIMITS['sub_freq_max']
MA_SETUP = {
    'token': 'Create a long-lived token in Music Assistant and store it in a private file (mode 600) named by '
             'GARAGE_MA_TOKEN_FILE; the Compose default is ma-token in the dashboard auth directory',
    'player': 'Set GARAGE_MA_PLAYER_ID to the Music Assistant player that feeds the speakers, then restart the '
              'dashboard; ma_enrollment_status lists the players once a token works',
}
MA_HINTS = {
    'ma_unreachable': ['Check that Music Assistant is running and that GARAGE_MA_URL is right'],
    'ma_authentication_failed': ['The token was rejected; create a new one in Music Assistant and replace it'],
    'ma_forbidden': ['The token lacks permission; use a token of a user who may control players'],
    'ma_credential_invalid': ['Store the token alone in a file owned by the dashboard user with mode 600'],
}
UNAVAILABLE = {'code': 'service_unavailable', 'message': 'The tool could not complete; no change is claimed',
               'requirements': ['Read system_status, then try again']}
# What to do about a device worker refusal (audio_public.REJECTION_REASONS).
WORKER_HINTS = {
    'hardware_apply_disabled': 'The owner policy file explicitly sets hardware_apply to false; only the owner can '
                               'change that. An absent file allows direct changes.',
    'measurement_disabled': 'The owner policy file explicitly sets measurement to false; only the owner can change '
                            'that. An absent file allows direct measurements.',
    'tuning_policy_invalid': 'The owner tuning policy file exists but cannot be used; the owner must fix or remove it.',
    'playback_active': 'Call playback_stop first.',
    'playback_paused': 'Call playback_stop first.',
    'playback_starting': 'Playback is starting. Call playback_stop, then try again.',
    'measurement_running': 'Wait for the measurement to end or call measurement_abort.',
    'measurement_interval': 'Wait a few seconds between measurements.',
    'no_sub_routed': 'No subwoofer output is routed in the active layout.',
    'role_not_routed': 'The active layout has no such speaker. Use a role of the layout in dsp_status; if that is not '
                       'yet its policy_layout, call audio_layout_apply first.',
    'layout_unconfigured': 'The active configuration does not use the outputs of the owner device policy, as before the '
                           'first speaker setup. Call audio_layout_apply first.',
    'trial_pending': 'An earlier change is still on trial. Call dsp_revert, or wait for it to expire.',
    'stale_proposal': 'Another change happened at the same time. Read dsp_status and try again.',
    'layout_differs_from_policy': 'The owner device policy declares another speaker layout for these outputs. '
                                  'Use the policy_layout in dsp_status; audio_layout_apply sets it.',
    'outputs_differ_from_policy': 'The owner device policy names other outputs. audio_layout_apply uses the right ones.',
    'tweeter_highpass_required': 'Ask the user for the crossover frequency of the tweeters, from the speaker or driver '
                                 'data sheet, and give it as tweeter_highpass_hz. Never guess it.',
    'tweeter_below_protection_floor': 'Use a higher tweeter_highpass_hz. Only the owner can change the floor in the '
                                      'tuning policy.',
    'level_above_cap': 'The owner policy sets a lower measurement level. Use a lower level_dbfs.',
    'nothing_to_revert': 'There is no earlier configuration to return to.',
    'interrupted': 'Stop ended this request before it finished; nothing was changed or started. Try again when ready.',
    'measurement_start_failed': 'The measurement could not start because its recording process stopped right away. '
                                'Check the audio interface and microphone, then try again.',
    'measurement_unavailable': 'Measurements are not available in the mode the audio worker is running in. '
                               'Check the audio service setup on the audio host.',
    'device_unavailable': 'The audio interface named in the owner device policy is not connected or not switched on. '
                          'Connect it and switch it on, then try again.',
    'device_changed': 'The connected audio interface is not the one the owner device policy describes, so nothing was '
                      'changed. Check that the right interface is connected to the same USB port.',
}


def _text(environ, *names):
    return next((environ[n].strip() for n in names if environ.get(n, '').strip()), None)


class _MusicAssistant(MAClient):
    """The ops MA client with a token from the environment or a private file."""

    def __init__(self, url, token, token_file, opener=None):
        super().__init__(SimpleNamespace(ma_url=url, ma_timeout=MA_TIMEOUT, ma_token_file=token_file), opener)
        self._literal = token

    def _token(self):
        if self._literal is None:
            try:
                return super()._token()
            except ConfigError as error:
                raise OpsError('ma_credential_invalid', error.message) from None
        if not self._literal.isascii() or any(c.isspace() or ord(c) < 33 for c in self._literal):
            raise OpsError('ma_credential_invalid', 'GARAGE_MA_TOKEN does not contain a usable token')
        return self._literal


class _Diagnostics:
    """The handlers of ``control_schema.DIAGNOSTIC_TOOLS``. Apart from ControlBridge, whose own handlers each
    have a tool in ``capability_registry.REGISTRY``."""

    def _readings(self, include_logs=True):
        """A snapshot for smart_diagnostics.analyze. A failed reading is ``{'error': ...}``."""
        def read(function, **arguments):
            value, error = self._try(lambda: function(**arguments))
            return value if error is None else {'error': error}
        playback = read(self.do_playback_status)
        ma = playback.get('music_assistant') or {}
        snapshot = {'worker': playback.get('worker') or {'error': playback.get('worker_error') or playback.get('error')},
                    'player': ma.get('player') or {'error': ma.get('error') or playback.get('error')},
                    'config': read(self._dsp_state), 'alsa': read(self.do_alsa_status),
                    'pipewire': read(self.do_pipewire_status), 'measurement': read(self.do_measurement_status),
                    'recovery': read(self.do_recovery_status)}
        if ma.get('player'):  # otherwise Music Assistant already failed; do not wait for it again
            snapshot['queue'] = read(self.do_playback_queue_get, limit=1).get('queue')
        if include_logs and self.host is not None:
            snapshot['logs'] = read(self.do_logs_read, lines=100, errors_only=True).get('lines')
        return snapshot

    def do_diagnostics_analyze(self, include_logs=True):
        snapshot = self._readings(include_logs)
        missing = {k: v['error'] for k, v in snapshot.items() if isinstance(v, dict) and set(v) == {'error'}}
        return {**smart_diagnostics.analyze(snapshot), 'unavailable_readings': missing}

    def _remedy(self, tool, arguments):
        if tool == 'dsp_revert' and not self._dsp_state().get('trial'):
            # Without a trial, dsp_revert would undo an accepted change.
            raise CapabilityError('no_trial_pending', 'The trial has already ended', ['Read dsp_status'])
        return self.call(tool, arguments)  # so that each fix is validated and in the audit log

    def do_diagnostics_remediate(self, dry_run=False):
        def execute(tool, arguments):
            reply, error = self._try(self._remedy, tool, arguments)
            return reply if error is None else {'ok': False, 'result': None, 'error': error}
        before = smart_diagnostics.analyze(self._readings())
        outcome = smart_diagnostics.run_safe_remediation(before, execute, dry_run=dry_run)
        after = smart_diagnostics.analyze(self._readings()) if outcome['actions_taken'] else before
        return {'before': smart_diagnostics.compact(before), 'after': smart_diagnostics.compact(after), **outcome,
                'resolved': after['healthy'] and not before['healthy'],
                'remaining_actions': after['recommended_actions'], 'audible_playback_claimed': False}


class _Scenes:
    """The handlers of ``control_schema.SCENE_TOOLS``; the scenes themselves are in ``listening_scenes``."""

    def _scene_store(self):
        if self.scenes is None:
            raise CapabilityError('scenes_unavailable', 'Custom scenes and scene changes are not available here',
                                  ['Use the dashboard, which keeps them in its state directory'])
        return self.scenes

    def _scene_plan(self, scene, spec, protection, active):
        """(configuration, notes, sub trim record), after a check that only EQ and speaker trims differ."""
        planned, notes, trim = listening_scenes.plan(scene, spec, protection, active)
        planned = self._allowed(planned)
        moved = set(self._difference(spec, planned)) - {'correction', 'alignment', 'sub_alignment'}
        if moved or self._fixed_differences(spec, planned):
            raise CapabilityError('outside_safe_limits', 'The scene would change more than EQ and trim',
                                  ['Report this; nothing was changed'])
        return planned, notes, trim

    def _scene_volume(self, ceiling, notes, dry_run=False):
        """Lower the volume to the ceiling of a scene. Never raises it, and a failure does not undo the scene."""
        if ceiling is None:
            return None
        level, error = self._try(lambda: self.do_audio_volume_get()['level'])
        lower = error is None and level is not None and level > ceiling
        if lower and not dry_run:
            _, error = self._try(self.do_audio_volume_set, ceiling)
        if error is not None or level is None:
            notes.append(f'the volume ceiling of {ceiling} % could not be applied; check the volume before Play')
        return {'ceiling': ceiling, 'current': level, 'lowered_to': ceiling if lower and error is None else None,
                'error': error}

    @staticmethod
    def _scene_summary(spec, active):
        return {'scene': active and active['id'], 'correction': spec.get('correction') or {},
                'sub_trim_db': listening_scenes.sub_trim(spec)}

    def _scene_active(self, active, configuration):
        """The public form of the active scene record. ``configuration``: the live one, or None if unknown."""
        return active and {
            **{k: active[k] for k in ('id', 'name', 'applied_at', 'expires_at', 'max_volume_pct')},
            'expired': active['expires_at'] is not None and active['expires_at'] <= self.clock(),
            'matches_configuration': None if configuration is None else
            self._bare(configuration) == self._bare(active['configuration'])}

    def do_scene_list(self):
        data, error = (listening_scenes.EMPTY, None) if self.scenes is None else self._try(self.scenes.read)
        data = data or listening_scenes.EMPTY
        active, revert = data['active'], data['revert']
        state = self._try(self._dsp_state)[0] if active else None
        return {'scenes': [listening_scenes.public(s) for s in (*listening_scenes.BUILTINS, *data['scenes'])],
                'active': self._scene_active(active, state and state['configuration']),
                'revert_available': revert is not None,
                'revert': revert and {'id': revert['id'], 'captured_at': revert['captured_at'],
                                      'previous_scene': revert['active'] and revert['active']['id']},
                'custom_scenes_error': error}

    def do_scene_preview(self, id):
        data, blocked = self._try(lambda: self._scene_store().read())
        data = data or listening_scenes.EMPTY
        if blocked and id not in listening_scenes.BUILTIN_IDS:
            self._scene_store().read()  # the scene cannot be looked up: report why
        scene = listening_scenes.find(id, data['scenes'])
        state = self._dsp_state()
        spec, notes, planned = state['configuration'], [], None

        def plan():
            return self._scene_plan(scene, self._editable(state), state.get('protection'), data['active'])
        found, refused = self._try(plan)
        if found:
            planned, notes, _ = found
        changes = planned is not None and self._bare(planned) != self._bare(spec)
        try:
            before = self._scene_summary(spec, data['active'])
        except (ValueError, KeyError, TypeError):  # a layout this dashboard does not know
            before = {'scene': None, 'correction': {}, 'sub_trim_db': None}
        return {'scene': listening_scenes.public(scene), 'can_apply': not (blocked or refused),
                'blocked_by': refused or blocked, 'would_change': changes,
                'diff': self._difference(spec, planned) if changes else {}, 'before': before,
                'after': planned and self._scene_summary(planned, scene),
                'volume': self._scene_volume(scene['max_volume_pct'], notes, dry_run=True),
                'safety': {'passed': planned is not None,
                           'checks': [] if planned is None else [
                               'cut-only EQ and sub trim, inside the worker limits',
                               'headroom, crossover, outputs, polarity and a tweeter high-pass stay as they are',
                               'no scene setting reaches the limiter, protection, measurement levels or the play cap'],
                           'problems': [refused['message']] if refused else []},
                'notes': notes, 'would_stop_playback': changes, 'would_start_playback': False}

    def do_scene_save(self, **fields):
        scene = listening_scenes.create(**fields)
        created = self._scene_store().save(scene)
        return {'saved': True, 'created': created, 'scene': listening_scenes.public(scene)}

    def do_scene_delete(self, id):
        if id in listening_scenes.BUILTIN_IDS:
            raise listening_scenes.builtin_refusal(id)
        return {'deleted': True, 'scene': listening_scenes.public(self._scene_store().delete(id))}

    def _scene_change(self, build):
        """Change the configuration and the scene state together: (change, before, after).

        ``build(spec, protection, stored)`` returns (configuration, active, revert). That state is saved
        first, so nothing is applied when it cannot be; it is taken back when the change then fails.
        """
        store, done = self._scene_store(), {}

        def mutate(spec, protection):
            stored = store.read()
            planned, active, revert = build(spec, protection, stored)
            store.set_state(active, revert)
            done.update(stored=stored, planned=planned, revert=revert,
                        before=self._scene_summary(spec, stored['active']), after=self._scene_summary(planned, active))
            return planned
        with self.scene_lock:
            try:
                change = self._change(mutate)
            except Exception:
                if done:
                    self._scene_restore_state(store, **done)
                raise
        if change['changed']:
            change['undo'] = 'scene_revert' if done['revert'] else 'dsp_revert'
        return {'physically_verified': False, **change, 'before': done['before'], 'after': done['after'],
                'playback_started': False}

    def _scene_restore_state(self, store, stored, planned, revert, **_):
        """After a failed change. The worker may have accepted it although its answer was lost."""
        state, _ = self._try(self._dsp_state)
        if state is None:
            keep = revert is not None  # not known: keep whichever state has a snapshot to go back to
        else:
            keep = self._bare(state['configuration']) == self._bare(planned)
        if not keep:
            self._try(store.set_state, stored['active'], stored['revert'])

    def do_scene_apply(self, id):
        found = {}

        def build(spec, protection, stored):
            scene, active, now = listening_scenes.find(id, stored['scenes']), stored['active'], self.clock()
            planned, notes, trim = self._scene_plan(scene, spec, protection, active)
            revert = stored['revert']
            # Applying the active scene again changes nothing, so it must not replace the way back.
            if not (revert and active and active['id'] == id and self._bare(planned) == self._bare(spec)):
                revert = {'id': secrets.token_hex(16), 'captured_at': now, 'configuration': spec, 'active': active}
            minutes = scene['duration_minutes']
            found.update(scene=scene, notes=notes, snapshot_id=revert['id'])
            return planned, {'id': id, 'name': scene['name'], 'applied_at': now,
                             'expires_at': None if minutes is None else now + minutes * 60,
                             'max_volume_pct': scene['max_volume_pct'], 'configuration': planned,
                             'sub_trim': trim}, revert
        change = self._scene_change(build)
        scene, notes = found['scene'], found['notes']
        return {**change, 'scene': listening_scenes.public(scene), 'snapshot_id': found['snapshot_id'],
                'volume': self._scene_volume(scene['max_volume_pct'], notes), 'notes': notes}

    def do_scene_revert(self):
        found = {}

        def build(spec, _protection, stored):
            revert = stored['revert']
            if revert is None:
                raise CapabilityError('no_scene_snapshot', 'There is no scene to revert',
                                      ['scene_apply keeps one snapshot, and scene_revert uses it up. dsp_revert undoes '
                                       'the last DSP change'])
            found.update(revert)
            return self._compatible(spec, revert['configuration']), revert['active'], None
        change = self._scene_change(build)
        return {**change, 'reverted': True, 'snapshot_id': found['id'],
                'active': self._scene_active(found['active'], found['configuration'])}


class _Schedules:
    """The handlers of ``control_schema.SCHEDULE_TOOLS``; the decisions are made in ``playback_schedules``.

    Every action goes through ``call``, so it has the checks and the audit line of the tool that does it.
    """

    def _schedule_store(self):
        if self.schedules is None:
            raise CapabilityError('schedules_unavailable', 'Quiet hours and the stored sleep timer are not available here',
                                  ['Use the dashboard, which keeps them in its state directory'])
        return self.schedules

    def do_schedule_list(self):
        data, error = self._try(lambda: self._schedule_store().read())
        data = data or playback_schedules.EMPTY
        return {'rules': list(data['rules']), 'timezone': self.timezone or 'host_local', 'schedules_error': error,
                'sleep_timer': playback_schedules.public_timer(data['sleep_timer'], self.clock())}

    def do_schedule_save(self, **fields):
        rule, store = playback_schedules.create_rule(**fields), self._schedule_store()
        scene, notes = rule['scene_id'], []
        if scene is not None:
            custom = () if scene in listening_scenes.BUILTIN_IDS else self._scene_store().read()['scenes']
            listening_scenes.find(scene, custom)
            if rule['action'] == 'stop_playback':
                notes.append('the scene is not used: this rule stops playback')
        elif rule['max_volume_pct'] is None and rule['action'] == 'cap_and_scene':
            notes.append('the rule has no effect: it has no max_volume_pct, no scene_id and does not stop playback')
        return {'saved': True, 'created': store.save(rule), 'rule': rule, 'notes': notes}

    def do_schedule_delete(self, id):
        return {'deleted': True, 'rule': self._schedule_store().delete(id)}

    def do_sleep_timer_set(self, **fields):
        timer = playback_schedules.create_timer(self.clock(), **fields)
        previous = self._schedule_store().set_timer(timer)
        return {'replaced': previous is not None,
                'sleep_timer': playback_schedules.public_timer(timer, timer['started_at'])}

    def do_sleep_timer_cancel(self):
        removed = playback_schedules.public_timer(self._schedule_store().set_timer(None), self.clock())
        return {'was_active': removed is not None and removed['active'], 'removed': removed}

    def _schedule_silent(self, action):
        """Why there is nothing to stop or pause, or None. If that is not certain, the action goes ahead."""
        status = self.do_playback_status()
        ma, quiet = status['music_assistant'], ('off',) if action == 'stop' else ('off', 'paused')
        player = not ma['configured'] or (ma['player'] or {}).get('state') in ('idle', *quiet)
        silent = player and (status['worker'] or {}).get('state') in quiet
        return 'nothing is playing' if silent else None

    def _schedule_volume(self, ceiling):
        level = self.do_audio_volume_get()['level']
        if level is None:
            raise CapabilityError('volume_unknown', 'The player does not report its volume', ['Read playback_status'])
        return f'the volume is {level} %, not above {ceiling} %' if level <= ceiling else None

    def _schedule_scene(self, scene, notes):
        preview = self.do_scene_preview(scene)
        blocked = preview['blocked_by']
        if blocked:
            raise CapabilityError(blocked['code'], blocked['message'], blocked['requirements'],
                                  **blocked.get('details', {}))
        if preview['would_change']:
            notes.append('the scene changes the sound configuration: that stops current playback and takes effect at '
                         'the next Play')
        elif preview['before']['scene'] == scene:
            return 'the scene is already active'
        return None

    def _schedule_act(self, action, sources, check, tool, arguments, apply):
        """One entry of ``actions``. ``check`` returns why nothing has to be done, or None."""
        reason, error = self._try(check)
        status = 'unchanged' if reason else 'planned'
        if apply and error is None and reason is None:
            status, error = 'done', self.call(tool, arguments)['error']
        if error is not None:
            status, reason = 'skipped', error['message']
        return {'action': action, 'status': status, 'sources': sources, 'reason': reason, 'error': error}

    def do_schedule_evaluate(self, now=None, apply=False, timezone=None):
        zone = timezone or self.timezone
        moment = playback_schedules.local_time(self.clock() if now is None else now, zone)
        with self.schedule_lock:  # two callers at once must not carry out the same outcome twice
            return self._schedule_evaluate(self._schedule_store().read(), moment, zone, apply)

    def _schedule_evaluate(self, data, moment, zone, apply):
        found, actions, notes, cleared = playback_schedules.evaluate(data, moment), [], [], False
        playback, scene, ceiling = found['playback_action'], found['scene_id'], found['volume_ceiling_pct']
        if found['scenes_not_used']:
            notes.append('several active rules have a scene; not used: ' + ', '.join(found['scenes_not_used']))
        if playback is not None:  # silence first, whatever happens to the rest
            actions.append(self._schedule_act('playback_' + playback, found['playback_sources'],
                                              lambda: self._schedule_silent(playback), 'playback_' + playback, {}, apply))
            if apply and data['sleep_timer'] and found['sleep_timer']['expired'] and actions[0]['status'] != 'skipped':
                # A timer that could not act stays, so that the next call tries again.
                _, error = self._try(self.schedules.finish_timer, data['sleep_timer'])
                cleared = error is None
                if error is not None:
                    notes.append('the expired sleep timer could not be removed and will act again: ' + error['message'])
        if ceiling is not None:
            actions.append(self._schedule_act('volume_cap', found['volume_sources'], lambda: self._schedule_volume(ceiling),
                                              'audio_volume_set', {'level': ceiling}, apply))
        if scene is not None and playback == 'stop':
            actions.append({'action': 'scene_apply', 'status': 'skipped', 'sources': found['scene_sources'],
                            'reason': 'a stop wins over a scene', 'error': None})
        elif scene is not None:  # it also lowers the volume to its own ceiling, and never raises it
            actions.append(self._schedule_act('scene_apply', found['scene_sources'],
                                              lambda: self._schedule_scene(scene, notes), 'scene_apply', {'id': scene}, apply))
        return {'evaluated_at': moment.isoformat(), 'timezone': zone or 'host_local', 'applied': apply,
                **{k: found[k] for k in ('active_rules', 'sleep_timer', 'volume_ceiling_pct', 'scene_id',
                                         'playback_action')},
                'sleep_timer_cleared': cleared, 'actions': actions, 'notes': notes, 'playback_started': False}


class ControlBridge(_Diagnostics, _Scenes, _Schedules):
    """``call(name, arguments)`` runs one tool and always returns an ``{ok, result, error}`` envelope.

    ``execute``: ``Application.execute`` (or a stand-in): the only route to the device worker.
    ``host``: an ``ops_mcp.context.Context`` where this runs on the audio host; without it the
    host-only tools answer with a structured ``host_service_required``.
    ``timezone``: the IANA time zone of the quiet-hours rules; None is the zone of this host.
    """

    def __init__(self, execute, *, environ=None, audit_path=None, host=None, registry=REGISTRY, opener=None,
                 clock=time.time, sound_cards=Path('/proc/asound/cards'), timer_factory=threading.Timer,
                 monotonic=time.monotonic, timezone=None):
        self.execute, self.host, self.clock = execute, host, clock
        self.registry = control_schema.extend(registry)  # a copy; the shared REGISTRY is not changed
        self.monotonic = monotonic
        self.environ = os.environ if environ is None else environ
        self.audit_path = None if audit_path is None else Path(audit_path)
        self.opener, self.sound_cards = opener, sound_cards
        self.dsp_lock, self.audit_lock = threading.Lock(), threading.Lock()
        self.snapshots = None if audit_path is None else SnapshotStore(
            self.audit_path.with_name('dsp-snapshots.json'), clock)
        self.scenes = None if audit_path is None else listening_scenes.SceneStore(
            self.audit_path.with_name('listening-scenes.json'))
        self.scene_lock = threading.Lock()
        self.schedules = None if audit_path is None else playback_schedules.ScheduleStore(
            self.audit_path.with_name('playback-schedules.json'))
        self.schedule_lock, self.timezone = threading.Lock(), timezone
        # The sleep timer: one (timer, minutes, monotonic end) at most, and how the last one ended.
        # Reentrant, so that a timer that fires inside its own start() cannot deadlock.
        self.timer_factory, self.sleep_lock = timer_factory, threading.RLock()
        self.sleep, self.sleep_ended = None, None

    # ---- entry point -------------------------------------------------------------------
    def call(self, name, arguments=None):
        spec = None
        try:
            spec, arguments = self.registry.validate(name, arguments)
            if spec.handler_key.startswith(OPERATION):
                result = self._run(spec.handler_key[len(OPERATION):], arguments)
            else:
                result = getattr(self, 'do_' + spec.handler_key[len(BRIDGE):])(**arguments)
            envelope = {'ok': True, 'result': result, 'error': None}
        except (CapabilityError, OpsError) as error:
            envelope = {'ok': False, 'result': None, 'error': self._failure(error)}
        except Exception:  # never leak internals, paths or credentials to a tool caller
            envelope = {'ok': False, 'result': None, 'error': dict(UNAVAILABLE)}
        if spec is not None and spec.access_level != READ:
            self._audit(spec, arguments, envelope)
        return envelope

    @classmethod
    def _numbers(cls, schema, arguments, prefix=''):
        """The numbers and flags in ``arguments`` as (dotted name, value). Text and lists are dropped. Only
        names that the schema itself declares are followed, so no caller text can become a name."""
        for name, child in schema.get('properties', {}).items():
            value = arguments.get(name)
            if isinstance(value, (bool, int, float)):
                yield prefix + name, value
            elif isinstance(value, dict):
                yield from cls._numbers(child, value, f'{prefix}{name}.')

    def _audit(self, spec, arguments, envelope):
        """One JSON line per action, for the owner to read later. Never blocks or fails the action.
        Only numbers and flags are kept from the arguments, never text."""
        if self.audit_path is None:
            return
        try:
            kept = dict(itertools.islice(self._numbers(spec.input_schema, arguments or {}), MAX_AUDIT_VALUES))
            error = envelope['error'] or {}
            line = json.dumps({'time': self.clock(), 'tool': spec.name, 'access': spec.access_level,
                               'ok': envelope['ok'], 'code': error.get('code'), 'arguments': kept})
            with self.audit_lock:
                if os.path.exists(self.audit_path) and os.path.getsize(self.audit_path) > MAX_AUDIT_BYTES:
                    os.replace(self.audit_path, self.audit_path.with_suffix('.1'))  # keep one older file
                fd = os.open(self.audit_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
                try:
                    os.write(fd, line.encode() + b'\n')
                finally:
                    os.close(fd)
        except (OSError, ValueError, TypeError):
            pass

    def _run(self, operation, arguments=None):
        """One dashboard operation: its result, or CapabilityError with the same code."""
        envelope = self.execute(operation, arguments or {})
        if envelope['ok']:
            return envelope['result']
        error = envelope['error']
        reason = error.get('reason')
        hint = WORKER_HINTS.get(reason)
        details = {'reason': reason} if reason else {}
        raise CapabilityError(error['code'], error['message'],
                              [hint] if hint else error.get('requirements', []), **details)

    @staticmethod
    def _failure(error):
        payload = error.payload()
        return payload if 'requirements' in payload else {**payload, 'requirements': MA_HINTS.get(error.code, [])}

    def _try(self, function, *args):
        """(value, None) or (None, error payload), for reads that report partial results."""
        try:
            return function(*args), None
        except (CapabilityError, OpsError) as error:
            return None, self._failure(error)
        except Exception:  # e.g. a truncated HTTP reply; the other half of the report still counts
            return None, dict(UNAVAILABLE)

    # ---- Music Assistant ---------------------------------------------------------------
    def _ma_settings(self):
        env = self.environ
        url = (_text(env, 'GARAGE_MA_URL', 'MA_URL') or DEFAULT_MA_URL).rstrip('/')
        files = [p for p in (_text(env, 'GARAGE_MA_TOKEN_FILE'), _text(env, 'MA_TOKEN_FILE')) if p]
        return SimpleNamespace(url=url, token=_text(env, 'GARAGE_MA_TOKEN'), player=_text(env, 'GARAGE_MA_PLAYER_ID'),
                               token_file=next((p for p in files if os.path.lexists(p)), None))

    def _ma_missing(self, settings, need_player=True):
        missing = []
        if settings.token is None and settings.token_file is None:
            missing.append('token')
        if need_player and settings.player is None:
            missing.append('player')
        return missing

    def _ma(self, need_player=True):
        """A context for ops_mcp.music, limited to the one configured player."""
        settings = self._ma_settings()
        missing = self._ma_missing(settings, need_player)
        if missing:
            raise CapabilityError('ma_not_configured', 'Music Assistant is not configured for playback control',
                                  [MA_SETUP[m] for m in missing], missing=missing)
        parts = urlsplit(settings.url)
        if parts.scheme not in ('http', 'https') or not parts.hostname or parts.username or parts.password:
            raise CapabilityError('ma_url_invalid', 'GARAGE_MA_URL must be a plain http(s) URL without credentials',
                                  ['Correct GARAGE_MA_URL'])
        client = _MusicAssistant(settings.url, settings.token, settings.token_file, self.opener)
        return SimpleNamespace(player=settings.player, clients=SimpleNamespace(ma=client), config=SimpleNamespace(
            ma_players=[settings.player] if settings.player else [],
            policy=SimpleNamespace(ma_volume_max=BOUNDS['volume'][1])))

    @staticmethod
    def _raw_players(ctx):
        players = ctx.clients.ma.call('players/all')
        return [p for p in players if isinstance(p, dict)] if isinstance(players, list) else []

    def _raw_player(self, ctx, players=None):
        for player in self._raw_players(ctx) if players is None else players:
            if player.get('player_id') == ctx.player:
                return player
        raise CapabilityError('ma_player_not_found', 'Music Assistant does not know the configured player',
                              ['Compare GARAGE_MA_PLAYER_ID with the players in ma_enrollment_status'])

    def _player(self, ctx):
        raw = self._raw_player(ctx)
        value = music._player(raw, ctx.config.ma_players)
        value['sources'] = [{'id': s.get('id'), 'name': s.get('name')} for s in raw.get('source_list') or []
                            if isinstance(s, dict) and not s.get('passive')]
        return value

    @staticmethod
    def _group_members(raw):
        """The other players in this player's group. Newer servers name the field group_members; a leader's
        list starts with the leader itself."""
        value = raw.get('group_members') or raw.get('group_childs')
        return [p for p in value if isinstance(p, str) and p != raw.get('player_id')] if isinstance(value, list) else []

    def _play_cap(self):
        status, _ = self._try(self._run, 'audio.status')
        return {'limit_seconds': PLAY_CAP_SECONDS, 'extendable': False,
                'remaining_seconds': (status or {}).get('deadline_remaining')}

    def _transport(self, command):
        ctx = self._ma()
        music.transport(ctx, {'player_id': ctx.player, 'command': command})
        return {'submitted': True, 'command': command, 'player_id': ctx.player, 'audible_playback_claimed': False,
                'play_cap': self._play_cap()}

    @staticmethod
    def _media_uri(uri):
        parts = urlsplit(uri)
        if (not re.fullmatch(r'[A-Za-z][A-Za-z0-9_.+-]*:[^\s\x00-\x1f\x7f]+', uri) or uri.lower().startswith('file:')
                or '@' in parts.netloc or (parts.scheme in ('http', 'https') and not parts.hostname)):
            raise CapabilityError('invalid_media_uri', 'uri must be a media URI or an http(s) URL without credentials',
                                  ['Use a uri from playback_search or playback_browse'])
        return uri

    # ---- playback ----------------------------------------------------------------------
    def do_playback_status(self):
        def player():
            return self._player(self._ma())
        value, error = self._try(player)
        worker, worker_error = self._try(self._run, 'audio.status')
        return {'music_assistant': {'configured': (error or {}).get('code') != 'ma_not_configured', 'player': value,
                                    'error': error},
                'worker': worker, 'worker_error': worker_error,
                'play_cap': {'limit_seconds': PLAY_CAP_SECONDS, 'extendable': False,
                             'remaining_seconds': (worker or {}).get('deadline_remaining')}}

    def do_playback_play(self, uri=None, option='play', radio_mode=False):
        if uri is None:
            return self._transport('play')
        self._media_uri(uri)
        ctx = self._ma()
        music.play_media(ctx, {'player_id': ctx.player, 'uri': uri, 'option': option, 'radio_mode': radio_mode})
        return {'submitted': True, 'command': 'play_media', 'option': option, 'uri': uri, 'player_id': ctx.player,
                'audible_playback_claimed': False, 'play_cap': self._play_cap()}

    def do_playback_pause(self):
        value, error = self._try(self._transport, 'pause')
        if error is None:
            return value
        return {'submitted': True, 'command': 'pause', 'fallback': 'device_worker', 'worker': self._run('audio.pause'),
                'music_assistant_error': error}

    def do_playback_stop(self):
        # The worker first: it silences the DAC whatever state Music Assistant is in.
        worker, worker_error = self._try(self._run, 'audio.stop')
        player, player_error = self._try(self._transport, 'stop')
        if worker_error is not None:
            raise CapabilityError(worker_error['code'], 'The device worker did not confirm the stop',
                                  ['Try again; if sound continues, switch the amplifier off'],
                                  music_assistant_stop_submitted=player_error is None)
        return {'stopped': True, 'worker': worker, 'music_assistant': {'submitted': player_error is None,
                                                                       'error': player_error}}

    def do_playback_next(self):
        return self._transport('next')

    def do_playback_previous(self):
        return self._transport('previous')

    def do_playback_queue_get(self, limit=20, offset=0):
        ctx = self._ma()
        return music.queue(ctx, {'player_id': ctx.player, 'limit': limit, 'offset': offset})

    def do_playback_queue_add(self, uri, position='end'):
        self._media_uri(uri)
        ctx = self._ma()
        music.play_media(ctx, {'player_id': ctx.player, 'uri': uri, 'option': 'add' if position == 'end' else 'next'})
        return {'submitted': True, 'uri': uri, 'position': position}

    def do_playback_queue_clear(self):
        ctx = self._ma()
        ctx.clients.ma.call('player_queues/clear', {'queue_id': ctx.player})
        return {'submitted': True}

    def do_playback_search(self, **arguments):
        return music.search(self._ma(need_player=False), arguments)

    def do_playback_browse(self, path=None):
        ctx = self._ma(need_player=False)
        items = ctx.clients.ma.call('music/browse', {'path': path} if path else {})
        entries = [{k: i.get(k) for k in ('name', 'path', 'uri', 'media_type') if i.get(k) is not None}
                   for i in (items if isinstance(items, list) else []) if isinstance(i, dict)]
        return {'path': path, 'items': entries[:200], 'truncated': len(entries) > 200}

    def do_playback_source_switch(self, source):
        ctx = self._ma()
        sources = self._player(ctx)['sources']
        match = (next((s for s in sources if s['id'] == source), None)
                 or next((s for s in sources if str(s['name']).casefold() == source.casefold()), None))
        if match is None:
            raise CapabilityError('source_not_found', 'The player has no such selectable source',
                                  ['Use one of the available sources'], available=sources)
        ctx.clients.ma.call('players/cmd/select_source', {'player_id': ctx.player, 'source': match['id']})
        return {'submitted': True, 'source': match, 'audible_playback_claimed': False, 'play_cap': self._play_cap()}

    # ---- other rooms -------------------------------------------------------------------
    def do_playback_players_list(self):
        ctx = self._ma(need_player=False)
        # The garage first, so that the bound can never hide it.
        players = sorted(self._raw_players(ctx), key=lambda p: ctx.player is None or p.get('player_id') != ctx.player)
        return {'players': [{'player_id': p.get('player_id'), 'name': p.get('display_name') or p.get('name'),
                             **{k: p.get(k) for k in ('available', 'state', 'volume_level')},
                             'group_childs': self._group_members(p), 'synced_to': p.get('synced_to'),
                             'is_garage_player': ctx.player is not None and p.get('player_id') == ctx.player}
                            for p in players[:MAX_PLAYERS]], 'truncated': len(players) > MAX_PLAYERS}

    def do_playback_group_set(self, member_player_ids):
        # The leader is always the configured player, so the garage can never be attached to another one.
        ctx = self._ma()
        if ctx.player in member_player_ids:
            raise CapabilityError('invalid_arguments', 'The garage player leads the group and cannot be a member of it',
                                  ['List only the other rooms'])
        players = self._raw_players(ctx)
        garage = self._raw_player(ctx, players)
        leader = garage.get('synced_to')
        if leader and leader != ctx.player:
            raise CapabilityError('garage_player_grouped', 'The garage player follows another player, so it cannot lead '
                                  'a group now; nothing was changed',
                                  ['Take the garage player out of that group in Music Assistant, then try again'],
                                  synced_to=leader)
        if member_player_ids:
            available = {p.get('player_id') for p in players if p.get('available') is True}
            missing = [p for p in member_player_ids if p not in available]
            if missing:
                raise CapabilityError('ma_player_not_found', 'Music Assistant has no such available player',
                                      ['Use player ids from playback_players_list that are available'], players=missing)
            ctx.clients.ma.call('players/cmd/group_many', {'target_player': ctx.player,
                                                           'child_player_ids': member_player_ids})
            result = {'submitted': True, 'members': member_player_ids}
        else:
            children, failed = self._group_members(garage), {}
            for child in children:  # one room that fails does not keep the others in the group
                _, error = self._try(ctx.clients.ma.call, 'players/cmd/ungroup', {'player_id': child})
                if error is not None:
                    failed[child] = error
            if failed:
                error = next(iter(failed.values()))
                raise CapabilityError(error['code'], 'Not every room could be taken out of the group',
                                      error['requirements'], players=list(failed),
                                      ungrouped=[c for c in children if c not in failed])
            result = {'submitted': bool(children), 'members': [], 'ungrouped': children}
        return {**result, 'audible_playback_claimed': False, 'play_cap': self._play_cap()}

    # ---- sleep timer -------------------------------------------------------------------
    def _sleep_status(self):
        with self.sleep_lock:
            sleep, ended = self.sleep, self.sleep_ended
        return {'active': sleep is not None, 'minutes': sleep and sleep[1],
                'remaining_seconds': sleep and round(max(0, sleep[2] - self.monotonic()), 1),
                'last_ended': ended, 'play_cap': self._play_cap()}

    def do_playback_sleep_timer_set(self, minutes):
        with self.sleep_lock:
            old = self.sleep
            if minutes:
                self._sleep_arm(minutes * 60, minutes)  # if this fails, the old one still runs
            else:
                self.sleep = None
            if old is not None:
                old[0].cancel()
        return self._sleep_status()

    def _sleep_arm(self, seconds, minutes, retry=0):
        """Start a timer and make it the current one; the caller holds ``sleep_lock``."""
        before = self.sleep
        timer = self.timer_factory(seconds, lambda: self._sleep_fire(new, retry))
        timer.daemon = True
        self.sleep = new = (timer, minutes, self.monotonic() + seconds)
        try:
            timer.start()
        except Exception:
            self.sleep = before
            raise

    def do_playback_sleep_timer_get(self):
        return self._sleep_status()

    def _sleep_fire(self, sleep, retry):
        with self.sleep_lock:
            if self.sleep is not sleep:  # cancelled or replaced while this one was already firing
                return
        reply = self.call('playback_stop')  # through call(), so the stop is in the audit log
        with self.sleep_lock:
            self.sleep_ended = {'time': self.clock(), 'stopped': reply['ok'],
                                'code': (reply['error'] or {}).get('code')}
            if self.sleep is not sleep:  # cancelled or replaced during the stop: that decision counts
                return
            self.sleep = None
            if not reply['ok'] and retry < len(SLEEP_RETRY_SECONDS):
                # Shown and cancelled like any sleep timer. It only ever stops; the play cap still applies.
                self._sleep_arm(SLEEP_RETRY_SECONDS[retry], sleep[1], retry + 1)

    # ---- volume ------------------------------------------------------------------------
    def do_audio_volume_get(self):
        player = self._player(self._ma())
        return {'level': player.get('volume_level'), 'muted': player.get('volume_muted'), 'range': list(BOUNDS['volume'])}

    def do_audio_volume_set(self, level):
        ctx = self._ma()
        music.set_volume(ctx, {'player_id': ctx.player, 'level': level})
        return {'requested': level, 'readback': self._try(self.do_audio_volume_get)[0]}

    def do_audio_mute_set(self, muted):
        value, error = self._try(self._ma)
        if error is not None:
            raise CapabilityError(error['code'], error['message'], [
                *(['For silence now, call playback_stop; it works without Music Assistant'] if muted else []),
                *error['requirements']], **error.get('details', {}))
        music.set_mute(value, {'player_id': value.player, 'muted': muted})
        return {'requested': muted, 'readback': self._try(self.do_audio_volume_get)[0]}

    # ---- DSP ---------------------------------------------------------------------------
    def _dsp_state(self):
        state = self._run('audio.config.get')
        if not isinstance(state.get('configuration'), dict):
            raise CapabilityError('dsp_readback_unavailable', 'The device worker does not report its configuration',
                                  ['Update the audio worker image'])
        return state

    def _editable(self, state):
        if state.get('trial'):
            raise CapabilityError('trial_pending', 'An earlier change is still on trial', [WORKER_HINTS['trial_pending']],
                                  seconds_remaining=state['trial'].get('seconds_remaining'))
        try:
            # The worker applies its device's own channel count; here only the form matters.
            return audio_config.validate_spec(state['configuration'], audio_config.MAX_CHANNELS)
        except (ValueError, KeyError, TypeError):
            raise CapabilityError('layout_not_supported', 'This tool cannot edit the active speaker layout',
                                  ['Read dsp_status; the dashboard and the audio worker may be different versions']) from None

    def _change(self, mutate):
        """Read the accepted configuration, change it, and make it the accepted one."""
        with self.dsp_lock:
            state = self._dsp_state()
            spec = self._editable(state)
            spec = mutate(spec, state.get('protection')) or spec  # edits in place, or returns a new one
            return self._apply(state, spec)

    @staticmethod
    def _allowed(spec):
        try:
            return audio_config.validate_spec(spec, audio_config.MAX_CHANNELS)
        except (ValueError, KeyError, TypeError) as error:
            reason = error if isinstance(error, ValueError) else 'it is not a complete configuration'
            raise CapabilityError('outside_safe_limits', f'The resulting configuration is not allowed: {reason}',
                                  ['Keep every value inside the limits in system_capabilities']) from None

    def _apply(self, state, spec):
        spec = self._allowed(spec)
        if self._bare(spec) == self._bare(state['configuration']):
            return {'changed': False, 'revision': state['revision'], 'diff': {}}
        proposal = self._run('audio.config.propose', {'configuration': spec})
        identity = {'proposal_id': proposal['proposal_id']}
        self._run('audio.config.validate', identity)
        try:
            accepted = self._run('audio.config.apply_direct', identity)
        except CapabilityError as error:
            if error.code == 'audio_operation_rejected' and 'reason' not in error.details:
                error.requirements = ['The audio worker may be older than this dashboard and not know direct changes; '
                                      'redeploy the audio image']
            raise
        return {'changed': True, 'revision': accepted['revision'], 'diff': proposal['diff'],
                'playback_stopped': True, 'takes_effect': 'next Play', 'undo': 'dsp_revert',
                'physically_verified': False}

    @staticmethod
    def _bare(spec):
        """No correction, a null one and an empty one are the same sound."""
        return {k: v for k, v in spec.items() if k != 'correction' or
                (any(v.values()) if isinstance(v, dict) else v is not None)}

    @staticmethod
    def _require_sub(spec):
        if not dsp_model.speakers(spec, 'sub'):
            raise CapabilityError('no_sub_routed', WORKER_HINTS['no_sub_routed'],
                                  ['A subwoofer setting needs a layout with a routed subwoofer'])

    def do_audio_sub_trim_set(self, trim_db):
        def mutate(spec, _protection):
            self._require_sub(spec)
            current, subs = dsp_model.alignment_of(spec), dsp_model.speakers(spec, 'sub')
            loudest = max(current[role]['trim_db'] for role in subs)
            for role in subs:  # two subs move together: a level difference between them is kept
                value = {**current[role], 'trim_db': round(trim_db + current[role]['trim_db'] - loudest, 6)}
                if 'outputs' in spec:
                    spec.setdefault('alignment', {})[role] = value
                else:
                    spec['sub_alignment'] = value
        return self._change(mutate)

    def do_audio_speaker_align_set(self, speakers):
        effective = {}

        def mutate(spec, protection):
            current = dsp_model.alignment_of(spec)
            unrouted = [name for name in speakers if not dsp_model.speakers(spec, name)]
            if unrouted:
                raise CapabilityError('channel_not_routed', 'The active layout drives no such speaker: '
                                      + ', '.join(unrouted), ['Use left, right, sub or a routed role'],
                                      routed=list(current))
            wanted = {}
            for field, pick in (('delay_ms', min), ('trim_db', max)):
                values = {role: value[field] for role, value in current.items()}
                given = set()
                for name, change in speakers.items():
                    if field not in change:
                        continue
                    roles = dsp_model.speakers(spec, name)
                    if given & set(roles):
                        raise CapabilityError('invalid_arguments', f'{name}: this speaker is given two {field} values',
                                              ['Name each speaker once, by channel or by role'])
                    given.update(roles)
                    # Speakers of one channel move together: a difference between them is kept.
                    reference = pick(current[role][field] for role in roles)
                    values.update({role: change[field] + current[role][field] - reference for role in roles})
                wanted[field] = values
            # Every routed speaker has a value here, so the conversion shifts no other speaker.
            result = dsp_model.alignment_to_worker_spec(wanted['delay_ms'], wanted['trim_db'], spec, protection)
            spec = self._convert(result, 'outside_safe_limits', 'The resulting configuration is not allowed: ',
                                 'Keep every value inside the limits in system_capabilities')
            effective.update(notes=result['notes'], alignment=dsp_model.alignment_of(spec))
            return spec
        return {**self._change(mutate), **effective}

    def do_audio_crossover_set(self, frequency_hz=None, **corners):
        if frequency_hz is not None and corners:
            raise CapabilityError('invalid_arguments', 'Give frequency_hz, or the split corners, not both',
                                  ['Use frequency_hz alone for one shared corner'])

        def mutate(spec, _protection):
            self._require_sub(spec)  # so a bi-amp tweeter high-pass is out of reach of this tool
            if frequency_hz is not None:
                spec['crossover_hz'] = frequency_hz
                spec.pop('crossover', None)
            else:
                corner = spec.get('crossover_hz', audio_config.DEFAULT['crossover_hz'])
                shared = dict.fromkeys(audio_config.CROSSOVER_LIMITS, corner)
                spec['crossover'] = {**shared, **spec.get('crossover', {}), **corners}
        return self._change(mutate)

    @staticmethod
    def _tweeter_floor(protection, corner):
        """The protection floor (Hz) for tweeters; refuses a corner below it. The worker checks it again."""
        if not isinstance(protection, dict):  # an unusable policy file: the floor is not known
            raise CapabilityError('tuning_policy_invalid', 'The tweeter protection floor cannot be read',
                                  [WORKER_HINTS['tuning_policy_invalid']])
        floor = protection.get('tweeter_highpass_hz', audio_config.TWEETER_HIGHPASS_MIN_HZ)
        if corner < floor:
            raise CapabilityError('tweeter_below_protection_floor', 'The tweeter high-pass is below the protection '
                                  f'floor of {floor:g} Hz', [WORKER_HINTS['tweeter_below_protection_floor']],
                                  minimum=floor)
        return floor

    @staticmethod
    def _biamp_corners(given):
        return {'type' if name == 'crossover_type' else name: value for name, value in given.items()}

    def _policy_routing(self, status, state):
        """(layout, {role: output}) of the owner device policy. Never derived from the active configuration."""
        layout, outputs = state.get('policy_layout'), status.get('policy_outputs')
        roles = audio_config.LAYOUTS.get(layout) if isinstance(layout, str) else None
        if not roles or not isinstance(outputs, list) or len(outputs) != len(roles):
            raise CapabilityError('no_device_policy', 'The device worker reports no device policy with a speaker layout '
                                  'and its outputs', ['The owner must install a device policy and run the audio worker '
                                                      'in hardware mode; if both are done, update the audio worker '
                                                      'image'])
        return layout, dict(zip(roles, outputs))

    @staticmethod
    def _tuning_by_role(spec):
        """The alignment and correction of a valid configuration of either form, as role-based keys."""
        if 'outputs' in spec:
            return {key: spec[key] for key in ('alignment', 'correction') if key in spec}
        alignment, correction = dsp_model.alignment_of(spec), spec.get('correction', {})
        found = {'alignment': {role: value for role, value in alignment.items() if any(value.values())},
                 'correction': {role: correction[name] for role, name in audio_config.LEGACY_ROLES.items()
                                if correction.get(name)}}
        return {key: value for key, value in found.items() if value}

    def do_audio_layout_apply(self, headroom_db=None, **given):
        with self.dsp_lock:
            status, state = self._run('audio.status'), self._dsp_state()
            layout, outputs = self._policy_routing(status, state)
            active = self._editable(state)
            allowed = {'bi-amp': {'tweeter_highpass_hz', 'woofer_lowpass_hz', 'crossover_type'},
                       '2.1': {'crossover_hz'}, '2.2': {'crossover_hz', 'sub_feed'}}.get(layout, set())
            foreign = sorted(set(given) - allowed)
            if foreign:
                raise CapabilityError('invalid_arguments', f'The {layout} layout does not use: ' + ', '.join(foreign),
                                      ['Omit these arguments; the owner device policy sets the layout'],
                                      layout=layout, not_used=foreign)
            same = (audio_config.LAYOUT_ALIASES.get(active['layout'], active['layout']) == layout
                    and audio_config.output_roles(active) == outputs)
            # Not given: the active headroom stays, so that applying a layout never makes the system louder.
            spec = {'schema': 2, 'layout': layout, 'outputs': outputs,
                    'headroom_db': active['headroom_db'] if headroom_db is None else headroom_db}
            if layout == 'bi-amp':
                if 'tweeter_highpass_hz' not in given:
                    raise CapabilityError('tweeter_highpass_required', 'A bi-amp layout needs an explicit '
                                          'tweeter_highpass_hz; there is no default',
                                          [WORKER_HINTS['tweeter_highpass_required']])
                self._tweeter_floor(state.get('protection'), given['tweeter_highpass_hz'])
                spec['crossover'] = self._biamp_corners(given)
            elif layout != '2.0':
                # The same speakers keep their sub settings; a given shared corner replaces split corners.
                kept = {key: active[key] for key in ('crossover_hz', 'crossover', 'sub_feed') if same and key in active}
                if 'crossover_hz' in given:
                    kept.pop('crossover', None)
                spec.update({**kept, **given})
                if 'crossover' not in spec:
                    spec.setdefault('crossover_hz', audio_config.DEFAULT['crossover_hz'])
            if same:
                spec.update(self._tuning_by_role(active))  # else it was made for other speakers
            return {**self._apply(state, spec), 'layout': layout, 'outputs': outputs, 'next': 'speaker_identify'}

    def do_audio_biamp_crossover_set(self, **given):
        effective = {}

        def mutate(spec, protection):
            if spec['layout'] != 'bi-amp':
                raise CapabilityError('not_biamp', 'The active layout is not bi-amp',
                                      ['Use audio_crossover_set for a subwoofer crossover. If policy_layout in dsp_status '
                                       'is bi-amp, call audio_layout_apply first'], layout=spec['layout'])
            current = spec['crossover']
            spec['crossover'] = {**current, **self._biamp_corners(given)}  # the high-pass can only be replaced
            corner = spec['crossover']['tweeter_highpass_hz']
            effective.update(floor_hz=self._tweeter_floor(protection, corner),
                             lowered=corner < current['tweeter_highpass_hz'], crossover=spec['crossover'])
        return {**self._change(mutate), **effective}

    def _set_filters(self, channels):
        for index, eq in enumerate(channels.get('sub', [])):
            if eq['freq'] > SUB_MAX_HZ:
                raise CapabilityError('out_of_range', f'sub[{index}].freq: must be <= {SUB_MAX_HZ}',
                                      ['Subwoofer filters stay at or below 300 Hz'], maximum=SUB_MAX_HZ)

        def mutate(spec, protection):
            if channels.get('sub'):
                self._require_sub(spec)
            for channel, filters in channels.items():
                if filters or dsp_model.speakers(spec, channel):  # nothing to clear on a sub that is not there
                    spec = self._convert(dsp_model.peq_to_worker_spec(channel, filters, spec, protection),
                                         'outside_safe_limits', 'The resulting configuration is not allowed: ',
                                         'Keep every value inside the limits in system_capabilities')
            return spec
        return self._change(mutate)

    def do_dsp_eq_set(self, channel, filters):
        return self._set_filters({c: filters for c in (('left', 'right') if channel == 'mains' else (channel,))})

    def do_dsp_filters_apply(self, **channels):
        return self._set_filters(channels)

    def do_dsp_status(self):
        state = self._dsp_state()
        policy, hardware = state.get('tuning_policy_status'), (state.get('binding') or {}).get('kind') == 'hardware'
        blocked = None
        if hardware and policy == 'invalid':
            blocked = WORKER_HINTS['tuning_policy_invalid']
        elif hardware and policy != 'absent' and state.get('hardware_apply_available') is False:
            blocked = WORKER_HINTS['hardware_apply_disabled']
        return {**{k: state.get(k) for k in ('revision', 'configuration', 'previous', 'loaded', 'runtime_state',
                                            'protection', 'trial', 'binding', 'tuning_policy_status', 'reset_reason',
                                            'policy_layout', 'configuration_required')},
                'tone': self._tone(state), 'direct_changes': {'available': blocked is None, 'blocked_by': blocked},
                'limits': {k: list(v) for k, v in BOUNDS.items()}, 'physically_verified': False}

    def do_dsp_revert(self):
        with self.dsp_lock:
            state = self._dsp_state()
            identity = (state.get('trial') or {}).get('proposal_id') or state.get('proposal_id')
            if not identity or not state.get('previous'):
                raise CapabilityError('nothing_to_revert', WORKER_HINTS['nothing_to_revert'], ['Read dsp_status'])
            result = self._run('audio.config.revert', {'proposal_id': identity})
            return {'reverted': True, 'revision': result['revision'], 'configuration': result['configuration'],
                    'playback_stopped': True, 'takes_effect': 'next Play'}

    def _tone(self, state):
        """Which listening preset the active and the previous configuration are. ``tone_only``: a swap
        between the two changes the correction EQ and nothing else."""
        active, previous = state['configuration'], state.get('previous')
        if not isinstance(previous, dict): previous = None
        return {'active': listening_presets.identify(active),
                'previous': listening_presets.identify(previous) if previous else None,
                'tone_only': bool(previous) and list(self._difference(self._bare(previous), self._bare(active)))
                == ['correction']}

    @staticmethod
    def _difference(before, after):
        return {k: {'before': before.get(k), 'after': after.get(k)} for k in sorted(set(before) | set(after))
                if before.get(k) != after.get(k)}

    def do_audio_ab_compare(self, action):
        with self.dsp_lock:
            state = self._dsp_state()
            active, other = state['configuration'], state.get('previous')
            if action == 'status':
                return {'active': active, 'other': other, 'comparable': bool(other), 'loudness_matched': False,
                        'diff': self._difference(other, active) if other else {}, 'tone': self._tone(state)}
            self._editable(state)
            if not other:
                raise CapabilityError('nothing_to_compare', 'There is no earlier configuration to compare with',
                                      ['Make one DSP change first'])
            return {**self._apply(state, other), 'loudness_matched': False}

    # ---- snapshots ---------------------------------------------------------------------
    def _snapshots(self):
        if self.snapshots is None:
            raise CapabilityError('snapshots_unavailable', 'DSP snapshots are not available here',
                                  ['Use the dashboard, which keeps them in its state directory'])
        return self.snapshots

    @staticmethod
    def _snapshot_summary(record):
        layout = record['configuration'].get('layout')
        return {**{k: record[k] for k in ('id', 'name', 'note', 'created', 'revision')},
                'layout': audio_config.LAYOUT_ALIASES.get(layout, layout) if isinstance(layout, str) else None}

    @staticmethod
    def _fixed(spec):
        """What a snapshot may never change, in the same terms for both configuration forms."""
        crossover = spec.get('crossover', {})
        return {'layout': audio_config.LAYOUT_ALIASES.get(spec['layout'], spec['layout']),
                'outputs': audio_config.output_roles(spec),
                'polarity': {role: value.get('invert', False) for role, value in dsp_model.alignment_of(spec).items()},
                'tweeter_highpass': ((crossover['tweeter_highpass_hz'], crossover.get('type', 'LR4'))
                                     if 'tweeter_highpass_hz' in crossover else None)}

    def _fixed_differences(self, spec, stored):
        before, after = self._fixed(spec), self._fixed(stored)
        return [key for key in before if before[key] != after[key]]

    def _compatible(self, spec, configuration):
        """A saved configuration, checked, or a refusal if it was made for another speaker setup than ``spec``."""
        stored = self._allowed(configuration)
        differs = self._fixed_differences(spec, stored)
        if differs:
            raise CapabilityError('snapshot_not_compatible', 'This snapshot was saved with another '
                                  + ', '.join(d.replace('_', ' ') for d in differs) + '; a restore never changes that',
                                  ['Restore a snapshot of the present speaker setup'], differs=differs)
        return stored

    def _restorable(self, active, configuration):
        """Whether a restore would get past the checks made here; the device worker still makes its own."""
        stored, _ = self._try(self._allowed, configuration)
        return stored is not None and not self._fixed_differences(active, stored)

    def do_dsp_snapshot_list(self):
        records = self._snapshots().list()
        state, error = self._try(self._dsp_state)
        active = None if state is None else self._bare(state['configuration'])
        spec = None if state is None else self._try(self._allowed, state['configuration'])[0]
        return {'snapshots': [{**self._snapshot_summary(r),
                               'matches_active': None if active is None else self._bare(r['configuration']) == active,
                               'compatible': None if spec is None else self._restorable(spec, r['configuration'])}
                              for r in records],
                'active_error': error}

    def do_dsp_snapshot_save(self, name, note=''):
        store = self._snapshots()
        with self.dsp_lock:
            state = self._dsp_state()
            record = store.save(name, self._editable(state), state['revision'], note)
        return {'saved': True, **self._snapshot_summary(record)}

    def do_dsp_snapshot_restore(self, id):
        record = self._snapshots().get(id)

        def mutate(spec, _protection):
            return self._compatible(spec, record['configuration'])
        return {'physically_verified': False, **self._change(mutate), 'snapshot': self._snapshot_summary(record)}

    def do_dsp_snapshot_delete(self, id):
        return {'deleted': True, **self._snapshot_summary(self._snapshots().delete(id))}

    # ---- presets -----------------------------------------------------------------------
    @staticmethod
    def _convert(result, code, message, requirement):
        """The configuration from a ``dsp_model`` conversion; CapabilityError lists what the worker cannot do."""
        if not result['ok']:
            problems = [p['reason'] for p in result['incompatibilities']]
            raise CapabilityError(code, message + '; '.join(problems), [requirement], problems=problems)
        return result['spec']

    def _preset_spec(self, profile, spec, protection, notes):
        """A stored profile on the active routing, by the converter every other caller uses."""
        sub = profile['channels']['sub']
        if not dsp_model.speakers(spec, 'sub') and not (
                sub['peq'] or sub['invert'] or sub['delay_ms'] or sub['gain'] or profile['sub_trim']):
            # Every stored profile has a sub channel. An untouched one says nothing about a stereo system.
            profile = copy.deepcopy(profile)
            profile['channels']['sub']['mute'] = True
        result = dsp_model.profile_to_worker_spec(profile, spec, protection)
        notes.extend(result['notes'])
        return self._convert(result, 'preset_not_supported',
                             'The device cannot reproduce this preset: ', 'Edit the preset, or set the DSP directly')

    def do_audio_preset_list(self):
        presets = [{**preset, 'kind': 'builtin'} for preset in listening_presets.list_public()]
        for record in self._run('profiles.list'):
            presets.append({'id': record['id'], 'name': record['profile']['name'], 'kind': 'saved',
                            'verified_acoustically': record.get('verified_acoustically', False)})
        return {'presets': presets}

    def do_audio_preset_apply(self, preset):
        notes = []  # what in the preset has no effect on this layout
        builtin = listening_presets.get(preset)
        if builtin is not None:
            def convert(spec, protection):
                try:
                    spec, found = listening_presets.apply(builtin, spec, protection)
                except listening_presets.PresetIncompatible as error:
                    raise CapabilityError('preset_not_supported', f'The device cannot reproduce this preset: {error}',
                                          ['Choose another preset, or set the DSP directly'],
                                          problems=error.problems) from None
                notes.extend(found)
                return spec
            return {**self._change(convert), 'preset': preset, 'notes': notes}
        if not re.fullmatch('[a-f0-9]{32}', preset):
            raise CapabilityError('unknown_preset', 'No such preset',
                                  ['Use an id from audio_preset_list: a built-in one ("builtin:*" or "flat") or a '
                                   '32-character saved preset id'])
        record = self._run('profiles.get', {'id': preset})
        if record.get('candidate_stale'):
            raise CapabilityError('preset_stale', 'The measurements behind this preset changed', ['Create it again'])
        result = self._change(lambda spec, protection: self._preset_spec(record['profile'], spec, protection, notes))
        return {**result, 'preset': preset, 'notes': notes}

    # ---- measurement and correction ----------------------------------------------------
    def do_measurement_status(self):
        return self._run('audio.measure.status')

    def do_measurement_abort(self):
        return self._run('audio.measure.abort')

    def do_measurement_start(self, channel, kind='sweep', level_dbfs=DEFAULT_LEVEL_DBFS, start_hz=None, end_hz=None,
                             seconds=5, bypass_correction=True):
        channels = {'left': [0], 'right': [1], 'both': [0, 1], 'sub': [2], 'all': [0, 1, 2]}[channel]
        low = 2 in channels
        if kind == 'tone':
            if end_hz is not None:
                raise CapabilityError('invalid_arguments', 'end_hz is only for a sweep', ['Omit end_hz for a tone'])
            first, last = start_hz or (60 if low else 1000), None
        else:
            first, last = start_hz or 20, end_hz or (SUB_MAX_HZ if low else 20000)
        program = [{'kind': kind, 'start_s': 0, 'f1': first, 'f2': last, 'seconds': seconds, 'level_dbfs': level_dbfs,
                    'channels': channels}]
        try:
            program = measurement_stimulus.validate_program(program, BOUNDS['measurement_dbfs'][1])
        except ValueError as error:
            raise CapabilityError('invalid_arguments', str(error), ['Correct the signal and try again']) from None
        run = self._run('audio.measure.start_direct', {'program': program, 'bypass_correction': bypass_correction})
        return {**run, 'program': program, 'capture': 'not included: record with a microphone on the host or in REW, '
                                                     'then call measurement_import'}

    def do_speaker_identify(self, speaker, level_dbfs=DEFAULT_LEVEL_DBFS):
        run = self._run('audio.measure.identify_direct', {'role': speaker, 'level_dbfs': level_dbfs})
        return {**run, 'speaker': speaker, 'asked': 'Which speaker did you hear?', 'changes_routing': False}

    @staticmethod
    def _session_summary(session):
        out = {k: session.get(k) for k in ('id', 'name', 'state', 'plan', 'analysis_available', 'proposal_available',
                                           'recompute_required', 'derived_results_warning')}
        out['files'] = [{'id': f['id'], 'filename': f.get('filename'), 'format': f.get('format'),
                         'metadata': f.get('metadata')} for f in session.get('files', [])]
        return out

    def do_calibration_status(self, id):
        session = self._run('calibration.get', {'id': id})
        correction, error = self._try(self._run, 'calibration.correction.get', {'id': id})
        return {'session': self._session_summary(session), 'proposal': session.get('proposal'),
                'transaction': (correction or {}).get('transaction'), 'inputs_current': (correction or {}).get('inputs_current'),
                'correction_error': error, 'acoustic_improvement_verified': bool(
                    (correction or {}).get('acoustic_improvement_verified'))}

    def _propose(self, identifier):
        session = self._run('calibration.get', {'id': identifier})
        if not session.get('proposal_available'):
            if not session.get('analysis_available'):
                self._run('calibration.analyze', {'id': identifier})
            session = self._run('calibration.propose', {'id': identifier})
        return session

    def do_room_correction_propose(self, id):
        session = self._propose(id)
        return {'session': self._session_summary(session), 'proposal': session.get('proposal'), 'applied': False,
                'next': 'room_correction_apply'}

    def do_calibration_apply(self, id):
        self._propose(id)
        return self._run('calibration.correction.apply_direct', {'id': id})

    def do_listening_profile_activate(self, id):
        profile = self._run('listening_profiles.get', {'id': id})
        references = profile.get('proposal_references') or []
        if not references:
            guide = self._run('listening_profiles.guide', {'id': id})
            raise CapabilityError('profile_not_ready', 'This listening profile has no usable correction yet',
                                  ['Follow the next step'], next_step=guide)
        result = self._run('calibration.correction.apply_direct', {'id': references[-1]['session_id']})
        return {'profile_id': id, 'session_id': references[-1]['session_id'], 'transaction': result,
                'held_out_complete': profile.get('held_out_complete'), 'verified_acoustically': False}

    # ---- activity ----------------------------------------------------------------------
    @staticmethod
    def _activity_entry(line):
        """One line exactly as ``_audit`` writes it, or None: anything else in the file is not repeated."""
        def number(value):
            return type(value) in (int, float) and math.isfinite(value)

        def word(value):
            return isinstance(value, str) and re.fullmatch('[A-Za-z0-9_.-]{1,80}', value) is not None
        try:
            entry = json.loads(line)
            if (isinstance(entry, dict) and set(entry) == {'time', 'tool', 'access', 'ok', 'code', 'arguments'}
                    and number(entry['time']) and word(entry['tool']) and entry['access'] in ACCESS_LEVELS
                    and type(entry['ok']) is bool and (entry['code'] is None or word(entry['code']))
                    and isinstance(entry['arguments'], dict)
                    and all(word(k) and (type(v) is bool or number(v)) for k, v in entry['arguments'].items())):
                return entry
        except (ValueError, OverflowError, RecursionError):
            pass
        return None

    def _audit_lines(self):
        """(lines, truncated): the end of the audit log and of its older file, newest first."""
        lines, budget, truncated = [], MAX_ACTIVITY_BYTES, False
        with self.audit_lock:  # so a rotation cannot fall between the two files
            for path in (self.audit_path, self.audit_path.with_suffix('.1')):
                try:
                    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                except FileNotFoundError:
                    continue
                with os.fdopen(fd, 'rb') as stream:
                    info = os.fstat(stream.fileno())
                    private_records.check(info)  # a regular file, private to this user
                    start = max(0, info.st_size - budget)
                    stream.seek(start)
                    data = stream.read(min(budget, info.st_size))
                budget -= len(data)
                if start:
                    data, truncated = data.partition(b'\n')[2], True  # the first line is cut
                lines += reversed(data.splitlines())
        return lines, truncated

    def do_activity_list(self, limit=50, since_seconds=None):
        if self.audit_path is None:
            return {'available': False, 'entries': []}
        try:
            lines, truncated = self._audit_lines()
        except (OSError, ValueError):
            raise CapabilityError('activity_unreadable', 'The activity log cannot be read',
                                  ['The owner checks control-audit.jsonl in the dashboard state directory: a private '
                                   'regular file (mode 600)']) from None
        oldest = -math.inf if since_seconds is None else self.clock() - since_seconds
        entries = []
        for line in lines:
            entry = self._activity_entry(line)
            if entry is None or entry['time'] < oldest:
                continue
            if len(entries) == limit:
                truncated = True
                break
            entries.append(entry)
        return {'available': True, 'entries': entries, 'truncated': truncated}

    # ---- system ------------------------------------------------------------------------
    def do_system_capabilities(self):
        settings = self._ma_settings()
        return {'tools': [{'name': s.name, 'category': s.category, 'access_level': s.access_level} for s in self.registry],
                'categories': dict(CATEGORIES), 'access_levels': list(ACCESS_LEVELS),
                'limits': {k: list(v) for k, v in BOUNDS.items()}, 'play_cap_seconds': PLAY_CAP_SECONDS,
                'approval_required': False, 'music_assistant': {'missing': self._ma_missing(settings)},
                'host_service_available': self.host is not None}

    def do_hardware_inspect(self):
        worker, worker_error = self._try(self._run, 'audio.status')
        state, state_error = self._try(self._dsp_state)
        measuring, measuring_error = self._try(self._run, 'measurement.hardware.status')
        keys = ('device_mode', 'device_open', 'device_verified', 'physical_verified', 'outputs', 'unused_outputs_zero',
                'readiness', 'standby')
        routing = {k: (state or {}).get('configuration', {}).get(k) for k in ('layout', 'left', 'right', 'sub', 'outputs')}
        return {'dac': worker and {k: worker.get(k) for k in keys}, 'dac_error': worker_error,
                'routing': {k: v for k, v in routing.items() if v is not None}, 'routing_error': state_error,
                'measurement_hardware': measuring, 'measurement_hardware_error': measuring_error}

    def do_pipewire_status(self):
        worker = self._run('audio.status')
        return {'observable_here': False, 'receiver': {k: worker.get(k) for k in (
                    'receiver_available', 'observer_available', 'receiver_volume', 'readiness', 'state')},
                'note': 'PipeWire is private to the audio container; these are the device worker\'s own readings.'}

    def do_alsa_status(self):
        try:
            with open(self.sound_cards, encoding='utf-8', errors='replace') as stream:
                cards = [{'index': int(i), 'id': n.strip(), 'name': d.strip()} for i, n, d in
                         re.findall(r'^\s*(\d+) \[([^\]]+)\]: (.+)$', stream.read(16384), re.M)]
        except OSError:
            cards = None
        worker, error = self._try(self._run, 'audio.status')
        return {'cards': cards, 'cards_note': None if cards is not None else
                'Sound cards are not visible from here (normal inside a container)',
                'worker_holds_device': worker and worker.get('device_open'), 'worker_error': error}

    def do_recovery_status(self):
        root = _text(self.environ, 'GARAGE_RECOVERY_STATUS_ROOT')
        if self.host is not None:
            report = health.recovery_status(self.host)
        else:
            try:
                report = collect_status(root) if root and Path(root).is_dir() else None
            except OSError:
                report = None
            report = report or {'state': 'unavailable',
                                'explanation': 'The recovery record is only readable on the audio host.',
                                'restart_guidance': 'Run the Garage Audio MCP server on the audio host, or mount the '
                                                    'status directory read-only and set GARAGE_RECOVERY_STATUS_ROOT.'}
        waiting = report.get('state') == 'waiting_for_dhcp'
        return {**report, 'waiting_for_dhcp': waiting,
                'recovers_by_itself': waiting or report.get('state') in ('backoff', 'starting', 'waiting_for_device')}

    def _require_host(self, what):
        if self.host is None:
            raise CapabilityError('host_service_required', f'{what} needs the Garage Audio service on the audio host',
                                  ['Use the MCP server that runs on the audio host; the dashboard container has no '
                                   'access to the service manager or its logs'])
        return self.host

    def do_recovery_run(self, action='auto', force=False):
        status = self.do_recovery_status()
        if status['waiting_for_dhcp'] and not force:
            raise CapabilityError('waiting_for_dhcp', 'The stack is waiting for a DHCP lease and retries by itself; '
                                  'a restart would make that worse', [status['restart_guidance']],
                                  attempts=status.get('dhcp_outage_attempts'))
        host = self._require_host('Recovery')
        if not host.config.allow_write:
            raise CapabilityError('write_disabled', 'The host service is configured read-only',
                                  ['The owner enables allow_write in the host service configuration'])
        result = recovery.recover(host, {'action': action, 'force': force})
        if not result['ok']:
            raise CapabilityError('recovery_failed', result['message'], ['Read logs_read and recovery_status'])
        return result

    def do_logs_read(self, **arguments):
        return health.recent_logs(self._require_host('Log access'), arguments)

    def do_health_check(self):
        findings, steps = [], []
        worker, worker_error = self._try(self._run, 'audio.status')
        if worker_error:
            findings.append('The device worker does not answer; sound cannot play.')
            steps.append('Check that the audio container is running.')
        else:
            findings.append(f"The device worker is {worker.get('state')} ({worker.get('readiness') or 'no readiness'}).")
        ma = self.do_ma_enrollment_status()
        if ma['ready']:
            findings.append('Music Assistant is connected and the player is available.')
        else:
            findings.append('Music Assistant control is not ready.')
            steps += ma['next_steps']
        report = self.do_recovery_status()
        if report['state'] == 'unavailable':
            findings.append('The recovery state is not visible from here.')
        else:
            findings.append(f"Recovery state: {report['state']}. {report.get('explanation', '')}")
            if report['state'] != 'ready':
                steps.append(report.get('restart_guidance', ''))
        out = {'healthy': worker_error is None and ma['ready'] and report['state'] in ('ready', 'unavailable'),
               'recovery_verified': report['state'] != 'unavailable', 'findings': findings, 'next_steps': steps,
               'evidence': {'worker': worker, 'worker_error': worker_error, 'music_assistant': ma, 'recovery': report}}
        if self.host is not None:
            out['host'], out['host_error'] = self._try(health.diagnose, self.host)
        return out

    def do_setup_configure(self, display_name=None, spotify_name=None):
        out = {}
        if display_name is not None:
            out['display_name'] = self._run('setup.config.set', {'display_name': display_name})
        if spotify_name is not None:
            value, error = self._try(self._run, 'setup.spotify.configure', {'advertised_name': spotify_name})
            if error is not None:
                raise CapabilityError(error['code'], error['message'], error['requirements'],
                                      display_name_saved=display_name is not None)
            out['spotify_name'] = value
        return out

    def do_ma_enrollment_status(self):
        settings = self._ma_settings()
        missing = self._ma_missing(settings)
        out = {'ready': False, 'missing': missing, 'reachable': None, 'players': None, 'player_available': None,
               'error': None, 'installer': ma_enrollment.status(), 'next_steps': [MA_SETUP[m] for m in missing]}
        if 'token' in missing:
            return out

        def probe():
            ctx = self._ma(need_player=False)
            return music.players(ctx, {})['players']
        players, error = self._try(probe)
        out['reachable'], out['error'] = (error or {}).get('code') not in ('ma_unreachable', 'ma_url_invalid'), error
        if error is not None:
            out['next_steps'].append(f"Fix the Music Assistant connection: {error['message']}")
            return out
        out['players'] = [{'player_id': p.get('player_id'), 'name': p.get('display_name') or p.get('name'),
                           'available': p.get('available')} for p in players][:50]
        if settings.player is not None:
            match = next((p for p in players if p.get('player_id') == settings.player), None)
            out['player_available'] = bool(match and match.get('available'))
            out['ready'] = out['player_available']
            if not out['ready']:
                out['next_steps'].append('The configured player is not available; check it in Music Assistant and '
                                         'compare GARAGE_MA_PLAYER_ID with the players listed here')
        return out

    # ---- delegation --------------------------------------------------------------------
    @staticmethod
    def _check_agent_budget(budget):
        """Refuse before a conversation exists. ``agent.run`` still decides; this only avoids a leftover."""
        spent = [entry for entry in budget.values() if entry['remaining'] == 0]
        if not spent:
            return
        hour, day = budget.get('runs_per_hour') or {}, budget.get('runs_per_day') or {}
        if hour.get('remaining') == 0 and day.get('remaining') == day.get('limit'):
            # The hour is used up although no run counts for the day: the usage record was unreadable. Only
            # ``agent.run`` stores the end of that block; refusing here would move it forward on every call.
            return
        resets = [entry['resets_at'] for entry in spent if entry['resets_at'] is not None]
        requirements = ['The other tools give the same control directly']
        if resets:  # every used-up limit must reset before a run is accepted
            when = time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime(max(resets)))
            requirements.insert(0, f'Try again after {when}')
        raise CapabilityError('agent_budget_exhausted', 'The on-platform agent has used up its budget for now',
                              requirements, budget=budget)

    def _discard_empty_session(self, identifier):
        """Delete a conversation whose first message was refused. True when it holds no message, even if
        the deletion failed; False when it does, or could not be read."""
        session, error = self._try(self._run, 'agent.session.get', {'id': identifier})
        if error is not None or session['items']:
            return False
        self._try(self._run, 'agent.session.delete', {'id': identifier, 'expected_version': session['version']})
        return True

    def do_agent_ask(self, message, session_id=None):
        status = self._run('agent.status')
        if status.get('inference_enabled') is not True:
            raise CapabilityError(status.get('state') or 'agent_not_configured',
                                  status.get('reason') or 'The on-platform agent is not configured',
                                  [*status.get('requirements', []), 'The other tools give the same control directly'])
        created_session = session_id is None
        if created_session:
            self._check_agent_budget(status.get('budget') or {})
            session = self._run('agent.session.create', {'name': 'Agent request'})
        else:
            session = self._run('agent.session.get', {'id': session_id})
        try:
            record = self._run('agent.run', {'id': session['id'], 'expected_version': session['version'],
                                             'message': message})
        except CapabilityError as error:
            if not (created_session and self._discard_empty_session(session['id'])):
                error.details['session_id'] = session['id']
            raise
        last, run = record['items'][-1], record['runs'][-1]
        return {'session_id': record['id'], 'state': record['state'],
                'reply': last['content'] if last['role'] == 'assistant' else None,
                'tool_calls': [{'name': c['name'], 'ok': c['ok'], 'error': c['error']} for c in run['tool_calls']]}
