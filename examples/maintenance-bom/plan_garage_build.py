#!/usr/bin/env python3
"""Plan a garage audio build: does the hardware fit together, does it fit the budget, and is its care up to date?

Read-only and standard library only: nothing uses the network, plays sound, writes a file, buys anything or applies a
setting. The only files ever read are those given with --chain-file and --items-file.

  python3 examples/maintenance-bom/plan_garage_build.py
  python3 examples/maintenance-bom/plan_garage_build.py --preset tight-budget-warn --budget-usd 900
  python3 examples/maintenance-bom/plan_garage_build.py --days-since-gfci-test 45 --json
  python3 examples/maintenance-bom/plan_garage_build.py --baseline-json '{"spl_db":85}' --current-json '{"spl_db":83}'

Every figure, limit and verdict comes from two advisors, and each result goes through the audit of its own module:

  section               function                                         PASS  WARN  FAIL
  signal_chain          garage_audio.bom_advisor.validate_signal_chain   pass  warn  fail
  bom_budget            garage_audio.bom_advisor.evaluate_bom_budget     pass  warn  fail
  maintenance_schedule  garage_audio.maintenance_advisor.plan_maintenance_schedule  the same
  acoustic_drift        garage_audio.maintenance_advisor.assess_acoustic_drift      the same

The words on the right are the ``status`` of the advisor. In terms of its other fields that means:
  * signal_chain: ``compatible`` false is FAIL, and any other finding is WARN;
  * bom_budget: the verdicts ``incomplete`` and ``over_budget`` are FAIL and ``over_budget_optional`` is WARN.
    ``within_budget`` is PASS, or WARN if something else is wrong, such as no microphone or an unusual allocation;
  * maintenance_schedule and acoustic_drift: the severity ``ok`` is PASS, ``warn`` is WARN and ``action_required`` is
    FAIL. A safety task that is due today, and not only overdue, already requires action.
A section whose audit is not ``ok`` is FAIL. An audit that is ``ok`` with the status ``warn`` only repeats the findings
of an honest result, so it changes nothing. The overall status is the worst of the sections; a SKIPPED one does not
count.

What the advisors do not check:
  * whether the stated ratings, prices and dates are true, or whether a part can be bought. Tax and shipping count only
    if they are listed as items;
  * the room, compression, cable loss in the SPL, mounting, mains load and heat. A check that lacks its input is listed
    as "Not checked", and does not count against the status;
  * whether the list of items is the hardware of the signal chain. The two are judged apart, and only their topology has
    to agree here;
  * more than one subwoofer output: no topology has two. Every listed subwoofer needs an amplifier channel of its own,
    but the channels of the DAC are counted for one, and the delay between two subwoofers is not looked at;
  * the cause of a drift. The likely causes are hints and no diagnosis, and the intervals are rules of thumb.

garage_care_schedule.py in examples/maintenance spreads the same maintenance intervals over a calendar year. This script
judges the dates of today instead.

The presets are ILLUSTRATIVE, MADE-UP EXAMPLE VALUES, neither measurements nor offers. Replace them with your own.

Exit status: 0 for PASS and WARN, 1 for FAIL, 2 on invalid input, with one line "error: ..." on stderr.
"""
import argparse
import copy
import json
from pathlib import Path
import re
import sys
import textwrap

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import bom_advisor as bom  # noqa: E402
from garage_audio import maintenance_advisor as care  # noqa: E402
from garage_audio.target_curves import TargetCurveError, read_json_file  # noqa: E402

SCHEMA_VERSION = 1
WIDTH = 100
MAX_FILE_BYTES = 262_144
PASS, WARN, FAIL, SKIPPED = 'PASS', 'WARN', 'FAIL', 'SKIPPED'
RANK = {PASS: 0, WARN: 1, FAIL: 2}
STATUS_OF = {'pass': PASS, 'warn': WARN, 'fail': FAIL}      # both advisors use the same words
DEFAULT_PRESET = 'starter-2p1-garage'       # the one with every section, so that every option can be used
CHAIN, BUDGET, SCHEDULE, DRIFT = 'signal_chain', 'bom_budget', 'maintenance_schedule', 'acoustic_drift'
SECTIONS = {CHAIN: 'Signal chain', BUDGET: 'BOM budget', SCHEDULE: 'Maintenance schedule', DRIFT: 'Acoustic drift'}


# ---- presets: MADE-UP EXAMPLE VALUES, neither measurements nor offers ----------------------------
def _dac(channels):
    return {'channels': channels, 'output_type': 'balanced', 'max_output_vrms': 4.0, 'sample_rate_hz': 48000}


