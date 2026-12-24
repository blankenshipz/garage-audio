"""Hardware BOM, budget and signal-chain compatibility advisor (stdlib only).

``validate_signal_chain`` says whether a DAC, amplifiers, speakers and cables fit together. ``evaluate_bom_budget``
adds up a bill of materials and says what is missing, too dear or could be left out. ``audit_bom_plan`` checks a result
of either against its inputs and never raises.

Every function takes one dict. ``None`` stands for a value that is not given, and an unknown field is refused.

The models:

* Channels: every speaker entry is one speaker on one amplifier channel of its own. Speakers are grouped by role, the
  roles in the order in which they first appear, and the groups fill the channels of the amplifiers in the listed
  order. List the amplifiers in the same order as the roles.
* Amplifier power: between the ratings at 8 and 4 ohm it is interpolated linearly over 1 / R. Above 8 ohm it falls with
  8 / R, and below 4 ohm no more than the rating at 4 ohm is assumed.
* Cable: copper at 20 degrees C, d_mm = 0.127 * 92 ** ((36 - AWG) / 39), there and back. The loss is
  20 * log10(R / (R + R_wire)), so it is 0 or negative. The damping factor assumes 0.04 ohm inside the amplifier.
* Tweeter protection: a first-order series capacitor C = 1 / (2 * pi * f * R). A real tweeter is no resistor, so the
  corner is approximate.
* SPL: sensitivity + 10 * log10(W) - 20 * log10(distance), W being the lower of the amplifier power and the RMS rating.
  Only the distance is counted, neither the room nor cable loss nor compression. Speakers of one role add up as energy.
  Different roles play different bands, so the system reaches only what its weakest role reaches.
* Budget: the usual shares of the categories are rules of thumb.

Read-only: nothing here buys anything, plays sound, reads a device or applies a setting. The ratings are taken as
stated; the figures are for planning and replace neither the data sheets nor an electrician.
"""
import math
import re

SCHEMA_VERSION = 1
KINDS = ('signal_chain', 'bom_budget')

# Limits of the input values.
IMPEDANCE_OHM, WATTS, VOLTAGE_VRMS = (0.5, 100.0), (0.1, 10_000.0), (0.01, 50.0)
SENSITIVITY_DB, LENGTH_M, DISTANCE_M = (50.0, 130.0), (0.0, 100.0), (0.5, 30.0)
CAPACITOR_UF, PROTECT_HZ = (0.1, 1000.0), (100.0, 20_000.0)
CHANNELS, SAMPLE_RATE_HZ, AWG = (1, 64), (8000, 768_000), (4, 24)
PRICE_USD, BUDGET_USD, QUANTITY = (0.0, 1_000_000.0), (1.0, 10_000_000.0), (1, 1000)
MAX_AMPS, MAX_SPEAKERS, MAX_ITEMS, MAX_NAME = 16, 32, 100, 64

# Per topology the output channels and how many speakers of each role.
TOPOLOGIES = {
    '2.0': {'channels': 2, 'roles': {'main': 2}},
    '2.1': {'channels': 3, 'roles': {'main': 2, 'sub': 1}},
    'biamp': {'channels': 4, 'roles': {'woofer': 2, 'tweeter': 2}},
    'biamp_sub': {'channels': 5, 'roles': {'woofer': 2, 'tweeter': 2, 'sub': 1}},
}
BIAMP_TOPOLOGIES = ('biamp', 'biamp_sub')
ROLES = ('main', 'sub', 'woofer', 'tweeter')
CONNECTIONS = ('balanced', 'unbalanced')

DEFAULT_INTERCONNECT_M, DEFAULT_SPEAKER_RUN_M, DEFAULT_SPEAKER_AWG = 1.0, 5.0, 16
DEFAULT_DISTANCE_M, DEFAULT_PROTECT_HZ = 3.0, 1000.0

# Judgements of a signal chain.
COPPER_OHM_M = 1.724e-8                     # resistivity at 20 degrees C
AMP_OUTPUT_OHM = 0.04                       # typical of a solid-state amplifier; damping factor 200 at 8 ohm
MAX_CABLE_LOSS_DB = 0.5
GAUGES = (18, 16, 14, 12, 10, 8, 6)         # to recommend, thinnest first
MAX_UNBALANCED_M = 3.0
LOW_LEVEL_RATIO, FAR_LOW_LEVEL_RATIO = 0.8, 0.5     # DAC output to amplifier sensitivity
STRONG_AMP_RATIO, WEAK_AMP_RATIO = 2.0, 0.5         # amplifier power to speaker rating
CAPACITOR_RATIO = (0.5, 2.0)                # installed to recommended
REFERENCE_LEVELS_DB = (85, 95)
MIN_HEADROOM_DB = 10.0                      # above the first reference level, for the peaks of music
MIN_SAMPLE_RATE_HZ = 44_100

# Judgements of a budget: the usual share of the total cost in percent.
CATEGORY_SHARES_PCT = {'host_dac': (5, 30), 'amplification': (10, 40), 'speakers': (25, 60), 'cables_wiring': (3, 15),
                       'measurement_calibration': (3, 20), 'acoustic_treatment': (0, 25)}
CATEGORIES = tuple(CATEGORY_SHARES_PCT)
ESSENTIAL_CATEGORIES = CATEGORIES[:4]
# A tweeter protection capacitor is known by its name. End caps and cap screws are none, nor is a stated lack.
_CAPACITOR_NAME = re.compile(r'capacitor|\bcaps?\b|tweeter protection', re.IGNORECASE)
_OTHER_CAPS = re.compile(r'\b(?:end|dust|screw)[\s-]*caps?\b|\bcaps?[\s-]*(?:head[\s-]*)?(?:screw|bolt|nut)s?\b',
                         re.IGNORECASE)
_NO_CAPACITOR = re.compile(r'\b(?:no(?!\.|-name\b)|without|missing)\b.*(?:capacitor|\bcaps?\b|tweeter protection)'
                           r'|(?:capacitor|\bcaps?\b|tweeter protection).*\bmissing\b', re.IGNORECASE)

