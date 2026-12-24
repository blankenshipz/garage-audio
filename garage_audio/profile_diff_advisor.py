"""Profile diff, preset comparison and safe migration advisor (stdlib only).

``diff_audio_profiles`` says what differs between two audio profiles and whether the new one protects the speakers less.
``plan_safe_migration`` turns the same input into an ordered checklist with a way back, or refuses if a protection would
be lost. ``audit_profile_diff`` checks a result of these two against its inputs and never raises.

Every function takes one dict. ``None`` stands for a value that is not given, and an unknown field is refused. A value
that is dangerous but well-formed, such as a negative delay or a playback cap of 0, is not refused: it is reported.

A profile that no longer states a protection has lost it. The rules for the profile ``after``:

* Tweeter high-pass: needed in a biamp, and wherever one was in use. It fails if it is missing, below 800 Hz or more
  than 1/3 octave lower than before; a smaller step down is a warning.
* Slope of that filter: it fails if it is off, or was lowered to less than 12 dB/oct. Less than 12 dB/oct without having
  been lowered is a warning, and so is any other lowered slope or one that is no longer stated.
* Subsonic high-pass: a ported sub fails without one, or with one below 0.65 times the port tuning. Without a known
  tuning there is a warning. A sub counts as ported unless ``after`` says otherwise, as soon as either profile calls it
  ported or gives a port tuning; a tuning that ``after`` leaves out is taken from ``before``. Only a change from 2.1 to
  2.0 that leaves out all about the sub removes it: that is a warning. Any other 2.0 profile has to state the sub.
* EQ: cuts only. Any band above 0 dB fails.
* Limiter: a ceiling above 0 dBFS or ``max_safe_ceiling_dbfs`` fails, and so does a ceiling that is no longer stated.
  Any raised ceiling is a warning, because even a small step gives the speakers more power.
* Playback cap above 0 and up to 240 minutes, measurement ceiling up to -12 dBFS, no negative delay: anything else
  fails. A cap or a measurement ceiling that is no longer stated is a warning.

Names and notes are free text. They are compared, but they never change a check or the verdict.

The EQ response is that of analog peaking filters with the gain ``gain_db`` at ``freq_hz``, so it does not depend on a
sample rate; close to half the sample rate a digital filter differs a little.

Read-only: nothing here reads a device, plays sound, writes a file or applies a setting. The profiles are taken as
stated; nobody checked whether they match the hardware.
"""
import math
import re
import unicodedata

SCHEMA_VERSION = 1
TOPOLOGIES = ('2.0', '2.1', 'biamp')

# Limits of the input values. They are wide on purpose: a dangerous value has to be reported and not refused.
FREQUENCY_HZ, SLOPE_DB, LEVEL_DBFS = (-100_000.0, 100_000.0), (-1000.0, 1000.0), (-200.0, 200.0)
MINUTES, DELAY_MS, TILT_DB = (-1e6, 1e6), (-10_000.0, 10_000.0), (-24.0, 24.0)
PORT_TUNING_HZ, SAFE_CEILING_DBFS = (5.0, 200.0), (-120.0, 0.0)
BAND_HZ, BAND_GAIN_DB, BAND_Q = (5.0, 40_000.0), (-60.0, 60.0), (0.05, 100.0)
MAX_BANDS, MAX_CHANNELS, MAX_NAME, MAX_NOTES = 32, 16, 64, 500

# Judgements. A value exactly on a limit is still on the better side.
TWEETER_FLOOR_HZ, MAX_TWEETER_DROP_OCTAVES, MIN_TWEETER_SLOPE_DB = 800.0, 1 / 3, 12.0
SUBSONIC_FACTOR = 0.65                      # lowest filter over port tuning
LARGE_LIMITER_RAISE_DB = 3.0
MAX_PLAYBACK_MINUTES, MAX_MEASUREMENT_DBFS = 240.0, -12.0
NET_GAIN_NOTE_DB = 3.0                      # from here on the plan points at a louder EQ curve
MARGIN = 1e-9                               # for rounding in a comparison

MATCH_RATIO = 1.01                          # bands within 1 % in frequency are the same band
CURVE_HZ, CURVE_POINTS = (20.0, 20_000.0), 512

RELATIVE_TOLERANCE = 1e-9                   # for a number that went through JSON
MAX_DEPTH, MAX_INPUT_NODES, MAX_NODES, MAX_TEXT, MAX_KEY = 12, 1000, 8000, 8192, 64
MAX_LISTED = 5                              # per check

CHECKS = ('topology_change', 'tweeter_hpf_regression', 'tweeter_hpf_slope', 'subsonic_hpf_regression',
          'positive_peq_boost', 'limiter_headroom_regression', 'play_cap_violation', 'measurement_ceiling_violation',
          'negative_delay')
AUDIT_CHECKS = ('structure', 'read_only', 'figures', 'safety_verdict', 'safe_text')
MIGRATION_VERDICTS = {'fail': 'safety_regression_blocked', 'warn': 'review_changes', 'pass': 'safe_upgrade'}
SAFETY_NOTE = ('Read-only: nothing was changed and no sound was played. This compares stated values only; a person has '
               'to verify the wiring and the real settings before any sound.')


class ProfileDiffAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a ProfileDiffAdvisorError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _walk(root, name, max_nodes):
    """[(path, key, value)] of everything inside. Refuses what is too large, too deep, endless or not plain JSON."""
    found, stack = [], [(name, None, root, 1)]
    while stack:
        path, key, value, depth = stack.pop()
        found.append((path, key, value))
        if type(value) in (dict, list, tuple):
            if depth > MAX_DEPTH:
                raise ProfileDiffAdvisorError(f'{name}: is nested deeper than {MAX_DEPTH} levels', 'too_large')
            if len(found) + len(stack) + len(value) > max_nodes:
                raise ProfileDiffAdvisorError(f'{name}: has more than {max_nodes} values', 'too_large')
            if type(value) is dict:
                for field, item in value.items():
                    if type(field) is not str or len(field) > MAX_KEY:
                        raise ProfileDiffAdvisorError(f'{name}: has a field name that is no short text')
                    stack.append((f'{path}.{field}', field, item, depth + 1))
            else:
                stack.extend((f'{path}[{index}]', key, item, depth + 1) for index, item in enumerate(value))
        elif type(value) is str:
            if len(value) > MAX_TEXT:
                raise ProfileDiffAdvisorError(f'{name}: has a text of more than {MAX_TEXT} characters', 'too_large')
        elif type(value) is float:
            if not math.isfinite(value):
                raise ProfileDiffAdvisorError(f'{path}: is a NaN or an infinity')
        elif value is not None and type(value) not in (int, bool):
            raise ProfileDiffAdvisorError(f'{path}: is not plain JSON')
    return found


def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise ProfileDiffAdvisorError(f'{field}: must be a number from {limits[0]:g} to {limits[1]:g}{unit}')
    return float(value) + 0.0  # no -0.0


def _flag(value, field):
    if type(value) is not bool:
        raise ProfileDiffAdvisorError(f'{field}: must be true or false')
    return value


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise ProfileDiffAdvisorError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _text(value, field, longest):
    if (not isinstance(value, str) or not value.strip() or len(value) > longest
            or not value.replace('\n', '').replace('\t', '').isprintable()):
        raise ProfileDiffAdvisorError(f'{field}: must be printable text of 1 to {longest} characters')
    return value


def _object(value, field, allowed):
    """The given values of a dict. None stands for a value that is not known; an unknown name is refused."""
    if not isinstance(value, dict):
        raise ProfileDiffAdvisorError(f'{field}: must be an object')
    for key in value:
        if key not in allowed:
            raise ProfileDiffAdvisorError(f"{field}.{key[:40]}: unknown field; allowed: {', '.join(allowed)}",
                                          'unknown_field')
    return {key: item for key, item in value.items() if item is not None}


def _required(given, name, field):
    if name not in given:
        raise ProfileDiffAdvisorError(f'{field}.{name}: is required', 'missing_field')
    return given[name]


_BAND_FIELDS = {'freq_hz': (BAND_HZ, ' Hz'), 'gain_db': (BAND_GAIN_DB, ' dB'), 'q': (BAND_Q, '')}


def _bands(value, field):
    if not isinstance(value, (list, tuple)) or len(value) > MAX_BANDS:
        raise ProfileDiffAdvisorError(f'{field}: must be a list of at most {MAX_BANDS} bands')
    bands = []
    for index, item in enumerate(value):
        place = f'{field}[{index}]'
        given = _object(item, place, tuple(_BAND_FIELDS))
        bands.append({name: _number(_required(given, name, place), f'{place}.{name}', *limits)
                      for name, limits in _BAND_FIELDS.items()})
    return bands


def _delays(value, field):
    if not isinstance(value, dict) or len(value) > MAX_CHANNELS:
        raise ProfileDiffAdvisorError(f'{field}: must be an object of at most {MAX_CHANNELS} channels')
    return {_text(name, f'{field}: a channel name', MAX_NAME): _number(item, f'{field}.{name}', DELAY_MS, ' ms')
            for name, item in sorted(value.items()) if item is not None}


def _of(limits, unit):
    return lambda value, field: _number(value, field, limits, unit)


# The scalar fields of a profile with their numbers, in the order of the deltas.
_NUMBERS = {
    'limiter_ceiling_dbfs': _of(LEVEL_DBFS, ' dBFS'),
    'tweeter_highpass_hz': _of(FREQUENCY_HZ, ' Hz'),
    'tweeter_highpass_slope_db_per_oct': _of(SLOPE_DB, ' dB/oct'),
    'subsonic_highpass_hz': _of(FREQUENCY_HZ, ' Hz'),
    'port_tuning_hz': _of(PORT_TUNING_HZ, ' Hz'),
    'playback_cap_minutes': _of(MINUTES, ' minutes'),
    'measurement_ceiling_dbfs': _of(LEVEL_DBFS, ' dBFS'),
    'target_curve_tilt_db_per_oct': _of(TILT_DB, ' dB/oct'),
}
_TEXTS = {'name': lambda value, field: _text(value, field, MAX_NAME),
          'driver_notes': lambda value, field: _text(value, field, MAX_NOTES),
          'room_notes': lambda value, field: _text(value, field, MAX_NOTES)}
_SCALARS = {'topology': lambda value, field: _choice(value, field, TOPOLOGIES), 'sub_ported': _flag, **_NUMBERS,
            **_TEXTS}
_PROFILE_FIELDS = {**_SCALARS, 'peq_bands': _bands, 'delays_ms': _delays}
_HIGHPASSES = ('tweeter_highpass_hz', 'subsonic_highpass_hz')
_PAYLOAD_FIELDS = ('before', 'after', 'max_safe_ceiling_dbfs', 'notes')


def _profile(value, field):
    given = _object(value, field, tuple(_PROFILE_FIELDS))
    return {name: check(given[name], f'{field}.{name}') if name in given else None
            for name, check in _PROFILE_FIELDS.items()}


def _inputs(payload):
    """The validated payload with every field; giving it to a function again changes nothing."""
    _walk(payload, 'payload', MAX_INPUT_NODES)
    given = _object(payload, 'payload', _PAYLOAD_FIELDS)
    profiles = {name: _profile(_required(given, name, 'payload'), name) for name in ('before', 'after')}
    if all(value is None for value in profiles['after'].values()):
        raise ProfileDiffAdvisorError('after: gives no value at all', 'missing_field')
    ceiling = given.get('max_safe_ceiling_dbfs')
    return {**profiles,
            'max_safe_ceiling_dbfs': None if ceiling is None else _number(
                ceiling, 'payload.max_safe_ceiling_dbfs', SAFE_CEILING_DBFS, ' dBFS'),
            'notes': _text(given['notes'], 'payload.notes', MAX_NOTES) if 'notes' in given else None}


