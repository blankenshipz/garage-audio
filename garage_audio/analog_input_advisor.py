"""Analog input, phono preamp and USB ADC headroom advisor (stdlib only).

``plan_phono_stage(spec)`` works out the gain, the loading, the overload margin and the rumble filter of a turntable.
``evaluate_adc_headroom(spec)`` checks the level of a source against the clip point and the noise floor of an ADC.
``evaluate_ground_loop_and_hum(spec)`` scores the hum risk of a cable run and lists what helps.
``audit_analog_input_plan(spec)`` runs these three on one whole plan and never raises.

Every function takes one dict. ``None`` stands for a value that is not given, and an unknown field is refused.

Levels:

* dBV = 20 log10(Vrms) and dBu = 20 log10(Vrms / 0.7745966692414834).
* The line standards are taken as consumer -10 dBV = 0.3162 Vrms and pro +4 dBu = 1.228 Vrms.

Phono stage:

* Ideal gain = 20 log10(target Vrms / (output in mV / 1000)), with the output of the cartridge at 1 kHz and 5 cm/s.
* Nominal output = output of the cartridge * 10^(gain / 20). More than 6 dB away from the target warns.
* Overload margin = 20 log10(overload in mV / output in mV). Below 12 dB fails, and from 12 to below 18 dB warns.
  The overload limit has to be the one of the input in use: a moving-coil input overloads much earlier.
* Capacitive load of a moving magnet (MM) = tonearm cable + preamp input. Outside of the recommended range warns. A
  recommendation of one number counts as that number +-25 %. It is not judged for moving coils (MC).
* Resistive load = 47000 ohm for MM and high-output MC. For low-output MC it is the larger of 100 ohm and 10 * the coil
  impedance, rounded up to a multiple of 10 ohm, and 100 ohm with a warning if the coil impedance is not known.
* A subsonic high-pass at 18 to 20 Hz is always recommended. With a ported subwoofer, which does not control its cone
  below the tuning, a filter that is not stated to be there warns here and fails in the audit.

ADC headroom:

* Effective input = source in dBu + preamp gain - pad. Nominal dBFS = effective input - the maximum input of the ADC.
* Peak dBFS = nominal + crest. Headroom = -peak. ``adc_max_input_dbu`` is the level of a sine at 0 dBFS.
* Above -1 dBFS the peak fails, and above -3 dBFS it warns. A nominal level below -30 dBFS warns.
* SNR above the noise floor of the ADC = max(0, dynamic range + nominal dBFS). It leaves the noise of the source, the
  preamp and the room out, so the real one is lower.
* Change to the target = target nominal - nominal dBFS. The recommended change stops where the peak reaches -3 dBFS,
  because a target of -18 dBFS and a crest of 18 dB would clip. It is rounded down to 0.1 dB. To get quieter, the gain
  goes down to 0 dB before a pad is added; to get louder, the pad goes before gain is added.

Hum risk score, the sum of:

* 2 for an unbalanced cable and 0 for a balanced one;
* 1 for more than 3 m, or 2 for more than 7 m;
* 2 for equipment on separate outlets;
* 2 for a phono run without a ground wire, or if that is not known;
* 2 for dimmers, fluorescent ballasts, compressors or motors nearby.

0 to 2 is ``low`` (pass), 3 to 5 is ``moderate`` (warn) and 6 or more is ``high`` (fail). This is a planning score and
no measurement. In the audit a high hum risk only warns, since hum spoils the sound but does not damage a speaker.

Computed values are judged as reported, rounded to 6 decimals, so that a rounding error of the arithmetic does not
decide.

What it cannot know: how hot a record is cut, the tolerance of a cartridge, the overload of a line stage before the
pad, the true capacitance of a cable, and the wiring of the building.

Read-only: nothing here opens a device, records, plays or applies a setting. The values are taken as stated.
"""
import json
import math

SCHEMA_VERSION = 1
DBU_REFERENCE_VRMS = 0.7745966692414834
LINE_STANDARDS_VRMS = {'consumer_minus10dbv': 0.3162, 'pro_plus4dbu': 1.228}
SOURCE_STANDARDS_VRMS = {**LINE_STANDARDS_VRMS, 'aux_1vrms': 1.0, 'aux_2vrms': 2.0}

# The smallest and the largest value of each number, both allowed.
PHONO_LIMITS = {
    'output_mv_at_5cms': (0.01, 50.0), 'coil_impedance_ohm': (0.1, 5000.0), 'recommended_load_pf': (1.0, 2000.0),
    'tonearm_cable_pf': (0.0, 2000.0), 'preamp_input_pf': (0.0, 2000.0), 'preamp_gain_db': (0.0, 100.0),
    'preamp_overload_mv_1khz': (0.01, 10000.0)}
ADC_LIMITS = {
    'source_nominal_vrms': (0.0001, 100.0), 'source_peak_crest_db': (0.0, 40.0), 'adc_max_input_dbu': (-20.0, 40.0),
    'adc_dynamic_range_db': (40.0, 150.0), 'input_pad_db': (0.0, 120.0), 'preamp_gain_db': (-60.0, 120.0),
    'target_nominal_dbfs': (-40.0, -6.0)}
HUM_LIMITS = {'cable_length_m': (0.01, 200.0)}
MAINS_HZ = (50, 60)

