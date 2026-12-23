"""Pure conversion of saved profiles and room-correction proposals into worker configurations.

The one place that does this, for the dashboard (``profile.to_worker_spec``) and the ops MCP
server (``ops_mcp/room.py``): the same input on the same base gives the same configuration.
Standard library only, no I/O; arguments are never modified. The limits are the worker's own
(``audio_config``); nothing here defines or relaxes one.

Every converter returns the same JSON-ready dict::

    {'ok': bool, 'spec': validated configuration or None, 'base': configuration changed,
     'diff': {key: {'before', 'after'}}, 'incompatibilities': [...], 'notes': [text]}

A value the worker cannot express is never clamped or dropped: ``ok`` is False, ``spec`` is None
and each problem is one entry ``{'code', 'channel', 'field', 'filter_index', 'value', 'limit',
'reason'}``. ``notes`` name input that has no effect on the result.

Speakers may be named by role (``main_left``, ``sub_2``, ``high_left``; see ``audio_config.LAYOUTS``),
by alias, or by the channel that drives them: ``left``, ``right``, ``sub``. In a layout where a channel
drives several speakers (both subs of 2.2, both ways of a bi-amp side) a channel value moves
them together: trim and delay differences already set between them are kept.
"""
import copy
import math

from . import audio_config

# Incompatibility codes.
LIMIT, MALFORMED = 'limit', 'malformed'
MISSING, NOT_ROUTED, UNSUPPORTED = 'missing_speaker', 'not_routed', 'unsupported'
SUB_OUTPUTS = [3, 4, 5]  # the 2.1 route audio_config.default_configuration knows
NEUTRAL = {'trim_db': 0.0, 'delay_ms': 0.0}
ALIGNMENT_FIELDS = {'trim_db': 'dB', 'delay_ms': 'ms'}
PROFILE_CHANNELS = ('left', 'right', 'sub')
PROFILE_FIELDS = {'name', 'channels', 'sub_trim', 'peq_bypass', 'crossover_hz'}
PROFILE_CHANNEL_FIELDS = {'gain', 'mute', 'delay_ms', 'invert', 'peq'}


def incompatibility(code, channel, field, value, limit, reason, filter_index=None):
    if type(value) is float and not math.isfinite(value): value = str(value)  # keep the result valid JSON
    return {'code': code, 'channel': channel, 'field': field, 'filter_index': filter_index,
            'value': copy.deepcopy(value), 'limit': limit, 'reason': reason}


def _number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:  # an integer beyond the float range
        return False


def _tidy(value):
    """Remove binary float noise (-0.30000000000000004, -0.0); far below any audible step."""
    return round(value, 6) or 0.0


def _check_range(problems, channel, field, value, limits, unit='', filter_index=None):
    where = f'{channel} filter {filter_index}' if filter_index is not None else channel or 'configuration'
    if not _number(value):
        problems.append(incompatibility(MALFORMED, channel, field, value, list(limits),
                                        f'{where}: {field} must be a finite number', filter_index))
    elif not limits[0] <= value <= limits[1]:
        problems.append(incompatibility(LIMIT, channel, field, value, list(limits),
                                        f'{where}: {field} {value:g}{unit and " " + unit} is outside the worker limit '
                                        f'{limits[0]:g}..{limits[1]:g}{unit and " " + unit}', filter_index))


# ---- the configuration, read per speaker ---------------------------------------------------
def diff_specs(before, after):
    """{key: {'before', 'after'}} for every top-level key that differs: the worker's own diff form."""
    before, after = before or {}, after or {}
    return copy.deepcopy({key: {'before': before.get(key), 'after': after.get(key)}
                          for key in sorted(set(before) | set(after)) if before.get(key) != after.get(key)})


def _layout(spec):
    return audio_config.LAYOUT_ALIASES.get(spec['layout'], spec['layout'])


def _label(spec, role):
    """The name the configuration itself uses for a role."""
    return role if 'outputs' in spec else audio_config.LEGACY_ROLES[role]


