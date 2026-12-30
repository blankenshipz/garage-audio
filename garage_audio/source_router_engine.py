"""Priority router for several sources, with cut-only ducking, a play cap and a safe halt on DAC loss (stdlib only).

``simulate_source_timeline(config, events)`` checks a ``RouterConfig`` against the hard safety limits, replays
time-ordered ``TimelineEvent`` items through the router and returns a frozen ``RouterReport``; ``to_dict()`` is plain
JSON. Nothing here opens a device, plays a sound or changes a volume: it is a model that says what the router would do.

Every invalid value raises ``SourceRouterError``, a ``ValueError`` whose message starts with the place of the value.
Bools, NaN, infinities and texts are no numbers. A valid value that breaks a safety limit gives a finding instead.

Which source is heard:

* The highest ``priority`` number wins. With equal numbers the source that is already heard stays, then the order of
  the configuration decides. ``measurement_sweep`` and ``speaker_identify`` rank above all other kinds, whatever
  their number, because a measurement must never be mixed with anything.
* A signal counts from ``signal_threshold_dbfs`` on. ``active: false`` is silence, ``active: true`` without a level is
  a signal, and with a level both must agree. Each event holds until the next event of that source.
* A new source must last for ``switch_debounce_s`` before it takes over. If nothing is playing it starts at once.
* A source that falls silent is held for less than ``silence_hold_s``. At exactly that time it is released.
* A higher source with ``duck_lower_priority_db`` below 0, and every ``intercom_alert``, is laid over the source below
  it, which is ducked. If several such sources overlap, the deepest cut applies and cuts are never added up. Any other
  higher source replaces the lower one.
* An exclusive source mutes everything below it.
* ``explicit_stop`` releases one source, or all if no ``source_id`` is given, without a hold.

The play cap counts all time with an output, also across changes of the source. Only ``session_reset_idle_s`` without
any signal sets the counter back; an explicit stop starts this idle time but does not replace it. After the cap the
router stays stopped until then. A lost DAC ends the run for good, as with ``Restart=no``.

Refused settings are never applied to the simulation: gains above 0 dB count as 0 dB, the cap is at most 240 minutes
and there is no fallback output. The simulation ends with the last event; an event with only ``t_s`` extends it.
"""
import argparse
import dataclasses
import json
import math
import os
import re
import sys
from typing import Optional

SCHEMA_VERSION = 1
KIND = 'source_router_report'
MEASUREMENT_KINDS = ('measurement_sweep', 'speaker_identify')
SOURCE_KINDS = MEASUREMENT_KINDS + ('intercom_alert', 'spotify_connect', 'airplay', 'music_assistant', 'vinyl_phono',
                                    'aux_line_in')
STATES = ('IDLE', 'PLAYING', 'DUCKED', 'EXCLUSIVE_OVERRIDE', 'STOPPED_PLAY_CAP', 'HALT_SAFE')

# ---- hard safety limits ---------------------------------------------------------------------------
MAX_GAIN_DB = 0.0
LIMITER_RANGE_DBFS = (-12.0, -0.1)
SWEEP_CEILING_DBFS = -12.0
IDENTIFY_CEILING_DBFS = -20.0
PLAY_CAP_MINUTES = 240.0

# ---- limits of the input --------------------------------------------------------------------------
FLAP_WINDOW_S = 60.0                    # a source that comes back within this time after it lost the output is a flap
MAX_DB, MAX_SECONDS, MAX_INTEGER = 200.0, 1e9, 1_000_000
MAX_SOURCES, MAX_EVENTS = 64, 100_000
MAX_INPUT_BYTES, MAX_JSON_DEPTH = 1024 * 1024, 20
SOURCE_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}')
SAFETY_NOTE = 'Simulation only: no device was opened, nothing was played and no live setting was changed.'


class SourceRouterError(ValueError):
    """A refusal of invalid input with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a SourceRouterError."""
    return {'code': error.code, 'message': error.message}


# ---- validation -----------------------------------------------------------------------------------
def _shown(value):
    """A short ASCII form of any value for an error message."""
    try:
        text = ascii(value)
    except ValueError:                                  # an integer with too many digits
        return 'a very large integer'
    return text if len(text) <= 60 else text[:57] + '...'


def _number(value, name, low, high):
    """The value as a float if it is a finite int or float, and no bool, from low to high."""
    if type(value) not in (int, float) or not low <= value <= high:             # NaN fails every comparison
        raise SourceRouterError(f'{name}: must be a finite number from {low:g} to {high:g}, not {_shown(value)}',
                                'invalid_number')
    return float(value)


def _above_zero(value, name, high):
    number = _number(value, name, 0.0, high)
    if number == 0:
        raise SourceRouterError(f'{name}: must be greater than 0', 'invalid_number')
    return number


def _integer(value, name, low, high):
    if type(value) is not int or not low <= value <= high:
        raise SourceRouterError(f'{name}: must be an integer from {low} to {high}, not {_shown(value)}',
                                'invalid_integer')
    return value


def _bool(value, name):
    if type(value) is not bool:
        raise SourceRouterError(f'{name}: must be true or false, not {_shown(value)}', 'invalid_bool')
    return value


def _identifier(value, name):
    if type(value) is not str or not SOURCE_ID.fullmatch(value):
        raise SourceRouterError(f'{name}: must be 1 to 64 letters, digits or _.:- and start with a letter or digit, '
                                f'not {_shown(value)}', 'invalid_id')
    return value


