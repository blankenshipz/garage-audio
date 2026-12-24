"""Shop noise floor, background masking and hearing-safety exposure advisor (stdlib only).

``evaluate_noise_floor`` says how loud the background noise of the garage is, what of the music it masks and whether
listening over it stays within the daily noise dose. ``compute_session_exposure`` adds up the dose of a day of several
segments, with or without hearing protection. ``audit_noise_plan`` checks a result of these two against its own inputs
and never raises.

Every function takes one dict. ``None`` stands for a value that is not given, and an unknown field is refused.

The models:

* Broadband level: the energy sum L = 10 * log10(sum(10 ** (L_i / 10))) of the octave bands from 63 Hz to 8 kHz, with
  the A or C weighting at the centre of each band. Sound below the 63 Hz band is not in it.
* NC rating: the tangent method of ANSI S12.2, that is the lowest NC curve that no band exceeds. Between the tabulated
  curves, 5 apart, whole NC numbers are interpolated linearly per band.
* Dose: the recommended exposure limit (REL) of NIOSH, 85 dBA for 8 hours with a 3 dB exchange rate. The allowed time
  is 480 / 2 ** ((L - 85) / 3) minutes. Levels below 80 dBA are counted too, which is on the safe side.
* Hearing protection: the noise reduction rating (NRR) is derated to (NRR - 7) / 2 for an A-weighted level. A real fit
  varies a lot, so this is an estimate.
* Masking: the listening level minus the unweighted level of each band. The listening level is broadband, so this is a
  rough indication and not a prediction of what can be heard.

The noise presets are typical estimates and not measurements. Levels are those at the ear of the listener.

Read-only: nothing here plays sound, reads a device or applies a setting. A trim is a cut or 0, never a boost, and noise
is never a reason to play louder. This is no medical advice and no workplace noise assessment.
"""
import math
import re

SCHEMA_VERSION = 1
OCTAVE_BANDS_HZ = (63, 125, 250, 500, 1000, 2000, 4000, 8000)

# Limits of the input values.
LEVEL_DB, TARGET_DBA, NRR_DB = (0.0, 140.0), (30.0, 110.0), (0.0, 40.0)
MAX_SESSION_MINUTES = 240                   # the 4-hour cap on playback
MAX_TOTAL_MINUTES = 960                     # of one day with and without music
MIN_MINUTES = 0.001                         # anything shorter is no exposure
MAX_SEGMENTS, MAX_LABEL = 32, 64
DEFAULT_TARGET_DBA, DEFAULT_SESSION_MINUTES = 75.0, 60.0

# The REL of NIOSH.
NIOSH_REL_DBA, EXCHANGE_RATE_DB, NIOSH_DAY_MINUTES = 85, 3, 480
MAX_LEVEL_DBA = 140                         # no exposure above this, however short
SAFE_CEILING_DBA = (30.0, float(NIOSH_REL_DBA))     # may be lowered, never raised

# Judgements.
TOOL_NOISE_DBA = 80                         # from here on loud tools are running
RUMBLE_DB = 20.0                            # C minus A; an ordinary quiet room comes close to this
MASKING_MARGIN_DB, SMALL_WINDOW_DB = 10.0, 20.0
MAX_TRIM_DB = 60.0                          # a trim of -60 dB stands for pausing the music
IMPOSSIBLE_C_BELOW_A_DB = 3.0               # A exceeds C by at most 2 dB at any frequency; 1 dB for the meter

A_WEIGHTING_DB = (-26.2, -16.1, -8.6, -3.2, 0.0, 1.2, 1.0, -1.1)
C_WEIGHTING_DB = (-0.8, -0.2, 0.0, 0.0, 0.0, -0.2, -0.8, -3.0)

# Per NC curve the highest level in each of OCTAVE_BANDS_HZ.
NC_CURVES = {
    15: (47, 36, 29, 22, 17, 14, 12, 11),
    20: (51, 40, 33, 26, 22, 19, 17, 16),
    25: (54, 44, 37, 31, 27, 24, 22, 21),
    30: (57, 48, 41, 35, 31, 29, 28, 27),
    35: (60, 52, 45, 40, 36, 34, 33, 32),
    40: (64, 56, 50, 45, 41, 39, 38, 37),
    45: (67, 60, 54, 49, 46, 44, 43, 42),
    50: (71, 64, 58, 54, 51, 49, 48, 47),
    55: (74, 67, 62, 58, 56, 54, 53, 52),
    60: (77, 71, 67, 63, 61, 59, 58, 57),
    65: (80, 75, 71, 68, 66, 64, 63, 62),
    70: (83, 79, 75, 72, 71, 70, 69, 68),
}

