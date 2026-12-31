#!/usr/bin/env python3
"""Check a turntable, tape deck or mixer chain into a USB ADC: phono stage, rumble filter, ADC headroom and hum.

    python3 examples/analog-input/verify_analog_chain.py [--preset NAME] [--format table|json] [--adc-max-vrms V] [...]

Standard library only. Read-only: it records nothing, plays nothing, writes nothing and applies nothing. It judges
stated values and is no measurement. The values of the presets are examples, not your equipment: replace them with
those of your data sheets.

Every judgement comes from garage_audio.analog_input_advisor. The output of the phono preamp is the source of the ADC,
so another preamp gain also changes the ADC headroom. The only rule of this script is which high-pass corner counts as
a rumble filter: see RUMBLE_HPF_HZ.

A turntable that feeds a ported subwoofer without a rumble filter fails. A filter that is not stated counts as missing.

Exit status: 0 = pass or warn, 1 = fail, 2 = an option cannot be used.
"""
import argparse
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))  # so that it also runs from another directory

from garage_audio.analog_input_advisor import (ADC_LIMITS, PHONO_LIMITS, SUBSONIC_FILTER_HZ, AnalogInputAdvisorError,
                                               audit_analog_input_plan, error_payload, evaluate_adc_headroom,
                                               evaluate_ground_loop_and_hum, plan_phono_stage)
from garage_audio.gain_staging import dbu_to_vrms, vrms_to_dbu

# The corners that count as a rumble filter, both ends allowed. The advisor recommends 18 to 20 Hz, and 20 to 30 Hz is
# common in preamps and DSPs. Below that a filter leaves too much of the rumble, and above it cuts into the bass, so it
# was probably meant for something else.
RUMBLE_HPF_HZ = (float(SUBSONIC_FILTER_HZ[0]), 30.0)
MAX_HPF_HZ = 20000.0                        # above that it is no audio high-pass but a typing error

# Example values, not products. ``phono``, ``adc`` and ``hum`` are fields of the advisor. With a phono section the
# source level of the ADC is worked out from it. ``rumble_hpf_hz`` is None where no filter is stated.
PRESETS = {
    'mm-turntable-ported-sub': {
        'description': 'moving-magnet turntable, MM phono preamp, USB interface, ported subwoofer',
        'phono': {'cartridge_type': 'mm', 'output_mv_at_5cms': 5.0, 'recommended_load_pf': [100.0, 300.0],
                  'tonearm_cable_pf': 100.0, 'preamp_input_pf': 100.0,
                  'preamp_gain_db': 40.0, 'preamp_overload_mv_1khz': 100.0,     # usual for an MM input
                  'has_ported_sub': True},
        'rumble_hpf_hz': 20.0,
        'adc': {'source_peak_crest_db': 18.0, 'adc_max_input_dbu': 18.0, 'adc_dynamic_range_db': 110.0,
                'input_pad_db': 0.0, 'preamp_gain_db': 0.0},
        'hum': {'connection_type': 'unbalanced_rca', 'cable_length_m': 1.2, 'separate_ac_outlets': False,
                'is_phono_run': True, 'has_phono_ground_wire': True}},
    'mc-turntable-sealed-sub': {
        'description': 'low-output moving-coil turntable, MC phono preamp, USB interface, sealed subwoofer',
        'phono': {'cartridge_type': 'mc_low', 'output_mv_at_5cms': 0.4, 'coil_impedance_ohm': 10.0,
                  'preamp_gain_db': 60.0, 'preamp_overload_mv_1khz': 10.0,      # an MC input overloads much earlier
                  'has_ported_sub': False},
        'rumble_hpf_hz': None,
        'adc': {'source_peak_crest_db': 18.0, 'adc_max_input_dbu': 18.0, 'adc_dynamic_range_db': 110.0,
                'input_pad_db': 0.0, 'preamp_gain_db': 0.0},
        'hum': {'connection_type': 'unbalanced_rca', 'cable_length_m': 1.2, 'separate_ac_outlets': False,
                'is_phono_run': True, 'has_phono_ground_wire': True}},
    'tape-deck-line': {
        'description': 'cassette deck, consumer line output at -10 dBV, simple USB ADC',
        'phono': None, 'rumble_hpf_hz': None,
        'adc': {'source_standard': 'consumer_minus10dbv', 'source_peak_crest_db': 12.0,     # tape saturates early
                'adc_max_input_dbu': 8.2,                                                   # about 2 Vrms
                'adc_dynamic_range_db': 100.0, 'input_pad_db': 0.0, 'preamp_gain_db': 0.0},
        'hum': {'connection_type': 'unbalanced_rca', 'cable_length_m': 2.0, 'separate_ac_outlets': False}},
    'mixer-aux-send': {
        'description': 'workshop mixer, balanced aux send at +4 dBu, long cable from another outlet',
        'phono': None, 'rumble_hpf_hz': None,
        'adc': {'source_standard': 'pro_plus4dbu', 'source_peak_crest_db': 18.0, 'adc_max_input_dbu': 20.0,
                'adc_dynamic_range_db': 110.0, 'input_pad_db': 6.0, 'preamp_gain_db': 0.0},
        'hum': {'connection_type': 'balanced_trs', 'cable_length_m': 10.0, 'separate_ac_outlets': True}},
}
DEFAULT_PRESET = 'mm-turntable-ported-sub'
SEVERITY = {'pass': 0, 'warn': 1, 'fail': 2}


