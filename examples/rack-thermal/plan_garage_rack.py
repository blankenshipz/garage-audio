#!/usr/bin/env python3
"""Garage amp rack planner: heat, ventilation and mains circuit of one rack, before you build it.

    python3 examples/rack-thermal/plan_garage_rack.py --preset open-frame-class-d
        [--json | --format table|json] [--ambient-c 38] [--layout active_exhaust --fan-cfm 80] [...]
    python3 examples/rack-thermal/plan_garage_rack.py --list-presets

Standard library only. Read-only: no network, no file writes, no audio device, and nothing is switched. Every figure and
verdict is one of garage_audio.rack_thermal_advisor or garage_audio.power_grounding_advisor, and each result is checked
by the audit function of the same advisor. The presets are made-up examples: use the nameplates of your own gear.

How the sections make the overall status:

* The worst of the three sections wins: thermal (the closed cabinet without airflow), ventilation, circuit.
* One exception, the same as in examples/rack-power: unless the layout is sealed or its airflow is unknown, the
  ventilation decides about the heat, and a FAIL of the closed cabinet counts as a WARN. The rack then depends on its
  airflow.
* A result that its advisor does not confirm in the audit is a FAIL.

What is assumed:

* Class AB amplifiers have an efficiency of 0.27, as in examples/rack-power. The default of the advisor, 0.55, is too
  optimistic at music levels; see docs/rack-thermal-advisor.md.
* An amplifier in the rack draws from the mains what the thermal advisor gives as its heat plus its average output, but
  never less than its load preset of the power advisor. So --duty-cycle changes the heat and the circuit. It does not
  change gear outside the rack, such as a powered subwoofer.
* The advisor has no open frame. That preset is a cabinet of the same size with very large passive vents.
* A sealed cabinet has no airflow, so the advisor does not count its filter. A filter that is clogged shut is the same as
  no opening: plan it as sealed. The filter factors of the other layouts are for a clean filter.
* There is no load preset for a dust collector. It is a custom load of the category workshop_motor.
* --breaker-amps changes the breaker alone. The wire stays, so a larger breaker on thin wire fails, as it must.
  --circuit is a different circuit, with the wire that the advisor assumes for it unless --wire-awg is given.

Exit status: 0 for PASS or WARN; 1 for FAIL; 2 for an option that is invalid or refused by an advisor.
"""
import argparse
import json
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))    # so that it also runs from another directory
sys.dont_write_bytecode = True
from garage_audio import power_grounding_advisor as power  # noqa: E402
from garage_audio import rack_thermal_advisor as thermal  # noqa: E402

SCHEMA_VERSION = 1
STATUSES = ('PASS', 'WARN', 'FAIL')
CLASS_AB_EFFICIENCY = 0.27
DUST_COLLECTOR_W = 1100.0                   # about 1.5 HP; the nameplate counts
STATUS_RULE = ('The worst section wins. Unless the layout is sealed or its airflow is unknown, the ventilation decides '
               'about the heat, and a FAIL of the closed cabinet without airflow counts as a WARN.')
AIRFLOW_NOTE = ('This rack depends on its airflow: without it, the closed cabinet is too hot. Clean the filter, and check '
                'the temperature inside.')
SAFETY_NOTE = ('Read-only: nothing was changed, switched or played. These are planning figures, not an inspection. Never '
               'lift a safety earth, bypass a GFCI or fit a larger breaker, and leave fixed wiring to an electrician.')


# ---- presets -------------------------------------------------------------------------------------
def gear(load, quantity=1, **device):
    """Audio gear on the circuit. With a ``kind`` it is in the rack and heats it."""
    return {'load': load, 'quantity': quantity, 'device': device or None}


def small_gear(load, kind):
    """Turns all it draws into heat."""
    return gear(load, kind=kind, name=load, load_w=power.LOAD_PRESETS[load]['continuous_watts'])


def class_d(watts, quantity=1):
    return gear('class_d_stereo_amp', quantity, kind='amp_class_d', name='class D amplifier', rated_output_w=watts,
                duty_cycle=thermal.DEFAULT_AMP_DUTY)


def class_ab(watts, quantity=1):
    return gear('class_ab_stereo_amp', quantity, kind='amp_class_ab', name='class AB amplifier', rated_output_w=watts,
                duty_cycle=thermal.DEFAULT_AMP_DUTY, efficiency=CLASS_AB_EFFICIENCY)


SOURCES = (small_gear('mini_pc_streamer', 'sbc_host'), small_gear('usb_dac_interface', 'dsp_dac'))


