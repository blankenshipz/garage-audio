"""Gain structure and tweeter hiss budget of a DAC, a pad, an amplifier and a speaker (stdlib only).

Turning a loud chain down in the DSP lowers the music but not the noise behind it: the DAC and the amplifier hiss on at
full gain. The same cut made between DAC and amplifier (input knob, passive XLR/TRS pad) lowers the DAC noise as well.
``analyze`` calculates the idle hiss at the seat, how much of a digital cut can move into the analog domain, and
whether the DAC overdrives the amplifier.

Formulas, with every voltage in V RMS, Z the speaker impedance, P the rated power and d the distance in m:

* dac_full_scale_v = 0.7746 * 10^(dac_max_output_dbu / 20), as 0 dBu = 0.7746 V.
* DAC noise at the DAC      = dac_full_scale_v / 10^(dac_dynamic_range_db / 20)
* DAC noise at the speaker  = that * 10^((analog_attenuator_db + amp_voltage_gain_db) / 20)
* Amplifier noise           = sqrt(P * Z) / 10^(amp_snr_db / 20). The pad does not change it.
* Idle noise V_noise        = sqrt(DAC noise^2 + amplifier noise^2), as the two are not correlated.
* hiss_spl_1m_dba           = sensitivity + 10 * log10((V_noise^2 / Z) / 1 W)
* hiss_spl_seat_dba         = hiss_spl_1m_dba - 20 * log10(d)
* unclipped drive           = dac_full_scale_v * 10^((analog_attenuator_db + amp_voltage_gain_db) / 20)
* V_peak at 0 dBFS          = min(unclipped drive, sqrt(P * Z)): the amplifier clips at its rated power.
* max_peak_spl_seat_db      = sensitivity + 10 * log10((V_peak^2 / Z) / 1 W) - 20 * log10(d)
* digital_trim_needed_db    = min(0, target_peak_spl_seat_db - max_peak_spl_seat_db)
* recommended_analog_pad_db = analog_attenuator_db + digital_trim_needed_db
* hiss_reduction_db         = hiss at the seat now - hiss at the seat with the recommended pad
* amp_input_full_power_v    = sqrt(P * Z) / 10^(amp_voltage_gain_db / 20)
* amp_input_excess_db       = 20 * log10(dac_full_scale_v * 10^(analog_attenuator_db / 20) / amp_input_full_power_v)

A DAC that overdrives the amplifier hides behind the min() above: V_peak stays at rated power until the pad has taken up
the excess. So the trim that remains with the recommended pad is worked out from the *unclipped* drive:
digital_trim_after_pad_db = min(0, min(target, maximum with that pad) - unclipped level with that pad). It is 0 when the
pad does the whole job, and otherwise takes the excess that is left, so that the emitted trim never drives the
amplifier into clipping. ``full_pad_db`` is the pad that would leave no trim at all.

Assumptions: the dynamic range of the DAC and the SNR of the amplifier are A-weighted figures, and the speaker turns
the noise into sound with its rated sensitivity at all frequencies, so the result is read as dBA. The distance follows
the free field; a room holds the hiss up somewhat. The levels are those of a full-scale sine, as its RMS value. The amp
input knob is taken as a pad ahead of all amplifier noise. The limiter is protection and not part of the level.

Read-only, offline and deterministic: nothing here plays sound, opens a device, writes a file or applies a setting.
"""
import argparse
import copy
import json
import math
import sys

from .dsp_linter import lint_dsp_config
from .early_reflection_comb_filter_engine import to_yaml
from .target_curves import TargetCurveError, read_json_file

SCHEMA_VERSION = 1
KIND = 'gain_structure_hiss'
PROG = 'python3 -m garage_audio.gain_structure_hiss_engine'
DBU_REFERENCE_V = 0.7746
MAX_INPUT_BYTES = 64 * 1024