def speakers(spec, name):
    """The canonical roles that ``name`` (role, alias or channel) drives in this configuration; [] if none."""
    layout = _layout(spec)
    roles = audio_config.LAYOUTS[layout]
    if name in roles: return [name]
    if name in audio_config.ROLE_ALIASES[layout]: return [audio_config.ROLE_ALIASES[layout][name]]
    if name == 'sub': return [role for role in roles if role.startswith('sub_')]
    if name in ('left', 'right'): return [role for role in roles if role.endswith('_' + name)]
    return []


def alignment_of(spec):
    """{role: {'trim_db', 'delay_ms'[, 'invert']}} in effect for every speaker, either spec form."""
    out = {}
    for role in audio_config.output_roles(spec):
        if 'outputs' in spec:
            found = spec.get('alignment', {}).get(role, {})
        elif role == 'sub_1':
            found = spec.get('sub_alignment', {})
        else:
            found = spec.get('mains_alignment', {}).get(audio_config.LEGACY_ROLES[role],
                                                        {'delay_ms': spec.get('mains_delay_ms', 0.0)})
        out[role] = {**NEUTRAL, **({'invert': False} if role.startswith('sub_') else {}), **found}
    return out


def channel_delays(spec):
    """Alignment delay (ms) common to the speakers of each channel; 0 for a channel that is not routed.

    The counterpart of a channel value in ``alignment_to_worker_spec``: subtracting it from a
    measured arrival leaves the differences between the speakers of the channel in place.
    """
    state = alignment_of(spec)
    return {name: float(min((state[role]['delay_ms'] for role in speakers(spec, name)), default=0.0))
            for name in PROFILE_CHANNELS}


def _write_alignment(spec, state):
    """Store ``state``. Speakers whose effective alignment is unchanged keep their keys as they were."""
    current = alignment_of(spec)
    changed = [role for role in state if state[role] != current[role]]
    if 'outputs' in spec:
        for role in changed: spec.setdefault('alignment', {})[role] = state[role]
        return
    if 'sub_1' in changed: spec['sub_alignment'] = state['sub_1']
    if {'main_left', 'main_right'} & set(changed):
        spec.pop('mains_delay_ms', None)  # the worker accepts one form or the other
        spec['mains_alignment'] = {'left': state['main_left'], 'right': state['main_right']}


def _write_correction(spec, role, filters):
    label = _label(spec, role)
    if filters == spec.get('correction', {}).get(label, []): return
    if 'correction' not in spec:
        spec['correction'] = {} if 'outputs' in spec else {'left': [], 'right': [], 'sub': []}
    spec['correction'][label] = copy.deepcopy(filters)


# ---- shared steps ----------------------------------------------------------------------------
def check_filters(channel, filters):
    """(filters as the worker takes them, incompatibilities) for a role, alias or channel name.

    A filter without ``type`` is a Peaking filter; ``type`` is in the result only if it was given.
    """
    problems, out, shelves = [], [], set()
    max_filters, sub = audio_config.EQ_LIMITS['max_filters'], str(channel).startswith('sub')
    kinds = [kind for kind in audio_config.FILTER_TYPES if not (sub and kind == 'Highshelf')]
    if not isinstance(filters, list):
        return [], [incompatibility(MALFORMED, channel, 'filters', filters, None, f'{channel}: filters must be a list')]
    if len(filters) > max_filters:
        problems.append(incompatibility(LIMIT, channel, 'filters', len(filters), max_filters,
            f'{channel}: {len(filters)} filters; the worker accepts at most {max_filters} per speaker'))
    for index, item in enumerate(filters):
        if not isinstance(item, dict) or set(item) - {'type'} != {'freq', 'q', 'gain'}:
            problems.append(incompatibility(MALFORMED, channel, 'filter', item, ['freq', 'q', 'gain'],
                                            f'{channel} filter {index}: exactly freq, q and gain are required '
                                            '(type is optional)', index))
            continue
        kind = item.get('type', 'Peaking')
        if kind not in kinds:
            known = kind in audio_config.FILTER_TYPES
            problems.append(incompatibility(UNSUPPORTED if known else MALFORMED, channel, 'type', kind, kinds,
                f'{channel} filter {index}: ' + (f'a sub does not take a {kind}' if known else
                                                 f'unknown filter type; use {", ".join(kinds)}'), index))
            continue
        if kind in shelves:
            problems.append(incompatibility(LIMIT, channel, 'type', kind, 1,
                f'{channel} filter {index}: a second {kind}; the worker accepts at most one per speaker', index))
        if kind != 'Peaking': shelves.add(kind)
        limits = audio_config._filter_limits(kind, sub)
        _check_range(problems, channel, 'freq', item['freq'], limits['freq'], 'Hz', index)
        _check_range(problems, channel, 'q', item['q'], limits['q'], '', index)
        if _number(item['gain']) and item['gain'] > limits['gain'][1]:
            problems.append(incompatibility(LIMIT, channel, 'gain', item['gain'], list(limits['gain']),
                f"{channel} filter {index}: gain {item['gain']:+g} dB is a boost; the worker correction is cut-only "
                f"({limits['gain'][0]}..0 dB)", index))
        else:
            _check_range(problems, channel, 'gain', item['gain'], limits['gain'], 'dB', index)
        out.append({key: item[key] for key in ('type', 'freq', 'q', 'gain') if key in item})
    return out, problems


