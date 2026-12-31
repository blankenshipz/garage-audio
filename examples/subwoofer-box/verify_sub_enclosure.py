#!/usr/bin/env python3
"""Subwoofer Box & Subsonic Verifier: a sealed or ported subwoofer cabinet and the high-pass filter that protects it.

Read-only and standard library only: no network, no file writes, no audio device. The cabinet is judged by
garage_audio.enclosure_advisor, and the CamillaDSP chain of a ported one also by garage_audio.dsp_linter. The worst
verdict counts.

  python3 examples/subwoofer-box/verify_sub_enclosure.py
  python3 examples/subwoofer-box/verify_sub_enclosure.py --preset ported-15in-protected --power-watts 200
  python3 examples/subwoofer-box/verify_sub_enclosure.py --preset ported-15in-unprotected --format json

A ported subwoofer without a subsonic high-pass, or with one below 0.65 times the tuning, is always a FAIL: below the
tuning nothing holds the cone. The design function of the advisor fills in a missing filter, but its audit does not, so
the verdict is that of the audit.

--box-liters and --port-tuning-hz design another cabinet, with the port and the filter that the advisor recommends for
it. --power-watts, --hpf-hz and --no-hpf leave the cabinet and its port as they are.

Exit status: 0 for PASS or WARN; 1 for FAIL; 2 for an invalid option or value.
Advisors: docs/enclosure-advisor.md and docs/dsp-linter.md
"""
import argparse
import json
import math
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import dsp_linter, enclosure_advisor as advisor  # noqa: E402

SCHEMA_VERSION = 1
STATUSES = ('PASS', 'WARN', 'FAIL')
STATUS_OF = {'pass': 'PASS', 'warn': 'WARN', 'fail': 'FAIL'}    # any other verdict is a FAIL
HPF_TYPE = 'butterworth_24'             # the one that build_dsp_config makes

DEFAULT_PRESET = 'sealed-12in-garage'
PRESETS = {
    'sealed-12in-garage': {
        'about': '12 inch subwoofer in a sealed cabinet, designed by the advisor for a Qtc of '
                 f'{advisor.DEFAULT_QTC:g}',
        'driver': 'sealed_sub_12in', 'alignment': 'sealed', 'hpf': False},
    'ported-15in-protected': {
        'about': '15 inch subwoofer in a ported cabinet, with the subsonic high-pass that the advisor recommends',
        'driver': 'ported_sub_15in', 'alignment': 'ported', 'hpf': True},
    'ported-15in-unprotected': {
        'about': 'the same ported 15 inch cabinet without any subsonic high-pass: a deliberate FAIL',
        'driver': 'ported_sub_15in', 'alignment': 'ported', 'hpf': False},
}
# Option: (limits of the advisor, unit, help).
NUMBERS = {
    'hpf_hz': (advisor.SUBSONIC_HPF_HZ, 'Hz', 'subsonic high-pass filter, 24 dB per octave'),
    'port_tuning_hz': (advisor.FB_HZ, 'Hz', 'tuning of the port; ported presets only'),
    'box_liters': (advisor.VB_LITERS, 'liters', 'net volume of the cabinet'),
    'power_watts': (advisor.INPUT_POWER_W, 'W', 'input power; by default a quarter of the rating of the driver'),
}

# The example chain for the linter: values of this script, not of the advisor.
SUB_CHANNEL, SAMPLE_RATE_HZ = 0, dsp_linter.DEFAULT_SAMPLE_RATE_HZ
CROSSOVER_HZ, SUM_GAIN_DB, CLIP_LIMIT_DB = 80.0, -6.5, -1.0     # two channels at -6.5 dB sum to just below 0 dB
CHUFFING = {'pass': 'low', 'warn': 'possible', 'fail': 'severe'}

VALUES_NOTE = ('The driver is a class of drivers with plausible values, not a product. Use the values of the real '
               'driver before you cut wood.')
ROOM_NOTE = ('Not calculated by the advisor: room gain. In a closed room it partly offsets the 12 dB per octave '
             'roll-off of a sealed cabinet, so the bass can reach lower than f3, which is the anechoic figure. Measure '
             'it in the room.')