# Phono stage.
CARTRIDGE_TYPES = ('mm', 'mc_low', 'mc_high')
DEFAULT_LINE_STANDARD = 'consumer_minus10dbv'
DEFAULT_TONEARM_CABLE_PF, DEFAULT_PREAMP_INPUT_PF = 100.0, 100.0
MAX_GAIN_DEVIATION_DB = 6.0
MIN_OVERLOAD_MARGIN_DB, TARGET_OVERLOAD_MARGIN_DB = 12.0, 18.0
SINGLE_LOAD_TOLERANCE = 0.25
STANDARD_LOAD_OHM, DEFAULT_MC_LOAD_OHM, MC_LOAD_FACTOR = 47000, 100, 10
SUBSONIC_FILTER_HZ = (18, 20)

# ADC headroom.
DEFAULT_CREST_DB, DEFAULT_ADC_MAX_INPUT_DBU, DEFAULT_ADC_DYNAMIC_RANGE_DB = 18.0, 18.0, 110.0
DEFAULT_PAD_DB, DEFAULT_GAIN_DB, DEFAULT_TARGET_NOMINAL_DBFS = 0.0, 0.0, -18.0
MAX_PEAK_DBFS, TARGET_PEAK_DBFS, MIN_NOMINAL_DBFS = -1.0, -3.0, -30.0

# Hum.
CONNECTION_TYPES = ('unbalanced_rca', 'balanced_trs', 'balanced_xlr')
DEFAULT_MAINS_HZ = 60
LONG_CABLE_M, VERY_LONG_CABLE_M, MAX_PHONO_CABLE_M = 3.0, 7.0, 1.5
HUM_POINTS = {'unbalanced': 2, 'long_cable': 1, 'very_long_cable': 2, 'separate_outlets': 2,
              'missing_phono_ground': 2, 'shop_emi': 2}
MODERATE_HUM_SCORE, HIGH_HUM_SCORE = 3, 6

MAX_DEPTH, MAX_KEY, MAX_INT_BITS, MAX_TEXT = 12, 64, 64, 10000
MAX_INPUT_NODES, MAX_BYTES = 1000, 1024 * 1024
MAX_LISTED = 5                              # unknown fields of an audit

AUDIT_CHECKS = ('structure', 'phono', 'adc', 'hum', 'subsonic_filter')
SAFETY_NOTE = ('Read-only: nothing was changed. This judges stated values and is no measurement. Turn the amplifiers '
               'off before you plug or unplug a cable or a phono ground wire, start again at a low volume, and never '
               'disconnect the safety ground of a power cord to cure hum.')


class AnalogInputAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of an AnalogInputAdvisorError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _walk(root, name):
    """Refuses what is too large, too deep, endless or not plain JSON."""
    seen, stack = 0, [(name, root, 1)]
    while stack:
        path, value, depth = stack.pop()
        seen += 1
        if type(value) in (dict, list, tuple):
            if depth > MAX_DEPTH:
                raise AnalogInputAdvisorError(f'{name}: is nested deeper than {MAX_DEPTH} levels', 'too_large')
            if seen + len(stack) + len(value) > MAX_INPUT_NODES:
                raise AnalogInputAdvisorError(f'{name}: has more than {MAX_INPUT_NODES} values', 'too_large')
            if type(value) is dict:
                for field, item in value.items():
                    if type(field) is not str or len(field) > MAX_KEY or not field.isprintable():
                        raise AnalogInputAdvisorError(f'{name}: has a field name that is no short text')
                    stack.append((f'{path}.{field}', item, depth + 1))
            else:
                stack.extend((f'{path}[{index}]', item, depth + 1) for index, item in enumerate(value))
        elif type(value) is str:
            if len(value) > MAX_TEXT:
                raise AnalogInputAdvisorError(f'{name}: has a text of more than {MAX_TEXT} characters', 'too_large')
        elif type(value) is float:
            if not math.isfinite(value):
                raise AnalogInputAdvisorError(f'{path}: is a NaN or an infinity')
        elif type(value) is int:
            if value.bit_length() > MAX_INT_BITS:
                raise AnalogInputAdvisorError(f'{path}: is a number of more than {MAX_INT_BITS} bits', 'too_large')
        elif value is not None and type(value) is not bool:
            raise AnalogInputAdvisorError(f'{path}: is not plain JSON')
    if len(json.dumps(root)) > MAX_BYTES:   # the walk has bounded the work; the output is ASCII
        raise AnalogInputAdvisorError(f'{name}: is larger than {MAX_BYTES} bytes', 'too_large')


def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise AnalogInputAdvisorError(f'{field}: must be a number from {limits[0]:.10g} to {limits[1]:.10g}{unit}')
    return float(value) + 0.0  # no -0.0


def _flag(value, field):
    if type(value) is not bool:
        raise AnalogInputAdvisorError(f'{field}: must be true or false')
    return value


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise AnalogInputAdvisorError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _object(value, field, allowed):
    """The given values of a dict. None stands for a value that is not known; an unknown name is refused."""
    _walk(value, field)
    if type(value) is not dict:
        raise AnalogInputAdvisorError(f'{field}: must be an object')
    for key in value:
        if key not in allowed:
            raise AnalogInputAdvisorError(f"{field}.{key[:40]}: unknown field; allowed: {', '.join(allowed)}",
                                          'unknown_field')
    return {key: item for key, item in value.items() if item is not None}