def _from_dict(cls, data, name):
    """An instance of a dataclass from a dict that has all required and no unknown keys."""
    if type(data) is not dict:
        raise SourceRouterError(f'{name}: must be an object, not {_shown(data)}', 'invalid_schema')
    fields = {field.name: field for field in dataclasses.fields(cls)}
    for key in data:
        if key not in fields:
            raise SourceRouterError(f'{name}: unknown field {_shown(key)}', 'unknown_field')
    for key, field in fields.items():
        if field.default is dataclasses.MISSING and key not in data:
            raise SourceRouterError(f'{name}: the field {key} is required', 'missing_field')
    try:
        return cls(**data)
    except SourceRouterError as error:
        raise SourceRouterError(f'{name}.{error.message}', error.code) from None


def _set(instance, **values):
    for name, value in values.items():
        object.__setattr__(instance, name, value)


# ---- data model -----------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class SourceConfig:
    """One source. ``exclusive`` None means the default of the kind: true for measurements, else false."""
    id: str
    kind: str
    priority: int
    base_trim_db: float = 0.0
    duck_lower_priority_db: float = 0.0
    exclusive: Optional[bool] = None
    signal_threshold_dbfs: float = -55.0
    silence_hold_s: float = 5.0
    switch_debounce_s: float = 0.5
    max_level_dbfs: Optional[float] = None

    def __post_init__(self):
        _identifier(self.id, 'id')
        if type(self.kind) is not str or self.kind not in SOURCE_KINDS:
            raise SourceRouterError(f"kind: must be one of {', '.join(SOURCE_KINDS)}, not {_shown(self.kind)}",
                                    'unknown_kind')
        _integer(self.priority, 'priority', -MAX_INTEGER, MAX_INTEGER)
        _set(self, exclusive=self.is_measurement if self.exclusive is None else _bool(self.exclusive, 'exclusive'))
        for name in ('base_trim_db', 'duck_lower_priority_db', 'signal_threshold_dbfs'):
            _set(self, **{name: _number(getattr(self, name), name, -MAX_DB, MAX_DB)})
        for name in ('silence_hold_s', 'switch_debounce_s'):
            _set(self, **{name: _number(getattr(self, name), name, 0.0, MAX_SECONDS)})
        if self.max_level_dbfs is not None:
            _set(self, max_level_dbfs=_number(self.max_level_dbfs, 'max_level_dbfs', -MAX_DB, MAX_DB))

    @property
    def is_measurement(self):
        return self.kind in MEASUREMENT_KINDS

    @property
    def is_exclusive(self):
        """Whether the router mutes everything below. Measurements always do, whatever is configured."""
        return self.exclusive or self.is_measurement

    @property
    def trim_db(self):
        """The trim that the router applies, never a boost."""
        return min(self.base_trim_db, MAX_GAIN_DB)

    @property
    def duck_db(self):
        """The cut that the router applies to lower sources, never a boost."""
        return min(self.duck_lower_priority_db, MAX_GAIN_DB)

    @property
    def is_overlay(self):
        """Whether the source is laid over a lower one instead of replacing it."""
        return not self.is_exclusive and (self.kind == 'intercom_alert' or self.duck_db < 0)

    @classmethod
    def from_dict(cls, data, name='source'):
        return _from_dict(cls, data, name)

    def to_dict(self):
        return dataclasses.asdict(self)


@dataclasses.dataclass(frozen=True)
class RouterConfig:
    """All sources and the limits of the router."""
    sources: tuple
    limiter_ceiling_dbfs: float = -1.0
    sweep_ceiling_dbfs: float = SWEEP_CEILING_DBFS
    identify_ceiling_dbfs: float = IDENTIFY_CEILING_DBFS
    play_cap_minutes: float = PLAY_CAP_MINUTES
    fallback_to_uncalibrated_output: bool = False
    flap_warn_threshold: int = 3
    session_reset_idle_s: float = 300.0

    def __post_init__(self):
        if type(self.sources) not in (list, tuple) or not 1 <= len(self.sources) <= MAX_SOURCES:
            raise SourceRouterError(f'sources: must be a list of 1 to {MAX_SOURCES} sources', 'invalid_schema')
        sources = tuple(item if isinstance(item, SourceConfig) else SourceConfig.from_dict(item, f'sources[{index}]')
                        for index, item in enumerate(self.sources))
        seen = set()
        for item in sources:
            if item.id in seen:
                raise SourceRouterError(f'sources: the id {item.id} is used twice', 'duplicate_id')
            seen.add(item.id)
        _set(self, sources=sources)
        for name in ('limiter_ceiling_dbfs', 'sweep_ceiling_dbfs', 'identify_ceiling_dbfs'):
            _set(self, **{name: _number(getattr(self, name), name, -MAX_DB, MAX_DB)})
        _set(self, play_cap_minutes=_above_zero(self.play_cap_minutes, 'play_cap_minutes', MAX_SECONDS),
             # Without an idle time every short gap would set the play cap back.
             session_reset_idle_s=_above_zero(self.session_reset_idle_s, 'session_reset_idle_s', MAX_SECONDS))
        _bool(self.fallback_to_uncalibrated_output, 'fallback_to_uncalibrated_output')
        _integer(self.flap_warn_threshold, 'flap_warn_threshold', 1, MAX_INTEGER)

    @property
    def play_cap_s(self):
        """The cap that the router applies, never above 4 hours."""
        return min(self.play_cap_minutes, PLAY_CAP_MINUTES) * 60.0

    def level_ceiling_dbfs(self, kind):
        """The highest level for a measurement kind, the stricter of the hard and the configured one. Else None."""
        if kind == 'measurement_sweep':
            return min(self.sweep_ceiling_dbfs, SWEEP_CEILING_DBFS)
        if kind == 'speaker_identify':
            return min(self.identify_ceiling_dbfs, IDENTIFY_CEILING_DBFS)
        return None

    @classmethod
    def from_dict(cls, data, name='config'):
        return _from_dict(cls, data, name)

    def to_dict(self):
        return {**dataclasses.asdict(self), 'sources': [item.to_dict() for item in self.sources]}