def _amp(name, channels, watts_8ohm, watts_4ohm):
    return {'name': name, 'channels': channels, 'rated_watts_8ohm': watts_8ohm, 'rated_watts_4ohm': watts_4ohm,
            'min_load_ohm': 4.0, 'input_sensitivity_vrms': 1.4, 'input_type': 'balanced'}


def _speaker(name, role, ohm, watts, sensitivity):
    return {'name': name, 'role': role, 'nominal_ohm': ohm, 'rms_watts': watts, 'sensitivity_db_1w1m': sensitivity}


def _item(category, name, qty, price, required=True):
    return {'category': category, 'name': name, 'qty': qty, 'unit_price_usd': price, 'required': required}


def _cables(interconnect, run, awg):
    return {'interconnect_length_m': interconnect, 'interconnect_type': 'balanced', 'speaker_run_m': run,
            'speaker_awg': awg}


SMALL_2P1 = {
    'topology': '2.1', 'dac': _dac(4),
    'amps': [_amp('Stereo amplifier', 2, 100.0, 160.0), _amp('Subwoofer amplifier', 1, 180.0, 300.0)],
    'speakers': [_speaker('Left main', 'main', 8.0, 80.0, 89.0), _speaker('Right main', 'main', 8.0, 80.0, 89.0),
                 _speaker('Subwoofer', 'sub', 4.0, 250.0, 88.0)],
    'cables': _cables(2.0, 5.0, 14),
    'bringup_accessories': {'measurement_mic': True, 'gfci_circuit': True}, 'distance_m': 3.0}

