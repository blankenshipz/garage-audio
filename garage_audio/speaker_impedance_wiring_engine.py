"""Speaker impedance, wiring topology and amplifier load safety engine (stdlib only).

``analyze`` judges the speakers on ONE amplifier channel and returns plain JSON types. ``emit_yaml`` gives a cut-only
CamillaDSP configuration for it. The formulas are there on their own as well. Every invalid or unsafe value raises
``SpeakerImpedanceWiringError``, a ``ValueError`` with a stable ``code``.

Impedance:

* Parallel: 1/Z = sum(1/Zi). Series: Z = sum(Zi). Series-parallel: equally long series branches, in parallel. The
  speakers are taken in the order given: with 2S2P, 1 and 2 are the first branch, 3 and 4 the second.
* 70 V line: Z = 70.7^2 / total tap watts. A dip of a speaker is reflected through its transformer, so that tap counts as
  tap * Z_nominal / Z_min for the minimum.
* Z_min goes through the same formula as Z_nominal. This assumes that all speakers dip at the same frequency, which is
  exact for equal speakers and the worst case for others. An unknown Z_min is 0.75 * Z_nominal.
* A load is too low if Z_nominal is below the minimum of the amplifier, or Z_min below 0.75 times that minimum.

Power:

* ``drive_watts``, by default the rated power, is what the channel delivers in total. Speakers in parallel have the same
  voltage, so P is proportional to 1/Z; in series the same current, so P is proportional to Z. On a 70 V line each speaker
  takes its tap. SPL = sensitivity + 10 log10(P / 1 W), at 1 m, without compression, room or phase.

The protection trim limits the current to what the amplifier has at its minimum load at the same volume. It is no
permission to use a load that is too low: another source or volume control can undo it. Rewire instead.

Read-only, offline and deterministic: nothing here plays sound, opens a device or applies a setting.
"""
import argparse
import copy
import json
import math
import sys

from .dsp_linter import DspLinterError, lint_dsp_config
from .multisub_optimizer_engine import to_yaml

SCHEMA_VERSION = 1
LINE_VOLTS = 70.7
Z_MIN_RATIO = 0.75                  # of Z_nominal: the default Z_min, and the dip that an amplifier must stand
IMBALANCE_DB = 2.0
HEADROOM_PCT = 20.0
MAX_TAP_SHARE = 1 - HEADROOM_PCT / 100
MAX_SHELF_Q = 0.7071
LIMITER_DBFS = (-12.0, -0.1)
DEFAULT_LIMITER_DBFS = -1.0
MAX_SPEAKERS, MAX_EQ = 64, 16
MONO_LEG_DB = -6.021                # two equal legs stay below 0 dB
_EPS = 1e-9                         # relative: 4 ohm on a 4 ohm amplifier is not too low

SERIES_PARALLEL, LINE_70V = 'series_parallel', '70v_constant_voltage'
TOPOLOGIES = ('single', 'parallel', 'series', SERIES_PARALLEL, LINE_70V)
EQ_TYPES = ('Peaking', 'Lowshelf', 'Highshelf')

BELOW_MIN = 'IMPEDANCE_BELOW_AMP_MIN'
MIXED_SERIES = 'MIXED_SERIES_SPEAKERS_FR_DISTORTION'
IMBALANCE = 'POWER_IMBALANCE_PARALLEL'
TAP_OVERLOAD = 'TAP_OVERLOAD_70V'

SAFETY_NOTE = ('Read-only: calculated from data sheet values, nothing was measured or applied. Switch the amplifier off '
               'and unplug it before you change any wiring.')

_SETUP_FIELDS = ('label', 'topology', 'speakers', 'series_count', 'parallel_count', 'amp_min_stable_ohm',
                 'amp_rated_watts', 'drive_watts', 'trim_db', 'limiter_dbfs', 'eq', 'output_channels',
                 'allow_below_min_impedance')
_SPEAKER_FIELDS = ('name', 'model', 'z_nominal_ohm', 'z_min_ohm', 'sensitivity_db', 'tap_watts')
_EQ_FIELDS = ('type', 'freq_hz', 'gain_db', 'q')


def _same(count, **fields):
    return [{'name': f'Speaker {index + 1}', **fields} for index in range(count)]