def _base(base_spec, protection, problems):
    """A validated copy of the base configuration, or None with the reason in ``problems``."""
    crossover = base_spec.get('crossover') if isinstance(base_spec, dict) else None
    if isinstance(base_spec, dict) and base_spec.get('layout') == 'bi-amp':
        floor = (protection or {}).get('tweeter_highpass_hz', audio_config.TWEETER_HIGHPASS_MIN_HZ)
        corner = crossover.get('tweeter_highpass_hz') if isinstance(crossover, dict) else None
        _check_range(problems, 'tweeter', 'crossover.tweeter_highpass_hz', corner,
                     (floor, audio_config.TWEETER_HIGHPASS_MAX_HZ), 'Hz')
        if problems: return None
    try:
        return audio_config.validate_spec(base_spec, audio_config.MAX_CHANNELS)
    except (ValueError, TypeError) as error:
        problems.append(incompatibility(MALFORMED, None, 'base_spec', None, None,
                                        f'the base configuration is not valid: {error}'))
        return None


def _routed(spec, name, field, value, problems):
    roles = speakers(spec, name)
    if not roles:
        problems.append(incompatibility(NOT_ROUTED, name, field, value, list(audio_config.output_roles(spec)),
                                        f'the configuration ({_layout(spec)}) routes no {name} speaker'))
    return roles


def _align(spec, values, problems, notes):
    """Fold ``{'trim_db': {name: dB}, 'delay_ms': {name: ms}}`` into ``spec``. An empty field keeps what is set."""
    before = alignment_of(spec)
    state = copy.deepcopy(before)
    for field, named in values.items():
        if not named: continue
        found, unusable = {}, set()
        for name, value in named.items():
            if not _number(value):
                unusable.update(speakers(spec, name))
                problems.append(incompatibility(MALFORMED, name, field, value, None,
                                                f'{name}: {field} must be a finite number'))
                continue
            roles = _routed(spec, name, field, value, problems)
            for role in roles:
                if role in found:
                    problems.append(incompatibility(MALFORMED, name, field, value, None,
                                                    f'{_label(spec, role)} is given two {field} values'))
                    continue
                # Keep the differences between the speakers that one channel drives.
                pick = max if field == 'trim_db' else min
                found[role] = value + before[role][field] - pick(before[other][field] for other in roles)
        mains = [role for role in ('main_left', 'main_right') if role in before]
        given = [role for role in mains if role in found]
        if len(mains) == 2 and len(given) == 1 and not unusable:
            found.update({role: found[given[0]] for role in mains})
            notes.append(f'only the {_label(spec, given[0])} main has a {field} value; it is used for both mains')
        for role in before:
            if role not in found and role not in unusable:
                problems.append(incompatibility(MISSING, _label(spec, role), field, None, None,
                    f'{_label(spec, role)} has no {field} value; an alignment must cover every routed speaker'))
        if not found: continue
        # Values are relative to each other: what one speaker cannot do is done by all the others.
        excess = max(0.0, *found.values()) if field == 'trim_db' else min(0.0, *found.values())
        if excess:
            who = ', '.join(_label(spec, role) for role in found if found[role] == excess)
            notes.append(f'{who} would need {excess:+g} {ALIGNMENT_FIELDS[field]}; the other speakers are '
                         + ('cut' if field == 'trim_db' else 'delayed') + ' by that much instead')
        for role, value in found.items():
            state[role][field] = _tidy(value - excess)
            _check_range(problems, _label(spec, role), field, state[role][field],
                         audio_config.ALIGNMENT_LIMITS[field], ALIGNMENT_FIELDS[field])
    _write_alignment(spec, state)


