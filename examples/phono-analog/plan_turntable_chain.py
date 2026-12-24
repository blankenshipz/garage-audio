#!/usr/bin/env python3
"""Plan a turntable, phono preamp or analog line-input chain: gain, loading, headroom, arm resonance, rumble and hum.

Read-only and standard library only: nothing uses the network, records, plays, writes a file or applies a setting.

  python3 examples/phono-analog/plan_turntable_chain.py
  python3 examples/phono-analog/plan_turntable_chain.py --list-presets
  python3 examples/phono-analog/plan_turntable_chain.py --preset mm-umc1820 --preamp-gain-db 40
  python3 examples/phono-analog/plan_turntable_chain.py --preset ported-sub-no-filter --has-rumble-filter
  python3 examples/phono-analog/plan_turntable_chain.py --preset cassette-deck-line --source-standard aux_2vrms --json

Every number and verdict comes from garage_audio.phono_cartridge_advisor and garage_audio.analog_input_advisor; their
docstrings have the formulas and limits. This script only picks the inputs, hands them on and lays out the result.

The sections, and what judges them:
  * phono_chain    audit_phono_chain: gain for the ADC, loading, treble, overload, arm resonance; turntables only
  * phono_stage    plan_phono_stage: gain for the line standard, overload at the nominal level; turntables only
  * adc_headroom   evaluate_adc_headroom
  * hum            evaluate_ground_loop_and_hum
  * rumble_filter  the subsonic_filter check of audit_analog_input_plan; turntables only

OVERALL STATUS = the worst status of these sections. A section that does not apply is not counted. Two rules follow:
  * a high hum risk FAILS here, as in evaluate_ground_loop_and_hum. audit_analog_input_plan only warns for it, because
    hum does not damage a speaker; its own status is shown as well, so the two can differ;
  * a turntable on a ported subwoofer without a rumble filter FAILS, as in audit_analog_input_plan, although
    audit_phono_chain and plan_phono_stage only warn.

How the inputs are handed on:
  * the preamp output that audit_phono_chain works out is the source of the ADC, and its groove peaks are the crest;
  * --input-pad-db and --interface-gain-db shift the full scale that audit_phono_chain sees;
  * plan_phono_stage wants the output at 5 cm/s, so a rated output at another velocity is scaled to that. It has no
    moving iron (mi), which is passed as mm: both are made for 47000 ohm. Tonearm wire and cable are one capacitance;
  * --cable-length-m only counts for hum. It does not change --cable-pf.

How options replace values of the preset: each one replaces its own value. In addition --source-vrms drops the source
standard, --compliance-100hz-cu drops the compliance at 10 Hz, and another --cartridge-type drops the inductance, the
coil resistance and the capacitance range of the old cartridge. What was dropped is listed. The rest stays, so check
it: another cartridge also has another output and mass. Options for the other kind of source are refused.

The presets are ILLUSTRATIVE EXAMPLE VALUES, no measurements and no data sheets. Replace them with your own.

Exit status: 0 for PASS and WARN, 1 for FAIL, 2 on invalid input, with one line "error: ..." on stderr.
"""
import argparse
import json
from pathlib import Path
import re
import sys
import textwrap

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import analog_input_advisor as analog  # noqa: E402
from garage_audio import phono_cartridge_advisor as phono  # noqa: E402

SCHEMA_VERSION = 1
WIDTH = 100
DEFAULT_PRESET = 'mm-scarlett-2i2'
STATUSES = ('PASS', 'WARN', 'FAIL')
PRESET_NOTE = 'Presets are illustrative example values, no measurements and no data sheets. Replace them with your own.'
GAIN_NOTE = ('In the advice of adc_headroom "preamp gain" is the input gain of the audio interface, not the phono '
             'preamp. If several sections advise on the level, change one thing and run the plan again.')
RUN_NOTE = 'hum: only the one stated cable run is judged; run the plan again for every other cable.'

# ILLUSTRATIVE EXAMPLE VALUES. The names are the keys of OPTIONS below.
_MM = {'cartridge_type': 'mm', 'rated_output_mv': 5.0, 'reference_velocity_cm_s': 5.0, 'coil_inductance_mh': 450.0,
       'coil_resistance_ohm': 800.0, 'load_resistance_ohm': 47000.0, 'tonearm_wire_pf': 30.0, 'cable_pf': 90.0,
       'preamp_input_pf': 100.0, 'recommended_min_pf': 150.0, 'recommended_max_pf': 300.0,
       'preamp_input_overload_mv': 100.0, 'peak_groove_velocity_cm_s': 30.0, 'tonearm_effective_mass_g': 10.0,
       'cartridge_mass_g': 6.0, 'mounting_hardware_g': 0.5, 'compliance_cu': 16.0}
