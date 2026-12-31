#!/usr/bin/env python3
"""Offline safety audit of a garage audio rack: mains circuit, hum, rack heat, climate and speaker wire.

Read-only and standard library only: no network, no file writes, no audio device, and nothing is switched. The verdicts
are those of the advisors of this project, each checked by the audit function of the same advisor:
garage_audio.power_grounding_advisor, rack_thermal_advisor, environment_advisor and cabling_advisor.

  python3 examples/rack-power/audit_garage_rack.py
  python3 examples/rack-power/audit_garage_rack.py --breaker-amps 20 --shared-load air_compressor --json

The worst verdict decides, with one exception: in a ventilated cabinet or an open frame the ventilation verdict decides
about the heat, and a worse verdict for the closed cabinet without airflow only makes it a WARN.

The UPS figures are plain arithmetic of this example. No advisor calculates or judges a UPS, so they never change the
status.

Exit status: 0 for PASS or WARN; 1 for FAIL; 2 for an invalid or missing value.
Guide: docs/guides/power-and-rack-safety.md
"""
import argparse
import json
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import cabling_advisor as cabling  # noqa: E402
from garage_audio import environment_advisor as environment  # noqa: E402
from garage_audio import power_grounding_advisor as power  # noqa: E402
from garage_audio import rack_thermal_advisor as thermal  # noqa: E402

SCHEMA_VERSION = 1
STATUSES = ('PASS', 'WARN', 'FAIL')
# The words that the advisors use for a status, a severity or a verdict. Any other word is a FAIL.
STATUS_OF = {'pass': 'PASS', 'ok': 'PASS', 'suitable': 'PASS',
             'warn': 'WARN', 'improve': 'WARN',
             'fail': 'FAIL', 'action_required': 'FAIL', 'do_not_use_as_is': 'FAIL'}
ADVISOR_ERRORS = (power.PowerGroundingError, thermal.RackThermalAdvisorError,
                  environment.EnvironmentAdvisorError, cabling.CablingAdvisorError)
SHARED_LOADS = tuple(name for name, preset in power.LOAD_PRESETS.items()
                     if preset['category'] not in power.AUDIO_CATEGORIES)
AMPLIFIERS = {'class_d': 'class_d_stereo_amp', 'class_ab': 'class_ab_stereo_amp'}
SUBWOOFER, DAC, HOST = 'powered_sub_12in', 'usb_dac_interface', 'mini_pc_streamer'
# docs/rack-thermal-advisor.md: the advisor's own default of 0.55 is too optimistic for class AB at music levels.
CLASS_AB_EFFICIENCY = 0.27
OPEN_FRAME = 'open_frame'                   # no layout of the advisor: a rack without a cabinet
CABINET_MM = {'width': 600.0, 'height': 900.0, 'depth': 450.0}
DEFAULT_VENT_CM2 = 300.0
UPS_MARGIN = 1.25                           # a rule of thumb of this example
UPS_SCOPES = {'audio': power.AUDIO_CATEGORIES, 'electronics': ('audio_source', 'dac_dsp')}
UPS_NOTE = ('Example estimate: arithmetic of this script on the load figures of the circuit budget. No advisor '
            'calculated or judged it, and it does not change the status.')
AIRFLOW_NOTE = ('This rack depends on its airflow: the verdict for the closed cabinet without airflow is worse than that of '
                'the ventilation. If the vents or the filter clog or a fan stops, it overheats. Clean the filters and check '
                'the temperature inside.')
SAFETY_NOTE = ('Read-only: nothing was changed and no sound was played. This is planning guidance, not an electrical '
               'inspection. Leave mains wiring to an electrician and never lift a safety earth.')
MAX_ADVICE = 3                              # per section, in the text output


# ---- status --------------------------------------------------------------------------------------
def to_status(word):
    """PASS, WARN or FAIL for a word of an advisor. An unknown one is a FAIL."""
    return STATUS_OF.get(word, 'FAIL') if isinstance(word, str) else 'FAIL'