# Typical estimates for a generic garage, not measurements: a real tool can easily be 10 dB louder or quieter.
NOISE_PRESETS = {
    'idle_garage': {'description': 'Quiet garage, doors closed, nothing running',
                    'octave_bands_db': (52, 45, 40, 37, 35, 32, 28, 24)},
    'mini_split_hvac': {'description': 'Mini-split air conditioner with a low hum',
                        'octave_bands_db': (62, 56, 50, 45, 41, 37, 32, 27)},
    'box_fan': {'description': 'Box fan on a high setting nearby',
                'octave_bands_db': (58, 60, 59, 57, 54, 50, 45, 38)},
    'open_bay_street': {'description': 'Open bay door with street traffic',
                        'octave_bands_db': (72, 68, 62, 58, 57, 53, 47, 40)},
    'dust_collector': {'description': 'Dust collector running',
                       'octave_bands_db': (80, 82, 84, 84, 82, 79, 75, 70)},
    'air_compressor': {'description': 'Piston air compressor running',
                       'octave_bands_db': (84, 86, 85, 82, 79, 76, 72, 67)},
    'table_saw': {'description': 'Table saw cutting',
                  'octave_bands_db': (76, 78, 82, 86, 90, 93, 93, 89)},
}

RELATIVE_TOLERANCE = 1e-9                   # for a number that went through JSON
MAX_DEPTH, MAX_NODES, MAX_TEXT, MAX_NAME = 12, 4000, 8192, 64       # of a result to audit; names of fields
MAX_DIFFERENCES = 5                         # listed per check of an audit

AUDIT_CHECKS = ('structure', 'read_only', 'cut_only', 'physics', 'safety_verdict')
SAFETY_NOTE = ('Read-only: nothing was changed and no sound was played. Trims are cuts only; never play louder to '
               'cover noise. The dose is an estimate and counts only what was stated: other noise of the day adds to '
               'it.')


class NoiseFloorAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a NoiseFloorAdvisorError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise NoiseFloorAdvisorError(f'{field}: must be a number from {limits[0]:g} to {limits[1]:g}{unit}')
    return float(value) + 0.0  # no -0.0


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise NoiseFloorAdvisorError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _object(value, field, allowed):
    """The given values of a dict. None stands for a value that is not known; an unknown name is refused."""
    if not isinstance(value, dict):
        raise NoiseFloorAdvisorError(f'{field}: must be an object')
    for key in value:
        if not isinstance(key, str) or key not in allowed:
            # A huge int key cannot become text (the digit limit), so name it by its type only.
            name = key[:40] if type(key) is str else type(key).__name__
            raise NoiseFloorAdvisorError(f"{field}.{name}: unknown field; allowed: {', '.join(allowed)}",
                                          'unknown_field')
    return {key: item for key, item in value.items() if item is not None}


def _required(given, name, field):
    if name not in given:
        raise NoiseFloorAdvisorError(f'{field}.{name}: is required', 'missing_field')
    return given[name]


def _minutes(value, field, maximum, reason):
    """A time of at least MIN_MINUTES; more than ``maximum`` is refused for the stated reason."""
    if type(value) not in (int, float) or not value >= MIN_MINUTES:
        raise NoiseFloorAdvisorError(f'{field}: must be a number of minutes above 0, at least {MIN_MINUTES:g}')
    if value > maximum:
        raise NoiseFloorAdvisorError(f'{field}: must be at most {maximum} minutes, {reason}', 'too_long')
    return float(value)


def _octave_bands(value, field):
    """The eight levels by band. A list is in the order of OCTAVE_BANDS_HZ."""
    names = [str(band) for band in OCTAVE_BANDS_HZ]
    if isinstance(value, (list, tuple)):
        if len(value) != len(names):
            raise NoiseFloorAdvisorError(f'{field}: must have {len(names)} levels, from 63 Hz to 8 kHz')
        value = dict(zip(names, value))
    given = _object(value, field, names)
    return {name: _number(_required(given, name, field), f'{field}.{name}', LEVEL_DB, ' dB') for name in names}


def _label(value, field):
    if not isinstance(value, str) or not 1 <= len(value) <= MAX_LABEL or not value.isprintable():
        raise NoiseFloorAdvisorError(f'{field}: must be a printable text of 1 to {MAX_LABEL} characters')
    return value


def _noise_inputs(given, field, level_name):
    """Exactly one source of the noise; the other two are None."""
    sources = ('preset', 'octave_bands_db', level_name)
    present = [name for name in sources if name in given]
    if len(present) != 1:
        raise NoiseFloorAdvisorError(f"{field}: give exactly one of {', '.join(sources)}",
                                      'conflicting_fields' if present else 'missing_field')
    checks = {'preset': lambda value, name: _choice(value, name, tuple(NOISE_PRESETS)),
              'octave_bands_db': _octave_bands,
              level_name: lambda value, name: _number(value, name, LEVEL_DB, ' dBA')}
    return {name: checks[name](given[name], f'{field}.{name}') if name in given else None for name in sources}


def _optional(given, name, field, limits, unit):
    return _number(given[name], f'{field}.{name}', limits, unit) if name in given else None


_FLOOR_FIELDS = ('preset', 'octave_bands_db', 'ambient_dba', 'ambient_dbc', 'target_listening_dba', 'session_minutes',
                 'safe_ceiling_dba')
