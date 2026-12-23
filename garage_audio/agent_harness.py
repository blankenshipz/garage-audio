"""Private conversations of the on-platform agent, and the runs that extend them (stdlib only).

One JSON file per conversation. ``agent.run`` saves the user message, runs ``agent_runtime``
without holding any lock, then saves the tool calls and the reply. One run per conversation.
"""
from __future__ import annotations

import copy
import json
import os
import re
import stat
import threading
import time
import uuid
from pathlib import Path

from . import acoustic_history, agent_guard, agent_runtime, fleet_profiles, private_records
from .agent_runtime import MAX_TIMEOUT, MAX_TURNS, PROVIDERS, AgentFailure, Cancelled
from .ops_mcp.errors import OpsError
from .ops_mcp.schema import validate

MAX_BYTES = 4 * 1024 * 1024
MAX_SESSIONS = 128
MAX_ITEMS = 512
# A new message is refused above these, so one more run always fits in the record.
FULL_BYTES, FULL_ITEMS = 1024 * 1024, MAX_ITEMS - 128
MAX_RUN_HISTORY = 50
MAX_ACTIVE_RUNS = 4
SCHEMAS = {
    'agent.status': ([], []),
    'agent.context': ([], []),
    'agent.session.list': ([], []),
    'agent.config.get': ([], []),
    'agent.config.set': (['provider', 'model', 'credential_ref', 'max_turns', 'timeout_seconds'], []),
    'agent.session.create': ([], ['name', 'room_id']),
    'agent.session.get': (['id'], []),
    'agent.session.rename': (['id', 'expected_version', 'title'], []),
    'agent.session.clear': (['id', 'expected_version'], []),
    'agent.session.delete': (['id', 'expected_version'], []),
    'agent.session.export': (['id'], []),
    'agent.run': (['id', 'expected_version', 'message'], ['timeline']),
    'agent.cancel': (['id', 'expected_version'], []),
    'acoustic.history': ([], ['limit', 'tag', 'include_bands']),
    'acoustic.record': (['label', 'bands'], ['tags', 'notes', 'source', 'topology', 'active_scene', 'dsp_summary',
                                             'metrics', 'recorded_at', 'pin_as_reference']),
    'acoustic.compare': (['before_id', 'after_id'], []),
    'acoustic.pin_reference': (['snapshot_id'], []),
    'acoustic.drift': ([], ['snapshot_id', 'reference_id', 'thresholds']),
    'fleet.targets': ([], ['tag']),
    'fleet.upsert_target': (['target'], []),
    'fleet.delete_target': (['target_id'], []),
    'fleet.plan_sync': (['bundle'], ['target_ids']),
    'fleet.history': ([], ['target_id', 'limit']),
    'fleet.record_sync': (['target_id', 'bundle_digest', 'backup_id', 'status'], ['mode', 'bundle_name', 'notes']),
}
_ID = {'type': 'string', 'pattern': '^[a-f0-9]{32}$'}
_TYPES = {'id': _ID, 'room_id': _ID,
          'expected_version': {'type': 'integer', 'minimum': 1},
          'name': {'type': 'string', 'minLength': 1, 'maxLength': 120},
          'title': {'type': 'string', 'minLength': 1, 'maxLength': 120},
          'message': {'type': 'string', 'minLength': 1, 'maxLength': 8000},
          'timeline': {'type': 'boolean'},
          'provider': {'type': 'string', 'enum': list(PROVIDERS)},
          'model': {'type': 'string', 'pattern': f'^{agent_runtime.MODEL_PATTERN}$'},
          'credential_ref': {'type': 'string', 'enum': ['application-agent']},
          'max_turns': {'type': 'integer', 'minimum': 1, 'maximum': MAX_TURNS},
          'timeout_seconds': {'type': 'integer', 'minimum': 1, 'maximum': MAX_TIMEOUT}}


def _object(properties, required=()):
    return {'type': 'object', 'properties': properties, 'required': list(required), 'additionalProperties': False}


def _string(high, low=1):
    return {'type': 'string', 'minLength': low, 'maxLength': high}