def _required(given, name, field='spec'):
    if name not in given:
        raise AnalogInputAdvisorError(f'{field}.{name}: is required', 'missing_field')
    return given[name]


def _optional_number(given, name, default, limits, unit=''):
    """The number, the default, or None if there is neither."""
    value = given.get(name, default)
    return None if value is None else _number(value, f'spec.{name}', limits[name], unit)


def _optional_flag(given, name, default):
    value = given.get(name, default)
    return None if value is None else _flag(value, f'spec.{name}')


# ---- numbers and reports -------------------------------------------------------------------------
def _tidy(value, digits=6):
    return round(value, digits) + 0.0  # no -0.0


def _cut(value, up=False):
    """The number for a message, cut and not rounded: 17.999 must not read as 18.00, nor with ``up`` -0.999 as -1.00."""
    scaled = _tidy(value * 100)             # 1.15 * 100 is just below 115
    return f'{(math.ceil(scaled) if up else math.floor(scaled)) / 100 + 0.0:.2f}'


def _db(ratio):
    return 20 * math.log10(ratio)


def _dbu(vrms):
    return _db(vrms / DBU_REFERENCE_VRMS)


class _Findings:
    """The checks of one report."""

    def __init__(self):
        self.checks, self.issues, self.recommendations = [], [], []

    def add(self, name, found, message):
        """One check. ``found`` lists its troubles as (status, message, recommendation); ``message`` is for none."""
        status = 'fail' if any(item[0] == 'fail' for item in found) else 'warn' if found else 'pass'
        self.checks.append({'name': name, 'status': status,
                            'message': ' '.join(item[1] for item in found) or message})
        for level, text, advice in found:
            self.issues.append({'check': name, 'severity': level, 'message': text, 'recommendation': advice})
            self.advise(advice)

    def judge(self, name, level, message, advice=None):
        """One check with one message, whatever its status is."""
        self.add(name, [] if level == 'pass' else [(level, message, advice)], message)

    def advise(self, advice):
        if advice and advice not in self.recommendations:
            self.recommendations.append(advice)

    def skip(self, name, message):
        self.checks.append({'name': name, 'status': 'skipped', 'message': message})

    def texts(self, level):
        return [issue['message'] for issue in self.issues if issue['severity'] == level]

    def status(self):
        return 'fail' if self.texts('fail') else 'warn' if self.issues else 'pass'


def _report(kind, findings, verdict=None, **parts):
    status = findings.status()
    return {'schema_version': SCHEMA_VERSION, 'kind': kind, 'applied': False, 'live_sound_changed': False,
            'ok': status != 'fail', 'status': status, 'verdict': verdict or status, **parts,
            'checks': findings.checks, 'issues': findings.issues, 'recommendations': findings.recommendations,
            'warnings': findings.texts('warn'), 'violations': findings.texts('fail'), 'safety_note': SAFETY_NOTE}


# ---- phono stage ---------------------------------------------------------------------------------
_PHONO_FIELDS = ('cartridge_type', 'output_mv_at_5cms', 'target_line_standard', 'coil_impedance_ohm',
                 'recommended_load_pf', 'tonearm_cable_pf', 'preamp_input_pf', 'preamp_gain_db',
                 'preamp_overload_mv_1khz', 'has_ported_sub', 'has_subsonic_filter')
_FILTER_ADVICE = (f'Use a subsonic (rumble) high-pass at {SUBSONIC_FILTER_HZ[0]} to {SUBSONIC_FILTER_HZ[1]} Hz, in the '
                  'phono preamp or in the DSP before the subwoofer, so that warped records and rumble do not move the '
                  'woofer cones.')


def _load_range(value):
    """The recommended capacitance as given: None, a number or [min, max]."""
    field, limits = 'spec.recommended_load_pf', PHONO_LIMITS['recommended_load_pf']
    if type(value) not in (list, tuple):
        return None if value is None else _number(value, field, limits, ' pF or [min, max]')
    if len(value) != 2:
        raise AnalogInputAdvisorError(f'{field}: must be a number or [min, max]')
    low, high = (_number(item, f'{field}[{index}]', limits, ' pF') for index, item in enumerate(value))
    if low > high:
        raise AnalogInputAdvisorError(f'{field}: the minimum must not be above the maximum')
    return [low, high]