@dataclasses.dataclass(frozen=True)
class TimelineEvent:
    """Something that the router is told at ``t_s``. With only ``t_s`` it lets the time pass."""
    t_s: float
    source_id: Optional[str] = None
    signal_dbfs: Optional[float] = None
    active: Optional[bool] = None
    dac_present: bool = True
    explicit_stop: bool = False

    def __post_init__(self):
        _set(self, t_s=_number(self.t_s, 't_s', 0.0, MAX_SECONDS))
        if self.source_id is not None:
            _identifier(self.source_id, 'source_id')
        if self.signal_dbfs is not None:
            _set(self, signal_dbfs=_number(self.signal_dbfs, 'signal_dbfs', -MAX_DB, MAX_DB))
        if self.active is not None:
            _bool(self.active, 'active')
        _bool(self.dac_present, 'dac_present')
        _bool(self.explicit_stop, 'explicit_stop')
        stated = self.signal_dbfs is not None or self.active is not None
        if stated and self.source_id is None:
            raise SourceRouterError('source_id: is required with signal_dbfs or active', 'missing_field')
        if self.source_id is not None and not stated and not self.explicit_stop and self.dac_present:
            raise SourceRouterError('signal_dbfs: this, active or explicit_stop is required with source_id',
                                    'missing_field')
        if self.explicit_stop and self.active:
            raise SourceRouterError('active: cannot be true together with explicit_stop', 'contradiction')

    @classmethod
    def from_dict(cls, data, name='event'):
        return _from_dict(cls, data, name)

    def to_dict(self):
        return dataclasses.asdict(self)


@dataclasses.dataclass(frozen=True)
class Finding:
    code: str
    severity: str
    message: str
    recommendation: str
    source_id: Optional[str] = None
    t_s: Optional[float] = None

    def to_dict(self):
        return dataclasses.asdict(self)


@dataclasses.dataclass(frozen=True)
class Transition:
    """One entry of the audit log.

    ``duck_db`` is the cut on ``background_source``: 0 if nothing is ducked and None if everything else is muted.
    The gains are the trims plus the ducking, without the limiter.
    """
    t_s: float
    reason: str
    from_source: Optional[str]
    to_source: Optional[str]
    state: str
    duck_db: Optional[float]
    exclusive_mute: bool
    outputs_muted: bool
    background_source: Optional[str]
    active_gain_db: Optional[float]
    background_gain_db: Optional[float]
    cumulative_play_s: float

    def to_dict(self):
        return dataclasses.asdict(self)


@dataclasses.dataclass(frozen=True)
class Summary:
    """``session_play_s`` is the counter of the play cap, ``total_cumulative_play_s`` ignores its resets."""
    flap_count: int
    duck_events: int
    exclusive_overrides: int
    halt_events: int
    play_cap_stops: int
    transition_count: int
    final_state: str
    total_cumulative_play_s: float
    session_play_s: float
    active_source_at_end: Optional[str]

    def to_dict(self):
        return dataclasses.asdict(self)


@dataclasses.dataclass(frozen=True)
class RouterReport:
    config: RouterConfig
    findings: tuple
    transitions: tuple
    summary: Summary
    preset: Optional[str] = None

    @property
    def verdict(self):
        severities = {item.severity for item in self.findings}
        return next((name for name in ('FAIL', 'WARN') if name in severities), 'PASS')

    @property
    def ok(self):
        return self.verdict != 'FAIL'

    @property
    def exit_code(self):
        return 0 if self.ok else 1

    def to_dict(self):
        return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'applied': False, 'live_sound_changed': False,
                'ok': self.ok, 'verdict': self.verdict, 'exit_code': self.exit_code, 'preset': self.preset,
                'findings': [item.to_dict() for item in self.findings],
                'transitions': [item.to_dict() for item in self.transitions],
                'summary': self.summary.to_dict(), 'config': self.config.to_dict(), 'safety_note': SAFETY_NOTE}


# ---- policy ---------------------------------------------------------------------------------------
def _level_finding(where, level, ceiling, source_id=None, t_s=None):
    return Finding('UNSAFE_MEASUREMENT_LEVEL', 'FAIL', f'{where} is {level} dBFS, above {ceiling} dBFS.',
                   f'Lower it to {ceiling:g} dBFS or less before anything is played.', source_id, t_s)