def cabinet(width, height, depth, ambient, layout, material='steel_sheet', dust_filter='none', target=45.0, vents=None,
            cfm=None, fans=None, dba=None):
    """The ventilation inputs of the thermal advisor, all but the devices."""
    return {'ambient_c': ambient, 'target_max_internal_c': target, 'cabinet_width_mm': width,
            'cabinet_height_mm': height, 'cabinet_depth_mm': depth, 'cabinet_material': material,
            'intake_exhaust_layout': layout, 'dust_filter_class': dust_filter, 'vent_area_cm2': vents, 'fan_cfm': cfm,
            'fan_count': fans, 'fan_dba_at_1m': dba}


def branch(circuit, awg, length=15.0, gfci=True):
    return {'circuit': circuit, 'breaker_amps': None, 'wire_awg': awg, 'length_m': length, 'gfci': gfci}


# ``shared`` names workshop loads on the same circuit; ``dust_collector_w`` is the custom one.
PRESETS = {
    'open-frame-class-d': {
        'description': 'Open-frame class D 2.1 rack on a dedicated 20 A GFCI circuit',
        'gear': (class_d(300.0), gear('powered_sub_12in'), *SOURCES),
        'rack': cabinet(550.0, 900.0, 450.0, 30.0, 'passive_vents', vents=5000.0),
        'branch': branch('us_20a_120v', 12), 'shared': (), 'dust_collector_w': None},
    'quiet-fan-studio': {
        'description': 'Studio rack in a conditioned room with two quiet, slow exhaust fans',
        'gear': (class_d(400.0), gear('powered_sub_12in'), *SOURCES),
        'rack': cabinet(600.0, 900.0, 600.0, 25.0, 'active_exhaust', dust_filter='coarse_mesh', target=35.0, cfm=35.0,
                        fans=2, dba=20.0),
        'branch': branch('us_20a_120v', 12), 'shared': (), 'dust_collector_w': None},
    'filtered-cabinet-summer': {
        'description': 'Enclosed cabinet behind a dense MERV 11 dust filter in a 35 C summer garage',
        'gear': (class_d(500.0), gear('powered_sub_12in', kind='sub_plate_amp', name='subwoofer amplifier',
                                      rated_output_w=400.0, duty_cycle=thermal.DEFAULT_AMP_DUTY), *SOURCES),
        'rack': cabinet(600.0, 900.0, 450.0, 35.0, 'active_exhaust', dust_filter='merv11', cfm=60.0, fans=1, dba=28.0),
        'branch': branch('us_20a_120v', 12), 'shared': (), 'dust_collector_w': None},
    'class-ab-summer': {
        'description': 'Class AB amplifier in a fan-cooled MERV 8 cabinet at 35 C: fine only while the fans run',
        'gear': (class_ab(400.0), gear('powered_sub_12in'), *SOURCES),
        'rack': cabinet(600.0, 900.0, 450.0, 35.0, 'active_exhaust', dust_filter='merv8', cfm=60.0, fans=2, dba=26.0),
        'branch': branch('us_20a_120v', 12), 'shared': (), 'dust_collector_w': None},
    'shared-20a-compressor': {
        'description': 'Vented class D rack that shares a 20 A GFCI circuit with an air compressor',
        'gear': (class_d(300.0), gear('powered_sub_12in'), *SOURCES),
        'rack': cabinet(600.0, 900.0, 450.0, 32.0, 'passive_vents', dust_filter='merv8', vents=400.0),
        'branch': branch('us_20a_120v', 12), 'shared': ('air_compressor',), 'dust_collector_w': None},
    'sealed-class-ab': {
        'description': 'Two hot class AB amplifiers in a wooden cabinet whose HEPA filter is clogged shut, so it is sealed',
        'gear': (class_ab(400.0, 2), *SOURCES),
        'rack': cabinet(600.0, 900.0, 450.0, 35.0, 'sealed', material='wood', dust_filter='hepa'),
        'branch': branch('us_20a_120v', 12), 'shared': (), 'dust_collector_w': None},
    'shared-15a-table-saw': {
        'description': 'Class D rack and a subwoofer on one 15 A garage breaker with a table saw and a dust collector',
        'gear': (class_d(300.0), gear('powered_sub_12in'), *SOURCES),
        'rack': cabinet(600.0, 900.0, 450.0, 30.0, 'passive_vents', dust_filter='merv8', vents=400.0),
        'branch': branch('us_15a_120v', 14), 'shared': ('table_saw',), 'dust_collector_w': DUST_COLLECTOR_W},
}