RELATIVE_TOLERANCE = 1e-12                  # for a number that went through JSON
MAX_DEPTH, MAX_NODES, MAX_TEXT, MAX_KEY = 12, 10_000, 16_384, 64        # of a plan to audit
MAX_DIFFERENCES = 5                         # listed per check of an audit

CHAIN_CHECKS = ('dac_channels', 'amp_channels', 'speaker_roles', 'load_impedance', 'power_match', 'sample_rate',
                'input_level', 'connection_type', 'interconnect_length', 'speaker_cable', 'tweeter_protection',
                'spl_headroom', 'measurement_mic', 'electrical_safety')
BUDGET_CHECKS = ('budget', 'essential_categories', 'measurement', 'tweeter_protection', 'allocation')
AUDIT_CHECKS = ('structure', 'read_only', 'inputs', 'figures', 'verdict')
SAFETY_NOTE = ('Read-only: nothing was bought, connected or changed, and no sound was played. Check the data sheets '
               'before wiring, and make the first power-up at the lowest level. The achievable SPL is a limit of the '
               'hardware and not a level to listen at.')


class BomAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a BomAdvisorError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise BomAdvisorError(f'{field}: must be a number from {limits[0]:g} to {limits[1]:g}{unit}')
    return float(value) + 0.0  # no -0.0


def _count(value, field, limits):
    if type(value) is not int or not limits[0] <= value <= limits[1]:
        raise BomAdvisorError(f'{field}: must be a whole number from {limits[0]} to {limits[1]}')
    return value


def _flag(value, field):
    if type(value) is not bool:
        raise BomAdvisorError(f'{field}: must be true or false')
    return value


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise BomAdvisorError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _name(value, field):
    if not isinstance(value, str) or not 1 <= len(value) <= MAX_NAME or not value.isprintable() or not value.strip():
        raise BomAdvisorError(f'{field}: must be a printable text of 1 to {MAX_NAME} characters')
    return value


def _object(value, field, allowed):
    """The given values of a dict. None stands for a value that is not known; an unknown name is refused."""
    if not isinstance(value, dict):
        raise BomAdvisorError(f'{field}: must be an object')
    for key in value:
        if not isinstance(key, str) or key not in allowed:
            # A huge int key cannot become text (the digit limit), so name it by its type only.
            name = key[:40] if type(key) is str else type(key).__name__
            raise BomAdvisorError(f"{field}.{name}: unknown field; allowed: {', '.join(allowed)}", 'unknown_field')
    return {key: item for key, item in value.items() if item is not None}


def _required(given, name, field):
    if name not in given:
        raise BomAdvisorError(f'{field}.{name}: is required', 'missing_field')
    return given[name]


def _entries(given, name, maximum):
    items = _required(given, name, 'payload')
    if not isinstance(items, (list, tuple)) or not 1 <= len(items) <= maximum:
        raise BomAdvisorError(f'payload.{name}: must be a list of 1 to {maximum} entries')
    return [(item, f'{name}[{index}]') for index, item in enumerate(items)]


def _fields(value, field, rules):
    """An object whose fields are all required. ``rules`` maps each to (validator, its arguments)."""
    given = _object(value, field, tuple(rules))
    return {name: check(_required(given, name, field), f'{field}.{name}', *more)
            for name, (check, *more) in rules.items()}


_DAC_RULES = {'channels': (_count, CHANNELS), 'output_type': (_choice, CONNECTIONS),
              'max_output_vrms': (_number, VOLTAGE_VRMS, ' V'), 'sample_rate_hz': (_count, SAMPLE_RATE_HZ)}
_AMP_RULES = {'name': (_name,), 'channels': (_count, CHANNELS), 'rated_watts_8ohm': (_number, WATTS, ' W'),
              'rated_watts_4ohm': (_number, WATTS, ' W'), 'min_load_ohm': (_number, IMPEDANCE_OHM, ' ohm'),
              'input_sensitivity_vrms': (_number, VOLTAGE_VRMS, ' V'), 'input_type': (_choice, CONNECTIONS)}
_SPEAKER_RULES = {'name': (_name,), 'role': (_choice, ROLES), 'nominal_ohm': (_number, IMPEDANCE_OHM, ' ohm'),
                  'rms_watts': (_number, WATTS, ' W'), 'sensitivity_db_1w1m': (_number, SENSITIVITY_DB, ' dB')}
_CHAIN_FIELDS = ('topology', 'dac', 'amps', 'speakers', 'cables', 'bringup_accessories', 'distance_m', 'f_protect_hz')
_CABLE_FIELDS = ('interconnect_length_m', 'interconnect_type', 'speaker_run_m', 'speaker_awg')
_ACCESSORY_FIELDS = ('tweeter_protection_cap_uf', 'measurement_mic', 'gfci_circuit')
_BUDGET_FIELDS = ('items', 'budget_usd', 'topology', 'measurement_mic', 'tweeter_protection_cap')
_ITEM_FIELDS = ('category', 'name', 'qty', 'unit_price_usd', 'required')


def _optional_flag(given, name, field):
    return _flag(given[name], f'{field}.{name}') if name in given else None