def worst(statuses):
    """The worst status. Nothing to judge, or an unknown status, is a FAIL."""
    statuses = list(statuses)
    if not statuses or any(status not in STATUSES for status in statuses):
        return 'FAIL'
    return max(statuses, key=STATUSES.index)


def combine(verdicts, genuine):
    """The status of a report from all its own verdict words. Without a genuine audit it is a FAIL."""
    return worst(map(to_status, verdicts)) if genuine is True else 'FAIL'


def power_audit_genuine(audit):
    """The verdict of this audit is also ``fail`` for an honest report of a bad circuit, so ask its checks instead."""
    checks = {check['name']: check['status'] for check in audit['checks']}
    return all(checks.get(name) == 'pass' for name in ('structure', 'not_applied', 'results'))


def judge(result, audit, genuine, own, figures):
    """One entry of the output. ``own`` names the fields of the result that hold its verdict."""
    status = combine([result.get(name) for name in own], genuine)
    return {'status': status, 'advisor_verdict': result.get('verdict', result.get('status')), 'audit_genuine': genuine,
            'figures': figures, 'violations': list(result['violations']), 'warnings': list(result['warnings']),
            'recommendations': list(result['recommendations']),
            'audit_violations': [] if genuine else list(audit['violations']), 'result': result}


def section(**reports):
    return {'status': worst(report['status'] for report in reports.values()), 'reports': reports}


def thermal_status(layout, closed, air):
    """The status of the thermal section and its note, from the entries for the closed cabinet and the ventilation.

    The closed cabinet answers whether the rack cools without any airflow. That decides for a sealed one only.
    """
    both = worst([closed['status'], air['status']])
    if layout == 'sealed' or not (closed['audit_genuine'] is True and air['audit_genuine'] is True):
        return both, None
    if both == air['status']:               # the closed cabinet is not worse
        return both, None
    return worst([air['status'], 'WARN']), AIRFLOW_NOTE


def pick(source, *names):
    return {name: source[name] for name in names}


# ---- inputs --------------------------------------------------------------------------------------
def circuit_arguments(args):
    """The advisor takes a preset, or both numbers. One number alone replaces that of the preset."""
    if args.breaker_amps is None and args.voltage_v is None:
        return {'circuit': args.circuit}
    preset = power.CIRCUIT_PRESETS[args.circuit]
    return {'voltage_v': preset['voltage_v'] if args.voltage_v is None else args.voltage_v,
            'breaker_amps': preset['breaker_amps'] if args.breaker_amps is None else args.breaker_amps}


def mains_from_output(kind, rated_w, duty, efficiency):
    """Mains power of an amplifier at its average output: idle + output / efficiency. Never above LOAD_WATTS."""
    idle = thermal.DEFAULT_IDLE_W[kind]
    return min(idle + rated_w * duty / efficiency, power.LOAD_WATTS[1])


def at_least_preset(load, watts):
    """Raise the continuous draw of a preset load to the stated one, never below the preset."""
    if watts > power.LOAD_PRESETS[load['preset']]['continuous_watts']:
        load['continuous_watts'] = watts
    return load