_MC = {**_MM, 'cartridge_type': 'mc_low', 'rated_output_mv': 0.4, 'coil_inductance_mh': 0.03,
       'coil_resistance_ohm': 10.0, 'load_resistance_ohm': 100.0, 'recommended_min_pf': None,
       'recommended_max_pf': None, 'preamp_input_overload_mv': 10.0, 'cartridge_mass_g': 8.0, 'compliance_cu': 13.0}
_ROOM = {'subwoofer_type': 'sealed', 'has_rumble_filter': False, 'limiter_dbfs': -1.0}
_ADC = {'adc_dynamic_range_db': 110.0, 'input_pad_db': 0.0, 'interface_gain_db': 0.0, 'target_nominal_dbfs': -18.0}
_PHONO_RUN = {'connection_type': 'unbalanced_rca', 'cable_length_m': 1.2, 'separate_ac_outlets': False,
              'near_shop_emi': False, 'mains_hz': 60, 'is_phono_run': True, 'has_phono_ground_wire': True}
_LINE_RUN = {'connection_type': 'unbalanced_rca', 'cable_length_m': 2.0, 'separate_ac_outlets': False,
             'near_shop_emi': False, 'mains_hz': 60}
_SCARLETT = {**_ADC, 'interface': 'scarlett_2i2', 'target_line_standard': 'pro_plus4dbu', 'preamp_gain_db': 44.0}
_UMC = {**_ADC, 'interface': 'umc1820', 'target_line_standard': 'consumer_minus10dbv', 'preamp_gain_db': 36.0}

PRESETS = {
    'mm-scarlett-2i2': {
        'description': 'MM cartridge, phono preamp with 44 dB, line input of a Scarlett 2i2, short grounded cable.',
        'source': 'turntable', 'values': {**_MM, **_ROOM, **_SCARLETT, **_PHONO_RUN}},
    'mm-umc1820': {
        'description': 'The same MM cartridge into a UMC1820. Its line input clips 11 dB earlier, so the preamp '
                       'is set to 36 dB.',
        'source': 'turntable', 'values': {**_MM, **_ROOM, **_UMC, **_PHONO_RUN}},
    'mm-long-cable-treble': {
        'description': 'MM cartridge with a long, high-capacitance RCA cable to the preamp. It makes the treble '
                       'harsh around 10 kHz and dulls what is above.',
        'source': 'turntable',
        'values': {**_MM, **_ROOM, **_SCARLETT, **_PHONO_RUN, 'cable_pf': 330.0, 'cable_length_m': 2.8}},
    'mc-low-mc-preamp': {
        'description': 'Low-output MC into a real MC input: 66 dB and a load of 100 ohm.',
        'source': 'turntable', 'values': {**_MC, **_ROOM, **_SCARLETT, **_PHONO_RUN, 'preamp_gain_db': 66.0}},
    'mc-low-into-mm-input': {
        'description': 'The same low-output MC plugged into an MM input by mistake: 40 dB and 47000 ohm.',
        'source': 'turntable',
        'values': {**_MC, **_ROOM, **_SCARLETT, **_PHONO_RUN, 'preamp_gain_db': 40.0, 'load_resistance_ohm': 47000.0,
                   'preamp_input_overload_mv': 100.0}},
    'ported-sub-with-filter': {
        'description': 'MM turntable on a ported garage subwoofer, with a rumble high-pass in place.',
        'source': 'turntable',
        'values': {**_MM, **_ROOM, **_UMC, **_PHONO_RUN, 'subwoofer_type': 'ported', 'has_rumble_filter': True}},
    'ported-sub-no-filter': {
        'description': 'The same turntable and ported subwoofer without a rumble high-pass.',
        'source': 'turntable', 'values': {**_MM, **_ROOM, **_UMC, **_PHONO_RUN, 'subwoofer_type': 'ported'}},
    'heavy-arm-soft-cartridge': {
        'description': 'Soft, high-compliance cartridge in a heavy arm on a sealed subwoofer, without a rumble filter.',
        'source': 'turntable',
        'values': {**_MM, **_ROOM, **_UMC, **_PHONO_RUN, 'tonearm_effective_mass_g': 14.0, 'compliance_cu': 22.0}},
    'long-rca-hum-and-clip': {
        'description': 'Preamp turned up to 46 dB, then 9 m of poorly shielded, unbalanced RCA to a UMC1820 on '
                       'another outlet, past a compressor and dimmers.',
        'source': 'turntable',
        'values': {**_MM, **_ROOM, **_UMC, **_PHONO_RUN, 'preamp_gain_db': 46.0, 'cable_length_m': 9.0,
                   'separate_ac_outlets': True, 'near_shop_emi': True, 'is_phono_run': False}},
    'cassette-deck-line': {
        'description': 'Cassette deck at -10 dBV into the line input of a UMC1820.',
        'source': 'line',
        'values': {**_ADC, **_LINE_RUN, 'interface': 'umc1820', 'source_standard': 'consumer_minus10dbv',
                   'crest_db': 12.0}},
    'balanced-plus4-mixer': {
        'description': 'Mixer with a balanced +4 dBu output, 6 m of TRS cable to a Scarlett 2i2.',
        'source': 'line',
        'values': {**_ADC, **_LINE_RUN, 'interface': 'scarlett_2i2', 'source_standard': 'pro_plus4dbu',
                   'crest_db': 14.0, 'connection_type': 'balanced_trs', 'cable_length_m': 6.0}},
}