# ---- input ---------------------------------------------------------------------------------------
def number(low, high, unit):
    """An argparse type for a finite number from ``low`` to ``high``; without ``low`` it must be above 0."""
    def parse(text):
        try:
            value = float(text)
        except ValueError:
            raise argparse.ArgumentTypeError('must be a number') from None
        if not math.isfinite(value):
            raise argparse.ArgumentTypeError('must be a finite number')
        if value > high or (value <= 0 if low is None else value < low):
            raise argparse.ArgumentTypeError(f"must be {'above 0' if low is None else f'from {low:g}'} "
                                             f"{'and at most' if low is None else 'to'} {high:g} {unit}")
        return value
    return parse


def is_given(value):
    return value is not None and value is not False         # 0 is a value, although 0 == False


def make_parser():
    parser = argparse.ArgumentParser(
        description='Check an analog capture chain: phono stage, rumble filter, ADC headroom and hum risk.',
        epilog='Read-only and no measurement: stated values are judged, and nothing is recorded, played or applied. '
               'Exit status: 0 = pass or warn, 1 = fail, 2 = an option cannot be used.',
        allow_abbrev=False)
    parser.add_argument('--preset', choices=tuple(PRESETS), default=DEFAULT_PRESET,
                        help=f'example chain to start from (default: {DEFAULT_PRESET})')
    parser.add_argument('--format', choices=('table', 'json'), default='table',
                        help='plain text or one JSON object (default: table)')

    low, high = RUMBLE_HPF_HZ
    rumble = parser.add_mutually_exclusive_group()
    rumble.add_argument('--rumble-hpf-hz', type=number(None, MAX_HPF_HZ, 'Hz'), metavar='HZ',
                        help=f'corner of the subsonic high-pass that is in place. {low:g} to {high:g} Hz counts as a '
                             f'rumble filter: the advisor recommends {SUBSONIC_FILTER_HZ[0]} to '
                             f'{SUBSONIC_FILTER_HZ[1]} Hz (SUBSONIC_FILTER_HZ), and 20 to 30 Hz is common. A lower '
                             'corner leaves too much rumble and a higher one cuts into the bass, so any other corner '
                             'is reported and does not count as a filter')
    rumble.add_argument('--no-rumble-hpf', action='store_true', help='there is no subsonic high-pass')

    maximum = parser.add_mutually_exclusive_group()
    limits = ADC_LIMITS['adc_max_input_dbu']
    maximum.add_argument('--adc-max-vrms', type=number(*map(dbu_to_vrms, limits), 'Vrms'), metavar='VRMS',
                         help='sine level at 0 dBFS of the ADC in volts RMS; converted to dBu')
    maximum.add_argument('--adc-max-dbu', type=number(*limits, 'dBu'), metavar='DBU',
                         help='the same in dBu; give only one of the two')

    parser.add_argument('--preamp-gain-db', type=number(*PHONO_LIMITS['preamp_gain_db'], 'dB'), metavar='DB',
                        help='gain of the phono preamp at 1 kHz; only for a turntable')
    parser.add_argument('--adc-input-pad-db', type=number(*ADC_LIMITS['input_pad_db'], 'dB'), metavar='DB',
                        help='attenuation before the ADC, as a positive number')
    parser.add_argument('--interface-preamp-gain-db', type=number(*ADC_LIMITS['preamp_gain_db'], 'dB'), metavar='DB',
                        help='gain of the audio interface before the ADC')
    parser.add_argument('--no-ground-wire', action='store_true',
                        help='the ground wire of the turntable is not connected; only for a turntable')
    return parser