def _chain_inputs(payload):
    given = _object(payload, 'payload', _CHAIN_FIELDS)
    topology = _choice(_required(given, 'topology', 'payload'), 'payload.topology', tuple(TOPOLOGIES))
    dac = _fields(_required(given, 'dac', 'payload'), 'dac', _DAC_RULES)
    amps = [_fields(item, field, _AMP_RULES) for item, field in _entries(given, 'amps', MAX_AMPS)]
    speakers = [_fields(item, field, _SPEAKER_RULES) for item, field in _entries(given, 'speakers', MAX_SPEAKERS)]
    cables = _object(given.get('cables', {}), 'cables', _CABLE_FIELDS)
    balanced = dac['output_type'] == 'balanced' and all(amp['input_type'] == 'balanced' for amp in amps)
    extras = _object(given.get('bringup_accessories', {}), 'bringup_accessories', _ACCESSORY_FIELDS)
    capacitor = extras.get('tweeter_protection_cap_uf')
    return {
        'topology': topology, 'dac': dac, 'amps': amps, 'speakers': speakers,
        'cables': {
            'interconnect_length_m': _number(cables.get('interconnect_length_m', DEFAULT_INTERCONNECT_M),
                                             'cables.interconnect_length_m', LENGTH_M, ' m'),
            'interconnect_type': _choice(cables.get('interconnect_type', CONNECTIONS[0 if balanced else 1]),
                                         'cables.interconnect_type', CONNECTIONS),
            'speaker_run_m': _number(cables.get('speaker_run_m', DEFAULT_SPEAKER_RUN_M), 'cables.speaker_run_m',
                                     LENGTH_M, ' m'),
            'speaker_awg': _count(cables.get('speaker_awg', DEFAULT_SPEAKER_AWG), 'cables.speaker_awg', AWG)},
        'bringup_accessories': {
            'tweeter_protection_cap_uf': None if capacitor is None else _number(
                capacitor, 'bringup_accessories.tweeter_protection_cap_uf', CAPACITOR_UF, ' uF'),
            'measurement_mic': _optional_flag(extras, 'measurement_mic', 'bringup_accessories'),
            'gfci_circuit': _optional_flag(extras, 'gfci_circuit', 'bringup_accessories')},
        'distance_m': _number(given.get('distance_m', DEFAULT_DISTANCE_M), 'payload.distance_m', DISTANCE_M, ' m'),
        'f_protect_hz': _number(given.get('f_protect_hz', DEFAULT_PROTECT_HZ), 'payload.f_protect_hz', PROTECT_HZ,
                                ' Hz')}


def _budget_inputs(payload):
    given = _object(payload, 'payload', _BUDGET_FIELDS)
    items = []
    for item, field in _entries(given, 'items', MAX_ITEMS):
        part = _object(item, field, _ITEM_FIELDS)
        items.append({
            'category': _choice(_required(part, 'category', field), f'{field}.category', CATEGORIES),
            'name': _name(_required(part, 'name', field), f'{field}.name'),
            'qty': _count(_required(part, 'qty', field), f'{field}.qty', QUANTITY),
            'unit_price_usd': _number(_required(part, 'unit_price_usd', field), f'{field}.unit_price_usd', PRICE_USD,
                                      ' USD'),
            'required': _flag(part.get('required', True), f'{field}.required')})
    return {'items': items,
            'budget_usd': _number(_required(given, 'budget_usd', 'payload'), 'payload.budget_usd', BUDGET_USD, ' USD'),
            'topology': _choice(_required(given, 'topology', 'payload'), 'payload.topology', tuple(TOPOLOGIES)),
            'measurement_mic': _optional_flag(given, 'measurement_mic', 'payload'),
            'tweeter_protection_cap': _optional_flag(given, 'tweeter_protection_cap', 'payload')}


def _tidy(value, digits=6):
    return round(value, digits) + 0.0  # no -0.0


def _names(rows):
    return ', '.join(row['name'] for row in rows)


class _Findings:
    """The checks of one report."""

    def __init__(self):
        self.checks, self.violations, self.warnings, self.recommendations = [], [], [], []

    def add(self, name, found, reason):
        """One check. ``found`` lists its troubles as (status, reason, recommendation); ``reason`` is for none."""
        status = 'fail' if any(item[0] == 'fail' for item in found) else 'warn' if found else 'pass'
        self.checks.append({'name': name, 'status': status, 'reason': ' '.join(item[1] for item in found) or reason})
        for level, text, advice in found:
            (self.violations if level == 'fail' else self.warnings).append(text)
            self.advise(advice)

    def advise(self, advice):
        if advice and advice not in self.recommendations:
            self.recommendations.append(advice)

    def skip(self, name, reason):
        self.checks.append({'name': name, 'status': 'skipped', 'reason': reason})

    def status(self):
        return 'fail' if self.violations else 'warn' if self.warnings else 'pass'


def _report(kind, findings, **parts):
    status = findings.status()
    return {'schema_version': SCHEMA_VERSION, 'kind': kind, 'applied': False, 'live_sound_changed': False,
            'ok': status != 'fail', 'status': status, **parts, 'checks': findings.checks,
            'recommendations': findings.recommendations, 'warnings': findings.warnings,
            'violations': findings.violations, 'safety_note': SAFETY_NOTE}


# ---- signal chain --------------------------------------------------------------------------------
def _assign(speakers, amps):
    """The index of the amplifier of each speaker, or None if the channels run out."""
    roles = list(dict.fromkeys(item['role'] for item in speakers))
    order = sorted(range(len(speakers)), key=lambda index: roles.index(speakers[index]['role']))    # stable
    channels = [number for number, amp in enumerate(amps) for _ in range(amp['channels'])]
    result = [None] * len(speakers)
    for index, number in zip(order, channels):
        result[index] = number
    return result


def _amp_watts(amp, ohm):
    high, low = amp['rated_watts_8ohm'], amp['rated_watts_4ohm']
    if ohm >= 8:
        return high * 8 / ohm
    return low if ohm <= 4 else high + (low - high) * (8 / ohm - 1)


def _wire_ohm(awg, length):
    """The resistance of a pair of wires, there and back."""
    diameter = 0.127e-3 * 92 ** ((36 - awg) / 39)
    return COPPER_OHM_M * 2 * length / (math.pi * diameter ** 2 / 4)


def _cable_loss(ohm, wire):
    return _tidy(20 * math.log10(ohm / (ohm + wire)))