def _correct(spec, name, filters, problems):
    checked, found = check_filters(name, filters)
    problems.extend(found)
    for role in _routed(spec, name, 'filters', len(checked), problems):
        _write_correction(spec, role, checked)


def _result(base, spec, problems, notes):
    if not problems:
        try:
            spec = audio_config.validate_spec(spec, audio_config.MAX_CHANNELS)
        except ValueError as error:  # the checks above should have named it; never pass it on regardless
            problems.append(incompatibility(MALFORMED, None, 'configuration', None, None, str(error)))
    ok = not problems
    return {'ok': ok, 'spec': spec if ok else None, 'base': base, 'diff': diff_specs(base, spec) if ok else {},
            'incompatibilities': problems, 'notes': notes}


# ---- converters --------------------------------------------------------------------------------
def peq_to_worker_spec(channel, filters, base_spec, protection=None):
    """``base_spec`` with the correction of ``channel`` replaced; every other speaker keeps its own."""
    problems, notes = [], []
    base = _base(base_spec, protection, problems)
    if base is None: return _result(None, None, problems, notes)
    spec = copy.deepcopy(base)
    _correct(spec, channel, filters, problems)
    return _result(base, spec, problems, notes)


def alignment_to_worker_spec(delay_ms, gain_db, base_spec, protection=None):
    """``base_spec`` with the delays and/or level trims ``{name: value}`` set per speaker.

    An empty or None argument leaves that part as it is. Polarity is never changed. Only a value the
    worker cannot express moves the others: a speaker that needs +x dB leaves the others cut by x dB.
    """
    problems, notes = [], []
    base = _base(base_spec, protection, problems)
    if base is None: return _result(None, None, problems, notes)
    spec = copy.deepcopy(base)
    _align(spec, {'delay_ms': delay_ms, 'trim_db': gain_db}, problems, notes)
    return _result(base, spec, problems, notes)


def _check_profile(profile):
    """Shape of a saved profile. Ranges are the worker's business and are checked during conversion."""
    def fields(channel, value, expected, optional=()):
        if not isinstance(value, dict):
            return [incompatibility(MALFORMED, channel, 'profile', None, None, 'the profile is not an object')]
        return [incompatibility(MALFORMED, channel, str(key), value.get(key), None,
                                f"{'unknown' if key in value else 'missing'} profile field {key}")
                for key in sorted(set(value) ^ set(expected), key=str) if key in value or key not in optional]

    # Version-one files have no crossover_hz: 80 Hz, as in profile.validate.
    problems = fields(None, profile, PROFILE_FIELDS, optional=('crossover_hz',))
    if problems: return problems
    problems = fields(None, profile['channels'], PROFILE_CHANNELS)
    if problems: return problems
    for name in PROFILE_CHANNELS: problems += fields(name, profile['channels'][name], PROFILE_CHANNEL_FIELDS)
    if problems: return problems
    for channel, field, value in [(None, 'peq_bypass', profile['peq_bypass']),
                                  *((name, field, profile['channels'][name][field])
                                    for name in PROFILE_CHANNELS for field in ('mute', 'invert'))]:
        if type(value) is not bool:
            problems.append(incompatibility(MALFORMED, channel, field, value, None, f'{field} must be true or false'))
    for channel, field, value in [('sub', 'sub_trim', profile['sub_trim']),
                                  *((name, 'gain', profile['channels'][name]['gain']) for name in PROFILE_CHANNELS)]:
        if not _number(value):
            problems.append(incompatibility(MALFORMED, channel, field, value, None, f'{field} must be a finite number'))
        elif value > 0:  # checked before anything is summed or shifted: a profile level is absolute
            problems.append(incompatibility(LIMIT, channel, field, value, [None, 0],
                                            f'{channel}: {field} {value:+g} dB is a boost; levels are cut-only'))
    for name in PROFILE_CHANNELS:
        delay = profile['channels'][name]['delay_ms']
        if _number(delay) and delay < 0:
            _check_range(problems, name, 'delay_ms', delay, audio_config.ALIGNMENT_LIMITS['delay_ms'], 'ms')
    return problems