UNFILTERED_NOTE = ('The plan has no subsonic filter. The design function of the advisor filled in the recommended one, '
                   'so "design" in the JSON is the cabinet as it should be, not as it is planned. The figures and the '
                   'verdict here are those without a filter. The excursion comes from a sweep that starts lower than '
                   'that of the audit, so it can be higher than in the message of the audit.')
LINT_SKIPPED = 'A sealed cabinet does not need a subsonic high-pass filter, so no DSP chain was checked.'


# ---- status --------------------------------------------------------------------------------------
def to_status(word):
    """PASS, WARN or FAIL for a verdict. An unknown one is a FAIL."""
    return STATUS_OF.get(word, 'FAIL') if isinstance(word, str) else 'FAIL'


def worst(statuses):
    """The worst status. Nothing to judge, or an unknown status, is a FAIL."""
    statuses = list(statuses)
    if not statuses or any(status not in STATUSES for status in statuses):
        return 'FAIL'
    return max(statuses, key=STATUSES.index)


def exit_code(status):
    return 0 if status in ('PASS', 'WARN') else 1


def check_status(report, name):
    """The status of one check of a report; a check that is not there is a failure."""
    return next((check['status'] for check in report['checks'] if check['name'] == name), 'fail')


# ---- plan ----------------------------------------------------------------------------------------
def flag(name):
    return '--' + name.replace('_', '-')


def build_plan(preset, hpf_hz=None, port_tuning_hz=None, box_liters=None, power_watts=None, no_hpf=False):
    """The complete plan for ``audit_enclosure_plan``. ValueError if an option does not fit the preset.

    A ported plan has ``subsonic_hpf_hz`` only if a filter is stated, so that the audit sees that one is missing.
    """
    chosen = PRESETS[preset]
    ported = chosen['alignment'] == 'ported'
    if not ported:
        for name, given in (('port_tuning_hz', port_tuning_hz is not None), ('no_hpf', no_hpf)):
            if given:
                raise ValueError(f'{flag(name)}: preset {preset} is a sealed cabinet; this is only for a ported one')
    if no_hpf and hpf_hz is not None:
        raise ValueError('--no-hpf: not together with --hpf-hz')
    # Without the power and the filter, so that neither of them swaps the port of the cabinet.
    cabinet = advisor.design_enclosure(chosen['driver'], alignment=chosen['alignment'], vb_liters=box_liters,
                                       fb_hz=port_tuning_hz)['inputs']
    plan = {'preset': chosen['driver'], 'alignment': chosen['alignment'], 'vb_liters': cabinet['vb_liters'],
            'input_power_watts': cabinet['input_power_watts'] if power_watts is None else power_watts}
    if ported:
        plan.update(fb_hz=cabinet['fb_hz'], port=cabinet['port'])
    if hpf_hz is None and chosen['hpf'] and not no_hpf:
        hpf_hz = cabinet['subsonic_hpf_hz']
    if hpf_hz is not None:
        plan.update(subsonic_hpf_hz=hpf_hz, subsonic_hpf_type=HPF_TYPE)
    return plan


# ---- DSP chain -----------------------------------------------------------------------------------
def build_dsp_config(hpf_hz, tuning_hz):
    """A small CamillaDSP configuration: left and right summed to one subwoofer output. It is never written or sent."""
    # The low-pass has to stay clear of the band around the tuning, or it would hide what the high-pass does.
    crossover = max(CROSSOVER_HZ, 2 * max(tuning_hz, hpf_hz or 0.0))
    filters = {
        'sub_lowpass': {'type': 'BiquadCombo',
                        'parameters': {'type': 'LinkwitzRileyLowpass', 'freq': crossover, 'order': 4}},
        'sub_limiter': {'type': 'Limiter', 'parameters': {'clip_limit': CLIP_LIMIT_DB}}}
    names = ['sub_lowpass', 'sub_limiter']
    if hpf_hz is not None:
        filters['subsonic'] = {'type': 'BiquadCombo',
                               'parameters': {'type': 'ButterworthHighpass', 'freq': hpf_hz, 'order': 4}}
        names.insert(0, 'subsonic')
    return {
        'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024,
                    'capture': {'type': 'Stdin', 'channels': 2, 'format': 'S32_LE'},
                    'playback': {'type': 'Stdout', 'channels': 1, 'format': 'S32_LE'}},
        'filters': filters,
        'mixers': {'to_sub': {
            'channels': {'in': 2, 'out': 1}, 'labels': ['sub'],
            'mapping': [{'dest': SUB_CHANNEL,
                         'sources': [{'channel': source, 'gain': SUM_GAIN_DB} for source in (0, 1)]}]}},
        'pipeline': [{'type': 'Mixer', 'name': 'to_sub'},
                     {'type': 'Filter', 'channels': [SUB_CHANNEL], 'names': names}]}