def _speaker_row(speaker, number, inputs):
    ohm, cables = speaker['nominal_ohm'], inputs['cables']
    wire = _wire_ohm(cables['speaker_awg'], cables['speaker_run_m'])
    row = {'name': speaker['name'], 'role': speaker['role'], 'amp_index': number, 'amp_name': None,
           'nominal_ohm': ohm, 'amp_min_load_ohm': None, 'load_ok': None, 'amp_watts': None, 'power_ratio': None,
           'usable_watts': None, 'cable_loss_db': _cable_loss(ohm, wire),
           'damping_factor': _tidy(ohm / (AMP_OUTPUT_OHM + wire), 1), 'max_spl_db': None}
    if number is not None:
        amp = inputs['amps'][number]
        watts = _amp_watts(amp, ohm)
        usable = min(watts, speaker['rms_watts'])
        row.update(amp_name=amp['name'], amp_min_load_ohm=amp['min_load_ohm'], load_ok=ohm >= amp['min_load_ohm'],
                   amp_watts=_tidy(watts), power_ratio=_tidy(watts / speaker['rms_watts']), usable_watts=_tidy(usable),
                   max_spl_db=_tidy(speaker['sensitivity_db_1w1m'] + 10 * math.log10(usable)
                                    - 20 * math.log10(inputs['distance_m'])))
    row['headroom_db'] = _headroom(row['max_spl_db'])
    return row


def _headroom(level):
    return {str(reference): None if level is None else _tidy(level - reference) for reference in REFERENCE_LEVELS_DB}


def _check_channels(inputs, rows, findings):
    topology, dac = inputs['topology'], inputs['dac']
    needed, wanted = TOPOLOGIES[topology]['channels'], TOPOLOGIES[topology]['roles']
    findings.add('dac_channels', [('fail', f"The DAC has {dac['channels']} channels, but {topology} needs {needed}.",
                                   f'Use a DAC with at least {needed} output channels.')]
                 if dac['channels'] < needed else [],
                 f"The DAC has {dac['channels']} channels; {topology} needs {needed}.")
    channels = sum(amp['channels'] for amp in inputs['amps'])
    found = []
    if channels < needed:
        found.append(('fail', f'The amplifiers have {channels} channels, but {topology} needs {needed}.',
                      f'Use amplifiers with at least {needed} channels together.'))
    left = [row for row in rows if row['amp_index'] is None]
    if left:
        found.append(('fail', f'No amplifier channel is left for: {_names(left)}.',
                      'Give every speaker an amplifier channel of its own; do not wire speakers in parallel to save '
                      'channels.'))
    findings.add('amp_channels', found, f'The amplifiers have {channels} channels; {topology} needs {needed}.')

    found = []
    for role, count in wanted.items():
        have = sum(row['role'] == role for row in rows)
        if not have:
            found.append(('fail', f'{topology} needs a speaker with the role {role}.', f'Add the {role} speakers.'))
        elif have < count:
            found.append(('warn', f'Only {have} speaker with the role {role} is listed; stereo needs {count}.',
                          'List every speaker as an entry of its own.'))
    extra = [row for row in rows if row['role'] not in wanted]
    if extra:
        found.append(('warn', f'{topology} has no output for the role of: {_names(extra)}.',
                      'Choose the topology that matches the speakers.'))
    findings.add('speaker_roles', found, f'All roles of {topology} are there.')
    return channels


def _check_power(rows, findings):
    driven = [row for row in rows if row['amp_index'] is not None]
    findings.add('load_impedance', [
        ('fail', f"{row['name']}: {row['nominal_ohm']:g} ohm is below the minimum load of {row['amp_min_load_ohm']:g} "
                 f"ohm of {row['amp_name']}.",
         'Do not connect a speaker below the minimum load of its amplifier: use an amplifier rated for it or a speaker '
         'of a higher impedance.') for row in driven if not row['load_ok']],
        'No connected speaker is below the minimum load of its amplifier.')
    found = []
    for row in driven:
        if row['power_ratio'] > STRONG_AMP_RATIO:
            found.append(('warn', f"{row['name']}: the amplifier gives {row['amp_watts']:.0f} W, "
                                  f"{row['power_ratio']:.1f} times the RMS rating.",
                          'Set a limiter below the RMS rating of the speaker before playing at any level.'))
        elif row['power_ratio'] < WEAK_AMP_RATIO:
            found.append(('warn', f"{row['name']}: the amplifier gives only {row['amp_watts']:.1f} W, "
                                  f"{row['power_ratio']:.2f} times the RMS rating.",
                          'Keep a weak amplifier out of clipping, which can damage tweeters, or use a stronger one.'))
    findings.add('power_match', found, 'The amplifier power suits the connected speakers.')


def _check_line_level(inputs, findings):
    """The way from the DAC to the amplifiers. Returns the rows of the amplifiers."""
    dac, cables = inputs['dac'], inputs['cables']
    rate = dac['sample_rate_hz']
    findings.add('sample_rate', [('warn', f'A sample rate of {rate} Hz does not cover the audible range.',
                                  f'Run the DAC at {MIN_SAMPLE_RATE_HZ} Hz or more.')]
                 if rate < MIN_SAMPLE_RATE_HZ else [], f'{rate} Hz covers the audible range.')
    rows, levels, adapters = [], [], []
    for amp in inputs['amps']:
        ratio = _tidy(dac['max_output_vrms'] / amp['input_sensitivity_vrms'])
        adapter = (None if dac['output_type'] == amp['input_type']
                   else f"{dac['output_type']}_to_{amp['input_type']}")
        rows.append({'name': amp['name'], 'channels': amp['channels'], 'level_ratio': ratio,
                     'level_margin_db': _tidy(20 * math.log10(dac['max_output_vrms'] / amp['input_sensitivity_vrms'])),
                     'adapter': adapter})
        if ratio < LOW_LEVEL_RATIO:
            levels.append(('fail' if ratio < FAR_LOW_LEVEL_RATIO else 'warn',
                           f"{amp['name']}: the DAC gives at most {dac['max_output_vrms']:g} V, but full power needs "
                           f"{amp['input_sensitivity_vrms']:g} V.",
                           'Use a DAC with a higher output, an amplifier with a more sensitive input or a line '
                           'driver.'))
        if adapter:
            adapters.append(('warn', f"{amp['name']}: the {dac['output_type']} output of the DAC needs an adapter to "
                                     f"the {amp['input_type']} input.",
                             'Use a line transformer or an adapter wired as the maker of the DAC states: grounding one '
                             'leg can harm some balanced outputs, and using one leg only costs 6 dB.'
                             if adapter == 'balanced_to_unbalanced' else
                             'Use a cable wired for an unbalanced source and a balanced input, or a line transformer.'))
    findings.add('input_level', levels, 'The DAC can drive every amplifier close to or up to full power.')
    findings.add('connection_type', adapters, 'The DAC and the amplifiers have the same type of connection.')

    length = cables['interconnect_length_m']
    balanced = cables['interconnect_type'] == 'balanced' and not adapters and dac['output_type'] == 'balanced'
    findings.add('interconnect_length', [
        ('warn', f'{length:g} m of unbalanced interconnect pick up interference from tools and motors in a garage.',
         f'Keep unbalanced interconnects to {MAX_UNBALANCED_M:g} m or less, or use balanced gear and cables from end '
         'to end.')] if length > MAX_UNBALANCED_M and not balanced else [],
        f"{length:g} m of {'balanced' if balanced else 'unbalanced'} interconnect are fine.")
    return rows, balanced