# Numeric options: (field of the thermal advisor, limits of the advisor, unit, whole number, help).
RACK_NUMBERS = {
    'ambient_c': ('ambient_c', thermal.AMBIENT_C, 'C', False, 'room temperature at the rack'),
    'target_c': ('target_max_internal_c', thermal.TARGET_C, 'C', False, 'highest temperature allowed inside'),
    'cabinet_width_mm': ('cabinet_width_mm', thermal.CABINET_MM, 'mm', False, 'outer width'),
    'cabinet_height_mm': ('cabinet_height_mm', thermal.CABINET_MM, 'mm', False, 'outer height'),
    'cabinet_depth_mm': ('cabinet_depth_mm', thermal.CABINET_MM, 'mm', False, 'outer depth'),
    'vent_area_cm2': ('vent_area_cm2', thermal.VENT_CM2, 'cm2', False, 'free area, intake and exhaust together'),
    'fan_cfm': ('fan_cfm', thermal.FAN_CFM, 'CFM', False, 'free-air rating of one fan'),
    'fan_count': ('fan_count', thermal.FAN_COUNT, '', True, 'number of fans; with push_pull those of one side'),
    'fan_dba': ('fan_dba_at_1m', thermal.FAN_DBA, 'dBA', False, 'noise of one fan at 1 m'),
}
RACK_CHOICES = {
    'layout': ('intake_exhaust_layout', thermal.LAYOUTS, 'how the air moves'),
    'filter': ('dust_filter_class', tuple(thermal.FILTER_FACTORS), 'dust filter'),
    'cabinet_material': ('cabinet_material', tuple(thermal.SURFACE_W_PER_M2K), 'walls of the cabinet'),
}
FAN_FIELDS = ('fan_cfm', 'fan_count', 'fan_dba_at_1m')

# Section: (title, ((field of ``figures``, label, unit), ...)).
SECTIONS = {
    'thermal': ('Thermal: closed cabinet without airflow', (
        ('total_heat_w', 'Rack heat', 'W'), ('passive_capacity_w', 'Closed cabinet can lose', 'W'),
        ('heat_density_w_per_l', 'Heat density', 'W/l'), ('cooling_needed', 'Cooling needed', ''))),
    'ventilation': ('Ventilation: planned airflow', (
        ('required_cfm', 'Required airflow', 'CFM'),
        ('required_free_air_cfm', 'Required free-air rating behind filter', 'CFM'),
        ('effective_cfm', 'Airflow of this plan', 'CFM'), ('internal_c', 'Estimated inside temperature', 'C'),
        ('target_max_internal_c', 'Target', 'C'), ('thermal_headroom_c', 'Headroom to the target', 'C'),
        ('fan_noise_dba', 'Fan noise at 1 m', 'dBA'))),
    'circuit': ('Circuit', (
        ('breaker_amps', 'Breaker', 'A'), ('voltage_v', 'Voltage', 'V'), ('wire_awg', 'Copper wire', 'AWG'),
        ('running_amps', 'Running current', 'A'), ('breaker_load_pct', 'Part of the breaker', '%'),
        ('continuous_limit_amps', '80 % limit', 'A'), ('worst_start_amps', 'Worst start', 'A'),
        ('breaker_multiple', 'Worst start, times the breaker', 'x'), ('worst_load', 'Worst starting load', ''),
        ('running_drop_pct', 'Voltage drop, running', '%'), ('start_drop_pct', 'Voltage drop, worst start', '%'),
        ('gfci_risks', 'GFCI trip risks', ''))),
}


# ---- status --------------------------------------------------------------------------------------
def to_status(word):
    """PASS, WARN or FAIL for the status word of an advisor. An unknown one is a FAIL."""
    status = word.upper() if isinstance(word, str) else 'FAIL'
    return status if status in STATUSES else 'FAIL'


def worst(statuses):
    return max(statuses, key=STATUSES.index)


def power_audit_genuine(audit):
    """The verdict of this audit is also ``fail`` for an honest report of a bad circuit, so ask its checks instead."""
    checks = {check['name']: check['status'] for check in audit['checks']}
    return all(checks.get(name) == 'pass' for name in ('structure', 'not_applied', 'results'))