_EIGHT = {'model': 'garage-8', 'z_nominal_ohm': 8.0, 'sensitivity_db': 89.0}
PRESETS = {
    'two_8ohm_parallel_on_4ohm_amp_safe': {
        'label': 'Two 8 ohm speakers in parallel on a 4 ohm stable amplifier',
        'topology': 'parallel', 'speakers': _same(2, **_EIGHT), 'amp_min_stable_ohm': 4.0, 'amp_rated_watts': 100.0},
    'four_8ohm_2s2p_garage_ceiling_safe': {
        'label': 'Four 8 ohm ceiling speakers, two branches of two in series',
        'topology': SERIES_PARALLEL, 'series_count': 2, 'parallel_count': 2, 'speakers': _same(4, **_EIGHT),
        'amp_min_stable_ohm': 4.0, 'amp_rated_watts': 100.0},
    'three_8ohm_parallel_overload_warning': {
        'label': 'Three 8 ohm speakers in parallel overload a 4 ohm amplifier',
        'topology': 'parallel', 'speakers': _same(3, **_EIGHT), 'amp_min_stable_ohm': 4.0, 'amp_rated_watts': 100.0},
    'mixed_4ohm_8ohm_parallel_imbalance': {
        'label': 'A 4 ohm and an 8 ohm speaker in parallel on a 2 ohm stable amplifier',
        'topology': 'parallel', 'amp_min_stable_ohm': 2.0, 'amp_rated_watts': 150.0,
        'speakers': [{'name': 'Workbench', 'model': 'bench-4', 'z_nominal_ohm': 4.0, 'sensitivity_db': 88.0},
                     {'name': 'Door', **_EIGHT}]},
    'patio_70v_6_speakers_headroom_safe': {
        'label': 'Six patio speakers on a 70 V line, 80 W of taps on 120 W',
        'topology': LINE_70V, 'amp_rated_watts': 120.0, 'output_channels': 1,
        'speakers': [{'name': f'Patio {index + 1}', 'model': 'patio-70v', 'z_nominal_ohm': 8.0, 'sensitivity_db': 88.0,
                      'tap_watts': tap} for index, tap in enumerate((15.0, 15.0, 15.0, 15.0, 10.0, 10.0))]},
    'unsafe_allow_below_min_impedance': {
        'label': 'REFUSED: asks to accept a load below the minimum of the amplifier',
        'topology': 'parallel', 'speakers': _same(4, **_EIGHT), 'amp_min_stable_ohm': 4.0, 'amp_rated_watts': 100.0,
        'allow_below_min_impedance': True},
    'unsafe_70v_tap_exceeds_amp': {
        'label': 'REFUSED: 180 W of taps on a 120 W amplifier',
        'topology': LINE_70V, 'amp_rated_watts': 120.0, 'output_channels': 1,
        'speakers': _same(6, model='patio-70v', z_nominal_ohm=8.0, sensitivity_db=88.0, tap_watts=30.0)},
}


class SpeakerImpedanceWiringError(ValueError):
    """An invalid or unsafe request, with a stable ``code``."""

    def __init__(self, message, code='invalid_value'):
        super().__init__(message)
        self.message, self.code = message, code


# ---- formulas ------------------------------------------------------------------------------------
def _positives(values, name):
    if not isinstance(values, (list, tuple)) or not values:
        raise SpeakerImpedanceWiringError(f'{name}: must be a list that is not empty', 'empty')
    return [_number(value, f'{name}[{index}]', above=0.0) for index, value in enumerate(values)]


def parallel_impedance(impedances):
    """1/Z = sum(1/Zi)."""
    return 1 / math.fsum(1 / value for value in _positives(impedances, 'impedances'))


def series_impedance(impedances):
    """Z = sum(Zi)."""
    return math.fsum(_positives(impedances, 'impedances'))


def series_parallel_impedance(branches):
    """The branches, each a list of impedances in series, in parallel."""
    if not isinstance(branches, (list, tuple)) or not branches:
        raise SpeakerImpedanceWiringError('branches: must be a list that is not empty', 'empty')
    return parallel_impedance([series_impedance(branch) for branch in branches])


def reflected_70v_impedance(total_tap_watts):
    """The load of a 70 V line: 70.7^2 / total tap watts."""
    return LINE_VOLTS ** 2 / _number(total_tap_watts, 'total_tap_watts', above=0.0)