def _check_cable(inputs, rows, findings):
    awg, run = inputs['cables']['speaker_awg'], inputs['cables']['speaker_run_m']
    lowest = min(row['nominal_ohm'] for row in rows)
    worst = min(row['cable_loss_db'] for row in rows)
    gauge = awg
    if worst <= -MAX_CABLE_LOSS_DB:
        gauge = next((size for size in GAUGES if _cable_loss(lowest, _wire_ohm(size, run)) > -MAX_CABLE_LOSS_DB), None)
    findings.add('speaker_cable', [
        ('warn', f'{run:g} m of AWG {awg} lose {-worst:.2f} dB at {lowest:g} ohm; the target is below '
                 f'{MAX_CABLE_LOSS_DB:g} dB.',
         f'Use AWG {gauge} or thicker speaker cable.' if gauge is not None
         else 'Move the amplifier closer to the speakers: no common gauge is thick enough.')]
        if worst <= -MAX_CABLE_LOSS_DB else [],
        f'{run:g} m of AWG {awg} lose at most {-worst:.2f} dB; the damping factor is about '
        f"{min(row['damping_factor'] for row in rows):.0f} or more.")
    return {'speaker_awg': awg, 'speaker_run_m': run, 'wire_resistance_ohm': _tidy(_wire_ohm(awg, run)),
            'worst_loss_db': worst, 'recommended_speaker_awg': gauge}


def _check_tweeters(inputs, findings):
    protect, installed = inputs['f_protect_hz'], inputs['bringup_accessories']['tweeter_protection_cap_uf']
    rows, found = [], []
    for speaker in inputs['speakers']:
        if speaker['role'] != 'tweeter':
            continue
        ohm = speaker['nominal_ohm']
        wanted = 1e6 / (2 * math.pi * protect * ohm)
        ratio = None if installed is None else _tidy(installed / wanted)
        rows.append({'name': speaker['name'], 'nominal_ohm': ohm, 'recommended_cap_uf': _tidy(wanted),
                     'installed_ratio': ratio,
                     'installed_corner_hz': None if installed is None
                     else _tidy(1e6 / (2 * math.pi * installed * ohm)),
                     'installed_ok': None if ratio is None else CAPACITOR_RATIO[0] <= ratio <= CAPACITOR_RATIO[1]})
    required = bool(rows) or inputs['topology'] in BIAMP_TOPOLOGIES
    if required and installed is None:
        values = ' or '.join(dict.fromkeys(f"{row['recommended_cap_uf']:.1f} uF at {row['nominal_ohm']:g} ohm"
                                           for row in rows))
        found.append(('warn', 'A series tweeter protection capacitor must be installed before the first power-up; none '
                              'is stated.',
                      'Before the first power-up, install a non-polarised capacitor in series with every tweeter'
                      + (f': about {values}.' if values else '.')))
    elif required and not rows:
        found.append(('warn', 'No speaker with the role tweeter is listed, so the capacitor cannot be checked.',
                      'List every tweeter with its impedance under speakers, then check the capacitor again.'))
    for row in rows:
        if row['installed_ok'] is False:
            effect = ('is too large and lets too much bass through' if row['installed_ratio'] > 1
                      else 'is too small and takes away treble')
            found.append(('warn', f"{row['name']}: a capacitor of {installed:g} uF {effect}; about "
                                  f"{row['recommended_cap_uf']:.1f} uF are recommended.",
                          'Fit a tweeter protection capacitor close to the recommended value.'))
    if required:
        findings.add('tweeter_protection', found, f'The capacitor of {installed or 0:g} uF suits the tweeters.')
    else:
        findings.skip('tweeter_protection', 'No tweeter is driven directly by an amplifier channel.')
    return {'required': required, 'f_protect_hz': protect, 'installed_cap_uf': installed, 'tweeters': rows}


def _check_spl(inputs, rows, findings):
    distance, levels = inputs['distance_m'], {}
    for role in ROLES:
        driven = [row['max_spl_db'] for row in rows if row['role'] == role and row['max_spl_db'] is not None]
        if driven:
            levels[role] = _tidy(10 * math.log10(math.fsum(10 ** (level / 10) for level in driven)))
    weakest = min(levels, key=levels.get)       # there is always at least one amplifier channel and one speaker
    system = levels[weakest]
    headroom = _headroom(system)
    reference = REFERENCE_LEVELS_DB[0]
    text = (f'The system reaches about {system:.1f} dB at {distance:g} m, limited by the role {weakest}; that is '
            f'{headroom[str(reference)]:.1f} dB above {reference} dB. Only the distance is counted.')
    findings.add('spl_headroom', [('warn', f'{text} Peaks of music need {MIN_HEADROOM_DB:g} dB or more.',
                                   'Sit closer, use more sensitive speakers or accept a lower listening level.')]
                 if headroom[str(reference)] < MIN_HEADROOM_DB else [], text)
    return {'distance_m': distance, 'distance_attenuation_db': _tidy(20 * math.log10(distance)),
            'role_max_spl_db': levels, 'limiting_role': weakest, 'system_max_spl_db': system,
            'headroom_db': headroom}


