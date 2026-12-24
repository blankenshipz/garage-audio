"""Passive crossover and tweeter protection capacitor advisor (stdlib only).

``size_tweeter_protection_cap`` picks the series capacitor that protects a tweeter behind an active DSP crossover.
``design_passive_network`` works out a passive two-way crossover with L-pad and Zobel network.
``audit_passive_network`` checks a result of these two against its inputs and never raises.

Every function takes one dict. ``None`` stands for a value that is not given, and an unknown field is refused.

Protection capacitor, with the tweeter as a resistance R and the corner fc:

* C in uF = 1e6 / (2 * pi * R * fc). fc is ``target_corner_hz``, or ``cap_corner_ratio`` (0.5) * ``dsp_crossover_hz``.
* The nearest E12 or E24 value by ratio is used, and fc is worked out again from it.
* Level at f: 20 * log10(1 / sqrt(1 + (fc / f)^2)), which is -0.97 dB for fc = f / 2. Phase lead: atan(fc / f).

Passive network, with the impedance R of the driver of each leg and f = ``crossover_hz``:

* ``bw1_6db``: series L = R / (2 pi f) for the woofer, series C = 1 / (2 pi f R) for the tweeter.
* ``bw2_12db``: both legs L = sqrt(2) R / (2 pi f) and C = 1 / (sqrt(2) 2 pi f R).
* ``lr2_12db``: both legs L = R / (pi f) and C = 1 / (4 pi f R).
* L-pad between the filter and the tweeter, k = 10^(cut / 20): series R (k - 1) / k, parallel R / (k - 1). Parallel
  resistor and tweeter together are R / k, so the filter still sees R. Of the power P that goes in, the series resistor
  takes P (k - 1) / k, the parallel one P (k - 1) / k^2 and the tweeter P / k^2, which add up to P.
* Zobel across the woofer: Rz = 1.25 Re, Cz in uF = 1000 * Le in mH / Rz^2. The power in Rz is the highest of a
  full-level sine at any frequency, behind the ideal low-pass:
  P * R / Rz * max(|H(f)|^2 * (f / fz)^2 / (1 + (f / fz)^2)), with fz = 1 / (2 pi Rz Cz).
* Loss in the woofer inductor: 20 * log10(R / (R + DCR)).

Ratings: the peak voltage is sqrt(2 * P * R) for the power P of ``amp_rated_w`` into R. In a network R is the larger of
the two impedances, and P is taken as the power that each leg may get. Capacitors are rated for at least twice the peak
voltage, which also covers the resonance in a filter (up to 1.27 times), and resistors for twice their power.

Not judged: the real impedance curve of a driver, its resonance and level, tolerances, inductor saturation and the
acoustic sum of the drivers. A passive part never replaces the DSP high-pass of a tweeter.

Read-only: nothing here reads a sensor, plays sound, writes a file, uses the network or applies a setting. The values
are taken as stated; the figures are for planning and do not replace a measurement of the finished circuit.
"""
import json
import math

SCHEMA_VERSION = 1
SEVERITIES = ('ok', 'warn', 'action_required')
VERDICTS = {'ok': 'suitable', 'warn': 'improve', 'action_required': 'do_not_use_as_is'}
TOPOLOGIES = ('bw1_6db', 'bw2_12db', 'lr2_12db')
POLARIZED_CAP = 'polarized_electrolytic'
CAP_TYPES = ('polypropylene_film', 'polyester_film', 'non_polarized_electrolytic', POLARIZED_CAP)

# Limits of the input values. A crossover below the tweeter floor is reported, not raised.
IMPEDANCE_OHM, CROSSOVER_HZ, CORNER_HZ = (0.1, 200.0), (0.0, 20_000.0), (1.0, 20_000.0)
CORNER_RATIO, AMP_W, CAP_V = (0.001, 0.999), (0.001, 10_000.0), (1.0, 10_000.0)
ATTENUATION_DB, INDUCTANCE_MH, DCR_OHM = (-40.0, 40.0), (0.001, 100.0), (0.0, 100.0)

# Defaults.
DEFAULT_CORNER_RATIO, DEFAULT_E_SERIES = 0.5, 24

# Standard parts.
E_SERIES = {12: (10, 12, 15, 18, 22, 27, 33, 39, 47, 56, 68, 82),
            24: (10, 11, 12, 13, 15, 16, 18, 20, 22, 24, 27, 30, 33, 36, 39, 43, 47, 51, 56, 62, 68, 75, 82, 91)}