# ---- options -------------------------------------------------------------------------------------
# value name -> (kind of source or None for both, limits or choices or bool, help). The advisors set the limits.
_P = phono.LIMITS


def _adc_limits(name, unit):
    return (*analog.ADC_LIMITS[name], unit)


OPTIONS = {
    'cartridge_type': ('turntable', phono.CARTRIDGE_TYPES, 'kind of cartridge'),
    'rated_output_mv': ('turntable', _P['rated_output_mv'], 'rated output at 1 kHz'),
    'reference_velocity_cm_s': ('turntable', _P['reference_velocity_cm_s'], 'velocity of the rated output'),
    'preamp_gain_db': ('turntable', _P['preamp_gain_db'], 'gain of the phono preamp at 1 kHz'),
    'target_line_standard': ('turntable', tuple(analog.LINE_STANDARDS_VRMS), 'line level the preamp is meant to reach'),
    'preamp_input_overload_mv': ('turntable', _P['preamp_input_overload_mv'], 'input overload of the preamp at 1 kHz'),
    'peak_groove_velocity_cm_s': ('turntable', _P['peak_groove_velocity_cm_s'],
                                  'loudest groove, 25 to 50 is realistic'),
    'click_above_peak_db': ('turntable', _P['click_above_peak_db'], 'clicks above the loudest groove'),
    'coil_inductance_mh': ('turntable', _P['coil_inductance_mh'], 'inductance of the coil'),
    'coil_resistance_ohm': ('turntable', _P['coil_resistance_ohm'], 'resistance of the coil'),
    'load_resistance_ohm': ('turntable', _P['load_resistance_ohm'], 'load of the preamp input'),
    'tonearm_wire_pf': ('turntable', _P['tonearm_wire_pf'], 'capacitance of the tonearm wire'),
    'cable_pf': ('turntable', _P['cable_pf'], 'capacitance of the cable to the preamp'),
    'preamp_input_pf': ('turntable', _P['preamp_input_pf'], 'capacitance of the preamp input'),
    'recommended_min_pf': ('turntable', _P['recommended_min_pf'], 'least load capacitance of the cartridge maker'),
    'recommended_max_pf': ('turntable', _P['recommended_max_pf'], 'most load capacitance of the cartridge maker'),
    'tonearm_effective_mass_g': ('turntable', _P['tonearm_effective_mass_g'], 'effective mass of the arm'),
    'cartridge_mass_g': ('turntable', _P['cartridge_mass_g'], 'mass of the cartridge'),
    'mounting_hardware_g': ('turntable', _P['mounting_hardware_g'], 'mass of screws and nuts'),
    'compliance_cu': ('turntable', _P['compliance_cu'], 'compliance at 10 Hz'),
    'compliance_100hz_cu': ('turntable', _P['compliance_100hz_cu'], 'compliance at 100 Hz instead'),
    'subwoofer_type': ('turntable', phono.SUBWOOFER_TYPES, 'kind of subwoofer'),
    'has_rumble_filter': ('turntable', bool, 'a rumble high-pass is in place'),
    'limiter_dbfs': ('turntable', _P['limiter_dbfs'], 'limiter ceiling of the proposed rumble filter'),
    'is_phono_run': ('turntable', bool, 'the judged cable is the one before the preamp, and not the line run after it'),
    'has_phono_ground_wire': ('turntable', bool, 'the ground wire of the turntable is connected'),
    'source_standard': ('line', tuple(analog.SOURCE_STANDARDS_VRMS), 'nominal level of the source'),
    'source_vrms': ('line', _adc_limits('source_nominal_vrms', 'Vrms'), 'nominal level of the source instead'),
    'crest_db': ('line', _adc_limits('source_peak_crest_db', 'dB'), 'peaks above the nominal level'),
    'interface': (None, tuple(phono.INTERFACES), 'audio interface, line input at minimum gain'),
    'adc_max_input_dbu': (None, _adc_limits('adc_max_input_dbu', 'dBu'),
                          'level of a sine at 0 dBFS; goes before the one of the interface'),
    'adc_dynamic_range_db': (None, _adc_limits('adc_dynamic_range_db', 'dB'), 'dynamic range of the ADC'),
    'input_pad_db': (None, _adc_limits('input_pad_db', 'dB'), 'attenuation before the ADC, as a positive number'),
    'interface_gain_db': (None, _adc_limits('preamp_gain_db', 'dB'), 'input gain of the interface above its minimum'),
    'target_nominal_dbfs': (None, _adc_limits('target_nominal_dbfs', 'dBFS'), 'wanted nominal level in the ADC'),
    'connection_type': (None, analog.CONNECTION_TYPES, 'kind of cable'),
    'cable_length_m': (None, (*analog.HUM_LIMITS['cable_length_m'], 'm'), 'length of the cable, for hum only'),
    'separate_ac_outlets': (None, bool, 'the devices are on separate outlets'),
    'near_shop_emi': (None, bool, 'dimmers, ballasts, compressors or motors are near'),
    'mains_hz': (None, analog.MAINS_HZ, 'mains frequency'),
}
GROUPS = (('turntable', 'turntables only'), ('line', 'line sources only (tape deck, mixer, ...)'),
          (None, 'every source'))
