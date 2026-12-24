"""Match one amplifier channel to its speakers and its speaker cable (stdlib only).

``calculate_speaker_load`` gives the impedance of speakers wired together, ``match_amplifier_power`` the power that
reaches them and how loud they get, and ``calculate_cable_loss`` what the cable takes away. ``evaluate_amp_matching``
does all three for one system, and ``audit_amp_matching_plan`` checks a proposed system and never raises.

Everything is calculated for one amplifier channel with one cable run that carries the whole load. The amplifier is
never credited with more current than at its lowest rated load, but the speakers have to survive its full voltage there.
A load whose minimum impedance is below the amplifier's minimum always fails. Whether a cable gets hot is not checked:
that needs its ampacity and the local rules.

Read-only: nothing here plays sound, reads a device or applies a setting.
"""
import math

SCHEMA_VERSION = 1

# Limits of the input values.
IMPEDANCE_OHM, AMP_MIN_IMPEDANCE_OHM = (0.1, 1000.0), (0.5, 8.0)
POWER_W, SENSITIVITY_DB = (0.01, 20_000.0), (50.0, 130.0)
DAMPING_FACTOR, OUTPUT_IMPEDANCE_OHM = (0.1, 100_000.0), (1e-5, 100.0)
DISTANCE_M, TARGET_SPL_DB = (0.1, 1000.0), (30.0, 140.0)
CREST_FACTOR_DB, ROOM_GAIN_DB = (0.0, 30.0), (0.0, 12.0)
AWG, MAX_LENGTH_M = (10, 22), 1000.0
TARGET_LOSS_DB, RESISTANCE_PCT = (0.01, 3.0), (0.1, 40.0)
MAX_SPEAKER_ENTRIES, MAX_SPEAKERS, MAX_NAME = 32, 64, 64

WIRING_MODES = ('series', 'parallel', 'series_parallel')
LENGTH_UNITS = {'m': 1.0, 'ft': 0.3048}
MAX_LENGTH = MAX_LENGTH_M / min(LENGTH_UNITS.values())      # in the smallest unit
# Ohm metres at 20 degrees C. CCA is copper-clad aluminium with 15 % copper by volume.
CONDUCTOR_RESISTIVITY = {'copper': 1.724e-8, 'cca': 2.76e-8}
CONDUCTOR_MATERIALS = tuple(CONDUCTOR_RESISTIVITY)

# What is assumed when a data sheet does not say it.
MIN_IMPEDANCE_RATIO = 0.8                   # the lowest dip that IEC 60268-5 allows below the nominal impedance
MAX_IMPEDANCE_RATIO = 4.0                   # the resonance peak
PEAK_POWER_RATIO = 2.0                      # peak rating over continuous RMS rating
DEFAULT_DAMPING_FACTOR, DEFAULT_DAMPING_REFERENCE_OHM = 100.0, 8.0
DEFAULT_DISTANCE_M, DEFAULT_CREST_FACTOR_DB = 2.5, 12.0
DEFAULT_SPEAKERS_PER_STRING = 2
DEFAULT_TARGET_LOSS_DB, DEFAULT_TARGET_RESISTANCE_PCT = 0.5, 5.0

# Judgements. A value exactly on a limit is still on the better side.
OVERPOWER_RATIO = (1.5, 4.0)                # (warn, fail): available power over the continuous rating of a speaker
UNDERPOWER_RATIO = 0.5                      # only without a target level, which says more
SHORT_CIRCUIT_RATIO = 0.5                   # of the amplifier's minimum impedance
MAX_RATED_POWER_STEP = 2.1                  # 4 ohm over 8 ohm power; a perfect voltage source has 2
CABLE_FAIL_LOSS_DB = 3.0
MIN_DAMPING_FACTOR, MAX_TILT_DB = 10.0, 0.5
TOLERANCE = 1e-9

CHECKS = ('structure', 'load_impedance', 'amplifier_power', 'headroom', 'cable')
SAFETY_RULE = 'Read-only: nothing was played or applied. Switch the amplifier off before changing any wiring.'


class AmpMatchingError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of an AmpMatchingError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise AmpMatchingError(f'{field}: must be a number from {limits[0]:g} to {limits[1]:g}{unit}')
    return float(value) + 0.0  # no -0.0


def _whole(value, field, limits):
    if type(value) is not int or not limits[0] <= value <= limits[1]:
        raise AmpMatchingError(f'{field}: must be a whole number from {limits[0]} to {limits[1]}')
    return value


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise AmpMatchingError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _name(value, field):
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_NAME or not value.isprintable():
        raise AmpMatchingError(f'{field}: must be printable text of at most {MAX_NAME} characters')
    return value.strip()


def _object(value, field, allowed):
    """The given values of a dict. None stands for a value that is not known; an unknown name is refused."""
    if not isinstance(value, dict):
        raise AmpMatchingError(f'{field}: must be a dict')
    if any(not isinstance(key, str) or key not in allowed for key in value):
        raise AmpMatchingError(f"{field}: has an unknown field; allowed: {', '.join(allowed)}")
    return {key: item for key, item in value.items() if item is not None}


