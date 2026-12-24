"""Speaker wire gauge, cable run and interconnect loss advisor (stdlib only).

``evaluate_speaker_run`` says what a run of speaker cable costs in level, damping and heat, and whether its gauge,
material and jacket suit the run. ``evaluate_interconnect_run`` does the same for the treble loss and the hum risk of a
signal cable. ``audit_cabling_plan`` checks a result of these two against its inputs and never raises.

Every function takes one dict. ``None`` stands for a value that is not given, and an unknown field is refused.

Speaker runs:

* Resistivity at 20 degrees C: copper 1.724e-8 ohm m; CCA (copper-clad aluminum) 1.58 times that, which is like copper
  about 2 AWG thinner.
* d_mm = 0.127 * 92 ** ((36 - AWG) / 39) and area = pi * d ** 2 / 4, as for a solid conductor. 12 AWG copper has
  5.21 ohm per km, or 1.588 ohm per 1000 ft, of a single conductor; a run has twice that, there and back.
* R_cable = 2 * rho * length / area, the length being one way.
* Loss in dB = 20 * log10((Z + R_cable) / Z), a positive number, at the nominal and at the minimum impedance.
* Damping factor at the speaker = Z_nominal / (R_amp + R_cable), with R_amp = Z_nominal / damping factor of the amp.
* The cable turns the fraction R_cable / (R_cable + Z_nominal) of the amplifier power into heat.
* The governing impedance is the minimum impedance if it is given, and otherwise the nominal one. A gauge is large
  enough if there the loss is at most 0.5 dB and R_cable at most 5 % of the impedance. The 5 % are the stricter of the
  two (0.42 dB). Over a limit is a warning, and a loss of more than 1 dB requires action.
* ``recommended_copper_awg`` is the thinnest copper gauge from 22 to 10 AWG that is large enough, or 10 if none is.
* A run in a wall or overhead in the garage counts as concealed and needs a CL2 or CL3 jacket (NEC Articles 725 and
  640); CMR and plenum are accepted as well. The local code has the last word.

Interconnects:

* C = capacitance per metre * length, and R = source || load impedance. A data sheet value per foot times 3.281 is the
  value per metre.
* The corner (-3 dB) is f = 1 / (2 * pi * R * C), and the loss at 20 kHz is 10 * log10(1 + (20000 / f) ** 2), a
  positive number. More than 0.5 dB is a warning, and 3 dB or more requires action.
* The hum risk is a rule of thumb in points: 1 for a 120 V branch circuit or a fluorescent ballast alongside, 2 for a
  240 V compressor or welder, and 1 for a long run, which is over 5 m unbalanced or over 30 m balanced. A balanced line
  takes 1 point off. 0 points are low, 1 is moderate (a warning) and 2 or more are high (requires action).

Not judged: ampacity, temperature, stranding, contact resistance, cable inductance and the skin effect.

Read-only: nothing here reads a device, plays sound, writes a file, uses the network or applies a setting. The values
are taken as stated; the figures are for planning and replace neither the data sheets nor an electrician.
"""
import json
import math

SCHEMA_VERSION = 1
SEVERITIES = ('ok', 'warn', 'action_required')
VERDICTS = {'ok': 'suitable', 'warn': 'improve', 'action_required': 'do_not_use_as_is'}
CONDUCTORS = ('copper', 'cca')
ROUTINGS = ('exposed', 'in_wall', 'conduit', 'overhead_garage')
CONCEALED_ROUTINGS = ('in_wall', 'overhead_garage')
JACKET_RATINGS = ('none', 'cl2', 'cl3', 'cmr', 'plenum')
TOPOLOGIES = ('balanced_xlr', 'balanced_trs', 'unbalanced_rca', 'unbalanced_ts')
AC_EXPOSURES = ('none', 'near_120v_branch', 'near_240v_compressor_or_welder', 'fluorescent_ballast')
HUM_RISKS = ('low', 'moderate', 'high')

# Limits of the input values.
AWG, NOMINAL_OHM, MIN_OHM = (10, 22), (2.0, 16.0), (0.1, 16.0)
M_PER_FT = 0.3048
LENGTH_M, LENGTH_FT = (0.01, 1000.0), (0.04, 3280.0)
DAMPING_FACTOR, WATTS = (0.1, 1e6), (0.001, 100_000.0)
SOURCE_OHM, LOAD_OHM, CAPACITANCE_PF_PER_M = (0.01, 1e6), (1.0, 1e8), (0.1, 100_000.0)
DEFAULT_DAMPING_FACTOR, DEFAULT_LOAD_OHM = 200.0, 10_000.0