def section(result, word, genuine, audit, figures):
    status = to_status(word) if genuine is True else 'FAIL'
    return {'status': status, 'counts_as': status, 'audit_genuine': genuine,
            'audit_violations': [] if genuine is True else list(audit['violations']), 'figures': figures,
            'checks': [dict(check) for check in result['checks']], 'advice': list(result['recommendations']),
            'result': result}


# ---- plan ----------------------------------------------------------------------------------------
def rack_inputs(preset, options, notes):
    """The payload of plan_cabinet_ventilation. ``options`` holds only what was given."""
    inputs = dict(preset['rack'])
    given = {field: options[name] for name, (field, *_) in (RACK_NUMBERS | RACK_CHOICES).items() if name in options}
    layout = given.get('intake_exhaust_layout', inputs['intake_exhaust_layout'])
    if layout != inputs['intake_exhaust_layout']:
        # Vents or fans of the preset that the new layout does not have. Those given as options stay: the advisor judges.
        gone = (() if layout == 'passive_vents' else ('vent_area_cm2',)) + (
            () if layout in thermal.ACTIVE_LAYOUTS else FAN_FIELDS)
        dropped = [name for name in gone if inputs[name] is not None and name not in given]
        inputs.update(dict.fromkeys(dropped))
        if dropped:
            notes.append(f"The layout {layout} does not use these values of the preset: {', '.join(dropped)}.")
    inputs.update(given)
    if layout == 'sealed' and inputs['dust_filter_class'] != 'none':
        notes.append(f"A sealed cabinet has no airflow, so the advisor does not count the {inputs['dust_filter_class']} "
                     'filter.')
    if layout not in thermal.ACTIVE_LAYOUTS and 'fan_count' in given:
        notes.append(f'The layout {layout} has no fans, so --fan-count does not add airflow.')

    devices = []
    for item in preset['gear']:
        if item['device']:
            device = {**item['device'], 'count': item['quantity']}
            if 'duty_cycle' in options and device['kind'] in thermal.AMPLIFIERS:
                device['duty_cycle'] = options['duty_cycle']
            devices.append(device)
    return {'devices': devices, **inputs}


def circuit_loads(preset, options, heat):
    """The loads of the circuit. ``heat`` is the heat load result, whose devices are in the order of the gear."""
    rows, loads = iter(heat['devices']), []
    for item in preset['gear']:
        load = {'preset': item['load'], 'quantity': item['quantity']}
        row = next(rows) if item['device'] else None
        if row and row['output_w_avg'] is not None:     # an amplifier: what it draws is its heat and its output
            draw = (row['heat_w'] + row['output_w_avg']) / row['count']
            if draw > power.LOAD_PRESETS[item['load']]['continuous_watts']:
                load['continuous_watts'] = draw
        loads.append(load)
    alone = options.get('no_shared_loads', False)
    shared = [*(() if alone else preset['shared']), *options.get('add_shared_load', ())]
    loads += [{'preset': name} for name in shared]
    collector = options.get('dust_collector', None if alone else preset['dust_collector_w'])
    if collector is not None:
        loads.append({'name': 'dust collector', 'category': 'workshop_motor', 'continuous_watts': collector})
    return loads


def circuit_inputs(preset, options, heat):
    """The arguments of evaluate_circuit_budget."""
    chosen = dict(preset['branch'])
    if 'circuit' in options and options['circuit'] != chosen['circuit']:  # another circuit, so not the preset's wire
        chosen.update(circuit=options['circuit'], wire_awg=None)
    chosen.update({name: options[name] for name in ('breaker_amps', 'wire_awg', 'length_m', 'gfci') if name in options})
    if chosen['breaker_amps'] is not None:  # the advisor takes a preset, or both numbers
        named = power.CIRCUIT_PRESETS[chosen['circuit']]
        if chosen['wire_awg'] is None:      # keep the wire of the named circuit, not of the overridden breaker
            chosen['wire_awg'] = 14 if named['breaker_amps'] <= power.WIRE_MAX_AMPS[14] else 12
        chosen.update(voltage_v=named['voltage_v'], circuit=None)
    return {'loads': circuit_loads(preset, options, heat), **chosen}