def mains_loads(args):
    """The presets, raised to what the stated amplifier and subwoofer ratings draw, plus stated other equipment."""
    efficiency = args.amp_efficiency
    if efficiency is None:
        efficiency = CLASS_AB_EFFICIENCY if args.amp_class == 'class_ab' else thermal.CLASS_EFFICIENCY[args.amp_class]
    amp = at_least_preset({'preset': AMPLIFIERS[args.amp_class], 'quantity': args.amp_count},
                          mains_from_output(f'amp_{args.amp_class}', args.amp_rated_w, args.amp_duty, efficiency))
    sub = {'preset': SUBWOOFER, 'quantity': args.sub_count}
    if args.sub_in_rack:    # only then is --sub-rated-w used
        sub = at_least_preset(sub, mains_from_output('sub_plate_amp', args.sub_rated_w, args.amp_duty,
                                                     thermal.CLASS_EFFICIENCY['class_d']))
    extra = []
    if args.extra_heat_w:
        # Other equipment turns what it draws from the mains into heat, so its heat is its draw.
        # One load holds at most LOAD_WATTS, so a larger heat is split over equal units.
        units = math.ceil(args.extra_heat_w / power.LOAD_WATTS[1])
        extra = [{'name': 'other equipment in the rack', 'category': 'audio_source', 'quantity': units,
                  'continuous_watts': args.extra_heat_w / units, 'gfci_sensitive': False, 'continuous_duty': True}]
    return [amp, sub, {'preset': HOST}, {'preset': DAC}, *extra,
            *({'preset': name} for name in args.shared_load)]


def rack_devices(args):
    """What gives off heat in the rack. The amplifier of a powered subwoofer usually sits in the subwoofer."""
    efficiency = args.amp_efficiency
    if efficiency is None and args.amp_class == 'class_ab':
        efficiency = CLASS_AB_EFFICIENCY
    devices = [{'kind': f'amp_{args.amp_class}', 'count': args.amp_count, 'rated_output_w': args.amp_rated_w,
                'duty_cycle': args.amp_duty, 'efficiency': efficiency},
               {'kind': 'sbc_host', 'load_w': power.LOAD_PRESETS[HOST]['continuous_watts']},
               {'kind': 'dsp_dac', 'load_w': power.LOAD_PRESETS[DAC]['continuous_watts']}]
    if args.sub_in_rack:
        devices.append({'kind': 'sub_plate_amp', 'count': args.sub_count, 'rated_output_w': args.sub_rated_w,
                        'duty_cycle': args.amp_duty})
    if args.extra_heat_w is not None:
        devices.append({'kind': 'custom', 'name': 'other equipment', 'heat_w': args.extra_heat_w})
    return devices


def cabinet(args):
    """The cabinet fields; none for an open frame."""
    if args.rack_layout == OPEN_FRAME:
        return {}
    return {'cabinet_material': args.cabinet_material or 'steel_sheet',
            **{f'cabinet_{side}_mm': getattr(args, f'cabinet_{side}_mm') or default
               for side, default in CABINET_MM.items()}}


def dust_filter(args):
    return args.dust_filter or ('none' if args.rack_layout in (OPEN_FRAME, 'sealed') else 'merv8')


# ---- sections ------------------------------------------------------------------------------------
def ups_estimate(args, budget):
    """Example arithmetic, not an advisor result. Workshop loads are left out: no motor or heater belongs on a UPS."""
    rows = [load for load in budget['loads'] if load['category'] in UPS_SCOPES[args.ups_scope]]
    peak_w, typical_w = (sum(row['quantity'] * row[name] for row in rows) for name in ('peak_watts', 'continuous_watts'))
    peak_va = sum(row['quantity'] * row['peak_amps'] for row in rows) * budget['circuit']['voltage_v']

    def minutes(watts):
        return None if args.ups_battery_wh is None else round(60 * args.ups_battery_wh * args.ups_efficiency / watts, 1)

    return {'estimate': True, 'note': UPS_NOTE, 'scope': args.ups_scope, 'loads': [row['name'] for row in rows],
            'peak_watts': round(peak_w, 1), 'peak_va': round(peak_va, 1), 'power_factor': round(peak_w / peak_va, 3),
            'margin': UPS_MARGIN, 'suggested_min_watts': math.ceil(UPS_MARGIN * peak_w),
            'suggested_min_va': math.ceil(UPS_MARGIN * peak_va), 'typical_watts': round(typical_w, 1),
            'battery_wh': args.ups_battery_wh, 'inverter_efficiency': args.ups_efficiency,
            'runtime_min_at_typical': minutes(typical_w), 'runtime_min_at_peak': minutes(peak_w)}