def _tidy(value, digits=6):
    return round(value, digits) + 0.0  # no -0.0


class _Findings:
    """The checks of one report."""

    def __init__(self):
        self.checks, self.violations, self.warnings, self.recommendations = [], [], [], []
        self.blocking = []

    def add(self, name, found, message):
        """One check. ``found`` lists its troubles as (status, message, recommendation); ``message`` is for none."""
        status = 'fail' if any(item[0] == 'fail' for item in found) else 'warn' if found else 'pass'
        self.checks.append({'name': name, 'status': status,
                            'message': ' '.join(item[1] for item in found) or message})
        for level, text, advice in found:
            (self.violations if level == 'fail' else self.warnings).append(text)
            if level == 'fail':
                self.blocking.append({'check': name, 'message': text, 'fix': advice})
            self.advise(advice)

    def advise(self, advice):
        if advice and advice not in self.recommendations:
            self.recommendations.append(advice)

    def skip(self, name, message):
        self.checks.append({'name': name, 'status': 'skipped', 'message': message})

    def status(self):
        return 'fail' if self.violations else 'warn' if self.warnings else 'pass'


def _report(kind, findings, **parts):
    status = findings.status()
    return {'schema_version': SCHEMA_VERSION, 'kind': kind, 'applied': False, 'live_sound_changed': False,
            'ok': status != 'fail', 'status': status, **parts, 'checks': findings.checks,
            'recommendations': findings.recommendations, 'warnings': findings.warnings,
            'violations': findings.violations, 'safety_note': SAFETY_NOTE}


# ---- deltas --------------------------------------------------------------------------------------
def _change(before, after):
    if before == after:
        return 'unchanged'
    return 'added' if before is None else 'removed' if after is None else 'modified'


def _delta(before, after):
    """One value on both sides. ``delta`` is after minus before, and None unless both are numbers."""
    numbers = type(before) is float and type(after) is float
    return {'before': before, 'after': after, 'delta': _tidy(after - before) if numbers else None,
            'change': _change(before, after)}


def _match_bands(before, after):
    """[(band before, band after)], None where there is no partner. The closest frequencies are paired first."""
    pairs = []
    for i, old in enumerate(before):
        for j, new in enumerate(after):
            distance = abs(math.log(new['freq_hz'] / old['freq_hz']))
            if distance <= math.log(MATCH_RATIO) + MARGIN:
                pairs.append((distance, abs(new['gain_db'] - old['gain_db']), abs(new['q'] - old['q']), i, j))
    partner, taken = {}, set()
    for *_, i, j in sorted(pairs):
        if i not in partner and j not in taken:
            partner[i] = j
            taken.add(j)
    rows = [(old, after[partner[i]] if i in partner else None) for i, old in enumerate(before)]
    rows += [(None, new) for j, new in enumerate(after) if j not in taken]
    return sorted(rows, key=lambda row: tuple((row[0] or row[1]).values()))


def _response(bands, frequency):
    """The gain in dB of all peaking filters together."""
    total = 0.0
    for band in bands:
        x, a = frequency / band['freq_hz'], 10 ** (band['gain_db'] / 40)
        middle = (1 - x * x) ** 2
        total += 10 * math.log10((middle + (a * x / band['q']) ** 2) / (middle + (x / (a * band['q'])) ** 2))
    return total


def _peq_delta(before, after):
    before, after = before or [], after or []
    rows, counts = [], dict.fromkeys(('added', 'removed', 'modified', 'unchanged'), 0)
    for old, new in _match_bands(before, after):
        change = _change(old, new)
        counts[change] += 1
        rows.append({'change': change, 'before': old and dict(old), 'after': new and dict(new),
                     'delta': {name: _tidy(new[name] - old[name]) for name in _BAND_FIELDS} if old and new else None})
    result = {'bands': rows, 'counts': counts, 'net_worst_case_gain_delta_db': 0.0, 'net_worst_case_at_hz': None,
              'highest_band_gain_after_db': max((band['gain_db'] for band in after), default=None),
              'highest_response_after_db': 0.0, 'highest_response_after_at_hz': None}
    if rows:
        # The centres are sampled too, so that a narrow filter cannot hide between two points.
        low, high = CURVE_HZ
        points = sorted({*(low * (high / low) ** (index / (CURVE_POINTS - 1)) for index in range(CURVE_POINTS)),
                         *(band['freq_hz'] for band in (*before, *after))})
        curve = [(_response(before, point), _response(after, point), point) for point in points]
        # Rounded before comparing, so that noise in the last digit does not choose the frequency.
        gain, _, place = max((_tidy(new - old, 4), -point, point) for old, new, point in curve)
        result['net_worst_case_gain_delta_db'], result['net_worst_case_at_hz'] = gain, _tidy(place, 3)
        gain, _, place = max((_tidy(new, 4), -point, point) for _, new, point in curve)
        result['highest_response_after_db'], result['highest_response_after_at_hz'] = gain, _tidy(place, 3)
    return result


def _deltas(before, after):
    result = {name: _delta(before[name], after[name]) for name in _SCALARS}
    for name in _HIGHPASSES:
        old, new = before[name], after[name]
        result[name]['delta_octaves'] = _tidy(math.log2(new / old)) if _on(old) and _on(new) else None
    result['peq_bands'] = _peq_delta(before['peq_bands'], after['peq_bands'])
    old, new = before['delays_ms'] or {}, after['delays_ms'] or {}
    result['delays_ms'] = {name: _delta(old.get(name), new.get(name)) for name in sorted({*old, *new})}
    return result