def check_policy(config):
    """The findings on a RouterConfig alone, as a tuple."""
    found = []
    for item in config.sources:
        for name in ('base_trim_db', 'duck_lower_priority_db'):
            value = getattr(item, name)
            if value > MAX_GAIN_DB:
                found.append(Finding('POSITIVE_GAIN_FORBIDDEN', 'FAIL',
                                     f'{name} of {item.id} is {value:+} dB, but the router may only cut.',
                                     f'Set {name} to 0 dB or less and lower the other sources instead.', item.id))
        if item.is_measurement and not item.exclusive:
            found.append(Finding('EXCLUSIVE_REQUIRED', 'FAIL',
                                 f'{item.id} is a {item.kind} with exclusive set to false. It is exclusive anyway.',
                                 'Set exclusive to true, so that nothing else plays during a measurement.', item.id))
        ceiling = config.level_ceiling_dbfs(item.kind)
        if ceiling is not None and item.max_level_dbfs is not None and item.max_level_dbfs > ceiling:
            found.append(_level_finding(f'max_level_dbfs of {item.id}', item.max_level_dbfs, ceiling, item.id))
    for name, hard in (('sweep_ceiling_dbfs', SWEEP_CEILING_DBFS), ('identify_ceiling_dbfs', IDENTIFY_CEILING_DBFS)):
        if getattr(config, name) > hard:
            found.append(_level_finding(name, getattr(config, name), hard))
    low, high = LIMITER_RANGE_DBFS
    if not low <= config.limiter_ceiling_dbfs <= high:
        found.append(Finding('UNSAFE_LIMITER_CEILING', 'FAIL',
                             f'limiter_ceiling_dbfs is {config.limiter_ceiling_dbfs} dBFS, not within {low} to {high}.',
                             f'Set limiter_ceiling_dbfs from {low:g} to {high:g} dBFS, for example -1.'))
    if config.play_cap_minutes > PLAY_CAP_MINUTES:
        found.append(Finding('PLAY_CAP_EXCEEDED', 'FAIL',
                             f'play_cap_minutes is {config.play_cap_minutes}, above {PLAY_CAP_MINUTES:g}.',
                             f'Set play_cap_minutes to {PLAY_CAP_MINUTES:g} or less.'))
    if config.fallback_to_uncalibrated_output:
        found.append(Finding('UNSAFE_DAC_FALLBACK_FORBIDDEN', 'FAIL',
                             'fallback_to_uncalibrated_output is true, but no other output is calibrated.',
                             'Set fallback_to_uncalibrated_output to false. A lost DAC must end in a halt.'))
    return tuple(found)


# ---- simulation -----------------------------------------------------------------------------------
class _Source:
    """What the router knows of one source."""

    def __init__(self, config, index):
        self.config, self.index = config, index
        self.present = False            # has a signal now
        self.since = 0.0                # start of the signal, or of the silence
        self.engaged = False            # has passed the debounce and is not released yet
        self.heard = False              # is on the output, or would be without an exclusive source


@dataclasses.dataclass(frozen=True)
class _Output:
    state: str = 'IDLE'
    active: Optional[_Source] = None
    background: Optional[_Source] = None
    duck_db: Optional[float] = 0.0
    overlays: tuple = ()


def _after(start, duration):
    """A point in time, rounded so that 0.1 + 0.2 is 0.3."""
    return round(start + duration, 9)