PRESETS = {
    'starter-2p1-garage': {
        'description': 'A modest 2.1 garage rig, within its budget and with its maintenance up to date.',
        'notes': [],
        CHAIN: SMALL_2P1,
        BUDGET: {
            'budget_usd': 1250.0, 'topology': '2.1',
            'items': [_item('host_dac', 'Small audio host', 1, 90.0),
                      _item('host_dac', '4-channel USB DAC', 1, 130.0),
                      _item('amplification', 'Stereo amplifier', 1, 150.0),
                      _item('amplification', 'Subwoofer amplifier', 1, 130.0),
                      _item('speakers', 'Main speaker', 2, 130.0),
                      _item('speakers', 'Subwoofer', 1, 190.0),
                      _item('cables_wiring', 'Speaker cable and interconnects', 1, 70.0),
                      _item('measurement_calibration', 'USB measurement microphone', 1, 80.0),
                      _item('acoustic_treatment', 'Absorber panel', 2, 40.0, False)]},
        SCHEDULE: {'days_since_gfci_test': 12.0, 'days_since_config_backup': 30.0, 'days_since_terminal_check': 60.0,
                   'days_since_amp_dust_clean': 60.0, 'days_since_baseline_sweep': 90.0,
                   'environment_class': 'unconditioned_mild'},
        DRIFT: {'baseline': {'spl_db': 85.0, 'thd_pct': 0.4, 'noise_floor_dbfs': -78.0, 'channel_balance_db': 0.2,
                             'crossover_phase_shift_deg': 5.0, 'usb_xruns_per_hour': 0.0},
                'current': {'spl_db': 84.7, 'thd_pct': 0.45, 'noise_floor_dbfs': -77.5, 'channel_balance_db': 0.4,
                            'crossover_phase_shift_deg': 8.0, 'usb_xruns_per_hour': 0.0}}},
    'biamp-dual-sub-workshop': {
        'description': 'An active bi-amp woodshop rig with two subwoofers. It fits and is paid for, but the dust '
                       'needs attention soon.',
        'notes': ['Two subwoofers are only partly covered. The topology biamp_sub has one subwoofer output, so the DAC '
                  'needs 5 channels here and not 6. Both subwoofers are listed: each needs an amplifier channel and '
                  'adds to the level. The delay and the level between the two are not judged.'],
        CHAIN: {
            'topology': 'biamp_sub', 'dac': _dac(8),
            'amps': [_amp('Woofer amplifier', 2, 200.0, 320.0), _amp('Tweeter amplifier', 2, 50.0, 80.0),
                     _amp('Subwoofer amplifier', 2, 250.0, 400.0)],
            'speakers': [_speaker('Left woofer', 'woofer', 8.0, 200.0, 94.0),
                         _speaker('Right woofer', 'woofer', 8.0, 200.0, 94.0),
                         _speaker('Left tweeter', 'tweeter', 8.0, 40.0, 104.0),
                         _speaker('Right tweeter', 'tweeter', 8.0, 40.0, 104.0),
                         _speaker('Front subwoofer', 'sub', 4.0, 400.0, 92.0),
                         _speaker('Rear subwoofer', 'sub', 4.0, 400.0, 92.0)],
            'cables': _cables(4.0, 8.0, 12),
            'bringup_accessories': {'tweeter_protection_cap_uf': 20.0, 'measurement_mic': True, 'gfci_circuit': True},
            'distance_m': 4.0, 'f_protect_hz': 1000.0},
        BUDGET: {
            'budget_usd': 4000.0, 'topology': 'biamp_sub',
            'items': [_item('host_dac', 'Small audio host', 1, 150.0),
                      _item('host_dac', '8-channel USB DAC', 1, 350.0),
                      _item('amplification', 'Two-channel amplifier', 3, 300.0),
                      _item('speakers', 'Two-way speaker with separate terminals', 2, 450.0),
                      _item('speakers', 'Subwoofer', 2, 380.0),
                      _item('cables_wiring', 'Speaker cable and balanced interconnects', 1, 180.0),
                      _item('cables_wiring', 'Tweeter protection capacitor 20 uF', 2, 12.0),
                      _item('measurement_calibration', 'Measurement microphone and stand', 1, 150.0),
                      _item('acoustic_treatment', 'Bass trap', 4, 60.0, False)]},
        SCHEDULE: {'days_since_gfci_test': 10.0, 'days_since_config_backup': 40.0, 'days_since_terminal_check': 45.0,
                   'days_since_amp_dust_clean': 80.0, 'days_since_baseline_sweep': 100.0,
                   'environment_class': 'unconditioned_dusty_humid'}},
    'overdue-dusty-shop-fail': {
        'description': 'A dusty, humid shop whose safety tasks are overdue and whose sound drifted badly. Shown '
                       'because it fails.',
        'notes': ['The rig is already there, so this preset has no bill of materials.'],
        CHAIN: SMALL_2P1,
        SCHEDULE: {'days_since_gfci_test': 150.0, 'days_since_config_backup': 400.0,
                   'days_since_terminal_check': 210.0, 'days_since_amp_dust_clean': 300.0,
                   'days_since_baseline_sweep': 420.0, 'environment_class': 'unconditioned_dusty_humid'},
        DRIFT: {'baseline': {'spl_db': 85.0, 'thd_pct': 0.5, 'noise_floor_dbfs': -78.0, 'channel_balance_db': 0.2,
                             'crossover_phase_shift_deg': 5.0, 'usb_xruns_per_hour': 0.0},
                'current': {'spl_db': 81.0, 'thd_pct': 3.4, 'noise_floor_dbfs': -73.0, 'channel_balance_db': -1.6,
                            'crossover_phase_shift_deg': 12.0, 'usb_xruns_per_hour': 2.0}}},
    'tight-budget-warn': {
        'description': 'A 2.1 build that is over its budget until optional items are dropped. Shown because it warns.',
        'notes': ['Nothing is built yet, so this preset has neither a maintenance schedule nor a checkup.'],
        CHAIN: SMALL_2P1,
        BUDGET: {
            'budget_usd': 1000.0, 'topology': '2.1',
            'items': [_item('host_dac', 'Small audio host', 1, 80.0),
                      _item('host_dac', '4-channel USB DAC', 1, 120.0),
                      _item('amplification', 'Stereo amplifier', 1, 140.0),
                      _item('amplification', 'Subwoofer amplifier', 1, 120.0),
                      _item('speakers', 'Main speaker', 2, 120.0),
                      _item('speakers', 'Subwoofer', 1, 160.0),
                      _item('cables_wiring', 'Speaker cable and interconnects', 1, 60.0),
                      _item('cables_wiring', 'Cable channel for the wall', 1, 30.0, False),
                      _item('measurement_calibration', 'USB measurement microphone', 1, 70.0),
                      _item('acoustic_treatment', 'Absorber panel', 3, 40.0, False)]}},
}