def _numbers(given, field, limits):
    """The numbers among the given values: {name: value} for every name in ``limits`` that is present."""
    return {name: _number(given[name], f'{field}.{name}', *limit) for name, limit in limits.items() if name in given}


def _tidy(value, digits=6):
    return round(value, digits) + 0.0  # no -0.0


def _db(power_ratio):
    return 10 * math.log10(power_ratio)


class _Findings:
    """The checks of one report. A skipped check does not change the verdict."""

    def __init__(self):
        self.checks, self.violations, self.warnings, self.recommendations = [], [], [], []

    def add(self, name, found, message):
        """One check. ``found`` lists its troubles as (status, message, recommendation); ``message`` is for none."""
        status = 'fail' if any(item[0] == 'fail' for item in found) else 'warn' if found else 'pass'
        self.checks.append({'name': name, 'status': status,
                            'message': ' '.join(item[1] for item in found) or message})
        for level, text, advice in found:
            (self.violations if level == 'fail' else self.warnings).append(text)
            if advice not in self.recommendations:
                self.recommendations.append(advice)

    def skip(self, name, message):
        self.checks.append({'name': name, 'status': 'skipped', 'message': message})

    def verdict(self):
        verdict = 'fail' if self.violations else 'warn' if self.warnings else 'pass'
        return {'ok': verdict != 'fail', 'verdict': verdict}

    def lists(self):
        return {'checks': self.checks, 'violations': self.violations, 'warnings': self.warnings,
                'recommendations': self.recommendations}


# ---- speakers and wiring -------------------------------------------------------------------------
_OHM, _WATT = (IMPEDANCE_OHM, ' ohm'), (POWER_W, ' W')
_SPEAKER_NUMBERS = {
    'nominal_impedance_ohm': _OHM, 'min_impedance_ohm': _OHM, 'max_impedance_ohm': _OHM,
    'rms_power_w': _WATT, 'peak_power_w': _WATT,
    'sensitivity_db_1w1m': (SENSITIVITY_DB, ' dB'), 'sensitivity_db_2v83_1m': (SENSITIVITY_DB, ' dB')}
SPEAKER_FIELDS = ('name', 'count', *_SPEAKER_NUMBERS)


def _speaker(value, field, rated):
    """One entry of the speaker list with its assumptions filled in. ``rated``: its power and level are needed too."""
    given = _object(value, field, SPEAKER_FIELDS)
    numbers = _numbers(given, field, _SPEAKER_NUMBERS)
    nominal = numbers.get('nominal_impedance_ohm')
    if nominal is None:
        raise AmpMatchingError(f'{field}.nominal_impedance_ohm: is missing')
    low = numbers.get('min_impedance_ohm', nominal * MIN_IMPEDANCE_RATIO)
    if low > nominal:       # it would hide an overload
        raise AmpMatchingError(f'{field}.min_impedance_ohm: must not be above the nominal impedance')
    high = numbers.get('max_impedance_ohm', nominal * MAX_IMPEDANCE_RATIO)
    if high < nominal:
        raise AmpMatchingError(f'{field}.max_impedance_ohm: must not be below the nominal impedance')
    speaker = {'name': _name(given['name'], f'{field}.name') if 'name' in given else None,
               'count': _whole(given.get('count', 1), f'{field}.count', (1, MAX_SPEAKERS)),
               'nominal_impedance_ohm': nominal, 'min_impedance_ohm': low, 'max_impedance_ohm': high,
               'min_impedance_assumed': 'min_impedance_ohm' not in numbers}
    if not rated:
        return speaker
    rms = numbers.get('rms_power_w')
    if rms is None:
        raise AmpMatchingError(f'{field}.rms_power_w: is missing')
    peak = numbers.get('peak_power_w', rms * PEAK_POWER_RATIO)
    if peak < rms:
        raise AmpMatchingError(f'{field}.peak_power_w: must not be below rms_power_w')
    watt, volt = numbers.get('sensitivity_db_1w1m'), numbers.get('sensitivity_db_2v83_1m')
    if (watt is None) == (volt is None):
        raise AmpMatchingError(f'{field}: needs either sensitivity_db_1w1m or sensitivity_db_2v83_1m')
    if watt is None:
        watt = volt - _db(8 / nominal)      # 2.83 V is 1 W into 8 ohm, and more into less
    return {**speaker, 'rms_power_w': rms, 'peak_power_w': peak, 'peak_power_assumed': 'peak_power_w' not in numbers,
            'sensitivity_db_1w1m': watt}


def _speakers(value, rated):
    if not isinstance(value, (list, tuple)) or not 1 <= len(value) <= MAX_SPEAKER_ENTRIES:
        raise AmpMatchingError(f'speakers: must be a list of 1 to {MAX_SPEAKER_ENTRIES} speakers')
    speakers = [_speaker(item, f'speakers[{index}]', rated) for index, item in enumerate(value)]
    if sum(speaker['count'] for speaker in speakers) > MAX_SPEAKERS:
        raise AmpMatchingError(f'speakers: must be at most {MAX_SPEAKERS} with every count added up')
    return speakers