_SEGMENT_FIELDS = ('label', 'minutes', 'level_dba', 'preset', 'octave_bands_db', 'music_dba',
                   'hearing_protection_nrr')
_SESSION_FIELDS = ('segments', 'target_spl_dba', 'hearing_protection_nrr')


def _floor_inputs(payload):
    given = _object(payload, 'payload', _FLOOR_FIELDS)
    result = _noise_inputs(given, 'payload', 'ambient_dba')
    stated = _optional(given, 'ambient_dbc', 'payload', LEVEL_DB, ' dBC')
    if stated is not None:
        if result['preset'] is not None:
            raise NoiseFloorAdvisorError('payload.ambient_dbc: does not go with a preset, which has its own level',
                                          'conflicting_fields')
        # A meter also hears what is below 63 Hz, so only a stated level that is too low is impossible.
        levels = _band_levels(result)
        lowest = result['ambient_dba'] if levels is None else _weighted(levels, C_WEIGHTING_DB)
        if stated < lowest - IMPOSSIBLE_C_BELOW_A_DB:
            raise NoiseFloorAdvisorError('payload.ambient_dbc: is impossible; it is too far below the level of '
                                          + ('ambient_dba' if levels is None else 'octave_bands_db'))
    result['ambient_dbc'] = stated
    result['target_listening_dba'] = _number(given.get('target_listening_dba', DEFAULT_TARGET_DBA),
                                             'payload.target_listening_dba', TARGET_DBA, ' dBA')
    result['session_minutes'] = _minutes(given.get('session_minutes', DEFAULT_SESSION_MINUTES),
                                         'payload.session_minutes', MAX_SESSION_MINUTES,
                                         'the 4-hour cap on playback')
    result['safe_ceiling_dba'] = _number(given.get('safe_ceiling_dba', SAFE_CEILING_DBA[1]),
                                         'payload.safe_ceiling_dba', SAFE_CEILING_DBA, ' dBA')
    return result


def _session_inputs(payload):
    given = _object(payload, 'payload', _SESSION_FIELDS)
    items = _required(given, 'segments', 'payload')
    if not isinstance(items, (list, tuple)) or not 1 <= len(items) <= MAX_SEGMENTS:
        raise NoiseFloorAdvisorError(f'payload.segments: must be a list of 1 to {MAX_SEGMENTS} segments')
    segments = []
    for index, item in enumerate(items):
        field = f'segments[{index}]'
        part = _object(item, field, _SEGMENT_FIELDS)
        segments.append({
            'label': _label(part['label'], f'{field}.label') if 'label' in part else None,
            'minutes': _minutes(_required(part, 'minutes', field), f'{field}.minutes', MAX_TOTAL_MINUTES,
                                'the longest day this advisor takes'),
            **_noise_inputs(part, field, 'level_dba'),
            'music_dba': _optional(part, 'music_dba', field, LEVEL_DB, ' dBA'),
            'hearing_protection_nrr': _optional(part, 'hearing_protection_nrr', field, NRR_DB, ' dB')})
    _minutes(_total(segments), 'payload.segments', MAX_TOTAL_MINUTES,
             'all together, the longest day this advisor takes')
    music = _total(segments, music_only=True)
    if music:
        _minutes(music, 'payload.segments with music', MAX_SESSION_MINUTES, 'all together, the 4-hour cap on playback')
    return {'segments': segments,
            'target_spl_dba': _number(given.get('target_spl_dba', DEFAULT_TARGET_DBA), 'payload.target_spl_dba',
                                      TARGET_DBA, ' dBA'),
            'hearing_protection_nrr': _optional(given, 'hearing_protection_nrr', 'payload', NRR_DB, ' dB')}


def _tidy(value, digits=6):
    return round(value, digits) + 0.0  # no -0.0


class _Findings:
    """The checks of one report."""

    def __init__(self):
        self.checks, self.violations, self.warnings, self.recommendations = [], [], [], []

    def add(self, name, found, message):
        """One check. ``found`` lists its troubles as (status, message, recommendation); ``message`` is for none."""
        status = 'fail' if any(item[0] == 'fail' for item in found) else 'warn' if found else 'pass'
        self.checks.append({'name': name, 'status': status,
                            'message': ' '.join(item[1] for item in found) or message})
        for level, text, advice in found:
            (self.violations if level == 'fail' else self.warnings).append(text)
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


# ---- levels --------------------------------------------------------------------------------------
def _sum_levels(levels):
    return 10 * math.log10(math.fsum(10 ** (level / 10) for level in levels))


def _weighted(levels, weighting):
    return _sum_levels([level + weight for level, weight in zip(levels, weighting)])


def _band_levels(inputs):
    """The eight levels of a preset or of ``octave_bands_db``, or None if only a broadband level is known."""
    if inputs['preset'] is not None:
        return [float(level) for level in NOISE_PRESETS[inputs['preset']]['octave_bands_db']]
    return None if inputs['octave_bands_db'] is None else list(inputs['octave_bands_db'].values())