# ---- options -------------------------------------------------------------------------------------
DAYS = (0.0, care.MAX_DAYS)
# Options that replace one number: name -> (section, group inside the payload or None, field, limits, unit, help).
NUMBERS = {
    'distance_m': (CHAIN, None, 'distance_m', bom.DISTANCE_M, 'm', 'speakers to the listener'),
    'f_protect_hz': (CHAIN, None, 'f_protect_hz', bom.PROTECT_HZ, 'Hz',
                     'corner that the tweeter protection capacitor should have'),
    'interconnect_m': (CHAIN, 'cables', 'interconnect_length_m', bom.LENGTH_M, 'm', 'DAC to the amplifiers'),
    'speaker_run_m': (CHAIN, 'cables', 'speaker_run_m', bom.LENGTH_M, 'm', 'amplifier to the speaker, one way'),
    'speaker_awg': (CHAIN, 'cables', 'speaker_awg', bom.AWG, 'AWG', 'gauge of the speaker cable, a whole number'),
    'tweeter_cap_uf': (CHAIN, 'bringup_accessories', 'tweeter_protection_cap_uf', bom.CAPACITOR_UF, 'uF',
                       'capacitor in series with every tweeter'),
    'budget_usd': (BUDGET, None, 'budget_usd', bom.BUDGET_USD, 'USD', 'the budget'),
    'days_since_gfci_test': (SCHEDULE, None, 'days_since_gfci_test', DAYS, 'days', 'GFCI outlet test'),
    'days_since_config_backup': (SCHEDULE, None, 'days_since_config_backup', DAYS, 'days',
                                 'backup of the configuration'),
    'days_since_terminal_check': (SCHEDULE, None, 'days_since_terminal_check', DAYS, 'days',
                                  'check of the speaker terminals'),
    'days_since_amp_dust_clean': (SCHEDULE, None, 'days_since_amp_dust_clean', DAYS, 'days',
                                  'cleaning of the amplifier'),
    'days_since_baseline_sweep': (SCHEDULE, None, 'days_since_baseline_sweep', DAYS, 'days', 'baseline sweep'),
}
WHOLE = ('speaker_awg',)
DAY_OPTIONS = tuple(name for name in NUMBERS if name.startswith('days_since_'))
# Options that carry a whole input. Their value is not repeated in the report.
JSON_OPTIONS = ('chain_json', 'chain_file', 'items_json', 'items_file', 'baseline_json', 'current_json')
HOW_TO_ADD = {CHAIN: '--chain-json or --chain-file', BUDGET: '--items-json or --items-file',
              SCHEDULE: 'a --days-since-... option', DRIFT: '--baseline-json and --current-json'}
ASSUMPTIONS_NOTE = ('The preset values are made-up examples, neither measurements nor offers. Replace them with your '
                    'own.')


class PlanInputError(ValueError):
    """Options that cannot be used, or not together."""


INPUT_ERRORS = (PlanInputError, TargetCurveError)
ADVISOR_ERRORS = (bom.BomAdvisorError, care.MaintenanceAdvisorError)


def option(name):
    return '--' + name.replace('_', '-')


# ---- inputs --------------------------------------------------------------------------------------
def read_json(given, name, kind):
    """The value of a ..._json or ..._file option, or None if it is not given. The advisor checks the inside."""
    if name not in given:
        return None
    if name.endswith('_file'):
        value = read_json_file(given[name], option(name), MAX_FILE_BYTES)
    else:
        try:
            value = json.loads(given[name])
        except (ValueError, RecursionError):
            raise PlanInputError(f'{option(name)}: not valid JSON') from None
    if not isinstance(value, kind):
        raise PlanInputError(f"{option(name)}: must be a JSON {'object' if kind is dict else 'list'}")
    return value


def first(*values):
    return next((value for value in values if value is not None), None)


def need(inputs, section, name, preset):
    if inputs[section] is None:
        raise PlanInputError(f'{option(name)}: the preset {preset} has no {SECTIONS[section].lower()}; add one with '
                             f'{HOW_TO_ADD[section]}')
    return inputs[section]


def put(payload, group, field, value):
    """Set one field. A group that is no object is left alone, so that the advisor refuses it."""
    if group is not None:
        if payload.get(group) is None:
            payload[group] = {}
        payload = payload[group]
    if isinstance(payload, dict):
        payload[field] = value