# Physics.
COPPER_OHM_M = 1.724e-8                     # resistivity at 20 degrees C
RESISTIVITY_FACTORS = {'copper': 1.0, 'cca': 1.58}
TREBLE_HZ = 20_000.0

# Judgements.
MAX_LOSS_DB, ACTION_LOSS_DB, MAX_RESISTANCE_RATIO = 0.5, 1.0, 0.05
TREBLE_WARN_DB, TREBLE_ACTION_DB = 0.5, 3.0
MAX_UNBALANCED_M, MAX_BALANCED_M = 5.0, 30.0

RELATIVE_TOLERANCE = 1e-9                   # for a number that went through JSON
MAX_DEPTH, MAX_INPUT_NODES, MAX_NODES, MAX_TEXT, MAX_KEY = 12, 100, 2000, 8192, 64
MAX_INT_BITS, MAX_BYTES = 64, 1024 * 1024
MAX_LISTED = 5                              # per check

AUDIT_CHECKS = ('structure', 'read_only', 'figures', 'verdict')
SAFETY_NOTE = ('Read-only: nothing was changed and no sound was played. This judges stated values only. Switch the '
               'system off and unplug it before any wiring is touched, and leave mains wiring to an electrician.')


class CablingAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a CablingAdvisorError."""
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
                raise CablingAdvisorError(f'{name}: is nested deeper than {MAX_DEPTH} levels', 'too_large')
            if len(found) + len(stack) + len(value) > max_nodes:
                raise CablingAdvisorError(f'{name}: has more than {max_nodes} values', 'too_large')
            if type(value) is dict:
                for field, item in value.items():
                    if type(field) is not str or len(field) > MAX_KEY:
                        raise CablingAdvisorError(f'{name}: has a field name that is no short text')
                    stack.append((f'{path}.{field}', field, item, depth + 1))
            else:
                stack.extend((f'{path}[{index}]', key, item, depth + 1) for index, item in enumerate(value))
        elif type(value) is str:
            if len(value) > MAX_TEXT:
                raise CablingAdvisorError(f'{name}: has a text of more than {MAX_TEXT} characters', 'too_large')
        elif type(value) is float:
            if not math.isfinite(value):
                raise CablingAdvisorError(f'{path}: is a NaN or an infinity')
        elif type(value) is int:
            if value.bit_length() > MAX_INT_BITS:
                raise CablingAdvisorError(f'{path}: is a number of more than {MAX_INT_BITS} bits', 'too_large')
        elif value is not None and type(value) is not bool:
            raise CablingAdvisorError(f'{path}: is not plain JSON')
    if len(json.dumps(root)) > MAX_BYTES:   # the walk has bounded the work; the output is ASCII
        raise CablingAdvisorError(f'{name}: is larger than {MAX_BYTES} bytes', 'too_large')
    return found


def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise CablingAdvisorError(f'{field}: must be a number from {limits[0]:.10g} to {limits[1]:.10g}{unit}')
    return float(value) + 0.0  # no -0.0


def _count(value, field, limits):
    if type(value) is not int or not limits[0] <= value <= limits[1]:
        raise CablingAdvisorError(f'{field}: must be a whole number from {limits[0]} to {limits[1]}')
    return value


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise CablingAdvisorError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _object(value, field, allowed):
    """The given values of a dict. None stands for a value that is not known; an unknown name is refused."""
    if not isinstance(value, dict):
        raise CablingAdvisorError(f'{field}: must be an object')
    for key in value:
        if key not in allowed:
            raise CablingAdvisorError(f"{field}.{key[:40]}: unknown field; allowed: {', '.join(allowed)}",
                                      'unknown_field')
    return {key: item for key, item in value.items() if item is not None}


def _required(given, name, field):
    if name not in given:
        raise CablingAdvisorError(f'{field}.{name}: is required', 'missing_field')
    return given[name]


def _optional_number(given, name, limits, unit=''):
    return _number(given[name], f'payload.{name}', limits, unit) if name in given else None


def _length_inputs(given):
    """Both length fields, exactly one of which is a number."""
    names = [name for name in ('length_m', 'length_ft') if name in given]
    if len(names) != 1:
        raise CablingAdvisorError('payload: exactly one of length_m and length_ft is required',
                                  'invalid_argument' if names else 'missing_field')
    return {'length_m': _optional_number(given, 'length_m', LENGTH_M, ' m'),
            'length_ft': _optional_number(given, 'length_ft', LENGTH_FT, ' ft')}


def _metres(inputs):
    return inputs['length_ft'] * M_PER_FT if inputs['length_m'] is None else inputs['length_m']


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

    def judge(self, name, severity, message, advice=None):
        """One check from a severity."""
        level = _STATUS[severity]
        self.add(name, [] if level == 'pass' else [(level, message, advice)], message)

    def advise(self, advice):
        if advice and advice not in self.recommendations:
            self.recommendations.append(advice)

    def skip(self, name, message):
        self.checks.append({'name': name, 'status': 'skipped', 'message': message})

    def status(self):
        return 'fail' if self.violations else 'warn' if self.warnings else 'pass'


_STATUS = {'ok': 'pass', 'warn': 'warn', 'action_required': 'fail'}


def _worst(severities):
    return max(severities, key=SEVERITIES.index, default='ok')


def _report(kind, findings, **parts):
    status = findings.status()
    return {'schema_version': SCHEMA_VERSION, 'kind': kind, 'applied': False, 'live_sound_changed': False,
            'ok': status != 'fail', 'status': status, **parts, 'checks': findings.checks,
            'recommendations': findings.recommendations, 'warnings': findings.warnings,
            'violations': findings.violations, 'safety_note': SAFETY_NOTE}


# ---- speaker run ---------------------------------------------------------------------------------
_SPEAKER_FIELDS = ('awg', 'conductor', 'length_m', 'length_ft', 'nominal_impedance_ohm', 'min_impedance_ohm',
                   'amp_damping_factor', 'continuous_power_w', 'routing', 'jacket_rating')


def _speaker_inputs(payload):
    """The validated payload with every field; giving it to the function again changes nothing."""
    _walk(payload, 'payload', MAX_INPUT_NODES)
    given = _object(payload, 'payload', _SPEAKER_FIELDS)
    inputs = {
        'awg': _count(_required(given, 'awg', 'payload'), 'payload.awg', AWG),
        'conductor': _choice(given.get('conductor', 'copper'), 'payload.conductor', CONDUCTORS),
        **_length_inputs(given),
        'nominal_impedance_ohm': _number(_required(given, 'nominal_impedance_ohm', 'payload'),
                                         'payload.nominal_impedance_ohm', NOMINAL_OHM, ' ohm'),
        'min_impedance_ohm': _optional_number(given, 'min_impedance_ohm', MIN_OHM, ' ohm'),
        'amp_damping_factor': _number(given.get('amp_damping_factor', DEFAULT_DAMPING_FACTOR),
                                      'payload.amp_damping_factor', DAMPING_FACTOR),
        'continuous_power_w': _optional_number(given, 'continuous_power_w', WATTS, ' W'),
        'routing': _choice(given.get('routing', 'exposed'), 'payload.routing', ROUTINGS),
        'jacket_rating': _choice(given.get('jacket_rating', 'none'), 'payload.jacket_rating', JACKET_RATINGS)}
    lowest = inputs['min_impedance_ohm']
    if lowest is not None and lowest > inputs['nominal_impedance_ohm']:
        raise CablingAdvisorError('payload.min_impedance_ohm: must not be above nominal_impedance_ohm')
    return inputs


def _loop_ohm(awg, conductor, length):
    """The resistance of a pair of wires, there and back."""
    diameter = 0.127e-3 * 92 ** ((36 - awg) / 39)
    return 2 * COPPER_OHM_M * RESISTIVITY_FACTORS[conductor] * length / (math.pi * diameter ** 2 / 4)


def _loss_db(ohm, wire):
    return 20 * math.log10((ohm + wire) / ohm)


def _large_enough(ohm, wire):
    return _loss_db(ohm, wire) <= MAX_LOSS_DB and wire <= MAX_RESISTANCE_RATIO * ohm


def _recommended_awg(length, ohm):
    """(the thinnest copper gauge that is large enough, True), or (the thickest one, False) if none is."""
    for awg in range(AWG[1], AWG[0] - 1, -1):
        if _large_enough(ohm, _loop_ohm(awg, 'copper', length)):
            return awg, True
    return AWG[0], False


def evaluate_speaker_run(payload):
    """What a run of speaker cable costs, and whether gauge, material and jacket suit it.

    Required are ``awg`` (10 to 22), one of ``length_m`` and ``length_ft`` (one way, up to 1000 m) and
    ``nominal_impedance_ohm`` (2 to 16). Optional are ``conductor`` (``copper`` unless given), ``min_impedance_ohm``,
    ``amp_damping_factor`` (200), ``continuous_power_w``, ``routing`` (``exposed``) and ``jacket_rating`` (``none``).

    ``loss_db_min`` is None without a minimum impedance, and ``cable_loss_w`` is None without a power.
    ``recommended_awg_meets_limits`` is false if not even 10 AWG copper is large enough.

    ``flags`` may have ``cca_conductor``, ``undersized_gauge``, ``excessive_loss`` and ``unrated_concealed_cable``.
    ``severity`` is the worst of the checks, and ``verdict`` is ``suitable``, ``improve`` or ``do_not_use_as_is``.
    ``ok`` is false if action is required.
    """
    inputs, findings, flags = _speaker_inputs(payload), _Findings(), []
    awg, conductor, length = inputs['awg'], inputs['conductor'], _metres(inputs)
    nominal, lowest = inputs['nominal_impedance_ohm'], inputs['min_impedance_ohm']
    governing = nominal if lowest is None else lowest
    wire = _loop_ohm(awg, conductor, length)
    loss = _loss_db(governing, wire)        # the worst one, as the minimum is never above the nominal impedance
    fraction = wire / (wire + nominal)
    power = inputs['continuous_power_w']
    recommended, reachable = _recommended_awg(length, governing)

    material = 'ok'
    if conductor == 'cca':
        material = 'warn'
        flags.append('cca_conductor')
        findings.judge('conductor', material,
                       f'{awg} AWG copper-clad aluminum has 1.58 times the resistance of copper, like copper about '
                       '2 AWG thinner.', 'Use pure copper cable (OFC) instead of copper-clad aluminum.')
    else:
        findings.judge('conductor', material, 'The conductor is copper.')

    figures = (f'{awg} AWG {conductor} has {wire:.3f} ohm there and back, {100 * wire / governing:.1f} % of '
               f'{governing:g} ohm, and loses {loss:.2f} dB')
    if awg <= recommended and _large_enough(governing, wire):
        gauge = 'ok'
        findings.judge('wire_gauge', gauge, f'{figures}, which is fine.')
    else:
        gauge = 'action_required' if loss > ACTION_LOSS_DB else 'warn'
        flags.append('undersized_gauge')
        if gauge == 'action_required':
            flags.append('excessive_loss')
        findings.judge('wire_gauge', gauge, f'{figures}: the wire is too thin for this run.',
                       f'Use {recommended} AWG copper or thicker for this run.' if reachable else
                       f'Not even {recommended} AWG copper is enough for this run: move the amplifier closer to the '
                       'speaker, or use copper thicker than that.')

    jacket, routing, rating = 'ok', inputs['routing'], inputs['jacket_rating']
    if routing not in CONCEALED_ROUTINGS:
        findings.judge('jacket_rating', jacket, f'The routing {routing} needs no in-wall rating.')
    elif rating == 'none':
        jacket = 'warn'
        flags.append('unrated_concealed_cable')
        findings.judge('jacket_rating', jacket, f'The routing {routing} is concealed, and the cable has no in-wall '
                       'fire rating.', 'Use CL2 or CL3 rated speaker cable for the concealed run (NEC Articles 725 and '
                       '640), and never unrated lamp cord or zip cord in a wall.')
    else:
        findings.judge('jacket_rating', jacket, f'The {rating.upper()} jacket is accepted for the routing {routing}.')

    severity = _worst((material, gauge, jacket))
    if severity == 'ok':
        findings.advise('The cable suits the run. Keep both conductors the same length and gauge, and check the '
                        'polarity at both ends.')
    return _report('speaker_run', findings, severity=severity, verdict=VERDICTS[severity], flags=flags,
                   length_m=_tidy(length), length_ft=_tidy(length / M_PER_FT), governing_impedance_ohm=governing,
                   round_trip_resistance_ohm=_tidy(wire), loss_db_nominal=_tidy(_loss_db(nominal, wire)),
                   loss_db_min=None if lowest is None else _tidy(loss),
                   damping_factor_amp=inputs['amp_damping_factor'],
                   damping_factor_speaker=_tidy(nominal / (nominal / inputs['amp_damping_factor'] + wire)),
                   cable_loss_pct=_tidy(100 * fraction),
                   cable_loss_w=None if power is None else _tidy(power * fraction),
                   recommended_copper_awg=recommended, recommended_awg_meets_limits=reachable, inputs=inputs)


# ---- interconnect run ----------------------------------------------------------------------------
_INTERCONNECT_FIELDS = ('topology', 'length_m', 'length_ft', 'source_impedance_ohm', 'load_impedance_ohm',
                        'capacitance_pf_per_m', 'parallel_ac_exposure')
# Points for the hum risk, and the name in a sentence.
_EXPOSURES = dict(zip(AC_EXPOSURES, (
    (0, 'no AC wiring alongside'), (1, 'a 120 V branch circuit alongside'),
    (2, 'a 240 V compressor or welder circuit alongside'), (1, 'a fluorescent ballast nearby')), strict=True))


def _interconnect_inputs(payload):
    """The validated payload with every field; giving it to the function again changes nothing."""
    _walk(payload, 'payload', MAX_INPUT_NODES)
    given = _object(payload, 'payload', _INTERCONNECT_FIELDS)
    return {
        'topology': _choice(_required(given, 'topology', 'payload'), 'payload.topology', TOPOLOGIES),
        **_length_inputs(given),
        'source_impedance_ohm': _number(_required(given, 'source_impedance_ohm', 'payload'),
                                        'payload.source_impedance_ohm', SOURCE_OHM, ' ohm'),
        'load_impedance_ohm': _number(given.get('load_impedance_ohm', DEFAULT_LOAD_OHM), 'payload.load_impedance_ohm',
                                      LOAD_OHM, ' ohm'),
        'capacitance_pf_per_m': _number(_required(given, 'capacitance_pf_per_m', 'payload'),
                                        'payload.capacitance_pf_per_m', CAPACITANCE_PF_PER_M, ' pF/m'),
        'parallel_ac_exposure': _choice(_required(given, 'parallel_ac_exposure', 'payload'),
                                        'payload.parallel_ac_exposure', AC_EXPOSURES)}


def evaluate_interconnect_run(payload):
    """The treble loss and the hum risk of a signal cable.

    Required are ``topology``, one of ``length_m`` and ``length_ft`` (up to 1000 m), ``source_impedance_ohm``,
    ``capacitance_pf_per_m`` and ``parallel_ac_exposure``: nobody may assume that there is no AC wiring alongside.
    ``load_impedance_ohm`` is 10000 unless given.

    ``attenuation_20khz_db`` is positive for a loss. ``hum_risk`` is ``low``, ``moderate`` or ``high``.

    ``flags`` may have ``treble_loss``, ``long_unbalanced_run``, ``parallel_ac`` and ``hum_risk``. ``parallel_ac`` alone
    is no trouble: a short balanced line stands it. ``severity`` is the worst of the checks, and ``verdict`` is
    ``suitable``, ``improve`` or ``do_not_use_as_is``. ``ok`` is false if action is required.
    """
    inputs, findings, flags = _interconnect_inputs(payload), _Findings(), []
    length, balanced = _metres(inputs), inputs['topology'].startswith('balanced')
    source, load = inputs['source_impedance_ohm'], inputs['load_impedance_ohm']
    resistance = source * load / (source + load)
    picofarads = inputs['capacitance_pf_per_m'] * length
    corner = 1 / (2 * math.pi * resistance * picofarads * 1e-12)
    loss = 10 * math.log10(1 + (TREBLE_HZ / corner) ** 2)

    treble = 'action_required' if loss >= TREBLE_ACTION_DB else 'warn' if loss > TREBLE_WARN_DB else 'ok'
    if treble != 'ok':
        flags.append('treble_loss')
    findings.judge('treble_loss', treble, f'The cable has {picofarads:.0f} pF, which with {resistance:.0f} ohm costs '
                   f'{loss:.2f} dB at 20 kHz' + ('.' if treble == 'ok' else ': too much for this source.'),
                   'Shorten the cable, use one with less capacitance, or drive it from a lower source impedance, such '
                   'as a line driver or an active DI at the source.')

    exposure, words = _EXPOSURES[inputs['parallel_ac_exposure']]
    long_run = length > (MAX_BALANCED_M if balanced else MAX_UNBALANCED_M)
    points = max(0, exposure + long_run - balanced)
    risk = HUM_RISKS[min(points, 2)]
    hum = SEVERITIES[min(points, 2)]
    if long_run and not balanced:
        flags.append('long_unbalanced_run')
    if exposure:
        flags.append('parallel_ac')
    if hum != 'ok':
        flags.append('hum_risk')
    findings.judge('hum_risk', hum, f"The hum risk is {risk}: {'a balanced' if balanced else 'an unbalanced'} run of "
                   f'{length:.1f} m with {words}.')
    if not balanced and hum != 'ok':
        findings.advise('Convert the run to a balanced line, with a balanced driver or a DI box at the source.')
        findings.advise('If it has to stay unbalanced, put a line-level isolation transformer in it against ground '
                        'loops, and never lift a safety ground.')
    if exposure:
        findings.advise('Keep the signal cable at least 30 cm (1 ft) away from AC wiring, ballasts and motors, and '
                        'never in one conduit with AC.')
        findings.advise('Where the signal cable has to cross AC wiring, cross it at 90 degrees.')
    severity = _worst((treble, hum))
    if severity == 'ok':
        findings.advise('The cable suits the run. Keep it away from AC wiring if that is ever changed.')
    return _report('interconnect_run', findings, severity=severity, verdict=VERDICTS[severity], flags=flags,
                   length_m=_tidy(length), length_ft=_tidy(length / M_PER_FT), balanced=balanced,
                   total_capacitance_pf=_tidy(picofarads), effective_resistance_ohm=_tidy(resistance),
                   corner_hz=_tidy(corner), attenuation_20khz_db=_tidy(loss), hum_risk=risk, inputs=inputs)


# ---- audit ---------------------------------------------------------------------------------------
_KINDS = {'speaker_run': evaluate_speaker_run, 'interconnect_run': evaluate_interconnect_run}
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
        raise CablingAdvisorError("the audit payload: must be an object with 'inputs' and 'result'")
    nodes = _walk(payload, 'payload', MAX_NODES)
    given = _object(payload, 'payload', ('inputs', 'result'))
    inputs, result = (_required(given, name, 'payload') for name in ('inputs', 'result'))
    if type(result) is not dict or not result:
        raise CablingAdvisorError('the result: must be an object from one of the functions of this module')
    findings.add('read_only', [
        ('fail', f'{path[:200]}: must be false; this advisor never changes anything.',
         'Find out what was changed, and go back to the last safe configuration.')
        for path in [*(f'payload.result.{flag}' for flag in _FLAGS if flag not in result),
                     *(path for path, key, value in nodes if key in _FLAGS and value is not False)]
    ][:MAX_LISTED], 'The result states that nothing was applied.')

    kind = _choice(result.get('kind'), 'kind', tuple(_KINDS))
    facts['audited_kind'] = kind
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


def audit_cabling_plan(payload):
    """Check a result of ``evaluate_speaker_run`` or ``evaluate_interconnect_run``.

    The payload is ``{'inputs': <the payload of that function>, 'result': <its result>}`` and nothing else. The whole
    result is worked out again from ``inputs``. A field that is missing, unknown or different fails, and so does a
    result that says anywhere that something was applied.

    ``ok`` says that the result is genuine, **not** that the cable is good: an honest result that requires action is
    ``ok`` with warnings. ``recomputed_severity`` and ``recomputed_verdict`` are those of the run itself, or None if
    they could not be worked out.

    This never raises: what cannot be read is a violation, and the checks that could not be made are ``skipped``.
    """
    findings = _Findings()
    facts = {'audited_kind': None, 'recomputed_severity': None, 'recomputed_verdict': None}
    try:
        _audit(payload, findings, facts)
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        reason = (error.message if isinstance(error, CablingAdvisorError)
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