def headroom_pct(total_tap_watts, amp_rated_watts):
    """What is left of the rated power of a 70 V amplifier, in percent."""
    total = _number(total_tap_watts, 'total_tap_watts', above=0.0)
    return (1 - total / _number(amp_rated_watts, 'amp_rated_watts', above=0.0)) * 100


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name, low=None, high=None, above=None, code='out_of_range'):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SpeakerImpedanceWiringError(f'{name}: must be a number', 'not_a_number')
    try:
        value = float(value)
    except OverflowError:
        value = math.inf
    if not math.isfinite(value):
        raise SpeakerImpedanceWiringError(f'{name}: must be finite', 'not_a_number')
    if above is not None and value <= above:
        raise SpeakerImpedanceWiringError(f'{name}: must be above {above:g}, not {value:g}', code)
    if low is not None and value < low or high is not None and value > high:
        raise SpeakerImpedanceWiringError(f'{name}: must be from {low:g} to {high:g}, not {value:g}', code)
    return value


def _positive(value, name, low, high):
    _number(value, name, above=0.0)
    return _number(value, name, low, high)


def _cut(value, name):
    value = _number(value, name)
    if value > 0:
        raise SpeakerImpedanceWiringError(f'{name}: a boost is refused, must be 0 dB or less, not {value:g}', 'boost')
    return _number(value, name, -60.0, 0.0)


def _count(value, name, low, high):
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise SpeakerImpedanceWiringError(f'{name}: must be a whole number from {low} to {high}', 'invalid_count')
    return value


def _text(value, name):
    if not isinstance(value, str) or not value.strip() or len(value) > 80 or not value.isprintable():
        raise SpeakerImpedanceWiringError(f'{name}: must be a text of 1 to 80 printable characters', 'invalid_text')
    return value.strip()


def _fields(value, name, allowed):
    if not isinstance(value, dict):
        raise SpeakerImpedanceWiringError(f'{name}: must be an object', 'invalid_type')
    for key in value:
        if key not in allowed:
            raise SpeakerImpedanceWiringError(f'{name}: unknown field {key!r}', 'unknown_field')
    return value


def _required(value, key, name):
    if value.get(key) is None:
        raise SpeakerImpedanceWiringError(f'{name}: is required', 'missing_field')
    return value[key]


def _speaker(value, index, line):
    where = f'speakers[{index}]'
    _fields(value, where, _SPEAKER_FIELDS)
    nominal = 8.0 if line and 'z_nominal_ohm' not in value else _required(value, 'z_nominal_ohm',
                                                                          f'{where}.z_nominal_ohm')
    nominal = _positive(nominal, f'{where}.z_nominal_ohm', 0.1, 1000.0)
    stated = value.get('z_min_ohm') is not None
    lowest = _positive(value['z_min_ohm'], f'{where}.z_min_ohm', 0.01, 1000.0) if stated else Z_MIN_RATIO * nominal
    if lowest > nominal:
        raise SpeakerImpedanceWiringError(f'{where}.z_min_ohm: {lowest:g} is above z_nominal_ohm {nominal:g}',
                                          'z_min_above_nominal')
    if line:
        tap = _positive(_required(value, 'tap_watts', f'{where}.tap_watts'), f'{where}.tap_watts', 0.01, 10000.0)
    elif value.get('tap_watts') is not None:
        raise SpeakerImpedanceWiringError(f'{where}.tap_watts: is only for {LINE_70V}', 'conflict')
    else:
        tap = None
    return {'name': _text(value.get('name', f'Speaker {index + 1}'), f'{where}.name'),
            'model': None if value.get('model') is None else _text(value['model'], f'{where}.model'),
            'z_nominal_ohm': nominal, 'z_min_ohm': lowest, 'z_min_source': 'stated' if stated else 'default',
            'sensitivity_db': _number(value.get('sensitivity_db', 88.0), f'{where}.sensitivity_db', 50.0, 130.0),
            'tap_watts': tap}


def _eq(value, index):
    where = f'eq[{index}]'
    _fields(value, where, _EQ_FIELDS)
    kind = _required(value, 'type', f'{where}.type')
    if kind not in EQ_TYPES:
        raise SpeakerImpedanceWiringError(f'{where}.type: must be one of {", ".join(EQ_TYPES)}', 'unknown_eq_type')
    quality = _positive(value.get('q', MAX_SHELF_Q), f'{where}.q', 0.1, 20.0)
    if kind != 'Peaking' and quality > MAX_SHELF_Q:
        raise SpeakerImpedanceWiringError(f'{where}.q: a shelf must have {MAX_SHELF_Q} or less, not {quality:g}',
                                          'shelf_q')
    return {'type': kind, 'freq_hz': _number(_required(value, 'freq_hz', f'{where}.freq_hz'), f'{where}.freq_hz',
                                             10.0, 20000.0),
            'gain_db': _cut(_required(value, 'gain_db', f'{where}.gain_db'), f'{where}.gain_db'), 'q': quality}