# ---- plan ----------------------------------------------------------------------------------------
def is_rumble_filter(corner_hz):
    """Whether this corner counts as a rumble filter; None, for not stated, does not."""
    return corner_hz is not None and RUMBLE_HPF_HZ[0] <= corner_hz <= RUMBLE_HPF_HZ[1]


def make_plan(options):
    """(the plan for the audit, the corner of the rumble filter or None). Raises an AnalogInputAdvisorError."""
    preset = PRESETS[options.preset]
    adc, hum = dict(preset['adc']), dict(preset['hum'])
    corner = None if options.no_rumble_hpf else (
        preset['rumble_hpf_hz'] if options.rumble_hpf_hz is None else options.rumble_hpf_hz)

    if options.adc_max_vrms is not None:
        adc['adc_max_input_dbu'] = vrms_to_dbu(options.adc_max_vrms)
    if options.adc_max_dbu is not None:
        adc['adc_max_input_dbu'] = options.adc_max_dbu
    if options.adc_input_pad_db is not None:
        adc['input_pad_db'] = options.adc_input_pad_db
    if options.interface_preamp_gain_db is not None:
        adc['preamp_gain_db'] = options.interface_preamp_gain_db

    if preset['phono'] is None:
        for name in ('preamp_gain_db', 'no_ground_wire'):
            if is_given(getattr(options, name)):
                raise AnalogInputAdvisorError(f"--{name.replace('_', '-')}: {options.preset} has no phono stage")
        return {'source_is_vinyl': False, 'adc': adc, 'hum': hum}, corner

    phono = {**preset['phono'], 'has_subsonic_filter': is_rumble_filter(corner)}
    if options.preamp_gain_db is not None:
        phono['preamp_gain_db'] = options.preamp_gain_db
    if options.no_ground_wire:
        hum['has_phono_ground_wire'] = False
    adc['source_nominal_vrms'] = plan_phono_stage(phono)['nominal_output_vrms']
    return {'source_is_vinyl': True, 'has_subsonic_filter': phono['has_subsonic_filter'],
            'phono': phono, 'adc': adc, 'hum': hum}, corner


def judge_corner(corner_hz, is_vinyl):
    """What this script says about the corner. A stated one that does not count warns, whatever the subwoofer is."""
    low, high = RUMBLE_HPF_HZ
    counts, status = is_rumble_filter(corner_hz), 'pass'
    if not is_vinyl:
        status, message = 'skipped', 'The source is not a turntable, so no rumble filter is needed.'
    elif corner_hz is None:
        status, message = 'skipped', 'No high-pass is stated.'
    elif counts:
        message = f'The high-pass at {corner_hz:g} Hz counts as a rumble filter.'
    else:
        status = 'warn'
        message = (f'The high-pass at {corner_hz:g} Hz is outside of {low:g} to {high:g} Hz and does not count as a '
                   'rumble filter.')
    return {'corner_hz': corner_hz, 'counts_as_filter': counts, 'accepted_hz': [low, high], 'status': status,
            'message': message}


def evaluate(options):
    """The whole report, ready for JSON. Raises an AnalogInputAdvisorError if the advisor refuses a value."""
    plan, corner = make_plan(options)
    # The audit reports a refused value as a failed chain. Here it is a wrong option, so these may raise first.
    evaluate_adc_headroom(plan['adc'])
    evaluate_ground_loop_and_hum(plan['hum'])
    audit = audit_analog_input_plan(plan)
    rumble = judge_corner(corner, plan['source_is_vinyl'])
    status = max(audit['status'], 'warn' if rumble['status'] == 'warn' else 'pass', key=SEVERITY.__getitem__)
    issues = [{key: issue[key] for key in ('check', 'severity', 'message')} for issue in audit['issues']]
    if rumble['status'] == 'warn':
        issues.append({'check': 'rumble_hpf_corner', 'severity': 'warn', 'message': rumble['message']})
    return {'preset': options.preset, 'description': PRESETS[options.preset]['description'], 'status': status,
            'ok': status != 'fail', 'applied': False, 'measured': False,
            'note': 'Read-only and no measurement. The preset holds example values, not your equipment.',
            'overrides': {name: value for name, value in vars(options).items()
                          if name not in ('preset', 'format') and is_given(value)},
            'inputs': plan, 'rumble_hpf': rumble, 'issues': issues, 'recommendations': audit['recommendations'],
            'audit': audit}