def lint_chain(hpf_hz, tuning_hz):
    """The configuration, and what the linter says about it, for a ported subwoofer."""
    config = build_dsp_config(hpf_hz, tuning_hz)
    report = dsp_linter.lint_dsp_config(config, ported_sub_channels=[SUB_CHANNEL], port_tuning_hz=tuning_hz)
    return {'checked': True, 'reason': None, 'subsonic_highpass': check_status(report, 'subsonic_highpass'),
            'config': config, 'report': report}


# ---- evaluation ----------------------------------------------------------------------------------
def get_figures(plan, design, audit):
    """The figures of the cabinet as planned: without a filter, if the plan has none."""
    ported, hpf = plan['alignment'] == 'ported', plan.get('subsonic_hpf_hz')
    planned, excursion = audit['recalculated'] or {}, design['excursion']
    unfiltered = ported and hpf is None
    # The advisor picks the port without a stated length, so it is cut for the tuning, which is then the actual one.
    tuning = plan.get('fb_hz')
    return {
        'alignment': plan['alignment'], 'alignment_label': design['alignment_label'], 'vb_liters': plan['vb_liters'],
        'qtc': design['qtc'], 'fc_hz': design['fc_hz'], 'f3_hz': planned.get('f3_hz'),
        'actual_tuning_hz': tuning,
        'port_velocity_mps': planned.get('port_velocity_mps'),
        'chuffing_risk': CHUFFING.get(check_status(audit, 'port_velocity'), 'unknown') if ported else None,
        'peak_excursion_mm': excursion['peak_without_hpf_mm' if unfiltered else 'peak_mm'],
        'xmax_mm': excursion['xmax_mm'],
        'subsonic_hpf_hz': hpf, 'subsonic_hpf_over_tuning': hpf / tuning if ported and hpf is not None else None,
        'recommended_hpf_hz': design['subsonic_filter']['recommended_hz'],
        'recommended_hpf_range_hz': design['subsonic_filter']['recommended_range_hz'],
        'input_power_watts': plan['input_power_watts'], 'max_safe_power_watts': planned.get('max_safe_power_watts')}


def get_alert(plan, audit, linter):
    """The line that flags a ported subwoofer without protection, or None."""
    if plan['alignment'] != 'ported' or 'fail' not in (check_status(audit, 'subsonic_filter'),
                                                       linter['subsonic_highpass']):
        return None
    if 'subsonic_hpf_hz' not in plan:
        return 'The ported subwoofer has NO subsonic high-pass protection: below its tuning nothing holds the cone.'
    return ('The ported subwoofer has no sufficient subsonic high-pass protection: '
            f"{plan['subsonic_hpf_hz']:g} Hz is not accepted for a tuning of {plan['fb_hz']:g} Hz; at least "
            f'{advisor.SUBSONIC_FAIL_FACTOR:g} times the tuning is needed.')