def _phono_inputs(spec):
    """The validated spec with every field; giving it to the function again changes nothing."""
    given = _object(spec, 'spec', _PHONO_FIELDS)
    return {
        'cartridge_type': _choice(_required(given, 'cartridge_type'), 'spec.cartridge_type', CARTRIDGE_TYPES),
        'output_mv_at_5cms': _number(_required(given, 'output_mv_at_5cms'), 'spec.output_mv_at_5cms',
                                     PHONO_LIMITS['output_mv_at_5cms'], ' mV'),
        'target_line_standard': _choice(given.get('target_line_standard', DEFAULT_LINE_STANDARD),
                                        'spec.target_line_standard', tuple(LINE_STANDARDS_VRMS)),
        'coil_impedance_ohm': _optional_number(given, 'coil_impedance_ohm', None, PHONO_LIMITS, ' ohm'),
        'recommended_load_pf': _load_range(given.get('recommended_load_pf')),
        'tonearm_cable_pf': _optional_number(given, 'tonearm_cable_pf', DEFAULT_TONEARM_CABLE_PF, PHONO_LIMITS, ' pF'),
        'preamp_input_pf': _optional_number(given, 'preamp_input_pf', DEFAULT_PREAMP_INPUT_PF, PHONO_LIMITS, ' pF'),
        'preamp_gain_db': _optional_number(given, 'preamp_gain_db', None, PHONO_LIMITS, ' dB'),
        'preamp_overload_mv_1khz': _optional_number(given, 'preamp_overload_mv_1khz', None, PHONO_LIMITS, ' mV'),
        'has_ported_sub': _optional_flag(given, 'has_ported_sub', False),
        'has_subsonic_filter': _optional_flag(given, 'has_subsonic_filter', None)}


def _judge_gain(findings, deviation, ideal, standard):
    if deviation is None:
        findings.skip('gain', f'No preamp gain is given; {ideal:.2f} dB would reach {standard}.')
        return
    message = (f'The nominal output is {_cut(abs(deviation), up=True)} dB {"below" if deviation < 0 else "above"} '
               f'{standard}')
    if abs(deviation) > MAX_GAIN_DEVIATION_DB:
        findings.judge('gain', 'warn', f'{message}; at most {MAX_GAIN_DEVIATION_DB:g} dB is recommended.',
                       f'Set the phono preamp to a gain of about {ideal:.1f} dB, or as close as its switches allow.')
    else:
        findings.judge('gain', 'pass', message + '.')


def _judge_overload(findings, margin):
    if margin is None:
        findings.skip('overload_margin', 'No overload limit of the preamp is given, so the margin is not known.')
        return
    message = f'The phono input overloads {_cut(margin)} dB above the nominal output of the cartridge'
    if margin < MIN_OVERLOAD_MARGIN_DB:
        level, message = 'fail', f'{message}, less than the minimum of {MIN_OVERLOAD_MARGIN_DB:g} dB.'
    elif margin < TARGET_OVERLOAD_MARGIN_DB:
        level, message = 'warn', f'{message}; at least {TARGET_OVERLOAD_MARGIN_DB:g} dB is recommended.'
    else:
        level, message = 'pass', message + '.'
    findings.judge('overload_margin', level, message,
                   'Use a phono input with a higher overload limit, a lower gain setting of the preamp if that raises '
                   'its limit, or a cartridge with a lower output. Turning down the level after the preamp does not '
                   'help.')


def _judge_capacitance(findings, cartridge, total, wanted):
    """Returns the recommended range as (min, max), or (None, None)."""
    if cartridge != 'mm':
        findings.skip('capacitive_load', 'The capacitance matters for MM cartridges; it is not judged for MC.')
        return None, None
    if wanted is None:
        findings.skip('capacitive_load', f'The load is {total:.10g} pF; no recommendation of the cartridge maker is '
                                         'given to compare it with.')
        findings.advise('Look up the recommended load capacitance of the cartridge, often 100 to 300 pF, and compare '
                        'it with the cable plus the preamp input.')
        return None, None
    low, high = wanted if isinstance(wanted, list) else (_tidy(wanted * (1 - SINGLE_LOAD_TOLERANCE)),
                                                         _tidy(wanted * (1 + SINGLE_LOAD_TOLERANCE)))
    message = f'The load of {total:.10g} pF is'
    if total > high:
        findings.judge('capacitive_load', 'warn', f'{message} above the recommended {low:.10g} to {high:.10g} pF, '
                       'which moves the treble resonance down and makes the upper treble uneven.',
                       'Use a shorter or low-capacitance tonearm cable, or a lower capacitance setting of the preamp.')
    elif total < low:
        findings.judge('capacitive_load', 'warn', f'{message} below the recommended {low:.10g} to {high:.10g} pF, '
                       'which can dull the upper midrange.',
                       'Add capacitance with the setting or the loading plugs of the preamp.')
    else:
        findings.judge('capacitive_load', 'pass', f'{message} within the recommended {low:.10g} to {high:.10g} pF.')
    return low, high


def _judge_resistance(findings, cartridge, coil):
    """Returns the recommended load in ohm."""
    if cartridge != 'mc_low':
        findings.judge('resistive_load', 'pass', f'The standard load of {STANDARD_LOAD_OHM} ohm is right.')
        return STANDARD_LOAD_OHM
    if coil is None:
        findings.judge('resistive_load', 'warn', 'The coil impedance of the low-output MC is not known, so '
                       f'{DEFAULT_MC_LOAD_OHM} ohm is only a usual starting point.',
                       f'Look up the coil impedance of the cartridge and use a load of at least {MC_LOAD_FACTOR} times '
                       'that.')
        return DEFAULT_MC_LOAD_OHM
    load = max(DEFAULT_MC_LOAD_OHM, math.ceil(_tidy(MC_LOAD_FACTOR * coil / 10)) * 10)
    findings.judge('resistive_load', 'pass', f'A load of {load} ohm is at least {MC_LOAD_FACTOR} times the coil '
                                             f'impedance of {coil:.10g} ohm.')
    findings.advise(f'Set the load of the MC input to about {load} ohm.')
    return load