def power_section(args):
    budget = power.evaluate_circuit_budget(mains_loads(args), length_m=args.branch_length_m, wire_awg=args.branch_awg,
                                           gfci=not args.no_gfci, **circuit_arguments(args))
    audit = power.audit_power_plan(budget)
    voltage = budget['circuit']['voltage_v']
    hum = power.diagnose_ground_loop(
        args.interconnect, symptom=args.symptom, mains_hz=args.mains_hz or (50 if voltage >= 200 else 60),
        ac_circuits=args.ac_circuits, usb_connection=args.usb_connection, cable_tv_or_antenna_connected=args.antenna,
        parallel_power_cable_run_m=args.parallel_run_m, proposed_fixes=args.proposed_fix)
    hum_audit = power.audit_power_plan(hum)
    result = section(
        circuit_budget=judge(budget, audit, power_audit_genuine(audit), ('verdict',), {
            **pick(budget['circuit'], 'voltage_v', 'breaker_amps', 'continuous_limit_amps'),
            **pick(budget['totals'], 'running_amps', 'peak_amps', 'breaker_load_pct', 'continuous_headroom_amps'),
            **pick(budget['starting'], 'worst_load', 'worst_start_amps', 'breaker_multiple'),
            **pick(budget['voltage_drop'], 'running_pct', 'start_pct')}),
        ground_loop=judge(hum, hum_audit, power_audit_genuine(hum_audit), ('verdict',), {
            **pick(hum['assessment'], 'symptom', 'expected_hz', 'most_likely'),
            **pick(hum['inputs'], 'interconnect', 'ac_circuits', 'usb_connection')}))
    return {**result, 'ups_estimate': ups_estimate(args, budget)}


def thermal_section(args):
    shared = {'devices': rack_devices(args), 'ambient_c': args.ambient_c, **cabinet(args)}
    vents = args.vent_area_cm2
    if vents is None and args.rack_layout == 'passive_vents':
        vents = DEFAULT_VENT_CM2
    plan = {**shared, 'target_max_internal_c': args.target_internal_c, 'dust_filter_class': dust_filter(args),
            'intake_exhaust_layout': 'passive_vents' if args.rack_layout == OPEN_FRAME else args.rack_layout,
            'vent_area_cm2': vents, 'fan_cfm': args.fan_cfm, 'fan_count': args.fan_count}
    heat, air = thermal.evaluate_rack_heat_load(shared), thermal.plan_cabinet_ventilation(plan)
    audits = [thermal.audit_rack_thermal_plan({'inputs': inputs, 'result': result})
              for inputs, result in ((shared, heat), (plan, air))]
    own = ('status', 'severity', 'verdict')
    result = section(
        closed_cabinet_heat_load=judge(heat, audits[0], audits[0]['ok'], own, pick(
            heat, 'total_heat_w', 'ambient_c', 'passive_capacity_w', 'cooling_needed', 'flags')),
        cabinet_ventilation=judge(air, audits[1], audits[1]['ok'], own, pick(
            air, 'internal_c', 'target_max_internal_c', 'thermal_headroom_c', 'required_cfm', 'effective_cfm',
            'filter_derating', 'flags')))
    status, note = thermal_status(args.rack_layout, *result['reports'].values())
    return {**result, 'status': status, 'note': note}


def environment_section(args):
    result = environment.evaluate_environment({
        'ambient_temp_c': args.ambient_c, 'relative_humidity_pct': args.humidity_pct,
        'equipment_surface_temp_c': args.surface_temp_c, 'amp_max_ambient_c': args.amp_max_ambient_c,
        'amp_topology': args.amp_class, 'dust_class': args.dust_class, 'equipment_ip_rating': args.ip_rating,
        'has_fan_or_filter': args.rack_layout in thermal.ACTIVE_LAYOUTS or dust_filter(args) != 'none',
        'ventilation_clearance_cm': args.clearance_cm})
    audit = environment.audit_environment_plan(result)
    return section(climate=judge(result, audit, audit['ok'], ('status',), pick(
        result, 'power_on_allowed', 'dew_point_c', 'dew_point_margin_c', 'thermal_derating_factor',
        'recommended_trim_db', 'warm_up_minutes', 'inspection_interval_days')))