def validate_signal_chain(payload):
    """Whether a complete hardware chain fits together, from the DAC to the ear.

    Required are ``topology`` (see ``TOPOLOGIES``) and

    * ``dac``: ``channels``, ``output_type``, ``max_output_vrms``, ``sample_rate_hz``
    * ``amps``, 1 to 16: ``name``, ``channels``, ``rated_watts_8ohm``, ``rated_watts_4ohm``, ``min_load_ohm``,
      ``input_sensitivity_vrms``, ``input_type``
    * ``speakers``, 1 to 32: ``name``, ``role``, ``nominal_ohm``, ``rms_watts``, ``sensitivity_db_1w1m``

    with all of their fields. Optional are

    * ``cables``: ``interconnect_length_m`` (1), ``interconnect_type`` (balanced if all the gear is), ``speaker_run_m``
      (5, one way) and ``speaker_awg`` (16)
    * ``bringup_accessories``: ``tweeter_protection_cap_uf``, ``measurement_mic`` and ``gfci_circuit``
    * ``distance_m`` (3) and ``f_protect_hz`` (1000)

    The checks are ``CHAIN_CHECKS``, always all of them and in that order. ``compatible`` says that none failed; a
    warning still needs attention, above all the one about the tweeter protection.
    """
    inputs, findings = _chain_inputs(payload), _Findings()
    rows = [_speaker_row(speaker, number, inputs)
            for speaker, number in zip(inputs['speakers'], _assign(inputs['speakers'], inputs['amps']))]
    channels = _check_channels(inputs, rows, findings)
    _check_power(rows, findings)
    amps, balanced = _check_line_level(inputs, findings)
    cable = _check_cable(inputs, rows, findings)
    tweeters = _check_tweeters(inputs, findings)
    spl = _check_spl(inputs, rows, findings)
    extras = inputs['bringup_accessories']
    findings.add('measurement_mic', [] if extras['measurement_mic'] else [
        ('warn', 'No measurement microphone is stated; DSP calibration needs one.',
         'Get a measurement microphone with a calibration file before setting up the DSP.')],
        'A measurement microphone is there.')
    if extras['gfci_circuit'] is None:
        findings.skip('electrical_safety', 'It is not stated whether the circuit has ground-fault protection.')
        findings.advise('Check that the garage circuit has ground-fault protection (GFCI).')
    else:
        findings.add('electrical_safety', [] if extras['gfci_circuit'] else [
            ('warn', 'The circuit has no ground-fault protection, which a garage needs.',
             'Have ground-fault protection (GFCI) installed before using the system, and never lift the safety '
             'earth.')], 'The circuit has ground-fault protection.')
    return _report('signal_chain', findings, compatible=not findings.violations, topology=inputs['topology'],
                   required_channels=TOPOLOGIES[inputs['topology']]['channels'],
                   dac_channels=inputs['dac']['channels'], amp_channels=channels, amps=amps, speakers=rows,
                   interconnect_balanced=balanced, speaker_cable=cable, tweeter_protection=tweeters, spl=spl,
                   inputs=inputs)


# ---- budget --------------------------------------------------------------------------------------
def _is_capacitor(row):
    """Whether a row counts as tweeter protection. Only the name can tell; when in doubt it does not count."""
    name = _OTHER_CAPS.sub(' ', row['name'])
    return (row['category'] == 'cables_wiring' and bool(_CAPACITOR_NAME.search(name))
            and not _NO_CAPACITOR.search(name))


def _drop_order(candidates, excess):
    """Few and small items that bring the cost down by ``excess``; all of them if that is not enough."""
    left, chosen = sorted(candidates, key=lambda row: row['cost_usd']), []      # stable
    while left and excess > 0:
        row = next((row for row in left if row['cost_usd'] >= excess), left[-1])
        left.remove(row)
        chosen.append(row)
        excess = _tidy(excess - row['cost_usd'], 2)
    return chosen


def _bottlenecks(categories, total, owned_mic):
    """Categories outside of their usual share, the largest amount first."""
    found = []
    for name, part in categories.items():
        low, high = CATEGORY_SHARES_PCT[name]
        if part['percent_of_total'] > high:
            found.append({'category': name, 'issue': 'overspend', 'percent_of_total': part['percent_of_total'],
                          'usual_percent': [low, high],
                          'amount_usd': _tidy(part['cost_usd'] - total * high / 100, 2)})
        elif part['items'] and part['percent_of_total'] < low and not (
                name == 'measurement_calibration' and (owned_mic or not part['cost_usd'])):
            found.append({'category': name, 'issue': 'underspend', 'percent_of_total': part['percent_of_total'],
                          'usual_percent': [low, high],
                          'amount_usd': _tidy(total * low / 100 - part['cost_usd'], 2)})
    return sorted(found, key=lambda row: (row['issue'] != 'overspend', -row['amount_usd']))