CARTRIDGE_VALUES = ('coil_inductance_mh', 'coil_resistance_ohm', 'recommended_min_pf', 'recommended_max_pf')
# Of these the second replaces the first, which is the one the presets state.
EXCLUSIVE = (('source_standard', 'source_vrms'), ('compliance_cu', 'compliance_100hz_cu'))
# Names of the analog advisor that differ from the options here, for its error messages.
ANALOG_NAMES = {'output_mv_at_5cms': 'rated_output_mv scaled to 5 cm/s',
                'tonearm_cable_pf': 'tonearm_wire_pf + cable_pf',
                'coil_impedance_ohm': 'coil_resistance_ohm', 'preamp_overload_mv_1khz': 'preamp_input_overload_mv',
                'source_nominal_vrms': 'nominal level at the ADC input',
                'source_peak_crest_db': 'peaks above the nominal level',
                'recommended_load_pf': 'recommended_min/max_pf'}


class PlanInputError(ValueError):
    """Options that do not go together, or values that an advisor refuses."""


def option(name):
    return '--' + name.replace('_', '-')


# ---- plan ----------------------------------------------------------------------------------------
def plan_inputs(preset, given):
    """(the values, the overrides with their preset values, the names of dropped preset values)."""
    source, values = PRESETS[preset]['source'], dict(PRESETS[preset]['values'])
    for name in given:
        if OPTIONS[name][0] not in (None, source):
            raise PlanInputError(f'{option(name)}: only applies to a {OPTIONS[name][0]} source, and preset {preset} '
                                 f'is a {source} source')
    for first, second in EXCLUSIVE:
        if first in given and second in given:
            raise PlanInputError(f'{option(first)}: cannot be combined with {option(second)}')
    drop = [first for first, second in EXCLUSIVE if second in given]
    if given.get('cartridge_type', values.get('cartridge_type')) != values.get('cartridge_type'):
        drop += CARTRIDGE_VALUES
    dropped = [name for name in drop if values.get(name) is not None and name not in given]
    overrides = {name: {'preset': values.get(name), 'value': value} for name, value in given.items()}
    values.update(dict.fromkeys(dropped))
    values.update(given)
    return source, {name: values[name] for name in OPTIONS if values.get(name) is not None}, overrides, dropped


def adc_maximum_dbu(values):
    """The stated full scale, or the one of the interface."""
    if 'adc_max_input_dbu' in values:
        return values['adc_max_input_dbu']
    return phono.list_interfaces()[values['interface']]['adc_full_scale_dbu']


def phono_arguments(values):
    """The arguments of audit_phono_chain. Pad and input gain of the interface shift the full scale it sees."""
    names = phono.PhonoChain.__dataclass_fields__
    arguments = {name: value for name, value in values.items() if name in names}
    shift = values['input_pad_db'] - values['interface_gain_db']
    if shift or 'adc_max_input_dbu' in values:
        full_scale = adc_maximum_dbu(values) + shift
        low, high, unit = phono.LIMITS['adc_full_scale_dbu']
        if not low <= full_scale <= high:
            raise PlanInputError(f'{option("input_pad_db")} and {option("interface_gain_db")}: they shift the full '
                                 f'scale to {full_scale:.10g} {unit}, which is not from {low:g} to {high:g} {unit}')
        arguments['adc_full_scale_dbu'] = full_scale
    return {**arguments, 'nominal_headroom_dbfs': values['target_nominal_dbfs']}