_DB = {'minimum': -acoustic_history.MAX_ABS_DB, 'maximum': acoustic_history.MAX_ABS_DB}
_HZ = {'exclusiveMinimum': 0, 'maximum': acoustic_history.MAX_FREQ_HZ}
_METRIC_BOUNDS = {'spread_db': {'minimum': 0, 'maximum': 2 * acoustic_history.MAX_ABS_DB},
                  'variance_db2': {'minimum': 0, 'maximum': acoustic_history.MAX_ABS_DB ** 2},
                  'worst_peak_hz': _HZ, 'worst_dip_hz': _HZ}
_TYPES.update({
    **dict.fromkeys(('before_id', 'after_id', 'snapshot_id', 'reference_id'), _ID),
    'limit': {'type': 'integer', 'minimum': 1, 'maximum': acoustic_history.DEFAULT_MAX_SNAPSHOTS},
    'tag': _string(acoustic_history.MAX_TAG_CHARS),
    'include_bands': {'type': 'boolean'},
    'label': _string(acoustic_history.MAX_LABEL_CHARS),
    'bands': {'type': 'array', 'minItems': 1, 'maxItems': acoustic_history.MAX_BANDS,
              'items': _object({'freq_hz': {'type': 'number', **_HZ}, 'db': {'type': 'number', **_DB}},
                               ['freq_hz', 'db'])},
    'tags': {'type': 'array', 'maxItems': acoustic_history.MAX_TAGS,
             'items': _string(acoustic_history.MAX_TAG_CHARS)},
    'notes': _string(acoustic_history.MAX_NOTES_CHARS, 0),
    'source': _string(acoustic_history.MAX_FIELD_CHARS),
    'topology': _string(acoustic_history.MAX_FIELD_CHARS),
    'active_scene': {**_string(acoustic_history.MAX_SCENE_CHARS), 'type': ['string', 'null']},
    'dsp_summary': {'type': ['object', 'null'], 'maxProperties': 64},
    'metrics': _object({name: {'type': ['number', 'null'], **_METRIC_BOUNDS.get(name, _DB)}
                        for name in acoustic_history.METRICS}),
    'recorded_at': _string(40),
    'pin_as_reference': {'type': 'boolean'},
    'thresholds': _object({name: {'type': 'number', 'exclusiveMinimum': 0, 'maximum': acoustic_history.MAX_ABS_DB}
                           for name in acoustic_history.DEFAULT_THRESHOLDS}),
})
_TARGET_ID = {'type': 'string', 'pattern': f'^{fleet_profiles.TARGET_ID_PATTERN}$'}
_DIGEST = {'type': 'string', 'pattern': f'^{fleet_profiles.DIGEST_PATTERN}$'}
_TYPES.update({
    'target_id': _TARGET_ID,
    'target_ids': {'type': 'array', 'minItems': 1, 'maxItems': fleet_profiles.MAX_TARGETS, 'uniqueItems': True,
                   'items': _TARGET_ID},
    'target': _object({
        'target_id': _TARGET_ID,
        'name': _string(fleet_profiles.MAX_NAME_CHARS),
        'topology': {'type': 'string', 'enum': list(fleet_profiles.TOPOLOGIES)},
        'has_subwoofer': {'type': 'boolean'},
        'tweeter_hpf_floor_hz': {'type': ['number', 'null'], 'minimum': fleet_profiles.TWEETER_FLOOR_HZ[0],
                                 'maximum': fleet_profiles.TWEETER_FLOOR_HZ[1]},
        'tags': {'type': 'array', 'maxItems': fleet_profiles.MAX_TAGS,
                 'items': _string(fleet_profiles.MAX_TAG_CHARS)},
        'notes': _string(fleet_profiles.MAX_NOTES_CHARS, 0),
        'current_bundle_digest': {**_DIGEST, 'type': ['string', 'null']},
        'last_drift_status': {'type': ['string', 'null'], 'enum': [*fleet_profiles.DRIFT_STATUSES, None]},
    }, ['target_id']),
    'bundle': {'type': 'object'},  # profile_bundles.validate_bundle reports what is wrong with it
    'bundle_digest': _DIGEST,
    'bundle_name': _string(fleet_profiles.profile_bundles.MAX_NAME),
    'backup_id': {'type': ['string', 'null'], 'maxLength': 64},  # the format is checked by fleet_profiles
    'status': {'type': 'string', 'enum': list(fleet_profiles.SYNC_STATUSES)},
    'mode': {'type': 'string', 'enum': list(fleet_profiles.SYNC_MODES)},
})
OPERATION_SCHEMAS = {
    op: {'type': 'object', 'properties': {k: _TYPES[k] for k in required + optional},
         'required': required, 'additionalProperties': False}
    for op, (required, optional) in SCHEMAS.items()
}
# The rollout log is longer than the acoustic history, whose limit has the same name.
OPERATION_SCHEMAS['fleet.history']['properties']['limit'] = {
    'type': 'integer', 'minimum': 1, 'maximum': fleet_profiles.DEFAULT_MAX_EVENTS}