class _Router:
    """The state machine. Timers due up to an event run before it, so a limit that is reached exactly counts."""

    def __init__(self, config):
        self.config = config
        self.sources = {item.id: _Source(item, index) for index, item in enumerate(config.sources)}
        self.output = _Output()
        self.now, self.session_s, self.earlier_s, self.quiet_since = 0.0, 0.0, 0.0, None
        self.program, self.left_at = None, {}           # the music on the output, and when others lost it
        self.flaps = self.ducks = self.overrides = self.halts = self.cap_stops = 0
        self.findings, self.transitions, self.too_loud = [], [], set()

    # -- time --
    @property
    def _playing(self):
        return self.output.state in ('PLAYING', 'DUCKED', 'EXCLUSIVE_OVERRIDE')

    def _cap_due(self):
        return _after(self.now, self.config.play_cap_s - self.session_s) if self._playing else math.inf

    def _reset_due(self):
        if self.quiet_since is None or self.session_s == 0:
            return math.inf
        return _after(self.quiet_since, self.config.session_reset_idle_s)

    def _next_timer(self):
        """The time of the next timer, infinite if there is none."""
        state, times = self.output.state, [self._cap_due(), self._reset_due()]
        if state == 'HALT_SAFE':
            return math.inf
        if state != 'STOPPED_PLAY_CAP':
            for item in self.sources.values():
                if item.engaged and not item.present:
                    times.append(_after(item.since, item.config.silence_hold_s))
                elif item.present and not item.engaged:
                    times.append(_after(item.since, item.config.switch_debounce_s))
        return min(times)

    def _pass_time(self, until):
        if self._playing:
            self.session_s += until - self.now
        self.now = until

    def run_until(self, end):
        """Let the time pass and run all timers up to and including ``end``."""
        while (due := self._next_timer()) <= end:
            at_cap, at_reset = due == self._cap_due(), due == self._reset_due()
            self._pass_time(max(due, self.now))
            if at_cap:
                self._stop_at_cap()
            elif at_reset:
                self._reset_session()
            else:
                self._run_source_timers()
        self._pass_time(end)

    def _run_source_timers(self):
        released = False
        for item in self.sources.values():
            if item.engaged and not item.present and _after(item.since, item.config.silence_hold_s) <= self.now:
                item.engaged = item.heard = False
                released = True
            elif item.present and not item.engaged and _after(item.since, item.config.switch_debounce_s) <= self.now:
                item.engaged = True
        self._route('SILENCE_HOLD_EXPIRED' if released else 'PRIORITY_TAKEOVER')

    def _reset_session(self):
        self.earlier_s += self.session_s
        self.session_s, self.quiet_since = 0.0, None
        self._switch(_Output(), 'SESSION_RESET', always=True)

    def _note_quiet(self):
        """Keep the start of the time without any signal."""
        if self.output.state not in ('IDLE', 'STOPPED_PLAY_CAP') or any(i.present for i in self.sources.values()):
            self.quiet_since = None
        elif self.quiet_since is None:
            self.quiet_since = self.now

    # -- events --
    def take(self, event):
        self.run_until(round(event.t_s, 9))
        source = self.sources.get(event.source_id)
        if source is not None and event.signal_dbfs is not None:
            self._check_level(source.config, event)
        if self.output.state == 'HALT_SAFE':
            return                                      # Restart=no: also a DAC that is back changes nothing
        if not event.dac_present:
            self._halt()
            return
        if event.explicit_stop:
            self._stop([source] if source else list(self.sources.values()))
        elif source is not None:
            loud = event.signal_dbfs is None or event.signal_dbfs >= source.config.signal_threshold_dbfs
            present = loud and event.active is not False
            if present != source.present:
                source.present, source.since = present, self.now
        if self.output.state == 'STOPPED_PLAY_CAP':
            self._note_quiet()
        else:
            self._route('EXPLICIT_STOP' if event.explicit_stop else 'PRIORITY_TAKEOVER')
        self.run_until(self.now)                        # a hold or debounce of 0 s

    def _check_level(self, config, event):
        ceiling = self.config.level_ceiling_dbfs(config.kind)
        if ceiling is not None and event.signal_dbfs > ceiling and config.id not in self.too_loud:
            self.too_loud.add(config.id)                # the first one is enough
            self.findings.append(_level_finding(f'The signal of {config.id} at {event.t_s:g} s', event.signal_dbfs,
                                                ceiling, config.id, event.t_s))

    def _stop(self, sources):
        for item in sources:
            if item.present:
                item.present, item.since = False, self.now
            item.engaged = item.heard = False
            self.left_at.pop(item, None)                # a stop on purpose is no flap
            if self.program is item:
                self.program = None

    def _silence(self):
        """Take everything off the output, for a state in which nothing may play."""
        for item in self.sources.values():
            item.engaged = item.heard = False
        self.program, self.left_at = None, {}

    def _halt(self):
        self._silence()
        self.halts += 1
        self._switch(_Output('HALT_SAFE', duck_db=None), 'DAC_LOST_TERMINAL_HALT')
        self.findings.append(Finding(
            'DAC_LOST_TERMINAL_HALT', 'FAIL',
            f'The DAC was lost at {self.now:g} s. All outputs are muted and playback does not restart by itself.',
            'Check the USB connection and the power of the DAC, then start playback by hand at a low volume.',
            t_s=self.now))

    def _stop_at_cap(self):
        self.session_s = self.config.play_cap_s
        self._silence()
        self.cap_stops += 1
        self._switch(_Output('STOPPED_PLAY_CAP', duck_db=None), 'PLAY_CAP_STOP')
        self.findings.append(Finding(
            'PLAY_CAP_STOP', 'WARN',
            f'Playback was stopped at {self.now:g} s after {self.session_s / 60:g} minutes, counted over all sources.',
            f'Give ears and amplifiers a rest. The counter starts again after {self.config.session_reset_idle_s:g} s '
            'without any signal.', t_s=self.now))

    # -- routing --
    @staticmethod
    def _rank(item):
        return not item.config.is_measurement, -item.config.priority, not item.heard, item.index

    def _choose(self):
        """The output that the present and the held sources give."""
        ready = [item for item in self.sources.values() if item.engaged and (item.present or item.heard)]
        if not ready:
            waiting = [item for item in self.sources.values() if item.present]
            if not waiting:
                return _Output()
            ready = [min(waiting, key=self._rank)]      # nothing to switch away from, so no debounce
            ready[0].engaged = True
        ready.sort(key=self._rank)
        top = ready[0]
        if top.config.is_exclusive:
            return _Output('EXCLUSIVE_OVERRIDE', top, duck_db=None)
        if not top.config.is_overlay or len(ready) == 1:
            return _Output('PLAYING', top)
        overlays = [top]
        for item in ready[1:]:
            if not item.config.is_overlay:
                return _Output('DUCKED', top, item, min(o.config.duck_db for o in overlays), tuple(overlays))
            overlays.append(item)
        return _Output('DUCKED', top, ready[1], top.config.duck_db, (top,))             # only overlays

    def _route(self, cause):
        old, new = self.output, self._choose()
        on_output = (new.active, new.background, *new.overlays)
        for item in self.sources.values():
            item.heard = item in on_output or (item.heard and new.state == 'EXCLUSIVE_OVERRIDE')
        if new.state == 'EXCLUSIVE_OVERRIDE' and new.active is not old.active:
            self.overrides += 1
        if set(new.overlays) - set(old.overlays):
            self.ducks += 1
        self._note_program(new)
        self._switch(new, self._reason(old, new, cause))

    @staticmethod
    def _reason(old, new, cause):
        if new.state == 'EXCLUSIVE_OVERRIDE':
            return 'EXCLUSIVE_START'
        if new.state != 'IDLE':
            if old.state == 'IDLE':
                return 'SOURCE_START'
            if old.state == 'EXCLUSIVE_OVERRIDE':
                return 'EXCLUSIVE_RESTORE'
            if new.state == 'DUCKED':
                return 'DUCK_CHANGE' if old.state == 'DUCKED' else 'DUCK_START'
            if old.state == 'DUCKED' and new.active is old.background:
                return 'DUCK_RESTORE'
        return cause

    def _note_program(self, new):
        """Count music that comes back soon after it lost the output. Overlays and measurements are no music."""
        music = new.background or new.active
        if music is not None and music.config.is_measurement:
            return                                      # the music is only muted for a while
        if music is not None and (music.config.is_overlay or music.config.kind == 'intercom_alert'):
            music = None
        if music is self.program:
            return
        if self.program is not None:
            self.left_at[self.program] = self.now
        if music is not None and self.now - self.left_at.pop(music, -math.inf) <= FLAP_WINDOW_S:
            self.flaps += 1
        self.program = music

    def _switch(self, new, reason, always=False):
        """Make this the output and log it if it is a change."""
        old, self.output = self.output, new
        self._note_quiet()
        if new == old and not always:
            return
        active, background = new.active, new.background
        self.transitions.append(Transition(
            t_s=self.now, reason=reason, from_source=old.active and old.active.config.id,
            to_source=active and active.config.id, state=new.state, duck_db=new.duck_db,
            exclusive_mute=new.state == 'EXCLUSIVE_OVERRIDE',
            outputs_muted=new.state in ('STOPPED_PLAY_CAP', 'HALT_SAFE'),
            background_source=background and background.config.id,
            active_gain_db=active and active.config.trim_db,
            background_gain_db=background and round(background.config.trim_db + new.duck_db, 6),
            cumulative_play_s=round(self.session_s, 6)))

    # -- result --
    def summary(self):
        active = self.output.active
        return Summary(self.flaps, self.ducks, self.overrides, self.halts, self.cap_stops, len(self.transitions),
                       self.output.state, round(self.earlier_s + self.session_s, 6), round(self.session_s, 6),
                       active and active.config.id)