def gather(preset, given):
    """{section: the payload for its advisor, or None}: the preset with the options applied."""
    inputs = {name: copy.deepcopy(PRESETS[preset].get(name)) for name in SECTIONS}
    chain = first(read_json(given, 'chain_json', dict), read_json(given, 'chain_file', dict))
    items = first(read_json(given, 'items_json', list), read_json(given, 'items_file', list))
    checkups = {name: read_json(given, f'{name}_json', dict) for name in ('baseline', 'current')}

    if chain is not None:
        inputs[CHAIN] = chain
    if items is not None:
        inputs[BUDGET] = {**(inputs[BUDGET] or {}), 'items': items}
    if inputs[SCHEDULE] is None and any(name in given for name in DAY_OPTIONS):
        inputs[SCHEDULE] = {}
    if any(value is not None for value in checkups.values()):
        inputs[DRIFT] = {**(inputs[DRIFT] or {}), **{name: value for name, value in checkups.items()
                                                     if value is not None}}
        for name in checkups:
            if name not in inputs[DRIFT]:
                raise PlanInputError(f"{option(f'{name}_json')}: is needed too, as the preset {preset} has no checkup")

    for name, (section, group, field, *_) in NUMBERS.items():
        if name in given:
            put(need(inputs, section, name, preset), group, field, given[name])
    if 'environment_class' in given:
        need(inputs, SCHEDULE, 'environment_class', preset)['environment_class'] = given['environment_class']
    if 'gfci_circuit' in given:
        put(need(inputs, CHAIN, 'gfci_circuit', preset), 'bringup_accessories', 'gfci_circuit', given['gfci_circuit'])
    if 'measurement_mic' in given:          # every preset has a chain
        put(inputs[CHAIN], 'bringup_accessories', 'measurement_mic', given['measurement_mic'])
        if inputs[BUDGET] is not None:
            inputs[BUDGET]['measurement_mic'] = given['measurement_mic']
    if 'tweeter_protection_cap' in given:
        need(inputs, BUDGET, 'tweeter_protection_cap', preset)['tweeter_protection_cap'] = given[
            'tweeter_protection_cap']
        if not given['tweeter_protection_cap']:
            if 'tweeter_cap_uf' in given:
                raise PlanInputError('--no-tweeter-protection-cap: cannot be combined with --tweeter-cap-uf')
            put(inputs[CHAIN], 'bringup_accessories', 'tweeter_protection_cap_uf', None)
    agree_on_topology(inputs, given)
    if inputs[BUDGET] is not None and 'budget_usd' not in inputs[BUDGET]:
        raise PlanInputError(f'--budget-usd: is needed too, as the preset {preset} has no budget')
    return inputs


def agree_on_topology(inputs, given):
    """--topology is for both sections; otherwise one that states none takes that of the other."""
    pair = [inputs[name] for name in (CHAIN, BUDGET) if inputs[name] is not None]
    stated = [part['topology'] for part in pair if part.get('topology') is not None]
    topology = given.get('topology', stated[0] if stated else None)
    if 'topology' not in given and any(other != topology for other in stated):
        raise PlanInputError('--topology: is needed, as the signal chain and the bill of materials have different '
                             'topologies')
    if topology is not None:
        for part in pair:
            part['topology'] = topology


# ---- sections ------------------------------------------------------------------------------------
# Section: (evaluate, audit), looked up when they are called.
ADVISORS = {
    CHAIN: (lambda payload: bom.validate_signal_chain(payload),
            lambda payload, result: bom.audit_bom_plan({'kind': CHAIN, 'inputs': payload, 'result': result})),
    BUDGET: (lambda payload: bom.evaluate_bom_budget(payload),
             lambda payload, result: bom.audit_bom_plan({'kind': BUDGET, 'inputs': payload, 'result': result})),
    SCHEDULE: (lambda payload: care.plan_maintenance_schedule(payload),
               lambda payload, result: care.audit_maintenance_plan({'inputs': payload, 'result': result})),
    DRIFT: (lambda payload: care.assess_acoustic_drift(payload),
            lambda payload, result: care.audit_maintenance_plan({'inputs': payload, 'result': result})),
}


def worst(statuses):
    return max(statuses, key=RANK.__getitem__)


def evaluate(name, payload):
    """One section of the report."""
    run, check = ADVISORS[name]
    try:
        result = run(payload)
    except ADVISOR_ERRORS as error:
        module = bom if isinstance(error, bom.BomAdvisorError) else care
        raise PlanInputError(f"{SECTIONS[name].lower()}: {module.error_payload(error)['message']}") from None
    audit = check(payload, result)
    findings = [] if audit['ok'] else [{'status': FAIL, 'message': f'The audit failed: {text}'}
                                       for text in audit['violations'] or ['no reason given']]
    findings += [{'status': FAIL, 'message': text} for text in result['violations']]
    findings += [{'status': WARN, 'message': text} for text in result['warnings']]
    return {'status': STATUS_OF[result['status']] if audit['ok'] else FAIL, 'inputs': payload, 'result': result,
            'audit': audit, 'findings': findings}