def plan_phono_stage(spec):
    """plan_phono_stage(spec: dict) -> dict: gain, loading, overload margin and rumble filter of a turntable.

    Required are ``cartridge_type`` (``mm``, ``mc_low`` or ``mc_high``) and ``output_mv_at_5cms``.

    Optional:

    * ``target_line_standard``: ``consumer_minus10dbv`` (the default) or ``pro_plus4dbu``.
    * ``coil_impedance_ohm``: used for ``mc_low``.
    * ``recommended_load_pf``: a number, taken as +-25 %, or [min, max]; used for ``mm``.
    * ``tonearm_cable_pf`` (100) and ``preamp_input_pf`` (100).
    * ``preamp_gain_db`` and ``preamp_overload_mv_1khz``: the checks that need them are ``skipped`` without them.
    * ``has_ported_sub`` (false) and ``has_subsonic_filter`` (not known). A ported subwoofer warns unless the latter is
      true.

    Only an overload margin below 12 dB fails.
    """
    inputs, findings = _phono_inputs(spec), _Findings()
    cartridge, output_mv, standard, coil, wanted, cable, preamp, gain, overload, ported, filtered = inputs.values()
    target = LINE_STANDARDS_VRMS[standard]
    ideal = _db(target / (output_mv / 1000))
    nominal = None if gain is None else output_mv / 1000 * 10 ** (gain / 20)
    deviation = None if gain is None else _tidy(gain - ideal)
    margin = None if overload is None else _tidy(_db(overload / output_mv))
    capacitance = _tidy(cable + preamp) if cartridge == 'mm' else None

    _judge_gain(findings, deviation, ideal, standard)
    _judge_overload(findings, margin)
    low, high = _judge_capacitance(findings, cartridge, capacitance, wanted)
    load = _judge_resistance(findings, cartridge, coil)
    if filtered:
        findings.judge('subsonic_filter', 'pass', 'A subsonic filter is in place.')
    elif ported:
        findings.judge('subsonic_filter', 'warn', 'A ported subwoofer does not control its cone below the tuning, and '
                       'no subsonic filter is stated: a warped record can drive the woofer past its excursion limit.',
                       _FILTER_ADVICE)
    else:
        findings.judge('subsonic_filter', 'pass', 'No subsonic filter is stated; one is recommended for every '
                                                  'turntable.')
        findings.advise(_FILTER_ADVICE)

    return _report(
        'phono_stage', findings, target_vrms=target, target_dbu=_tidy(_dbu(target)), target_dbv=_tidy(_db(target)),
        ideal_gain_db=_tidy(ideal), nominal_output_vrms=None if nominal is None else _tidy(nominal, 9),
        nominal_output_dbu=None if nominal is None else _tidy(_dbu(nominal)),
        nominal_output_dbv=None if nominal is None else _tidy(_db(nominal)), gain_deviation_db=deviation,
        overload_margin_db=margin, total_capacitance_pf=capacitance, recommended_min_pf=low, recommended_max_pf=high,
        recommended_load_ohm=load, subsonic_filter_hz=list(SUBSONIC_FILTER_HZ),
        subsonic_filter_priority='critical' if ported else 'recommended', inputs=inputs)


# ---- ADC headroom --------------------------------------------------------------------------------
_ADC_FIELDS = ('source_nominal_vrms', 'source_standard', 'source_peak_crest_db', 'adc_max_input_dbu',
               'adc_dynamic_range_db', 'input_pad_db', 'preamp_gain_db', 'target_nominal_dbfs')


def _adc_inputs(spec):
    """The validated spec with every field; giving it to the function again changes nothing."""
    given = _object(spec, 'spec', _ADC_FIELDS)
    if 'source_nominal_vrms' in given and 'source_standard' in given:
        raise AnalogInputAdvisorError('spec: give either source_nominal_vrms or source_standard, not both')
    if 'source_nominal_vrms' not in given and 'source_standard' not in given:
        raise AnalogInputAdvisorError('spec: source_nominal_vrms or source_standard is required', 'missing_field')
    return {
        'source_nominal_vrms': _optional_number(given, 'source_nominal_vrms', None, ADC_LIMITS, ' Vrms'),
        'source_standard': None if 'source_standard' not in given else _choice(
            given['source_standard'], 'spec.source_standard', tuple(SOURCE_STANDARDS_VRMS)),
        'source_peak_crest_db': _optional_number(given, 'source_peak_crest_db', DEFAULT_CREST_DB, ADC_LIMITS, ' dB'),
        'adc_max_input_dbu': _optional_number(given, 'adc_max_input_dbu', DEFAULT_ADC_MAX_INPUT_DBU, ADC_LIMITS,
                                              ' dBu'),
        'adc_dynamic_range_db': _optional_number(given, 'adc_dynamic_range_db', DEFAULT_ADC_DYNAMIC_RANGE_DB,
                                                 ADC_LIMITS, ' dB'),
        'input_pad_db': _optional_number(given, 'input_pad_db', DEFAULT_PAD_DB, ADC_LIMITS, ' dB'),
        'preamp_gain_db': _optional_number(given, 'preamp_gain_db', DEFAULT_GAIN_DB, ADC_LIMITS, ' dB'),
        'target_nominal_dbfs': _optional_number(given, 'target_nominal_dbfs', DEFAULT_TARGET_NOMINAL_DBFS, ADC_LIMITS,
                                                ' dBFS')}