# ---- report --------------------------------------------------------------------------------------
def section(title):
    print(f'\n== {title} ==')


def line(name, status, text):
    print(f'{name:<18}{status.upper():<9}{text}')


def hundredths(value, up=False):
    """Two decimals, cut to the unfavourable side like the messages of the advisor, so that both show one number."""
    scaled = round(value * 100, 4)
    return f'{(math.ceil(scaled) if up else math.floor(scaled)) / 100 + 0.0:.2f}'


def print_phono(report):
    phono = report['audit']['sections']['phono']
    section('Phono stage')
    if phono is None:
        print('None: this is a line-level source.')
        return
    inputs, checks = phono['inputs'], {check['name']: check for check in phono['checks']}
    print(f"Cartridge         {inputs['cartridge_type']}, {inputs['output_mv_at_5cms']:g} mV at 5 cm/s, "
          f"{'ported' if inputs['has_ported_sub'] else 'sealed'} subwoofer")
    print(f"Preamp            {inputs['preamp_gain_db']:.1f} dB of gain (ideal {phono['ideal_gain_db']:.1f} dB), "
          f"{phono['nominal_output_vrms']:.4f} Vrms nominal output")
    for title, name in (('Phono gain', 'gain'), ('Overload margin', 'overload_margin'),
                        ('Capacitive load', 'capacitive_load'), ('Resistive load', 'resistive_load')):
        line(title, checks[name]['status'], checks[name]['message'])


def print_report(report):
    audit = report['audit']
    checks, adc, hum = {check['name']: check for check in audit['checks']}, audit['sections']['adc'], \
        audit['sections']['hum']
    print('Analog capture chain check. Read-only: nothing is recorded, played or applied. This is no measurement.')
    print(f"Preset: {report['preset']} ({report['description']})")
    print('EXAMPLE VALUES, not your equipment, are used for everything that you did not give as an option.')
    for name, value in report['overrides'].items():
        print(f"Your value: --{name.replace('_', '-')}{'' if value is True else f' {value:g}'}")

    print_phono(report)

    section('Subsonic rumble filter')
    line('High-pass corner', report['rumble_hpf']['status'], report['rumble_hpf']['message'])
    line('Rumble filter', checks['subsonic_filter']['status'], checks['subsonic_filter']['message'])

    section('ADC headroom')
    print(f"Source            {adc['source_vrms']:.4f} Vrms ({adc['source_dbu']:.2f} dBu), "
          f"{adc['inputs']['preamp_gain_db']:g} dB of gain, {adc['inputs']['input_pad_db']:g} dB of pad")
    print(f"ADC maximum       {adc['inputs']['adc_max_input_dbu']:.2f} dBu at 0 dBFS")
    print(f"Nominal level     {hundredths(adc['nominal_dbfs'])} dBFS")
    print(f"Peak level        {hundredths(adc['peak_dbfs'], up=True)} dBFS")
    print(f"Headroom          {hundredths(adc['headroom_db'])} dB")
    for title, check in zip(('Clip risk', 'Noise distance'), adc['checks']):
        line(title, check['status'], check['message'])

    section('Hum')
    line('Hum risk', checks['hum']['status'],     # of the audit: hum is a nuisance, so there it only warns
         f"{hum['verdict']}, score {hum['risk_score']}: "
         + (', '.join(item['factor'] for item in hum['score_factors']) or 'nothing found'))

    section('Issues')
    for issue in report['issues']:
        print(f"{issue['severity'].upper()}: {issue['message']}")
    if not report['issues']:
        print('None')

    section('Recommendations')
    for text in report['recommendations']:
        print(f'- {text}')

    section('Safety')
    print(audit['safety_note'])
    print(f"Verdict: {report['status'].upper()}")


# ---- command line --------------------------------------------------------------------------------
def main(argv=None):
    parser = make_parser()
    options = parser.parse_args(argv)
    try:
        report = evaluate(options)
    except AnalogInputAdvisorError as error:
        parser.error(f"these values cannot be used: {error_payload(error)['message']}")     # exits with 2
    if options.format == 'json':
        print(json.dumps(report, indent=2, allow_nan=False))
    else:
        print_report(report)
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