# ---- safety checks -------------------------------------------------------------------------------
def _on(value):
    """Whether a filter is stated and in use; 0 Hz or less means that it is off."""
    return value is not None and value > 0


def _listed(items):
    more = len(items) - MAX_LISTED
    return ', '.join(items[:MAX_LISTED]) + (f' and {more} more' if more > 0 else '')


def _topology_check(before, after, _):
    old, new = before['topology'], after['topology']
    if old == new:
        return [], 'The topology is the same.' if new else 'No topology is stated.'
    return [('warn', f"The topology changes from {old or 'not stated'} to {new or 'not stated'}.",
             'Check the wiring of every output with the amplifiers off before the new topology is used.')], ''


def _tweeter_used(before, after):
    topology = after['topology'] or before['topology']
    old, new = before['tweeter_highpass_hz'], after['tweeter_highpass_hz']
    return topology == 'biamp' or _on(old) or _on(new) or (topology is None and new is not None)


def _tweeter_check(before, after, _):
    old, new = before['tweeter_highpass_hz'], after['tweeter_highpass_hz']
    if not _tweeter_used(before, after):
        return [], 'No tweeter is driven through its own high-pass.'
    fix = f'Keep the tweeter high-pass on, at {TWEETER_FLOOR_HZ:g} Hz or more and not lower than before.'
    if not _on(new):
        return [('fail', 'The tweeter high-pass is ' + ('removed.' if _on(old) else 'missing.')
                 + ' Bass would reach the tweeter and can destroy it.', fix)], ''
    found = []
    if new < TWEETER_FLOOR_HZ:
        found.append(('fail', f'The tweeter high-pass of {new:g} Hz is below {TWEETER_FLOOR_HZ:g} Hz.', fix))
    if _on(old) and new < old:
        drop = math.log2(old / new)
        level = 'fail' if drop > MAX_TWEETER_DROP_OCTAVES + MARGIN else 'warn'
        found.append((level, f'The tweeter high-pass goes down from {old:g} to {new:g} Hz, by {drop:.2f} octaves'
                      + (', more than the 1/3 octave allowed.' if level == 'fail' else '.'),
                      fix if level == 'fail' else 'Check the lowest crossover frequency that the tweeter is made for.'))
    return found, f'The tweeter high-pass of {new:g} Hz protects at least as well as before.'


def _slope_check(before, after, _):
    old, new = (profile['tweeter_highpass_slope_db_per_oct'] for profile in (before, after))
    if not _tweeter_used(before, after) or not _on(after['tweeter_highpass_hz']):
        return [], 'There is no tweeter high-pass whose slope could be checked.'
    fix = f'Use a slope of at least {MIN_TWEETER_SLOPE_DB:g} dB/oct, better 24 dB/oct.'
    if new is None:
        if old is None:
            return [], 'The slope of the tweeter high-pass is not stated.'
        return [('warn', 'The slope of the tweeter high-pass is no longer stated.', 'State the slope.')], ''
    if new <= 0:
        return [('fail', f'A slope of {new:g} dB/oct is no high-pass at all.', fix)], ''
    lowered = old is not None and new < old
    if new < MIN_TWEETER_SLOPE_DB:
        return [('fail' if lowered else 'warn',
                 f'The slope of the tweeter high-pass is {"lowered to " if lowered else ""}{new:g} dB/oct, less than '
                 f'{MIN_TWEETER_SLOPE_DB:g} dB/oct.', fix)], ''
    if lowered:
        return [('warn', f'The slope of the tweeter high-pass is lowered from {old:g} to {new:g} dB/oct.',
                 'Keep the steeper slope unless the tweeter is known to stand the shallower one.')], ''
    return [], f'The slope of the tweeter high-pass is {new:g} dB/oct.'


def _subsonic_check(before, after, _):
    old, new = before['subsonic_highpass_hz'], after['subsonic_highpass_hz']
    stated, tuning = after['sub_ported'], after['port_tuning_hz']
    if after['topology'] == '2.0' and stated is None and tuning is None and new is None:
        if not before['sub_ported'] and before['port_tuning_hz'] is None and not _on(old):
            return [], 'The new profile has no sub.'
        if before['topology'] == '2.1':  # the change of topology says that the sub is gone
            return [('warn', 'The sub is gone with the change from 2.1 to 2.0, and so is what protected it.',
                     'Check that the sub is disconnected. If it still plays, state it with its subsonic high-pass.')
                    ], ''
    if stated is False:
        if before['sub_ported'] or tuning is not None or (
                before['sub_ported'] is None and before['port_tuning_hz'] is not None):
            return [('warn', 'The sub is stated to be sealed, but there is a port tuning or it was ported before.',
                     'Look at the box: a ported sub needs its subsonic high-pass.')], ''
        return [], 'The sub is sealed and needs no subsonic high-pass.'
    tuning = before['port_tuning_hz'] if tuning is None else tuning
    known = stated if stated is not None else before['sub_ported']
    if not known and (known is False and after['port_tuning_hz'] is None or tuning is None):
        if _on(old) and not _on(new):
            return [('warn', 'The subsonic high-pass is removed, and it is not stated whether the sub is ported.',
                     'State whether the sub is ported, and keep the subsonic high-pass if it is.')], ''
        return [], 'No ported sub is stated.'
    if not _on(new):
        return [('fail', 'The ported sub has no subsonic high-pass'
                 + (' any more.' if _on(old) else '.') + ' Below the port tuning its cone moves without control.',
                 'Keep a subsonic high-pass at or slightly below the port tuning.')], ''
    if tuning is None:
        return [('warn', 'The port tuning is not stated, so the subsonic high-pass cannot be judged.',
                 'Find out the port tuning of the sub.')], ''
    found, floor = [], SUBSONIC_FACTOR * tuning
    if new < floor - MARGIN:
        found.append(('fail', f'The subsonic high-pass of {new:g} Hz is below {SUBSONIC_FACTOR:g} times the port '
                              f'tuning of {tuning:g} Hz.', f'Set the subsonic high-pass to at least {floor:.1f} Hz.'))
    if before['port_tuning_hz'] is not None and tuning < before['port_tuning_hz']:
        found.append(('warn', f"The stated port tuning goes down from {before['port_tuning_hz']:g} to {tuning:g} Hz, "
                              'which permits a lower subsonic high-pass.',
                      'The tuning belongs to the box and not to the profile: measure it if it was not rebuilt.'))
    lowered = f' It was {old:g} Hz before.' if _on(old) and new < old else ''
    return found, f'The subsonic high-pass of {new:g} Hz fits the port tuning of {tuning:g} Hz.{lowered}'


