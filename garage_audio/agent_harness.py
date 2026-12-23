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

from . import agent_guard, agent_runtime, private_records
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
    'agent.session.list': ([], []),
    'agent.config.get': ([], []),
    'agent.config.set': (['provider', 'model', 'credential_ref', 'max_turns', 'timeout_seconds'], []),
    'agent.session.create': ([], ['name', 'room_id']),
    'agent.session.get': (['id'], []),
    'agent.session.delete': (['id', 'expected_version'], []),
    'agent.run': (['id', 'expected_version', 'message'], []),
    'agent.cancel': (['id', 'expected_version'], []),
}
_ID = {'type': 'string', 'pattern': '^[a-f0-9]{32}$'}
_TYPES = {'id': _ID, 'room_id': _ID,
          'expected_version': {'type': 'integer', 'minimum': 1},
          'name': {'type': 'string', 'minLength': 1, 'maxLength': 120},
          'message': {'type': 'string', 'minLength': 1, 'maxLength': 8000},
          'provider': {'type': 'string', 'enum': list(PROVIDERS)},
          'model': {'type': 'string', 'pattern': f'^{agent_runtime.MODEL_PATTERN}$'},
          'credential_ref': {'type': 'string', 'enum': ['application-agent']},
          'max_turns': {'type': 'integer', 'minimum': 1, 'maximum': MAX_TURNS},
          'timeout_seconds': {'type': 'integer', 'minimum': 1, 'maximum': MAX_TIMEOUT}}
OPERATION_SCHEMAS = {
    op: {'type': 'object', 'properties': {k: _TYPES[k] for k in required + optional},
         'required': required, 'additionalProperties': False}
    for op, (required, optional) in SCHEMAS.items()
}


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
        return json.loads(data)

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
            if identifier in self.runs:
                raise AgentFailure('agent_busy', 'The agent is still working in this conversation',
                                   ['Wait for it to finish, or cancel that run'])
            try:
                os.unlink(identifier + '.json', dir_fd=self.fd)
                os.fsync(self.fd)
            except FileNotFoundError:
                raise AgentFailure('not_found', 'Agent session not found') from None
            except OSError:
                raise AgentFailure('storage_invalid', 'Private agent storage unavailable') from None
        return {'deleted': True, 'id': identifier}

    # ---- configuration and status ----------------------------------------------------------
    def saved_config(self):
        """The saved provider choice, or None. Never a credential."""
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
        """What clients see: no provider-specific reasoning blocks, and the live run state."""
        out = {**record, 'items': [{k: v for k, v in item.items() if k != 'native'} for item in record['items']]}
        run = self.runs.get(record['id'])
        if run is not None:
            out['state'] = 'cancelling' if run.cancel.is_set() else 'running'
        elif out['state'] == 'running':  # the dashboard stopped in the middle of a run
            out['state'] = 'interrupted'
        return out

    def execute(self, operation, args, application):
        """Every operation except ``agent.run``. The caller holds the application lock."""
        if operation not in SCHEMAS or not _valid(operation, args):
            raise ValueError('Invalid agent operation arguments')
        if operation == 'agent.status':
            return self.status()
        if operation in ('agent.config.get', 'agent.config.set'):
            return self._config(operation, args)
        if operation == 'agent.session.list':
            names = [name for name in os.listdir(self.fd) if re.fullmatch(r'[a-f0-9]{32}\.json', name)]
            if len(names) > MAX_SESSIONS:
                raise AgentFailure('storage_limit', 'Agent session limit reached')
            records = [self.view(self.read(name[:-5])) for name in names]
            return sorted([{**{k: v for k, v in r.items() if k not in ('items', 'runs')}, 'item_count': len(r['items'])}
                           for r in records], key=lambda r: r['updated_at'], reverse=True)
        if operation == 'agent.session.create':
            if len(os.listdir(self.fd)) >= MAX_SESSIONS:
                raise AgentFailure('storage_limit', 'Agent session limit reached')
            if 'room_id' in args:
                # Caller already owns process lock; do not recurse into execute/flock.
                application.room_profiles.execute('rooms.get', {'id': args['room_id']}, application)
            return self.save({'id': uuid.uuid4().hex, 'version': 1, 'name': args.get('name', 'Conversation'),
                              'room_id': args.get('room_id'), 'created_at': time.time(), 'updated_at': time.time(),
                              'state': 'idle', 'items': [], 'runs': [], 'last_error': None})
        if operation == 'agent.run':
            raise ValueError('agent.run must not run under the application lock')
        record = self.read(args['id'])
        if operation == 'agent.session.get':
            return self.view(record)
        if record['version'] != args['expected_version']:
            raise AgentFailure('version_conflict', 'Agent session changed; reload before editing')
        if operation == 'agent.session.delete':
            return self._delete(args['id'])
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

        ``on_event`` receives run_start, delta, tool_call, tool_result, ping and then exactly one
        done or error. A failure before run_start changes nothing and sends no event.
        """
        if not _valid('agent.run', args) or not args['message'].strip():
            raise ValueError('Invalid agent operation arguments')
        settings, run = self.settings(), agent_runtime.Run(args['id'], on_event)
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
        view = self.view(saved)
        if failure is not None:
            run.emit('error', error={'code': failure.code, 'message': failure.message,
                                     'requirements': failure.requirements}, session=view)
            raise failure
        run.emit('done', session=view)
        return view

    def _release(self, run):
        with self.runs_lock:
            if self.runs.get(run.session_id) is run:
                del self.runs[run.session_id]