# (lowest, highest, unit) of every field, both included.
LIMITS = {
    'dac_max_output_dbu': (-20.0, 30.0, 'dBu'),
    'dac_dynamic_range_db': (1.0, 150.0, 'dB'),
    'analog_attenuator_db': (-120.0, 0.0, 'dB'),
    'amp_voltage_gain_db': (0.1, 60.0, 'dB'),
    'amp_rated_watts': (0.01, 20_000.0, 'W'),
    'amp_snr_db': (1.0, 150.0, 'dB'),
    'speaker_sensitivity_db_1w1m': (60.0, 125.0, 'dB'),
    'speaker_impedance_ohm': (0.5, 1000.0, 'ohm'),
    'listening_distance_m': (0.1, 100.0, 'm'),
    'target_peak_spl_seat_db': (40.0, 130.0, 'dB'),
    'room_ambient_noise_dba': (0.0, 120.0, 'dBA'),
    'camilladsp_gain_db': (-120.0, 0.0, 'dB'),
    'limiter_dbfs': (-12.0, -0.1, 'dBFS'),
}
DEFAULTS = {'camilladsp_gain_db': 0.0, 'limiter_dbfs': -1.0}
REQUIRED = tuple(name for name in LIMITS if name not in DEFAULTS)

# Judgements.
HISS_BELOW_AMBIENT_DB, HISS_MAX_DBA = 6.0, 25.0
INPUT_CLIP_MARGIN_DB, EXCESSIVE_TRIM_DB = 6.0, -24.0

SAFETY_NOTE = ('Read-only: nothing was played, changed or applied. Fit the pad or turn the amplifier down first, with '
               'the power off, and only then load a configuration with less digital cut: the other way round is louder.')


class GainStructureHissError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a GainStructureHissError."""
    return {'code': error.code, 'message': error.message}


# ---- presets -------------------------------------------------------------------------------------
def _preset(description, *values, **options):
    return {'description': description, 'values': {**dict(zip(REQUIRED, values, strict=True)), **options}}


# In the order of REQUIRED: DAC dBu, DAC range, pad, amp gain, watts, amp SNR, sensitivity, ohm, m, target, ambient.
PRESETS = {
    'pro_dac_high_gain_pa_horn_hiss': _preset(
        'balanced pro DAC straight into a high-gain PA amplifier with a horn, 2 m away',
        18.0, 115.0, 0.0, 32.0, 500.0, 100.0, 108.0, 8.0, 2.0, 100.0, 35.0),
    'consumer_dac_bookshelf_optimal': _preset(
        '2 V consumer DAC, a 100 W amplifier and bookshelf speakers',
        8.2, 110.0, 0.0, 26.0, 100.0, 100.0, 86.0, 8.0, 2.5, 95.0, 35.0),
    'umc_dac_overdriving_amp_input_clip': _preset(
        'balanced USB interface at full output into a 100 W amplifier with its knob fully open',
        16.0, 110.0, 0.0, 29.0, 100.0, 100.0, 88.0, 8.0, 3.0, 95.0, 35.0),
    'studio_monitor_pad_fixed_quiet': _preset(
        'pro DAC with a 20 dB passive pad into nearfield monitors',
        18.0, 115.0, -20.0, 29.0, 80.0, 105.0, 90.0, 4.0, 1.0, 100.0, 28.0),
    'unsafe_positive_analog_pad': _preset(
        'refused: a pad that amplifies by 6 dB',
        18.0, 115.0, 6.0, 29.0, 100.0, 100.0, 90.0, 8.0, 2.0, 95.0, 35.0),
    'unsafe_amp_gain_90db': _preset(
        'refused: an amplifier with 90 dB of gain',
        18.0, 115.0, 0.0, 90.0, 100.0, 100.0, 90.0, 8.0, 2.0, 95.0, 35.0),
}
DEFAULT_PRESET = 'consumer_dac_bookshelf_optimal'


def list_presets():
    """All presets by name, as a copy."""
    return copy.deepcopy(PRESETS)


def preset_values(name):
    """The input values of a preset, as a copy. An unknown name is refused; unsafe values are refused by analyze."""
    if type(name) is not str or name not in PRESETS:
        raise GainStructureHissError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return dict(PRESETS[name]['values'])


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name):
    low, high, unit = LIMITS[name]
    if type(value) not in (int, float) or not low <= value <= high:     # NaN fails every comparison
        raise GainStructureHissError(f'{name}: must be a number from {low:g} to {high:g} {unit}')
    return float(value) + 0.0                                           # no -0.0


def validate(values):
    """The complete inputs as floats, or GainStructureHissError for anything missing, unknown or unsafe."""
    if type(values) is not dict:
        raise GainStructureHissError('input: must be an object')
    for name in values:
        if name not in LIMITS:
            raise GainStructureHissError(f"input: unknown field {str(name)[:40]!r}; allowed: {', '.join(LIMITS)}",
                                         'unknown_field')
    missing = [name for name in REQUIRED if name not in values]
    if missing:
        raise GainStructureHissError(f"input: missing {', '.join(missing)}", 'missing_field')
    return {name: _number(values.get(name, DEFAULTS.get(name)), name) for name in LIMITS}


# ---- model ---------------------------------------------------------------------------------------
def _factor(db):
    return 10 ** (db / 20)


def dbu_to_vrms(dbu):
    return DBU_REFERENCE_V * _factor(dbu)


def dac_noise_v(full_scale_v, dynamic_range_db):
    """Self-noise at the output of the DAC."""
    return full_scale_v / _factor(dynamic_range_db)


def rated_voltage(watts, ohm):
    return math.sqrt(watts * ohm)


def amp_noise_v(watts, ohm, snr_db):
    """The amplifier's own noise at its output, from an SNR relative to rated power."""
    return rated_voltage(watts, ohm) / _factor(snr_db)