def _checked_events(config, events):
    """All events as TimelineEvent, in order and only with known sources."""
    if type(events) not in (list, tuple) or len(events) > MAX_EVENTS:
        raise SourceRouterError(f'events: must be a list of at most {MAX_EVENTS} events', 'invalid_schema')
    known, previous, checked = {item.id for item in config.sources}, 0.0, []
    for index, item in enumerate(events):
        name = f'events[{index}]'
        event = item if isinstance(item, TimelineEvent) else TimelineEvent.from_dict(item, name)
        if event.t_s < previous:
            raise SourceRouterError(f'{name}.t_s: {event.t_s:g} is before the previous event at {previous:g}',
                                    'non_monotonic_time')
        if event.source_id is not None and event.source_id not in known:
            raise SourceRouterError(f'{name}.source_id: {event.source_id} is not a configured source',
                                    'unknown_source')
        previous = event.t_s
        checked.append(event)
    return checked


def simulate_source_timeline(config, events, preset=None):
    """Check the config, replay the events and return a RouterReport.

    ``config`` is a RouterConfig and ``events`` a list of TimelineEvent; plain dicts with the same fields will do.
    Raises SourceRouterError for invalid values. ``preset`` is only a name for the report.
    """
    if not isinstance(config, RouterConfig):
        config = RouterConfig.from_dict(config)
    events = _checked_events(config, events)
    router = _Router(config)
    if events:
        router.now = round(events[0].t_s, 9)
    for event in events:
        router.take(event)
    findings = [*check_policy(config), *router.findings]
    if router.flaps >= config.flap_warn_threshold:
        findings.append(Finding(
            'SOURCE_FLAPPING_WARN', 'WARN',
            f'A source came back within {FLAP_WINDOW_S:g} s after it lost the output, {router.flaps} times.',
            'Use a longer silence_hold_s, so that a gap between two tracks is bridged, and/or a longer '
            'switch_debounce_s, so that short signals do not take over.'))
    return RouterReport(config, tuple(findings), tuple(router.transitions), router.summary(), preset)


# ---- presets --------------------------------------------------------------------------------------
def _source(source_id, kind, priority, **values):
    return {'id': source_id, 'kind': kind, 'priority': priority, **values}


def _on(t_s, source_id, signal_dbfs=-18.0):
    return {'t_s': t_s, 'source_id': source_id, 'signal_dbfs': signal_dbfs}


def _off(t_s, source_id):
    return {'t_s': t_s, 'source_id': source_id, 'active': False}


_SPOTIFY = _source('spotify', 'spotify_connect', 50, base_trim_db=-3.0, silence_hold_s=8.0, switch_debounce_s=1.0)
_AIRPLAY = _source('airplay', 'airplay', 45, base_trim_db=-3.0, silence_hold_s=8.0, switch_debounce_s=1.0)
_VINYL = _source('vinyl', 'vinyl_phono', 20, silence_hold_s=15.0, switch_debounce_s=2.0)
_INTERCOM = _source('door-intercom', 'intercom_alert', 80, base_trim_db=-6.0, duck_lower_priority_db=-12.0,
                    silence_hold_s=1.5, switch_debounce_s=0.2)