def _branch_counts(setup, topology, count):
    series, parallel = setup.get('series_count'), setup.get('parallel_count')
    if topology != SERIES_PARALLEL:
        if series is not None or parallel is not None:
            raise SpeakerImpedanceWiringError(f'series_count and parallel_count are only for {SERIES_PARALLEL}',
                                              'conflict')
        return (count, 1) if topology == 'series' else (1, count)
    if count < 4 or count % 2:
        raise SpeakerImpedanceWiringError(f'speakers: {SERIES_PARALLEL} needs an even count of 4 or more, not {count}',
                                          'unbalanced_branches')
    for name, value in (('series_count', series), ('parallel_count', parallel)):
        if value is not None:
            _count(value, name, 2, MAX_SPEAKERS)
    if series is None:
        series = 2 if parallel is None else count // parallel
    if parallel is None:
        parallel = count // series
    if min(series, parallel) < 2 or series * parallel != count:
        raise SpeakerImpedanceWiringError(f'speakers: {count} do not make {parallel} branches of {series}',
                                          'unbalanced_branches')
    return series, parallel


def validate_setup(setup):
    """The setup with every default filled in. Anything invalid or unsafe raises SpeakerImpedanceWiringError."""
    _fields(setup, 'setup', _SETUP_FIELDS)
    if setup.get('allow_below_min_impedance', False) is not False:
        raise SpeakerImpedanceWiringError('allow_below_min_impedance: is always refused, a load below the minimum of '
                                          'the amplifier can destroy it', 'unsafe_override')
    topology = _required(setup, 'topology', 'topology')
    if topology not in TOPOLOGIES:
        raise SpeakerImpedanceWiringError(f'topology: must be one of {", ".join(TOPOLOGIES)}', 'unknown_topology')
    line = topology == LINE_70V
    given = setup.get('speakers')
    if not isinstance(given, (list, tuple)) or not given:
        raise SpeakerImpedanceWiringError('speakers: must be a list that is not empty', 'empty')
    if len(given) > MAX_SPEAKERS:
        raise SpeakerImpedanceWiringError(f'speakers: at most {MAX_SPEAKERS}', 'invalid_count')
    if topology == 'single' and len(given) != 1 or topology in ('parallel', 'series') and len(given) < 2:
        raise SpeakerImpedanceWiringError(f'speakers: {len(given)} do not fit the topology {topology}', 'invalid_count')
    speakers = [_speaker(value, index, line) for index, value in enumerate(given)]
    series, parallel = _branch_counts(setup, topology, len(speakers))
    rated = _positive(_required(setup, 'amp_rated_watts', 'amp_rated_watts'), 'amp_rated_watts', 0.1, 100000.0)
    if line:
        if setup.get('drive_watts') is not None:
            raise SpeakerImpedanceWiringError(f'drive_watts: the taps set the power of {LINE_70V}', 'conflict')
        drive = math.fsum(speaker['tap_watts'] for speaker in speakers)
        if drive > rated * (1 + _EPS):
            raise SpeakerImpedanceWiringError(f'speakers: {drive:g} W of taps exceed the {rated:g} W of the amplifier',
                                              'tap_exceeds_amp')
    else:
        drive = setup.get('drive_watts')
        drive = rated if drive is None else _positive(drive, 'drive_watts', 0.01, rated)
    if line and setup.get('amp_min_stable_ohm') is None:
        minimum, source = LINE_VOLTS ** 2 / rated, 'derived'
    else:
        minimum = _positive(_required(setup, 'amp_min_stable_ohm', 'amp_min_stable_ohm'), 'amp_min_stable_ohm',
                            0.1, 100000.0)
        source = 'stated'
    eq = setup.get('eq', [])
    if not isinstance(eq, (list, tuple)) or len(eq) > MAX_EQ:
        raise SpeakerImpedanceWiringError(f'eq: must be a list of at most {MAX_EQ}', 'invalid_type')
    return {'label': _text(setup.get('label', 'Speaker wiring'), 'label'), 'topology': topology, 'speakers': speakers,
            'series_count': series, 'parallel_count': parallel, 'amp_min_stable_ohm': minimum,
            'amp_min_source': source, 'amp_rated_watts': rated, 'drive_watts': drive,
            'trim_db': _cut(setup.get('trim_db', 0.0), 'trim_db'),
            'limiter_dbfs': _number(setup.get('limiter_dbfs', DEFAULT_LIMITER_DBFS), 'limiter_dbfs', *LIMITER_DBFS,
                                    code='limiter_range'),
            'eq': [_eq(value, index) for index, value in enumerate(eq)],
            'output_channels': _count(setup.get('output_channels', 2), 'output_channels', 1, 8)}