def rss(*voltages):
    """The sum of noise voltages that are not correlated."""
    return math.sqrt(math.fsum(value * value for value in voltages))


def spl_1m(volts, ohm, sensitivity_db):
    return sensitivity_db + 10 * math.log10(volts * volts / ohm)


def spl_at(level_1m, distance_m):
    return level_1m - 20 * math.log10(distance_m)


def _stage(inputs, pad_db):
    """Noise and drive with one pad, unrounded."""
    ohm, watts = inputs['speaker_impedance_ohm'], inputs['amp_rated_watts']
    gain, distance = inputs['amp_voltage_gain_db'], inputs['listening_distance_m']

    def seat(volts):
        return spl_at(spl_1m(volts, ohm, inputs['speaker_sensitivity_db_1w1m']), distance)

    full_scale, rated = dbu_to_vrms(inputs['dac_max_output_dbu']), rated_voltage(watts, ohm)
    at_dac = dac_noise_v(full_scale, inputs['dac_dynamic_range_db'])
    from_dac = at_dac * _factor(pad_db + gain)
    from_amp = amp_noise_v(watts, ohm, inputs['amp_snr_db'])
    noise = rss(from_dac, from_amp)
    drive, input_v, input_full = full_scale * _factor(pad_db + gain), full_scale * _factor(pad_db), rated / _factor(gain)
    peak = min(drive, rated)
    playing = min(drive * _factor(inputs['camilladsp_gain_db']), rated)
    return {'dac_full_scale_v': full_scale, 'dac_noise_at_dac_uv': at_dac * 1e6,
            'dac_noise_at_speaker_uv': from_dac * 1e6, 'amp_noise_uv': from_amp * 1e6,
            'combined_noise_uv': noise * 1e6,
            'hiss_spl_1m_dba': spl_1m(noise, ohm, inputs['speaker_sensitivity_db_1w1m']),
            'hiss_spl_seat_dba': seat(noise),
            'amp_input_v': input_v, 'amp_input_full_power_v': input_full,
            'amp_input_excess_db': 20 * math.log10(input_v / input_full),
            'peak_speaker_v': peak, 'max_peak_spl_seat_db': seat(peak), 'unclipped_peak_spl_seat_db': seat(drive),
            'current_peak_spl_seat_db': seat(playing)}


