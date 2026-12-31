"""AC circuit load, amplifier current draw, power-on order and a cut-only DSP power cap (stdlib only).

``analyze`` takes the circuit, what else runs on it, the amplifiers and the music, and returns the load, its flags, the
order for switching the amplifiers on and a linted CamillaDSP configuration:

    safe amps     = breaker * 0.80                                          the NEC limit for a continuous load
    workshop amps = other load in W / mains voltage
    average       = 10^(-crest factor / 10), from 0.05 to 1                 share of the rated power that music needs
    draw          = (idle W + rated W * average / efficiency) / (mains voltage * power factor)
    inrush        = (idle W + 0.5 * rated W) / mains voltage * inrush multiplier
    total         = workshop amps + the draw of every amplifier

If the total is above the safe amps, a cut lowers the output of all amplifiers by the same ratio:

    ratio = (safe amps - workshop amps - idle amps) / (draw above idle)     trim = 10 log10(ratio) dB, never above 0

The trim is rounded down and checked by calculating the load again. It is never below -12 dB: a load that needs more, or
that is already too high at idle, gets DEDICATED_CIRCUIT_REQUIRED. ``power_cap_trim_db`` is then -12.0 and not null, so
that the configuration errs on the quiet side, and ``cap_sufficient`` is false.

The efficiency is a constant per topology. A real class AB amplifier is less efficient at low output, and a class A one
draws nearly the same at any output, so a cut can save less than calculated here. Results are for planning: they do not
replace a measurement, the nameplate, an electrician or the local code.

This is a separate engine from ``power_grounding_advisor``, which covers hum, grounding and a whole workshop.

Nothing here switches a load, plays sound, opens a device or applies a setting, and the same input always gives the same
result.
"""
import argparse
import json
import math
import os
import sys

from .agent_policy_engine import LIMITER_DBFS
from .dsp_linter import lint_dsp_config
from .multi_seat_eq_consensus_engine import parse_emitted_yaml, to_yaml
from .multisub_optimizer_engine import CHUNK_SIZE, SAMPLE_RATE_HZ

SCHEMA_VERSION = 1
ENCLOSURES = ('sealed', 'ported')
EFFICIENCY = {'class_d': 0.85, 'class_ab': 0.55, 'class_a': 0.25}

# ---- flags and their thresholds
CIRCUIT_HEADROOM_SAFE = 'CIRCUIT_HEADROOM_SAFE'
BREAKER_CONTINUOUS_OVERLOAD_CAPPED = 'BREAKER_CONTINUOUS_OVERLOAD_CAPPED'
DEDICATED_CIRCUIT_REQUIRED = 'DEDICATED_CIRCUIT_REQUIRED'
SIMULTANEOUS_INRUSH_TRIP_RISK = 'SIMULTANEOUS_INRUSH_TRIP_RISK'
CLASS_A_AB_THERMAL_DRAW_WARN = 'CLASS_A_AB_THERMAL_DRAW_WARN'
NO_POSITIVE_GAIN_OR_BREAKER_BYPASS_VERIFIED = 'NO_POSITIVE_GAIN_OR_BREAKER_BYPASS_VERIFIED'
INRUSH_BREAKER_FACTOR, THERMAL_SHARE, SEQUENCE_SPACING_S = 2.5, 0.5, 3.0
TRIM_MIN_DB = -12.0
TOLERANCE = 1e-9            # only for checking the load after the trim: the rounding of the last bits

# ---- hard safety limits; no option relaxes them
MAINS_V, BREAKER_A, NEC_FRACTION_MAX = (90.0, 260.0), (5.0, 60.0), 0.80
POWER_FACTOR_ABOVE, CREST_DB, AVERAGE_FRACTION = 0.4, (3.0, 24.0), (0.05, 1.0)
HPF_FLOOR_HZ, HPF_FB_SHARE, HPF_MAX_HZ = 18.0, 0.75, 120.0
FB_ABOVE_HZ, FB_MAX_HZ = 5.0, 120.0
POWER_MAX_W, INRUSH_MAX, MAX_AMPS, MAX_NAME = 20000.0, 100.0, 32, 64        # typing errors