def cabling_section(args):
    inputs = {'awg': args.wire_awg, 'length_m': args.run_length_m, 'nominal_impedance_ohm': args.speaker_ohm,
              'min_impedance_ohm': args.speaker_min_ohm, 'conductor': args.wire_conductor,
              'routing': args.wire_routing, 'jacket_rating': args.wire_jacket}
    result = cabling.evaluate_speaker_run(inputs)
    audit = cabling.audit_cabling_plan({'inputs': inputs, 'result': result})
    loss = result['loss_db_nominal'] if result['loss_db_min'] is None else result['loss_db_min']
    return section(speaker_run=judge(result, audit, audit['ok'], ('status', 'severity', 'verdict'), {
        'awg': args.wire_awg, 'worst_loss_db': loss, **pick(
            result, 'length_m', 'governing_impedance_ohm', 'round_trip_resistance_ohm', 'damping_factor_speaker',
            'recommended_copper_awg', 'recommended_awg_meets_limits')}))


def audit_rack(args):
    """The whole report. A value that an advisor refuses raises the error of that advisor."""
    sections = {'power': power_section(args), 'thermal': thermal_section(args),
                'environment': environment_section(args), 'cabling': cabling_section(args)}
    return {'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False,
            'status': worst(part['status'] for part in sections.values()), 'sections': sections,
            'safety_note': SAFETY_NOTE}


# ---- output --------------------------------------------------------------------------------------
def shown(value):
    if value is None:
        return 'unknown'
    if isinstance(value, bool):
        return 'yes' if value else 'no'
    if isinstance(value, float):
        return f'{value:.2f}'.rstrip('0').rstrip('.')
    if isinstance(value, list):
        return ', '.join(map(str, value)) or 'none'
    return str(value)


def as_text(report):
    lines = [f"Garage rack audit: {report['status']}"]
    for name, part in report['sections'].items():
        lines += ['', f"[{part['status']}] {name}"]
        for title, item in part['reports'].items():
            lines.append(f"  {title}: {item['status']}, advisor verdict {item['advisor_verdict']}, "
                         f"audit {'genuine' if item['audit_genuine'] else 'NOT GENUINE'}")
            lines.append('    ' + '; '.join(f'{key} {shown(value)}' for key, value in item['figures'].items()))
            lines += [f'    FAIL: {text}' for text in (*item['violations'], *item['audit_violations'])]
            lines += [f'    WARN: {text}' for text in item['warnings']]
            advice = item['recommendations']
            lines += [f'    advice: {text}' for text in advice[:MAX_ADVICE]]
            if len(advice) > MAX_ADVICE:
                lines.append(f'    ({len(advice) - MAX_ADVICE} more with --json)')
        if part.get('note'):
            lines.append(f"  WARN: {part['note']}")
        if 'ups_estimate' in part:
            ups = part['ups_estimate']
            lines.append(f"  ups_estimate ({ups['scope']}), an example estimate and not an advisor result:")
            lines.append(f"    peak {shown(ups['peak_watts'])} W / {shown(ups['peak_va'])} VA at power factor "
                         f"{ups['power_factor']:.2f}; with {ups['margin']:g} times margin at least "
                         f"{ups['suggested_min_watts']} W and {ups['suggested_min_va']} VA")
            if ups['battery_wh'] is None:
                lines.append('    runtime: give --ups-battery-wh')
            else:
                lines.append(f"    runtime with {ups['battery_wh']:g} Wh: about {ups['runtime_min_at_typical']:g} min at "
                             f"{shown(ups['typical_watts'])} W, {ups['runtime_min_at_peak']:g} min at the peak load")
    return '\n'.join([*lines, '', report['safety_note']])