CAP_VOLTAGES_V = (50.0, 63.0, 100.0, 160.0, 250.0, 400.0, 630.0, 1000.0)
RESISTOR_WATTS = (5.0, 10.0, 20.0, 25.0, 50.0, 100.0, 200.0, 300.0)

# Judgements.
TWEETER_FLOOR_HZ = 800.0                    # crossover_advisor.TWEETER_HPF_FLOOR_HZ
VOLTAGE_MARGIN, POWER_MARGIN = 2.0, 2.0
MIN_PASSBAND_DB = -1.0                      # level at the crossover behind the protection capacitor
MAX_CORNER_DIVISOR = 4.0                    # a corner more than 2 octaves below the crossover hardly protects
MIN_INSERTION_DB = -0.5                     # loss in the DC resistance of the woofer inductor
MIN_PAD_CUT_DB = 0.01                       # a smaller cut needs no L-pad
ZOBEL_RATIO = 1.25

RELATIVE_TOLERANCE = 1e-9                   # for a number that went through JSON
MAX_DEPTH, MAX_INPUT_NODES, MAX_NODES, MAX_TEXT, MAX_KEY = 12, 1000, 4000, 8192, 64
MAX_INT_BITS, MAX_BYTES = 64, 1024 * 1024
MAX_LISTED = 5                              # per check

AUDIT_CHECKS = ('structure', 'read_only', 'figures', 'verdict')
SAFETY_NOTE = ('Read-only: nothing was changed and no sound was played. This judges stated values only. Keep the DSP '
               'high-pass of the tweeter active, switch the amplifier off before wiring, and measure the finished '
               'circuit at a low level before normal use.')


class PassiveCrossoverAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a PassiveCrossoverAdvisorError."""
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
                raise PassiveCrossoverAdvisorError(f'{name}: is nested deeper than {MAX_DEPTH} levels',
                                                   'too_large')
            if len(found) + len(stack) + len(value) > max_nodes:
                raise PassiveCrossoverAdvisorError(f'{name}: has more than {max_nodes} values', 'too_large')
            if type(value) is dict:
                for field, item in value.items():
                    if type(field) is not str or len(field) > MAX_KEY or not field.isprintable():
                        raise PassiveCrossoverAdvisorError(f'{name}: has a field name that is no short text')
                    stack.append((f'{path}.{field}', field, item, depth + 1))
            else:
                stack.extend((f'{path}[{index}]', key, item, depth + 1) for index, item in enumerate(value))
        elif type(value) is str:
            if len(value) > MAX_TEXT:
                raise PassiveCrossoverAdvisorError(f'{name}: has a text of more than {MAX_TEXT} characters',
                                                   'too_large')
        elif type(value) is float:
            if not math.isfinite(value):
                raise PassiveCrossoverAdvisorError(f'{path}: is a NaN or an infinity')
        elif type(value) is int:
            if value.bit_length() > MAX_INT_BITS:
                raise PassiveCrossoverAdvisorError(f'{path}: is a number of more than {MAX_INT_BITS} bits',
                                                   'too_large')
        elif value is not None and type(value) is not bool:
            raise PassiveCrossoverAdvisorError(f'{path}: is not plain JSON')
    if len(json.dumps(root)) > MAX_BYTES:   # the walk has bounded the work; the output is ASCII
        raise PassiveCrossoverAdvisorError(f'{name}: is larger than {MAX_BYTES} bytes', 'too_large')
    return found


def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise PassiveCrossoverAdvisorError(f'{field}: must be a number from {limits[0]:.10g} to {limits[1]:.10g}{unit}')
    return float(value) + 0.0  # no -0.0


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise PassiveCrossoverAdvisorError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _object(value, field, allowed):
    """The given values of a dict. None stands for a value that is not known; an unknown name is refused."""
    if not isinstance(value, dict):
        raise PassiveCrossoverAdvisorError(f'{field}: must be an object')
    for key in value:
        if key not in allowed:
            raise PassiveCrossoverAdvisorError(f"{field}.{key[:40]}: unknown field; allowed: {', '.join(allowed)}",
                                               'unknown_field')
    return {key: item for key, item in value.items() if item is not None}


def _required(given, name, field):
    if name not in given:
        raise PassiveCrossoverAdvisorError(f'{field}.{name}: is required', 'missing_field')
    return given[name]


def _optional_number(given, name, limits, unit='', field='payload', default=None):
    return _number(given[name], f'{field}.{name}', limits, unit) if name in given else default


def _tidy(value, digits=6):
    return round(value, digits) + 0.0  # no -0.0


def _tidy_or_none(value):
    return None if value is None else _tidy(value)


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

    def judge(self, name, level, message, advice=None):
        """One check with one message, whatever its status is."""
        self.add(name, [] if level == 'pass' else [(level, message, advice)], message)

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


def _judged_report(kind, findings, **parts):
    severity = SEVERITIES[('pass', 'warn', 'fail').index(findings.status())]
    return _report(kind, findings, severity=severity, verdict=VERDICTS[severity], **parts)


# ---- parts ---------------------------------------------------------------------------------------
def _nearest(value, series=DEFAULT_E_SERIES):
    """The standard value with the smallest ratio to ``value``; the smaller one of two that are equally near."""
    decade = math.floor(math.log10(value))
    values = [step * 10.0 ** (power - 1) for power in range(decade - 1, decade + 2) for step in E_SERIES[series]]
    return _tidy(min(values, key=lambda item: abs(math.log(item / value))))


def _next_rating(required, ratings):
    """The smallest standard rating that is enough, or None if there is none."""
    return next((rating for rating in ratings if rating >= required), None)


def _voltages(power, impedance):
    """(peak voltage, lowest permitted capacitor rating, standard rating); all None without a power."""
    if power is None:
        return None, None, None
    peak = math.sqrt(2 * power * impedance)
    required = _tidy(VOLTAGE_MARGIN * peak)
    return _tidy(peak), required, _next_rating(required, CAP_VOLTAGES_V)


def _resistor(name, exact, power):
    """The fields of one resistor: value, nearest E24 value, power and rating."""
    required = None if power is None else _tidy(POWER_MARGIN * power)
    return {f'{name}_ohm': _tidy(exact), f'{name}_standard_ohm': _nearest(exact),
            f'{name}_dissipation_w': _tidy_or_none(power), f'{name}_min_wattage_w': required,
            f'{name}_recommended_wattage_w': None if required is None else _next_rating(required, RESISTOR_WATTS)}


def _judge_floor(crossover, findings, flags):
    low = crossover < TWEETER_FLOOR_HZ
    if low:
        flags.append('below_tweeter_floor')
    findings.judge('tweeter_floor', 'fail' if low else 'pass', f'The tweeter crossover is at {crossover:.6g} Hz; the '
                   f'floor for a tweeter is {TWEETER_FLOOR_HZ:g} Hz.', f'Cross the tweeter over at '
                   f'{TWEETER_FLOOR_HZ:g} Hz or higher, and within the range that its data sheet permits.')


# ---- protection capacitor ------------------------------------------------------------------------
_IMPEDANCE_FIELDS = ('tweeter_impedance_ohm', 'tweeter_re_ohm', 'tweeter_z_at_crossover_ohm')
_CAP_FIELDS = (*_IMPEDANCE_FIELDS, 'dsp_crossover_hz', 'cap_corner_ratio', 'target_corner_hz', 'amp_rated_w',
               'cap_type', 'cap_voltage_rating_v', 'e_series')


def _cap_inputs(payload):
    """The validated payload with every field; giving it to the function again changes nothing."""
    _walk(payload, 'payload', MAX_INPUT_NODES)
    given = _object(payload, 'payload', _CAP_FIELDS)
    impedances = [_number(given[name], f'payload.{name}', IMPEDANCE_OHM, ' ohm') for name in _IMPEDANCE_FIELDS
                  if name in given]
    if not impedances:
        _required(given, 'tweeter_impedance_ohm', 'payload')
    if len(set(impedances)) > 1:
        raise PassiveCrossoverAdvisorError(f"payload: {', '.join(_IMPEDANCE_FIELDS)} mean the same and must be equal",
                                           'conflicting_fields')
    if 'cap_corner_ratio' in given and 'target_corner_hz' in given:
        raise PassiveCrossoverAdvisorError('payload: only one of cap_corner_ratio and target_corner_hz may be given',
                                           'conflicting_fields')
    crossover = _number(_required(given, 'dsp_crossover_hz', 'payload'), 'payload.dsp_crossover_hz', CROSSOVER_HZ,
                        ' Hz')
    corner = _optional_number(given, 'target_corner_hz', CORNER_HZ, ' Hz')
    if corner is not None and corner >= crossover >= TWEETER_FLOOR_HZ:      # below the floor that is the finding
        raise PassiveCrossoverAdvisorError('payload.target_corner_hz: must be below dsp_crossover_hz')
    series = given.get('e_series', DEFAULT_E_SERIES)
    if type(series) is not int or series not in E_SERIES:
        raise PassiveCrossoverAdvisorError('payload.e_series: must be 12 or 24')
    return {'tweeter_impedance_ohm': impedances[0], 'dsp_crossover_hz': crossover,
            'cap_corner_ratio': _optional_number(given, 'cap_corner_ratio', CORNER_RATIO,
                                                 default=DEFAULT_CORNER_RATIO if corner is None else None),
            'target_corner_hz': corner, 'amp_rated_w': _optional_number(given, 'amp_rated_w', AMP_W, ' W'),
            'cap_type': _choice(given['cap_type'], 'payload.cap_type', CAP_TYPES) if 'cap_type' in given else None,
            'cap_voltage_rating_v': _optional_number(given, 'cap_voltage_rating_v', CAP_V, ' V'), 'e_series': series}


def _judge_cap_voltage(rating, required, recommended, findings, flags):
    advice = (f'No standard rating reaches {required:.1f} V: check amp_rated_w, or use a special capacitor.'
              if required is not None and recommended is None else
              None if required is None else f'Use a film capacitor rated for {recommended:g} V or more.')
    if required is None and rating is None:
        findings.skip('cap_voltage', 'The power of the amplifier is not known, so no voltage rating was worked out.')
        findings.advise('Give amp_rated_w to get the voltage rating that the capacitor needs.')
    elif required is None:
        findings.judge('cap_voltage', 'warn', f'Whether a rating of {rating:g} V is enough is unknown without the '
                       'power of the amplifier.', 'Give amp_rated_w.')
    elif rating is not None and rating < required:
        flags.append('insufficient_voltage_rating')
        findings.judge('cap_voltage', 'fail', f'The capacitor is rated for {rating:g} V, but needs at least '
                       f'{required:.1f} V.', advice)
    elif rating is None and recommended is None:
        flags.append('no_standard_rating')
        findings.judge('cap_voltage', 'warn', f'The capacitor needs a rating of at least {required:.1f} V, more than '
                       'any standard one.', advice)
    else:
        findings.judge('cap_voltage', 'pass', f'The capacitor needs a rating of at least {required:.1f} V.')
        if rating is None:
            findings.advise(advice)


def size_tweeter_protection_cap(payload):
    """The series capacitor that protects a tweeter behind an active DSP crossover.

    Required are ``dsp_crossover_hz`` and the impedance of the tweeter, best measured at the crossover, as
    ``tweeter_impedance_ohm``, ``tweeter_re_ohm`` or ``tweeter_z_at_crossover_ohm``; several of them must be equal.
    Optional are ``cap_corner_ratio`` (0.5) or ``target_corner_hz``, ``amp_rated_w``, ``cap_type``,
    ``cap_voltage_rating_v`` and ``e_series`` (24, or 12).

    ``flags`` may have:

    * ``below_tweeter_floor``: the crossover is below 800 Hz.
    * ``polarized_cap_forbidden``: a polarized electrolytic capacitor fails on audio.
    * ``insufficient_voltage_rating``: ``cap_voltage_rating_v`` is below ``min_cap_voltage_v``.
    * ``passband_droop_high``: more than 1 dB is lost at the crossover.
    * ``corner_too_low``: the corner is more than 2 octaves below the crossover, so almost only the DSP protects.
    * ``no_standard_rating``: no standard voltage rating is high enough.

    The first three make ``ok`` false, the others are warnings. With one of the first two nothing is worked out, and
    all figures are None.
    """
    inputs, findings, flags = _cap_inputs(payload), _Findings(), []
    impedance, crossover, cap_type = (inputs[name] for name in ('tweeter_impedance_ohm', 'dsp_crossover_hz',
                                                                'cap_type'))
    _judge_floor(crossover, findings, flags)
    if cap_type is None:
        findings.skip('cap_type', 'The type of the capacitor is not known.')
        findings.advise('Use a polypropylene film capacitor, never a polarized electrolytic one.')
    elif cap_type == POLARIZED_CAP:
        flags.append('polarized_cap_forbidden')
        findings.judge('cap_type', 'fail', 'A polarized electrolytic capacitor must not carry audio: it can fail, even '
                       'as a short circuit, and leave the tweeter unprotected.', 'Use a polypropylene film capacitor.')
    else:
        findings.judge('cap_type', 'pass', f'The type {cap_type} is suited to audio.')
        if cap_type == 'non_polarized_electrolytic':
            findings.advise('Measure the electrolytic capacitor: its tolerance is wide and it ages. Film is better.')

    target = exact = standard = corner = level = phase = peak = required = recommended = None
    if flags:
        for name in ('cap_voltage', 'passband', 'corner'):
            findings.skip(name, 'Nothing was worked out for a refused design.')
    else:
        target = inputs['target_corner_hz'] or inputs['cap_corner_ratio'] * crossover
        exact = 1e6 / (2 * math.pi * impedance * target)
        standard = _nearest(exact, inputs['e_series'])
        # The judgements use the rounded figures, so that they agree with what the report shows.
        corner = _tidy(1e6 / (2 * math.pi * impedance * standard))
        level = _tidy(-10 * math.log10(1 + (corner / crossover) ** 2))
        phase = _tidy(math.degrees(math.atan(corner / crossover)))
        peak, required, recommended = _voltages(inputs['amp_rated_w'], impedance)
        _judge_cap_voltage(inputs['cap_voltage_rating_v'], required, recommended, findings, flags)

        droop = level < MIN_PASSBAND_DB
        if droop:
            flags.append('passband_droop_high')
        findings.judge('passband', 'warn' if droop else 'pass', f'{standard:g} uF change the level at {crossover:g} Hz '
                       f'by {level:.2f} dB and the phase by {phase:.1f} degrees; down to '
                       f'{MIN_PASSBAND_DB:g} dB is fine.',
                       'Use the next larger standard value, or correct the level in the DSP after a measurement.')
        low = corner < crossover / MAX_CORNER_DIVISOR
        if low:
            flags.append('corner_too_low')
        findings.judge('corner', 'warn' if low else 'pass', f'The corner is at {corner:.1f} Hz; below '
                       f'{crossover / MAX_CORNER_DIVISOR:.1f} Hz almost only the DSP would protect the tweeter.',
                       'Use a smaller capacitor, with a corner about one octave below the crossover.')
        findings.advise('Include the phase shift of the capacitor when you align the crossover, and measure with the '
                        'capacitor in place.')
    return _judged_report(
        'tweeter_protection_cap', findings, flags=flags, tweeter_impedance_ohm=impedance, dsp_crossover_hz=crossover,
        target_corner_hz=_tidy_or_none(target), c_exact_uf=_tidy_or_none(exact), standard_cap_uf=standard,
        actual_corner_hz=corner, attenuation_db_at_crossover=level, phase_shift_deg_at_crossover=phase, v_peak_v=peak,
        min_cap_voltage_v=required, recommended_cap_voltage_v=recommended, inputs=inputs)


# ---- passive network -----------------------------------------------------------------------------
_NETWORK_FIELDS = ('crossover_hz', 'topology', 'woofer_impedance_ohm', 'tweeter_impedance_ohm',
                   'tweeter_attenuation_db', 'attenuation_db', 'woofer_re_ohm', 'woofer_le_mh', 'amp_rated_w',
                   'inductor_dcr_ohm')


def _network_inputs(payload):
    """The validated payload; ``attenuation_db`` is turned into ``tweeter_attenuation_db``, where a cut is negative."""
    _walk(payload, 'payload', MAX_INPUT_NODES)
    given = _object(payload, 'payload', _NETWORK_FIELDS)
    level = _optional_number(given, 'tweeter_attenuation_db', ATTENUATION_DB, ' dB')
    cut = _optional_number(given, 'attenuation_db', ATTENUATION_DB, ' dB')
    if level is not None and cut is not None and not math.isclose(level, -cut, rel_tol=RELATIVE_TOLERANCE):
        raise PassiveCrossoverAdvisorError('payload: tweeter_attenuation_db and attenuation_db contradict each other; '
                                           'a cut of 3 dB is -3 in the first and 3 in the second', 'conflicting_fields')
    if level is None:
        level = 0.0 if cut is None else 0.0 - cut
    if ('woofer_re_ohm' in given) != ('woofer_le_mh' in given):
        raise PassiveCrossoverAdvisorError('payload: woofer_re_ohm and woofer_le_mh belong together', 'missing_field')
    return {'crossover_hz': _number(_required(given, 'crossover_hz', 'payload'), 'payload.crossover_hz', CROSSOVER_HZ,
                                    ' Hz'),
            'topology': _choice(_required(given, 'topology', 'payload'), 'payload.topology', TOPOLOGIES),
            **{name: _number(_required(given, name, 'payload'), f'payload.{name}', IMPEDANCE_OHM, ' ohm')
               for name in ('woofer_impedance_ohm', 'tweeter_impedance_ohm')},
            'tweeter_attenuation_db': level,
            'woofer_re_ohm': _optional_number(given, 'woofer_re_ohm', IMPEDANCE_OHM, ' ohm'),
            'woofer_le_mh': _optional_number(given, 'woofer_le_mh', INDUCTANCE_MH, ' mH'),
            'amp_rated_w': _optional_number(given, 'amp_rated_w', AMP_W, ' W'),
            'inductor_dcr_ohm': _optional_number(given, 'inductor_dcr_ohm', DCR_OHM, ' ohm')}


def _leg(topology, impedance, crossover, unused=None):
    """Inductor and capacitor of one leg; the ``unused`` part of a first-order filter is None."""
    omega = 2 * math.pi * crossover
    factor = {'bw1_6db': 1.0, 'bw2_12db': math.sqrt(2), 'lr2_12db': 2.0}[topology]
    values = {'inductor_mh': 1e3 * factor * impedance / omega, 'capacitor_uf': 1e6 / (factor * omega * impedance)}
    leg = {}
    for name, value in values.items():
        value = None if topology == 'bw1_6db' and name == unused else value
        part, unit = name.split('_')
        leg[name], leg[f'{part}_standard_{unit}'] = _tidy_or_none(value), None if value is None else _nearest(value)
    return leg


def _l_pad(cut, impedance, power):
    ratio = 10 ** (cut / 20)
    series, parallel = (ratio - 1) / ratio, (ratio - 1) / ratio ** 2        # the parts of the power that goes in
    return {'cut_db': _tidy(cut), 'voltage_ratio': _tidy(ratio),
            **_resistor('r_series', impedance * series, None if power is None else power * series),
            **_resistor('r_parallel', impedance / (ratio - 1), None if power is None else power * parallel)}


def _low_pass_power(topology, square):
    """|H|^2 of the ideal low-pass at (f / crossover)^2."""
    return 1 / (1 + square ** 2 if topology == 'bw2_12db' else (1 + square) ** (2 if topology == 'lr2_12db' else 1))


def _zobel(inputs):
    resistance = ZOBEL_RATIO * inputs['woofer_re_ohm']
    capacitance = 1e3 * inputs['woofer_le_mh'] / resistance ** 2
    power = inputs['amp_rated_w']
    if power is not None:
        ratio = (2 * math.pi * inputs['crossover_hz'] * resistance * capacitance * 1e-6) ** 2       # (crossover / fz)^2
        # The peak is flat, so 50 steps per decade miss less than 0.1 % of it.
        share = max(_low_pass_power(inputs['topology'], square) * ratio * square / (1 + ratio * square)
                    for square in (10 ** (step / 50) for step in range(-400, 401)))
        power *= inputs['woofer_impedance_ohm'] / resistance * share
    return {**_resistor('r_z', resistance, power), 'c_z_uf': _tidy(capacitance),
            'c_z_standard_uf': _nearest(capacitance)}


def design_passive_network(payload):
    """The parts of a passive two-way crossover.

    Required are ``crossover_hz``, ``topology`` (``bw1_6db``, ``bw2_12db`` or ``lr2_12db``), ``woofer_impedance_ohm``
    and ``tweeter_impedance_ohm``. Optional are:

    * ``tweeter_attenuation_db``, 0 or negative, or the same cut as a positive ``attenuation_db``, for an L-pad.
    * ``woofer_re_ohm`` and ``woofer_le_mh``, together, for a Zobel network.
    * ``amp_rated_w`` for the ratings of the parts, and ``inductor_dcr_ohm`` for the loss in the woofer inductor.

    ``woofer_low_pass`` and ``tweeter_high_pass`` have the exact and the nearest E24 values; a part that a first-order
    filter does not have is None. ``l_pad`` and ``zobel`` are None if they are not needed or not asked for.

    ``flags`` may have:

    * ``below_tweeter_floor``: the crossover is below 800 Hz.
    * ``boost_forbidden``: a passive network cannot make the tweeter louder.
    * ``inductor_loss_high``: more than 0.5 dB is lost in the woofer inductor.
    * ``no_standard_rating``: no standard voltage or wattage is high enough.

    The first two make ``ok`` false; nothing is worked out then, and all figures are None. The others are warnings.
    """
    inputs, findings, flags = _network_inputs(payload), _Findings(), []
    crossover, topology, power = inputs['crossover_hz'], inputs['topology'], inputs['amp_rated_w']
    woofer, tweeter, level = (inputs[name] for name in ('woofer_impedance_ohm', 'tweeter_impedance_ohm',
                                                        'tweeter_attenuation_db'))
    _judge_floor(crossover, findings, flags)
    if level > 0:
        flags.append('boost_forbidden')
        findings.judge('attenuation', 'fail', f'A boost of {level:.6g} dB was asked for; a passive network can only '
                       'make the tweeter quieter.', 'Give a cut: tweeter_attenuation_db of 0 or less, or '
                       'attenuation_db of 0 or more. Lower the woofer in the DSP if the tweeter is too quiet.')
    else:
        findings.judge('attenuation', 'pass', f'The tweeter is lowered by {0.0 - level:.6g} dB.')

    low_pass = high_pass = pad = zobel = peak = required = recommended = loss = None
    if flags:
        for name in ('ratings', 'inductor_loss'):
            findings.skip(name, 'Nothing was worked out for a refused design.')
    else:
        low_pass = _leg(topology, woofer, crossover, 'capacitor_uf')
        high_pass = _leg(topology, tweeter, crossover, 'inductor_mh')
        if -level >= MIN_PAD_CUT_DB:
            pad = _l_pad(-level, tweeter, power)
        if inputs['woofer_re_ohm'] is not None:
            zobel = _zobel(inputs)
        peak, required, recommended = _voltages(power, max(woofer, tweeter))

        if power is None:
            findings.skip('ratings', 'The power of the amplifier is not known, so no ratings were worked out.')
            findings.advise('Give amp_rated_w to get the ratings that capacitors and resistors need.')
        else:
            missing = [] if recommended is not None else [f'capacitors of {required:.1f} V']
            for name, part in (('r_series', pad), ('r_parallel', pad), ('r_z', zobel)):
                if part is not None and part[f'{name}_recommended_wattage_w'] is None:
                    missing.append(f"{name} of {part[f'{name}_min_wattage_w']:.1f} W")
            if missing:
                flags.append('no_standard_rating')
            findings.judge('ratings', 'warn' if missing else 'pass', f"No standard part is enough for: "
                           f"{', '.join(missing)}." if missing else f'Capacitors need a rating of at least '
                           f'{required:.1f} V.', 'Check amp_rated_w. Share the power between several resistors, or '
                           'lower the level in the DSP with an amplifier channel for each driver.')
            if recommended is not None:
                findings.advise(f'Use film capacitors rated for {recommended:g} V or more.')

        dcr = inputs['inductor_dcr_ohm']
        if dcr is None:
            findings.skip('inductor_loss', 'The DC resistance of the woofer inductor is not known.')
        else:
            loss = _tidy(20 * math.log10(woofer / (woofer + dcr)))
            high = loss < MIN_INSERTION_DB
            if high:
                flags.append('inductor_loss_high')
            findings.judge('inductor_loss', 'warn' if high else 'pass', f'The woofer inductor changes the level by '
                           f'{loss:.2f} dB; down to {MIN_INSERTION_DB:g} dB is fine.',
                           'Use an inductor with thicker wire and less DC resistance.')
        findings.advise('Never use polarized electrolytic capacitors in a crossover.')
        findings.advise('A first-order filter protects a tweeter only a little: check its excursion and power limits.'
                        if topology == 'bw1_6db' else 'The legs of a second-order crossover are 180 degrees apart: '
                        'reverse the polarity of the tweeter, and confirm it with a measurement.')
    return _judged_report(
        'passive_network', findings, flags=flags, crossover_hz=crossover, topology=topology, woofer_low_pass=low_pass,
        tweeter_high_pass=high_pass, l_pad=pad, zobel=zobel, v_peak_v=peak, min_cap_voltage_v=required,
        recommended_cap_voltage_v=recommended, inductor_insertion_loss_db=loss, inputs=inputs)


# ---- audit ---------------------------------------------------------------------------------------
_KINDS = {'tweeter_protection_cap': size_tweeter_protection_cap, 'passive_network': design_passive_network}
_FLAGS = ('applied', 'live_sound_changed')
_STRUCTURE_FIELDS = ('schema_version', 'kind', 'inputs', 'safety_note')
_VERDICT_FIELDS = ('ok', 'status', 'severity', 'verdict', 'flags', 'checks', 'recommendations', 'warnings',
                   'violations')
_REDO = 'Do not use this result; make a new one from the inputs.'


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
    """A claimed severity that is better than what the inputs give."""
    severity = claimed.get('severity')
    rank = SEVERITIES.index(severity) if isinstance(severity, str) and severity in SEVERITIES else -1
    if rank < SEVERITIES.index(expected['severity']):
        risks = ' '.join(expected['violations'] or expected['warnings'])
        yield f"the inputs give the severity {expected['severity']}, which the result does not state. {risks}".rstrip()


def _audit(payload, findings, facts):
    if type(payload) is not dict:
        raise PassiveCrossoverAdvisorError("the audit payload: must be an object with 'inputs' and 'result'")
    nodes = _walk(payload, 'payload', MAX_NODES)
    given = _object(payload, 'payload', ('inputs', 'result', 'function'))
    inputs, result = (_required(given, name, 'payload') for name in ('inputs', 'result'))
    if type(result) is not dict or not result:
        raise PassiveCrossoverAdvisorError('the result: must be an object from one of the functions of this module')
    findings.add('read_only', [
        ('fail', f'{path[:200]}: must be false; this advisor never changes anything.',
         'Find out what was changed, and go back to the last safe configuration.')
        for path in [*(f'payload.result.{flag}' for flag in _FLAGS if flag not in result),
                     *(path for path, key, value in nodes if key in _FLAGS and value is not False)]
    ][:MAX_LISTED], 'The result states that nothing was applied.')

    kind = _choice(result.get('kind'), 'kind', tuple(_KINDS))
    facts['audited_kind'] = kind
    if given.get('function', _KINDS[kind].__name__) != _KINDS[kind].__name__:
        raise PassiveCrossoverAdvisorError(f'payload.function: a result of the kind {kind} is from '
                                           f'{_KINDS[kind].__name__}')
    expected = _KINDS[kind](inputs)
    facts['recomputed_severity'], facts['recomputed_verdict'] = expected['severity'], expected['verdict']

    texts = {'structure': [], 'figures': [], 'verdict': list(_hidden_risks(expected, result))}
    if any(key not in expected for key in result):
        texts['structure'].append('result: has an unknown field.')
    for key, value in expected.items():
        if key in _FLAGS:
            continue
        name = 'structure' if key in _STRUCTURE_FIELDS else 'verdict' if key in _VERDICT_FIELDS else 'figures'
        texts[name] += _differences(value, result[key], key) if key in result else [f'{key}: is missing.']
    found = {}
    for name, items in texts.items():
        found[name] = [('fail', text, _REDO) for text in items[:MAX_LISTED]]
        if len(items) > MAX_LISTED:
            found[name].append(('fail', f'{name}: {len(items) - MAX_LISTED} more differences.', _REDO))
    # A stated risk is an honest result, so it is passed on as a warning.
    found['verdict'] += [('warn', f'Stated risk: {text}', None)
                         for text in (*expected['violations'], *expected['warnings'])]
    for name, message in (('structure', 'The result is complete and belongs to its inputs.'),
                          ('figures', 'The figures agree with the inputs.'),
                          ('verdict', 'The verdict and the advice agree with the inputs.')):
        findings.add(name, found[name], message)
    for advice in expected['recommendations']:
        findings.advise(advice)


def audit_passive_network(payload):
    """Check a result of ``size_tweeter_protection_cap`` or ``design_passive_network``.

    The payload is ``{'inputs': <the payload of that function>, 'result': <its result>}``, optionally with the name of
    the function as ``function``. The whole result is worked out again from ``inputs``. A field that is missing, unknown
    or different fails, and so does a result that says anywhere that something was applied.

    ``ok`` says that the result is genuine, **not** that the circuit is safe: an honest result that refuses a crossover
    below 800 Hz is ``ok`` with warnings. ``recomputed_severity`` and ``recomputed_verdict`` are those of the design
    itself, or None if they could not be worked out.

    This never raises: what cannot be read is a violation, and the checks that could not be made are ``skipped``.
    """
    findings = _Findings()
    facts = {'audited_kind': None, 'recomputed_severity': None, 'recomputed_verdict': None}
    try:
        _audit(payload, findings, facts)
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        reason = (error.message if isinstance(error, PassiveCrossoverAdvisorError)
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