# Names given by a program, not by a person. The first message makes a better title.
DEFAULT_NAMES = frozenset({'Conversation', 'Listening room conversation', 'Agent request'})
MAX_TITLE_CHARS, DERIVED_TITLE_CHARS = 120, 60
EXPORT_FORMAT, EXPORT_VERSION = 'garage-audio-agent-session', 1


def _upgrade(record):
    """A stored record with a default for every field that an older version did not write."""
    if not isinstance(record, dict) or not isinstance(record.get('id'), str):
        raise AgentFailure('storage_invalid', 'Private agent storage unavailable')
    created = record.get('created_at') or 0
    for key, value in (('version', 1), ('name', 'Conversation'), ('room_id', None), ('created_at', created),
                       ('updated_at', created), ('state', 'idle'), ('items', []), ('runs', []), ('last_error', None)):
        if record.get(key) is None:
            record[key] = value
    if not isinstance(record['name'], str):
        record['name'] = 'Conversation'
    if not isinstance(record.get('title'), str) or not isinstance(record.get('title_source'), str):
        name = agent_runtime.plain_text(record['name'], MAX_TITLE_CHARS)
        record['title'], record['title_source'] = name or 'Conversation', 'custom'
        if not name or name in DEFAULT_NAMES:
            record['title_source'] = 'default'
            first = next((_text(item) for item in record['items'] if item.get('role') == 'user' and _text(item)), '')
            _derive_title(record, first)
    return record


def _derive_title(record, message):
    """Name a conversation after its first message, unless it was named already."""
    if record['title_source'] == 'default':
        title = agent_runtime.plain_text(agent_guard.redact(message), DERIVED_TITLE_CHARS)
        if title:
            record.update(title=title, title_source='message')


def _text(item):
    return item['content'].strip() if isinstance(item.get('content'), str) else ''


def _calls(record):
    """(tool result item, arguments of its call or None), in order. Damaged older calls are tolerated."""
    arguments = {}
    for item in record['items']:
        for call in item.get('tool_calls') or [] if isinstance(item.get('tool_calls'), list) else []:
            if isinstance(call, dict) and isinstance(call.get('id'), str):
                arguments[call['id']] = call.get('arguments')
        if item.get('role') == 'tool':
            yield item, arguments.get(item.get('tool_call_id'))


def _statistics(record):
    """Counted from the messages, so conversations saved by an older version have them too."""
    items, runs = record['items'], [run for run in record['runs'] if isinstance(run, dict)]
    times = [item.get('created_at') for item in items]
    times += [run.get(key) for run in runs for key in ('created_at', 'finished_at')]
    times += [record['created_at'], record.get('cleared_at')]
    if items and not runs:  # nothing else says when an older conversation ended
        times.append(record['updated_at'])
    return {'message_count': sum(item.get('role') in ('user', 'assistant') and bool(_text(item)) for item in items),
            'mutating_tool_call_count': sum(agent_runtime.is_mutating(item.get('name'), arguments)
                                            for item, arguments in _calls(record)),
            'last_activity': max(t for t in times if isinstance(t, (int, float)))}


def _valid(operation, args):
    try:
        validate(OPERATION_SCHEMAS[operation], args)
    except OpsError:
        return False
    return True