def evaluate_bom_budget(payload):
    """The cost of a bill of materials against a budget, and what is missing from it.

    Required are ``items`` (1 to 100), ``budget_usd`` and ``topology``. An item has ``category`` (see ``CATEGORIES``),
    ``name``, ``qty``, ``unit_price_usd`` and optionally ``required`` (true). A price of 0 stands for something that is
    already there. ``measurement_mic`` and ``tweeter_protection_cap`` say whether these are there without being in the
    list; otherwise the category ``measurement_calibration`` and a capacitor named in ``cables_wiring`` count. A
    ``tweeter_protection_cap`` of false always wins: then no name in the list counts as protection.

    The checks are ``BUDGET_CHECKS``. A missing essential category fails, and so does a cost above the budget that
    remains without the optional items; an overspend that dropping optional items can cure is a warning.
    ``budget_delta_usd`` is the cost minus the budget, so it is positive when over the budget. ``verdict`` is
    ``incomplete``, ``over_budget``, ``over_budget_optional`` or ``within_budget``. ``drop_candidates`` never empties an
    essential category or removes the tweeter protection.
    """
    inputs, findings = _budget_inputs(payload), _Findings()
    budget, topology, owned_mic = inputs['budget_usd'], inputs['topology'], inputs['measurement_mic'] is True
    rows = [{'index': index, 'category': item['category'], 'name': item['name'], 'required': item['required'],
             'cost_usd': _tidy(item['qty'] * item['unit_price_usd'], 2)} for index, item in enumerate(inputs['items'])]
    total = _tidy(math.fsum(row['cost_usd'] for row in rows), 2)
    categories = {}
    for name in CATEGORIES:
        inside = [row for row in rows if row['category'] == name]
        cost = _tidy(math.fsum(row['cost_usd'] for row in inside), 2)
        categories[name] = {'items': len(inside), 'cost_usd': cost, 'essential': name in ESSENTIAL_CATEGORIES,
                            'percent_of_total': _tidy(100 * cost / total) if total else 0.0,
                            'percent_of_budget': _tidy(100 * cost / budget)}

    # Optional items may go, unless they are all there is of something that is needed.
    capacitors = [row for row in rows if _is_capacitor(row)]
    kept = {row['category'] for row in rows if row['required']}
    if owned_mic:
        kept.add('measurement_calibration')
    kept.add('acoustic_treatment')
    optional = [row for row in rows if not row['required'] and row['category'] in kept and row['cost_usd'] > 0
                and not (topology in BIAMP_TOPOLOGIES and row in capacitors)]
    delta = _tidy(total - budget, 2)
    core = _tidy(total - math.fsum(row['cost_usd'] for row in optional), 2)
    dropped = _drop_order(optional, delta)
    after = _tidy(total - math.fsum(row['cost_usd'] for row in dropped), 2)
    found = []
    if core > budget:
        found.append(('fail', f'The cost of {total:.2f} USD is {delta:.2f} USD over the budget; even without the '
                              f'optional items it is {core:.2f} USD.',
                      'Raise the budget or choose cheaper required items; do not save on protection or safety.'))
    elif delta > 0:
        found.append(('warn', f'The cost of {total:.2f} USD is {delta:.2f} USD over the budget.',
                      f'Drop or postpone: {_names(dropped)}. That leaves {after:.2f} USD.'))
    findings.add('budget', found, f'The cost of {total:.2f} USD is within the budget; {-delta:.2f} USD are left.')

    missing = [name for name in ESSENTIAL_CATEGORIES if not categories[name]['items']]
    findings.add('essential_categories', [('fail', f"Nothing is listed for: {', '.join(missing)}.",
                                           'Add the missing categories, at a price of 0 if they are already there.')]
                 if missing else [], 'Every essential category is there.')
    measured = owned_mic or categories['measurement_calibration']['items'] > 0
    findings.add('measurement', [] if measured else [
        ('warn', 'No measurement microphone is planned; DSP room calibration needs one.',
         'Add a measurement microphone to measurement_calibration.')], 'Measurement gear is planned or there.')
    if topology in BIAMP_TOPOLOGIES:
        stated = inputs['tweeter_protection_cap']
        protected = stated is True or (stated is not False and bool(capacitors))
        findings.add('tweeter_protection', [] if protected else [
            ('warn', f'tweeter_protection_cap is false, so {_names(capacitors)} in the list does not count; {topology} '
                     'needs tweeter protection capacitors before the first power-up.',
             'If the listed capacitors are for the tweeters, leave tweeter_protection_cap out.') if capacitors else
            ('warn', f'No tweeter protection capacitors are planned; {topology} needs them before the first power-up.',
             'Add series tweeter protection capacitors to cables_wiring.')],
            'Tweeter protection capacitors are planned or there.')
    else:
        protected = None
        findings.skip('tweeter_protection', f'{topology} does not drive tweeters directly.')

    bottlenecks = []
    if all(categories[name]['cost_usd'] for name in ESSENTIAL_CATEGORIES):
        bottlenecks = _bottlenecks(categories, total, owned_mic)
        findings.add('allocation', [
            ('warn', f"{row['category']} has {row['percent_of_total']:.1f} % of the cost; usual are "
                     f"{row['usual_percent'][0]} to {row['usual_percent'][1]} %.",
             f"Consider moving about {row['amount_usd']:.2f} USD "
             f"{'out of' if row['issue'] == 'overspend' else 'into'} {row['category']}.") for row in bottlenecks],
            'Every category has a usual share of the cost.')
    else:
        findings.skip('allocation', 'The shares say little while an essential category costs nothing.')
    verdict = ('incomplete' if missing else 'over_budget' if core > budget else 'over_budget_optional' if delta > 0
               else 'within_budget')
    return _report(
        'bom_budget', findings, verdict=verdict, topology=topology, budget_usd=budget, total_cost_usd=total,
        required_cost_usd=_tidy(math.fsum(row['cost_usd'] for row in rows if row['required']), 2),
        optional_cost_usd=_tidy(math.fsum(row['cost_usd'] for row in rows if not row['required']), 2),
        within_budget=delta <= 0, budget_delta_usd=delta, budget_delta_pct=_tidy(100 * delta / budget),
        items=rows, categories=categories, missing_categories=missing, measurement_planned=measured,
        tweeter_protection_planned=protected,
        largest_category=max(categories, key=lambda name: categories[name]['cost_usd']) if total else None,
        bottlenecks=bottlenecks, drop_candidates=[dict(row) for row in dropped], cost_after_drops_usd=after,
        inputs=inputs)


# ---- audit ---------------------------------------------------------------------------------------
_EVALUATORS = {'signal_chain': validate_signal_chain, 'bom_budget': evaluate_bom_budget}
_PLAN_FIELDS = ('kind', 'inputs', 'result')
_FLAGS = ('applied', 'live_sound_changed')
_VERDICT_FIELDS = ('ok', 'status', 'compatible', 'verdict', 'within_budget', 'checks', 'recommendations', 'warnings',
                   'violations', 'safety_note')