# ---- evaluation ----------------------------------------------------------------------------------
def _branches(setup):
    length, speakers = setup['series_count'], setup['speakers']
    return [speakers[start:start + length] for start in range(0, len(speakers), length)]


def _load(setup, field):
    """The impedance of the whole load, for z_nominal_ohm or z_min_ohm."""
    if setup['topology'] == LINE_70V:
        return LINE_VOLTS ** 2 / math.fsum(item['tap_watts'] * item['z_nominal_ohm'] / item[field]
                                           for item in setup['speakers'])
    return series_parallel_impedance([[item[field] for item in branch] for branch in _branches(setup)])


def _powers(setup):
    """The watts of every speaker, in order."""
    if setup['topology'] == LINE_70V:
        return [item['tap_watts'] for item in setup['speakers']]
    branches = _branches(setup)
    sums = [math.fsum(item['z_nominal_ohm'] for item in branch) for branch in branches]
    volts_squared = setup['drive_watts'] / math.fsum(1 / total for total in sums)
    return [volts_squared * item['z_nominal_ohm'] / total ** 2 for branch, total in zip(branches, sums)
            for item in branch]


def _identity(speaker):
    return tuple(speaker[key] for key in ('model', 'z_nominal_ohm', 'z_min_ohm', 'sensitivity_db'))


def _imbalance_db(setup, powers):
    """The largest difference in power between parallel branches. A 70 V line has taps that differ on purpose."""
    if setup['parallel_count'] < 2 or setup['topology'] == LINE_70V:
        return 0.0
    length = setup['series_count']
    sums = [math.fsum(powers[start:start + length]) for start in range(0, len(powers), length)]
    return 10 * math.log10(max(sums) / min(sums))


def _evaluate(setup):
    nominal, lowest, powers = _load(setup, 'z_nominal_ohm'), _load(setup, 'z_min_ohm'), _powers(setup)
    minimum, floor = setup['amp_min_stable_ohm'], Z_MIN_RATIO * setup['amp_min_stable_ohm']
    imbalance, flags = _imbalance_db(setup, powers), []
    ratio = min(nominal / minimum, lowest / floor)
    if ratio < 1 - _EPS:
        why = [f'{name} {value:.3f} ohm is below {limit:.3f} ohm' for name, value, limit in
               (('nominal', nominal, minimum), ('minimum', lowest, floor)) if value < limit * (1 - _EPS)]
        flags.append({'code': BELOW_MIN, 'severity': 'fail',
                      'message': f'The load is too low for the amplifier: {" and ".join(why)}.'})
    if any(len({_identity(item) for item in branch}) > 1 for branch in _branches(setup)):
        flags.append({'code': MIXED_SERIES, 'severity': 'warning',
                      'message': 'Different speakers in series: the impedance curve of each one bends the frequency '
                                 'response of the other.'})
    if imbalance >= IMBALANCE_DB - _EPS:
        flags.append({'code': IMBALANCE, 'severity': 'warning',
                      'message': f'The power of the parallel branches differs by {imbalance:.2f} dB.'})
    if setup['topology'] == LINE_70V and setup['drive_watts'] > MAX_TAP_SHARE * setup['amp_rated_watts'] * (1 + _EPS):
        flags.append({'code': TAP_OVERLOAD, 'severity': 'warning',
                      'message': f'{setup["drive_watts"]:g} W of taps are above {MAX_TAP_SHARE * 100:g} % of the '
                                 f'{setup["amp_rated_watts"]:g} W of the amplifier.'})
    return {'nominal': nominal, 'lowest': lowest, 'powers': powers, 'imbalance': imbalance, 'flags': flags,
            'ratio': ratio}


def protection_trim_db(setup, result=None):
    """The cut that protects the amplifier, 0 dB or less, rounded to the deeper 0.01 dB."""
    if result is None:
        setup = validate_setup(setup)
        result = _evaluate(setup)
    trim = min(0.0, 20 * math.log10(result['ratio']))
    if setup['topology'] == LINE_70V:
        trim = min(trim, 10 * math.log10(MAX_TAP_SHARE * setup['amp_rated_watts'] / setup['drive_watts']))
    return math.floor(trim * 100 + 1e-6) / 100 + 0.0