def build_report(preset, given):
    """Everything the report shows, as one dict that can be written as JSON."""
    sections = {name: None if payload is None else evaluate(name, payload)
                for name, payload in gather(preset, given).items()}
    present = {name: item for name, item in sections.items() if item}
    status = worst(item['status'] for item in present.values())
    return {
        'schema_version': SCHEMA_VERSION, 'kind': 'garage_build_plan', 'applied': False, 'live_sound_changed': False,
        'preset': preset, 'preset_description': PRESETS[preset]['description'], 'illustrative_assumptions': True,
        'status': status, 'exit_code': int(status == FAIL),
        'section_status': {name: item['status'] if item else SKIPPED for name, item in sections.items()},
        'audits_ok': all(item['audit']['ok'] for item in present.values()),
        # A path or a whole parts list does not belong here.
        'overrides': {name: '(given)' if name in JSON_OPTIONS else value for name, value in given.items()},
        **sections,
        'findings': [{'section': name, **entry} for name, item in present.items() for entry in item['findings']],
        'recommendations': [f'{SECTIONS[name]}: {text}' for name, item in present.items()
                            for text in item['result']['recommendations']],
        'notes': [ASSUMPTIONS_NOTE, *PRESETS[preset]['notes']],
        'safety_notes': list(dict.fromkeys(item['result']['safety_note'] for item in present.values()))}


# ---- text ----------------------------------------------------------------------------------------
def _wrap(text, first_line='', rest=None):
    return textwrap.wrap(text, WIDTH, initial_indent=first_line,
                         subsequent_indent=first_line if rest is None else rest, break_on_hyphens=False)


def _rows(rows):
    return [line for label, value in rows for line in _wrap(value, f'  {label:<27}', ' ' * 29)]


def _known(value, form, unknown='none'):
    return unknown if value is None else format(value, form)


def _chain_lines(result):
    cable, spl, protection = result['speaker_cable'], result['spl'], result['tweeter_protection']
    rows = [('Topology', f"{result['topology']}, needs {result['required_channels']} channels; the DAC has "
                         f"{result['dac_channels']}, the amplifiers {result['amp_channels']}"),
            ('Compatible', 'yes' if result['compatible'] else 'NO')]
    rows += [('Amplifier', f"{amp['name']}: input level {amp['level_ratio']:.2f} times its sensitivity, "
                           f"adapter {amp['adapter'] or 'none'}") for amp in result['amps']]
    rows += [('Speaker', f"{row['name']} ({row['role']}): {row['nominal_ohm']:g} ohm on "
                         f"{row['amp_name'] or 'nothing'}, {_known(row['amp_watts'], '.0f')} W, "
                         f"{_known(row['power_ratio'], '.2f')} times its rating")
             for row in result['speakers']]
    rows += [('Speaker cable', f"{cable['speaker_run_m']:g} m of AWG {cable['speaker_awg']}, worst loss "
                               f"{cable['worst_loss_db']:.2f} dB, recommended "
                               + ('none is thick enough' if cable['recommended_speaker_awg'] is None
                                  else f"AWG {cable['recommended_speaker_awg']}")),
             ('Highest level', f"{spl['system_max_spl_db']:.1f} dB at {spl['distance_m']:g} m, limited by the role "
                               f"{spl['limiting_role']}")]
    if protection['required']:
        rows.append(('Tweeter protection', f"{_known(protection['installed_cap_uf'], 'g')} uF stated; recommended "
                     + (', '.join(f"{row['recommended_cap_uf']:.1f} uF for {row['name']}"
                                  for row in protection['tweeters']) or 'unknown, as no tweeter is listed')))
    return _rows(rows)


def _budget_lines(result):
    lines = [f"  {'Category':<27}{'Items':>6}{'Cost USD':>14}{'Share':>9}"]
    lines += [f"  {name:<27}{part['items']:>6}{part['cost_usd']:>14.2f}{part['percent_of_total']:>7.1f} %"
              for name, part in result['categories'].items()]
    rows = [('Verdict', result['verdict']),
            ('Total cost', f"{result['total_cost_usd']:.2f} USD ({result['required_cost_usd']:.2f} required, "
                           f"{result['optional_cost_usd']:.2f} optional)"),
            ('Budget', f"{result['budget_usd']:.2f} USD, cost against budget {result['budget_delta_usd']:+.2f} USD "
                       f"({result['budget_delta_pct']:+.1f} %)")]
    if result['drop_candidates']:
        rows.append(('Could be dropped', ', '.join(row['name'] for row in result['drop_candidates'])
                     + f"; leaves {result['cost_after_drops_usd']:.2f} USD"))
    return lines + _rows(rows)