def compute(values):
    """Every figure of the model, unrounded: {'inputs', 'now', 'with_pad', 'plan'}."""
    inputs = validate(values)
    pad, target = inputs['analog_attenuator_db'], inputs['target_peak_spl_seat_db']
    now = _stage(inputs, pad)
    needed = min(0.0, target - now['max_peak_spl_seat_db'])
    recommended = pad + needed
    after = _stage(inputs, recommended)

    def clean_trim(stage):  # to the target, or to rated power if that is less
        return min(0.0, min(target, stage['max_peak_spl_seat_db']) - stage['unclipped_peak_spl_seat_db'])

    return {'inputs': inputs, 'now': now, 'with_pad': after, 'plan': {
        'digital_trim_needed_db': needed, 'recommended_analog_pad_db': recommended,
        'digital_trim_after_pad_db': clean_trim(after), 'full_pad_db': pad + clean_trim(now),
        'hiss_reduction_db': max(0.0, now['hiss_spl_seat_dba'] - after['hiss_spl_seat_dba']),
        'target_reachable': now['max_peak_spl_seat_db'] >= target}}


def hiss_limit_dba(ambient_dba):
    """The hiss level from which on it counts as audible."""
    return min(ambient_dba - HISS_BELOW_AMBIENT_DB, HISS_MAX_DBA)


def diagnose(hiss_seat_dba, ambient_dba, input_excess_db, digital_trim_db):
    """The findings [{'code', 'severity', 'message'}] of four figures; OPTIMAL_GAIN_STRUCTURE if there is no other."""
    found, limit = [], hiss_limit_dba(ambient_dba)

    def add(code, severity, message):
        found.append({'code': code, 'severity': severity, 'message': message})

    if hiss_seat_dba >= limit:
        add('AUDIBLE_TWEETER_HISS_RISK', 'warning',
            f'The idle hiss of {hiss_seat_dba:.1f} dBA at the seat reaches the limit of {limit:.1f} dBA for a room '
            f'with {ambient_dba:g} dBA.')
    if input_excess_db > INPUT_CLIP_MARGIN_DB:
        add('AMP_INPUT_CLIPPING_RISK', 'warning',
            f'At 0 dBFS the DAC gives the amplifier {input_excess_db:.1f} dB more than it needs for rated power; up to '
            f'{INPUT_CLIP_MARGIN_DB:g} dB is acceptable.')
    if digital_trim_db < EXCESSIVE_TRIM_DB:
        add('EXCESSIVE_DIGITAL_ATTENUATION', 'warning',
            f'The target level needs {digital_trim_db:.1f} dB of digital cut. More than {-EXCESSIVE_TRIM_DB:g} dB '
            'brings the music that much closer to the noise of the DAC.')
    if not found:
        add('OPTIMAL_GAIN_STRUCTURE', 'info',
            'The hiss is inaudible, the amplifier input is not overdriven and the digital cut is moderate.')
    return found