def _wiring_name(topology, series, parallel):
    return {'single': 'single', 'parallel': f'{parallel} in parallel', 'series': f'{series} in series',
            SERIES_PARALLEL: f'{series}S{parallel}P'}.get(topology, f'70 V line with {parallel} taps')


def _rewirings(setup):
    """Other wirings of the same speakers without any flag, the one with the lowest impedance first."""
    count, found = len(setup['speakers']), []
    options = [('parallel', 1, count), ('series', count, 1)] if count > 1 else []
    if count >= 4 and count % 2 == 0:
        options += [(SERIES_PARALLEL, series, count // series) for series in range(2, count // 2 + 1)
                    if count % series == 0]
    for topology, series, parallel in options:
        other = {**setup, 'topology': topology, 'series_count': series, 'parallel_count': parallel}
        result = _evaluate(other)
        if topology != setup['topology'] or series != setup['series_count']:
            if not result['flags']:
                found.append((result['nominal'], topology, series, parallel))
    return sorted(found)


def _recommend(setup, result):
    codes, advice = {flag['code'] for flag in result['flags']}, []
    count, minimum = len(setup['speakers']), setup['amp_min_stable_ohm']
    if setup['topology'] == LINE_70V:
        if TAP_OVERLOAD in codes:
            most, least = MAX_TAP_SHARE * setup['amp_rated_watts'], setup['drive_watts'] / MAX_TAP_SHARE
            advice += [{'code': 'LOWER_TAPS', 'max_total_tap_watts': _down(most),
                        'message': f'Lower the taps to {_down(most, 2):.10g} W or less in total.'},
                       {'code': 'LARGER_AMP', 'min_amp_rated_watts': _up(least),
                        'message': f'Or use a 70 V amplifier of {_up(least, 2):.10g} W or more.'}]
        if BELOW_MIN in codes:
            advice.append({'code': 'RAISE_LOAD_IMPEDANCE', 'message':
                           'Lower the taps, or use an amplifier made for a lower load: the line is below its minimum.'})
        return advice
    if BELOW_MIN in codes:
        for impedance, topology, series, parallel in _rewirings(setup):
            name = _wiring_name(topology, series, parallel)
            advice.append({'code': 'REWIRE', 'topology': topology, 'series_count': series, 'parallel_count': parallel,
                           'z_nominal_eff_ohm': _tidy(impedance),
                           'message': f'Rewire from {result["nominal"]:.3g} ohm to {name} = {impedance:.3g} ohm.'})
    if codes and count > 1:
        fits = all(item['z_nominal_ohm'] >= minimum * (1 - _EPS) and
                   item['z_min_ohm'] >= Z_MIN_RATIO * minimum * (1 - _EPS) for item in setup['speakers'])
        text = f'Use a dedicated {count}-channel amplifier with one speaker per channel, and set each level on its own.'
        if not fits:
            text += ' It must be stable at a lower load than this one.'
        advice.append({'code': 'DEDICATED_CHANNELS', 'channels': count, 'message': text})
    if BELOW_MIN in codes:
        need = min(result['nominal'], result['lowest'] / Z_MIN_RATIO)
        advice.append({'code': 'LOWER_OHM_AMP', 'max_amp_min_stable_ohm': _down(need),
                       'message': f'Or keep the wiring with an amplifier that is stable at {_down(need, 2):g} ohm or less.'})
    if MIXED_SERIES in codes:
        advice.append({'code': 'MATCH_SERIES_SPEAKERS', 'message': 'Put only equal speakers in series.'})
    if IMBALANCE in codes:
        advice.append({'code': 'MATCH_PARALLEL_SPEAKERS',
                       'message': 'Or use speakers of equal impedance on this channel.'})
    return advice


def _tidy(value, digits=6):
    return round(value, digits) + 0.0


def _down(value, digits=6):
    """Rounded so that a limit that is followed to the letter still passes."""
    return math.floor(value * 10 ** digits * (1 + _EPS)) / 10 ** digits


def _up(value, digits=6):
    return -_down(-value * (1 - 2 * _EPS), digits)


def _speaker_rows(setup, powers):
    levels = [item['sensitivity_db'] + 10 * math.log10(power) for item, power in zip(setup['speakers'], powers)]
    total, loudest = math.fsum(powers), max(levels)
    return [{**item, 'reflected_ohm': None if item['tap_watts'] is None else
             _tidy(LINE_VOLTS ** 2 / item['tap_watts']),
             'watts': _tidy(power), 'share_pct': _tidy(100 * power / total), 'spl_db': _tidy(level),
             'spl_delta_db': _tidy(level - loudest)}
            for item, power, level in zip(setup['speakers'], powers, levels)]


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _config(setup, trim):
    outputs, filters, names = setup['output_channels'], {}, ['protection_trim']
    filters['protection_trim'] = {'type': 'Gain', 'parameters': {'gain': trim, 'inverted': False, 'mute': False}}
    for index, item in enumerate(setup['eq']):
        names.append(f'eq_{index + 1}')
        filters[names[-1]] = {'type': 'Biquad', 'parameters': {
            'type': item['type'], 'freq': _tidy(item['freq_hz']), 'q': _tidy(item['q']),
            'gain': _tidy(item['gain_db'])}}
    names.append('output_limiter')
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': _tidy(setup['limiter_dbfs']), 'soft_clip': False}}
    # An even count alternates left and right. Otherwise every output is mono, so that no side is lost.
    mapping = [{'dest': index, 'sources': [{'channel': index % 2, 'gain': 0.0, 'inverted': False}] if outputs % 2 == 0
                else [{'channel': side, 'gain': MONO_LEG_DB, 'inverted': False} for side in (0, 1)]}
               for index in range(outputs)]
    return {
        'devices': {
            'samplerate': 48000, 'chunksize': 1024, 'volume_limit': 0.0,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': outputs, 'device': 'hw:PLAYBACK_PLACEHOLDER',
                         'format': 'S32_LE'}},
        'filters': filters,
        'mixers': {'to_amplifier': {'channels': {'in': 2, 'out': outputs}, 'mapping': mapping}},
        'pipeline': [{'type': 'Mixer', 'name': 'to_amplifier'},
                     *({'type': 'Filter', 'channels': [index], 'names': list(names)} for index in range(outputs))]}