def _schedule_lines(result):
    lines = [f"  {'Task':<27}{'Days since':>12}{'Interval':>10}  State"]
    lines += [f"  {row['task']:<27}{_known(row['days_since'], '.7g', 'no record'):>12}{row['interval_days']:>10g}  "
              f"{row['status']}{' (safety)' if row['safety'] else ''}"
              for state in ('due_now', 'due_soon', 'up_to_date') for row in result[state]]
    return lines + _rows([('Environment', result['inputs']['environment_class']),
                          ('Verdict', f"{result['verdict']} (severity {result['severity']})")])


def _drift_lines(result):
    lines = [f"  {'Metric':<27}{'Baseline':>12}{'Current':>12}{'Change':>12}  Severity"]
    lines += [f"  {name:<27}{_known(row['baseline'], 'g', '-'):>12}{_known(row['current'], 'g', '-'):>12}"
              f"{_known(row['delta'], '+g', '-'):>12}  {row['severity'] or 'not compared'}"
              for name, row in result['metrics'].items()]
    return lines + _rows([('Verdict', f"{result['verdict']} (severity {result['severity']})"),
                          *(('Likely cause', text) for text in result['likely_causes']),
                          *((f"Inspection step {step['priority']}", step['action'])
                            for step in result['inspection_checklist'])])


RENDER = {CHAIN: _chain_lines, BUDGET: _budget_lines, SCHEDULE: _schedule_lines, DRIFT: _drift_lines}


def _section_lines(name, item):
    result, audit = item['result'], item['audit']
    # The checks of one module have a reason, those of the other a message.
    unchecked = [f"{check['name']}: {check.get('reason') or check.get('message')}" for check in result['checks']
                 if check['status'] == 'skipped']
    return RENDER[name](result) + _rows([
        *(('Not checked', text) for text in unchecked),
        ('Audit', f"{'ok' if audit['ok'] else 'FAILED'} (audit status {audit['status']})")])


def render_text(data):
    lines = ['Garage build, budget and maintenance plan', '', f"Preset: {data['preset']}",
             *_wrap(data['preset_description'], '  '), *_wrap(f'MADE-UP EXAMPLE VALUES: {ASSUMPTIONS_NOTE}', '  ')]
    if data['overrides']:
        lines.append('Overrides:')
        for name, value in data['overrides'].items():
            lines.append(f"  {name} = {f'{value:.10g}' if type(value) is float else value}")
    lines += ['', f"OVERALL STATUS: {data['status']}"]
    for name, title in SECTIONS.items():
        lines += ['', f"{title}: {data['section_status'][name]}"]
        lines += (_section_lines(name, data[name]) if data[name] else
                  _wrap(f'The preset has no input for this; add it with {HOW_TO_ADD[name]}.', '  '))
    findings = [f"{item['status']}  {SECTIONS[item['section']]}: {item['message']}" for item in data['findings']]
    for title, texts in (('Findings', findings), ('Recommendations', data['recommendations']),
                         ('Notes', [*data['notes'], *data['safety_notes']])):
        lines += ['', f'{title}:']
        for text in texts or ['none']:
            lines += _wrap(text, '  - ', '    ')
    return '\n'.join(lines)


# ---- command line --------------------------------------------------------------------------------
def number(limits, unit='', whole=False):
    """An argparse type: a finite decimal number within ``limits``. Refuses NaN and infinities."""
    pattern = r'[+-]?[0-9]{1,20}' if whole else r'[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?'

    def parse(text):
        if not re.fullmatch(pattern, text):
            raise argparse.ArgumentTypeError(f"{text[:20]!r} is not a {'whole' if whole else 'finite'} number")
        value = int(text) if whole else float(text)
        if not limits[0] <= value <= limits[1]:     # also 1e999, which is an infinity
            raise argparse.ArgumentTypeError(f'{text[:20]!r} is not from {limits[0]:.10g} to {limits[1]:.10g} {unit}')
        return value if whole else value + 0.0      # no -0.0
    return parse


class Parser(argparse.ArgumentParser):
    """Errors are one line on stderr, without the long usage text."""

    def error(self, message):
        line = ' '.join(message.split())
        self.exit(2, 'error: ' + ''.join(char if char.isprintable() else '?' for char in line) + '\n')