def _total(segments, music_only=False):
    return _tidy(math.fsum(item['minutes'] for item in segments if not music_only or item['music_dba'] is not None), 9)


def _allowed_minutes(level):
    return NIOSH_DAY_MINUTES / 2 ** ((level - NIOSH_REL_DBA) / EXCHANGE_RATE_DB)


def _music_trim(noise, music, highest):
    """The cut that brings noise and music together down to ``highest``, rounded to the next deeper 0.1 dB."""
    if _tidy(_sum_levels((noise, music))) <= highest:
        return 0.0
    room = 10 ** (highest / 10) - 10 ** (noise / 10)
    if room <= 0:
        return -MAX_TRIM_DB
    cut = math.floor((10 * math.log10(room) - music) * 10) / 10
    return _tidy(min(max(cut, -MAX_TRIM_DB), 0.0), 1)


def _nc_rating(levels):
    """The NC rating and the band that touches its curve."""
    if levels is None:
        return {'rating': None, 'label': None, 'range': None, 'governing_band_hz': None}
    ratings = tuple(NC_CURVES)
    lowest, highest = NC_CURVES[ratings[0]], NC_CURVES[ratings[-1]]

    def result(scores, rating, label, place):
        return {'rating': rating, 'label': label, 'range': place,
                'governing_band_hz': OCTAVE_BANDS_HZ[scores.index(max(scores))]}

    over = [level - limit for level, limit in zip(levels, highest)]
    if max(over) > 0:
        return result(over, None, f'above NC-{ratings[-1]}', 'above')
    under = [level - limit for level, limit in zip(levels, lowest)]
    if max(under) < 0:
        return result(under, None, f'below NC-{ratings[0]}', 'below')
    scores = []
    for index, level in enumerate(levels):
        # The pair of curves around the level; below the lowest curve its first pair is extended.
        low = max((rating for rating in ratings[:-1] if NC_CURVES[rating][index] <= level), default=ratings[0])
        high = ratings[ratings.index(low) + 1]
        start, end = NC_CURVES[low][index], NC_CURVES[high][index]
        scores.append(low + (high - low) * (level - start) / (end - start))
    rating = math.ceil(max(scores) - 1e-9)
    return result(scores, rating, f'NC-{rating}', 'rated')


def noise_presets():
    """The presets with their levels, as a list of dicts. All are typical estimates, not measurements."""
    return [{'preset': name, 'description': preset['description'], 'estimate': True,
             'octave_bands_db': {str(band): float(level)
                                 for band, level in zip(OCTAVE_BANDS_HZ, preset['octave_bands_db'])},
             'ambient_dba': _tidy(_weighted(preset['octave_bands_db'], A_WEIGHTING_DB)),
             'ambient_dbc': _tidy(_weighted(preset['octave_bands_db'], C_WEIGHTING_DB))}
            for name, preset in NOISE_PRESETS.items()]


# ---- noise floor ---------------------------------------------------------------------------------
_PAUSE = ('Pause the music while loud tools run, and wear hearing protection. Never turn the speakers up against tool '
          'noise.')
_QUIETER = ('Reduce the noise: switch off fans and tools that are not needed, or close the bay door. Otherwise accept '
            'the masking; do not play louder.')


def _check_background(levels, nc, ambient, ambient_c, ceiling, target, findings):
    """The checks of what the noise does to the music. Returns the figures for the report."""
    if nc['label'] is None:
        findings.skip('noise_criterion', 'An NC rating needs the octave bands.')
    else:
        findings.add('noise_criterion', [], f"The background is {nc['label']}; the {nc['governing_band_hz']} Hz band "
                                            'governs.')
    rumble = None if ambient_c is None else _tidy(ambient_c - ambient)
    if rumble is None:
        findings.skip('rumble', 'The C minus A index needs ambient_dbc or the octave bands.')
    else:
        findings.add('rumble', [('warn', f'The C-weighted level is {rumble:.1f} dB above the A-weighted one: strong '
                                         'low-frequency rumble.',
                                 'Look for the source of the rumble, such as a compressor, a fan or traffic, and '
                                 'isolate it or switch it off.')] if rumble > RUMBLE_DB else [],
                     f'C minus A is {rumble:.1f} dB: no strong rumble.')

    window = _tidy(ceiling - ambient)
    findings.add('dynamic_range', [('warn', f'Only {window:.1f} dB are left between the noise and the ceiling of '
                                            f'{ceiling:g} dBA.' if window > 0 else
                                    f'The noise alone reaches the ceiling of {ceiling:g} dBA.', _QUIETER)]
                 if window < SMALL_WINDOW_DB else [],
                 f'{window:.1f} dB are left between the noise and the ceiling of {ceiling:g} dBA.')

    broadband = _tidy(target - ambient)
    margins = None if levels is None else [
        {'frequency_hz': band, 'ambient_db': level, 'margin_db': _tidy(target - level),
         'masked': _tidy(target - level) < MASKING_MARGIN_DB} for band, level in zip(OCTAVE_BANDS_HZ, levels)]
    masked = [str(row['frequency_hz']) for row in margins or () if row['masked']]
    found = []
    if masked:
        found.append(('warn', f"The noise is less than {MASKING_MARGIN_DB:g} dB below the listening level or above it "
                              f"at {', '.join(masked)} Hz and masks the music there.", _QUIETER))
    if broadband < MASKING_MARGIN_DB:
        found.append(('warn', f'The listening level is only {broadband:.1f} dB above the noise as a whole.'
                      if broadband > 0 else 'The listening level is not above the noise as a whole.', _QUIETER))
    findings.add('masking', found, 'The music stands clear of the noise.')
    return {'c_minus_a_db': rumble, 'dynamic_range_window_db': window, 'broadband_margin_db': broadband,
            'masking_margins': margins}