_SEVERITY = {'pass': 0, 'warn': 1, 'fail': 2}
_REDO = 'Do not use this result; make a new one from the real inputs.'


def _walk(root):
    """[(path, key, value)] of everything inside. Refuses what is too large, too deep, endless or not plain JSON."""
    found, stack = [], [('plan', None, root, 1)]
    while stack:
        path, key, value, depth = stack.pop()
        found.append((path, key, value))
        if type(value) in (dict, list, tuple):
            if depth > MAX_DEPTH:
                raise BomAdvisorError(f'the plan: is nested deeper than {MAX_DEPTH} levels', 'too_large')
            if len(found) + len(stack) + len(value) > MAX_NODES:
                raise BomAdvisorError(f'the plan: has more than {MAX_NODES} values', 'too_large')
            if type(value) is dict:
                for name, item in value.items():
                    if type(name) is not str or len(name) > MAX_KEY:
                        raise BomAdvisorError('the plan: has a field name that is no short text')
                    stack.append((f'{path}.{name}', name, item, depth + 1))
            else:
                stack.extend((f'{path}[{index}]', None, item, depth + 1) for index, item in enumerate(value))
        elif type(value) is str:
            if len(value) > MAX_TEXT:
                raise BomAdvisorError(f'the plan: has a text of more than {MAX_TEXT} characters', 'too_large')
        elif type(value) is float:
            if not math.isfinite(value):
                raise BomAdvisorError('the plan: has a NaN or an infinity')
        elif value is not None and type(value) not in (int, bool):
            raise BomAdvisorError('the plan: has a value that is not plain JSON')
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
            yield f'{path}: does not match the recomputed {expected:.10g}.'
    elif type(claimed) is not type(expected) or claimed != expected:
        yield f'{path}: does not match what the inputs give.'


def _hidden_risks(expected, claimed):
    """A claimed status that is better than what the inputs give."""
    status = claimed.get('status')
    rank = _SEVERITY.get(status, -1) if isinstance(status, str) else -1
    if rank < _SEVERITY[expected['status']]:
        yield (f"the inputs give the status {expected['status']}, which the result does not state. "
               + ' '.join(expected['violations'] or expected['warnings']))


def _add_failures(findings, name, texts, message, passed_on=()):
    found = [('fail', text, _REDO) for text in texts[:MAX_DIFFERENCES]]
    if len(texts) > MAX_DIFFERENCES:
        found.append(('fail', f'{name}: {len(texts) - MAX_DIFFERENCES} more differences.', _REDO))
    findings.add(name, found + [('warn', f'Stated risk: {text}', None) for text in passed_on], message)


def _audit(plan, findings, facts):
    """Adds the checks of AUDIT_CHECKS in their order, each as the last step of its stage."""
    if type(plan) is not dict:
        raise BomAdvisorError('the plan: must be an object with kind, inputs and result')
    nodes = _walk(plan)
    given = _object(plan, 'plan', _PLAN_FIELDS)
    kind = _choice(_required(given, 'kind', 'plan'), 'plan.kind', KINDS)
    inputs, result = _required(given, 'inputs', 'plan'), _required(given, 'result', 'plan')
    for name, value in (('inputs', inputs), ('result', result)):
        if type(value) is not dict:
            raise BomAdvisorError(f'plan.{name}: must be an object')
    facts['audited_kind'] = kind
    findings.add('structure', [], 'The plan is complete and readable.')

    changed = [f'plan.result.{flag}: is missing; it must be false.' for flag in _FLAGS if flag not in result]
    changed += [f'{path}: must be false; this advisor never changes anything.'
                for path, key, value in nodes if key in _FLAGS and value is not False]
    _add_failures(findings, 'read_only', changed, 'The result states that nothing was applied.')

    expected = _EVALUATORS[kind](inputs)
    facts['recomputed_status'] = expected['status']
    findings.add('inputs', [], 'The inputs are valid.')

    texts = {'figures': [], 'verdict': list(_hidden_risks(expected, result))}
    if any(key not in expected for key in result):
        texts['figures'].append('result: has an unknown field.')
    for key, value in expected.items():
        if key not in _FLAGS:
            texts['verdict' if key in _VERDICT_FIELDS else 'figures'] += (
                _differences(value, result[key], key) if key in result else [f'{key}: is missing.'])
    _add_failures(findings, 'figures', texts['figures'], 'The figures agree with the inputs.')
    # A stated risk is an honest result, so it is passed on as a warning.
    _add_failures(findings, 'verdict', texts['verdict'], 'The verdict agrees with the inputs.',
                  (*expected['violations'], *expected['warnings']))
    for advice in expected['recommendations']:
        findings.advise(advice)


def audit_bom_plan(payload):
    """Check a result of ``validate_signal_chain`` or ``evaluate_bom_budget``.

    The payload is ``{'kind': 'signal_chain' or 'bom_budget', 'inputs': {...}, 'result': {...}}``: the payload that was
    given to the function and the whole report it returned. Nothing else is accepted beside these three.

    Everything is worked out again from ``inputs``. A field that is missing, unknown or different fails, and so does a
    result that does not state exactly ``false`` for ``applied`` and ``live_sound_changed``. The audit relies on
    ``inputs``: it cannot tell whether those describe the real hardware.

    ``ok`` says that the result is genuine, **not** that the plan is good: an honest result with the status ``fail`` is
    ``ok`` with warnings. ``recomputed_status`` is the status of the plan itself, or None if it could not be worked out.

    This never raises: what cannot be read is a violation, and the checks that could not be made are ``skipped``.
    """
    findings, facts = _Findings(), {'audited_kind': None, 'recomputed_status': None}
    try:
        _audit(payload, findings, facts)
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        reason = (error.message if isinstance(error, BomAdvisorError)
                  else f'the plan could not be read completely ({type(error).__name__})')
        broken, *rest = AUDIT_CHECKS[len(findings.checks):]
        findings.add(broken, [('fail', reason, _REDO)], '')
        for name in rest:
            findings.skip(name, 'The plan could not be evaluated.')
    return _report('audit', findings, **facts)