# ---- command line --------------------------------------------------------------------------------
def finite(text):
    """A finite number. The advisors check the range."""
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(f'must be a finite number, not {text[:40]!r}')
    return value


def positive(text):
    value = finite(text)
    if value <= 0:
        raise argparse.ArgumentTypeError('must be above 0')
    return value


def battery(text):
    value = positive(text)
    if not 1 <= value <= 100_000:
        raise argparse.ArgumentTypeError('must be from 1 to 100000 Wh')
    return value


def fraction(text):
    value = positive(text)
    if not 0.1 <= value <= 1:
        raise argparse.ArgumentTypeError('must be from 0.1 to 1')
    return value


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0], allow_abbrev=False,
                                     usage='%(prog)s [options]    (see --help)',
                                     formatter_class=argparse.ArgumentDefaultsHelpFormatter,
                                     epilog='Exit status: 0 PASS or WARN, 1 FAIL, 2 invalid value.')
    parser.add_argument('--json', action='store_true', help='print the whole report as JSON')

    group = parser.add_argument_group('branch circuit')
    group.add_argument('--circuit', choices=tuple(power.CIRCUIT_PRESETS), default=power.DEFAULT_CIRCUIT)
    group.add_argument('--breaker-amps', type=finite, help='replaces that of --circuit')
    group.add_argument('--voltage-v', type=finite, help='replaces that of --circuit')
    group.add_argument('--branch-length-m', type=finite, default=power.DEFAULT_LENGTH_M, help='panel to outlet, one way')
    group.add_argument('--branch-awg', type=int, choices=tuple(power.COPPER_OHM_PER_M),
                       help='wire in the wall; by default what suits the breaker')
    group.add_argument('--no-gfci', action='store_true', help='the circuit has no GFCI or RCD')
    group.add_argument('--shared-load', action='append', default=[], choices=SHARED_LOADS,
                       help='workshop load on the same circuit; repeatable')

    group = parser.add_argument_group('audio gear')
    group.add_argument('--amp-class', choices=tuple(AMPLIFIERS), default='class_d')
    group.add_argument('--amp-count', type=int, default=1)
    group.add_argument('--amp-rated-w', type=finite, default=300.0, help='of one amplifier, all channels together')
    group.add_argument('--amp-duty', type=finite, default=thermal.DEFAULT_AMP_DUTY, help='average / rated output')
    group.add_argument('--amp-efficiency', type=finite,
                       help=f'at the average output; by default {CLASS_AB_EFFICIENCY} for class AB, else the advisor\'s')
    group.add_argument('--amp-max-ambient-c', type=finite, default=environment.DEFAULT_AMP_MAX_C, help='data sheet')
    group.add_argument('--sub-count', type=int, default=1)
    group.add_argument('--sub-rated-w', type=finite, default=300.0, help='only used with --sub-in-rack')
    group.add_argument('--sub-in-rack', action='store_true', help='the subwoofer amplifier heats the rack')
    group.add_argument('--extra-heat-w', type=finite, help='measured heat of other equipment in the rack')

    group = parser.add_argument_group('rack')
    group.add_argument('--rack-layout', choices=(OPEN_FRAME, *thermal.LAYOUTS), default='passive_vents')
    for side, size in CABINET_MM.items():
        group.add_argument(f'--cabinet-{side}-mm', type=positive, help=f'{size:g} unless given')
    group.add_argument('--cabinet-material', choices=tuple(thermal.SURFACE_W_PER_M2K), help='steel_sheet unless given')
    group.add_argument('--vent-area-cm2', type=finite,
                       help=f'free area, intake and exhaust together; {DEFAULT_VENT_CM2:g} for passive_vents unless given')
    group.add_argument('--fan-cfm', type=finite, help='free-air rating of one fan')
    group.add_argument('--fan-count', type=int)
    group.add_argument('--dust-filter', choices=tuple(thermal.FILTER_FACTORS), help='merv8 for a ventilated cabinet '
                       'unless given')
    group.add_argument('--target-internal-c', type=finite, default=thermal.DEFAULT_TARGET_C)

    group = parser.add_argument_group('climate')
    group.add_argument('--ambient-c', type=finite, default=35.0)
    group.add_argument('--humidity-pct', type=finite, default=70.0)
    group.add_argument('--surface-temp-c', type=finite, help='coldest equipment surface; by default as warm as the air')
    group.add_argument('--dust-class', choices=environment.DUST_CLASSES, default='woodshop')
    group.add_argument('--ip-rating', help='like IP20 or IP54; unknown counts as unsealed')
    group.add_argument('--clearance-cm', type=finite, default=15.0, help='free space around heatsinks and vents')

    group = parser.add_argument_group('hum and ground loops')
    group.add_argument('--interconnect', choices=power.INTERCONNECTS, default='balanced_xlr_trs')
    group.add_argument('--ac-circuits', type=int, default=1, help='circuits or outlets that feed the audio gear')
    group.add_argument('--usb-connection', choices=power.USB_CONNECTIONS, default='usb_direct')
    group.add_argument('--mains-hz', type=int, choices=power.MAINS_HZ, help='by default 50 from 200 V up, else 60')
    group.add_argument('--symptom', choices=power.SYMPTOMS, default=power.SYMPTOMS[0],
                       help='what you hear, or would hear: it only ranks the causes')
    group.add_argument('--antenna', action='store_true', help='a cable TV or antenna line is connected')
    group.add_argument('--parallel-run-m', type=finite, default=0.0, help='signal and power cables side by side')
    group.add_argument('--proposed-fix', action='append', default=[], metavar='TEXT',
                       help='an idea against hum, in English, to be screened for known hazards; repeatable')

    group = parser.add_argument_group('speaker wire')
    group.add_argument('--wire-awg', type=int, default=14)
    group.add_argument('--run-length-m', type=finite, default=8.0, help='one way')
    group.add_argument('--speaker-ohm', type=finite, default=8.0, help='nominal impedance')
    group.add_argument('--speaker-min-ohm', type=finite, help='lowest impedance')
    group.add_argument('--wire-conductor', choices=cabling.CONDUCTORS, default='copper')
    group.add_argument('--wire-routing', choices=cabling.ROUTINGS, default='exposed')
    group.add_argument('--wire-jacket', choices=cabling.JACKET_RATINGS, default='none')

    group = parser.add_argument_group('UPS estimate', 'Arithmetic of this example, not an advisor result.')
    group.add_argument('--ups-scope', choices=tuple(UPS_SCOPES), default='audio',
                       help='all audio gear, or only the computer and the DAC')
    group.add_argument('--ups-battery-wh', type=battery, help='for the runtime')
    group.add_argument('--ups-efficiency', type=fraction, default=0.85, help='battery to outlet')
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.rack_layout == OPEN_FRAME:
        unfit = [name for name in ('cabinet_width_mm', 'cabinet_height_mm', 'cabinet_depth_mm', 'cabinet_material',
                                   'vent_area_cm2', 'fan_cfm', 'fan_count', 'dust_filter')
                 if getattr(args, name) is not None]
        if unfit:
            parser.error(f"--{unfit[0].replace('_', '-')}: does not apply to an open frame")
    try:
        report = audit_rack(args)
    except ADVISOR_ERRORS as error:
        parser.error(error.message)         # exits with 2
    print(json.dumps(report, indent=2, allow_nan=False) if args.json else as_text(report))
    return 1 if report['status'] == 'FAIL' else 0


if __name__ == '__main__':
    sys.exit(main())