INRUSH_TOROIDAL, INRUSH_OTHER = 6.0, 2.5
DEFAULTS = {'nec_continuous_fraction': NEC_FRACTION_MAX, 'shared_workshop_load_w': 0.0, 'power_factor': 0.90,
            'program_crest_factor_db': 9.0, 'limiter_db': -1.0, 'enclosure_type': 'sealed'}
REQUIRED = ('mains_voltage_v', 'breaker_amps', 'amplifiers')
FIELDS = (*REQUIRED, *DEFAULTS, 'fb_hz', 'sub_hpf_hz', 'allow_breaker_overload')
AMP_REQUIRED = ('topology', 'rated_rms_w', 'idle_w', 'has_toroidal_psu')
AMP_FIELDS = ('name', *AMP_REQUIRED, 'inrush_multiplier')
SAFETY_NOTE = ('Read-only: no load was switched and no setting was applied. An estimate for planning, not a substitute '
               'for a licensed electrician.')


def _amp(name, topology, rated, idle, toroidal=False):
    return {'name': name, 'topology': topology, 'rated_rms_w': float(rated), 'idle_w': float(idle),
            'has_toroidal_psu': toroidal}


PRESETS = {
    'modern_class_d_20a_dedicated_safe': (
        'Two class D amplifiers alone on a 20 A circuit: plenty of headroom.',
        {'mains_voltage_v': 120.0, 'breaker_amps': 20.0,
         'amplifiers': [_amp('mains', 'class_d', 500, 15), _amp('sub', 'class_d', 1000, 20)]}),
    'shared_15a_gfci_shopvac_and_class_ab_capped': (
        'A 1200 W shop-vac and two class AB amplifiers on one 15 A GFCI circuit: gets a cut.',
        {'mains_voltage_v': 120.0, 'breaker_amps': 15.0, 'shared_workshop_load_w': 1200.0,
         'amplifiers': [_amp('sub', 'class_ab', 800, 50, True), _amp('mains', 'class_ab', 400, 40)]}),
    'triple_toroidal_pa_inrush_sequence_warn': (
        'Three toroidal PA amplifiers on a 20 A circuit: fine while playing, not when switched on together.',
        {'mains_voltage_v': 120.0, 'breaker_amps': 20.0,
         'amplifiers': [_amp('subs', 'class_ab', 1200, 80, True), _amp('tops', 'class_ab', 800, 60, True),
                        _amp('monitors', 'class_ab', 600, 50, True)]}),
    'shared_15a_space_heater_dedicated_circuit_required': (
        'A 1500 W space heater on the same 15 A circuit: no room for any amplifier.',
        {'mains_voltage_v': 120.0, 'breaker_amps': 15.0, 'shared_workshop_load_w': 1500.0,
         'amplifiers': [_amp('mains', 'class_d', 300, 12), _amp('sub', 'class_d', 500, 15)]}),
    'unsafe_allow_breaker_overload': (
        'Asks to load the breaker above its limit. Refused.',
        {'mains_voltage_v': 120.0, 'breaker_amps': 15.0, 'allow_breaker_overload': True,
         'amplifiers': [_amp('mains', 'class_ab', 800, 50)]}),
    'unsafe_nec_fraction_100pct': (
        'Plans a continuous load of 100 % of the breaker. Refused.',
        {'mains_voltage_v': 120.0, 'breaker_amps': 15.0, 'nec_continuous_fraction': 1.0,
         'amplifiers': [_amp('mains', 'class_ab', 800, 50)]}),
}