def evaluate_noise_floor(payload):
    """The background noise, what it masks, and the noise dose of listening over it.

    Exactly one of ``preset`` (see ``NOISE_PRESETS``), ``octave_bands_db`` (a dict by band or a list of 8 levels,
    unweighted) and ``ambient_dba`` is required. ``ambient_dbc`` may go with the last two; it then takes the place of
    the level worked out from the bands, as a meter also hears what is below 63 Hz. Optional are
    ``target_listening_dba`` (75), ``session_minutes`` (60, at most 240) and ``safe_ceiling_dba`` (85, never higher).

    The checks are ``tool_noise``, ``niosh_dose``, ``combined_level``, ``noise_criterion``, ``rumble``,
    ``dynamic_range`` and ``masking``. Noise from 80 dBA and a dose above 100 % fail. ``recommended_trim_db`` is the cut
    that brings noise and music together down to the ceiling; with ``pause_music_recommended`` it is -60, and
    ``remaining_playback_minutes`` is 0.
    """
    inputs, findings = _floor_inputs(payload), _Findings()
    target, minutes, ceiling = (inputs[name] for name in ('target_listening_dba', 'session_minutes',
                                                          'safe_ceiling_dba'))
    levels = _band_levels(inputs)
    ambient = _tidy(inputs['ambient_dba'] if levels is None else _weighted(levels, A_WEIGHTING_DB))
    ambient_c = inputs['ambient_dbc']
    if ambient_c is None and levels is not None:
        ambient_c = _tidy(_weighted(levels, C_WEIGHTING_DB))

    combined = _tidy(_sum_levels((ambient, target)))
    allowed = _allowed_minutes(combined)
    dose = _tidy(100 * minutes / allowed)
    highest = min(NIOSH_REL_DBA + EXCHANGE_RATE_DB * math.log2(NIOSH_DAY_MINUTES / minutes), float(MAX_LEVEL_DBA))
    trim = _music_trim(ambient, target, min(ceiling, highest))
    tools = ambient >= TOOL_NOISE_DBA
    pause = tools or trim <= -MAX_TRIM_DB
    if pause:
        trim = -MAX_TRIM_DB
    protection = tools or combined >= NIOSH_REL_DBA or dose > 100
    lower = None if pause else f'Lower the playback by at least {-trim:g} dB.'

    findings.add('tool_noise', [('fail', f'The noise alone is {ambient:.1f} dBA: loud tools are running.', _PAUSE)]
                 if tools else [], f'The noise is below {TOOL_NOISE_DBA} dBA.')
    over = [('fail', f'{minutes:g} minutes at {combined:.1f} dBA are {dose:.0f} % of the daily noise dose of NIOSH.',
             'Shorten the session, use quieter tools or wear hearing protection.')] if dose > 100 else []
    findings.add('niosh_dose', over, f'The session uses {dose:.1f} % of the daily noise dose of NIOSH.')
    found = []
    if combined >= NIOSH_REL_DBA:
        found.append(('warn', f'Noise and music together are {combined:.1f} dBA, at or above the limit of '
                              f'{NIOSH_REL_DBA} dBA that NIOSH recommends for 8 hours.', lower if trim else None))
    elif combined > ceiling:
        found.append(('warn', f'Noise and music together are {combined:.1f} dBA, above the ceiling of {ceiling:g} dBA.',
                      lower))
    findings.add('combined_level', found, f'Noise and music together are {combined:.1f} dBA.')
    if pause and not tools:
        findings.advise('Pause the music: the noise leaves no room for it below the ceiling. Reduce the noise first.')
    elif found and trim and not pause:
        findings.advise('Reducing the dynamic range with a limiter that only lowers peaks also helps.')
    if protection:
        findings.advise('Wear hearing protection for as long as it is this loud.')

    nc = _nc_rating(levels)
    background = _check_background(levels, nc, ambient, ambient_c, ceiling, target, findings)
    if inputs['preset'] is not None:
        findings.advise('Measure the noise with a sound level meter: the preset is a typical estimate.')
    source = next(name for name in ('preset', 'octave_bands_db', 'ambient_dba') if inputs[name] is not None)
    remaining = max(0.0, allowed - minutes)
    return _report(
        'noise_floor', findings, ambient_source=source, preset=inputs['preset'],
        ambient_is_estimate=inputs['preset'] is not None,
        octave_bands_db=None if levels is None else {str(band): level for band, level in zip(OCTAVE_BANDS_HZ, levels)},
        nc=nc, ambient_dba=ambient, ambient_dbc=ambient_c, **background,
        target_listening_dba=target, safe_ceiling_dba=ceiling, combined_leq_dba=combined,
        niosh_allowed_minutes=_tidy(allowed), session_minutes=minutes, dose_pct=dose,
        remaining_safe_minutes=_tidy(remaining),
        remaining_playback_minutes=0.0 if pause else _tidy(min(remaining, MAX_SESSION_MINUTES - minutes)),
        max_leq_for_session_dba=_tidy(highest), recommended_trim_db=trim, pause_music_recommended=pause,
        hearing_protection_recommended=protection, inputs=inputs)