def _advice(data):
    now, after, plan, inputs = data['now'], data['with_pad'], data['plan'], data['inputs']
    found = []
    if plan['digital_trim_needed_db'] < -0.05:
        found.append(f"Set the amplifier knob or passive pad to {plan['recommended_analog_pad_db']:.1f} dB in total and "
                     f"use {_cut(plan['digital_trim_after_pad_db']):.2f} dB of digital trim: the hiss falls by "
                     f"{plan['hiss_reduction_db']:.1f} dB.")
    if after['amp_input_excess_db'] > INPUT_CLIP_MARGIN_DB:
        found.append(f"Even then the DAC can overdrive the amplifier by {after['amp_input_excess_db']:.1f} dB.")
    if plan['digital_trim_after_pad_db'] < -0.05:
        found.append(f"A pad of {plan['full_pad_db']:.1f} dB in total would take over the rest and need no digital trim.")
    if not plan['target_reachable']:
        found.append(f"The chain reaches {now['max_peak_spl_seat_db']:.1f} dB at the seat, not the target of "
                     f"{inputs['target_peak_spl_seat_db']:g} dB. Sit closer or use more sensitive speakers or more power.")
    if after['hiss_spl_seat_dba'] >= hiss_limit_dba(inputs['room_ambient_noise_dba']):
        source = ('the amplifier itself, which no input pad lowers: use a quieter amplifier'
                  if after['amp_noise_uv'] >= after['dac_noise_at_speaker_uv'] else 'the DAC: use a quieter one')
        found.append(f"The hiss stays audible with this pad, at {after['hiss_spl_seat_dba']:.1f} dBA. Most of it then "
                     f'comes from {source}.')
    return found


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _cut(trim_db):
    """A trim in steps of 0.01 dB, rounded to the quieter side."""
    return math.floor(round(trim_db, 6) * 100) / 100 + 0.0


def camilladsp_config(trim_db, limiter_dbfs=DEFAULTS['limiter_dbfs']):
    """A stereo CamillaDSP configuration with a cut-only trim and a limiter behind it, checked by the DSP linter."""
    gain, limit = _cut(_number(trim_db, 'camilladsp_gain_db')), _number(limiter_dbfs, 'limiter_dbfs')
    config = {
        'devices': {'samplerate': 48000, 'chunksize': 1024,
                    'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
                    'playback': {'type': 'Alsa', 'channels': 2, 'device': 'hw:PLAYBACK_PLACEHOLDER',
                                 'format': 'S32_LE'}},
        'filters': {'digital_trim': {'type': 'Gain', 'parameters': {'gain': gain, 'inverted': False}},
                    'output_limiter': {'type': 'Limiter', 'parameters': {'soft_clip': False, 'clip_limit': limit}}},
        'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': ['digital_trim', 'output_limiter']}]}
    lint = lint_dsp_config(config)
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        raise GainStructureHissError('Refused by the DSP linter: ' + '; '.join(lint['violations'] + lint['warnings']),
                                     'lint_failed')
    return config, {'verdict': lint['verdict'], 'violations': lint['violations'], 'warnings': lint['warnings']}


def _yaml_text(config, pad_db):
    return '\n'.join(['# gain_structure_hiss_engine: cut-only. Placeholder device names: replace them.',
                      f'# Only for an analog pad or amplifier knob at {pad_db:.2f} dB in total. Set that first.',
                      to_yaml(config)]) + '\n'


# ---- report --------------------------------------------------------------------------------------
def _tidy(values):
    return {name: value if type(value) is bool else round(value, 4) + 0.0 for name, value in values.items()}


def analyze(values, preset=None):
    """The JSON-ready report of one chain, or GainStructureHissError for missing or unsafe values."""
    data = compute(values)
    now, plan, inputs = data['now'], data['plan'], data['inputs']
    findings = diagnose(now['hiss_spl_seat_dba'], inputs['room_ambient_noise_dba'], now['amp_input_excess_db'],
                        plan['digital_trim_needed_db'])
    config, lint = camilladsp_config(plan['digital_trim_after_pad_db'], inputs['limiter_dbfs'])
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'applied': False, 'live_sound_changed': False, 'ok': True,
            'status': 'pass' if findings[0]['code'] == 'OPTIMAL_GAIN_STRUCTURE' else 'warn', 'preset': preset,
            'inputs': inputs, 'chain': _tidy(now), 'recommendation': _tidy(plan),
            'chain_with_recommended_pad': _tidy(data['with_pad']),
            'flags': [item['code'] for item in findings], 'findings': findings, 'advice': _advice(data),
            'camilladsp': {'config': config, 'yaml': _yaml_text(config, plan['recommended_analog_pad_db']),
                           'lint': lint},
            'safety_note': SAFETY_NOTE}


def analyze_preset(name=DEFAULT_PRESET):
    return analyze(preset_values(name), name)