def _strings(total, wiring, per_string):
    """Speakers in series in each string; the strings are in parallel."""
    _choice(wiring, 'wiring', WIRING_MODES)
    if wiring != 'series_parallel':
        if per_string is not None:
            raise AmpMatchingError('speakers_per_string: is only for the wiring series_parallel')
        return total if wiring == 'series' else 1
    size = _whole(DEFAULT_SPEAKERS_PER_STRING if per_string is None else per_string, 'speakers_per_string',
                  (2, MAX_SPEAKERS // 2))
    if total % size or total // size < 2:
        raise AmpMatchingError(f'speakers_per_string: {total} speakers cannot be split into two or more strings of '
                               f'{size}')
    return size


def _combined(values, size):
    """The impedance of the values in strings of ``size``."""
    return 1 / math.fsum(1 / math.fsum(values[start:start + size]) for start in range(0, len(values), size))


def _shares(values, size):
    """The part of the total power that each speaker gets."""
    whole, shares = _combined(values, size), []
    for start in range(0, len(values), size):
        string = values[start:start + size]
        ohm = math.fsum(string)
        shares += [value / ohm * whole / ohm for value in string]
    return shares


def _units(speakers, key):
    """One value for every single speaker, in wiring order."""
    return [speaker[key] for speaker in speakers for _ in range(speaker['count'])]


def _too_low(minimum, amp_minimum):
    return minimum < amp_minimum * (1 - TOLERANCE)


def _wiring_text(wiring, size):
    return f'series_parallel with {size} speakers in each string' if wiring == 'series_parallel' else wiring


def _other_wiring(minima, amp_minimum):
    """The wiring with the lowest impedance that the amplifier can still drive, or None."""
    total, options = len(minima), []
    for size in range(1, total + 1):
        if total % size == 0 and not _too_low(_combined(minima, size), amp_minimum):
            wiring = 'parallel' if size == 1 else 'series' if size == total else 'series_parallel'
            options.append((_combined(minima, size), wiring, size))
    return min(options, default=None)


def _load(speakers, wiring, size, amp_minimum, findings):
    nominal, low, high = (_units(speakers, f'{kind}_impedance_ohm') for kind in ('nominal', 'min', 'max'))
    low = [min(pair) for pair in zip(low, nominal)]     # never judged by more than the nominal impedance
    effective, minimum = _combined(nominal, size), _combined(low, size)
    severity, found = None, []
    if amp_minimum is not None:
        severity = 'none'
        if _too_low(minimum, amp_minimum):
            severity = 'short_circuit' if minimum < amp_minimum * SHORT_CIRCUIT_RATIO else 'overload'
            danger = ('This is close to a short circuit for the amplifier.' if severity == 'short_circuit'
                      else 'The amplifier can overheat or shut down.')
            other = _other_wiring(low, amp_minimum)
            advice = (f'Wire the speakers {_wiring_text(*other[1:])}: that has a minimum of {other[0]:.2f} ohm.'
                      if other else 'Use speakers with a higher impedance or an amplifier rated for a lower one.')
            found.append(('fail', f'The load drops to {minimum:.2f} ohm, below the {amp_minimum:g} ohm minimum of the '
                                  f'amplifier. {danger}', advice))
    if size > 1 and len({(speaker['nominal_impedance_ohm'], speaker['min_impedance_ohm'])
                         for speaker in speakers}) > 1:
        found.append(('warn', 'Speakers with different impedances are in series, so each changes the frequency '
                              'response of the others.', 'Put only identical speakers in series.'))
    if amp_minimum is None and not found:
        findings.skip('load_impedance', 'The minimum impedance of the amplifier is not known.')
    else:
        findings.add('load_impedance', found, f'The load stays at or above {minimum:.2f} ohm.')
    return {
        'wiring': wiring, 'speaker_count': len(nominal), 'speakers_per_string': size,
        'parallel_strings': len(nominal) // size, 'nominal_impedance_ohm': _tidy(effective),
        'min_impedance_ohm': _tidy(minimum), 'max_impedance_ohm': _tidy(_combined(high, size)),
        'min_impedance_assumed': any(speaker['min_impedance_assumed'] for speaker in speakers),
        'amp_min_impedance_ohm': amp_minimum, 'amp_overload': None if severity is None else severity != 'none',
        'overload_severity': severity}


def _report(findings, **parts):
    return {'schema_version': SCHEMA_VERSION, 'applied': False, **findings.verdict(), **parts, **findings.lists()}


def calculate_speaker_load(speakers, wiring='parallel', speakers_per_string=None, amp_min_impedance_ohm=None):
    """The nominal and the minimum impedance of speakers wired together, compared with the amplifier's minimum.

    A speaker is ``{'nominal_impedance_ohm', 'min_impedance_ohm', 'max_impedance_ohm', 'count', 'name'}``; only the
    first is needed. Without a minimum, 0.8 times the nominal impedance is assumed. ``series_parallel`` puts
    ``speakers_per_string`` speakers (default 2) in series, in the order of the list, and those strings in parallel.
    All the minima are taken to be at the same frequency, which is the worst case.
    """
    speakers, findings = _speakers(speakers, False), _Findings()
    size = _strings(len(_units(speakers, 'count')), wiring, speakers_per_string)
    if amp_min_impedance_ohm is not None:
        amp_min_impedance_ohm = _number(amp_min_impedance_ohm, 'amp_min_impedance_ohm', AMP_MIN_IMPEDANCE_OHM, ' ohm')
    load = _load(speakers, wiring, size, amp_min_impedance_ohm, findings)
    return _report(findings, load=load)


# ---- amplifier power and level -------------------------------------------------------------------
_AMPLIFIER_NUMBERS = {
    'rated_power_8ohm_w': _WATT, 'rated_power_4ohm_w': _WATT,
    'min_rated_impedance_ohm': (AMP_MIN_IMPEDANCE_OHM, ' ohm'), 'damping_factor': (DAMPING_FACTOR,),
    'damping_reference_ohm': _OHM, 'output_impedance_ohm': (OUTPUT_IMPEDANCE_OHM, ' ohm')}
AMPLIFIER_FIELDS = ('name', *_AMPLIFIER_NUMBERS)


def _amplifier(value):
    given = _object(value, 'amplifier', AMPLIFIER_FIELDS)
    numbers = _numbers(given, 'amplifier', _AMPLIFIER_NUMBERS)
    minimum = numbers.get('min_rated_impedance_ohm')
    if minimum is None:
        raise AmpMatchingError('amplifier.min_rated_impedance_ohm: is missing')
    ratings = {ohm: numbers[name] for ohm, name in ((4.0, 'rated_power_4ohm_w'), (8.0, 'rated_power_8ohm_w'))
               if name in numbers}
    if not ratings:
        raise AmpMatchingError('amplifier: needs rated_power_8ohm_w, rated_power_4ohm_w or both')
    if min(ratings) < minimum:
        raise AmpMatchingError(f'amplifier: has a power rating at {min(ratings):g} ohm, below its own '
                               'min_rated_impedance_ohm')
    if len(ratings) == 2 and ratings[4.0] > ratings[8.0] * MAX_RATED_POWER_STEP:
        raise AmpMatchingError(f'amplifier.rated_power_4ohm_w: must be at most {MAX_RATED_POWER_STEP:g} times '
                               'rated_power_8ohm_w')
    output, source = _output_impedance(
        *(numbers.get(name) for name in ('damping_factor', 'damping_reference_ohm', 'output_impedance_ohm')))
    return {'name': _name(given['name'], 'amplifier.name') if 'name' in given else None, 'ratings': ratings,
            'min_rated_impedance_ohm': minimum, 'output_impedance_ohm': output, 'output_impedance_source': source}


def _output_impedance(damping_factor, reference, output):
    """(output impedance of the amplifier in ohm, where that came from), from checked values."""
    if output is not None:
        if damping_factor is not None or reference is not None:
            raise AmpMatchingError('Give either the output impedance of the amplifier or its damping factor')
        return output, 'output_impedance'
    if reference is not None and damping_factor is None:
        raise AmpMatchingError('The reference impedance of a damping factor needs the damping factor too')
    reference = DEFAULT_DAMPING_REFERENCE_OHM if reference is None else reference
    if damping_factor is None:
        return reference / DEFAULT_DAMPING_FACTOR, 'assumed'
    return reference / damping_factor, 'damping_factor'


def _amp_power(ratings, ohm):
    """(watts into a load, what limits them). Between two ratings the power follows a straight line on log scales;
    above them the voltage stays the same, and below them the current does."""
    lowest, highest = min(ratings), max(ratings)
    if ohm > highest:
        return ratings[highest] * highest / ohm, 'voltage'
    if ohm < lowest:
        return ratings[lowest] * ohm / lowest, 'current'
    if lowest == highest:
        return ratings[lowest], 'rated'
    part = math.log(highest / ohm) / math.log(highest / lowest)
    return ratings[highest] * (ratings[lowest] / ratings[highest]) ** part, 'rated'


def _most_power(ratings, ohm):
    """The most watts into a load, for the heat in the speakers. Below the lowest rating ``_amp_power`` is the least that
    is certain, but an amplifier that holds its voltage there gives more, not less."""
    lowest = min(ratings)
    return ratings[lowest] * lowest / ohm if ohm < lowest else _amp_power(ratings, ohm)[0]


def _power(amplifier, speakers, size, cable_ohm, room, findings):
    """The power of every speaker and the level at the listener: the ``power`` and ``spl`` parts of a report."""
    impedances, rms, peaks, sensitivities = (_units(speakers, key) for key in (
        'nominal_impedance_ohm', 'rms_power_w', 'peak_power_w', 'sensitivity_db_1w1m'))
    load, shares = _combined(impedances, size), _shares(impedances, size)
    amp_power, limit = _amp_power(amplifier['ratings'], load + cable_ohm)
    lowest = min(amplifier['ratings'])
    available = amp_power * load / (load + cable_ohm)
    most = _most_power(amplifier['ratings'], load + cable_ohm) * load / (load + cable_ohm)
    # All speakers follow the same volume control, so the first one at its rating limits the whole system.
    rms_total = min(rating / share for rating, share in zip(rms, shares))
    peak_total = min(rating / share for rating, share in zip(peaks, shares))
    continuous, peak = min(available, rms_total), min(available, peak_total)

    entries, start, found = [], 0, []
    for index, speaker in enumerate(speakers):
        share = max(shares[start:start + speaker['count']])
        start += speaker['count']
        sure, power = available * share, most * share
        ratio = power / speaker['rms_power_w']
        entries.append({'name': speaker['name'], 'count': speaker['count'], 'available_power_w': _tidy(sure),
                        'rms_power_w': _tidy(speaker['rms_power_w']), 'peak_power_w': _tidy(speaker['peak_power_w']),
                        'peak_power_assumed': speaker['peak_power_assumed'],
                        'power_ratio': _tidy(sure / speaker['rms_power_w']),
                        'sensitivity_db_1w1m': _tidy(speaker['sensitivity_db_1w1m'])})
        label = f'speakers[{index}]'
        over_peak = power > speaker['peak_power_w'] * (1 + TOLERANCE)
        if ratio > OVERPOWER_RATIO[0] * (1 + TOLERANCE) or over_peak:
            found.append((
                'fail' if ratio > OVERPOWER_RATIO[1] * (1 + TOLERANCE) else 'warn',
                f"{label}: can get {power:.1f} W, {ratio:.1f} times its continuous rating of "
                f"{speaker['rms_power_w']:g} W" + (' and above its peak rating' if over_peak else '')
                + ': the voice coil can overheat.',
                f'Limit the output to {rms_total:.1f} W for all speakers together, or use a smaller amplifier or '
                'speakers with a higher rating.'))
    overpowered = bool(found)
    underpowered = max(entry['power_ratio'] for entry in entries) < UNDERPOWER_RATIO
    if underpowered and room['target_spl_db'] is None:
        found.append(('warn', f'The amplifier delivers less than {UNDERPOWER_RATIO:g} times the continuous rating of '
                              'every speaker, so it may clip before they are loud.',
                      'State a target level to see whether the power is enough, or use a stronger amplifier.'))
    if limit == 'current' and amplifier['min_rated_impedance_ohm'] < lowest:
        found.append(('warn', f'There is no power rating below {lowest:g} ohm, so only the current of that rating is '
                              'counted for the level, but its full voltage for the heat in the speakers.',
                      'Add the power rating of the amplifier for the lower impedance if it has one.'))
    findings.add('amplifier_power', found, 'The power suits the rating of every speaker.')

    offset = room['room_gain_db'] - 20 * math.log10(room['distance_m'])
    one_watt = _db(math.fsum(share * 10 ** (level / 10) for share, level in zip(shares, sensitivities)))

    def spl(watts, at_listener=True):
        return one_watt + _db(watts) + (offset if at_listener else 0.0)

    needs, clipping = _headroom(room, one_watt + offset, available, rms_total, peak_total, findings)
    power = {
        'amp_load_ohm': _tidy(load + cable_ohm), 'amp_power_w': _tidy(amp_power), 'limited_by': limit,
        'max_current_a': _tidy(math.sqrt(amplifier['ratings'][lowest] / lowest)),
        'speaker_power_w': _tidy(available), 'cable_power_w': _tidy(amp_power - available),
        'safe_continuous_power_w': _tidy(continuous), 'safe_peak_power_w': _tidy(peak), 'speakers': entries,
        'overpowered': overpowered, 'underpowered': underpowered or clipping, **needs}
    crest, top = room['crest_factor_db'], spl(peak)
    level = {
        **room, 'continuous_spl_1m_db': _tidy(spl(continuous, False)), 'peak_spl_1m_db': _tidy(spl(peak, False)),
        'distance_attenuation_db': _tidy(20 * math.log10(room['distance_m'])),
        'continuous_spl_db': _tidy(spl(continuous)), 'peak_spl_db': _tidy(top),
        'max_average_spl_db': _tidy(min(spl(continuous), top - crest)),
        'headroom_db': None if room['target_spl_db'] is None else _tidy(top - crest - room['target_spl_db'])}
    return power, level


def _headroom(room, one_watt_db, available, rms_total, peak_total, findings):
    """({the power that the target needs}, whether the amplifier clips there)."""
    target = room['target_spl_db']
    if target is None:
        findings.skip('headroom', 'No target level was given.')
        return {'required_average_power_w': None, 'required_peak_power_w': None}, False
    average = 10 ** ((target - one_watt_db) / 10)
    peak = average * 10 ** (room['crest_factor_db'] / 10)
    found, slack = [], 1 + TOLERANCE
    goal = f"{target:g} dB SPL with peaks {room['crest_factor_db']:g} dB higher"
    clipping = peak > available * slack
    if average > rms_total * slack:
        found.append(('fail', f'An average of {target:g} dB SPL needs {average:.1f} W, but the speakers together take '
                              f'only {rms_total:.1f} W continuously.',
                      'Lower the target level, sit closer, or use more or more sensitive speakers.'))
    elif peak > peak_total * slack:
        found.append(('warn', f'{goal} needs {peak:.1f} W, above the peak rating of the speakers ({peak_total:.1f} W '
                              'together).', 'Lower the target level, sit closer, or use more or more sensitive '
                                            'speakers.'))
    if clipping:
        worst = average > available * slack
        found.append(('fail' if worst else 'warn',
                      f'{goal} needs {peak:.1f} W, but only {available:.1f} W reach the speakers: the amplifier clips'
                      + (' all the time.' if worst else ' on peaks.'),
                      'Lower the target level, sit closer, or use a stronger amplifier or more sensitive speakers.'))
    findings.add('headroom', found, f'There is enough power for {goal}.')
    return {'required_average_power_w': _tidy(average), 'required_peak_power_w': _tidy(peak)}, clipping


def _room(distance_m, target_spl_db, crest_factor_db, room_gain_db):
    return {'distance_m': _number(distance_m, 'distance_m', DISTANCE_M, ' m'),
            'target_spl_db': None if target_spl_db is None else _number(
                target_spl_db, 'target_spl_db', TARGET_SPL_DB, ' dB'),
            'crest_factor_db': _number(crest_factor_db, 'crest_factor_db', CREST_FACTOR_DB, ' dB'),
            'room_gain_db': _number(room_gain_db, 'room_gain_db', ROOM_GAIN_DB, ' dB')}


def match_amplifier_power(amplifier, speakers, wiring='parallel', speakers_per_string=None,
                          distance_m=DEFAULT_DISTANCE_M, target_spl_db=None, crest_factor_db=DEFAULT_CREST_FACTOR_DB,
                          room_gain_db=0.0):
    """The power that each speaker can get and the level at the listener, without a cable.

    The amplifier needs ``min_rated_impedance_ohm`` and ``rated_power_8ohm_w``, ``rated_power_4ohm_w`` or both. A
    speaker also needs ``rms_power_w`` and one of ``sensitivity_db_1w1m`` and ``sensitivity_db_2v83_1m``; without
    ``peak_power_w``, twice the continuous rating is assumed. Below the lowest rated impedance, ``available_power_w``
    and the levels count only the current of that rating, but whether a speaker gets too much is judged by the full
    voltage, which can give more.

    Speakers add up by power: 3 dB for two equal ones. The level falls by 6 dB per doubling of the distance, and only
    ``room_gain_db`` puts something back. ``target_spl_db`` is the average level, and the peaks are higher by the crest
    factor. They must fit into the rated (sine) power; the 3 dB between that and the peak of the sine stay in reserve.
    """
    return evaluate_amp_matching(amplifier, speakers, wiring, speakers_per_string, None, distance_m, target_spl_db,
                                 crest_factor_db, room_gain_db)


# ---- cable ---------------------------------------------------------------------------------------
CABLE_FIELDS = ('awg', 'length', 'length_unit', 'conductor_material', 'target_loss_db', 'target_resistance_pct')


def _ohm_per_m(awg, material):
    """Of one conductor; the current goes through two."""
    diameter_m = 0.127e-3 * 92 ** ((36 - awg) / 39)
    return CONDUCTOR_RESISTIVITY[material] / (math.pi * diameter_m ** 2 / 4)


def _cable_run(awg, length, length_unit='m', conductor_material='copper', target_loss_db=DEFAULT_TARGET_LOSS_DB,
               target_resistance_pct=DEFAULT_TARGET_RESISTANCE_PCT):
    """The checked values of a cable, with its round-trip resistance."""
    awg = _whole(awg, 'awg', AWG)
    unit = LENGTH_UNITS[_choice(length_unit, 'length_unit', LENGTH_UNITS)]
    if type(length) not in (int, float) or not 0 < length <= MAX_LENGTH_M / unit:
        raise AmpMatchingError(f'length: must be a number above 0 and at most {MAX_LENGTH_M / unit:g} {length_unit}')
    material = _choice(conductor_material, 'conductor_material', CONDUCTOR_MATERIALS)
    metres = length * unit
    return {'awg': awg, 'length_m': metres, 'conductor_material': material,
            'target_loss_db': _number(target_loss_db, 'target_loss_db', TARGET_LOSS_DB, ' dB'),
            'target_resistance_pct': _number(target_resistance_pct, 'target_resistance_pct', RESISTANCE_PCT, ' %'),
            'resistance_ohm': 2 * metres * _ohm_per_m(awg, material)}


def _tilt_db(low, high, ohm):
    """How much louder the impedance peak is than the dip behind a resistance."""
    return 20 * math.log10((1 + ohm / low) / (1 + ohm / high))


def _cable(run, load, low, high, output, source, findings):
    ohm, material, metres = run['resistance_ohm'], run['conductor_material'], run['length_m']
    loss = 20 * math.log10(1 + ohm / load)
    allowed = load * min(10 ** (run['target_loss_db'] / 20) - 1, run['target_resistance_pct'] / 100)
    good = ohm <= allowed * (1 + TOLERANCE)
    advised = None
    for awg in range(AWG[0], AWG[1] + 1):   # from the thickest to the thinnest that is still good
        if 2 * metres * _ohm_per_m(awg, material) > allowed * (1 + TOLERANCE):
            break
        advised = awg
    damping, tilt = load / (output + ohm), _tilt_db(low, high, ohm)
    if advised is None:
        advice = f'Even {AWG[0]} AWG {material} is too thin for this run: move the amplifier closer to the speakers.'
    else:
        advice = f'Use {advised} AWG {material} or thicker for this run.'
    found = []
    if not good:
        found.append(('fail' if loss > CABLE_FAIL_LOSS_DB else 'warn',
                      f"The cable has {ohm:.3f} ohm, {100 * ohm / load:.1f} % of the load, and loses {loss:.2f} dB; the "
                      f"limits are {run['target_resistance_pct']:g} % and {run['target_loss_db']:g} dB.", advice))
    if tilt > MAX_TILT_DB:
        found.append(('warn', f'The cable resistance changes the frequency response by {tilt:.2f} dB.', advice))
    if damping < MIN_DAMPING_FACTOR:
        found.append(('warn', f'The effective damping factor is only {damping:.1f}, so the bass is less controlled.',
                      advice if ohm > output else 'Use an amplifier with a lower output impedance.'))
    findings.add('cable', found, f'The cable loses {loss:.2f} dB.')
    return {
        **{name: run[name] for name in ('awg', 'conductor_material', 'target_loss_db', 'target_resistance_pct')},
        'length_m': _tidy(metres), 'round_trip_length_m': _tidy(2 * metres), 'resistance_ohm': _tidy(ohm),
        'load_impedance_ohm': _tidy(load), 'load_min_impedance_ohm': _tidy(low), 'load_max_impedance_ohm': _tidy(high),
        'resistance_pct_of_load': _tidy(100 * ohm / load), 'power_loss_db': _tidy(loss),
        'power_loss_pct': _tidy(100 * (1 - (load / (load + ohm)) ** 2)),
        'amp_output_impedance_ohm': _tidy(output), 'amp_output_impedance_source': source,
        'effective_damping_factor': _tidy(damping), 'response_tilt_db': _tidy(tilt),
        'response_tilt_with_amp_db': _tidy(_tilt_db(low, high, ohm + output)), 'meets_target': good,
        'recommended_awg': advised,
        'max_length_m': _tidy(allowed / (2 * _ohm_per_m(run['awg'], material)))}


def calculate_cable_loss(awg, length, length_unit='m', conductor_material='copper', load_impedance_ohm=8.0,
                         load_min_impedance_ohm=None, load_max_impedance_ohm=None, amp_damping_factor=None,
                         damping_reference_ohm=None, amp_output_impedance_ohm=None,
                         target_loss_db=DEFAULT_TARGET_LOSS_DB, target_resistance_pct=DEFAULT_TARGET_RESISTANCE_PCT):
    """What a speaker cable takes away, and the thinnest gauge that stays within the target.

    ``length`` is one way; the current goes there and back. The loss is the drop in level at the speaker compared with
    no cable, for an amplifier that holds its voltage. ``response_tilt_db`` is the difference between the impedance
    peak and the dip (assumed: 4 and 0.8 times the load), because the cable takes more where the impedance is low.
    The output impedance of the amplifier is given, or its reference impedance (default 8 ohm) over its damping factor;
    without either, a damping factor of 100 is assumed. The resistance is that at 20 degrees C.
    """
    run = _cable_run(awg, length, length_unit, conductor_material, target_loss_db, target_resistance_pct)
    load = _speaker({'nominal_impedance_ohm': load_impedance_ohm, 'min_impedance_ohm': load_min_impedance_ohm,
                     'max_impedance_ohm': load_max_impedance_ohm}, 'load', False)
    output, source = _output_impedance(*(
        None if value is None else _number(value, field, *limits) for value, field, limits in (
            (amp_damping_factor, 'amp_damping_factor', (DAMPING_FACTOR,)),
            (damping_reference_ohm, 'damping_reference_ohm', _OHM),
            (amp_output_impedance_ohm, 'amp_output_impedance_ohm', (OUTPUT_IMPEDANCE_OHM, ' ohm')))))
    findings = _Findings()
    cable = _cable(run, *(load[f'{kind}_impedance_ohm'] for kind in ('nominal', 'min', 'max')), output, source,
                   findings)
    return _report(findings, cable=cable)


# ---- the whole system ----------------------------------------------------------------------------
def evaluate_amp_matching(amplifier, speakers, wiring='parallel', speakers_per_string=None, cable=None,
                          distance_m=DEFAULT_DISTANCE_M, target_spl_db=None, crest_factor_db=DEFAULT_CREST_FACTOR_DB,
                          room_gain_db=0.0):
    """The load, the power, the level and the cable of one amplifier channel. Nothing is applied.

    ``amplifier`` and ``speakers`` are those of ``match_amplifier_power``. The amplifier may also have ``damping_factor``
    with ``damping_reference_ohm``, or ``output_impedance_ohm``. ``cable`` is ``{'awg', 'length', 'length_unit',
    'conductor_material', 'target_loss_db', 'target_resistance_pct'}``, of which the first two are needed; it carries
    the whole load. Its resistance lowers the power, but is not counted as protection against a load that is too low.

    A system that does not fit is a result with the verdict ``fail``, not an error. ``inputs`` repeats the arguments.
    """
    amp, parts, findings = _amplifier(amplifier), _speakers(speakers, True), _Findings()
    size = _strings(len(_units(parts, 'count')), wiring, speakers_per_string)
    room = _room(distance_m, target_spl_db, crest_factor_db, room_gain_db)
    run = None
    if cable is not None:
        given = _object(cable, 'cable', CABLE_FIELDS)
        for name in ('awg', 'length'):
            if name not in given:
                raise AmpMatchingError(f'cable.{name}: is missing')
        run = _cable_run(**given)
    load = _load(parts, wiring, size, amp['min_rated_impedance_ohm'], findings)
    power, level = _power(amp, parts, size, run['resistance_ohm'] if run else 0.0, room, findings)
    if run:
        losses = _cable(run, *(_combined(_units(parts, f'{kind}_impedance_ohm'), size)
                               for kind in ('nominal', 'min', 'max')),
                        amp['output_impedance_ohm'], amp['output_impedance_source'], findings)
    else:
        losses = None
        findings.skip('cable', 'No cable was given.')
    inputs = {'amplifier': dict(amplifier), 'speakers': [dict(speaker) for speaker in speakers], 'wiring': wiring,
              'speakers_per_string': speakers_per_string, 'cable': None if cable is None else dict(cable), **room}
    return _report(findings, inputs=inputs, load=load, power=power, spl=level, cable=losses)


# ---- audit ---------------------------------------------------------------------------------------
PLAN_FIELDS = ('amplifier', 'speakers', 'wiring', 'speakers_per_string', 'cable', 'distance_m', 'target_spl_db',
               'crest_factor_db', 'room_gain_db')
_MARKS = ('schema_version', 'applied')
RESULT_PARTS = ('load', 'power', 'spl', 'cable')
REPORT_FIELDS = (*_MARKS, 'ok', 'verdict', 'inputs', *RESULT_PARTS, 'checks', 'violations', 'warnings',
                 'recommendations')


def _audit(plan):
    """The findings about a plan. AmpMatchingError if it cannot be evaluated."""
    if not isinstance(plan, dict) or not plan:
        raise AmpMatchingError('the plan: must be a dict with amplifier and speakers')
    is_report = 'inputs' in plan
    _object(plan, 'the plan', REPORT_FIELDS if is_report else (*_MARKS, *PLAN_FIELDS))
    if plan.get('applied', False) is not False:
        raise AmpMatchingError('applied: must be false; a plan is only a proposal')
    version = plan.get('schema_version', SCHEMA_VERSION)
    if type(version) is not int or version != SCHEMA_VERSION:
        raise AmpMatchingError(f'schema_version: must be {SCHEMA_VERSION}')
    given = _object(plan['inputs'] if is_report else {key: plan[key] for key in PLAN_FIELDS if key in plan},
                    'inputs', PLAN_FIELDS)
    for name in ('amplifier', 'speakers'):
        if name not in given:
            raise AmpMatchingError(f'{name}: is missing')
    report = evaluate_amp_matching(**given)
    for name in RESULT_PARTS if is_report else ():
        if name in plan and plan[name] != report[name]:
            raise AmpMatchingError(f'{name}: does not match what the inputs of the plan give')

    findings, found = _Findings(), []
    if 'wiring' not in given and report['load']['speaker_count'] > 1:
        found.append(('warn', 'The wiring is not stated; parallel, the lowest impedance, was assumed.',
                      'State the wiring of the speakers.'))
    if report['cable'] is None:
        found.append(('warn', 'The plan has no cable, so its loss was not checked.',
                      'Add the gauge and the length of the cable.'))
    elif (report['cable']['target_loss_db'] > DEFAULT_TARGET_LOSS_DB
          or report['cable']['target_resistance_pct'] > DEFAULT_TARGET_RESISTANCE_PCT):
        found.append(('warn', f'The plan allows more cable loss than the usual {DEFAULT_TARGET_LOSS_DB:g} dB and '
                              f'{DEFAULT_TARGET_RESISTANCE_PCT:g} % of the load.',
                      'Keep the default limits for the cable.'))
    findings.add('structure', found, 'The plan is complete.')
    for name, items in findings.lists().items():
        items += [item for item in report[name] if item not in items]
    return findings


def audit_amp_matching_plan(plan):
    """Check a proposed system: ``{'ok', 'verdict', 'checks', 'violations', 'warnings', 'recommendations'}``.

    The plan is a dict with the arguments of ``evaluate_amp_matching``, or a result of it. Everything is worked out
    again; a verdict in the plan does not count, and a result that differs from its own inputs fails. This never raises:
    what cannot be read is a violation, and the checks that could not be made are ``skipped``.
    """
    try:
        findings = _audit(plan)
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        reason = (error.message if isinstance(error, AmpMatchingError)
                  else f'the plan could not be read completely ({type(error).__name__})')
        findings = _Findings()
        findings.add('structure', [('fail', reason, 'Correct the plan and audit it again before connecting '
                                                    'anything.')], '')
        for name in CHECKS[1:]:
            findings.skip(name, 'The plan could not be evaluated.')
    return _report(findings)