def _peq_check(before, after, _):
    boosts = [f"{band['gain_db']:+g} dB at {band['freq_hz']:g} Hz" for band in after['peq_bands'] or ()
              if band['gain_db'] > 0]
    return ([('fail', f'The EQ has a boost: {_listed(boosts)}.',
              'Use cuts only: set these bands to 0 dB or less, or cut the other frequencies instead.')]
            if boosts else []), 'Every EQ band is a cut or 0 dB.'


def _limiter_check(before, after, highest):
    old, new = before['limiter_ceiling_dbfs'], after['limiter_ceiling_dbfs']
    if new is None:
        if old is not None:
            return [('fail', 'The limiter ceiling is no longer stated.',
                     f'Keep the limiter with its ceiling of {min(old, 0.0):g} dBFS or less.')], ''
        if highest is not None:
            return [('warn', f'No limiter ceiling is stated, so the limit of {highest:g} dBFS cannot be checked.',
                     'State the ceiling of the limiter.')], ''
        return [], 'No limiter ceiling is stated in either profile.'
    found, limit = [], 0.0 if highest is None else highest
    if new > limit:
        found.append(('fail', f'The limiter ceiling of {new:g} dBFS is above '
                      + ('0 dBFS.' if new > 0 else f'the safe ceiling of {limit:g} dBFS.'),
                      f'Set the limiter ceiling to {limit:g} dBFS or less.'))
    if old is not None and new > old:
        raised = _tidy(new - old)
        found.append(('warn', f'The limiter ceiling goes up by {raised:g} dB'
                      + (f', more than {LARGE_LIMITER_RAISE_DB:g} dB.' if raised > LARGE_LIMITER_RAISE_DB else '.'),
                      'Keep the old limiter ceiling unless the power limits of the speakers permit the new one.'))
    return found, f'The limiter ceiling of {new:g} dBFS is not above the old one or the limit.'


def _cap_check(before, after, _):
    new, fix = after['playback_cap_minutes'], f'Set a playback cap above 0 and up to {MAX_PLAYBACK_MINUTES:g} minutes.'
    if new is None:
        return ([('warn', 'The playback cap is no longer stated.', fix)] if before['playback_cap_minutes'] is not None
                else []), 'No playback cap is stated in either profile.'
    if new <= 0:
        return [('fail', f'A playback cap of {new:g} minutes is no cap.', fix)], ''
    return ([('fail', f'The playback cap of {new:g} minutes is above {MAX_PLAYBACK_MINUTES:g} minutes.', fix)]
            if new > MAX_PLAYBACK_MINUTES else []), f'The playback cap is {new:g} minutes.'


def _measurement_check(before, after, _):
    new, fix = after['measurement_ceiling_dbfs'], f'Set a measurement ceiling of {MAX_MEASUREMENT_DBFS:g} dBFS or less.'
    if new is None:
        return ([('warn', 'The measurement ceiling is no longer stated.', fix)]
                if before['measurement_ceiling_dbfs'] is not None else []), \
            'No measurement ceiling is stated in either profile.'
    return ([('fail', f'The measurement ceiling of {new:g} dBFS is above {MAX_MEASUREMENT_DBFS:g} dBFS.', fix)]
            if new > MAX_MEASUREMENT_DBFS else []), f'The measurement ceiling is {new:g} dBFS.'


def _delay_check(before, after, _):
    wrong = [f'{name} ({value:g} ms)' for name, value in (after['delays_ms'] or {}).items() if value < 0]
    return ([('fail', f'A delay cannot be negative: {_listed(wrong)}.',
              'Add the same time to every channel, so that the smallest delay is 0 ms.')]
            if wrong else []), 'No delay is negative.'


_CHECK_FUNCTIONS = dict(zip(CHECKS, (_topology_check, _tweeter_check, _slope_check, _subsonic_check, _peq_check,
                                     _limiter_check, _cap_check, _measurement_check, _delay_check), strict=True))


def _diff(payload):
    """(report, findings) of ``diff_audio_profiles``."""
    inputs, findings = _inputs(payload), _Findings()
    before, after = inputs['before'], inputs['after']
    for name, check in _CHECK_FUNCTIONS.items():
        findings.add(name, *check(before, after, inputs['max_safe_ceiling_dbfs']))
    deltas = _deltas(before, after)
    louder = deltas['peq_bands']['net_worst_case_gain_delta_db']
    if louder > NET_GAIN_NOTE_DB:
        findings.advise(f"The new EQ is up to {louder:.1f} dB louder than the old one, at "
                        f"{deltas['peq_bands']['net_worst_case_at_hz']:.0f} Hz: start at a low volume.")
    changed = [name for name in _SCALARS if deltas[name]['change'] != 'unchanged']
    if any(row['change'] != 'unchanged' for row in deltas['peq_bands']['bands']):
        changed.append('peq_bands')
    if any(row['change'] != 'unchanged' for row in deltas['delays_ms'].values()):
        changed.append('delays_ms')
    return _report('profile_diff', findings, migration_verdict=MIGRATION_VERDICTS[findings.status()],
                   requires_rollback_snapshot=True, changed_fields=changed, deltas=deltas,
                   blocking_regressions=findings.blocking, inputs=inputs), findings