def evaluate(preset, **overrides):
    """The whole report. A value that the advisor refuses raises its error, so that it is no FAIL of the plan."""
    plan = build_plan(preset, **overrides)
    ported, stated = plan['alignment'] == 'ported', 'subsonic_hpf_hz' in plan
    arguments = {name: value for name, value in plan.items() if name != 'preset'}
    design = advisor.design_enclosure(plan['preset'], **arguments)
    audit = advisor.audit_enclosure_plan(plan)
    figures = get_figures(plan, design, audit)
    linter = (lint_chain(plan.get('subsonic_hpf_hz'), figures['actual_tuning_hz']) if ported else
              {'checked': False, 'reason': LINT_SKIPPED, 'subsonic_highpass': 'skipped', 'config': None,
               'report': None})
    alert = get_alert(plan, audit, linter)
    parts = {'enclosure': to_status(audit['verdict'])}
    if ported:
        parts['dsp_chain'] = to_status(linter['report']['verdict'])
    status = worst([*parts.values(), *(['FAIL'] if alert else [])])
    filled_in = ported and not stated
    return {'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False,
            'preset': preset, 'about': PRESETS[preset]['about'], 'status': status, 'exit_code': exit_code(status),
            'section_status': parts, 'alert': alert,
            'overrides': {name: value for name, value in overrides.items() if value not in (None, False)},
            'inputs': plan, 'figures': figures,
            'thresholds': {'port_velocity_warn_mps': advisor.PORT_VELOCITY_MPS[0],
                           'port_velocity_fail_mps': advisor.PORT_VELOCITY_MPS[1],
                           'subsonic_recommended_factor': advisor.SUBSONIC_FACTOR,
                           'subsonic_good_range': list(advisor.SUBSONIC_RANGE),
                           'subsonic_fail_factor': advisor.SUBSONIC_FAIL_FACTOR,
                           'linter_subsonic_share': dsp_linter.SUBSONIC_SHARE},
            'notes': [VALUES_NOTE, *([] if ported else [ROOM_NOTE]), *([UNFILTERED_NOTE] if filled_in else [])],
            'audit': audit, 'design': design, 'design_filter_filled_in': filled_in, 'linter': linter}


# ---- output --------------------------------------------------------------------------------------
def shown(value, unit='', digits=2):
    if value is None:
        return 'none'
    text = f'{value:.{digits}f}'
    return (text.rstrip('0').rstrip('.') if digits else text) + (unit and f' {unit}')


def rounded_up(value, unit):
    """For a load: 17.001 m/s must not read as 17 m/s."""
    return shown(None if value is None else math.ceil(round(value * 100, 6)) / 100, unit)


def cabinet_rows(result):
    figures, port = result['figures'], result['design']['port']
    rows = [('Cabinet', f"{figures['alignment']}, {shown(figures['vb_liters'], 'liters')} net, "
                        f"{figures['alignment_label']}")]
    if port is None:
        rows += [('Qtc', shown(figures['qtc'], digits=3)), ('Resonance fc', shown(figures['fc_hz'], 'Hz'))]
    else:
        rows.append(('Port tuning Fb', shown(figures['actual_tuning_hz'], 'Hz')))
    rows.append(('Response f3', shown(figures['f3_hz'], 'Hz') + ' (3 dB down, anechoic, before the filter)'))
    if port is not None:
        warn, fail = advisor.PORT_VELOCITY_MPS
        rows += [('Port', f"{port['port_count']} x {shown(port['port_diameter_mm'], 'mm')} tube, "
                          f"{shown(port['length_mm'], 'mm')} long"),
                 ('Port air velocity', f"{rounded_up(figures['port_velocity_mps'], 'm/s')}, chuffing risk "
                                       f"{figures['chuffing_risk']} (warning above {warn:g}, failure above {fail:g})")]
    rows += [('Cone excursion', f"{rounded_up(figures['peak_excursion_mm'], 'mm')} of "
                                f"{shown(figures['xmax_mm'], 'mm')} xmax"),
             ('Power', f"{shown(figures['input_power_watts'], 'W')}; safe up to "
                       f"{shown(figures['max_safe_power_watts'], 'W')}")]
    return rows


def filter_rows(result):
    figures = result['figures']
    hpf, ratio = figures['subsonic_hpf_hz'], figures['subsonic_hpf_over_tuning']
    if figures['alignment'] == 'sealed':
        return [('Subsonic filter', 'none, and none is needed' if hpf is None else
                 f"{shown(hpf, 'Hz')}, stated but not needed; it counts for the excursion")]
    low, high = figures['recommended_hpf_range_hz']
    return [('Subsonic filter', 'MISSING' if hpf is None else
             f"{shown(hpf, 'Hz')}, {math.floor(round(ratio * 1000, 6)) / 1000:g} times the tuning"),
            ('Recommended', f"{shown(figures['recommended_hpf_hz'], 'Hz')} ({advisor.SUBSONIC_FACTOR:g} times the "
                            f"tuning); good from {shown(low)} to {shown(high, 'Hz')}; failure below "
                            f'{advisor.SUBSONIC_FAIL_FACTOR:g} times')]