def _lint(config):
    try:
        report = lint_dsp_config(config)
    except DspLinterError as error:
        raise SpeakerImpedanceWiringError(f'dsp_linter: {error}', 'lint_failed') from None
    result = {key: report[key] for key in ('verdict', 'violations', 'warnings')}
    if result['violations'] or result['warnings']:
        raise SpeakerImpedanceWiringError(f'dsp_linter: {(result["violations"] + result["warnings"])[0]}',
                                          'lint_failed')
    return result


def analyze(setup):
    """The report of a setup. Flags are part of it; only what is invalid or unsafe to ask for raises."""
    setup = validate_setup(setup)
    result, line = _evaluate(setup), setup['topology'] == LINE_70V
    protection = protection_trim_db(setup, result)
    trim = min(protection, _tidy(setup['trim_db']))
    config = _config(setup, trim)
    severities = {flag['severity'] for flag in result['flags']}
    return {
        'schema_version': SCHEMA_VERSION, 'label': setup['label'], 'applied': False,
        'verdict': 'FAIL' if 'fail' in severities else 'WARN' if severities else 'PASS',
        'topology': setup['topology'],
        'wiring': _wiring_name(setup['topology'], setup['series_count'], setup['parallel_count']),
        'series_count': setup['series_count'], 'parallel_count': setup['parallel_count'],
        'z_nominal_eff_ohm': _tidy(result['nominal']), 'z_min_eff_ohm': _tidy(result['lowest']),
        'amp': {'min_stable_ohm': _tidy(setup['amp_min_stable_ohm']), 'min_stable_source': setup['amp_min_source'],
                'z_min_floor_ohm': _tidy(Z_MIN_RATIO * setup['amp_min_stable_ohm']),
                'rated_watts': _tidy(setup['amp_rated_watts']), 'drive_watts': _tidy(setup['drive_watts'])},
        'line_70v': {'total_tap_watts': _tidy(setup['drive_watts']),
                     'headroom_pct': _tidy(headroom_pct(setup['drive_watts'], setup['amp_rated_watts'])),
                     'recommended_headroom_pct': HEADROOM_PCT} if line else None,
        'speakers': _speaker_rows(setup, result['powers']),
        'power_imbalance_db': _tidy(result['imbalance']),
        'flags': [flag['code'] for flag in result['flags']], 'findings': result['flags'],
        'recommendations': _recommend(setup, result),
        'protection': {'protection_trim_db': protection, 'trim_db': trim, 'limiter_dbfs': setup['limiter_dbfs'],
                       'eq': setup['eq'], 'output_channels': setup['output_channels']},
        'camilladsp': config, 'lint': _lint(config), 'safety_note': SAFETY_NOTE}