def analog_spec(source, values, chain):
    """The spec of audit_analog_input_plan. ``chain`` is the report of audit_phono_chain, or None."""
    adc = {'adc_max_input_dbu': adc_maximum_dbu(values), 'adc_dynamic_range_db': values['adc_dynamic_range_db'],
           'input_pad_db': values['input_pad_db'], 'preamp_gain_db': values['interface_gain_db'],
           'target_nominal_dbfs': values['target_nominal_dbfs']}
    hum = {name: values[name] for name in ('connection_type', 'cable_length_m', 'separate_ac_outlets',
                                           'near_shop_emi', 'mains_hz')}
    if chain is None:
        adc.update(source_nominal_vrms=values.get('source_vrms'), source_standard=values.get('source_standard'),
                   source_peak_crest_db=values['crest_db'])
        return {'source_is_vinyl': False, 'adc': adc, 'hum': hum}
    adc.update(source_nominal_vrms=chain.gain.nominal_vrms, source_peak_crest_db=chain.headroom.peak_groove_boost_db)
    hum.update(is_phono_run=values['is_phono_run'], has_phono_ground_wire=values['has_phono_ground_wire'])
    kind = values['cartridge_type']
    limits = [values.get('recommended_min_pf'), values.get('recommended_max_pf')]
    stage = {
        'cartridge_type': 'mm' if kind == 'mi' else kind,
        'output_mv_at_5cms': values['rated_output_mv'] * 5.0 / values['reference_velocity_cm_s'],
        'target_line_standard': values['target_line_standard'],
        'coil_impedance_ohm': values.get('coil_resistance_ohm') if kind == 'mc_low' else None,
        'recommended_load_pf': None if None in limits else limits,
        'tonearm_cable_pf': phono.total_capacitance_pf(values['tonearm_wire_pf'], values['cable_pf'], 0.0),
        'preamp_input_pf': values['preamp_input_pf'], 'preamp_gain_db': values['preamp_gain_db'],
        'preamp_overload_mv_1khz': values['preamp_input_overload_mv'],
        'has_ported_sub': values['subwoofer_type'] == 'ported', 'has_subsonic_filter': values['has_rumble_filter']}
    return {'source_is_vinyl': True, 'has_subsonic_filter': values['has_rumble_filter'], 'phono': stage, 'adc': adc,
            'hum': hum}


def _run(source, values):
    """(report of audit_phono_chain or None, report of audit_analog_input_plan)."""
    try:
        chain = phono.audit_phono_chain(**phono_arguments(values)) if source == 'turntable' else None
        spec = analog_spec(source, values, chain)
        # The audit reports a refused value as a failed chain. Here it is invalid input, so these may raise first.
        for name, judge in (('phono', analog.plan_phono_stage), ('adc', analog.evaluate_adc_headroom),
                            ('hum', analog.evaluate_ground_loop_and_hum)):
            if name in spec:
                judge(spec[name])
    except phono.PhonoCartridgeAdvisorError as error:
        raise PlanInputError(error.message) from None
    except analog.AnalogInputAdvisorError as error:
        name, separator, rest = error.message.removeprefix('spec.').partition(':')
        raise PlanInputError(ANALOG_NAMES.get(name.partition('[')[0], name) + separator + rest) from None
    return chain, analog.audit_analog_input_plan(spec)


def _collect(chain, audit):
    """(status of each section, findings, what was not judged, advice that belongs to no trouble)."""
    statuses, findings, skipped, general = {}, [], [], []

    def add(section, severity, code, message, recommendation=None):
        findings.append({'section': section, 'severity': severity.upper(), 'code': code, 'message': message,
                         'recommendation': recommendation})
    if chain is not None:
        statuses['phono_chain'] = chain['status']
        for item in chain['findings']:
            add('phono_chain', item['severity'], item['code'], item['message'],
                None if item['severity'] == 'PASS' else item['recommendation'])
        skipped += [f'phono_chain: {text}' for text in chain['not_judged']]
    else:
        skipped.append('phono_chain, phono_stage and rumble_filter: the source is not a turntable.')
    for section, name in (('phono_stage', 'phono'), ('adc_headroom', 'adc'), ('hum', 'hum')):
        report = audit['sections'][name]
        if report is None:
            continue
        statuses[section] = report['status'].upper()
        advice = {(issue['check'], issue['message']): issue['recommendation'] for issue in report['issues']}
        for check in report['checks']:
            if check['name'] == 'subsonic_filter':          # the audit judges the filter, below
                continue
            if check['status'] == 'skipped':
                skipped.append(f"{section}: {check['message']}")
                continue
            add(section, check['status'], check['name'], check['message'],
                advice.get((check['name'], check['message'])))
        general += [{'section': section, 'text': text} for text in report['recommendations']]
    if chain is not None:
        rumble = next(check for check in audit['checks'] if check['name'] == 'subsonic_filter')
        statuses['rumble_filter'] = rumble['status'].upper()
        add('rumble_filter', rumble['status'], 'subsonic_filter', rumble['message'],
            next((issue['recommendation'] for issue in audit['issues'] if issue['check'] == 'subsonic_filter'), None))
    return statuses, findings, [*skipped, RUN_NOTE], general