def build_report(name, options):
    """The whole report, ready for JSON. A value that an advisor refuses raises the error of that advisor."""
    preset, notes = PRESETS[name], []
    air_inputs = rack_inputs(preset, options, notes)
    heat_inputs = {field: air_inputs[field] for field in ('devices', 'ambient_c', 'cabinet_width_mm', 'cabinet_height_mm',
                                                          'cabinet_depth_mm', 'cabinet_material')}
    heat, air = thermal.evaluate_rack_heat_load(heat_inputs), thermal.plan_cabinet_ventilation(air_inputs)
    mains_inputs = circuit_inputs(preset, options, heat)
    budget = power.evaluate_circuit_budget(**mains_inputs)

    heat_audit = thermal.audit_rack_thermal_plan({'inputs': heat_inputs, 'result': heat})
    air_audit = thermal.audit_rack_thermal_plan({'inputs': air_inputs, 'result': air})
    mains_audit = power.audit_power_plan(budget)
    sections = {
        'thermal': section(heat, heat['status'], heat_audit['ok'], heat_audit,
                           {field: heat[field] for field, *_ in SECTIONS['thermal'][1]}),
        'ventilation': section(air, air['status'], air_audit['ok'], air_audit,
                               {field: air[field] for field, *_ in SECTIONS['ventilation'][1]}),
        'circuit': section(budget, budget['verdict'], power_audit_genuine(mains_audit), mains_audit, {
            **{field: budget['circuit'][field] for field in ('breaker_amps', 'voltage_v', 'continuous_limit_amps')},
            'wire_awg': budget['voltage_drop']['wire_awg'],
            **{field: budget['totals'][field] for field in ('running_amps', 'breaker_load_pct')},
            **{field: budget['starting'][field] for field in ('worst_start_amps', 'breaker_multiple', 'worst_load')},
            'running_drop_pct': budget['voltage_drop']['running_pct'],
            'start_drop_pct': budget['voltage_drop']['start_pct'],
            'gfci_risks': [risk['load'] for risk in budget['gfci_risks']]})}
    closed = sections['thermal']
    if (closed['status'] == 'FAIL' and closed['audit_genuine'] is True
            and air_inputs['intake_exhaust_layout'] != 'sealed'
            and sections['ventilation']['figures']['effective_cfm'] is not None):
        closed['counts_as'] = 'WARN'
        if sections['ventilation']['status'] != 'FAIL':
            notes.append(AIRFLOW_NOTE)
    status = worst(part['counts_as'] for part in sections.values())
    return {'schema_version': SCHEMA_VERSION, 'preset': name, 'description': preset['description'], 'applied': False,
            'live_sound_changed': False, 'status': status, 'exit_code': 1 if status == 'FAIL' else 0,
            'status_rule': STATUS_RULE, 'overrides': dict(options),
            'inputs': {'thermal': heat_inputs, 'ventilation': air_inputs, 'circuit': mains_inputs},
            'sections': sections, 'notes': notes, 'safety_note': SAFETY_NOTE}


# ---- output --------------------------------------------------------------------------------------
def shown(value, unit=''):
    if value is None:
        return 'n/a'
    if isinstance(value, bool):
        return 'yes' if value else 'no'
    if isinstance(value, (list, tuple)):
        return ', '.join(map(str, value)) or 'none'
    text = f'{value:.2f}'.rstrip('0').rstrip('.') if isinstance(value, float) else str(value)
    return f'{text} {unit}'.rstrip()


def as_table(report):
    lines = ['Garage rack plan. Read-only: nothing is changed, switched or played.',
             f"Preset: {report['preset']} - {report['description']}"]
    if report['overrides']:
        lines.append('Changed by options: ' + '; '.join(f'{name} {shown(value)}'
                                                       for name, value in report['overrides'].items()))
    for name, (title, fields) in SECTIONS.items():
        part = report['sections'][name]
        counted = '' if part['counts_as'] == part['status'] else f" (counts as {part['counts_as']})"
        lines += ['', f"== {title}: {part['status']}{counted} =="]
        lines += [f"  {label:<40}{shown(part['figures'][field], unit)}" for field, label, unit in fields]
        lines.append('  Checks:')
        lines += [f"    [{check['status'].upper()}] {check['name']}: {check['message']}" for check in part['checks']]
        lines += [f'    [FAIL] audit: {text}' for text in part['audit_violations']]
        if part['advice']:
            lines.append('  Advice:')
            lines += [f'    - {text}' for text in part['advice']]
    if report['notes']:
        lines += ['', '== Notes ==', *(f'  - {text}' for text in report['notes'])]
    states = ', '.join(f"{name} {part['counts_as']}" for name, part in report['sections'].items())
    return '\n'.join([*lines, '', f"Safety: {report['safety_note']}", '', f"Overall: {report['status']} ({states})"])


def as_json(value):
    return json.dumps(value, indent=2, allow_nan=False)