def _adjust(change, gain, pad):
    """(steps, new gain, new pad) for a change of the level; see the rules at the top."""
    if change < 0:
        by_gain = max(change, -max(gain, 0.0))
        by_level = [('gain', by_gain), ('pad', by_gain - change)]
    else:
        by_pad = min(change, pad)
        by_level = [('pad', -by_pad), ('gain', change - by_pad)]
    steps = [{'control': control, 'change_db': _tidy(by)} for control, by in by_level if _tidy(by)]
    moved = {step['control']: step['change_db'] for step in steps}
    return steps, _tidy(gain + moved.get('gain', 0.0)), _tidy(pad + moved.get('pad', 0.0))


def evaluate_adc_headroom(spec):
    """evaluate_adc_headroom(spec: dict) -> dict: whether a source fits between the clip point and the noise of an ADC.

    Exactly one of ``source_nominal_vrms`` and ``source_standard`` (``consumer_minus10dbv``, ``pro_plus4dbu``,
    ``aux_1vrms`` or ``aux_2vrms``) is required.

    Optional are ``source_peak_crest_db`` (18; the peaks above the nominal level), ``adc_max_input_dbu`` (18),
    ``adc_dynamic_range_db`` (110), ``input_pad_db`` (0; an attenuation is positive), ``preamp_gain_db`` (0) and
    ``target_nominal_dbfs`` (-18).

    A peak above -1 dBFS fails. A peak above -3 dBFS or a nominal level below -30 dBFS warns. ``change_to_target_db``
    is the plain distance to the target. ``recommended_change_db`` is what to do: it keeps the peaks at or below
    -3 dBFS, and ``target_limited_by_peaks`` says that it stops short of the target for that reason.
    """
    inputs, findings = _adc_inputs(spec), _Findings()
    vrms, standard, crest, maximum, dynamic, pad, gain, target = inputs.values()
    source_vrms = SOURCE_STANDARDS_VRMS[standard] if vrms is None else vrms
    source = _dbu(source_vrms)
    effective = source + gain - pad
    nominal = _tidy(effective - maximum)
    peak = _tidy(nominal + crest)
    safe = _tidy(min(target, TARGET_PEAK_DBFS - crest))
    change = math.floor(_tidy((safe - nominal) * 10)) / 10 + 0.0
    steps, new_gain, new_pad = _adjust(change, gain, pad)

    advice = None
    if steps:
        names = {'gain': 'preamp gain', 'pad': 'pad'}
        advice = ' and '.join(
            f"{'raise' if step['change_db'] > 0 else 'lower'} the {names[step['control']]} by "
            f"{abs(step['change_db']):.1f} dB" for step in steps)
        advice = (f'{advice[0].upper()}{advice[1:]}, to {new_gain:.1f} dB of gain and {new_pad:.1f} dB of pad. That '
                  f'gives a nominal level of about {nominal + change:.1f} dBFS and peaks of about {peak + change:.1f} '
                  'dBFS.')
    message = f'The peaks reach {_cut(peak, up=True)} dBFS'
    if peak > MAX_PEAK_DBFS:
        level, message = 'fail', f'{message}, above the maximum of {MAX_PEAK_DBFS:g} dBFS: the ADC can clip.'
    elif peak > TARGET_PEAK_DBFS:
        level, message = 'warn', f'{message}; at most {TARGET_PEAK_DBFS:g} dBFS is recommended.'
    else:
        level, message = 'pass', message + '.'
    findings.judge('clip_risk', level, message, advice)
    message = f'The nominal level is {_cut(nominal)} dBFS'
    if nominal < MIN_NOMINAL_DBFS:
        findings.judge('nominal_level', 'warn', f'{message}, below {MIN_NOMINAL_DBFS:g} dBFS: noise gets louder with '
                       'the music.', advice if change > 0 else 'Keep the level: the stated peaks need this headroom. '
                       'An ADC with a larger dynamic range lowers the noise.')
    else:
        findings.judge('nominal_level', 'pass', message + '.')
    if abs(change) >= 1:                    # less is not worth touching a level that passes
        findings.advise(advice)

    return _report(
        'adc_headroom', findings, source_vrms=source_vrms, source_dbu=_tidy(source),
        effective_input_dbu=_tidy(effective), nominal_dbfs=nominal, peak_dbfs=peak, headroom_db=_tidy(-peak),
        estimated_snr_db=_tidy(max(0.0, dynamic + nominal)), change_to_target_db=_tidy(target - nominal),
        recommended_change_db=change, target_limited_by_peaks=safe < target, adjustments=steps,
        recommended_preamp_gain_db=new_gain, recommended_input_pad_db=new_pad, inputs=inputs)


# ---- ground loop and hum -------------------------------------------------------------------------
_HUM_FIELDS = ('connection_type', 'cable_length_m', 'separate_ac_outlets', 'has_phono_ground_wire', 'is_phono_run',
               'near_shop_emi', 'mains_hz')