def _advice(findings, general):
    """Every advice once, that for failures first, then for warnings, then what only is good practice."""
    listed = {}
    for level in ('FAIL', 'WARN'):
        for item in findings:
            if item['severity'] == level and item['recommendation']:
                listed.setdefault(item['recommendation'], {'severity': level, 'section': item['section'],
                                                           'text': item['recommendation']})
    for item in general:
        listed.setdefault(item['text'], {'severity': None, **item})
    return list(listed.values())


def build_plan(preset=DEFAULT_PRESET, given=None):
    """The whole result as plain JSON. Raises PlanInputError for values that cannot be used."""
    source, values, overrides, dropped = plan_inputs(preset, given or {})
    chain, audit = _run(source, values)
    chain = None if chain is None else chain.to_dict()
    statuses, findings, not_judged, general = _collect(chain, audit)
    status = max(statuses.values(), key=STATUSES.index)
    notes = [PRESET_NOTE, GAIN_NOTE]
    if values.get('cartridge_type') == 'mi':
        notes.append('phono_stage has no moving iron; this cartridge is judged as mm there.')
    return {
        'schema_version': SCHEMA_VERSION, 'kind': 'turntable_chain_plan', 'read_only': True, 'status': status,
        'exit_code': 1 if status == 'FAIL' else 0, 'preset': preset,
        'preset_description': PRESETS[preset]['description'], 'illustrative_values': True, 'source': source,
        'overrides': overrides, 'dropped_preset_values': dropped, 'inputs': values, 'sections': statuses,
        'analog_audit_status': audit['status'].upper(), 'findings': findings,
        'recommendations': _advice(findings, general), 'not_judged': not_judged, 'notes': notes,
        'safety_notes': [phono.SAFETY_NOTE, analog.SAFETY_NOTE] if chain else [analog.SAFETY_NOTE],
        'reports': {'phono_chain': chain, 'analog_audit': audit}}


# ---- text ----------------------------------------------------------------------------------------
def _wrap(text, first='  ', rest=None):
    return textwrap.wrap(text, WIDTH, initial_indent=first, subsequent_indent=first if rest is None else rest,
                         break_on_hyphens=False)


def _row(title, text):
    return _wrap(text, f'  {title:<20}', ' ' * 22)


def _value(value):
    if type(value) is bool:
        return 'yes' if value else 'no'
    return 'not given' if value is None else f'{value:.10g}' if type(value) is float else str(value)