class Store:
    """Bounded anchored JSON storage; caller owns Application thread/process lock."""
    def __init__(self, root):
        self.root = Path(root)
        self.fd = None
        self.environ = os.environ
        self.clock = time.time  # of the budget; tests replace it
        self.provider_factory = agent_runtime.Provider  # tests replace it with a scripted provider
        self.runs, self.runs_lock, self.stopping = {}, threading.Lock(), False
        self.acoustic = acoustic_history.AcousticHistoryStore(self.root / acoustic_history.DEFAULT_FILENAME)
        self.fleet = fleet_profiles.FleetStore(self.root)
        try:
            root_fd = private_records.open_root(root)
        except (OSError, ValueError):
            raise AgentFailure('storage_invalid', 'Private agent storage unavailable') from None
        try:
            try:
                os.mkdir('agent-sessions', 0o700, dir_fd=root_fd)
            except FileExistsError:
                pass
            self.fd = os.open('agent-sessions', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                              dir_fd=root_fd)
            try:
                self._check_private_directory()
            except Exception:
                self.close()
                raise
        finally:
            os.close(root_fd)

    def _check_private_directory(self):
        info = os.fstat(self.fd)
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) & 0o077):
            raise AgentFailure('storage_invalid', 'Private agent storage unavailable')

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def __del__(self):
        if getattr(self, 'fd', None) is not None:
            self.close()

    def read(self, identifier):
        if not isinstance(identifier, str) or not re.fullmatch(r'[a-f0-9]{32}', identifier):
            raise ValueError('Invalid generated ID')
        self._check_private_directory()
        try:
            fd = os.open(identifier + '.json', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=self.fd)
        except FileNotFoundError:
            raise AgentFailure('not_found', 'Agent session not found') from None
        except OSError:
            raise AgentFailure('storage_invalid', 'Private agent storage unavailable') from None
        with os.fdopen(fd, 'rb') as f:
            info = os.fstat(f.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) & 0o077 or info.st_nlink != 1):
                raise AgentFailure('storage_invalid', 'Private agent storage unavailable')
            data = f.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise AgentFailure('storage_limit', 'Agent record exceeds bounded size')
        return _upgrade(json.loads(data))

    def save(self, record):
        if not re.fullmatch(r'[a-f0-9]{32}', record['id']):
            raise ValueError('Invalid generated ID')
        self._check_private_directory()
        data = json.dumps(record, allow_nan=False).encode()
        if len(data) > MAX_BYTES or len(record['items']) > MAX_ITEMS:
            raise AgentFailure('storage_limit', 'Conversation limit reached; start another session')
        try:
            private_records.write(self.fd, record['id'] + '.json', data)
        except (OSError, ValueError):
            raise AgentFailure('storage_invalid', 'Private agent storage unavailable') from None
        return copy.deepcopy(record)

    def _delete(self, identifier):
        """Remove one conversation that ``read`` accepted. The application lock keeps a run from
        beginning meanwhile, and ``_begin`` takes the two locks in the same order."""
        with self.runs_lock:
            self._refuse_active(identifier)
            try:
                os.unlink(identifier + '.json', dir_fd=self.fd)
                os.fsync(self.fd)
            except FileNotFoundError:
                raise AgentFailure('not_found', 'Agent session not found') from None
            except OSError:
                raise AgentFailure('storage_invalid', 'Private agent storage unavailable') from None
        return {'deleted': True, 'id': identifier}

    def _refuse_active(self, identifier):
        """The caller holds ``runs_lock``."""
        if identifier in self.runs:
            raise AgentFailure('agent_busy', 'The agent is still working in this conversation',
                               ['Wait for it to finish, or cancel that run'])

    def _clear(self, record):
        """Forget the messages, tool calls and runs; id, title, room and creation time stay. A run cannot
        begin meanwhile, for the reason given in ``_delete``."""
        with self.runs_lock:
            self._refuse_active(record['id'])
        now = time.time()
        record.update(items=[], runs=[], state='idle', last_error=None, cleared_at=now,
                      version=record['version'] + 1, updated_at=now)
        if record['title_source'] == 'message':
            record['title_source'] = 'custom'  # keep it: the next message must not rename the conversation
        return self.view(self.save(record))

    def _export(self, record):
        """The conversation and its tool calls as one JSON document without credentials."""
        view, trace = self.view(record), {}
        for run in record['runs']:
            for call in run.get('tool_calls') or []:
                trace[call.get('id')] = (run.get('id'), call)
        calls = []
        for item, arguments in _calls(record):
            run_id, entry = trace.get(item.get('tool_call_id'), (None, {}))
            try:  # structured, so that the values of credential keys are found
                result = json.loads(item['content'])
            except (KeyError, TypeError, ValueError, RecursionError):
                result = item.get('content')
            error = result.get('error') if isinstance(result, dict) else None
            calls.append({'sequence': len(calls) + 1, 'id': item.get('tool_call_id'), 'run_id': run_id,
                          'tool': item.get('name'), 'mutating': agent_runtime.is_mutating(item.get('name'), arguments),
                          'status': 'ok' if item.get('ok') is True else 'error',
                          'error': entry.get('error') or (error if isinstance(error, dict) else None),
                          'duration_ms': entry.get('duration_ms'),  # None: made by an older version, or not run
                          'arguments': arguments, 'result': result})
        document = {
            'format': EXPORT_FORMAT, 'format_version': EXPORT_VERSION, 'exported_at': time.time(),
            'session': {**{k: view.get(k) for k in ('id', 'title', 'room_id', 'version', 'state', 'created_at',
                                                    'updated_at', 'cleared_at', 'last_error')}, **_statistics(record)},
            'messages': [{k: item[k] for k in ('role', 'content', 'created_at', 'partial', 'changes_made',
                                               'change_summary') if k in item}
                         for item in view['items'] if item.get('role') in ('user', 'assistant')
                         and (_text(item) or item.get('changes_made'))],
            'tool_calls': calls,
            'runs': [{**{k: v for k, v in run.items() if k != 'tool_calls'},
                      'tool_call_ids': [call.get('id') for call in run.get('tool_calls') or []]} for run in view['runs']]}
        try:
            clean = json.loads(agent_guard.redact(json.dumps(document, allow_nan=False)))
        except (ValueError, RecursionError):
            clean = {}
        if clean.get('format') != EXPORT_FORMAT:  # redact() withholds what it cannot check
            raise AgentFailure('export_unavailable', 'This conversation could not be checked for credentials, so it '
                               'was not exported', ['Read it in the dashboard instead'])
        return clean

    # ---- configuration and status ----------------------------------------------------------
    def saved_config(self):
        """The saved provider choice, or None. Never a credential. Reading does not create the directory."""
        if not os.path.lexists(self.root / 'agent-config'):
            return None
        with private_records.directory(self.root, 'agent-config') as fd:
            try:
                config = private_records.read(fd, 'config.json', 4096)
            except FileNotFoundError:
                return None
        if not _valid('agent.config.set', config):
            raise AgentFailure('storage_invalid', 'Agent configuration unavailable')
        return config

    def settings(self):
        return agent_runtime.resolve(self.environ, self.saved_config())

    def budget(self):
        return agent_guard.Budget(self.root, self.environ, self.clock)

    def status(self):
        out = {'runtime': 'built-in', 'providers': list(PROVIDERS), 'direct_changes': True,
               'provider_photo_upload': False, 'manual_and_mcp_available': True, 'active_runs': len(self.runs)}
        try:
            settings = self.settings()
        except (AgentFailure, OSError, ValueError) as error:
            if not isinstance(error, AgentFailure):
                error = AgentFailure('storage_invalid', 'Agent configuration unavailable')
            return {**out, 'budget': self.budget().status(), 'state': error.code, 'inference_enabled': False,
                    'provider': None, 'model': None, 'local': None, 'credential_source': None, 'reason': error.message, 'requirements': error.requirements}
        return {**out, 'budget': self.budget().status(settings.local), 'state': 'ready', 'inference_enabled': True,
                'provider': settings.provider, 'model': settings.model, 'local': settings.local, 'credential_source': settings.credential_source,
                'reason': None, 'requirements': []}

    def context(self):
        """What the dashboard shows around a conversation. Reads the configuration only: no write, no
        hardware, no provider request, and nothing about this host."""
        agent = {'state': 'unavailable', 'inference_enabled': False}
        try:
            self.settings()
            agent = {'state': 'ready', 'inference_enabled': True}
        except AgentFailure as error:
            agent['state'] = error.code
        except (OSError, ValueError):
            agent['state'] = 'storage_invalid'
        return {'direct_apply_enabled': True, 'safety_guardrails': agent_runtime.safety_guardrails(),
                'quick_actions': [dict(action) for action in agent_runtime.QUICK_ACTIONS],
                **agent_runtime.tool_inventory(), 'agent': {**agent, 'active_runs': len(self.runs)}}

    def _config(self, operation, args):
        if operation == 'agent.config.set':
            with private_records.directory(self.root, 'agent-config') as fd:
                private_records.write(fd, 'config.json', json.dumps(args, allow_nan=False).encode())
        status = self.status()
        provider = status['provider'] or agent_runtime.ANTHROPIC
        config = self.saved_config() or {
            'provider': provider, 'model': status['model'] or agent_runtime.DEFAULT_MODELS.get(provider, ''),
            'credential_ref': 'application-agent', 'max_turns': agent_runtime.DEFAULT_TURNS,
            'timeout_seconds': agent_runtime.DEFAULT_TIMEOUT}
        return {**config, 'inference_enabled': status['inference_enabled'], 'state': status['state'],
                'active_provider': status['provider'], 'active_model': status['model'],
                'set_by_environment': [name for name, variable in (
                    ('provider', 'GARAGE_AGENT_PROVIDER'), ('provider', 'GARAGE_AGENT_BASE_URL'),
                    ('model', 'GARAGE_AGENT_MODEL')) if self.environ.get(variable, '').strip()]}

    # ---- conversations ---------------------------------------------------------------------
    def view(self, record):
        """What clients see: no provider-specific reasoning blocks, no credential in the arguments of a
        tool call, and the live run state."""
        out = {**record, 'items': [self._item(item) for item in record['items']]}
        run = self.runs.get(record['id'])
        if run is not None:
            out['state'] = 'cancelling' if run.cancel.is_set() else 'running'
        elif out['state'] == 'running':  # the dashboard stopped in the middle of a run
            out['state'] = 'interrupted'
        return out

    @staticmethod
    def _item(item):
        out = {k: v for k, v in item.items() if k != 'native'}
        if isinstance(out.get('tool_calls'), list):
            out['tool_calls'] = [{**call, 'arguments': agent_runtime.redacted_arguments(call['arguments'])}
                                 if isinstance(call, dict) and isinstance(call.get('arguments'), dict) else call
                                 for call in out['tool_calls']]
        return out

    def _acoustic(self, operation, args):
        """Measurement history. It stores and compares numbers; no sound, no hardware and no DSP change."""
        call = {'acoustic.history': self.acoustic.list_snapshots, 'acoustic.record': self.acoustic.record_snapshot,
                'acoustic.compare': self.acoustic.compare_snapshots, 'acoustic.drift': self.acoustic.detect_drift,
                'acoustic.pin_reference': self.acoustic.pin_reference}[operation]
        try:
            return call(**args)
        except acoustic_history.SnapshotNotFound as error:
            raise AgentFailure('not_found', str(error)) from None
        except acoustic_history.AcousticHistoryError as error:
            raise AgentFailure('invalid_request', str(error)) from None
        except OSError:
            raise AgentFailure('storage_invalid', 'Private acoustic history unavailable') from None

    def _fleet(self, operation, args):
        """Inventory, dry-run plans and the rollout log. No target is contacted and no bundle is imported."""
        call = {'fleet.targets': self.fleet.list_targets, 'fleet.upsert_target': self.fleet.upsert_target,
                'fleet.delete_target': self.fleet.delete_target, 'fleet.plan_sync': self.fleet.plan_bundle_sync,
                'fleet.history': self.fleet.list_sync_history,
                'fleet.record_sync': self.fleet.record_sync_event}[operation]
        try:
            return call(**args)
        except fleet_profiles.TargetNotFound as error:
            raise AgentFailure('not_found', str(error)) from None
        except fleet_profiles.FleetProfileError as error:
            raise AgentFailure('invalid_request', str(error)) from None
        except OSError:
            raise AgentFailure('storage_invalid', 'Private fleet registry unavailable') from None

    def execute(self, operation, args, application):
        """Every operation except ``agent.run``. The caller holds the application lock."""
        if operation not in SCHEMAS or not _valid(operation, args):
            raise ValueError('Invalid agent operation arguments')
        if operation.startswith('acoustic.'):
            return self._acoustic(operation, args)
        if operation.startswith('fleet.'):
            return self._fleet(operation, args)
        if operation == 'agent.status':
            return self.status()
        if operation == 'agent.context':
            return self.context()
        if operation in ('agent.config.get', 'agent.config.set'):
            return self._config(operation, args)
        if operation == 'agent.session.list':
            names = [name for name in os.listdir(self.fd) if re.fullmatch(r'[a-f0-9]{32}\.json', name)]
            if len(names) > MAX_SESSIONS:
                raise AgentFailure('storage_limit', 'Agent session limit reached')
            records = [self.read(name[:-5]) for name in names]
            return sorted([{**{k: v for k, v in self.view({**r, 'items': []}).items() if k not in ('items', 'runs')},
                            'item_count': len(r['items']),
                            **_statistics(r)} for r in records],
                          key=lambda r: (r['last_activity'], r['updated_at']), reverse=True)
        if operation == 'agent.session.create':
            if len(os.listdir(self.fd)) >= MAX_SESSIONS:
                raise AgentFailure('storage_limit', 'Agent session limit reached')
            if 'room_id' in args:
                # Caller already owns process lock; do not recurse into execute/flock.
                application.room_profiles.execute('rooms.get', {'id': args['room_id']}, application)
            now = time.time()
            return self.save(_upgrade({
                'id': uuid.uuid4().hex, 'version': 1, 'name': args.get('name', 'Conversation'),
                'room_id': args.get('room_id'), 'created_at': now, 'updated_at': now,
                'state': 'idle', 'items': [], 'runs': [], 'last_error': None}))
        if operation == 'agent.run':
            raise ValueError('agent.run must not run under the application lock')
        record = self.read(args['id'])
        if operation == 'agent.session.get':
            return self.view(record)
        if operation == 'agent.session.export':
            return self._export(record)
        if record['version'] != args['expected_version']:
            raise AgentFailure('version_conflict', 'Agent session changed; reload before editing')
        if operation == 'agent.session.delete':
            return self._delete(args['id'])
        if operation == 'agent.session.rename':
            title = agent_runtime.plain_text(args['title'], MAX_TITLE_CHARS)
            if not title:
                raise ValueError('A title needs visible text')
            # name is what older clients show. The state stays: a run may be active.
            record.update(title=title, title_source='custom', name=title, version=record['version'] + 1,
                          updated_at=time.time())
            return self.view(self.save(record))
        if operation == 'agent.session.clear':
            return self._clear(record)
        record.update(state='cancelled', version=record['version'] + 1, updated_at=time.time())
        return self.view(self.save(record))

    # ---- runs ------------------------------------------------------------------------------
    def cancel_active(self, identifier):
        """Ask the active run of a conversation to stop. Takes no application lock, so it never waits
        behind a tool. None when nothing runs."""
        with self.runs_lock:
            run = self.runs.get(identifier)
            if run is None:
                return None
            run.cancel.set()
        return self.view(self.read(identifier))

    def cancel_all(self):
        """Shutdown: stop every run and accept no new one."""
        with self.runs_lock:
            self.stopping = True
            for run in self.runs.values():
                run.cancel.set()

    def _begin(self, args, settings, run):
        record = self.read(args['id'])
        if record['version'] != args['expected_version']:
            raise AgentFailure('version_conflict', 'Agent session changed; reload before editing')
        if len(record['items']) > FULL_ITEMS or len(json.dumps(record)) > FULL_BYTES:
            raise AgentFailure('storage_limit', 'Conversation limit reached; start another session')
        with self.runs_lock:
            if self.stopping:
                raise AgentFailure('agent_busy', 'The dashboard is shutting down', ['Try again in a minute'])
            if run.session_id in self.runs or len(self.runs) >= MAX_ACTIVE_RUNS:
                raise AgentFailure('agent_busy', 'The agent is still working on an earlier message',
                                   ['Wait for it to finish, or cancel that run'])
            self.runs[run.session_id] = run
        try:  # counted here, so a run that fails before any reply counts too
            self.budget().begin(run.id, settings.local)
        except agent_guard.BudgetExhausted as error:
            raise AgentFailure('agent_budget_exhausted', error.message, error.requirements) from None
        except (OSError, ValueError):
            raise AgentFailure('storage_invalid', 'Private agent storage unavailable') from None
        _derive_title(record, args['message'])
        record['items'].append({'role': 'user', 'content': args['message'], 'created_at': time.time()})
        record.setdefault('runs', []).append({
            'id': run.id, 'state': 'running', 'created_at': time.time(), 'finished_at': None,
            'provider': settings.provider, 'model': settings.model, 'tool_calls': [], 'usage': None, 'error': None})
        del record['runs'][:-MAX_RUN_HISTORY]
        record.update(state='running', last_error=None, version=record['version'] + 1, updated_at=time.time())
        return self.save(record)

    def _finish(self, run, settings, items, loop, state, failure):
        if loop is not None and not settings.local:  # tokens of a local server cost nothing
            try:
                self.budget().add(run.id, sum(loop.usage.values()))
            except (OSError, ValueError):
                pass  # the conversation is still saved; the next run cannot begin on this storage
        record = self.read(run.session_id)
        error = None if failure is None else {'code': failure.code, 'message': failure.message,
                                              'requirements': failure.requirements}
        entry = next((r for r in record['runs'] if r['id'] == run.id), {})
        entry.update(state=state, finished_at=time.time(), error=error, tool_calls=loop.trace if loop else [],
                     usage=loop.usage if loop else None)
        record.update(items=items, state=state, last_error=error, version=record['version'] + 1, updated_at=time.time())
        try:
            return self.save(record)
        except AgentFailure as limit:
            if limit.code != 'storage_limit':
                raise
            # The tools already acted, so keep their trace and give up the bulky parts instead.
            for item in record['items']:
                item.pop('native', None)
                if item['role'] == 'tool' and len(item['content']) > 1000:
                    item['content'] = json.dumps({'ok': item['ok'], 'truncated': True, 'text': item['content'][:1000]})
            return self.save(record)

    def run(self, application, args, on_event=None):
        """One user message: the updated conversation, or AgentFailure. Call it without a lock.

        ``timeline`` in the arguments adds the timeline fields to the tool events; without it they keep
        the exact form that older clients know. ``on_event`` receives run_start, delta, tool_call,
        tool_result, ping and then exactly one done or error. A failure before run_start changes nothing
        and sends no event.
        """
        if not _valid('agent.run', args) or not args['message'].strip():
            raise ValueError('Invalid agent operation arguments')
        settings, run = self.settings(), agent_runtime.Run(
            args['id'], on_event, timeline=args.get('timeline') is True)
        state, failure, loop, saved = 'failed', AgentFailure('service_unavailable', 'The agent run could not complete'), None, None
        try:
            with application.locked():
                record = self._begin(args, settings, run)
            items = record['items']
            run.emit('run_start', run_id=run.id, session_id=record['id'], version=record['version'],
                     provider=settings.provider, model=settings.model)
            try:
                loop = agent_runtime.ToolLoop(self.provider_factory(settings), application.execute, run,
                                              max_turns=settings.max_turns)
                loop(items)
                state, failure = 'completed', None
            except Cancelled:
                state, failure = 'cancelled', None
            except AgentFailure as error:
                failure = error
            finally:
                with application.locked():
                    saved = self._finish(run, settings, items, loop, state, failure)
                    self._release(run)
        finally:
            self._release(run)
        view, changes = self.view(saved), loop.changes if loop else []
        changed = {'changes_made': changes, 'change_summary': agent_runtime.summarize_changes(changes)}
        if failure is not None:
            run.emit('error', error={'code': failure.code, 'message': failure.message,
                                     'requirements': failure.requirements}, session=view, **changed)
            raise failure
        run.emit('done', session=view, **changed)
        return view

    def _release(self, run):
        with self.runs_lock:
            if self.runs.get(run.session_id) is run:
                del self.runs[run.session_id]