def emit_camilladsp_yaml(values):
    """The checked YAML for a chain, for use with the recommended pad."""
    return analyze(values)['camilladsp']['yaml']


def format_report(report):
    chain, plan, inputs = report['chain'], report['recommendation'], report['inputs']
    lines = [f"Gain structure: {report['status'].upper()} ({report['preset'] or 'own values'})",
             f"  DAC full scale   {chain['dac_full_scale_v']:.3f} V RMS",
             f"  Idle noise       DAC {chain['dac_noise_at_speaker_uv']:.1f} uV, amplifier {chain['amp_noise_uv']:.1f} uV, "
             f"together {chain['combined_noise_uv']:.1f} uV",
             f"  Tweeter hiss     {chain['hiss_spl_1m_dba']:.1f} dBA at 1 m, {chain['hiss_spl_seat_dba']:.1f} dBA at the "
             f"seat; room {inputs['room_ambient_noise_dba']:g} dBA",
             f"  Peak at 0 dBFS   {chain['max_peak_spl_seat_db']:.1f} dB at the seat, target "
             f"{inputs['target_peak_spl_seat_db']:g} dB",
             f"  Amplifier input  {chain['amp_input_v']:.3f} V, full power at {chain['amp_input_full_power_v']:.3f} V "
             f"({chain['amp_input_excess_db']:+.1f} dB)",
             f"  Digital trim     {plan['digital_trim_needed_db']:.1f} dB with the pad at "
             f"{inputs['analog_attenuator_db']:.1f} dB",
             f"  Recommended pad  {plan['recommended_analog_pad_db']:.1f} dB, then "
             f"{plan['digital_trim_after_pad_db']:.1f} dB of digital trim",
             f"  Hiss reduction   {plan['hiss_reduction_db']:.1f} dB, to "
             f"{report['chain_with_recommended_pad']['hiss_spl_seat_dba']:.1f} dBA at the seat",
             'Findings:', *(f"  [{item['severity'].upper()}] {item['code']}: {item['message']}"
                            for item in report['findings'])]
    if report['advice']:
        lines += ['Advice:', *(f'  - {text}' for text in report['advice'])]
    return '\n'.join([*lines, report['safety_note']])


# ---- command line --------------------------------------------------------------------------------
class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")


def _parser():
    parser = _Parser(prog=PROG, allow_abbrev=False,
                     description='Calculate the tweeter hiss and gain structure of an audio chain. Read-only.',
                     epilog='Exit status: 0 analyzed, also with risks; 2 unsafe or invalid values or wrong arguments.')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--preset', metavar='NAME', help=f'a preset (default: {DEFAULT_PRESET})')
    source.add_argument('--input', metavar='PATH', help='a JSON file with one object of input values')
    source.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print the whole report as JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print the CamillaDSP configuration as YAML')
    return parser


def main(argv=None):
    """0 for an analysis, whatever it flags; 2 for a refusal."""
    options = _parser().parse_args(argv)
    if options.list_presets:
        print(json.dumps(list_presets(), indent=2) if options.json else '\n'.join(
            ['Presets:', *(f"  {name:<36} {item['description']}" for name, item in PRESETS.items())]))
        return 0
    try:
        if options.input is not None:
            try:
                values = read_json_file(options.input, '--input', MAX_INPUT_BYTES)
            except TargetCurveError as error:
                raise GainStructureHissError(str(error), error.code) from None
            report = analyze(values)
        else:
            report = analyze_preset(DEFAULT_PRESET if options.preset is None else options.preset)
    except GainStructureHissError as error:
        print(f'error: {error.code}: {error.message}', file=sys.stderr)
        if options.json:
            print(json.dumps(error_payload(error), indent=2))
        return 2
    if options.emit_yaml:
        print(report['camilladsp']['yaml'], end='')
    else:
        print(json.dumps(report, indent=2, allow_nan=False) if options.json else format_report(report))
    return 0


if __name__ == '__main__':
    sys.exit(main())