def _hum_inputs(spec):
    """The validated spec with every field; giving it to the function again changes nothing."""
    given = _object(spec, 'spec', _HUM_FIELDS)
    mains = given.get('mains_hz', DEFAULT_MAINS_HZ)
    if type(mains) is not int or mains not in MAINS_HZ:
        raise AnalogInputAdvisorError(f"spec.mains_hz: must be one of {', '.join(map(str, MAINS_HZ))}")
    return {
        'connection_type': _choice(_required(given, 'connection_type'), 'spec.connection_type', CONNECTION_TYPES),
        'cable_length_m': _number(_required(given, 'cable_length_m'), 'spec.cable_length_m',
                                  HUM_LIMITS['cable_length_m'], ' m'),
        'separate_ac_outlets': _flag(_required(given, 'separate_ac_outlets'), 'spec.separate_ac_outlets'),
        'has_phono_ground_wire': _optional_flag(given, 'has_phono_ground_wire', None),
        'is_phono_run': _optional_flag(given, 'is_phono_run', False),
        'near_shop_emi': _optional_flag(given, 'near_shop_emi', False), 'mains_hz': mains}


def evaluate_ground_loop_and_hum(spec):
    """evaluate_ground_loop_and_hum(spec: dict) -> dict: the hum risk of a cable run and what helps.

    Required are ``connection_type`` (``unbalanced_rca``, ``balanced_trs`` or ``balanced_xlr``), ``cable_length_m`` and
    ``separate_ac_outlets``. Optional are ``is_phono_run`` (false), ``has_phono_ground_wire``, ``near_shop_emi`` (false)
    and ``mains_hz`` (60, or 50). The ground wire only matters for a phono run, and one that is not stated counts as
    missing.

    ``verdict`` is ``low``, ``moderate`` or ``high`` here, and ``status`` is the matching ``pass``, ``warn`` or
    ``fail``. ``score_factors`` lists what the score is made of.
    """
    inputs, findings = _hum_inputs(spec), _Findings()
    connection, length, separate, grounded, phono, emi, mains = inputs.values()
    unbalanced = connection == 'unbalanced_rca'
    ungrounded = phono and not grounded
    factors = [name for name, present in (
        ('unbalanced', unbalanced), ('long_cable', LONG_CABLE_M < length <= VERY_LONG_CABLE_M),
        ('very_long_cable', length > VERY_LONG_CABLE_M), ('separate_outlets', separate),
        ('missing_phono_ground', ungrounded), ('shop_emi', emi)) if present]
    score = sum(HUM_POINTS[name] for name in factors)
    verdict, level = (('high', 'fail') if score >= HIGH_HUM_SCORE else
                      ('moderate', 'warn') if score >= MODERATE_HUM_SCORE else ('low', 'pass'))

    mitigations = [text for text, wanted in (
        ('Connect the ground wire of the turntable to the ground post of the phono preamp.', ungrounded),
        ('Feed the source, the preamp and the audio interface from one circuit and one outlet strip, so that all '
         'grounds meet at one point (star grounding). Check that the strip can carry the load.', separate),
        (f'Keep the phono cable shorter than {MAX_PHONO_CABLE_M:g} m: put the phono preamp next to the turntable and '
         'run line level from there.', phono and length >= MAX_PHONO_CABLE_M),
        ('Use an isolation transformer with a ground lift or a balanced DI box for the long unbalanced run, at line '
         'level and not between the cartridge and the preamp.', unbalanced and length > LONG_CABLE_M),
        ('Use balanced connections if both devices have them, or a line isolation transformer.',
         unbalanced and separate and length <= LONG_CABLE_M),
        ('Keep the cable and the preamp away from dimmers, fluorescent ballasts, compressors and motors, and feed '
         'those from another circuit.', emi),
        ('Keep signal cables away from power cords, and cross them at 90 degrees where they have to meet.', True),
    ) if wanted]
    findings.judge('hum_risk', level, f'The hum risk is {verdict}, with a score of {score}'
                   + (f" from {', '.join(factors)}." if factors else '.'), mitigations[0])
    for text in mitigations:
        findings.advise(text)

    return _report(
        'ground_loop_and_hum', findings, verdict, risk_score=score,
        score_factors=[{'factor': name, 'points': HUM_POINTS[name]} for name in factors], hum_fundamental_hz=mains,
        hum_harmonics_hz=[2 * mains, 3 * mains], mitigations=mitigations, inputs=inputs)


# ---- audit ---------------------------------------------------------------------------------------
_SECTIONS = {'phono': plan_phono_stage, 'adc': evaluate_adc_headroom, 'hum': evaluate_ground_loop_and_hum}
_AUDIT_FLAGS = ('has_subsonic_filter', 'source_is_vinyl')
_FIX_INPUTS = 'Correct the inputs and run the audit again; do not rely on this plan until then.'


def _reason(error):
    """What to say about an exception. An unexpected one may hold anything, so only its type is named."""
    return (error.message if isinstance(error, AnalogInputAdvisorError)
            else f'could not be evaluated ({type(error).__name__})')