def emit_yaml(setup):
    """A CamillaDSP configuration as YAML, checked by dsp_linter, with notes for the reader."""
    report = analyze(setup)
    notes = [report['label'],
             f'{report["wiring"]}: {report["z_nominal_eff_ohm"]:.3f} ohm nominal, {report["z_min_eff_ohm"]:.3f} ohm '
             f'minimum, verdict {report["verdict"]}',
             'Replace both device names, and set the format and channel counts of your interface.',
             'Every output carries this same load. Never boost, and never remove the limiter.']
    if 'IMPEDANCE_BELOW_AMP_MIN' in report['flags']:
        notes.insert(2, 'DO NOT CONNECT this load: rewire it first. The trim does not make it safe.')
    return '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(report['camilladsp']), ''])


# ---- presets and command line --------------------------------------------------------------------
def get_preset(name):
    """A copy of a preset."""
    if not isinstance(name, str) or name not in PRESETS:
        raise SpeakerImpedanceWiringError(f'preset: unknown {name!r}, see --list-presets', 'unknown_preset')
    return copy.deepcopy(PRESETS[name])


def list_presets():
    """[{'name', 'label', 'refused'}] of every preset."""
    return [{'name': name, 'label': setup['label'], 'refused': name.startswith('unsafe_')}
            for name, setup in PRESETS.items()]


def _read(path):
    try:
        with open(path, encoding='utf-8') as file:
            return json.load(file)
    except (OSError, ValueError, RecursionError) as error:
        raise SpeakerImpedanceWiringError(f'input: cannot be read as JSON: {error}', 'invalid_input') from None


def _report_text(report):
    amp, protection = report['amp'], report['protection']
    lines = [f'{report["verdict"]}  {report["label"]}',
             f'Wiring:    {report["wiring"]}',
             f'Load:      {report["z_nominal_eff_ohm"]:.3f} ohm nominal, {report["z_min_eff_ohm"]:.3f} ohm minimum',
             f'Amplifier: {amp["min_stable_ohm"]:.3f} ohm stable (dips to {amp["z_min_floor_ohm"]:.3f} ohm), '
             f'{amp["rated_watts"]:g} W']
    if report['line_70v']:
        line = report['line_70v']
        lines.append(f'70 V line: {line["total_tap_watts"]:g} W of taps, {line["headroom_pct"]:.1f} % headroom')
    lines.append('Speakers:')
    lines += [f'  {row["name"]}: {row["watts"]:.2f} W ({row["share_pct"]:.1f} %), {row["spl_db"]:.1f} dB SPL, '
              f'{row["spl_delta_db"]:+.1f} dB' for row in report['speakers']]
    lines += [f'{item["code"]}: {item["message"]}' for item in report['findings']]
    lines += [f'  -> {item["message"]}' for item in report['recommendations']]
    lines += [f'Trim {protection["trim_db"]:.2f} dB, limiter {protection["limiter_dbfs"]:g} dBFS, '
              f'dsp_linter {report["lint"]["verdict"]}', report['safety_note']]
    return '\n'.join(lines)


def _parser():
    parser = argparse.ArgumentParser(prog='python3 -m garage_audio.speaker_impedance_wiring_engine', allow_abbrev=False,
                                     description='Judge the speakers wired to one amplifier channel. Read-only.',
                                     epilog='Exit status: 0 for a report, with or without flags; 2 if refused.')
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--preset', metavar='NAME', help='a built-in setup')
    source.add_argument('--input', metavar='PATH', help='a JSON file with a setup')
    source.add_argument('--list-presets', action='store_true', help='list the built-in setups')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print a CamillaDSP configuration')
    return parser


def main(argv=None):
    """Print a report. 0 also with flags, 2 for anything invalid or unsafe."""
    parser = _parser()
    options = parser.parse_args(argv)
    if options.list_presets and options.emit_yaml:
        parser.error('--emit-yaml needs --preset or --input')
    try:
        if options.list_presets:
            rows = list_presets()
            text = json.dumps({'presets': rows}, indent=2) if options.json else '\n'.join(
                f'{row["name"]}\n    {row["label"]}' for row in rows)
        else:
            setup = _read(options.input) if options.preset is None else get_preset(options.preset)
            if options.emit_yaml:
                text = emit_yaml(setup).rstrip('\n')
            else:
                report = analyze(setup)
                text = json.dumps(report, indent=2, allow_nan=False) if options.json else _report_text(report)
    except SpeakerImpedanceWiringError as error:
        if options.json:
            print(json.dumps({'error': {'code': error.code, 'message': error.message}}, indent=2))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    print(text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