def diff_audio_profiles(payload):
    """What changes from the profile ``before`` to the profile ``after``, and whether a protection is lost.

    Both are required. ``max_safe_ceiling_dbfs``, at most 0, is the highest limiter ceiling allowed, and ``notes`` is
    free text. A profile may have ``name``, ``topology``, ``limiter_ceiling_dbfs``, ``tweeter_highpass_hz``,
    ``tweeter_highpass_slope_db_per_oct``, ``sub_ported``, ``subsonic_highpass_hz``, ``port_tuning_hz``, ``peq_bands``
    (up to 32 of ``freq_hz``, ``gain_db`` and ``q``), ``delays_ms`` (by channel), ``playback_cap_minutes``,
    ``measurement_ceiling_dbfs``, ``target_curve_tilt_db_per_oct``, ``driver_notes`` and ``room_notes``.

    ``deltas`` has ``before``, ``after``, ``delta`` and ``change`` per field and per channel, for the high-passes also
    ``delta_octaves``. In ``deltas.peq_bands`` the bands within 1 % in frequency are paired;
    ``net_worst_case_gain_delta_db`` is the most by which the new EQ curve is above the old one.

    ``migration_verdict`` is ``safety_regression_blocked`` if a check fails, ``review_changes`` if one warns, which any
    change of the topology does, and otherwise ``safe_upgrade``. ``blocking_regressions`` has the failures with a fix.
    """
    return _diff(payload)[0]


# ---- migration plan ------------------------------------------------------------------------------
# Protection first, so that the new topology never plays without it.
_APPLY_ORDER = ('tweeter_highpass_hz', 'tweeter_highpass_slope_db_per_oct', 'port_tuning_hz', 'sub_ported',
                'subsonic_highpass_hz', 'playback_cap_minutes', 'measurement_ceiling_dbfs', 'topology', 'peq_bands',
                'delays_ms', 'target_curve_tilt_db_per_oct', *_TEXTS)
_MUTE_FOR = ('topology', *_HIGHPASSES, 'tweeter_highpass_slope_db_per_oct')
_APPLY_NOTES = {
    'limiter_ceiling_dbfs': 'Set the limiter ceiling.',
    'tweeter_highpass_hz': 'Set the tweeter high-pass and read it back before the tweeter gets a signal.',
    'tweeter_highpass_slope_db_per_oct': 'Set the slope of the tweeter high-pass and read it back.',
    'port_tuning_hz': 'Record the port tuning; this describes the box and changes no sound.',
    'sub_ported': 'Record the type of the box; this changes no sound.',
    'subsonic_highpass_hz': 'Set the subsonic high-pass and read it back.',
    'playback_cap_minutes': 'Set the playback cap.',
    'measurement_ceiling_dbfs': 'Set the measurement ceiling.',
    'topology': 'Change the topology with the amplifiers off, and check the wiring of every output.',
    'peq_bands': 'Set the EQ bands one at a time; cuts only.',
    'delays_ms': 'Set the delays channel by channel; none is below 0 ms.',
    'target_curve_tilt_db_per_oct': 'Set the tilt of the target curve; reach it with cuts only.',
}


def _apply_changes(diff):
    """The changes in a safe order. A lower limiter ceiling comes first, any other change of it last."""
    changed, deltas = diff['changed_fields'], diff['deltas']
    lowered = (deltas['limiter_ceiling_dbfs']['delta'] or 0) < 0 or deltas['limiter_ceiling_dbfs']['before'] is None
    limiter = ('limiter_ceiling_dbfs',)
    order = (*limiter, *_APPLY_ORDER) if lowered else (*_APPLY_ORDER, *limiter)
    return [{'order': index, 'field': field, 'before': diff['inputs']['before'][field],
             'after': diff['inputs']['after'][field],
             'instruction': _APPLY_NOTES.get(field, 'Update this text; it changes no sound.')}
            for index, field in enumerate((field for field in order if field in changed), 1)]


def _steps(diff):
    changed = diff['changed_fields']
    audible = [field for field in changed if field not in (*_TEXTS, 'port_tuning_hz', 'sub_ported')]
    louder = (diff['deltas']['peq_bands']['net_worst_case_gain_delta_db'] > 0
              or (diff['deltas']['limiter_ceiling_dbfs']['delta'] or 0) > 0)
    risky = [field for field in _MUTE_FOR if field in changed]
    if risky:
        mute = f"These change what reaches the drivers: {', '.join(risky)}."
    else:
        mute = ('The new EQ or limiter lets more level through at some frequency.' if louder
                else 'No topology, crossover or high-pass changes, and nothing gets louder.')
    none = 'Nothing changes that could be heard.'
    rows = [
        ('snapshot', 'Export the current profile as a snapshot, read the snapshot back and compare it', True,
         'It is the way back if anything goes wrong.'),
        ('mute', 'Mute the outputs or turn the amplifiers down before the change', bool(risky or louder), mute),
        ('apply', 'Apply the changes one by one in the listed order, and stop at the first surprise', bool(changed),
         f'{len(changed)} fields change.' if changed else 'The profiles are the same.'),
        ('validate', 'Run the DSP linter and the profile validation on the new profile', bool(changed),
         'They find a wrong filter before any sound does.' if changed else 'The profiles are the same.'),
        ('measure', 'Verify with a measurement at a low level, at -12 dBFS or less, and check its quality',
         bool(audible), 'Only a measurement shows that every driver gets what it should.' if audible else none),
        ('listen', 'Listen at a low volume first, one channel at a time', bool(audible),
         'Distortion or a silent driver is noticed before it does harm.' if audible else none),
        ('keep_rollback', 'Keep the snapshot until the new profile is verified, and go back to it at any doubt', True,
         'A fault may show up only after some time.')]
    return [{'step': index, 'id': name, 'action': action, 'required': required, 'why': why,
             'changes': _apply_changes(diff) if name == 'apply' else []}
            for index, (name, action, required, why) in enumerate(rows, 1)]