def _audit_top(spec, findings):
    """The given sections and flags. What is wrong with the top level is reported, and the rest is still judged."""
    if type(spec) is not dict:
        raise AnalogInputAdvisorError('the plan: must be an object')
    allowed, troubles = (*_SECTIONS, *_AUDIT_FLAGS), []
    unknown = [key for key in spec if type(key) is not str or key not in allowed]
    for key in unknown[:MAX_LISTED]:
        name = key[:40] if type(key) is str and key.isprintable() else 'a field name that is no short text'
        troubles.append(f"{name}: unknown field; allowed: {', '.join(allowed)}")
    if len(unknown) > MAX_LISTED:
        troubles.append(f'{len(unknown) - MAX_LISTED} more unknown fields')
    given = {key: spec[key] for key in allowed if spec.get(key) is not None}
    for name in _AUDIT_FLAGS:
        if name in given and type(given[name]) is not bool:
            troubles.append(f'{name}: must be true or false')
            del given[name]
    if not any(name in given for name in _SECTIONS):
        troubles.append(f"the plan: needs at least one of {', '.join(_SECTIONS)}")
    findings.add('structure', [('fail', text, _FIX_INPUTS) for text in troubles], 'The plan can be read.')
    return given


def _audit_section(name, section, findings):
    """The report of one section, or None if it is refused."""
    try:
        report = _SECTIONS[name](section)
        # The filter has its own check. Hum is a nuisance and not a danger, so here it only warns.
        found = [('warn' if name == 'hum' else issue['severity'], f"{name}.{issue['check']}: {issue['message']}",
                  issue['recommendation']) for issue in report['issues'] if issue['check'] != 'subsonic_filter']
    except Exception as error:
        findings.add(name, [('fail', f'{name}: the section is refused: {_reason(error)}', _FIX_INPUTS)], '')
        return None
    findings.add(name, found, f'The {name} section passes.')
    return report


def _audit_filter(given, filtered, phono, findings):
    name = 'subsonic_filter'
    if not given.get('source_is_vinyl', 'phono' in given):
        findings.skip(name, 'The source is not a turntable.')
    elif filtered:
        findings.judge(name, 'pass', 'A subsonic filter is in place.')
    elif phono is None and 'phono' in given:
        findings.skip(name, 'The phono section is refused, so the subwoofer type is not known.')
    elif phono is None:
        findings.judge(name, 'warn', 'The source is a turntable without a stated subsonic filter, and without a phono '
                       'section it is not known if a subwoofer is ported.', _FILTER_ADVICE)
    elif phono['inputs']['has_ported_sub']:
        findings.judge(name, 'fail', 'A turntable feeds a ported subwoofer without a stated subsonic filter: a warped '
                       'record can drive the woofer past its excursion limit.', _FILTER_ADVICE)
    else:
        findings.judge(name, 'pass', 'No subsonic filter is stated and the subwoofer is not ported; a filter is still '
                                     'recommended.')


def _audit(spec, findings, sections):
    given = _audit_top(spec, findings)
    phono = given.get('phono')
    nested = phono.get('has_subsonic_filter') if type(phono) is dict else None
    # The filter can be stated in both places. If they disagree, it counts as missing.
    stated = [value for value in (given.get('has_subsonic_filter'), nested) if value is not None]
    filtered = bool(stated) and all(value is True for value in stated)
    if type(phono) is dict and nested is None and stated:
        given['phono'] = {**phono, 'has_subsonic_filter': filtered}
    for name in _SECTIONS:
        if name in given:
            sections[name] = _audit_section(name, given[name], findings)
        else:
            findings.skip(name, 'This section is not given.')
    _audit_filter(given, filtered, sections['phono'], findings)
    for report in sections.values():
        for advice in report['recommendations'] if report else ():
            findings.advise(advice)


def audit_analog_input_plan(spec):
    """audit_analog_input_plan(spec: dict) -> dict: judge a whole analog input plan; never raises.

    ``spec`` is {``phono``: a spec for plan_phono_stage, ``adc``: one for evaluate_adc_headroom, ``hum``: one for
    evaluate_ground_loop_and_hum, ``has_subsonic_filter``: bool, ``source_is_vinyl``: bool}. At least one of the three
    sections is required. Without ``source_is_vinyl`` the source is a turntable if there is a phono section.

    It fails if a section fails, except for ``hum``, which only warns; if a turntable feeds a ported subwoofer and
    ``has_subsonic_filter`` is not true; and if a section or the plan itself is refused. The filter may be stated in the
    phono section too; if the two disagree, it counts as missing.

    ``sections`` holds the reports of the sections, or None for one that is not given or refused. ``issues`` lists
    every trouble with its severity and advice. The advice for failures comes first in ``recommendations``.
    """
    findings, sections = _Findings(), dict.fromkeys(_SECTIONS)
    try:
        _audit(spec, findings, sections)
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        findings, sections = _Findings(), dict.fromkeys(_SECTIONS)
        findings.add('structure', [('fail', f'The plan is refused: {_reason(error)}', _FIX_INPUTS)], '')
        for name in AUDIT_CHECKS[1:]:
            findings.skip(name, 'Not checked, because the plan could not be read.')
    urgent = [issue['recommendation'] for issue in findings.issues if issue['severity'] == 'fail']
    findings.recommendations = list(dict.fromkeys(
        advice for advice in (*urgent, *findings.recommendations) if advice))
    return _report('analog_input_audit', findings, sections=sections)