def _chain_lines(chain, stage, status):
    gain, peaks, load, cable = chain['gain'], chain['headroom'], chain['resistive_load'], chain['capacitive_load']
    arm, rumble, inputs = chain['tonearm'], chain['rumble'], chain['inputs']
    lines = _row('Cartridge', f"{inputs['cartridge_type']}, {inputs['rated_output_mv']:g} mV at "
                              f"{inputs['reference_velocity_cm_s']:g} cm/s, {gain['delivered_mv']:.4g} mV "
                              'with the load')
    lines += _row('Gain', f"{gain['actual_gain_db']:.1f} dB; ideal for the ADC {gain['ideal_gain_db']:.1f} dB (error "
                          f"{gain['gain_error_db']:+.1f} dB), recommended {gain['recommended_gain_db']:.1f} dB")
    lines += _row('', f"ideal for {stage['inputs']['target_line_standard']} {stage['ideal_gain_db']:.1f} dB (deviation "
                      f"{stage['gain_deviation_db']:+.1f} dB)")
    lines += _row('Output', f"nominal {gain['nominal_vrms']:.4g} Vrms, {gain['nominal_dbu']:.1f} dBu; peak "
                            f"{peaks['peak_output_vrms']:.4g} Vrms, {peaks['peak_output_dbu']:.1f} dBu")
    if load is None:
        lines += _row('Resistive load', 'not judged, the coil resistance is not given')
    else:
        lines += _row('Resistive load', f"{load['load_resistance_ohm']:g} ohm, {load['load_to_coil_ratio']:.4g} times "
                                        f"the coil of {load['coil_resistance_ohm']:g} ohm, loss "
                                        f"{load['loss_db']:.2f} dB")
    lines += _row('Capacitive load', f"{cable['total_capacitance_pf']:g} pF")
    if cable['resonance_hz'] is not None:
        lines += _row('Treble', f"resonance {cable['resonance_hz'] / 1000:.4g} kHz, Q {cable['q']:.2f}, audible peak "
                                f"{cable['audible_peak_db']:.1f} dB; " + ', '.join(
                                    f"{cable[f'response_{k}khz_db']:+.1f} dB at {k} kHz" for k in (10, 15, 20)))
    lines += _row('Preamp headroom', f"{peaks['preamp_margin_nominal_db']:.1f} dB nominal, "
                                     f"{peaks['preamp_margin_peak_db']:.1f} dB at a peak of "
                                     f"{inputs['peak_groove_velocity_cm_s']:g} cm/s")
    lines += _row('Tonearm', f"{arm['resonance_hz']:.2f} Hz with {arm['total_effective_mass_g']:g} g and "
                             f"{arm['compliance_cu']:g} cu"
                             + (' (estimated from 100 Hz)' if arm['compliance_estimated_from_100hz'] else ''))
    own = next(item['severity'] for item in chain['findings'] if item['category'] == 'rumble')
    text = (f"analog audit {status}, phono chain {own}; subwoofer {rumble['subwoofer_type']}, filter "
            f"{'yes' if inputs['has_rumble_filter'] else 'no'}")
    if rumble['recommended']:
        text += (f"; proposal: high-pass {rumble['highpass_hz']:g} Hz, order {rumble['highpass_order']}, limiter "
                 f"{rumble['limiter_dbfs']:g} dBFS (never applied)")
    return lines + _row('Rumble', text)


def _adc_lines(report):
    inputs = report['inputs']
    return [
        *_row('Source', f"{report['source_vrms']:.4g} Vrms, {report['source_dbu']:.1f} dBu, peaks "
                        f"{inputs['source_peak_crest_db']:.1f} dB above"),
        *_row('ADC', f"0 dBFS at {inputs['adc_max_input_dbu']:g} dBu, pad {inputs['input_pad_db']:g} dB, input gain "
                     f"{inputs['preamp_gain_db']:g} dB"),
        *_row('Level', f"nominal {report['nominal_dbfs']:.1f} dBFS, peak {report['peak_dbfs']:.1f} dBFS, headroom "
                       f"{report['headroom_db']:.1f} dB"),
        *_row('SNR of the ADC', f"{report['estimated_snr_db']:.1f} dB, without the noise of the source")]


def _hum_lines(report, audit_status):
    inputs = report['inputs']
    factors = ', '.join(f"{item['factor']} {item['points']}" for item in report['score_factors']) or 'none'
    kind = 'phono level' if inputs['is_phono_run'] else 'line level'
    return [*_row('Cable', f"{inputs['connection_type']}, {inputs['cable_length_m']:g} m, {kind}"),
            *_row('Risk', f"{report['verdict']}, score {report['risk_score']} ({factors})"),
            *_row('Hum would be at', ', '.join(f'{hz} Hz' for hz in (report['hum_fundamental_hz'],
                                                                     *report['hum_harmonics_hz']))),
            *_row('Analog audit', f'{audit_status} (it only warns for hum; this plan counts the hum section itself)')]


def render_text(plan):
    sections, reports = plan['sections'], plan['reports']
    parts = reports['analog_audit']['sections']
    lines = ['Turntable and analog input chain plan', '', f"Preset: {plan['preset']} ({plan['source']} source)",
             *_wrap(plan['preset_description']), '  Illustrative example values. Replace them with your own.']
    if plan['overrides']:
        lines.append('Overrides:')
        lines += [f"  {option(name)}: {_value(item['value'])} (preset: {_value(item['preset'])})"
                  for name, item in plan['overrides'].items()]
    if plan['dropped_preset_values']:
        lines += _wrap(f"Dropped from the preset: {', '.join(plan['dropped_preset_values'])}", '', '  ')
    lines += ['', f"OVERALL STATUS: {plan['status']}",
              *_wrap(', '.join(f'{name} {status}' for name, status in sections.items()) + ' (the worst one counts)')]
    if reports['phono_chain'] is not None:
        lines += ['', f"Phono chain: {sections['phono_chain']} (phono stage: {sections['phono_stage']})",
                  *_chain_lines(reports['phono_chain'], parts['phono'], sections['rumble_filter'])]
    lines += ['', f"ADC headroom: {sections['adc_headroom']}", *_adc_lines(parts['adc']),
              '', f"Hum: {sections['hum']}", *_hum_lines(parts['hum'], plan['analog_audit_status']), '', 'Findings:']
    for item in plan['findings']:
        lines += _wrap(f"[{item['severity']}] {item['section']} {item['code']}: {item['message']}", '  - ', '    ')
    lines += ['', 'Recommendations:']
    for item in plan['recommendations']:
        lines += _wrap(f"[{item['severity'] or 'general'}] {item['section']}: {item['text']}", '  - ', '    ')
    for title, texts in (('Not judged', plan['not_judged']), ('Notes', [*plan['notes'], *plan['safety_notes']])):
        lines += ['', f'{title}:']
        for text in texts:
            lines += _wrap(text, '  - ', '    ')
    return '\n'.join(lines)