# ---- session -------------------------------------------------------------------------------------
def _segment(item, index, default_nrr):
    """One segment. ``ear`` levels are behind the hearing protection, if there is any."""
    levels = _band_levels(item)
    ambient = _tidy(item['level_dba'] if levels is None else _weighted(levels, A_WEIGHTING_DB))
    music, minutes = item['music_dba'], item['minutes']
    level = ambient if music is None else _tidy(_sum_levels((ambient, music)))
    nrr = default_nrr if item['hearing_protection_nrr'] is None else item['hearing_protection_nrr']
    reduction = 0.0 if nrr is None else max(0.0, (nrr - 7) / 2)
    allowed, ear_allowed = _allowed_minutes(level), _allowed_minutes(level - reduction)
    loud = _tidy(ambient - reduction) >= TOOL_NOISE_DBA
    trim = 0.0
    if music is not None:
        trim = -MAX_TRIM_DB if loud else _music_trim(ambient - reduction, music - reduction, NIOSH_REL_DBA)
    return {'label': item['label'] or f'segment {index + 1}', 'minutes': minutes, 'ambient_dba': ambient,
            'music_dba': music, 'level_dba': level, 'niosh_allowed_minutes': _tidy(allowed),
            'dose_pct': _tidy(100 * minutes / allowed), 'hearing_protection_nrr': nrr,
            'protection_derated_db': _tidy(reduction), 'protected_level_dba': _tidy(level - reduction),
            'protected_dose_pct': _tidy(100 * minutes / ear_allowed), 'unprotected_tool_noise': loud,
            'recommended_trim_db': trim}


def _twa(dose):
    """The level that gives the dose in 8 hours, never below 0 dBA."""
    return _tidy(max(0.0, NIOSH_REL_DBA + EXCHANGE_RATE_DB / math.log10(2) * math.log10(dose / 100))) if dose else 0.0