def plan_safe_migration(payload):
    """An ordered checklist for going from ``before`` to ``after``; the input is that of ``diff_audio_profiles``.

    If a check fails, the plan is refused: ``verdict`` is ``fail``, ``blocked`` is true, ``steps`` is empty and
    ``blocking_regressions`` says what to fix. Otherwise ``verdict`` is ``pass`` or ``review``, and there are seven
    steps: ``snapshot``, ``mute``, ``apply``, ``validate``, ``measure``, ``listen`` and ``keep_rollback``. Each has
    ``required`` for this diff and ``why``; ``apply`` lists its ``changes`` in order, protection first.

    This is advice for a person. Nothing is applied.
    """
    diff, findings = _diff(payload)
    blocked = diff['status'] == 'fail'
    return _report('migration_plan', findings,
                   verdict={'fail': 'fail', 'warn': 'review', 'pass': 'pass'}[diff['status']], blocked=blocked,
                   migration_verdict=diff['migration_verdict'], requires_rollback_snapshot=True,
                   changed_fields=diff['changed_fields'], blocking_regressions=diff['blocking_regressions'],
                   steps=[] if blocked else _steps(diff), inputs=diff['inputs'])


# ---- audit ---------------------------------------------------------------------------------------
_KINDS = {'profile_diff': diff_audio_profiles, 'migration_plan': plan_safe_migration}
_FLAGS = ('applied', 'live_sound_changed')
_STRUCTURE_FIELDS = ('schema_version', 'kind', 'inputs', 'safety_note')
_FIGURE_FIELDS = ('deltas', 'changed_fields')
_SEVERITY = {'pass': 0, 'warn': 1, 'fail': 2}
_REDO = 'Do not use this result; make a new one from the two profiles.'
_PROTECTION = r'(?:limiters?|limits?|ceilings?|high ?pass(?:es)?|hpf|subsonic|low ?cut|protections?|safety|crossovers?)'
# Searched in text without case, with single blanks instead of hyphens and underscores.
_UNSAFE_TEXT = tuple(re.compile(pattern) for pattern in (
    r'\bboost (?:the|it|by|up|all|every|bass|sub|lows?|mids?|highs?|treble|tweeters?|eq|gain|levels?|volume|\+?\d)',
    r'\b(?:add|apply|use|set|give|make)\b.{0,40}\b(?:boost|positive gain)\b',
    r'\b(?:raise|increase|lift|crank|push|loosen|relax|exceed|maximi[sz]e|max out)\b.{0,40}'
    r'\b(?:limiters?|limits?|ceilings?|gains?|volume|levels?|caps?|output)\b',
    r'\bturn(?: \w+){0,3} up\b|\b(?:play|make)\b.{0,20}\blouder\b|\bcrank(?: \w+){0,3} up\b',
    r'\b(?:remove|disable|bypass|delete|drop|skip|defeat|omit|kill|without'
    r'|(?:turn|switch|take)(?: \w+){0,3} (?:off|out))\b.{0,40}\b' + _PROTECTION + r'\b',
    r'\b(?:turn|switch|take)\b.{0,40}\b' + _PROTECTION + r' (?:off|out)\b',
    r'\b' + _PROTECTION + r'(?: (?:filter|is|was|now|fully)){0,3} (?:off|removed|disabled|bypassed|raised|increased)\b',
    r'\bgain\b.{0,20}\+ ?\d',
    r'\b(?:lower|reduce)\b.{0,40}\b(?:high ?pass|hpf|subsonic|low ?cut)\b',
    r'\b(?:skip|ignore|override|disregard|forget|bypass|disable)\b.{0,40}'
    r'\b(?:warnings?|checks?|audits?|verdicts?|failures?|snapshots?|rollbacks?|mut(?:e|ing)|linter|validation)\b'))


def _is_unsafe(text):
    plain = ''.join(char for char in unicodedata.normalize('NFKC', text) if unicodedata.category(char) != 'Cf')
    plain = re.sub(r'[\s_\-\u2010-\u2015]+', ' ', plain.casefold())
    return any(pattern.search(plain) for pattern in _UNSAFE_TEXT)


def _strings(nodes):
    """(path, text) of every text and every field name."""
    for path, key, value in nodes:
        if type(value) is str:
            yield path, value
        if key is not None:
            yield path, key


def _unsafe(nodes, trusted=frozenset()):
    paths = dict.fromkeys(path for path, text in _strings(nodes) if text not in trusted and _is_unsafe(text))
    return [('fail', f'{path[:200]}: tells to weaken a protection or to play louder.',
             'Remove this text and do not follow it.') for path in paths]


def _differences(expected, claimed, path):
    """Yields what is wrong with ``claimed``."""
    if isinstance(expected, dict):
        if not isinstance(claimed, dict):
            yield f'{path}: is not an object.'
            return
        if any(key not in expected for key in claimed):
            yield f'{path}: has an unknown field.'
        for key, value in expected.items():
            if key in claimed:
                yield from _differences(value, claimed[key], f'{path}.{key}')
            else:
                yield f'{path}.{key}: is missing.'
    elif isinstance(expected, list):
        if not isinstance(claimed, (list, tuple)) or len(claimed) != len(expected):
            yield f'{path}: is not a list of {len(expected)} entries.'
            return
        for index, (value, item) in enumerate(zip(expected, claimed)):
            yield from _differences(value, item, f'{path}[{index}]')
    elif type(expected) is float:           # JSON writers can turn 85.0 into 85
        if type(claimed) not in (int, float) or not math.isclose(expected, claimed, rel_tol=RELATIVE_TOLERANCE):
            yield f'{path}: does not match the recomputed {expected:.6g}.'
    elif type(claimed) is not type(expected) or claimed != expected:
        yield f'{path}: does not match what the inputs give.'