# ---- command line --------------------------------------------------------------------------------
def number(limits):
    """An argparse type: a finite decimal number within the limits of the advisor. Refuses NaN and infinities."""
    low, high, unit = limits

    def parse(text):
        if not re.fullmatch(r'[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?', text):
            raise argparse.ArgumentTypeError(f'{text[:20]!r} is not a finite number')
        value = float(text)
        if not low <= value <= high:                # also 1e999, which is an infinity
            raise argparse.ArgumentTypeError(f'{text[:20]!r} is not from {low:.10g} to {high:.10g} {unit}')
        return value + 0.0                          # no -0.0
    return parse


class Parser(argparse.ArgumentParser):
    """Errors are one line on stderr, without the long usage text."""

    def error(self, message):
        self.exit(2, 'error: ' + ' '.join(message.split()) + '\n')


def build_parser():
    presets = '\n'.join('\n'.join(_wrap(f"{name}: {preset['description']}", '  ', '      '))
                        for name, preset in PRESETS.items())
    parser = Parser(
        allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter,
        description='Plan a turntable, phono preamp or analog line-input chain: gain, loading, headroom, arm\n'
                    'resonance, rumble and hum. Read-only: records and plays nothing, writes no file, applies nothing.',
        epilog=f'presets (illustrative example values):\n{presets}\n\nThe overall status is the worst one of the '
               'sections. A high hum risk fails.\n\nexit status:\n  0  PASS or WARN\n  1  FAIL\n  2  invalid input')
    parser.add_argument('--preset', choices=tuple(PRESETS), help=f'the starting values (default: {DEFAULT_PRESET})')
    parser.add_argument('--list-presets', action='store_true', help='list the presets with their status and exit')
    parser.add_argument('--json', action='store_true', help='print JSON with the whole reports of the advisors')
    for source, title in GROUPS:
        group = parser.add_argument_group(title)
        for name, (kind, allowed, text) in OPTIONS.items():
            if kind != source:
                continue
            if allowed is bool:
                group.add_argument(option(name), action=argparse.BooleanOptionalAction, default=None, help=text)
            elif type(allowed[0]) is float:
                low, high, unit = allowed
                group.add_argument(option(name), type=number(allowed), metavar='N',
                                   help=f'{text}, {low:.10g} to {high:.10g} {unit}')
            else:
                group.add_argument(option(name), type=type(allowed[0]), choices=allowed, help=text)
    return parser


def list_presets(as_json):
    presets = {name: {'description': preset['description'], 'source': preset['source'],
                      'status': build_plan(name)['status'], 'values': preset['values']}
               for name, preset in PRESETS.items()}
    if as_json:
        return json.dumps({'illustrative_values': True, 'default': DEFAULT_PRESET, 'presets': presets}, indent=2,
                          allow_nan=False)
    lines = ['Presets (illustrative example values):']
    for name, preset in presets.items():
        lines += _wrap(f"{name} [{preset['status']}]: {preset['description']}", '  ', '      ')
    return '\n'.join(lines)


def main(argv=None):
    parser = build_parser()
    options = vars(parser.parse_args(argv))
    listing, as_json, preset = options.pop('list_presets'), options.pop('json'), options.pop('preset')
    given = {name: value for name, value in options.items() if value is not None}
    if listing:
        names = [*(['--preset'] if preset else []), *map(option, given)]
        if names:
            parser.error(f"--list-presets: cannot be combined with {', '.join(names)}")
        print(list_presets(as_json))
        return 0
    try:
        plan = build_plan(preset or DEFAULT_PRESET, given)
    except PlanInputError as error:
        parser.error(str(error))
    print(json.dumps(plan, indent=2, allow_nan=False) if as_json else render_text(plan))
    return plan['exit_code']


if __name__ == '__main__':
    sys.exit(main())