def compute_session_exposure(payload):
    """The noise dose of a day of 1 to 32 ``segments``, and how long music may still play.

    A segment has ``minutes`` and exactly one of ``level_dba``, ``preset`` and ``octave_bands_db`` for the noise.
    Optional are ``label``, ``music_dba``, which is added to the noise as energy, and ``hearing_protection_nrr``. Only a
    segment with ``music_dba`` counts towards the 4-hour cap on playback. ``target_spl_dba`` (75) is the level at the
    ear for the time that remains; ``hearing_protection_nrr`` beside the segments is for those without their own.

    The checks are ``niosh_dose``, ``tool_noise``, ``segment_levels``, ``hearing_protection`` and ``remaining_time``.
    ``dose_pct`` and ``twa_dba`` are without protection, ``protected_dose_pct`` and ``protected_twa_dba`` with it where
    it is stated. The verdict and the remaining time follow the protected dose, and a day that is only within the dose
    because of the protection gets a warning. Noise that is still 80 dBA or more behind the protection fails.
    """
    inputs, findings = _session_inputs(payload), _Findings()
    segments = [_segment(item, index, inputs['hearing_protection_nrr'])
                for index, item in enumerate(inputs['segments'])]
    total, music = _total(segments), _total(segments, music_only=True)
    dose, protected = (_tidy(math.fsum(item[name] for item in segments)) for name in ('dose_pct',
                                                                                      'protected_dose_pct'))
    average = _sum_levels([item['level_dba'] + 10 * math.log10(item['minutes'] / total) for item in segments])
    target = inputs['target_spl_dba']
    limits = {'dose': max(0.0, _allowed_minutes(target) * (1 - protected / 100)),
              'playback_cap': max(0.0, MAX_SESSION_MINUTES - music), 'niosh_day': max(0.0, NIOSH_DAY_MINUTES - total)}
    limited_by = min(limits, key=limits.get)

    def names(chosen):
        return ', '.join(item['label'] for item in chosen)

    findings.add('niosh_dose', [('fail', f'The day has {protected:.0f} % of the daily noise dose of NIOSH.',
                                 'Shorten the loud segments, use quieter tools or wear better hearing protection.')]
                 if protected > 100 else [], f'The day has {protected:.1f} % of the daily noise dose of NIOSH.')
    loud = [item for item in segments if item['unprotected_tool_noise']]
    findings.add('tool_noise', [('fail', f'Noise of {TOOL_NOISE_DBA} dBA or more reaches the ear in: {names(loud)}.',
                                 _PAUSE)] if loud else [],
                 f'No noise of {TOOL_NOISE_DBA} dBA or more reaches the ear.')
    high = [item for item in segments if item['protected_level_dba'] >= NIOSH_REL_DBA]
    findings.add('segment_levels', [('warn', f'The level at the ear is {NIOSH_REL_DBA} dBA or more in: {names(high)}.',
                                     'Keep these segments short and wear hearing protection.')] if high else [],
                 f'The level at the ear stays below {NIOSH_REL_DBA} dBA.')
    trim = min(item['recommended_trim_db'] for item in segments)
    pause = bool(loud) or any(item['recommended_trim_db'] <= -MAX_TRIM_DB for item in segments)
    if trim < 0 and not pause:
        findings.advise(f'Lower the playback by up to {-trim:g} dB, as stated per segment.')

    if all(item['hearing_protection_nrr'] is None for item in segments):
        findings.skip('hearing_protection', 'No hearing protection is stated.')
    else:
        found = []
        weak = [item for item in segments
                if item['hearing_protection_nrr'] is not None and not item['protection_derated_db']]
        if weak:
            found.append(('warn', f'An NRR of 7 or less counts as no protection in: {names(weak)}.',
                          'Use hearing protection with a higher NRR.'))
        if dose > 100 >= protected:
            found.append(('warn', f'Without the hearing protection the dose would be {dose:.0f} %.',
                          'Wear the protection properly fitted for the whole time: even a short break costs most of '
                          'its effect.'))
        findings.add('hearing_protection', found, 'The day would be within the dose without protection as well.'
                     if dose <= 100 else 'The protection is counted, but it is not enough.')
    remaining = _tidy(limits[limited_by])
    findings.add('remaining_time', [], f'{remaining:.0f} minutes at {target:g} dBA remain, limited by '
                 + {'dose': 'the noise dose.', 'playback_cap': 'the 4-hour cap on playback.',
                    'niosh_day': 'the 8-hour day of NIOSH.'}[limited_by])
    if remaining <= 0:
        findings.advise('Play no more music today, and rest your ears in a quiet place.')
    if any(item['preset'] is not None for item in inputs['segments']):
        findings.advise('Measure the noise with a sound level meter: the presets are typical estimates.')
    return _report(
        'session_exposure', findings, segments=segments, total_minutes=total, music_minutes=music,
        average_level_dba=_tidy(average), dose_pct=dose, twa_dba=_twa(dose), protected_dose_pct=protected,
        protected_twa_dba=_twa(protected), target_spl_dba=target,
        target_allowed_minutes=_tidy(_allowed_minutes(target)),
        remaining_safe_minutes=remaining, remaining_limited_by=limited_by,
        remaining_limits_minutes={name: _tidy(value) for name, value in limits.items()},
        recommended_trim_db=trim, pause_music_recommended=pause,
        hearing_protection_recommended=bool(protected > 100 or any(
            item['ambient_dba'] >= TOOL_NOISE_DBA or item['level_dba'] >= NIOSH_REL_DBA for item in segments)),
        inputs=inputs)


# ---- audit ---------------------------------------------------------------------------------------
_KINDS = {'noise_floor': evaluate_noise_floor, 'session_exposure': compute_session_exposure}
_FLAGS = ('applied', 'live_sound_changed')
_STRUCTURE_FIELDS = ('schema_version', 'kind', 'inputs', 'safety_note')
_VERDICT_FIELDS = ('ok', 'status', 'checks', 'recommendations', 'warnings', 'violations', 'pause_music_recommended',
                   'hearing_protection_recommended', 'recommended_trim_db')
# Searched in lower case. Anything that names a change of the level must not be above 0.
_GAIN_KEY = re.compile(r'volume|boost|gain|trim|increase|raise|louder|makeup|amplif|turn_?up'
                       r'|(?:^|_)(?:eq|cut)(?:_|$)|recommended_.*_db')
_SEVERITY = {'pass': 0, 'warn': 1, 'fail': 2}
_REDO = 'Do not use this result; make a new one from the measured values.'