# ---- command line --------------------------------------------------------------------------------
def number(limits, unit='', whole=False):
    """An argparse type for a finite number within the limits of the advisor, both included."""
    low, high = limits

    def parse(text):
        try:
            value = int(text) if whole else float(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"must be a {'whole ' if whole else ''}number") from None
        if not math.isfinite(value):
            raise argparse.ArgumentTypeError('must be a finite number')
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f'must be from {low:.10g} to {high:.10g} {unit}'.rstrip())
        return value
    return parse


class Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line and exit status 2, without the usage text."""
        text = ''.join(char if char.isprintable() else '?' for char in ' '.join(message.split()))
        self.exit(2, f'error: {text}\n')


def make_parser():
    parser = Parser(description='Plan the heat, the ventilation and the mains circuit of a garage amp rack. Every option '
                                'below replaces a value of the preset.',
                    epilog='Read-only. Exit status: 0 = PASS or WARN, 1 = FAIL, 2 = an option cannot be used.',
                    allow_abbrev=False)
    start = parser.add_mutually_exclusive_group(required=True)
    start.add_argument('--preset', choices=tuple(PRESETS), help='the rack to start from')
    start.add_argument('--list-presets', action='store_true', help='show the presets and exit')
    parser.add_argument('--json', action='store_true', help='the same as --format json')
    parser.add_argument('--format', choices=('table', 'json'), help='output format (default: table)')

    def add_number(group, name, limits, unit, text, whole=False, **more):
        group.add_argument('--' + name.replace('_', '-'), type=number(limits, unit, whole), metavar=unit.upper() or 'N',
                           help=f'{text}, {limits[0]:.10g} to {limits[1]:.10g} {unit}'.rstrip(), **more)

    rack = parser.add_argument_group('rack')
    for name, (_, limits, unit, whole, text) in RACK_NUMBERS.items():
        add_number(rack, name, limits, unit, text, whole)
    for name, (_, allowed, text) in RACK_CHOICES.items():
        rack.add_argument('--' + name.replace('_', '-'), choices=allowed, help=text)
    add_number(rack, 'duty_cycle', thermal.DUTY_CYCLE, '', 'average / rated output of the amplifiers in the rack')

    mains = parser.add_argument_group('circuit')
    mains.add_argument('--circuit', choices=tuple(power.CIRCUIT_PRESETS), help='another circuit, with its usual wire')
    add_number(mains, 'breaker_amps', power.BREAKER_AMPS, 'A', 'rating of the breaker that is there; the wire stays')
    mains.add_argument('--gfci', action=argparse.BooleanOptionalAction, help='ground-fault protection')
    mains.add_argument('--wire-awg', type=int, choices=tuple(power.COPPER_OHM_PER_M), help='copper wire in the wall')
    add_number(mains, 'length_m', power.LENGTH_M, 'm', 'panel to outlet, one way')
    mains.add_argument('--add-shared-load', action='append', choices=tuple(power.LOAD_PRESETS), metavar='PRESET',
                       help='one more load on the circuit, outside the rack; repeatable: ' + ', '.join(power.LOAD_PRESETS))
    add_number(mains, 'dust_collector', power.LOAD_WATTS, 'W',
               f'a dust collector on the circuit, {DUST_COLLECTOR_W:g} W unless given; replaces that of the preset',
               nargs='?', const=DUST_COLLECTOR_W)
    mains.add_argument('--no-shared-loads', action='store_const', const=True,
                       help='take the workshop loads of the preset off the circuit')
    return parser


def main(argv=None):
    parser = make_parser()
    values = vars(parser.parse_args(argv))
    name, listing = values.pop('preset'), values.pop('list_presets')
    short, output = values.pop('json'), values.pop('format')
    if short and output == 'table':
        parser.error('--json: does not go with --format table')
    wants_json = short or output == 'json'
    options = {option: value for option, value in values.items() if value is not None}
    if listing:
        if options:
            parser.error('--list-presets: goes only with --json or --format')
        presets = {key: item['description'] for key, item in PRESETS.items()}
        print(as_json({'schema_version': SCHEMA_VERSION, 'presets': presets}) if wants_json else
              '\n'.join(f'{key:<25}{text}' for key, text in presets.items()))
        return 0
    try:
        report = build_report(name, options)
    except (thermal.RackThermalAdvisorError, power.PowerGroundingError) as error:
        parser.error(error.message)
    print(as_json(report) if wants_json else as_table(report))
    return report['exit_code']


if __name__ == '__main__':
    sys.exit(main())