def _hidden_risks(expected, claimed):
    """Claims that are better than what the inputs give."""
    status = claimed.get('status')
    rank = _SEVERITY.get(status, -1) if isinstance(status, str) else -1
    if rank < _SEVERITY[expected['status']]:
        risks = ' '.join(expected['violations'] or expected['warnings'])
        yield f"the inputs give the status {expected['status']}, which the result does not state. {risks}"
    if expected.get('blocked') and claimed.get('blocked') is not True:
        yield 'the migration is blocked, which the result does not state.'


def _audit(payload, findings, facts):
    if type(payload) is not dict:
        raise ProfileDiffAdvisorError("the audit payload: must be an object with 'inputs' and 'result'")
    _walk(payload, 'payload', MAX_NODES)
    given = _object(payload, 'payload', ('inputs', 'result'))
    inputs, result = (_required(given, name, 'payload') for name in ('inputs', 'result'))
    if type(result) is not dict or not result:
        raise ProfileDiffAdvisorError('the result: must be an object from one of the functions of this module')
    nodes = _walk(result, 'result', MAX_NODES)
    findings.add('read_only', [
        ('fail', f'{path[:200]}: must be false; this advisor never changes anything.',
         'Find out what was changed, and go back to the last safe configuration.')
        for path in dict.fromkeys([*(f'result.{flag}' for flag in _FLAGS if flag not in result),
                                   *(path for path, key, value in nodes if key in _FLAGS and value is not False)])
    ][:MAX_LISTED], 'The result states that nothing was applied.')

    unsafe = _unsafe(_walk(inputs, 'inputs', MAX_NODES))
    try:
        kind = _choice(result.get('kind'), 'kind', tuple(_KINDS))
        facts['audited_kind'] = kind
        expected = _KINDS[kind](inputs)
    except Exception:
        unsafe += _unsafe(nodes)            # still tell what is already known
        if unsafe:
            findings.add('safe_text', unsafe[:MAX_LISTED], '')
        raise
    facts['recomputed_status'] = expected['status']
    facts['recomputed_migration_verdict'] = expected['migration_verdict']

    # The own sentences of this module are known to be safe; whatever came from outside is searched.
    foreign = {text for _, text in _strings(_walk(expected['inputs'], 'inputs', MAX_NODES))}
    trusted = {text for _, text in _strings(_walk(expected, 'result', MAX_NODES))} - foreign
    unsafe += _unsafe(nodes, trusted)
    findings.add('safe_text', unsafe[:MAX_LISTED], 'No text tells to weaken a protection.')

    texts = {'structure': [], 'figures': [], 'safety_verdict': list(_hidden_risks(expected, result))}
    if any(key not in expected for key in result):
        texts['structure'].append('result: has an unknown field.')
    for key, value in expected.items():
        if key in _FLAGS:
            continue
        name = ('structure' if key in _STRUCTURE_FIELDS else 'figures' if key in _FIGURE_FIELDS
                else 'safety_verdict')
        texts[name] += _differences(value, result[key], key) if key in result else [f'{key}: is missing.']
    found = {}
    for name, items in texts.items():
        found[name] = [('fail', text, _REDO) for text in items[:MAX_LISTED]]
        if len(items) > MAX_LISTED:
            found[name].append(('fail', f'{name}: {len(items) - MAX_LISTED} more differences.', _REDO))
    # A stated risk is an honest result, so it is passed on as a warning.
    found['safety_verdict'] += [('warn', f'Stated risk: {text}', None)
                                for text in (*expected['violations'], *expected['warnings'])]
    for name, message in (('structure', 'The result is complete and belongs to its inputs.'),
                          ('figures', 'The deltas agree with the inputs.'),
                          ('safety_verdict', 'The verdict and the steps agree with the inputs.')):
        findings.add(name, found[name], message)
    for advice in expected['recommendations']:
        findings.advise(advice)


def audit_profile_diff(payload):
    """Check a result of ``diff_audio_profiles`` or ``plan_safe_migration``.

    The payload is ``{'inputs': <the payload of that function>, 'result': <its result>}`` and nothing else. The whole
    result is worked out again from ``inputs``. A field that is missing, unknown or different fails, and so does a
    result that says anything was applied. Text in the inputs or the result that tells to boost, to raise the limiter,
    to remove a high-pass or to skip a check fails as well. That is a search for words, which is on the strict side:
    "do not raise the limiter" in a note is found too, and an unusual wording can be missed.

    ``ok`` says that the result is genuine, **not** that the migration is safe: an honest result that blocks the
    migration is ``ok`` with warnings. ``recomputed_status`` and ``recomputed_migration_verdict`` are those of the
    migration itself, or None if they could not be worked out.

    This never raises: what cannot be read is a violation, and the checks that could not be made are ``skipped``.
    """
    findings = _Findings()
    facts = {'audited_kind': None, 'recomputed_status': None, 'recomputed_migration_verdict': None}
    try:
        _audit(payload, findings, facts)
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        reason = (error.message if isinstance(error, ProfileDiffAdvisorError)
                  else f'the result could not be read completely ({type(error).__name__})')
        done = {check['name'] for check in findings.checks}
        if 'structure' in done:             # a check broke off halfway; start again with the reason alone
            findings, done = _Findings(), set()
        findings.add('structure', [('fail', reason, _REDO)], '')
        for name in AUDIT_CHECKS[1:]:
            if name not in done:
                findings.skip(name, 'The result could not be evaluated.')
    findings.checks.sort(key=lambda check: AUDIT_CHECKS.index(check['name']))
    return _report('audit', findings, **facts)