def build_parser():
    presets = '\n'.join(textwrap.fill(f"{name}: {preset['description']}", WIDTH, initial_indent='  ',
                                      subsequent_indent='      ', break_on_hyphens=False)
                        for name, preset in PRESETS.items())
    parser = Parser(
        allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter,
        description='Plan a garage audio build: signal chain, budget, maintenance schedule and acoustic drift.\n'
                    'Read-only: plays no sound, writes no file, buys nothing and applies nothing.',
        epilog=f'presets (made-up example values, neither measurements nor offers):\n{presets}\n\n'
               'exit status:\n  0  PASS or WARN\n  1  FAIL\n  2  invalid input')
    parser.add_argument('--preset', choices=tuple(PRESETS), default=DEFAULT_PRESET,
                        help='the starting values (default: %(default)s)')
    parser.add_argument('--list-presets', action='store_true', help='list the presets and exit')
    parser.add_argument('--json', action='store_true', help='print JSON with all advisor inputs, results and audits')

    switch = argparse.BooleanOptionalAction
    group = parser.add_argument_group('signal chain and budget together')
    group.add_argument('--topology', choices=tuple(bom.TOPOLOGIES), help='of the signal chain and of the budget')
    group.add_argument('--measurement-mic', action=switch,
                       help='whether a measurement microphone is there. In the budget, one in the list still counts')
    group.add_argument('--tweeter-protection-cap', action=switch,
                       help='whether tweeter protection capacitors are there without being in the list; the signal '
                            'chain needs their value by --tweeter-cap-uf. With --no- none counts anywhere')

    groups = {CHAIN: parser.add_argument_group('signal chain'), BUDGET: parser.add_argument_group('BOM budget'),
              SCHEDULE: parser.add_argument_group('maintenance schedule',
                                                  'a task without a date counts as due now'),
              DRIFT: parser.add_argument_group('acoustic drift')}
    source = groups[CHAIN].add_mutually_exclusive_group()
    source.add_argument('--chain-json', metavar='JSON',
                        help='another signal chain: an object with the fields of validate_signal_chain in '
                             'garage_audio/bom_advisor.py')
    source.add_argument('--chain-file', metavar='PATH', help='the same from a file')
    source = groups[BUDGET].add_mutually_exclusive_group()
    source.add_argument('--items-json', metavar='JSON',
                        help='another bill of materials: a list of objects with category, name, qty, unit_price_usd '
                             f"and optionally required. Categories: {', '.join(bom.CATEGORIES)}")
    source.add_argument('--items-file', metavar='PATH', help='the same from a file')
    for name, (section, _, _, limits, unit, text) in NUMBERS.items():
        groups[section].add_argument(option(name), type=number(limits, unit, name in WHOLE), metavar=unit.upper(),
                                     help=f'{text}, {limits[0]:.10g} to {limits[1]:.10g}')
    groups[CHAIN].add_argument('--gfci-circuit', action=switch,
                               help='whether the circuit has ground-fault protection')
    groups[SCHEDULE].add_argument('--environment-class', choices=care.ENVIRONMENTS,
                                  help='climate of the garage, which shortens the intervals')
    for name, text in (('baseline', 'the checkup to compare with: an object with some of spl_db, thd_pct, '
                                    'noise_floor_dbfs, channel_balance_db, crossover_phase_shift_deg and '
                                    'usb_xruns_per_hour'), ('current', 'the checkup of today, with the same fields')):
        groups[DRIFT].add_argument(f'--{name}-json', metavar='JSON', help=text)
    return parser


def list_presets(as_json):
    if as_json:
        return json.dumps({'illustrative_assumptions': True, 'default': DEFAULT_PRESET, 'presets': PRESETS}, indent=2,
                          allow_nan=False)
    return '\n'.join(['Made-up example values, neither measurements nor offers:',
                      *(f"{name}: {preset['description']}" for name, preset in PRESETS.items())])


def show(text):
    """Print it even where the terminal cannot show every character of a name."""
    encoding = getattr(sys.stdout, 'encoding', None) or 'utf-8'
    print(text.encode(encoding, 'backslashreplace').decode(encoding))


def main(argv=None):
    parser = build_parser()
    given = {name: value for name, value in vars(parser.parse_args(argv)).items() if value is not None}
    preset, listing, as_json = given.pop('preset'), given.pop('list_presets'), given.pop('json')
    if listing:
        if given:
            parser.error(f"--list-presets: cannot be combined with {', '.join(map(option, given))}")
        show(list_presets(as_json))
        return 0
    try:
        data = build_report(preset, given)
    except INPUT_ERRORS as error:
        parser.error(str(error))
    show(json.dumps(data, indent=2, allow_nan=False) if as_json else render_text(data))
    return data['exit_code']


if __name__ == '__main__':
    sys.exit(main())