def check_lines(report):
    return [f"  {check['status'].upper():<7} {check['name']}: {check['message']}" for check in report['checks']]


def as_table(result):
    audit, report = result['audit'], result['linter']['report']
    lines = ['Subwoofer box and subsonic verifier', f"Preset: {result['preset']} ({result['about']})"]
    if result['alert']:
        lines += ['', f"!! {result['alert']}"]
    lines += ['', f"[{result['section_status']['enclosure']}] Enclosure"]
    lines += [f'  {label:<18} {text}' for label, text in (*cabinet_rows(result), *filter_rows(result))]
    lines += check_lines(audit)
    if report is None:
        lines += ['', '[SKIPPED] DSP chain', f"  {result['linter']['reason']}"]
    else:
        lines += ['', f"[{result['section_status']['dsp_chain']}] DSP chain (example CamillaDSP configuration, in "
                      'memory only)', *check_lines(report)]
    reports = [audit] if report is None else [audit, report]
    for title, field in (('Violations', 'violations'), ('Warnings', 'warnings'),
                         ('Recommendations', 'recommendations')):
        texts = dict.fromkeys(text for part in reports for text in part[field])
        lines += ['', f'{title}:', *(f'  - {text}' for text in texts or ['none'])]
    lines += ['', 'Notes:', *(f'  - {text}' for text in (*result['notes'], advisor.SAFETY_NOTE))]
    return '\n'.join([*lines, '', f"Result: {result['status']}"])


# ---- command line --------------------------------------------------------------------------------
def number(limits, unit):
    """An argparse type for a finite number within the limits of the advisor."""
    low, high = limits

    def parse(text):
        try:
            value = float(text)
        except ValueError:
            value = math.nan
        if not math.isfinite(value):
            raise argparse.ArgumentTypeError(f'must be a finite number, not {text[:40]!r}')
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f'must be from {low:g} to {high:g} {unit}')
        return value
    return parse


def build_parser():
    listed = '\n'.join(f"  {name}{' (default)' if name == DEFAULT_PRESET else ''}\n      {preset['about']}"
                       for name, preset in PRESETS.items())
    parser = argparse.ArgumentParser(
        description=__doc__.split('\n\n')[0], allow_abbrev=False, usage='%(prog)s [options]    (see --help)',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=f'presets:\n{listed}\n\n{VALUES_NOTE}\n--box-liters and --port-tuning-hz design another cabinet with '
               'its own port and recommended filter.\nThe other options leave the cabinet as it is.\n\n'
               'Exit status: 0 PASS or WARN, 1 FAIL, 2 invalid option or value.')
    parser.add_argument('--preset', choices=tuple(PRESETS), default=DEFAULT_PRESET, metavar='NAME',
                        help='one of the presets below')
    parser.add_argument('--format', choices=('table', 'json'), default='table', help='table unless given')
    filters = parser.add_mutually_exclusive_group()
    for name, (limits, unit, text) in NUMBERS.items():
        (filters if name == 'hpf_hz' else parser).add_argument(
            flag(name), type=number(limits, unit), metavar='N', help=f'{text} ({limits[0]:g} to {limits[1]:g} {unit})')
    filters.add_argument('--no-hpf', action='store_true', help='remove the subsonic filter; ported presets only')
    return parser


def main(argv=None):
    parser = build_parser()
    options = vars(parser.parse_args(argv))
    preset, output = options.pop('preset'), options.pop('format')
    try:
        result = evaluate(preset, **options)
        text = json.dumps(result, indent=2, allow_nan=False) if output == 'json' else as_table(result)
    except ValueError as error:             # also the errors of the advisor and the linter
        parser.error(str(error))            # exits with 2
    except Exception as error:              # fail closed, without a traceback
        parser.error(f'the plan could not be evaluated ({type(error).__name__})')
    try:
        print(text, flush=True)
    except BrokenPipeError:                 # the reader, like head, has stopped; the verdict still counts
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return result['exit_code']


if __name__ == '__main__':
    sys.exit(main())