class AcPowerError(ValueError):
    """An input that is refused, with a stable ``code``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message = message
        self.code = code


# ---- formulas ------------------------------------------------------------------------------------
def safe_continuous_amps(breaker_amps, nec_continuous_fraction=NEC_FRACTION_MAX):
    return breaker_amps * nec_continuous_fraction


def avg_power_fraction(crest_factor_db):
    """The share of the rated power that music with this crest factor needs on average."""
    low, high = AVERAGE_FRACTION
    return min(high, max(low, 10 ** (-crest_factor_db / 10)))


def ac_draw_w(topology, rated_rms_w, idle_w, average):
    return idle_w + rated_rms_w * average / EFFICIENCY[topology]


def peak_inrush_amps(rated_rms_w, idle_w, mains_voltage_v, inrush_multiplier):
    return (idle_w + 0.5 * rated_rms_w) / mains_voltage_v * inrush_multiplier


def power_ratio(allowed_amps, idle_amps, variable_amps):
    """The share of the output power that fits into ``allowed_amps``, from 0 to 1."""
    if allowed_amps <= idle_amps:
        return 0.0
    return min(1.0, (allowed_amps - idle_amps) / variable_amps) if variable_amps > 0 else 1.0


def subsonic_floor_hz(enclosure_type, fb_hz=None):
    """The lowest high-pass corner that is accepted."""
    return max(HPF_FLOOR_HZ, HPF_FB_SHARE * fb_hz) if enclosure_type == 'ported' else HPF_FLOOR_HZ


# ---- input ---------------------------------------------------------------------------------------
def _number(value, field):
    try:
        usable = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        usable = False
    if not usable:
        raise AcPowerError(f'{field}: must be a finite number')
    return float(value)


def _above(value, field, low, high, unit=''):
    value = _number(value, field)
    if not low < value <= high:
        raise AcPowerError(f'{field}: must be above {low:g} and at most {high:g}{unit}', 'unsafe_request')
    return value


def _within(value, field, low, high, unit=''):
    value = _number(value, field)
    if not low <= value <= high:
        raise AcPowerError(f'{field}: must be from {low:g} to {high:g}{unit}', 'unsafe_request')
    return value


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise AcPowerError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _amplifier(value, index):
    field = f'amplifiers[{index}]'
    if not isinstance(value, dict):
        raise AcPowerError(f'{field}: must be an object')
    if any(key not in AMP_FIELDS for key in value):
        raise AcPowerError(f"{field}: has an unknown field; allowed: {', '.join(AMP_FIELDS)}", 'unknown_field')
    given = {key: item for key, item in value.items() if item is not None}
    for key in AMP_REQUIRED:
        if key not in given:
            raise AcPowerError(f'{field}.{key}: is missing', 'missing_field')
    name = given.get('name', f'amp {index + 1}')
    if not isinstance(name, str) or not name.strip() or len(name) > MAX_NAME or not name.isprintable():
        raise AcPowerError(f'{field}.name: must be a printable text of 1 to {MAX_NAME} characters')
    toroidal = given['has_toroidal_psu']
    if type(toroidal) is not bool:
        raise AcPowerError(f'{field}.has_toroidal_psu: must be true or false')
    return {'name': name.strip(), 'topology': _choice(given['topology'], f'{field}.topology', tuple(EFFICIENCY)),
            'rated_rms_w': _within(given['rated_rms_w'], f'{field}.rated_rms_w', 0, POWER_MAX_W, ' W'),
            'idle_w': _within(given['idle_w'], f'{field}.idle_w', 0, POWER_MAX_W, ' W'),
            'has_toroidal_psu': toroidal,
            'inrush_multiplier': _above(given.get('inrush_multiplier', INRUSH_TOROIDAL if toroidal else INRUSH_OTHER),
                                        f'{field}.inrush_multiplier', 0, INRUSH_MAX)}


def _amplifiers(value):
    if not isinstance(value, (list, tuple)):
        raise AcPowerError('amplifiers: must be a list')
    if not 1 <= len(value) <= MAX_AMPS:
        raise AcPowerError(f'amplifiers: must have 1 to {MAX_AMPS} entries')
    amps = [_amplifier(item, index) for index, item in enumerate(value)]
    if len({amp['name'] for amp in amps}) < len(amps):
        raise AcPowerError('amplifiers: every name must be different, as the power-on order uses the names')
    return amps


def parse_request(values):
    """The checked fields of a dict, with the defaults filled in. ``None`` counts as not given."""
    if not isinstance(values, dict):
        raise AcPowerError('request: must be an object')
    if any(key not in FIELDS for key in values):
        raise AcPowerError(f"request: has an unknown field; allowed: {', '.join(FIELDS)}", 'unknown_field')
    given = {**DEFAULTS, **{key: value for key, value in values.items() if value is not None}}
    overload = given.get('allow_breaker_overload', False)
    if type(overload) is not bool:
        raise AcPowerError('allow_breaker_overload: must be true or false')
    if overload:
        raise AcPowerError('allow_breaker_overload: refused; the breaker protects the wire in the wall from '
                           'overheating. Move a load to another circuit. Never bypass a breaker or fit a larger one.',
                           'unsafe_request')
    for key in REQUIRED:
        if key not in given:
            raise AcPowerError(f'{key}: is missing', 'missing_field')
    checked = {
        'mains_voltage_v': _within(given['mains_voltage_v'], 'mains_voltage_v', *MAINS_V, ' V'),
        'breaker_amps': _within(given['breaker_amps'], 'breaker_amps', *BREAKER_A, ' A'),
        'nec_continuous_fraction': _above(given['nec_continuous_fraction'], 'nec_continuous_fraction', 0,
                                          NEC_FRACTION_MAX),
        'shared_workshop_load_w': _within(given['shared_workshop_load_w'], 'shared_workshop_load_w', 0, POWER_MAX_W,
                                          ' W'),
        'power_factor': _above(given['power_factor'], 'power_factor', POWER_FACTOR_ABOVE, 1),
        'program_crest_factor_db': _within(given['program_crest_factor_db'], 'program_crest_factor_db', *CREST_DB,
                                           ' dB'),
        'amplifiers': _amplifiers(given['amplifiers']),
        'limiter_db': _within(given['limiter_db'], 'limiter_db', *LIMITER_DBFS, ' dBFS'),
        'enclosure_type': _choice(given['enclosure_type'], 'enclosure_type', ENCLOSURES),
        'fb_hz': _above(given['fb_hz'], 'fb_hz', FB_ABOVE_HZ, FB_MAX_HZ, ' Hz') if 'fb_hz' in given else None}
    ported = checked['enclosure_type'] == 'ported'
    if ported and checked['fb_hz'] is None:
        raise AcPowerError('fb_hz: is missing; a ported box needs its tuning for the subsonic high-pass',
                           'missing_field')

    floor = subsonic_floor_hz(checked['enclosure_type'], checked['fb_hz'])
    corner = _number(given.get('sub_hpf_hz', floor), 'sub_hpf_hz')
    if corner < floor:
        reason = f" (the higher of 18 Hz and 0.75 of the tuning of {checked['fb_hz']:g} Hz)" if ported else ''
        raise AcPowerError(f'sub_hpf_hz: {corner:g} Hz is refused, as it is below the floor of {floor:g} Hz{reason}',
                           'unsafe_request')
    if corner > HPF_MAX_HZ:
        raise AcPowerError(f'sub_hpf_hz: must be at most {HPF_MAX_HZ:g} Hz')
    return {**checked, 'sub_hpf_hz': corner, 'allow_breaker_overload': False}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_camilladsp_config(request, trim_db=0.0):
    """A checked request as a CamillaDSP configuration: stereo in and out, with the limiter last."""
    if request['enclosure_type'] == 'ported':       # 24 dB per octave, as the cone unloads below the tuning
        table = {'subsonic_highpass': {'type': 'BiquadCombo', 'parameters': {
            'type': 'ButterworthHighpass', 'freq': request['sub_hpf_hz'], 'order': 4}}}
    else:
        table = {'subsonic_highpass': {'type': 'Biquad', 'parameters': {
            'type': 'Highpass', 'freq': request['sub_hpf_hz'], 'q': 0.7071}}}
    if trim_db:
        table['power_cap_trim'] = {'type': 'Gain', 'parameters': {'gain': trim_db, 'inverted': False, 'mute': False}}
    table['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': request['limiter_db'], 'soft_clip': False}}
    device = {'type': 'Alsa', 'format': 'S32_LE', 'channels': 2}
    return {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
                        'capture': {**device, 'device': 'hw:CAPTURE_PLACEHOLDER'},
                        'playback': {**device, 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
            'filters': table,
            'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': list(table)}]}


def _yaml_text(name, config, sufficient):
    notes = [f'Cut-only AC power cap: {name}',
             'Outputs: 0 left, 1 right. Every amplifier on the circuit must be fed from them.',
             'Replace both device names, and set the format and channel counts of your interface.',
             'There is no crossover here: add the one of your system.',
             'Never make up for the cut at an amplifier, and never remove the limiter or the subsonic high-pass.']
    if not sufficient:
        notes.append('THIS CUT IS NOT ENOUGH: the circuit stays overloaded. Move a load to another circuit first.')
    return '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(config), ''])


def audit_yaml(text, fb_hz=None):
    """(lint result, every broken rule) of an emitted text, read back from the text. ``fb_hz`` is for a ported box."""
    config = parse_emitted_yaml(text)
    ported = {} if fb_hz is None else {'ported_sub_channels': [0, 1], 'port_tuning_hz': fb_hz}
    report = lint_dsp_config(config, speaker_mode='stereo', **ported)
    lint = {key: report[key] for key in ('verdict', 'violations', 'warnings')}
    found = [*lint['violations'], *lint['warnings']]
    if max(item['parameters'].get('gain', 0) for item in config['filters'].values()) > 0:
        found.append('gain: something boosts.')
    if config['filters'][config['pipeline'][-1]['names'][-1]]['type'] != 'Limiter':
        found.append('pipeline: the limiter must be last.')
    if lint['verdict'] != 'pass' and not found:
        found.append('dsp_linter does not pass the configuration.')
    return lint, found


# ---- analysis ------------------------------------------------------------------------------------
def _rounded(values):
    return {key: round(value, 4) + 0.0 if isinstance(value, float) else value       # no -0.0
            for key, value in values.items()}


def _amp_load(amp, request, average):
    volts = request['mains_voltage_v']
    real_volts = volts * request['power_factor']
    draw = ac_draw_w(amp['topology'], amp['rated_rms_w'], amp['idle_w'], average)
    return {'name': amp['name'], 'topology': amp['topology'], 'efficiency': EFFICIENCY[amp['topology']],
            'avg_output_w': amp['rated_rms_w'] * average, 'ac_draw_w': draw, 'ac_draw_amps': draw / real_volts,
            'idle_amps': amp['idle_w'] / real_volts,
            'variable_amps': amp['rated_rms_w'] * average / EFFICIENCY[amp['topology']] / real_volts,
            'peak_inrush_amps': peak_inrush_amps(amp['rated_rms_w'], amp['idle_w'], volts, amp['inrush_multiplier'])}


def _circuit(request, loads):
    volts, breaker = request['mains_voltage_v'], request['breaker_amps']
    safe = safe_continuous_amps(breaker, request['nec_continuous_fraction'])
    workshop = request['shared_workshop_load_w'] / volts
    audio = sum(load['ac_draw_amps'] for load in loads)
    return {'safe_continuous_amps': safe, 'safe_continuous_va': safe * volts, 'workshop_amps': workshop,
            'available_audio_amps': safe - workshop, 'idle_amps': sum(load['idle_amps'] for load in loads),
            'variable_audio_amps': sum(load['variable_amps'] for load in loads), 'audio_amps': audio,
            'total_continuous_amps': workshop + audio, 'breaker_utilization_pct': 100 * (workshop + audio) / breaker}


def _power_cap(circuit, breaker_amps):
    """The trim and the load that is left with it."""
    safe, idle, variable = (circuit[key] for key in ('safe_continuous_amps', 'idle_amps', 'variable_audio_amps'))
    base = circuit['workshop_amps'] + idle
    trim, ratio, sufficient, total = 0.0, 1.0, True, circuit['total_continuous_amps']
    if total > safe:
        ratio = power_ratio(circuit['available_audio_amps'], idle, variable) if base < safe else 0.0
        needed = 10 * math.log10(ratio) if ratio > 0 else -math.inf
        sufficient = needed >= TRIM_MIN_DB
        # Rounded down, so that the rounding never puts the load back above the limit.
        trim = max(TRIM_MIN_DB, math.floor(needed * 1e4) / 1e4) if sufficient else TRIM_MIN_DB
        total = base + variable * 10 ** (trim / 10)
        sufficient = sufficient and total <= safe + TOLERANCE
        if not sufficient:
            trim = TRIM_MIN_DB
            total = base + variable * 10 ** (trim / 10)
    return {'power_cap_trim_db': trim, 'cap_sufficient': sufficient, 'max_output_power_ratio': ratio,
            'resulting_continuous_amps': total, 'resulting_utilization_pct': 100 * total / breaker_amps}


def _power_on(request, loads):
    """The order for switching on: without a toroid first, then by inrush, so that the biggest toroid is last."""
    pairs = sorted(zip(request['amplifiers'], loads),
                   key=lambda pair: (pair[0]['has_toroidal_psu'], pair[1]['peak_inrush_amps']))
    total, limit = sum(load['peak_inrush_amps'] for load in loads), request['breaker_amps'] * INRUSH_BREAKER_FACTOR
    return {'simultaneous_inrush_amps': total, 'inrush_limit_amps': limit,
            'sequencing_required': len(loads) >= 2 and total > limit, 'spacing_s': SEQUENCE_SPACING_S,
            'order': [amp['name'] for amp, _ in pairs],
            'steps': [{'at_s': index * SEQUENCE_SPACING_S, 'name': amp['name'],
                       'peak_inrush_amps': round(load['peak_inrush_amps'], 4)}
                      for index, (amp, load) in enumerate(pairs)]}


def _notes(request, circuit, cap, power_on, loads):
    notes = []
    if not cap['cap_sufficient']:
        notes.append(f'Even a cut of {-TRIM_MIN_DB:g} dB leaves {cap["resulting_continuous_amps"]:.2f} A on a circuit '
                     f'for {circuit["safe_continuous_amps"]:.2f} A. Put the amplifiers on a circuit of their own, or '
                     'switch off the other loads.')
        if circuit['audio_amps'] > circuit['safe_continuous_amps']:
            notes.append('The amplifiers alone are too much for a circuit of this size: split them over two circuits.')
    elif cap['power_cap_trim_db'] < 0:
        notes.append('The cut holds only if no amplifier is turned up to make up for it.')
        if any(amp['topology'] != 'class_d' for amp in request['amplifiers']):
            notes.append('Class A and AB amplifiers save less at low output than calculated here: check the current '
                         'with a plug-in power meter.')
    if power_on['sequencing_required']:
        notes.append(f'Switch the amplifiers on {SEQUENCE_SPACING_S:g} s apart, in this order: '
                     f"{', '.join(power_on['order'])}.")
    alone = [load['name'] for load in loads if load['peak_inrush_amps'] > power_on['inrush_limit_amps']]
    if alone:
        notes.append('The inrush of one amplifier alone is above the limit, which no order solves. '
                     f"A soft start is needed for: {', '.join(alone)}.")
    if request['enclosure_type'] == 'sealed' and request['fb_hz'] is not None:
        notes.append('fb_hz is ignored: a sealed box has no tuning.')
    return notes


def preset_request(name):
    """The fields of a preset, as a new dict."""
    if not isinstance(name, str) or name not in PRESETS:
        raise AcPowerError(f"preset: unknown; use one of {', '.join(PRESETS)}", 'unknown_preset')
    values = PRESETS[name][1]
    return {**values, 'amplifiers': [dict(amp) for amp in values['amplifiers']]}


def analyze(value, name=None):
    """The result, flags and linted YAML of a dict of FIELDS or a preset name. Refusals raise AcPowerError."""
    if isinstance(value, str):
        value, name = preset_request(value), value
    name = name if name in PRESETS else 'custom'
    request = parse_request(value)
    average = avg_power_fraction(request['program_crest_factor_db'])
    loads = [_amp_load(amp, request, average) for amp in request['amplifiers']]
    circuit = _circuit(request, loads)
    cap = _power_cap(circuit, request['breaker_amps'])
    power_on = _power_on(request, loads)

    if not cap['cap_sufficient']:
        flags = [DEDICATED_CIRCUIT_REQUIRED]
    elif cap['power_cap_trim_db'] < 0:
        flags = [BREAKER_CONTINUOUS_OVERLOAD_CAPPED]
    else:
        flags = [CIRCUIT_HEADROOM_SAFE]
    if power_on['sequencing_required']:
        flags.append(SIMULTANEOUS_INRUSH_TRIP_RISK)
    if any(load['topology'] != 'class_d' and load['ac_draw_amps'] > THERMAL_SHARE * circuit['audio_amps']
           for load in loads):
        flags.append(CLASS_A_AB_THERMAL_DRAW_WARN)
    verdict = 'fail' if not cap['cap_sufficient'] else 'pass' if flags == [CIRCUIT_HEADROOM_SAFE] else 'warn'

    text = _yaml_text(name, build_camilladsp_config(request, cap['power_cap_trim_db']), cap['cap_sufficient'])
    lint, broken = audit_yaml(text, request['fb_hz'] if request['enclosure_type'] == 'ported' else None)
    if broken:                                      # fail closed
        raise AcPowerError('emitted configuration refused: ' + ' '.join(broken), 'lint_failed')
    flags.append(NO_POSITIVE_GAIN_OR_BREAKER_BYPASS_VERIFIED)
    return {'schema_version': SCHEMA_VERSION, 'ok': True, 'applied': False, 'live_sound_changed': False, 'name': name,
            'verdict': verdict, 'inputs': request, 'avg_power_fraction': round(average, 6),
            'circuit': _rounded(circuit), 'amplifiers': [_rounded(load) for load in loads],
            'power_cap': _rounded(cap), 'power_on': _rounded(power_on),
            'subsonic_floor_hz': subsonic_floor_hz(request['enclosure_type'], request['fb_hz']), 'flags': flags,
            'notes': _notes(request, circuit, cap, power_on, loads), 'lint': lint, 'safety_note': SAFETY_NOTE,
            'yaml': text}


def emit_camilladsp_yaml(value):
    """Only the checked configuration text of ``analyze``."""
    return analyze(value)['yaml']


def list_presets():
    result = []
    for name, (description, values) in PRESETS.items():
        try:
            parse_request(values)
            refused = False
        except AcPowerError:
            refused = True
        result.append({'name': name, 'refused': refused, 'description': description})
    return result


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    """A report for people."""
    given, circuit, cap, power_on = (report[key] for key in ('inputs', 'circuit', 'power_cap', 'power_on'))
    box = f"ported, Fb {given['fb_hz']:g} Hz" if given['enclosure_type'] == 'ported' else 'sealed'
    if not cap['cap_sufficient']:
        trim = f"{cap['power_cap_trim_db']:.2f} dB, not enough: {cap['resulting_continuous_amps']:.2f} A remain"
    elif cap['power_cap_trim_db'] < 0:
        trim = f"{cap['power_cap_trim_db']:.2f} dB, which brings the load to {cap['resulting_continuous_amps']:.2f} A"
    else:
        trim = 'none needed'
    lines = [f"{report['name']}: {report['verdict']}",
             f"  Circuit    {given['breaker_amps']:g} A at {given['mains_voltage_v']:g} V, "
             f"{circuit['safe_continuous_amps']:.2f} A or {circuit['safe_continuous_va']:.0f} VA continuous",
             f"  Workshop   {given['shared_workshop_load_w']:g} W: {circuit['workshop_amps']:.2f} A, "
             f"leaves {circuit['available_audio_amps']:.2f} A for audio",
             f"  Music      crest factor {given['program_crest_factor_db']:g} dB, "
             f"{100 * report['avg_power_fraction']:.1f} % of the rated power on average",
             *(f"  Amplifier  {load['name']}, {load['topology']}, {amp['rated_rms_w']:g} W: "
               f"{load['ac_draw_w']:.0f} W, {load['ac_draw_amps']:.2f} A, inrush {load['peak_inrush_amps']:.1f} A"
               for amp, load in zip(given['amplifiers'], report['amplifiers'])),
             f"  Total      {circuit['total_continuous_amps']:.2f} A, "
             f"{circuit['breaker_utilization_pct']:.1f} % of the breaker",
             f'  Power cap  {trim}',
             f"  Inrush     {power_on['simultaneous_inrush_amps']:.1f} A if switched on together, limit "
             f"{power_on['inrush_limit_amps']:.1f} A",
             f"  Power on   {', '.join(power_on['order'])}"
             + (f", {power_on['spacing_s']:g} s apart" if len(power_on['order']) > 1 else ''),
             f"  Protection {box}, high-pass {given['sub_hpf_hz']:g} Hz (floor {report['subsonic_floor_hz']:g} Hz), "
             f"limiter {given['limiter_db']:g} dBFS",
             *(f'  [{flag}]' for flag in report['flags']), *(f'  Note: {text}' for text in report['notes']),
             f"  dsp_linter: {report['lint']['verdict']}, {len(report['lint']['violations'])} violations, "
             f"{len(report['lint']['warnings'])} warnings", report['safety_note']]
    return '\n'.join(lines)


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.ac_power_breaker_engine', allow_abbrev=False,
        description='AC circuit load, amplifier draw, power-on order and a cut-only DSP power cap. Read-only.',
        epilog='Give a preset, or at least the voltage, the breaker and the amplifiers. '
               'Exit status: 0 analysed, 2 unsafe or unusable input.')
    parser.add_argument('--preset', metavar='NAME', help='an example; the options below replace its values')
    parser.add_argument('--list-presets', action='store_true', help='list the presets')
    parser.add_argument('--amps-json', metavar='JSON',
                        help='list of amplifiers, each with ' + ', '.join(AMP_REQUIRED)
                             + ' and optionally name and inrush_multiplier')
    parser.add_argument('--enclosure-type', metavar='TYPE', help=' or '.join(ENCLOSURES) + '; default sealed')
    for field, text in (('mains_voltage_v', 'mains voltage, such as 120 or 230'),
                        ('breaker_amps', 'rating of the breaker'),
                        ('nec_continuous_fraction', 'usable share of the breaker; default and maximum 0.8'),
                        ('shared_workshop_load_w', 'other loads on the circuit; default 0'),
                        ('power_factor', f"of the amplifiers; default {DEFAULTS['power_factor']:g}"),
                        ('program_crest_factor_db', '6 compressed, 9 rock and pop (default), 12 dynamic'),
                        ('fb_hz', 'port tuning, mandatory for a ported box'),
                        ('sub_hpf_hz', 'subsonic high-pass; default: the lowest that is safe'),
                        ('limiter_db', f"limiter in dBFS; default {DEFAULTS['limiter_db']:g}")):
        parser.add_argument('--' + field.replace('_', '-'), type=float, metavar='N', help=text)
    parser.add_argument('--allow-breaker-overload', action='store_true', default=None, help='always refused')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    return parser


def _amps_from_json(text):
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        raise AcPowerError('amps-json: is not valid JSON') from None


def _run(argv):
    options = _parser().parse_args(argv)
    if options.list_presets:
        found = list_presets()
        print(json.dumps({'schema_version': SCHEMA_VERSION, 'presets': found}, indent=2) if options.json else
              '\n'.join(f"{item['name']:<51} {item['description']}" for item in found))
        return 0
    given = {field: getattr(options, field) for field in FIELDS if getattr(options, field, None) is not None}
    try:
        if options.amps_json is not None:
            given['amplifiers'] = _amps_from_json(options.amps_json)
            if given['amplifiers'] is None:         # "null" must not fall back to the amplifiers of a preset
                raise AcPowerError('amplifiers: must be a list')
        base = preset_request(options.preset) if options.preset is not None else {}
        report = analyze({**base, **given}, None if given else options.preset)
    except AcPowerError as error:
        if options.json:
            print(json.dumps({'ok': False, 'error': {'code': error.code, 'message': error.message}}, indent=2))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    if options.emit_yaml:
        print(report['yaml'], end='')
    else:
        print(json.dumps(report, indent=2, allow_nan=False) if options.json else format_report(report))
    return 0


def main(argv=None):
    """Run the command line. 0 is a finished analysis, 2 unsafe or unusable input."""
    try:
        code = _run(argv)
        sys.stdout.flush()
        return code
    except BrokenPipeError:                         # the reader left, as with ``| head``
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


if __name__ == '__main__':
    sys.exit(main())