_SWEEP = _source('room-sweep', 'measurement_sweep', 100, exclusive=True, silence_hold_s=1.0, switch_debounce_s=0.0,
                 max_level_dbfs=-12.0)

PRESETS = {
    'spotify-vinyl-handoff': {
        'description': 'Spotify Connect ends and yields to the turntable after its silence hold.',
        'config': {'sources': [_SPOTIFY, _VINYL]},
        'events': [_on(0, 'spotify'), _off(180, 'spotify'), _on(183, 'spotify'), _on(590, 'vinyl', -24.0),
                   _off(600, 'spotify'), {'t_s': 1200}]},
    'intercom-ducking-music': {
        'description': 'The garage door intercom ducks Spotify by 12 dB and the music comes back afterwards.',
        'config': {'sources': [_INTERCOM, _SPOTIFY]},
        'events': [_on(0, 'spotify'), _on(120, 'door-intercom', -20.0), _off(135, 'door-intercom'), {'t_s': 300}]},
    'sweep-exclusive-override': {
        'description': 'A room sweep at -15 dBFS mutes the music, which comes back after the stop.',
        'config': {'sources': [_SWEEP, _SPOTIFY, _VINYL]},
        'events': [_on(0, 'spotify'), _on(60, 'room-sweep', -15.0),
                   {'t_s': 90, 'source_id': 'room-sweep', 'explicit_stop': True}, {'t_s': 120}]},
    'rapid-source-flapping-warn': {
        'description': 'A hold of 0.5 s is too short for the gaps between tracks, so that the turntable cuts in.',
        'config': {'sources': [{**_SPOTIFY, 'silence_hold_s': 0.5, 'switch_debounce_s': 0.1},
                               {**_VINYL, 'silence_hold_s': 0.5, 'switch_debounce_s': 0.1}]},
        'events': [_on(0, 'spotify'), _on(1, 'vinyl', -24.0), _off(10, 'spotify'), _on(12, 'spotify'),
                   _off(20, 'spotify'), _on(22, 'spotify'), _off(30, 'spotify'), _on(32, 'spotify'), {'t_s': 40}]},
    'continuous-handoff-hits-4h-cap': {
        'description': 'Spotify, AirPlay and vinyl follow each other without a gap until the 4 hours are over.',
        'config': {'sources': [_SPOTIFY, _AIRPLAY, _VINYL]},
        'events': [_on(0, 'spotify'), _on(4798, 'airplay'), _off(4800, 'spotify'), _on(9597, 'vinyl', -24.0),
                   _off(9600, 'airplay'), _on(14500, 'spotify'), {'t_s': 15000}]},
    'dac-disconnect-halt-safe': {
        'description': 'The USB DAC is lost while music plays. It comes back, but nothing restarts by itself.',
        'config': {'sources': [_SPOTIFY, _VINYL]},
        'events': [_on(0, 'spotify'), {'t_s': 900, 'dac_present': False}, {'t_s': 910}, _on(920, 'spotify')]},
    'positive-duck-or-trim-refused': {
        'description': 'A trim of +3 dB and a ducking of +3 dB are refused.',
        'config': {'sources': [{**_INTERCOM, 'duck_lower_priority_db': 3.0}, {**_SPOTIFY, 'base_trim_db': 3.0}]},
        'events': [_on(0, 'spotify'), _on(30, 'door-intercom', -20.0), _off(40, 'door-intercom'), {'t_s': 60}]},
    'unsafe-playcap-and-fallback': {
        'description': 'A cap of 300 minutes and a fallback to an uncalibrated output are refused.',
        'config': {'sources': [_SPOTIFY, _VINYL], 'play_cap_minutes': 300.0, 'fallback_to_uncalibrated_output': True},
        'events': [_on(0, 'spotify'), {'t_s': 600}]}}


def list_presets():
    """All presets by name, as a copy. Each one is also a valid document for ``simulate_document``."""
    return json.loads(json.dumps(PRESETS))


def run_preset(name):
    """The RouterReport of a preset."""
    if type(name) is not str or name not in PRESETS:
        raise SourceRouterError(f"preset: must be one of {', '.join(PRESETS)}, not {_shown(name)}", 'unknown_preset')
    return simulate_source_timeline(PRESETS[name]['config'], PRESETS[name]['events'], name)


# ---- JSON input -----------------------------------------------------------------------------------
def _check_depth(text):
    """Refuse deep nesting before the parser sees it."""
    depth, in_string, escaped = 0, False, False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char in '[{':
            depth += 1
            if depth > MAX_JSON_DEPTH:
                raise SourceRouterError(f'input: is nested deeper than {MAX_JSON_DEPTH} levels', 'too_deep')
        elif char in ']}':
            depth -= 1