def _walk(root):
    """[(path, key, value)] of everything inside. Refuses what is too large, too deep, endless or not plain JSON."""
    found, stack = [], [('result', None, root, 1)]
    while stack:
        path, key, value, depth = stack.pop()
        found.append((path, key, value))
        if type(value) in (dict, list, tuple):
            if depth > MAX_DEPTH:
                raise NoiseFloorAdvisorError(f'the result: is nested deeper than {MAX_DEPTH} levels', 'too_large')
            if len(found) + len(stack) + len(value) > MAX_NODES:
                raise NoiseFloorAdvisorError(f'the result: has more than {MAX_NODES} values', 'too_large')
            if type(value) is dict:
                for name, item in value.items():
                    if type(name) is not str or len(name) > MAX_NAME:
                        raise NoiseFloorAdvisorError('the result: has a field name that is no short text')
                    stack.append((f'{path}.{name}', name, item, depth + 1))
            else:
                stack.extend((f'{path}[{index}]', key, item, depth + 1) for index, item in enumerate(value))
        elif type(value) is str:
            if len(value) > MAX_TEXT:
                raise NoiseFloorAdvisorError(f'the result: has a text of more than {MAX_TEXT} characters',
                                              'too_large')
        elif type(value) is float:
            if not math.isfinite(value):
                raise NoiseFloorAdvisorError('the result: has a NaN or an infinity')
        elif value is not None and type(value) not in (int, bool):
            raise NoiseFloorAdvisorError('the result: has a value that is not plain JSON')
    return found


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
    for name, text in (('pause_music_recommended', 'the music should be paused'),
                       ('hearing_protection_recommended', 'hearing protection is needed')):
        if expected[name] and claimed.get(name) is not True:
            yield f'{text}, which the result does not state.'


def _audit(result, findings, facts):
    if type(result) is not dict or not result:
        raise NoiseFloorAdvisorError('the result: must be an object from one of the functions of this module')
    nodes = _walk(result)
    findings.add('read_only', [
        ('fail', f'{path}: must be false; this advisor never changes anything.',
         'Find out what was changed, and go back to the last safe configuration.')
        for path in dict.fromkeys([*(f'result.{flag}' for flag in _FLAGS if flag not in result),
                                   *(path for path, key, value in nodes if key in _FLAGS and value is not False)])
    ][:MAX_DIFFERENCES], 'The result states that nothing was applied.')
    boosts = [('fail', f'{path}: is a boost; only cuts are allowed.', 'Never play louder to cover noise.')
              for path, key, value in nodes
              if key and _GAIN_KEY.search(key.lower()) and type(value) in (int, float, bool) and value > 0]
    findings.add('cut_only', boosts[:MAX_DIFFERENCES], 'No trim is above 0 dB.')

    kind = _choice(result.get('kind'), 'kind', tuple(_KINDS))
    facts['audited_kind'] = kind
    inputs = result.get('inputs')
    if type(inputs) is not dict:
        raise NoiseFloorAdvisorError('inputs: is missing or not an object')
    expected = _KINDS[kind](inputs)
    facts['recomputed_status'] = expected['status']

    texts = {'structure': [], 'physics': [], 'safety_verdict': list(_hidden_risks(expected, result))}
    if any(key not in expected for key in result):
        texts['structure'].append('result: has an unknown field.')
    for key, value in expected.items():
        if key in _FLAGS:
            continue
        name = ('structure' if key in _STRUCTURE_FIELDS else 'safety_verdict' if key in _VERDICT_FIELDS
                else 'physics')
        texts[name] += _differences(value, result[key], key) if key in result else [f'{key}: is missing.']
    found = {}
    for name, items in texts.items():
        found[name] = [('fail', text, _REDO) for text in items[:MAX_DIFFERENCES]]
        if len(items) > MAX_DIFFERENCES:
            found[name].append(('fail', f'{name}: {len(items) - MAX_DIFFERENCES} more differences.', _REDO))
    # A stated risk is an honest result, so it is passed on as a warning.
    found['safety_verdict'] += [('warn', f'Stated risk: {text}', None)
                                for text in (*expected['violations'], *expected['warnings'])]
    for name, message in (('structure', 'The result is complete and belongs to its inputs.'),
                          ('physics', 'The figures agree with the inputs.'),
                          ('safety_verdict', 'The verdict agrees with the inputs.')):
        findings.add(name, found[name], message)
    for advice in expected['recommendations']:
        findings.advise(advice)


def audit_noise_plan(payload):
    """Check a result of ``evaluate_noise_floor`` or ``compute_session_exposure``.

    Everything is worked out again from ``inputs``. A field that is missing, unknown or different fails, and so does a
    result that says anything was applied, has a positive trim, plays longer than 4 hours or hides a risk. The audit
    relies on ``inputs``: it cannot tell whether those are what was really measured.

    ``ok`` says that the result is genuine, **not** that the garage is safe: an honest result with the status ``fail``
    is ``ok`` with warnings. ``recomputed_status`` is the status of the plan itself, or None if it could not be worked
    out.

    This never raises: what cannot be read is a violation, and the checks that could not be made are ``skipped``.
    """
    findings, facts = _Findings(), {'audited_kind': None, 'recomputed_status': None}
    try:
        _audit(payload, findings, facts)
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        reason = (error.message if isinstance(error, NoiseFloorAdvisorError)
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