def profile_to_worker_spec(profile, base_spec=None, protection=None):
    """A saved dashboard profile (``garage_audio/profile.py`` schema) as a worker configuration.

    ``base_spec`` supplies outputs, layout and headroom. Without one, a muted sub selects the default
    stereo configuration and any other profile the default 2.1 one.
    """
    problems, notes = _check_profile(profile), []
    if problems: return _result(None, None, problems, notes)
    channels = profile['channels']
    with_sub = not channels['sub']['mute']
    if base_spec is None:
        base_spec = audio_config.default_configuration(SUB_OUTPUTS if with_sub else [])
    base = _base(base_spec, protection, problems)
    if base is None: return _result(None, None, problems, notes)
    spec = copy.deepcopy(base)
    routed_sub = bool(speakers(base, 'sub'))
    names = PROFILE_CHANNELS if with_sub or routed_sub else ('left', 'right')
    for name in ('left', 'right'):
        for field in ('mute', 'invert'):
            if channels[name][field]:
                problems.append(incompatibility(UNSUPPORTED, name, field, True, False,
                                                f'{name}: the worker cannot {field} a main speaker'))
    if not with_sub:
        if routed_sub:
            problems.append(incompatibility(UNSUPPORTED, 'sub', 'mute', True, False,
                'the profile mutes the sub but the configuration routes one, and the worker cannot mute an output'))
        elif channels['sub'] != {'gain': 0, 'mute': True, 'delay_ms': 0, 'invert': False, 'peq': []}:
            notes.append('the sub is muted in the profile and not routed: its level, delay, polarity and filters '
                         'are not converted')
    trims = {name: channels[name]['gain'] for name in names}
    if 'sub' in trims: trims['sub'] = _tidy(trims['sub'] + profile['sub_trim'])
    _align(spec, {'delay_ms': {name: channels[name]['delay_ms'] for name in names}, 'trim_db': trims}, problems, notes)
    if routed_sub:
        state = alignment_of(spec)
        for role in speakers(base, 'sub'): state[role]['invert'] = channels['sub']['invert']
        _write_alignment(spec, state)
    for name in names:
        filters = channels[name]['peq']
        if profile['peq_bypass'] and filters:
            notes.append(f'peq_bypass is on: the {name} filters of the profile are not converted')
            filters = []
        if speakers(base, name): _correct(spec, name, filters, problems)  # an unrouted sub is reported above
    _profile_crossover(spec, profile.get('crossover_hz', 80.0), problems, notes)
    return _result(base, spec, problems, notes)


def _profile_crossover(spec, corner, problems, notes):
    limits = audio_config.SPEC['properties']['crossover_hz']
    _check_range(problems, None, 'crossover_hz', corner, (limits['minimum'], limits['maximum']), 'Hz')
    layout = _layout(spec)
    if layout == 'bi-amp':
        notes.append("the profile's crossover_hz does not apply to a bi-amp layout: its tweeter crossover is kept")
    elif layout == '2.0':
        notes.append("without a sub the worker plays the mains full range: the profile's mains high-pass at "
                     'crossover_hz is not applied (only the policy high-pass, if one is set)')
    else:
        default = spec.get('crossover_hz', audio_config.DEFAULT['crossover_hz'])
        crossover = spec.get('crossover', {})
        if any(crossover.get(key, default) != corner for key in audio_config.CROSSOVER_LIMITS):
            spec.pop('crossover', None)  # a profile has one corner for both sides
            spec['crossover_hz'] = corner