def _unique_keys(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise SourceRouterError('input: an object has the same key twice', 'invalid_json')
    return data


def _no_constant(name):
    raise SourceRouterError(f'input: {name} is not a valid number', 'invalid_json')


def parse_document(data):
    """The value of JSON bytes, within the limits of size and depth."""
    if len(data) > MAX_INPUT_BYTES:
        raise SourceRouterError(f'input: is larger than {MAX_INPUT_BYTES} bytes', 'too_large')
    try:
        text = data.decode('utf-8')
        _check_depth(text)
        return json.loads(text, object_pairs_hook=_unique_keys, parse_constant=_no_constant)
    except SourceRouterError:
        raise
    except ValueError as error:                         # also bad UTF-8 and integers with too many digits
        where = f' at line {error.lineno}' if isinstance(error, json.JSONDecodeError) else ''
        raise SourceRouterError(f'input: is not valid JSON{where}', 'invalid_json') from None


def simulate_document(document):
    """The RouterReport of ``{"config": {...}, "events": [...]}``, with an optional text ``description``."""
    if type(document) is not dict:
        raise SourceRouterError('input: must be an object with config and events', 'invalid_schema')
    for key in document:
        if key not in ('config', 'events', 'description'):
            raise SourceRouterError(f'input: unknown field {_shown(key)}', 'unknown_field')
    for key in ('config', 'events'):
        if key not in document:
            raise SourceRouterError(f'input: the field {key} is required', 'missing_field')
    if type(document.get('description', '')) is not str:
        raise SourceRouterError('description: must be a text', 'invalid_schema')
    return simulate_source_timeline(document['config'], document['events'])


def load_document(path):
    """The parsed JSON of a file, of which never more than the limit is read."""
    try:
        with open(path, 'rb') as file:
            data = file.read(MAX_INPUT_BYTES + 1)
    except (OSError, ValueError) as error:              # ValueError: a path with a null character
        reason = getattr(error, 'strerror', None) or 'invalid path'
        raise SourceRouterError(f'input: cannot be read: {reason}', 'unreadable_file') from None
    return parse_document(data)


# ---- command line ---------------------------------------------------------------------------------
def _presets_text():
    return '\n'.join(['Presets:', *(f"  {name:<32} {values['description']}" for name, values in PRESETS.items())])


def _gain_text(item):
    if item['outputs_muted']:
        return 'all outputs muted'
    if item['exclusive_mute']:
        return 'everything else muted'
    if item['background_source']:
        return f"{item['background_source']} ducked by {item['duck_db']:g} dB"
    return ''


def _report_text(report):
    summary = report['summary']
    title = f" ({report['preset']})" if report['preset'] else ''
    lines = [f"Source router: {report['verdict']}{title}",
             f"  Final state        {summary['final_state']}, source {summary['active_source_at_end'] or 'none'}",
             f"  Played             {summary['total_cumulative_play_s'] / 60:.1f} min",
             f"  Transitions        {summary['transition_count']}, of these {summary['duck_events']} ducks, "
             f"{summary['exclusive_overrides']} exclusive, {summary['play_cap_stops']} cap stops, "
             f"{summary['halt_events']} halts",
             f"  Flaps              {summary['flap_count']}", 'Transitions:']
    lines += [f"  {item['t_s']:>9.1f} s  {item['state']:<18} {item['reason']:<22} {item['from_source'] or '-'} -> "
              f"{item['to_source'] or '-'}  {_gain_text(item)}".rstrip()
              for item in report['transitions']] or ['  none']
    lines += ['Findings:']
    lines += [f"  [{item['severity']}] {item['code']}: {item['message']} {item['recommendation']}"
              for item in report['findings']] or ['  none']
    return '\n'.join([*lines, report['safety_note']])


def _emit(text, error=False):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    stream = sys.stderr if error else sys.stdout
    if stream is None:                                  # closed before the start
        return
    try:
        print(text, file=stream, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)         # for the flush of the interpreter at its end
        os.dup2(sink, stream.fileno())
        os.close(sink)


def _emit_json(value):
    _emit(json.dumps(value, indent=2, allow_nan=False))


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        _emit(f"error: {' '.join(message.split())}", error=True)
        self.exit(2)

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.source_router_engine', allow_abbrev=False,
        description='Check and simulate a priority router for several audio sources. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail (with --all: any fail), 2 invalid values or wrong arguments.')
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    which.add_argument('--all', action='store_true', help='simulate every preset')
    which.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    which.add_argument('--input', metavar='FILE', help='JSON object with config and events, at most 1 MiB')
    parser.add_argument('--json', action='store_true', help='print JSON')
    return parser


def _run_all(as_json):
    reports = [run_preset(name).to_dict() for name in PRESETS]
    verdicts = {item['verdict'] for item in reports}
    verdict = next((name for name in ('FAIL', 'WARN') if name in verdicts), 'PASS')
    code = 1 if verdict == 'FAIL' else 0
    if as_json:
        _emit_json({'schema_version': SCHEMA_VERSION, 'kind': KIND + '_set', 'applied': False,
                    'live_sound_changed': False, 'ok': code == 0, 'verdict': verdict, 'exit_code': code,
                    'reports': reports})
    else:
        _emit('\n\n'.join([*map(_report_text, reports),
                           '\n'.join(['Summary:', *(f"  {item['verdict']}  {item['preset']}" for item in reports)])]))
    return code


def main(argv=None):
    """Print the report of a preset or a file. 0 is pass or warn, 1 fail, 2 invalid values."""
    options = _parser().parse_args(argv)
    if options.list_presets:
        if options.json:
            _emit_json(list_presets())
        else:
            _emit(_presets_text())
        return 0
    if options.all:
        return _run_all(options.json)
    try:
        report = (run_preset(options.preset) if options.preset is not None
                  else simulate_document(load_document(options.input)))
    except SourceRouterError as error:
        if options.json:
            _emit_json(error_payload(error))
        _emit(f'error: {error.message}', error=True)
        return 2
    if options.json:
        _emit_json(report.to_dict())
    else:
        _emit(_report_text(report.to_dict()))
    return report.exit_code


if __name__ == '__main__':
    sys.exit(main())
