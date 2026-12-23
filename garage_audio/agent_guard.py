"""Limits on how much the on-platform agent may run (stdlib only).

``Budget`` bounds inference: runs per hour, runs per day and provider tokens per day, all in rolling
windows. ``REPEAT_LIMIT`` bounds repetition of one tool inside one run. Neither is an approval step,
and neither applies to tools an MCP client calls directly.

Configuration (environment; an unset, malformed or out-of-range value gives the default):
  GARAGE_AGENT_RUNS_PER_HOUR   1 to 600, default 30
  GARAGE_AGENT_RUNS_PER_DAY    1 to 2000, default 200
  GARAGE_AGENT_TOKENS_PER_DAY  1000 to 100000000, default 2000000
"""
import json
import re
import time

from . import private_records

HOUR, DAY = 3600, 86400
# name: (variable, default, minimum, maximum, window in seconds, what is counted)
LIMITS = {
    'runs_per_hour': ('GARAGE_AGENT_RUNS_PER_HOUR', 30, 1, 600, HOUR, 'runs per hour'),
    'runs_per_day': ('GARAGE_AGENT_RUNS_PER_DAY', 200, 1, 2000, DAY, 'runs per day'),
    'tokens_per_day': ('GARAGE_AGENT_TOKENS_PER_DAY', 2_000_000, 1000, 100_000_000, DAY, 'tokens per day'),
}
USAGE_FILE, MAX_USAGE_BYTES = 'usage.json', 512 * 1024

REPEAT_LIMIT = 6  # calls of one of these tools in one run
REPEAT_LIMITED = frozenset({'audio_volume_set', 'audio_mute_set', 'playback_next', 'playback_previous',
                            'playback_play', 'measurement_start'})


class BudgetExhausted(Exception):
    def __init__(self, message, requirements):
        super().__init__(message)
        self.message, self.requirements = message, requirements


def limits(environ):
    """The active limits. A bad value gives the default, never "unlimited"."""
    out = {}
    for name, (variable, default, low, high, _window, _label) in LIMITS.items():
        text = environ.get(variable, '').strip()
        value = int(text) if re.fullmatch(r'[0-9]{1,12}', text) else default
        out[name] = value if low <= value <= high else default
    return out


def _integer(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _valid(usage):
    return (isinstance(usage, dict) and set(usage) == {'runs', 'blocked_until'} and _integer(usage['blocked_until'])
            and isinstance(usage['runs'], list)
            and all(isinstance(run, dict) and set(run) == {'id', 'at', 'tokens'} and isinstance(run['id'], str)
                    and _integer(run['at']) and _integer(run['tokens']) for run in usage['runs']))


class Budget:
    """Usage of the last day in ``agent-config/usage.json``: one entry per run.

    The caller of ``begin`` and ``add`` holds the application lock. Both may raise OSError or
    ValueError when the private storage cannot be written.
    """

    def __init__(self, root, environ, clock=time.time):
        self.root, self.environ, self.clock = root, environ, clock

    def _load(self, now):
        try:
            with private_records.directory(self.root, 'agent-config') as fd:
                usage = private_records.read(fd, USAGE_FILE, MAX_USAGE_BYTES)
            if not _valid(usage):
                raise ValueError('Invalid usage record')
        except FileNotFoundError:
            return {'runs': [], 'blocked_until': 0}
        except (OSError, ValueError, RecursionError):
            # What was used is unknown, so allow nothing for one hour, then count afresh.
            return {'runs': [], 'blocked_until': now + HOUR}
        # A clock that was ahead for a while must not block the agent for longer than one window.
        runs = [{**run, 'at': min(run['at'], now)} for run in usage['runs']]
        return {'runs': sorted((run for run in runs if now - run['at'] < DAY), key=lambda run: run['at']),
                'blocked_until': min(usage['blocked_until'], now + HOUR)}

    def _save(self, usage):
        with private_records.directory(self.root, 'agent-config') as fd:
            private_records.write(fd, USAGE_FILE, json.dumps(usage, allow_nan=False).encode())

    def _state(self, usage, now, local):
        """limit, remaining and resets_at per limit. resets_at: when runs are accepted again, or None."""
        out = {}
        for name, limit in limits(self.environ).items():
            if name == 'tokens_per_day' and local:
                out[name] = {'limit': None, 'remaining': None, 'resets_at': None}
                continue
            window = LIMITS[name][4]
            entries = [(run['at'], run['tokens'] if name == 'tokens_per_day' else 1)
                       for run in usage['runs'] if now - run['at'] < window]
            used, resets_at = sum(amount for _at, amount in entries), None
            left = used
            for at, amount in entries:  # oldest first, until enough of them have left the window
                if left < limit:
                    break
                left, resets_at = left - amount, at + window
            out[name] = {'limit': limit, 'remaining': max(0, limit - used), 'resets_at': resets_at}
        if usage['blocked_until'] > now:
            hour = out['runs_per_hour']
            hour.update(remaining=0, resets_at=max(usage['blocked_until'], hour['resets_at'] or 0))
        return out

    def status(self, local=False):
        """What is left. Writes nothing."""
        now = int(self.clock())
        return self._state(self._load(now), now, local)

    def begin(self, run_id, local=False):
        """Count one run, or raise BudgetExhausted. A run counts from here on, whatever becomes of it."""
        now = int(self.clock())
        usage = self._load(now)
        state = self._state(usage, now, local)
        spent = [name for name in state if state[name]['resets_at'] is not None]
        if spent:
            self._save(usage)  # keeps the end of a block, and times corrected after a clock change
            name = max(spent, key=lambda item: state[item]['resets_at'])
            variable, label = LIMITS[name][0], LIMITS[name][5]
            when = time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime(state[name]['resets_at']))
            if name == 'runs_per_hour' and usage['blocked_until'] == state[name]['resets_at']:
                raise BudgetExhausted(f'The agent usage record was unreadable, so the limit of runs per hour '
                                      f'counts as used up. It resets at {when}', ['Try again after that time'])
            raise BudgetExhausted(f"The agent reached its limit of {state[name]['limit']} {label}. It resets at {when}",
                                  [f'Try again after that time, or raise {variable} on the server'])
        usage['runs'].append({'id': run_id, 'at': now, 'tokens': 0})
        self._save(usage)

    def add(self, run_id, tokens):
        """Add provider tokens to a run that began earlier."""
        if tokens <= 0:
            return
        now = int(self.clock())
        usage = self._load(now)
        entry = next((run for run in usage['runs'] if run['id'] == run_id), None)
        if entry is None:  # the record was replaced during the run
            entry = {'id': run_id, 'at': now, 'tokens': 0}
            usage['runs'].append(entry)
        entry['tokens'] += tokens
        self._save(usage)
